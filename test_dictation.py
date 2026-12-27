from contextlib import redirect_stdout
import io
from itertools import count
import unittest
from unittest.mock import Mock, patch

import dial
import dictation
from menu import Menu
from test_menu import Now, choose, labels, thread

T3 = 82


def setUpModule():
    front = patch("dial.front", return_value=1)  # T3 is the app in front.
    front.start()
    unittest.addModuleCleanup(front.stop)


class Mac:
    """T3 as the helper sees it: the thread it shows, its microphone, and the keys it got."""
    def __init__(self, shows="t", listening=False, works=True):
        self.shows, self.listening, self.works = shows, listening, works
        self.active, self.keys = True, []

    def press(self, pid, key, flags=0):
        self.keys.append(key)
        if self.works:
            self.listening = key == dictation.D

    def open(self, item):
        self.shows, self.active = item.id, True


class DictationTests(unittest.TestCase):
    def mac(self, allowed=True, **state):
        mac = Mac(**state)
        clock = count(0, .5)
        for name, value in dict(
                press=mac.press, open_thread=mac.open, recording=lambda: mac.listening,
                front=lambda: T3 if mac.active else None, showing=lambda: mac.shows, sleep=lambda s: None,
                allowed=lambda: allowed, monotonic=lambda: next(clock)).items():
            patcher = patch(f"dictation.{name}", value)
            patcher.start()
            self.addCleanup(patcher.stop)
        output = redirect_stdout(io.StringIO())
        output.__enter__()
        self.addCleanup(output.__exit__, None, None, None)
        return mac

    def held(self, status="completed"):
        menu = Menu(Now(), dictation.Dictation(Now()))
        menu.open(thread(status), 0, talk=True)
        self.assertEqual(labels(menu)[1], "Starting…")
        menu.poll(0)
        return menu

    def test_hold_listens_and_a_press_sends(self):
        for status in ("completed", "running"):
            mac = self.mac(shows="other")
            menu = self.held(status)
            self.assertEqual((labels(menu)[1], mac.shows), ("Listening", "t"))
            menu.poll(500)
            self.assertTrue(menu.active, "Talking should not time out")
            menu.press(501)
            menu.poll(501)
            self.assertEqual(mac.keys, [dictation.D, dictation.RETURN])
            self.assertEqual((menu.active, menu.notice), (False, ""))

    def test_turning_discards_and_leaves_the_actions(self):
        for delta, label in ((1, "Read messages"), (-1, "Back")):
            mac = self.mac()
            menu = self.held()
            menu.turn(delta, 1)
            menu.poll(1)
            screen = menu.screens[-1]
            self.assertEqual(screen.items()[screen.index].label, label)
            self.assertEqual(mac.keys, [dictation.D, dictation.ESCAPE])
            menu.turn(1, 2)
            self.assertEqual(len(mac.keys), 2, "A second Escape would stop the agent")
            choose(menu, "Dictate")
            menu.poll(3)
            self.assertEqual(labels(menu)[1], "Listening")

    def test_back_is_selected_not_dictate(self):
        mac = self.mac()
        menu = Menu(Now(), dictation.Dictation(Now()))
        menu.open(thread(), 0)
        screen = menu.screens[-1]
        self.assertEqual((labels(menu)[:3], screen.index, mac.keys), (["Back", "Dictate", "Read messages"], 0, []))
        self.assertEqual(menu.page().hint, "Crank left to go back")
        choose(menu, "Dictate")
        menu.poll(1)
        self.assertEqual((labels(menu)[1], screen.index, mac.keys), ("Listening", 1, [dictation.D]))
        self.assertEqual(menu.page().hint, "Turn to cancel")
        menu.turn(1, 2)
        self.assertEqual(menu.page().hint, "Crank left to go back")

    def test_tap_sends(self):
        mac = self.mac()
        menu = self.held()
        menu.tap(1)
        menu.poll(1)
        self.assertEqual((menu.active, mac.keys), (False, [dictation.D, dictation.RETURN]))

    def test_going_back_discards(self):
        mac = self.mac()
        menu = self.held()
        mac.active = False  # Another app came forward.
        menu.back()
        self.assertEqual((menu.active, mac.keys[-1], mac.active), (False, dictation.ESCAPE, True))

    def test_escape_needs_dictation_on_this_thread(self):
        mac = self.mac()
        dictation.cancel(thread())
        mac.listening, mac.shows = True, "other"
        dictation.cancel(thread())
        with self.assertRaises(dictation.DictationError):
            dictation.send(thread())
        self.assertEqual(mac.keys, [])

    def test_failures_are_shown(self):
        for state, message, keys in (({"listening": True}, "T3 is already listening", 0),
                                     ({"works": False}, "Check dictation in T3", 1)):
            mac = self.mac(**state)
            menu = self.held()
            item = menu.screens[-1].items()[1]
            self.assertEqual((item.label, item.detail, len(mac.keys)), ("Dictate", message, keys))
        mac = self.mac()
        menu = self.held()
        mac.works = False
        menu.press(1)
        menu.poll(1)
        self.assertEqual((menu.active, menu.notice), (False, "Send it on the Mac"))

    def test_starts_as_soon_as_it_is_allowed(self):
        mac = self.mac(allowed=False)
        with patch("dictation.granted", return_value=False) as granted:
            menu = self.held()
            for now in (1, 2, 3, 4):
                menu.poll(now)
            self.assertEqual((labels(menu)[1], mac.keys), ("Allow on Mac", []))
            with patch("dictation.allowed", return_value=True):
                granted.return_value = True
                for now in (5, 6, 7, 8):
                    menu.poll(now)
            self.assertEqual((labels(menu)[1], mac.keys), ("Listening", [dictation.D]))

    def test_waiting_for_permission_can_be_left(self):
        for leave in (lambda m: m.turn(1, 1), lambda m: m.back(), lambda m: m.poll(999)):
            mac = self.mac(allowed=False)
            with patch("dictation.granted", return_value=True):
                menu = self.held()
                leave(menu)
                if menu.active and menu.voice.live:
                    self.fail("Still waiting")
                for now in (1000, 1002, 1004):
                    menu.poll(now)
            self.assertEqual((menu.voice.live, mac.keys), (False, []))

    def test_finishing_on_the_mac_closes_the_menu(self):
        mac = self.mac()
        menu = self.held()
        mac.listening = False
        menu.poll(5)
        self.assertEqual((menu.active, mac.keys), (False, [dictation.D]))

    def test_choosing_another_thread_on_the_mac_leaves_dictation_alone(self):
        mac = self.mac()
        menu = self.held()
        menu.voice.leave()
        menu.close()
        self.assertEqual(mac.keys, [dictation.D])

    @patch("dial.secrets.randbelow", return_value=0)
    @patch("dial.send_frame")
    @patch("dial.frame", side_effect=lambda card: card)
    def test_dial_waits_for_the_keys_before_switching(self, encode, send, random):
        """Return must reach the thread the user talked to, even if they turn right away."""
        from test_dial import item
        for busy in (True, False):
            usb, pool, voice = Mock(in_waiting=0), Mock(), Mock(live=False, busy=busy)
            voice.poll.return_value = None
            usb.readline.side_effect = [b"DIAL1 0", b"ACK 2", b"ACK 3", b"TURN 1", b"ACK 4", *[b""] * 20, EOFError()]
            pool.submit.return_value.result.return_value = [item("A"), item("B")]
            clock = count(0, .02)
            with patch("dial.open_thread") as opened, patch("dial.monotonic", side_effect=lambda: next(clock)), \
                    self.assertRaises(EOFError), redirect_stdout(io.StringIO()):
                dial.run(usb, [], pool, menu=Menu(Now(), voice))
            self.assertEqual(opened.called, not busy)


if __name__ == "__main__":
    unittest.main()
