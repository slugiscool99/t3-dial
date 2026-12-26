"""Render a 480 px round session card and encode it for the ESP32."""
import math
import re
import struct
import zlib
from functools import lru_cache

from PIL import Image, ImageChops, ImageColor, ImageDraw, ImageFont

import icons

STATES = {
    "running": ("Working", "#70ceff"),
    "waiting": ("Needs input", "#ffbf62"),
    "completed": ("Finished", "#6de7b6"),
    "done": ("Done", "#6de7b6"),  # Finished, but not opened in T3 yet.
    "failed": ("Failed", "#ff786e"),
    "interrupted": ("Stopped", "#c7b5ff"),
    "idle": ("Idle", "#a6afc9"),
}
WHITE = "#f7f8ff"
MUTED = "#a4adbf"
TEXT = "#c3cad8"
BLACK = "#000000"
INK = "#071021"
QUIET = "#4d586b"
# Threads worth spotting from across the desk.
LIVE = ("running", "waiting", "failed", "done")
SCALE = 3
ICON = 84
ICON_ROW = 64, 84  # Size on a card, and height of the middle.
# Icons by distance from the current thread: share of the full size, distance
# from the middle, drop and brightness. The last one has faded out.
# Keep in step with firmware/deck.h.
PLACES = ((1, 0, 0, 1), (.6, .98, .1, .5), (.4, 1.6, .31, .28), (.3, 1.85, .4, 0))
TITLE_WIDTH = 350
# The choices of a menu: the top of their area, and the middle of the current one.
# The dial needs the top to be a multiple of 24. The area is 216 high.
GAUGE_DIM = 13 / 32  # Keep in step with Wheel::DIM in firmware/wheel.h.
MENU_PLACE = 144, 244
RIM = 215     # Radius of the status along the bottom edge.
INSIDE = 194  # Text within this radius stays clear of the status.
REACH = 58    # Furthest the status goes from the bottom, in degrees.


def tint(color):
    return "#" + "".join(f"{int(color[i:i+2], 16) // 5:02x}" for i in (1, 3, 5))


TINTS = {state: tint(color) for state, (_, color) in STATES.items()}


@lru_cache
def font(size, weight="Medium", family="SFNS"):
    face = ImageFont.truetype(f"/System/Library/Fonts/{family}.ttf", size)
    face.set_variation_by_name(weight)
    return face


def title_half(title):
    """Half the angle that a title takes up along the top."""
    return math.degrees(font(20, "Semibold").getlength(title) / RIM) / 2


def along(title, share):
    """The angle at a share of the arc's length, not counting the opening for its title."""
    if share <= 0 or share >= 1:
        return 360 if share > 0 else 180
    side = 84 - title_half(title)  # The arc on each side of the title, which has 5 degrees around it.
    at = share * side * 2
    return 181 + at if at <= side else 359 - (side * 2 - at)


def fit(text, face, width):
    if face.getlength(text) <= width:
        return text
    while text and face.getlength(text + "…") > width:
        text = text[:-1]
    return text.rstrip() + "…"


def wrap(text, face, width):
    lines = [""]
    for word in text.split():
        trial = (lines[-1] + " " + word).strip()
        if lines[-1] and face.getlength(trial) > width:
            lines.append(word)
        else:
            lines[-1] = trial
    return lines


def share(wants, room):
    """Fit widths into the room by narrowing only the widest ones."""
    widths, left = [0] * len(wants), len(wants)
    for i in sorted(range(len(wants)), key=lambda i: wants[i]):
        widths[i] = min(wants[i], room / left)
        room, left = room - widths[i], left - 1
    return widths


