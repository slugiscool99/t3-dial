"""Draws the T3 Dial icon for macOS, and the screens that the dial shows without a Mac.

Run .venv/bin/python launcher/icon.py after changing the design. launcher/build
then puts it in the app, and scripts/arduino builds it into the firmware.
"""
import math
from pathlib import Path
import sys
import zlib

from PIL import Image, ImageDraw, ImageFilter

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import screen

SIZE = 1024   # macOS canvas. The tile fills 824 of it, as in Apple's icon grid.
TILE = 824
SCALE = 2
STANDBY = 128  # Pixels on the dial.
BLUE, AMBER, GREEN = "#5b9dff", "#ffbf62", "#5fd39a"


def fade(size, top, bottom):
    ramp = Image.linear_gradient("L").resize((size, size))
    return Image.composite(Image.new("RGB", (size, size), bottom), Image.new("RGB", (size, size), top), ramp)


def disc(size, radius):
    mask = Image.new("L", (size, size))
    middle = size / 2
    ImageDraw.Draw(mask).ellipse([middle - radius, middle - radius, middle + radius, middle + radius], fill=255)
    return mask


def tile():
    """A knob under a ring of threads, one of them selected."""
    side = TILE * SCALE
    unit = side / 100
    middle = side / 2
    art = fade(side, "#2b3242", "#0b0e14")
    draw = ImageDraw.Draw(art)

    def arc(start, end, color, radius=36.5, width=7.5):
        edge = (radius + width / 2) * unit
        draw.arc([middle - edge, middle - edge, middle + edge, middle + edge], start, end,
                 fill=color, width=round(width * unit))
        for angle in (start, end):
            x = middle + math.cos(math.radians(angle)) * radius * unit
            y = middle + math.sin(math.radians(angle)) * radius * unit
            r = width / 2 * unit
            draw.ellipse([x - r, y - r, x + r, y + r], fill=color)

    arc(150, 199, GREEN)
    arc(221, 319, BLUE)
    arc(341, 390, AMBER)
    shade = disc(side, 25 * unit).filter(ImageFilter.GaussianBlur(3 * unit))
    art.paste("#000000", (0, round(2.5 * unit)), shade.point(lambda a: a * 7 // 10))
    art.paste(fade(side, "#ffffff", "#aab3c4"), mask=disc(side, 25 * unit))
    art.paste(fade(side, "#dfe4ec", "#f4f6fa"), mask=disc(side, 22.5 * unit))
    draw.rounded_rectangle([middle - 2.3 * unit, middle - 19 * unit, middle + 2.3 * unit, middle - 8 * unit],
                           2.3 * unit, fill="#1b2130")
    # The corners of Apple's tile are a superellipse, not plain arcs.
    mask = Image.new("L", (side, side))
    half = side / 2
    points = []
    for i in range(1440):
        a = math.tau * i / 1440
        c, s = math.cos(a), math.sin(a)
        points.append((half + math.copysign(abs(c) ** .4, c) * half, half + math.copysign(abs(s) ** .4, s) * half))
    ImageDraw.Draw(mask).polygon(points, fill=255)
    art.putalpha(mask)
    return art.resize((TILE, TILE), Image.Resampling.LANCZOS)


def standby():
    c = screen.Canvas()
    c.draw.ellipse([n * screen.SCALE for n in (22, 22, 458, 458)], outline="#505050", width=screen.SCALE * 3 // 2)
    c.finish()
    return c


def waiting():
    c = standby()
    # The same badge the helper draws on its cards.
    c.image.paste(screen.badge("T3 Dial", (str(HERE / "icon.icns"), 0), STANDBY), (240 - STANDBY // 2, 108))
    c.text(284, "T3 Dial", screen.font(44, "Bold"))
    c.text(332, "Waiting for Mac", screen.font(24), screen.MUTED)
    return c.image


def guide():
    c = standby()
    c.text(176, "New Mac? Run this in Terminal", screen.font(24), screen.MUTED)
    c.text(240, "npx t3-dial", screen.font(56, "Bold"))
    c.text(304, "You only do this once", screen.font(24), screen.MUTED)
    return c.image


def pack(image):
    raw = b"".join(screen.rgb565(*color).to_bytes(2, "little") for color in image.get_flattened_data())
    squeeze = zlib.compressobj(9, zlib.DEFLATED, -15)
    data = squeeze.compress(raw) + squeeze.flush()
    return "\n".join("  " + ",".join(map(str, data[i:i + 24])) + "," for i in range(0, len(data), 24))


def main():
    art = tile()
    icon = Image.new("RGBA", (SIZE, SIZE))
    edge = (SIZE - TILE) // 2
    icon.paste(art, (edge, edge))
    icon.save(HERE / "icon.icns")

    # The firmware has no smooth font, so it holds these screens as whole pictures.
    pictures = {"WAITING": waiting(), "GUIDE": guide()}
    (HERE.parent / "firmware/standby.h").write_text(
        "// Made by launcher/icon.py. Compressed pixels, in the order the panel expects.\n#pragma once\n#include <stdint.h>\n"
        + "".join(f"\nconst uint8_t {name}[] = {{\n{pack(image)}\n}};\n" for name, image in pictures.items()))


if __name__ == "__main__":
    main()
