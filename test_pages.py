from dataclasses import replace
import math
import struct
import unittest
import zlib
from unittest.mock import Mock

from PIL import ImageColor

from link import Link
from menu import Item, Page
import pages
from activity import preview
import reader
import screen

LONG = " ".join(["Compare the options and explain which one you would rather keep"] * 8)


def question(index=0, checked=(), count=3, body="Which one?"):
    items = tuple(Item(f"option {i}", f"Choice {i}", "Why", i in checked) for i in range(count))
    return Page("question", "Topic", body, items + (Item("done", "Send"),), index, "waiting")


class PageTests(unittest.TestCase):
    def send(self, link, number, page):
        usb = Mock()
        link.picture(usb, number, ("t", page))
        link.shown()
        data = b"".join(call.args[0] for call in usb.write.call_args_list)
        found = []
        while data:
            head, _, data = data.partition(b"\n")
            name, *values = head.decode().split()
            size = int(values[-2])
            self.assertEqual(int(values[-1]), zlib.crc32(data[:size]))
            found.append((name, data[:size]))
            data = data[size:]
        return found

    def test_choices_fit_the_dial(self):
        for label in ("A", "Yes", LONG, "W" * 200):
            for detail in ("", "Short", LONG):
                for boxed in (False, True):
                    for asked in (False, True):
                        mask = pages.choice(label, detail, boxed, asked)
                        wide, tall, top = struct.unpack("<HHH", mask[:6])
                        self.assertEqual(len(mask), 6 + wide * tall)
                        self.assertGreaterEqual(len(mask), 514)
                        self.assertTrue(wide <= pages.WIDE and top <= tall <= pages.TALL)
                        self.assertFalse(wide % 2 or tall % 2 or top % 2)

    def test_question_never_loses_words_silently(self):
        for text in ("Ready?", "Which database should the service use?", LONG, "x" * 300):
            face, lines, whole = pages.round_lines(text)
            self.assertEqual(whole, " ".join(lines) == text)
            if not whole:
                self.assertTrue(lines[-1].endswith("…"))

    def test_turning_sends_no_text_again(self):
        link = Link()
        first = self.send(link, 1, question(0))
        self.assertEqual([n for n, _ in first], ["TEXT"] * 4 + ["WHEEL", "FULL"])
        turned = self.send(link, 2, question(1))
        self.assertEqual([n for n, _ in turned], ["WHEEL", "DELTA"])
        # A new page enters. Turning or checking an item does not.
        entered = lambda sent: next(d for n, d in sent if n == "WHEEL")[3]
        self.assertEqual((entered(first), entered(turned)), (1, 0))
        self.assertEqual(entered(self.send(link, 3, question(1, (1,)))), 0)
        self.assertEqual(entered(self.send(link, 4, question(0, body="And then?"))), 1)

    def test_flags_mark_what_a_press_finishes(self):
        data = pages.wheel(question(0, (1,)), [5, 6, 7, 8], 0, True)
        self.assertEqual(list(data[20:]), [5, 1, 6, 3, 7, 1, 8, 4])
        data = pages.wheel(Page("menu", "T", "", (Item("back", "Back"), Item("open", "Show"))), [0, 1], 0, True)
        self.assertEqual(list(data[20:]), [0, 8, 1, 4])

    def test_pull_requests_follow_the_project_name(self):
        def card(name, *pulls):
            return screen.render(name, "Title", "idle", 0, (("idle", name, None),), pulls=pulls).crop((60, 120, 420, 150))
        def has(image, color):
            want = ImageColor.getrgb(color)
            return any(max(abs(a - b) for a, b in zip(want, p)) < 12 for p in image.get_flattened_data())
        for state, (color, *_) in screen.PULLS.items():
            self.assertTrue(has(card("Project", (7, state)), color), state)
        plain = card("Project")
        self.assertFalse(has(plain, screen.PULLS["ready"][0]))
        # A long name gives way, and nothing runs off the glass.
        many = [(n, "ready") for n in range(12340, 12349)]
        image = card("A very long project name " * 4, *many)
        self.assertTrue(has(image, screen.PULLS["ready"][0]))
        self.assertGreaterEqual(image.convert("L").point(lambda v: 255 * (v > 40)).getbbox()[0], 15)
        page = Page("menu", "Title", "", (Item("a", "A"),), project="Project", title="Actions", pulls=((12, "merged"),))
        self.assertTrue(has(pages.background(page).crop((60, 80, 420, 112)), screen.PULLS["merged"][0]))

    def test_menu_names_the_thread_above_the_choices(self):
        for title in ("Short", "A title long enough to need two whole lines", LONG, "x" * 300):
            page = Page("menu", title, "", (Item("read", "Read messages"), Item("back", "Back")), project="Project")
            top, _ = struct.unpack("<HH", pages.wheel(page, [0, 1], 0, True)[4:8])
            # The dial refuses any other place for the choices.
            self.assertFalse(top % 24 or top > 255 or top + 216 > 480)
            image = pages.background(page)
            other = pages.background(replace(page, header="Other", project="Another"))
            for area in ((200, 30, 280, 78), (100, 82, 380, 102), (80, 104, 400, 134)):  # Icon, project, title
                self.assertNotEqual(image.crop(area).tobytes(), other.crop(area).tobytes())
            # The dial paints over this area, so nothing else may be in it.
            self.assertIsNone(image.crop((52, top, 428, top + 216)).getbbox())

    def test_menu_arc_leaves_the_light_to_the_dial(self):
        items = Item("back", "Back"), Item("read", "Read messages"), Item("fork", "Fork")
        first, last = (Page("menu", "T", "", items, i, title="Actions") for i in (0, 2))
        self.assertEqual(pages.wheel(first, [0, 1, 2], 0, True)[2], pages.GAUGE)
        self.assertEqual(pages.wheel(question(0), [0, 1, 2, 3], 0, True)[2], 0)
        self.assertEqual(pages.background(first).tobytes(), pages.background(last).tobytes())
        top = 190, 10, 290, 40
        self.assertNotEqual(pages.background(first).crop(top).tobytes(),
                            pages.background(replace(first, title="Models")).crop(top).tobytes())
        # A still picture has to show the place itself.
        end = 440, 100, 480, 235
        self.assertNotEqual(screen.render_page(first).crop(end).tobytes(), screen.render_page(last).crop(end).tobytes())

    def test_result_follows_the_spinner(self):
        link = Link()
        self.assertEqual(self.send(link, 1, Page("note", "T", "Sending…"))[0][1][0], pages.BUSY)
        self.assertEqual(self.send(link, 2, Page("note", "T", "Answered", tone="completed"))[0][1][0], pages.DONE)

    def test_too_many_choices_become_a_still_picture(self):
        self.assertEqual([n for n, _ in self.send(Link(), 1, question(count=30))], ["FULL"])

    def message(self, text, index=0):
        return Page("reader", "T", text, tuple(Item(str(i), "") for i in range(reader.stops(text))), index)

    def test_message_is_sent_once_then_scrolled(self):
        link = Link()
        text = "\n\n".join(f"Paragraph {i} says something useful." for i in range(60))
        sent = self.send(link, 1, self.message(text))
        self.assertEqual([n for n, _ in sent], ["PAPER"] * 3 + ["READER", "FULL"])
        rows = b"".join(zlib.decompress(d, -15) for n, d in sent if n == "PAPER")
        self.assertEqual(rows, reader.strip(text).tobytes())
        self.assertEqual([n for n, _ in self.send(link, 2, self.message(text, 1))], ["READER", "DELTA"])

    def test_steps_enter_from_the_side_they_are_on(self):
        link = Link()
        page = lambda n, text: Page("reader", "T", text, (Item("0", ""),), 0, "running", (n, 5, 0, 1))
        entered = lambda p: next(d for n, d in self.send(link, 1, p) if n == "READER")[6]
        self.assertEqual([entered(page(0, "One")), entered(page(1, "Two")), entered(page(0, "One")),
                          entered(page(0, "One more word"))], [1, 1, 2, 0])

    def test_dial_knows_where_there_is_more(self):
        more = lambda *step: pages.scroller(Page("reader", "T", "Hi", (Item("0", ""),), 0, "running", step), 0, 0)[-2]
        self.assertEqual([more(0, 1, 0, 1), more(0, 3, 0, 1), more(1, 3, 0, 1), more(2, 3, 0, 1), more(0, 1, 1, 3)],
                         [0, 2, 3, 1, 3])

    def test_conversation_arc_has_a_stretch_for_each_message(self):
        page = lambda n, total, part=0, parts=1: Page("reader", "Claude", "Hi", (Item("0", ""),), 0, "running", (n, total, part, parts),
                                                      "agent", ("agent", "user") * (total // 2), title="Messages")
        for total in (2, 4, 40, 100, 400):
            ends = [pages.span(page(n, total)) for n in range(total)]
            self.assertEqual((ends[0][0], ends[-1][1]), (180, 360))
            for (first, last), (after, _) in zip(ends, ends[1:]):
                self.assertTrue(first < last == after)
                self.assertFalse(250 < last < 290 and abs(last - 270) < screen.title_half("Messages"))  # Not behind the title.
            pages.background(page(0, total))
        # Parts of a long message share its stretch.
        first, last = pages.span(page(1, 4))
        self.assertEqual((pages.span(page(1, 4, 0, 3))[0], pages.span(page(1, 4, 2, 3))[1]), (first, last))
        self.assertEqual(struct.unpack("<HH", pages.scroller(page(1, 4), 0, 0)[12:16]), (round(first * 10), round(last * 10)))
        # The arc is broken between two messages, and whole within one.
        image = pages.background(page(1, 4))
        at = lambda angle: sum(image.getpixel((round(240 + 225 * math.cos(math.radians(angle))), round(240 + 225 * math.sin(math.radians(angle))))))
        self.assertLess(at(first), 60)
        self.assertGreater(at((180 + first) / 2), 300)

    def test_messages_of_any_length_fit(self):
        for text in ("Done.", "x" * 5000, "word " * 9000, "```\n" + "y = 1\n" * 900 + "```", "# A\n- b\n1. c\n|d|e|"):
            found = reader.parts(text)
            for part in found:
                self.assertLessEqual(reader.layout(part)[0], reader.ROWS)
                self.assertTrue(1 <= reader.stops(part) <= 255)
                self.assertIsNotNone(reader.strip(part).getbbox())
            # Nothing is lost between the parts.
            letters = lambda x: "".join(x.replace("```", "").split())
            self.assertEqual(letters("".join(found)), letters(text))
        self.assertEqual(reader.stops("Done."), 1)

    def test_tables(self):
        text = "Prices:\n\n| Plan | Cost |\n|---|---:|\n| Free | $0 |\n| **Pro** | a \\| b |\nDone."
        self.assertEqual(reader.blocks(text), [("text", "", "Prices:"), (
            "table", (False, True), [["Plan", "Cost"], ["Free", "$0"], ["**Pro**", "a | b"]]), ("text", "", "Done.")])
        steps = reader.layout(text)[1]
        place = {part: (x, y) for x, y, part, *_ in steps if part}
        self.assertEqual(place["Free"][1], place["$0"][1])
        self.assertEqual(place["Plan"][0], place["Free"][0])
        # Too wide for a grid: each cell sits under its heading's name instead.
        wide = "|A|B|C|\n|-|-|-|\n" + f"|One|{'long ' * 60}|{'words ' * 60}|"
        self.assertTrue(all(x + face.getlength(part) <= reader.WIDTH + 1
                            for x, _, part, face, _ in reader.layout(wide)[1] if part))
        for plain in ("a | b\nc", "```\n|a|\n|-|\n```", "Title\n---", "|a|b|\n|-|"):
            self.assertFalse(reader.tables(plain.splitlines()), plain)

    def test_long_tables_repeat_their_header(self):
        head = "| Name | Size |\n|---|---|\n"
        found = reader.parts("Files\n\n" + head + "".join(f"| file{i} | {i} |\n" for i in range(400)))
        self.assertGreater(len(found), 2)
        self.assertTrue(all(head in x for x in found))
        rows = [row[0] for x in found for kind, _, v in reader.blocks(x) if kind == "table" for row in v[1:]]
        self.assertEqual(rows, [f"file{i}" for i in range(400)])
        for text in (head + f"| {'word ' * 9000} | b |", f"|{'word ' * 9000}|b|\n|-|-|", "Hi\n" + head + f"|{'x' * 40000}|b|\nBye"):
            for part in reader.parts(text):
                self.assertLessEqual(reader.layout(part)[0], reader.ROWS)

    def test_table_on_a_card(self):
        text = "Two **plans**.\n\n| Plan | Cost |\n|---|---|\n| `Free` | $0 |\n\nPick one."
        self.assertEqual(preview(text), "Two plans.\n\tPlan\tCost\n\tFree\t$0\nPick one.")
        self.assertEqual(preview("No table\nhere"), "No table here")
        for text in (text, "|a|\n|-|", "|" + "col|" * 9 + "\n|" + "-|" * 9 + "\n" + ("|" + "value|" * 9 + "\n") * 40):
            for title in ("Short", "A title long enough to need two whole lines"):
                screen.render("P", title, "completed", 0, (("completed", "P", None),), activity=(preview(text), "", ""))

    def test_markdown_is_removed(self):
        words = reader.inline("**Bold:** see [this](http://x), `code` and *more*. 2 * 3 * 4")
        self.assertEqual(" ".join(w for w, *_ in words), "Bold: see this, code and more. 2 * 3 * 4")
        self.assertEqual([w for w, strong, _ in words if strong], ["Bold:"])
        words = reader.inline("*New? Run **npx it**. Once.*")
        self.assertEqual([w for w, *_ in words], ["New?", "Run", "npx", "it", ".", "Once."])

    def test_back_to_a_thread(self):
        link = Link()
        self.send(link, 1, question())
        card = ("P", "T", "completed", 0, (("completed", "P", None),), "", 1, None)
        self.assertEqual([n for n, _ in self.send(link, 2, card)], ["ICON", "DECK", "DELTA"])


if __name__ == "__main__":
    unittest.main()
