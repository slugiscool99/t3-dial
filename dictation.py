"""Talk to a thread: run T3's own dictation from the dial.

T3 offers no command for this, so the helper presses its shortcuts. macOS allows
that once the user turns the helper on under Privacy & Security, Accessibility.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import ctypes
from ctypes import POINTER, byref, c_bool, c_char_p, c_int32, c_long, c_uint16, c_uint32, c_uint64, c_void_p
from functools import lru_cache
import json
import re
import sqlite3
import subprocess
import sys
from time import monotonic, sleep

from sessions import HOME, open_thread

BUNDLE = "com.t3tools.t3code"
D, RETURN, ESCAPE = 2, 36, 53  # Key codes
SHIFT, COMMAND = 1 << 17, 1 << 20
CHECK_SECONDS = .5
ASK_SECONDS = 1


class DictationError(Exception):
    """A failure with a message short enough for the dial."""


class NotAllowed(DictationError):
    """macOS has asked the user to allow the helper, and they have not done so yet."""


@lru_cache(maxsize=None)
def library(name):
    lib = ctypes.CDLL(f"/System/Library/Frameworks/{name}.framework/{name}")
    if name == "CoreFoundation":
        lib.CFDictionaryCreate.restype = c_void_p
        lib.CFDictionaryCreate.argtypes = [c_void_p, POINTER(c_void_p), POINTER(c_void_p), c_long, c_void_p, c_void_p]
        lib.CFStringGetCString.restype = c_bool
        lib.CFStringGetCString.argtypes = [c_void_p, c_char_p, c_long, c_uint32]
        lib.CFRelease.argtypes = [c_void_p]
    elif name == "ApplicationServices":
        lib.AXIsProcessTrusted.restype = c_bool
        lib.AXIsProcessTrustedWithOptions.restype = c_bool
        lib.AXIsProcessTrustedWithOptions.argtypes = [c_void_p]
        lib.CGEventCreateKeyboardEvent.restype = c_void_p
        lib.CGEventCreateKeyboardEvent.argtypes = [c_void_p, c_uint16, c_bool]
        lib.CGEventSetFlags.argtypes = [c_void_p, c_uint64]
        lib.CGEventPostToPid.argtypes = [c_int32, c_void_p]
    return lib


def fresh(*args):
    """Run part of this file in a new process.

    macOS answers a process only once about Accessibility. The helper keeps running,
    so by itself it would never notice that the user has allowed it.
    """
    return subprocess.run([sys.executable, __file__, *map(str, args)], timeout=5).returncode == 0


def allowed():
    """True when macOS lets the helper press keys. Otherwise macOS asks the user."""
    return fresh("allowed")


def granted():
    """Like allowed, but never asks."""
    return fresh("granted")


def press(pid, key, flags=0):
    """Press a key in one app only, so it cannot land in another."""
    if not fresh("press", pid, key, flags):
        raise DictationError("Couldn’t press the key")


def ask_permission():
    services, core = library("ApplicationServices"), library("CoreFoundation")
    key = (c_void_p * 1)(c_void_p.in_dll(services, "kAXTrustedCheckOptionPrompt"))
    yes = (c_void_p * 1)(c_void_p.in_dll(core, "kCFBooleanTrue"))
    options = core.CFDictionaryCreate(None, key, yes, 1, None, None)
    try:
        return services.AXIsProcessTrustedWithOptions(options)
    finally:
        core.CFRelease(options)


def post_key(pid, key, flags):
    services = library("ApplicationServices")
    for down in (True, False):
        event = services.CGEventCreateKeyboardEvent(None, key, down)
        services.CGEventSetFlags(event, flags)
        services.CGEventPostToPid(pid, event)
        library("CoreFoundation").CFRelease(event)
        sleep(.02)


class Address(ctypes.Structure):
    _fields_ = [("selector", c_uint32), ("scope", c_uint32), ("element", c_uint32)]


def audio(thing, selector, kind):
    """Read a list of values from Core Audio."""
    lib, size = library("CoreAudio"), c_uint32()
    address = Address(int.from_bytes(selector, "big"), int.from_bytes(b"glob", "big"), 0)
    if lib.AudioObjectGetPropertyDataSize(thing, byref(address), 0, None, byref(size)):
        return []
    values = (kind * (size.value // ctypes.sizeof(kind)))()
    if lib.AudioObjectGetPropertyData(thing, byref(address), 0, None, byref(size), values):
        return []
    return list(values)[:size.value // ctypes.sizeof(kind)]


def recording():
    """True while T3 itself uses the microphone. Reading this needs no permission."""
    core = library("CoreFoundation")
    for process in audio(1, b"prs#", c_uint32):
        if not any(audio(process, b"piri", c_uint32)):  # Not taking input
            continue
        for name in audio(process, b"pbid", c_void_p):
            text = ctypes.create_string_buffer(256)
            found = name and core.CFStringGetCString(name, text, 256, 0x08000100)
            if name:
                core.CFRelease(name)
            if found and (text.value.decode() + ".").startswith(BUNDLE + "."):
                return True
    return False


def wait(check, seconds):
    end = monotonic() + seconds
    while not (result := check()) and monotonic() < end:
        sleep(.03)
    return result


def lsappinfo(*args):
    return subprocess.run(["/usr/bin/lsappinfo", *args], capture_output=True, text=True, timeout=2).stdout


@lru_cache(maxsize=1)  # The dial asks twice a second while it waits for T3.
def app_info(app):
    return lsappinfo("info", "-only", "bundleid,pid", app)


def front():
    """T3's process ID when it is the frontmost app, else None."""
    info = app_info(lsappinfo("front").strip())
    pid = re.search(r"\bpid ?= ?(\d+)", info)
    return int(pid[1]) if pid and f'"{BUNDLE}"' in info else None