def balance(text, face, lines, most):
    """Even out the lines so no word is stranded on the last one."""
    for width in range(most // 2, most, 8):
        even = wrap(text, face, width)
        if len(even) == len(lines) and all(face.getlength(x) <= width for x in even):
            return even
    return lines


def title_lines(text):
    for size in (40, 36, 32):
        face = font(size, "Bold")
        lines = wrap(text, face, TITLE_WIDTH)
        if len(lines) <= 2 and all(face.getlength(x) <= TITLE_WIDTH for x in lines):
            break
    if len(lines) > 3:
        lines[2] += "…"
    else:
        lines = balance(text, face, lines, TITLE_WIDTH)
    return face, [fit(line, face, TITLE_WIDTH) for line in lines[:3]]


@lru_cache(maxsize=512)
def badge(project, icon, size=ICON):
    """Draw the project icon, or its initial on a color derived from its name."""
    big = size * SCALE
    image = icons.load(icon) if icon else None
    if image:
        color = icons.tile_color(image)
        tile = Image.new("RGBA", (big, big), color or BLACK)
        room = round(big * .68) if color else big
        zoom = room / max(image.size)
        art = image.resize([max(1, round(n * zoom)) for n in image.size], Image.Resampling.LANCZOS)
        tile.alpha_composite(art, ((big - art.width) // 2, (big - art.height) // 2))
    else:
        hue = zlib.crc32(project.encode()) % 360
        tile = Image.new("RGBA", (big, big), f"hsl({hue}, 45%, 38%)")
        initial = next((c for c in project if c.isalnum()), "?").upper()
        ImageDraw.Draw(tile).text((big / 2, big / 2), initial, font=font(big * 11 // 20, "Bold"),
                                  anchor="mm", fill=WHITE)
    mask = Image.new("L", (big, big))
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, big - 1, big - 1), big * .235, fill=255)
    flat = Image.new("RGB", (big, big), BLACK)
    flat.paste(tile.convert("RGB"), mask=mask)
    # A faint edge keeps black icons from dissolving into the background.
    ImageDraw.Draw(flat).rounded_rectangle((0, 0, big - 1, big - 1), big * .235,
                                           outline="#303a4a", width=SCALE)
    return flat.resize((size, size), Image.Resampling.LANCZOS)


@lru_cache(maxsize=64)
def corners(size):
    mask = Image.new("L", (size * SCALE, size * SCALE))
    edge = size * SCALE - 1
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, edge, edge), size * SCALE * .235, fill=255)
    return mask.resize((size, size), Image.Resampling.LANCZOS)


