"""Prepare menus, questions and results for the dial, which animates them itself."""
from functools import lru_cache
import math
import struct

from PIL import Image, ImageColor, ImageDraw

import reader
import screen
from screen import font, fit, paragraph

SLOTS = 24  # Choices the dial can hold. Keep these in step with firmware/wheel.h.
WIDE, TALL = 344, 160
CHECKBOX, CHECKED, COMMITS, LEAVES = 1, 2, 4, 8
GAUGE = 2  # Show choices above the current one too, and light the arc across the top.
NOTCHES = 100  # The most messages that get a notch each.
BUSY, DONE, FAILED = range(3)
ORB = {"completed": DONE, "failed": FAILED}
DETAIL = "#c9b48f"
# Who is speaking: the color of the name and marker, then of the text.
VOICES = {"agent": ("#70ceff", screen.WHITE), "user": ("#c7b5ff", "#dcd2ff"), "other": ("#8fd3b6", "#c6e6d9")}
QUESTION, GAP = 130, 5  # Middle of the question, and the space between its lines.


def animated(page):
    """True when the dial can draw this page. Others are sent as still pictures."""
    return page.kind in ("note", "reader") or page.kind in ("menu", "question") and 0 < len(page.items) <= SLOTS


def color(value):
    return screen.rgb565(*ImageColor.getrgb(value))


@lru_cache(maxsize=256)
def choice(label, detail, boxed, question):
    """Draw one choice as a mask: size, rows used by the label, then coverage."""
    width = 296 if boxed else 336
    face, rows, _ = paragraph(label, (28, 24, 21) if question else (32, 27, 23), width, 68, "Bold")
    small, more, _ = paragraph(detail, (18, 16), width, 92, "Medium") if detail else (None, [], True)
    # Even sizes keep text on whole pixels when the wheel is at rest.
    line = (face.size + 7) & ~1
    step = (small.size + 6) & ~1 if more else 0
    top, tall = line * len(rows), line * len(rows) + step * len(more)
    wide = max(24, int(max([face.getlength(x) for x in rows] + [small.getlength(x) for x in more]) + 5) & ~1)
    image = Image.new("L", (wide, tall))
    draw = ImageDraw.Draw(image)
    for i, text in enumerate(rows):
        draw.text((wide / 2, line * (i + .5)), text, font=face, anchor="mm", fill=255)
    for i, text in enumerate(more):
        draw.text((wide / 2, top + step * (i + .5)), text, font=small, anchor="mm", fill=255)
    return struct.pack("<HHH", wide, tall, top) + image.tobytes()


def choices(page):
    """The mask for each item on the page."""
    question = page.kind == "question"
    return [choice(x.label, x.detail, x.checked is not None, question) for x in page.items]


def wheel(page, slots, turned, enter):
    """Describe the wheel: its place on screen, colors, and the state of each item."""
    question = page.kind == "question"
    accent = screen.STATES[page.tone][1]
    top, focus = (192, 246) if question else screen.MENU_PLACE
    data = struct.pack("<BBBBHHiHHHH", len(page.items), page.index, 0 if question else GAUGE, enter, top, focus, turned,
                       color(accent), color(screen.TINTS[page.tone]),
                       color(DETAIL if question else accent), color(screen.WHITE))
    for item, slot in zip(page.items, slots):
        data += bytes((slot, CHECKBOX * (item.checked is not None) | CHECKED * bool(item.checked)
                       | (LEAVES if item.id == "back" else COMMITS * (item.checked is None))))
    return data


def span(page):
    """Where this part of the conversation starts and ends on the arc. Scrolling through it lights that stretch."""
    step, total, part, parts = page.step
    return tuple(screen.along(page.title, (step + n / parts) / total) for n in (part, part + 1))


def scroller(page, turned, enter):
    """Describe a message and where it is scrolled to."""
    step, total, part, parts = page.step
    more = (step > 0 or part > 0) | (step + 1 < total or part + 1 < parts) << 1  # Before, after
    first, last = (round(10 * n) for n in span(page))  # In tenths of a degree.
    return struct.pack("<HHBBBxiHHHH", reader.strip(page.body).height, reader.STEP, len(page.items), page.index,
                       enter, turned, first, last, color(VOICES[page.voice or "agent"][1]), more)