def showing():
    """The thread T3 opened last."""
    db = (HOME / "userdata/statev2.sqlite").as_uri() + "?mode=ro"
    with closing(sqlite3.connect(db, uri=True, timeout=1)) as conn:
        row = conn.execute("""
            SELECT thread_id FROM orchestration_v2_projection_threads
            ORDER BY json_extract(payload_json, '$.opens.openedAt') DESC LIMIT 1
        """).fetchone()
    return row and row[0]


def send_keys():
    """The key that sends a message, which is a setting in T3."""
    try:
        chosen = json.loads((HOME / "userdata/client-settings.json").read_text()).get("sendShortcut")
    except (OSError, ValueError):
        chosen = None
    return RETURN, COMMAND if chosen == "mod-enter" else 0


def begin(thread):
    if not allowed():
        raise NotAllowed("Allow it in Accessibility")
    if recording():
        # The shortcut would stop what the user is already saying.
        raise DictationError("T3 is already listening")
    # Opening a thread also puts the cursor in its message box.
    open_thread(thread)
    pid = wait(lambda: showing() == thread.id and front(), 3)
    if not pid:
        raise DictationError("Couldn’t open the thread")
    sleep(.25)
    press(pid, D, COMMAND | SHIFT)
    if not wait(recording, 5):
        raise DictationError("Check dictation in T3")
    sleep(.2)  # T3 ignores Return until it has set up the microphone.


def cancel(thread):
    """Stop listening and discard what was said."""
    if not recording() or showing() != thread.id:
        return
    pid = front()
    if not pid:
        open_thread(thread)
        pid = wait(front, 2)
    # Without dictation, Escape would stop the agent. Check at the last moment.
    if pid and recording() and showing() == thread.id:
        press(pid, ESCAPE)
        if wait(lambda: not recording(), 1.5):
            return
    raise DictationError("Still listening on Mac")


def send(thread):
    """Stop listening and send what was said. T3 finishes the text by itself."""
    if not recording():
        raise DictationError("Nothing was sent")
    pid = front()
    if not pid:
        open_thread(thread)
        pid = wait(front, 2)
    if not pid or showing() != thread.id:
        raise DictationError("Send it on the Mac")
    press(pid, *send_keys())
    if not wait(lambda: not recording(), 1.5):
        raise DictationError("Send it on the Mac")


class Dictation:
    """Follow T3's dictation without holding up the dial."""

    def __init__(self, pool=None):
        # One worker, so a cancel never overtakes the start it belongs to.
        self.pool = pool or ThreadPoolExecutor(max_workers=1)
        self.state = "off"  # off, asking, starting or on
        self.thread = self.job = self.check = None
        self.error = ""
        self.next = 0

    @property
    def live(self):
        return self.state != "off"

    @property
    def busy(self):
        """True while keys are on their way. The Mac must stay on this thread until then."""
        return self.job is not None

    def run(self, state, work):
        self.state, self.error = state, ""
        thread = self.thread
        self.job = self.pool.submit(lambda: work(thread))

    def start(self, thread):
        self.thread = thread
        self.run("starting", begin)

    def cancel(self):
        if self.state == "asking":
            self.state = "off"  # Nothing has started yet.
        elif self.live:
            self.run("off", cancel)

    def send(self):
        self.run("off", send)

    def leave(self):
        """Let the user carry on at the Mac."""
        self.state = "off"

    def poll(self, now):
        """Return "failed" when a request fails, or "ended" when T3 stops listening by itself."""
        if self.job and self.job.done():
            job, self.job = self.job, None
            try:
                job.result()
                if self.state == "starting":
                    self.state = "on"
                    self.next = now + CHECK_SECONDS
            except (DictationError, ValueError, OSError, sqlite3.Error, subprocess.SubprocessError) as exc:
                if isinstance(exc, NotAllowed) and self.state == "starting":
                    self.state, self.check = "asking", None
                    self.next = now + ASK_SECONDS
                    return None
                known = isinstance(exc, DictationError)
                print("Dictation:", exc if known else type(exc).__name__)
                self.state, self.error = "off", str(exc) if known else "Couldn’t dictate"
                return "failed"
        elif self.state == "asking":
            # Start by itself as soon as the user allows it.
            if self.check and self.check.done():
                check, self.check = self.check, None
                self.next = now + ASK_SECONDS
                if not check.exception() and check.result():
                    self.start(self.thread)
            elif not self.check and now >= self.next:
                self.check = self.pool.submit(granted)
        elif self.state == "on" and not self.job and now >= self.next:
            self.next = now + CHECK_SECONDS
            if not recording():
                self.state = "off"
                return "ended"
        return None


if __name__ == "__main__":
    if sys.argv[1] == "allowed":
        sys.exit(not ask_permission())
    if sys.argv[1] == "granted":
        sys.exit(not library("ApplicationServices").AXIsProcessTrusted())
    post_key(*map(int, sys.argv[2:]))