class Canvas:
    """Draw shapes oversized, then shrink them for smooth edges before adding text."""

    def __init__(self, image=None):
        self.image = image or Image.new("RGB", (480 * SCALE, 480 * SCALE), BLACK)
        self.draw = ImageDraw.Draw(self.image)

    def box(self, x0, y0, x1, y1, color, radius=None):
        self.draw.rounded_rectangle([n * SCALE for n in (x0, y0, x1, y1)],
                                    (radius or (y1 - y0) / 2) * SCALE, fill=color)

    def dot(self, x, y, r, color):
        self.draw.ellipse([n * SCALE for n in (x - r, y - r, x + r, y + r)], fill=color)

    def arc(self, start, end, radius, width, color):
        edge = (radius + width / 2) * SCALE
        middle = 240 * SCALE
        self.draw.arc((middle - edge, middle - edge, middle + edge, middle + edge), start, end,
                      fill=color, width=round(width * SCALE))
        for angle in (start, end):
            self.dot(240 + math.cos(math.radians(angle)) * radius,
                     240 + math.sin(math.radians(angle)) * radius, width / 2, color)

    def ring(self, colors, index=None, accent=None):
        """One mark per item, clockwise across the top from 9 to 3 o'clock.

        A mark without a color is a plus, for the card that starts a thread.
        Without an index, leave out the large marker. The dial draws and moves it.
        """
        count = len(colors)
        self.arc(180, 360, 225, 2, "#1c222e")
        step = 180 / max(count - 1, 1)
        half = min(3.5, max(0, step * .34 - 1))
        width = 7 if step > 3.5 else 4
        for i, color in enumerate(colors):
            angle = 180 + (i * step if count > 1 else 90)
            if color is None:
                # Small enough for the large marker to cover it.
                x, y = (240 + turn(math.radians(angle)) * 225 for turn in (math.cos, math.sin))
                self.dot(x, y, 9, BLACK)  # Break the line behind it.
                self.box(x - 6, y - 1.25, x + 6, y + 1.25, MUTED)
                self.box(x - 1.25, y - 6, x + 1.25, y + 6, MUTED)
                continue
            self.arc(angle - half, angle + half, 225, width, color)
        if count and index is not None:
            angle = 180 + (index * step if count > 1 else 90)
            self.arc(angle - 3, angle + 3, 225, 14, accent)

    def rails(self, gap, accent):
        """Close the ring on both sides of the status, fading out toward the top half."""
        rgb = ImageColor.getrgb(accent)
        for i in range(24):
            near, far = (gap + (82 - gap) * n / 24 for n in (i, i + 1))
            color = tuple(round(v * (1 - i / 24) ** 1.5 * .8) for v in rgb)
            for start, end in ((90 + near, 90 + far), (90 - far, 90 - near)):
                edge = (225 + 1.5) * SCALE
                box = [240 * SCALE - edge] * 2 + [240 * SCALE + edge] * 2
                self.draw.arc(box, start, end + .2, fill=color, width=3 * SCALE)

    def neighbors(self, y, size, threads, position):
        """Show the current project between the ones a turn would bring up."""
        near = [(i - position, t) for i, t in enumerate(threads) if abs(i - position) < 3]
        for offset, (_, project, icon) in sorted(near, key=lambda n: -abs(n[0])):
            step = min(int(abs(offset)), 2)
            scale, x, drop, light = (a + (b - a) * (abs(offset) - step)
                                     for a, b in zip(PLACES[step], PLACES[step + 1]))
            side = round(size * scale)
            image = badge(project, icon, side)
            image = Image.blend(Image.new("RGB", image.size), image, light)
            x = 240 + math.copysign(size * x, offset) - side / 2
            self.image.paste(image, (round(x), round(y + size * drop - side / 2)), corners(side))

    def finish(self):
        self.image = self.image.resize((480, 480), Image.Resampling.LANCZOS)
        self.draw = ImageDraw.Draw(self.image)

    def text(self, y, value, face, color=WHITE, x=240):
        self.draw.text((x, y), value, font=face, anchor="mm", fill=color)

    def lines(self, y, lines, face, color=WHITE, gap=6, x=240):
        for i, line in enumerate(lines):
            self.text(y + (i - (len(lines) - 1) / 2) * (face.size + gap), line, face, color, x)

    def gauge(self, title, accent, end=360, marks=()):
        """An arc across the top around a title, lit from the left up to an angle.

        The dial dims the rest itself, so that the light follows the knob.
        Marks are the colors of equal parts of the arc, with a notch between them.
        """
        half, dark = title_half(title), shade(accent, GAUGE_DIM)
        edges = [along(title, i / len(marks)) for i in range(len(marks) + 1)] if marks else [180, 360]
        for color, first, last in zip(marks or (accent,), edges, edges[1:]):
            for start, stop in ((181, 270 - half - 5), (270 + half + 5, 359)):
                start, stop = max(start, first), min(stop, last)
                if stop > start:
                    self.arc(start, stop, 225, 4, shade(color, GAUGE_DIM))
                    if end > start:
                        self.arc(start, min(stop, end), 225, 4, color)
        # Narrower when there are many, so that they never take over the arc.
        width = min(5, math.radians(edges[1] - edges[0]) * 225 * .4)
        for angle in edges[1:-1]:
            x, y = math.cos(math.radians(angle)), math.sin(math.radians(angle))
            self.draw.line([(240 + r * n) * SCALE for r in (218, 232) for n in (x, y)], BLACK, round(width * SCALE))
        self.finish()
        across = 2 * half / max(1, len(title))
        self.curve([(x, accent if 270 - half + across * (i + .5) <= end else dark) for i, x in enumerate(title)], 20, top=True)

    def curve(self, runs, size, radius=RIM, top=False):
        """Write along the bottom of the glass, or the top, left to right. Runs are (text, color)."""
        face, big, side = font(size, "Semibold"), font(size * SCALE, "Semibold"), size * 2
        center, way = (270, 1) if top else (90, -1)
        angle = center - way * math.degrees(sum(face.getlength(text) for text, _ in runs) / radius) / 2
        for text, color in runs:
            for i, letter in enumerate(text):
                # Measure up to each letter, so that kerning is kept.
                middle = face.getlength(text[:i + 1]) - face.getlength(letter) / 2
                at = angle + way * math.degrees(middle / radius)
                tile = Image.new("L", (side * SCALE, side * SCALE))
                ImageDraw.Draw(tile).text((side * SCALE / 2, side * SCALE / 2), letter, font=big, anchor="mm", fill=255)
                # Include the exact position, not only the whole pixel, or letters jitter.
                x = 240 + math.cos(math.radians(at)) * radius - side / 2
                y = 240 + math.sin(math.radians(at)) * radius - side / 2
                shift = (x - math.floor(x)) * SCALE, (y - math.floor(y)) * SCALE
                tile = tile.rotate(center - at, Image.Resampling.BICUBIC, translate=tuple(map(round, shift)))
                tile = tile.resize((side, side), Image.Resampling.BOX)
                self.image.paste(color, (math.floor(x), math.floor(y)), tile)
            angle += way * math.degrees(face.getlength(text) / radius)


