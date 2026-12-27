"""Draw the picture that GitHub shows when someone shares a link to the repository.

Run after docs/screens.py, in the environment described in docs/assembly.py:
  .local/render/bin/python docs/header.py
Upload docs/images/header.png under Social preview in the repository's settings.
"""
import tempfile

from PIL import Image, ImageDraw, ImageFont

import assembly

SIZE = 2560, 1280  # Twice what GitHub asks for, to stay sharp.
TITLE, LINE = ("Your agents,", "on a knob."), "A desk dial for T3 Code."


def write(draw, x, y, text, size, weight, color):
    """Write in the font the dial uses, set a little tighter for its size."""
    face = ImageFont.truetype("/System/Library/Fonts/SFNS.ttf", size)
    face.set_variation_by_name(weight)
    for i, letter in enumerate(text):
        at = x + face.getlength(text[:i + 1]) - face.getlength(letter) - i * size * .022
        draw.text((at, y), letter, font=face, anchor="ls", fill=color)


def main():
    # A little lighter than in the other pictures, or the dial would vanish.
    assembly.PAPER, assembly.BLACK, assembly.RING = "#000000", "#2a2c31", "#3c3f46"
    with tempfile.TemporaryDirectory() as folder:
        parts = assembly.dial(folder) + [assembly.cup(), assembly.body(), assembly.base()]
        assembly.render("header", parts, (-120, -330, 190), (1500, 1280))
    out = assembly.OUT / "header.png"
    image = Image.new("RGB", SIZE)
    image.paste(Image.open(out), (SIZE[0] - 1440, 0))
    draw = ImageDraw.Draw(image)
    for i, text in enumerate(TITLE):
        write(draw, 150, 540 + i * 212, text, 204, "Bold", "#ffffff")
    write(draw, 160, 890, LINE, 84, "Medium", "#70ceff")
    image.save(out, optimize=True)


if __name__ == "__main__":
    main()
