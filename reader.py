"""Lay out an agent's message as one tall strip that the dial scrolls."""
from functools import lru_cache
import math
import re

from PIL import Image, ImageDraw

from screen import font, share

# Keep these in step with struct Reader in firmware/wheel.h.
WIDTH, VIEW, ROWS = 336, 312, 4096
STEP = 72       # Rows per click, about three lines.
MARGIN = 14     # The first and last lines sit clear of the fade at the edges.


def cells(line):
    """Split one line of a Markdown table."""
    line = re.sub(r"(?<!\\)\|$", "", line.strip().removeprefix("|"))
    return [re.sub(r"<br\s*/?>", " ", x).replace("\\|", "|").strip() for x in re.split(r"(?<!\\)\|", line)]


def tables(lines):
    """Find the Markdown tables. Return {first line: line after the last}."""
    found, code, i = {}, False, 0
    while i < len(lines) - 1:
        if lines[i].strip().startswith("```"):
            code = not code
        elif (not code and "|" in lines[i] and re.fullmatch(r"\s*\|?(\s*:?-+:?\s*\|)*\s*(:?-+:?)?\s*", lines[i + 1])
              and "-" in lines[i + 1] and len(cells(lines[i])) == len(cells(lines[i + 1]))):
            end = i + 2
            while end < len(lines) and "|" in lines[end] and not lines[end].strip().startswith("```"):
                end += 1
            found[i] = end
            i = end
            continue
        i += 1
    return found


def table(lines):
    """Read a table's lines. Return (whether each column is right-aligned, rows with the header first)."""
    head = cells(lines[0])
    right = tuple(x.endswith(":") and not x.startswith(":") for x in cells(lines[1]))
    return right, [head] + [(cells(x) + [""] * len(head))[:len(head)] for x in lines[2:]]


def blocks(text):
    """Split Markdown into (kind, marker, text) blocks. A table has its columns and rows instead."""
    found, code, joining = [], False, False
    lines = text.splitlines()
    grids, skip = tables(lines), 0
    for i, raw in enumerate(lines):
        if i < skip:
            continue
        if i in grids:
            skip, joining = grids[i], False
            found.append(("table", *table(lines[i:skip])))
            continue
        line = raw.strip()
        if line.startswith("```"):
            code, joining = not code, False
            continue
        if code:
            found.append(("code", "", raw.rstrip() or " "))
            continue
        if not line or re.fullmatch(r"[-*_ ]{3,}|\|?[\s:|-]*-{2,}[\s:|-]*", line):
            joining = False
            continue
        heading = re.match(r"#{1,6}\s+(.*)", line)
        bullet = re.match(r"([-*+]|\d+[.)])\s+(.*)", line)
        if heading:
            found.append(("heading", "", heading[1].replace("**", "")))
        elif bullet:
            found.append(("item", "•" if bullet[1] in "-*+" else bullet[1], bullet[2]))
        elif line.startswith("|"):
            found.append(("item", "", "  ·  ".join(x.strip() for x in line.strip("|").split("|") if x.strip())))
        elif joining:
            kind, mark, before = found[-1]
            found[-1] = kind, mark, before + " " + line
            continue
        else:
            found.append(("text", "", re.sub(r"^>\s*", "", line)))
        joining = not heading
    return found


def inline(text):
    """Return (word, bold) pairs without the Markdown."""
    text = re.sub(r"!\[([^\]]*)\]\([^)]*\)", lambda m: f"[Image: {m[1]}]" if m[1] else "[Image]", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"(?<![*\w])\*(?=[^\s*])([^*]*[^\s*])\*(?![*\w])", r"\1", text)  # Italics
    # The system font has no color emoji.
    text = re.sub("[\U0001f000-\U0001faff\ufe0f\u200d]", "", text.replace("✅", "✓").replace("❌", "✗"))
    words = []
    for i, part in enumerate(re.split(r"\*\*|__(?=\S)|(?<=\S)__", text)):
        glued = i and words and part[:1].strip() and not ended
        for n, word in enumerate(part.replace("`", "").split()):
            word = re.sub(r"^\*(?=\w)|(?<=[\w.,!?)])\*$", "", word)  # Italics around bold text
            # Punctuation right after bold text stays on the same line as it.
            words.append((word, bool(i % 2), bool(glued and n == 0)))
        if part:
            ended = part[-1:].isspace()
    return words