def render(project, title, state, index, threads, notice="", number=None, icon=None,
           activity=None, pulls=()):
    """Draw one thread. Each entry in threads is its (state, project, icon).

    Current firmware draws the icons itself, so they can follow the knob.
    """
    image = background(project, title, state, index, threads, notice, activity, pulls).copy()
    size, y = ICON_ROW
    c = Canvas(image)
    if threads:
        c.neighbors(y, size, threads, index)
    else:
        c.neighbors(y, size, ((state, project, icon),), 0)
    return image


@lru_cache(maxsize=4)
def background(project, title, state, index, threads, notice, activity, pulls=(), marker=True):
    """Everything but the icons, kept so that moving them stays fast."""
    label, accent = STATES.get(state, STATES["idle"])
    count = len(threads)
    message, step, detail = activity or ("", "", "")
    step = step or label
    c = Canvas()
    # Only threads that are live, broken or not yet seen get a color.
    c.ring([None if t[2] == icons.PLUS else STATES[t[0]][1] if t[0] in LIVE else QUIET for t in threads],
           index if marker else None, accent)
    # Only a thread that needs you or has news gets a solid label.
    pill = state in ("waiting", "failed", "done") and not notice
    face = font(20, "Semibold")
    if notice:
        runs = [(notice, WHITE)]
    elif not count:
        runs = []
    elif pill:
        runs = [(label, INK)] + ([(" " * 7 + detail, MUTED)] if detail else [])
    else:
        runs = [(step, accent)]
        room = math.radians(REACH * 2) * RIM - face.getlength(step + "  ")
        if detail:
            runs.append(("  " + fit(detail, face, room), MUTED))
    if runs:
        half = math.degrees(sum(face.getlength(text) for text, _ in runs) / RIM) / 2
        if pill:
            c.arc(90 + half - math.degrees(face.getlength(label) / RIM), 90 + half, RIM, 34, accent)
        c.rails(half + (9 if pill else 5), accent)
    c.finish()
    c.curve(runs, 20)
    project_line(c, 136, project, pulls, font(20, "Semibold"), 320)
    if not count:
        # Nothing to turn through yet, only news about the helper itself.
        face, lines = title_lines(title)
        c.lines(239, lines, face, gap=5)
        return c.image
    # One size and place for each kind of text, so nothing jumps between threads.
    face, lines, whole = paragraph(title, (28,), 370, 68, "Bold")
    if whole:
        lines = balance(title, face, lines, 370)
    c.lines(152 + len(lines) * 16, lines, face, gap=4)
    if message:
        written(c, message, 164 + len(lines) * 32)
    return c.image


def written(c, message, top, bottom=408):
    """Draw the start of a message, and its table if it has one. See activity.preview()."""
    lines = message.split("\n")
    rows = [x[1:].split("\t") for x in lines if x.startswith("\t")]
    before = "" if lines[0].startswith("\t") else lines[0]
    face = font(21)
    step = face.size + 6
    if before:
        found = round_lines(before, face, top, top + 2 * step if rows else bottom)
        c.lines(top + len(found) * step / 2, found, face, TEXT)
        top += len(found) * step + 6
    if not rows:
        return
    top = small_table(c, rows, top, bottom)
    after = "" if lines[-1].startswith("\t") or len(lines) == 1 else lines[-1]
    if after and top + step <= bottom:
        found = round_lines(after, face, top, bottom)
        c.lines(top + len(found) * step / 2, found, face, TEXT)


