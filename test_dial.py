from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

import icons
import screen
from sessions import NEW, Browser, Session, open_thread, scan


def setUpModule():
    front = patch("dial.front", return_value=1)  # T3 is the app in front.
    front.start()
    unittest.addModuleCleanup(front.stop)


def item(key, status="completed", updated="2026-01-01"):
    return Session(key, "My Project", f"Thread {key}", status,
                   f"https://app.t3.codes/threads/machine/{key}", updated)


class BrowserTests(unittest.TestCase):
    def test_wrap_and_keep_selection_on_refresh(self):
        b = Browser()
        a, c = item("a"), item("c")
        b.refresh([a, c])
        self.assertTrue(b.turn(-1))
        self.assertEqual(b.selected, NEW)
        self.assertTrue(b.turn(-1))
        self.assertEqual(b.selected, c)
        b.refresh([item("b", "running"), a, c])
        self.assertEqual(b.selected, c)
        self.assertTrue(b.turn(2))
        self.assertEqual(b.selected.id, "b")
        b.refresh([c])
        self.assertEqual(b.selected, c)

    def test_empty_list(self):
        b = Browser()
        self.assertFalse(b.turn(3))
        self.assertEqual(b.selected, NEW)
        self.assertIn("New thread", b.card())

    def test_new_thread_stays_rightmost(self):
        b = Browser()
        b.refresh([item("a"), item("b")])
        self.assertEqual(b.selected.id, "a")  # Start on a thread.
        b.turn(2)
        b.refresh([item(k) for k in "abc"])
        self.assertEqual((b.selected, b.card()[3], len(b.card()[4])), (NEW, 3, 4))
        # Losing the last thread moves to the one beside it, not to the new card.
        b.follow("c")
        b.refresh([item("a"), item("b")])
        self.assertEqual(b.selected.id, "b")
        self.assertEqual(screen.render(*b.card()).size, (480, 480))

    def test_newest_is_reachable_past_24(self):
        b = Browser()
        b.refresh([item(str(i)) for i in range(35)])
        b.turn(34)
        self.assertEqual(b.selected.id, "34")

    @patch("subprocess.run")
    def test_only_open_valid_link(self, run):
        from dataclasses import replace
        t = item("a")
        for link in ["file:///tmp/x", item("b").link, t.link + "?prompt=bad"]:
            with self.assertRaises(ValueError):
                open_thread(replace(t, link=link))
        run.assert_not_called()
        open_thread(t)
        self.assertEqual(run.call_args.args[0][-1], t.link)


class ScreenTests(unittest.TestCase):
    def test_rle_and_color_order(self):
        im = screen.Image.new("RGB", (480, 480), "red")
        im.putpixel((479, 479), (0, 0, 255))
        data = screen.encode(im)
        palette = struct.unpack("<256H", data[:512])
        self.assertEqual(sum(data[512::2]), 480*480)
        self.assertEqual(palette[data[513]], 0x001f)
        self.assertEqual(palette[data[-1]], 0xf800)

    def test_long_titles(self):
        for title in ("W" * 150, "Build the controller " * 10, "T3"):
            face, lines = screen.title_lines(title)
            self.assertLessEqual(len(lines), 3)
            self.assertTrue(all(face.getlength(line) <= screen.TITLE_WIDTH for line in lines))


    def test_cards_fit_the_wire_format(self):
        threads = tuple((s, "Project", None) for s in screen.STATES)
        for count in (0, 1, 2, 6, 90):
            card = screen.render("Project", "A thread title", "running", 0,
                                 (threads * 15)[:count])
            data = screen.encode(card)
            self.assertEqual(card.size, (480, 480))
            self.assertEqual(sum(data[512::2]), 480 * 480)


