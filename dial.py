"""USB bridge for T3 Dial. Run with .venv/bin/python dial.py."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from functools import lru_cache
import re
import secrets
import sqlite3
import subprocess
from time import monotonic, sleep
import zlib

import serial
from serial.tools.list_ports import comports

from activity import Activity
from dictation import front
from live_status import LiveStatus
import icons
from link import Link
import screen
from menu import Comments, Menu, Page
import pages
from sessions import NEW, Browser, DesktopSelection, order_threads, scan, open_thread


def find_port(serial_number):
    ports = [p.device for p in comports() if (p.vid, p.pid) == (0x303A, 0x1001)
             and (not serial_number or p.serial_number == serial_number)]
    if not ports:
        raise OSError("Waiting for your dial. Plug it in with its USB cable.")
    if len(ports) != 1:
        raise OSError("Expected one ESP32 USB device. Use --serial to select a dial.")
    return ports[0]


@lru_cache(maxsize=32)
def frame(card):
    if isinstance(card, Page):
        # Text needs few colors, and fewer colors make a smaller, faster frame. Menus have an icon.
        return screen.encode(screen.render_page(card), 256 if card.kind == "menu" else 32)
    return screen.encode(screen.render(*card))


def reading(old, new):
    """True when both show steps to read, and a press means the same on them.

    That is any part of a conversation, but only one page of comments, since a press fixes that one.
    """
    if not (old and old[0] == new[0] and all(isinstance(x[1], Page) and x[1].kind == "reader" for x in (old, new))):
        return False
    a, b = old[1], new[1]
    return a.title == b.title and (a.title != Comments.title or a.step[0] == b.step[0])


def same_card(old, new):
    """True when only the live details of one thread's card differ."""
    def key(card):
        # Opening a thread clears its Done badge. A press must survive that.
        return card[0], card[1], "completed" if card[2] == "done" else card[2]
    if reading(old, new):
        return True
    return bool(old and old[0] and old[0] == new[0] and not isinstance(old[1], Page)
                and not isinstance(new[1], Page) and key(old[1]) == key(new[1]))


def connect(port):
    usb = serial.Serial(None, 115200, timeout=.025, write_timeout=2, exclusive=True)
    usb.port = port
    usb.dtr = usb.rts = False
    usb.open()
    return usb


def send_frame(usb, number, payload):
    """Send a complete picture to firmware that cannot draw the icons."""
    header = f"FRAME {number} {len(payload)} {zlib.crc32(payload)}\n"
    # Keep bursts smaller than the hardware CDC receive queue.
    usb.write(header.encode())
    for offset in range(0, len(payload), 32768):
        if offset:
            sleep(.12)
        usb.write(payload[offset:offset+32768])