def small_table(c, rows, top, bottom):
    """Draw as much of a table as fits, one line per row. Return the height below it."""
    tall, gap = 25, 16
    fits = max(2, int((bottom - 30 - top) // tall))
    shown = rows[:fits]
    end = top + len(shown) * tall
    far = max(abs(top - 240), abs(end - 240))
    room = min(364, 2 * math.sqrt(INSIDE ** 2 - far ** 2))
    head, face, first = font(16, "Semibold"), font(18), font(18, "Semibold")
    looks = [[(head, MUTED)] * len(rows[0])] + [[(first, WHITE)] + [(face, TEXT)] * (len(rows[0]) - 1)] * len(shown)
    count = len(rows[0])
    while True:
        # Leave out the last columns when there are too many to read.
        wants = [max(looks[i][n][0].getlength(row[n]) for i, row in enumerate(shown)) for n in range(count)]
        widths = share(wants, room - gap * (count - 1))
        if count == 1 or all(w >= min(want, 64) for w, want in zip(widths, wants)):
            break
        count -= 1
    total = sum(widths) + gap * (count - 1)
    for i, row in enumerate(shown):
        x = 240 - total / 2
        for value, wide, (look, color) in zip(row, widths, looks[i]):
            c.draw.text((x, top + i * tall + tall / 2 - 1), fit(value, look, wide + 1), font=look, anchor="lm", fill=color)
            x += wide + gap
        if not i:
            c.draw.line((240 - total / 2, top + tall - 1, 240 + total / 2, top + tall - 1), fill="#36404f")
    if len(rows) > len(shown):
        left = len(rows) - len(shown)
        c.text(end + 12, f"+{left} more row{'s' if left > 1 else ''}", font(16, "Semibold"), MUTED)
        return bottom
    return end + 6


def round_lines(text, face, top, bottom):
    """Wrap text to the round glass between two heights."""
    step, words, lines = face.size + 6, text.split(), []
    for i in range(int((bottom - top) // step)):
        y = top + i * step
        far = max(abs(y - 240), abs(y + step - 240))
        width, line = min(380, 2 * math.sqrt(INSIDE ** 2 - far ** 2)), ""
        while words and face.getlength((line + " " + words[0]).strip()) <= width:
            line = (line + " " + words.pop(0)).strip()
        if words and not line:
            # Break a path or link that is wider than the whole line.
            cut = next(n for n in range(len(words[0]), 0, -1) if n == 1 or face.getlength(words[0][:n]) <= width)
            line, words[0] = words[0][:cut], words[0][cut:]
        if line:
            lines.append(line)
    if words:
        last = lines[-1].rstrip(".,;: ")
        while face.getlength(last + "…") > width:
            last = last[:-1]
        lines[-1] = last + "…"
    return lines


def paragraph(text, sizes, width, room, weight="Semibold"):
    """Wrap text at the largest size that fits. Return (face, lines, whole)."""
    for size in sizes:
        face = font(size, weight)
        lines = wrap(text, face, width)
        limit = room // (size + 6)
        if len(lines) <= limit and all(face.getlength(x) <= width for x in lines):
            return face, lines, True
    whole = len(lines) <= limit
    if not whole:
        lines[limit - 1] = lines[limit - 1].rstrip(".,;: ") + "…"
    return face, [fit(x, face, width) for x in lines[:limit]], whole


def shade(value, light):
    return "#" + "".join(f"{round(n * light):02x}" for n in ImageColor.getrgb(value))


# How each state of a pull request looks. The shapes are Lucide's, on a grid of 24: circles, then lines.
FORK = ((18, 18, 3), (6, 6, 3)), (((6, 9), (6, 21)),)
PULLS = {
    "ready": ("#6de7b6", FORK[0], FORK[1] + (((13, 6), (16, 6), (17.4, 6.6), (18, 8), (18, 15)),)),
    "draft": (MUTED, FORK[0], FORK[1] + (((18, 5), (18, 6)), ((18, 10), (18, 11)))),
    "pending": ("#ffbf62", ((12, 12, 10),), (((12, 6), (12, 12), (16, 14)),)),
    "broken": ("#ff786e", ((12, 12, 10),), (((9, 9), (15, 15)), ((15, 9), (9, 15)))),
    "merged": ("#b794ff", FORK[0], FORK[1] + (tuple(
        (15 - 9 * math.cos(math.radians(a)), 9 + 9 * math.sin(math.radians(a))) for a in range(0, 91, 10)),)),
}


@lru_cache(maxsize=32)
def pull_icon(state, size):
    """Draw the icon for a pull request as a mask."""
    big = size * 8
    unit, mask = big / 24, Image.new("L", (big, big))
    draw, wide = ImageDraw.Draw(mask), 2.5 * big / 24
    _, circles, lines = PULLS[state]
    for x, y, r in circles:
        r += 1.25
        draw.ellipse([n * unit for n in (x - r, y - r, x + r, y + r)], outline=255, width=round(wide))
    for line in lines:
        draw.line([(x * unit, y * unit) for x, y in line], fill=255, width=round(wide), joint="curve")
        for x, y in (line[0], line[-1]):
            draw.ellipse([x * unit - wide / 2, y * unit - wide / 2, x * unit + wide / 2, y * unit + wide / 2], fill=255)
    return mask.resize((size, size), Image.Resampling.LANCZOS)


def project_line(c, y, project, pulls, face, width):
    """Name the project, then its thread's pull requests as (number, state). A long name gives way to them."""
    side, space = round(face.size * .9), round(face.size * .5)
    for shown in range(min(3, len(pulls)), -1, -1):
        more = f"+{len(pulls) - shown}" if len(pulls) > shown else ""
        texts = [(state, f"#{number}") for number, state in pulls[:shown]] + ([(None, more)] if more else [])
        wide = sum(space + (side + 3) * bool(state) + face.getlength(text) for state, text in texts)
        if shown < 2 or width - wide >= min(face.getlength(project), width * .4):
            break
    project = fit(project, face, width - wide)
    x = 240 - (face.getlength(project) + wide) / 2
    for state, text in [(None, project)] + texts:
        color = PULLS[state][0] if state else MUTED
        if state:
            c.image.paste(color, (round(x), round(y - side / 2)), pull_icon(state, side))
            x += side + 3
        long = face.getlength(text)
        c.text(y, text, face, color, x + long / 2)
        x += long + space


def menu_heading(c, page):
    """Name the thread in less room than its card does, to leave more for the choices."""
    c.neighbors(66, 40, ((page.tone, page.project, page.icon),), 0)
    project_line(c, 98, page.project, page.pulls, font(17, "Semibold"), 270)
    face, lines, _ = paragraph(page.header, (25, 23, 21), 316, 32, "Bold")
    c.text(122, lines[0], face)


def render_page(page):
    if page.kind == "reader":
        from pages import still
        return still(page)
    accent = STATES[page.tone][1]
    c = Canvas()
    small, header = font(18, "Medium"), font(20, "Semibold")
    if page.kind == "note":
        c.arc(0, 360, 225, 3, accent)
        c.finish()
        c.text(150, fit(page.header, header, 330), header, MUTED)
        face, lines, _ = paragraph(page.body, (40, 34, 28), 360, 130, "Bold")
        c.lines(240, lines, face)
        return c.image

    items, index = page.items, page.index
    item = items[index]
    if not page.title:
        c.ring([accent if x.checked else QUIET for x in items], index, accent)
    if page.kind == "menu":
        middle = MENU_PLACE[1]
        c.box(44, middle - 40, 436, middle + 40, TINTS[page.tone], 30)
        c.gauge(page.title, accent, 180 + 180 * (index + 1) / len(items))
        menu_heading(c, page)
        if item.detail:
            c.text(middle - 14, fit(item.label, font(32, "Bold"), 350), font(32, "Bold"))
            c.text(middle + 20, fit(item.detail, small, 350), small, accent)
        else:
            c.text(middle, fit(item.label, font(32, "Bold"), 350), font(32, "Bold"))
        # Show the neighbors so the list reads as something to turn through.
        for offset, y in ((-1, middle - 62), (1, middle + 62)):
            if 0 <= index + offset < len(items):
                c.text(y, fit(items[index + offset].label, font(24), 330), font(24), "#7f899c")
        if index + 2 < len(items):
            c.text(middle + 94, fit(items[index + 2].label, font(20), 280), font(20), "#4d586b")
    elif page.kind == "question":
        c.box(44, 226, 436, 352, TINTS[page.tone], 30)
        if item.checked is not None:
            c.dot(78, 289, 14, accent)
            if not item.checked:
                c.dot(78, 289, 11, TINTS[page.tone])
        c.finish()
        c.text(72, fit(page.header, header, 250), header, accent)
        face, lines, _ = paragraph(page.body, (26, 23, 20, 18), 356, 124)
        c.lines(154, lines, face)
        x, width = (258, 300) if item.checked is not None else (240, 350)
        label, rows, _ = paragraph(item.label, (28, 24, 21), width, 66, "Bold")
        detail, more, _ = paragraph(item.detail, (18, 16), width, 48, "Medium") if item.detail else (small, [], 1)
        tall = len(rows) * (label.size + 6) + len(more) * (detail.size + 6)
        top = 289 - tall / 2
        c.lines(top + len(rows) * (label.size + 6) / 2, rows, label, x=x)
        c.lines(289 + tall / 2 - len(more) * (detail.size + 6) / 2, more, detail, "#c9b48f", x=x)
        if item.checked:
            c.draw.line((71, 289, 76, 294, 85, 283), fill=INK, width=3, joint="curve")
        c.text(382, f"{index + 1} of {len(items)}", small, MUTED)
    elif page.kind == "text":
        wide = font(21, "Semibold").getlength(item.label) + 48
        c.box(240 - wide / 2, 338, 240 + wide / 2, 380, accent)
        c.finish()
        c.text(82, fit(page.header, header, 290), header, accent)
        if page.body:
            face, lines, _ = paragraph(page.body, (26, 23, 20, 18), 372, 220, "Medium")
            c.lines(215, lines, face)
        c.text(359, item.label, font(21, "Semibold"), INK)
        if len(items) > 2:
            c.text(404, f"{index + 1} of {len(items)}", small, MUTED)
    c.text(432 if page.kind == "text" else 414, page.hint, font(16), "#626d80")
    return c.image


def rgb565(r, g, b):
    return (b >> 3) << 11 | (g >> 2) << 5 | r >> 3


def palette(indexed):
    rgb = indexed.getpalette()
    colors = [rgb565(r, g, b) for r, g, b in zip(rgb[::3], rgb[1::3], rgb[2::3])]
    return bytearray(struct.pack("<256H", *(colors + [0] * (256 - len(colors)))))


def encode(image, colors=256):
    indexed = image.quantize(colors=colors, method=Image.Quantize.FASTOCTREE)
    data = palette(indexed)
    raw = indexed.tobytes()
    for run in re.finditer(rb"(.)\1{0,254}", raw, re.DOTALL):
        data.append(run.end() - run.start())
        data.append(raw[run.start()])
    return data


KEEP = 255


def encode_changes(old, new):
    """Encode only the pixels of new that differ from old."""
    channels = ImageChops.difference(old, new).split()
    same = ImageChops.lighter(ImageChops.lighter(channels[0], channels[1]), channels[2])
    same = same.point([255] + [0] * 255)
    changed = new.copy()
    changed.paste(BLACK, mask=same)
    indexed = changed.quantize(colors=64, method=Image.Quantize.FASTOCTREE)
    data = palette(indexed)
    raw = Image.frombytes("L", new.size, indexed.tobytes())
    raw.paste(KEEP, mask=same)
    raw = raw.tobytes()
    for run in re.finditer(rb"(.)\1*", raw, re.DOTALL):
        length, index = run.end() - run.start(), raw[run.start()]
        if index == KEEP:
            # A zero length skips 256 pixels at a time.
            while length >= 256:
                blocks = min(length // 256, 255)
                data += bytes((0, blocks))
                length -= blocks * 256
        while length:
            part = min(length, 255)
            data += bytes((part, index))
            length -= part
    return data