class RingTests(unittest.TestCase):
    def test_new_thread_is_a_plus(self):
        def end(icon, index=0):
            threads = (("idle", "A", None), ("idle", "", icon))
            return screen.render("A", "T", "idle", index, threads).crop((453, 228, 477, 252))
        plus, mark = end(icons.PLUS), end(None)
        self.assertNotEqual(plus.tobytes(), mark.tobytes())
        self.assertGreater(plus.getpixel((7, 12))[0], 100)  # Its left arm, where a mark has nothing.
        self.assertLess(mark.getpixel((7, 12))[0], 40)
        self.assertEqual(end(icons.PLUS, 1).tobytes(), end(None, 1).tobytes())  # The marker covers it.


class NeighborTests(unittest.TestCase):
    def colors(self, count, index):
        # Give each thread its own flat color, then read them back by position.
        threads = tuple(("completed", str(i), None) for i in range(count))
        canvas = screen.Canvas()
        canvas.finish()
        with patch("screen.badge", side_effect=lambda project, icon, size:
                   screen.Image.new("RGB", (size, size), (0, 0, 40 + 20 * int(project)))):
            canvas.neighbors(98, 84, threads, index)
        light = {106: .28, 158: .5, 240: 1, 322: .5, 374: .28}
        found = {x: canvas.image.getpixel((x, 110))[2] / k for x, k in light.items()}
        return [round((v - 40) / 20) if v else None for v in found.values()]

    def test_order_stops_at_the_ends(self):
        self.assertEqual(self.colors(9, 4), [2, 3, 4, 5, 6])
        self.assertEqual(self.colors(9, 0), [None, None, 0, 1, 2])
        self.assertEqual(self.colors(9, 8), [6, 7, 8, None, None])
        self.assertEqual(self.colors(2, 1), [None, 0, 1, None, None])

    def test_changes_rebuild_the_picture(self):
        old = screen.Image.new("RGB", (480, 480), "black")
        new = old.copy()
        new.paste("white", (100, 100, 200, 300))
        new.paste("red", (479, 479, 480, 480))
        for before, after in ((old, new), (new, old), (new, new)):
            data = screen.encode_changes(before, after)
            palette = struct.unpack("<256H", data[:512])
            pixels = []
            for length, index in zip(data[512::2], data[513::2]):
                if length and index != screen.KEEP:
                    pixels += [palette[index]] * length
                else:
                    pixels += [None] * (length or index * 256)
            self.assertEqual(len(pixels), 480 * 480)
            for x, y in ((150, 200), (479, 479), (5, 5)):
                color = after.getpixel((x, y))
                expected = None if before.getpixel((x, y)) == color else {
                    (255, 255, 255): 0xffff, (255, 0, 0): 0x001f, (0, 0, 0): 0}[color]
                self.assertEqual(pixels[y * 480 + x], expected)


class LinkTests(unittest.TestCase):
    def send(self, link, number, index, key=None, count=5):
        from unittest.mock import Mock
        usb = Mock()
        threads = tuple(("completed", f"p{i}", None) for i in range(count))
        link.picture(usb, number, (key or str(index), ("P", f"T{index}", "completed", index, threads, "", 1, None)))
        data = b"".join(call.args[0] for call in usb.write.call_args_list)
        found = []
        while data:
            head, _, data = data.partition(b"\n")
            name, *values = head.decode().split()
            size = int(values[-2])
            found.append((name, values[:-2], data[:size]))
            data = data[size:]
        return found

    def test_icons_once_then_only_changes(self):
        from link import Link
        link = Link()
        self.assertEqual([m[0] for m in self.send(link, 1, 2)], ["ICON"] * 5 + ["DECK", "FULL"])
        link.shown()
        self.assertEqual(link.turn("TURN 1 7"), 1)
        deck, delta = self.send(link, 2, 3)
        self.assertEqual((delta[0], delta[1]), ("DELTA", ["1", "2"]))
        count, index, _, _, turned, snap = struct.unpack("<BBBBiB", deck[2][:9])
        self.assertEqual((count, index, turned, snap), (5, 3, 7, 0))
        self.assertLess(len(delta[2]), 4000)
        link.shown()
        # The same thread moved within the list, so the icons do not slide.
        self.assertEqual(self.send(link, 3, 1, key="3")[0][2][8], 1)
        link.reset()
        self.assertEqual(self.send(link, 4, 1)[-1][0], "FULL")