def orb(page, enter):
    return struct.pack("<BBH", ORB.get(page.tone, BUSY), enter, color(screen.STATES[page.tone][1]))


@lru_cache(maxsize=64)
def round_lines(text):
    """Wrap a question to the round glass: upper lines are shorter than lower ones."""
    for size in (27, 24, 21, 19):
        face, step = font(size, "Semibold"), size + GAP
        for count in range(1, 112 // step + 1):
            lines, words = [], text.split()
            for i in range(count):
                top = QUESTION + (i - count / 2) * step
                width, line = min(368, 2 * math.sqrt(206 ** 2 - (240 - top) ** 2)), ""
                while words and face.getlength((line + " " + words[0]).strip()) <= width:
                    line = (line + " " + words.pop(0)).strip()
                lines.append(line)
            if not words and all(lines):
                return face, lines, True
    # Too long, or one endless word. A page of its own shows long questions in full.
    if words:
        lines[-1] = fit(lines[-1] + " " + " ".join(words), face, width)
    return face, [x for x in lines if x], False


def background(page, end=360):
    """Everything on the page that stays still. The dial dims the arc itself, so only a still picture ends its light."""
    accent = screen.STATES[page.tone][1]
    c = screen.Canvas()
    header = font(20, "Semibold")
    if page.kind == "note":
        c.finish()
        face, lines, _ = paragraph(page.body, (34, 30, 26), 360, 82, "Bold")
        c.lines(290, lines, face)
        c.text(352, fit(page.header, header, 330), header, screen.MUTED)
        return c.image
    if page.kind == "reader":
        name, tint = fit(page.header, font(19, "Bold"), 170), VOICES[page.voice or "agent"][0]
        step, total, *_ = page.step
        bold, small = font(19, "Bold"), font(17, "Medium")
        place = page.place if page.place is not None else f"{step + 1} of {total}" if total > 1 else ""
        chip = bold.getlength(name) + 30
        left = 240 - (chip + (10 + small.getlength(place) if place else 0)) / 2
        # The user's name is solid, so the two sides differ by more than color.
        solid = page.voice == "user"
        c.box(left, 50, left + chip, 82, tint if solid else screen.tint(tint))
        label = font(20, "Semibold")
        if page.button:
            # Just below the text, which the dial draws down to row 408.
            half = label.getlength(page.button) / 2 + 22
            c.box(240 - half, 411, 240 + half, 446, accent)
        # More notches than this would run together. The light still shows the place.
        c.gauge(page.title, accent, end, [VOICES[v][0] for v in page.voices] if len(page.voices) <= NOTCHES else ())
        c.text(66, name, bold, screen.INK if solid else tint, left + chip / 2)
        if place:
            c.text(66, place, small, screen.MUTED, left + chip + 10 + small.getlength(place) / 2)
        if page.button:
            c.text(428, page.button, label, screen.INK)
        c.text(459 if page.button else 434, page.hint, font(14 if page.button else 15), "#626d80")
        return c.image
    if page.kind == "question":
        c.ring([accent if x.checked else screen.QUIET for x in page.items])
        c.finish()
        c.text(56, fit(page.header, header, 230), header, accent)
        face, lines, _ = round_lines(page.body)
        c.lines(QUESTION, lines, face, gap=GAP)
    else:
        c.gauge(page.title, accent)
        screen.menu_heading(c, page)
    c.text(434, page.hint, font(15), "#626d80")
    return c.image


def still(page):
    """A message as one picture, for a dial that cannot scroll it."""
    first, last = span(page)
    image = background(page, first + (last - first) * (page.index + 1) / max(1, len(page.items)))
    paper = reader.strip(page.body)
    top = min(page.index * reader.STEP, max(0, paper.height - reader.VIEW))
    part = paper.crop((0, top, reader.WIDTH, top + reader.VIEW))
    image.paste(VOICES[page.voice or "agent"][1], (72, 96), part)
    return image


def same_view(old, new):
    """True when the wheel only moved or changed in place, so nothing should enter."""
    if old and old.kind == new.kind == "reader":
        # A message that is still being written grows in place.
        return old.voice == new.voice and new.body.startswith(old.body)
    return bool(old) and (old.kind, old.header, old.body, old.tone) == (new.kind, new.header, new.body, new.tone)