def pieces(text, face, width):
    """Break a word that is wider than a line."""
    while len(text) > 1:
        # No more than this many characters can fit, so measure only those.
        low, high = 1, min(len(text), width // 3)
        if high == len(text) and face.getlength(text) <= width:
            break
        while low < high:
            middle = (low + high + 1) // 2
            if face.getlength(text[:middle]) <= width:
                low = middle
            else:
                high = middle - 1
        yield text[:low]
        text = text[low:]
    if text:
        yield text


def flow(text, plain, bold, width):
    """Wrap text. Return its lines, each a list of (x, part, face, whether it is bold)."""
    lines, x, space = [[]], 0, plain.getlength(" ")
    for word, strong, glued in inline(text):
        face = bold if strong else plain
        for n, part in enumerate(pieces(word, face, width)):
            wide = face.getlength(part)
            gap = 0 if glued or not x else space
            if n or x + gap + wide > width:
                x, gap = 0, 0
                if lines[-1]:
                    lines.append([])
            lines[-1].append((x + gap, part, face, strong))
            x += gap + wide
    return lines


def length(line):
    return line[-1][0] + line[-1][2].getlength(line[-1][1]) if line else 0


def columns(rows, plain, bold, gap):
    """Return a width for each column, or None if the table is too wide to read as a grid."""
    wants, needs = [], []
    for n, column in enumerate(zip(*rows)):
        wide = [length(line) for i, x in enumerate(column) for line in flow(x, plain if i else bold, bold, 9999)]
        words = [bold.getlength(w) for x in column for w, *_ in inline(x)]
        wants.append(max(wide))
        needs.append(min(max(words, default=0), wants[-1]))
    room = WIDTH - gap * (len(wants) - 1)
    if sum(needs) > room:
        return None
    # Every column fits its longest word. The rest of the room goes to the ones that wrap.
    fixed = {}
    while True:
        rest = [i for i in range(len(wants)) if i not in fixed]
        widths = dict(zip(rest, share([wants[i] for i in rest], room - sum(fixed.values()))))
        tight = {i: needs[i] for i in rest if widths[i] < needs[i]}
        if not tight:
            break
        fixed |= tight
    widths = [math.ceil(fixed.get(i, widths.get(i, 0))) for i in range(len(wants))]
    tall = max(len(flow(x, plain, bold, w)) for row in rows for x, w in zip(row, widths))
    return widths if tall <= 4 else None


def grid(right, rows, y):
    """Lay out a table at a height. Return (height below it, drawing steps)."""
    steps = []
    for size, gap in ((17, 16), (15, 11)):
        plain, bold, line = font(size, "Medium"), font(size, "Bold"), size + 6
        widths = columns(rows, plain, bold, gap)
        if widths:
            break
    if widths:
        total = sum(widths) + gap * (len(widths) - 1)
        for n, row in enumerate(rows):
            if n:
                steps.append((0, y + 4, None, total, 110 if n == 1 else 45))
                y += 10
            x, most = 0, 1
            for value, wide, end in zip(row, widths, right):
                found = flow(value, plain if n else bold, bold, wide)
                for i, words in enumerate(found):
                    shift = x + (wide - length(words) if end else 0)
                    steps += [(shift + at, y + i * line, part, face, 170 if not n else 255 if strong else 215)
                              for at, part, face, strong in words]
                x, most = x + wide + gap, max(most, len(found))
            y += most * line
        return y, steps
    # Too wide for the glass, so each row becomes a short list under its first cell.
    head, body = rows[0], rows[1:] or [[""] * len(rows[0])]
    name, plain, bold, line = font(20, "Bold"), font(17, "Medium"), font(17, "Bold"), 23
    for n, row in enumerate(body):
        if n:
            steps.append((0, y + 7, None, WIDTH, 60))
            y += 16
        if row[0]:
            for words in flow(row[0], name, name, WIDTH):
                steps += [(at, y, part, face, 255) for at, part, face, _ in words]
                y += 27
        for label, value in zip(head[1:], row[1:]):
            if not (value or len(rows) == 1):
                continue
            found = flow(label, bold, bold, WIDTH) if label else []
            for words in found:
                steps += [(at, y, part, face, 140) for at, part, face, _ in words]
                y += line
            left, values = 12, flow(value, plain, bold, WIDTH - 12)
            beside = length(found[0]) + 10 if len(found) == 1 else WIDTH
            if len(values) == 1 and beside + length(values[0]) <= WIDTH:
                # A short value goes next to its label.
                left, y = beside, y - line
            for words in values:
                steps += [(left + at, y, part, face, 255 if strong else 215) for at, part, face, strong in words]
                y += line
            y += 3
    return y, steps


def layout(text):
    """Return (height, drawing steps) for a message.

    A step is (x, y, text, font, light), or (x, y, None, width, light) for a line across.
    """
    y, steps, last = MARGIN, [], None
    for kind, mark, value in blocks(text):
        if y > ROWS:
            break  # Too tall already. See parts().
        size = {"heading": 23, "code": 15}.get(kind, 20)
        line = size + 7
        if last:
            y += 0 if kind == last == "code" else 6 if kind == last == "item" else 12
        last = kind
        if kind == "table":
            y, more = grid(mark, value, y)
            steps += more
            continue
        if kind == "code":
            face = font(size, "Regular", "SFNSMono")
            for part in pieces(value.replace("\t", "  "), face, WIDTH - 8):
                steps.append((8, y, part, face, 175))
                y += line
            continue
        plain, bold = font(size, "Medium"), font(size, "Bold")
        left = 0
        if mark:
            left = 18 if mark == "•" else round(plain.getlength(mark)) + 8
            steps.append((0, y, mark, bold, 150))
        heading = kind == "heading"
        for words in flow(value, bold if heading else plain, bold, WIDTH - left):
            steps += [(left + x, y, part, face, 255 if strong or heading else 215) for x, part, face, strong in words]
            y += line
    return y + MARGIN, steps


@lru_cache(maxsize=64)
def parts(text):
    """Split a message that is taller than the dial can hold into pieces that fit."""
    if layout(text)[0] <= ROWS:
        return (text,)
    lines = text.splitlines()
    if len(lines) < 2:
        cut = text.rfind(" ", 1, len(text) // 2) if " " in text[1:len(text) // 2] else len(text) // 2
        return parts(text[:cut]) + parts(text[cut:].strip() or " ")
    # Prefer the gap between paragraphs that is nearest to the middle.
    middle = len(lines) // 2
    gaps = [i for i in range(1, len(lines)) if not lines[i].strip()] or [middle]
    cut = min(gaps, key=lambda i: abs(i - middle))
    if not len(lines) / 4 < cut < len(lines) * 3 / 4:
        cut = middle
    again = []
    for start, end in tables(lines).items():
        if start < cut < end:
            if end - start > 3:
                # Split between rows, and show the header again.
                cut = max(cut, start + 3)
                again = lines[start:start + 2]
            elif start:
                cut = start
            elif end < len(lines):
                cut = end
            else:
                # One row is too tall by itself, so it can only be plain text.
                return parts("\n\n".join(x for i in (0, 2) for x in cells(lines[i]) if x) if end > 2 else
                             "\n\n".join(cells(lines[0])))
    first, second = lines[:cut], again + lines[cut:]
    if sum(x.strip().startswith("```") for x in first) % 2:
        first, second = first + ["```"], ["```"] + second
    return parts("\n".join(first)) + parts("\n".join(second))


@lru_cache(maxsize=4)
def strip(text):
    """Draw text as a mask, WIDTH pixels wide and at most ROWS high."""
    height, steps = layout(text)
    # Short text sits in the middle of the window.
    down = max(0, VIEW - height) // 2
    image = Image.new("L", (WIDTH, max(VIEW, min(height, ROWS))))
    draw = ImageDraw.Draw(image)
    for x, y, part, face, light in steps:
        if part is None:
            draw.line((x, y + down, x + face - 1, y + down), fill=light)
            continue
        draw.text((x, y + down + face.size), part, font=face, anchor="ls", fill=light)
    return image


@lru_cache(maxsize=256)
def stops(text):
    """How many positions the knob can scroll to."""
    return 1 + -(-max(0, strip(text).height - VIEW) // STEP)