def run(usb, paths, pool, desktop=None, menu=None, live=None):
    browser = Browser()
    menu = menu or Menu()
    if live:
        live.merged = menu.merged
    menu.folders = paths
    activity = Activity()
    cache = {}
    pending = None
    turn_target = None
    waiting = None      # The thread to open once T3 is in front. Opening one always brings T3 forward.
    away = False        # T3 was behind another app at the last look.
    next_look = 0
    next_poll = next_ping = deadline = notice_until = scrolling_until = 0
    last_reply = monotonic()
    ready = False
    message = "Loading sessions"
    shown = sent = None
    number = secrets.randbelow(1_000_000) + 1
    notice = ""
    update = False
    spinning_until = 0  # Ignore the rest of the spin that left a menu.
    stale = False       # The dial moved its icons for a click that was ignored.
    link = Link()

    def refresh(items, leaving=None):
        nonlocal turn_target, switch_after
        # Live status can remove the thread before the Settle reply arrives.
        # Only switch if the dial settled the still-selected thread.
        previous = browser.selected
        browser.refresh(items)
        if previous.id == leaving and browser.selected.id != leaving:
            turn_target = browser.selected.id
            switch_after = now

    while True:
        now = monotonic()
        if now - last_reply > 8:
            raise OSError("No response from T3 Dial")
        if now >= next_ping and not sent:
            usb.write(b"PING\n")
            next_ping = now + (3 if ready else .5)
        if ready and not pending and now >= next_poll:
            pending = pool.submit(scan, paths, cache)
        items = None
        if pending and pending.done() and now >= scrolling_until:
            try:
                items = pending.result()
                message = ""
            except (OSError, sqlite3.Error, RuntimeError) as exc:
                print("Refresh failed:", exc)
                message = "T3 unavailable"
            pending = None
            next_poll = now + 4

        # Run state changes independently of project discovery. Overlay a fresh
        # reading even on a completed scan: its CLI snapshot may be seconds old.
        if live and not message:
            fresh = items is not None
            changes = live.poll(items if fresh else browser.items, now,
                                scrolling=now < scrolling_until, fresh=fresh,
                                turning=turn_target is not None)
            if changes is not None:
                items = changes
        if items is not None:
            if len(browser.items) != len(items):
                print(f"{len(items)} threads, {sum(t.active for t in items)} active")
            refresh(items, menu.thread.id if menu.leaving else None)
            menu.sync(items)

        # Apply incoming navigation before reading the next physical event.
        # A Mac selection supersedes a pending turn or Settle destination.
        if desktop and not message:
            selected_id = desktop.poll(browser.items, now)
            if selected_id and browser.follow(selected_id):
                turn_target = waiting = None
                notice_until = scrolling_until = 0
                if menu.active and menu.thread.id != selected_id and not menu.busy:
                    menu.voice.leave()
                    menu.close()
                print(f"Following Mac thread {browser.number}, slot {browser.index + 1}")

        line = usb.readline().decode("ascii", "ignore").strip()
        pressed = False
        if line.startswith("DIAL1 "):
            if not ready:
                print("Connected:", line)
                ready = True
            last_reply = now
            link.moving = "deck=6" in line  # The version of the drawing messages.
            if line.split()[1] == "0" and not sent:
                shown = None
                link.reset()
        elif ready and line == f"ACK {number}" and sent:
            last_reply = now
            if not update:
                print(f"Displayed frame {number}")
            shown, sent = sent, None
            link.shown()
        elif line == "NACK" or (sent and now > deadline):
            print("Retrying display transfer")
            sent = shown = None
            link.reset()
        elif ready and line.startswith("TURN "):
            try:
                delta = link.turn(line)
                if menu.active:
                    menu.turn(delta, now, stay=link.moving and pages.animated(menu.page()) and menu.page().kind != "reader")
                    spinning_until = 0 if menu.active else now + .3
                    continue
                if now < spinning_until:
                    spinning_until = now + .3
                    stale = True
                    continue
                if not message and browser.turn(delta):
                    turn_target = browser.selected.id
                    switch_after = monotonic() + .14
                scrolling_until = now + 2
            except ValueError:
                continue
            print(f"Turn {delta:+d} to thread {browser.number}, slot {browser.index + 1}")
            notice_until = 0
        elif ready and line == "LEAVE":
            menu.leave(now)
        elif ready and re.fullmatch(r"TAP( \d+ \d+)?", line):
            print("Tap", line[4:])
            if menu.active:
                # Like a press, act only on the picture that was tapped.
                if (not sent or update) and shown == (menu.thread.id, menu.page()):
                    menu.tap(now)
                    pressed, menu.open_on_mac = menu.open_on_mac, False
            elif not message and shown and shown[0] == browser.selected.id:
                menu.open(browser.selected, now)
                notice_until = 0
        elif (line in (f"OPEN {number}", f"HOLD {number}") and shown and (not sent or update) and not message
              and shown[0] == browser.selected.id):
            # Act only on the picture the press was aimed at.
            if not menu.active:
                print("Menu for thread", browser.number)
                turn_target = None if line.startswith("HOLD") else turn_target
                menu.open(browser.selected, now, talk=line.startswith("HOLD"))
            elif shown[1] == menu.page() or reading(shown, (menu.thread.id, menu.page())):
                menu.press(now, hold=line.startswith("HOLD"))
            pressed = menu.open_on_mac
            menu.open_on_mac = False
            notice_until = 0

        menu.poll(now)
        if menu.notice:
            notice, menu.notice = menu.notice, ""
            notice_until = now + 3
        if desktop and menu.voice.busy:
            # Dictation opens the thread too. That is not the user choosing it on the Mac.
            desktop.requested(menu.voice.thread.id, monotonic())
        if menu.changed:
            # Show the result of an action without waiting for the next poll.
            menu.changed = False
            if menu.left:
                refresh([t for t in browser.items if t.id != menu.left], menu.left)
                menu.left = None
            if menu.made:
                if live:
                    live.made[menu.made.id] = menu.made
                refresh(order_threads([*browser.items, menu.made]))
                browser.follow(menu.made.id)
                turn_target = menu.made = None  # It is already open on the Mac.
            cache.clear()
            next_poll = scrolling_until = 0

        # Only follow a turn or Settle once the Mac has drained the queued inputs and
        # the dial confirms the same selection. A fast spin has one destination.
        # The card for a new thread has nothing to open.
        if turn_target and (message or browser.selected == NEW or browser.selected.id != turn_target):
            turn_target = None
        settled = (turn_target and shown and shown[0] == turn_target and not sent
                   and not usb.in_waiting and monotonic() >= switch_after
                   and not menu.voice.busy)  # Its keys are meant for the thread the Mac shows now.
        if settled:
            waiting, turn_target = turn_target, None
            away, next_look = False, 0
        if waiting and (menu.voice.busy or browser.selected.id != waiting):
            waiting = None  # Dictation opens the thread itself.
        arrived = False
        if waiting and not pressed and now >= next_look:
            try:
                active = front()
            except (OSError, subprocess.SubprocessError) as exc:
                print("Couldn’t check the front app:", type(exc).__name__)
                active = None
            arrived = active and not away
            # Coming back to T3 by choosing a thread there wins, so give that time to arrive.
            away, next_look = not active, now + (.3 if active else .5)
        if pressed or arrived:
            turn_target = waiting = None
            try:
                open_thread(browser.selected)
                if desktop:
                    desktop.requested(browser.selected.id, monotonic())
                notice = "Opened on Mac" if pressed else ""
            except (ValueError, OSError, subprocess.SubprocessError) as exc:
                print("Open failed:", type(exc).__name__)
                notice = "Couldn’t open"
            print(notice or "Switched on Mac")
            notice_until = now + 1.4 if notice else 0

        if not ready or sent or usb.in_waiting:
            continue
        if message:
            target = (None, ("T3 Dial", message, "idle", 0, (), "Connected via USB", None, icons.own_icon()))
        elif menu.active:
            target = (menu.thread.id, menu.page())
        else:
            target = (browser.selected.id,
                      browser.card(notice if now < notice_until else "",
                                   activity.poll(None if browser.selected == NEW else browser.selected, now)))
        if shown != target or stale:
            stale = False
            # New activity on the same thread keeps its frame number. Otherwise an
            # update that lands mid-press would make the dial discard the press.
            update = same_card(shown, target)
            if not update:
                number += 1
            if link.moving:
                link.picture(usb, number, target)
            else:
                send_frame(usb, number, frame(target[1]))
            sent = target
            deadline = monotonic() + 2.5


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--serial", help="USB serial number to follow across reconnects")
    parser.add_argument("--project", action="append", default=[], help="T3 project path (repeatable)")
    args = parser.parse_args()
    with ThreadPoolExecutor(max_workers=1) as pool:
        previous = None
        while True:
            try:
                port = find_port(args.serial)
                with (connect(port) as usb, closing(DesktopSelection()) as desktop,
                      closing(LiveStatus()) as live):
                    run(usb, args.project, pool, desktop, live=live)
            except OSError as exc:
                if str(exc) != previous:
                    print(exc)
                    previous = str(exc)
                sleep(2)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