class IconTests(unittest.TestCase):
    def test_lookup_order_and_fallbacks(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self.assertIsNone(icons.find(root))
            (root / "public").mkdir()
            (root / "favicon.png").write_bytes(b"not an image")
            self.assertIsNone(icons.find(root))
            screen.Image.new("RGB", (32, 32), "red").save(root / "public/favicon.ico")
            self.assertEqual(Path(icons.find(root)[0]).name, "favicon.ico")
            # A tiny favicon gives way to a sharper one beside it.
            screen.Image.new("RGB", (180, 180), "red").save(root / "public/apple-touch-icon.png")
            self.assertEqual(Path(icons.find(root)[0]).name, "apple-touch-icon.png")
            # The icon chosen in T3 always wins.
            screen.Image.new("RGB", (16, 16), "blue").save(root / "mine.png")
            self.assertEqual(Path(icons.find(root, "mine.png")[0]).name, "mine.png")

    def test_svg_and_missing_icon_draw(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "favicon.svg"
            path.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 8 8">'
                            '<rect width="8" height="8" fill="#f00"/></svg>')
            middle = screen.badge("x", icons.find(folder)).getpixel((screen.ICON // 2, screen.ICON // 2))
            self.assertGreater(middle[0], 200)
            self.assertLess(middle[1], 60)
        for name, letters in {"t3-dial": "TD", "launchpoint": "LA", "my_big app": "MB", "x": "X", "...": "?"}.items():
            self.assertEqual(screen.letters(name), letters)
        self.assertEqual(screen.badge("...", ("/missing", 0)).size, (screen.ICON, screen.ICON))


class BridgeTests(unittest.TestCase):
    @patch("dial.secrets.randbelow", return_value=0)
    @patch("dial.open_thread")
    @patch("dial.send_frame")
    @patch("dial.frame", side_effect=lambda card: card)
    def test_turns_and_stale_press(self, encode, send, opened, random):
        import dial
        from unittest.mock import Mock
        from contextlib import redirect_stdout
        import io

        usb = Mock(in_waiting=0)
        # First frame loads. The next four are titles A through D. A late
        # press from C or a press before D is acknowledged must do nothing.
        usb.readline.side_effect = [
            b"DIAL1 0", b"ACK 2", b"ACK 3", b"TURN 1", b"ACK 4",
            b"TURN 1", b"ACK 5", b"TURN 1", b"OPEN 5", b"OPEN 6",
            b"ACK 6", b"OPEN 5", b"OPEN 6", b"ACK 7",
            EOFError(),
        ]
        pool = Mock()
        items = [item(k) for k in "ABCD"]
        pool.submit.return_value.result.return_value = items
        from itertools import count
        clock = count(0, .08)
        with patch("dial.monotonic", side_effect=lambda: next(clock)), redirect_stdout(io.StringIO()), self.assertRaises(EOFError):
            dial.run(usb, [], pool)
        self.assertEqual([call.args[2][1] for call in send.call_args_list[1:5]],
                         [t.title for t in items])
        # Each settled turn opens automatically. A press does not.
        self.assertEqual([call.args[0] for call in opened.call_args_list],
                         [items[1], items[2], items[3]])
        # Only the final, valid press opened the menu.
        pages = [c.args[2] for c in send.call_args_list if isinstance(c.args[2], dial.Page)]
        self.assertEqual([p.header for p in pages], ["Thread D"])

    @patch("dial.secrets.randbelow", return_value=0)
    @patch("dial.open_thread")
    @patch("dial.send_frame")
    @patch("dial.frame", side_effect=lambda card: card)
    def test_turning_out_of_a_menu_stays_on_the_thread(self, encode, send, opened, random):
        import dial
        from unittest.mock import Mock
        from contextlib import redirect_stdout
        from itertools import count
        import io

        usb, pool, menu = Mock(in_waiting=0), Mock(), dial.Menu()
        usb.readline.side_effect = [
            b"DIAL1 0", b"ACK 2", b"ACK 3", b"OPEN 3", b"ACK 4", *[b""] * 20,
            b"TURN -1", b"", b"TURN -1", b"ACK 5", b"", b"ACK 5", *[b""] * 40, b"TURN 1", b"ACK 6", EOFError()]
        pool.submit.return_value.result.return_value = [item(k) for k in "ABC"]
        clock = count(0, .02)
        with patch("dial.monotonic", side_effect=lambda: next(clock)), redirect_stdout(io.StringIO()), \
                self.assertRaises(EOFError):
            dial.run(usb, [], pool, menu=menu)
        cards = [c.args[2] for c in send.call_args_list[1:]]
        self.assertEqual([c.header if isinstance(c, dial.Page) else c[1] for c in cards],
                         ["Thread A"] * 4 + ["Thread B"])
        self.assertEqual([isinstance(c, dial.Page) for c in cards], [False, True, False, False, False])

    @patch("dial.secrets.randbelow", return_value=0)
    @patch("dial.send_frame")
    @patch("dial.frame", side_effect=lambda card: card)
    def test_press_and_hold(self, encode, send, random):
        import dial
        from unittest.mock import Mock
        from contextlib import redirect_stdout
        from itertools import count
        import io

        for line, expected in ((b"OPEN 3", {"talk": False}), (b"HOLD 3", {"talk": True}), (b"TAP 240 240", {})):
            usb, pool, menu = Mock(in_waiting=0), Mock(), dial.Menu()
            usb.readline.side_effect = [b"DIAL1 0", b"ACK 2", b"ACK 3", b"HOLD 2", line, EOFError()]
            pool.submit.return_value.result.return_value = [item("A")]
            clock = count(0, .08)
            with patch.object(menu, "open") as opened, patch("dial.monotonic", side_effect=lambda: next(clock)), \
                    redirect_stdout(io.StringIO()), self.assertRaises(EOFError):
                dial.run(usb, [], pool, menu=menu)
            self.assertEqual([c.kwargs for c in opened.call_args_list], [expected])

    @patch("dial.secrets.randbelow", return_value=0)
    @patch("dial.open_thread")
    @patch("dial.send_frame")
    @patch("dial.frame", side_effect=lambda card: card)
    def test_fast_turn_follows_only_last_acknowledged_card(self, encode, send, opened, random):
        import dial
        from unittest.mock import Mock
        from contextlib import redirect_stdout
        from itertools import count
        import io

        usb = Mock(in_waiting=0)
        # The third click arrives while B is still being painted. The next
        # frame is D, and the bridge must not open B or C during the spin.
        usb.readline.side_effect = [
            b"DIAL1 0", b"ACK 2", b"ACK 3", b"TURN 1", b"TURN 1", b"TURN 1",
            b"ACK 4", b"ACK 5", *([b""] * 20), EOFError(),
        ]
        pool = Mock()
        items = [item(k) for k in "ABCD"]
        pool.submit.return_value.result.return_value = items
        clock = count(0, .01)
        with patch("dial.monotonic", side_effect=lambda: next(clock)), redirect_stdout(io.StringIO()), self.assertRaises(EOFError):
            dial.run(usb, [], pool)
        opened.assert_called_once_with(items[-1])
        self.assertEqual(send.call_args_list[-1].args[2][1], "Thread D")

    @patch("dial.secrets.randbelow", return_value=0)
    @patch("dial.open_thread")
    @patch("dial.send_frame")
    @patch("dial.frame", side_effect=lambda card: card)
    def test_turn_waits_until_t3_is_in_front(self, encode, send, opened, random):
        import dial
        from unittest.mock import Mock
        from contextlib import redirect_stdout
        from itertools import count
        import io

        # On coming back to T3, the user either does nothing or chooses thread A there.
        for chosen in (None, "A"):
            opened.reset_mock()
            usb, pool, desktop = Mock(in_waiting=0), Mock(), Mock()
            items = [item(k) for k in "ABC"]
            pool.submit.return_value.result.return_value = items
            desktop.poll.return_value = None
            clock = count(0, .02)

            def lines():
                yield from (b"DIAL1 0", b"ACK 2", b"ACK 3", b"TURN 1", b"ACK 4", *[b""] * 40)
                yield from (b"TURN 1", b"ACK 5", *[b""] * 40)
                opened.assert_not_called()
                front.return_value = 1
                yield from [b""] * 20
                desktop.poll.return_value = chosen
                yield b""
                desktop.poll.return_value = None
                yield from (b"ACK 6", *[b""] * 60)
                raise EOFError

            usb.readline.side_effect = lines()
            with patch("dial.front", return_value=None) as front, redirect_stdout(io.StringIO()), \
                    patch("dial.monotonic", side_effect=lambda: next(clock)), self.assertRaises(EOFError):
                dial.run(usb, [], pool, desktop)
            self.assertEqual([c.args[0] for c in opened.call_args_list], [] if chosen else [items[2]])


class DesktopSelectionTests(unittest.TestCase):
    def test_latest_open_wins_and_echo_is_consumed_once(self):
        from contextlib import closing
        from pathlib import Path
        import sqlite3
        import tempfile
        from sessions import DesktopSelection

        items = [item("a"), item("b")]
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "state.sqlite"
            with closing(sqlite3.connect(path)) as db, closing(DesktopSelection(path)) as desktop:
                db.execute("CREATE TABLE orchestration_v2_projection_threads "
                           "(thread_id TEXT PRIMARY KEY, payload_json TEXT)")
                def visit(key, timestamp):
                    db.execute("INSERT OR REPLACE INTO orchestration_v2_projection_threads "
                               "VALUES (?, json_object('opens', json_object('openedAt', ?)))",
                               (key, timestamp))
                    db.commit()
                visit("a", 10)
                visit("b", 20)
                visit("outside", 30)
                self.assertEqual(desktop.poll(items, 1), "b")
                self.assertIsNone(desktop.poll(items, 2))
                desktop.requested("a", 3)
                visit("a", 40)
                self.assertIsNone(desktop.poll(items, 3.2))
                visit("b", 50)
                self.assertEqual(desktop.poll(items, 3.4), "b")
                visit("a", 60)
                self.assertEqual(desktop.poll(items, 3.6), "a")

    def test_follow_reaches_any_thread(self):
        b = Browser()
        b.refresh([item("a", "running"), item("b")])
        self.assertTrue(b.follow("b"))
        self.assertEqual(b.selected.id, "b")
        self.assertFalse(b.follow("missing"))
        self.assertEqual(b.selected.id, "b")

    @patch("dial.secrets.randbelow", return_value=0)
    @patch("dial.open_thread")
    @patch("dial.send_frame")
    @patch("dial.frame", side_effect=lambda card: card)
    def test_desktop_click_supersedes_pending_turn_without_feedback(self, encode, send, opened, random):
        import dial
        from unittest.mock import Mock
        from contextlib import redirect_stdout
        import io
        usb = Mock(in_waiting=0)
        usb.readline.side_effect = [b"DIAL1 0", b"ACK 2", b"ACK 3", b"TURN 1", b"ACK 4",
                                    b"ACK 5", b"", EOFError()]
        pool = Mock()
        pool.submit.return_value.result.return_value = [item(k) for k in "ABC"]
        desktop = Mock()
        desktop.poll.side_effect = ["A", None, None, "C", None, None, None]
        with redirect_stdout(io.StringIO()), self.assertRaises(EOFError):
            dial.run(usb, [], pool, desktop)
        self.assertEqual([call.args[2][1] for call in send.call_args_list[1:]],
                         ["Thread A", "Thread B", "Thread C"])
        opened.assert_not_called()
        desktop.requested.assert_not_called()
