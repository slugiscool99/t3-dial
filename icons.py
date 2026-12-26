"""Find a project's icon the way T3 Code does and prepare it for the dial."""
from functools import lru_cache
from io import BytesIO
from pathlib import Path
import os
import subprocess
import tempfile

from PIL import Image, ImageDraw, ImageStat

# T3's own lookup order, so the dial and the sidebar agree.
CANDIDATES = """
favicon.svg favicon.ico favicon.png
public/favicon.svg public/favicon.ico public/favicon.png
web/public/favicon.svg web/public/favicon.ico web/public/favicon.png
app/favicon.ico app/favicon.png app/icon.svg app/icon.png app/icon.ico
src/favicon.ico src/favicon.svg src/app/favicon.ico src/app/icon.svg src/app/icon.png
assets/icon.svg assets/icon.png assets/logo.svg assets/logo.png .idea/icon.svg
Resources/AppIcon.icns AppIcon.icns
web/favicon.png static/favicon.svg static/favicon.ico static/favicon.png
src/lib/assets/favicon.svg
""".split()
# Common places T3 does not check.
EXTRA = ["assets/images/icon.png", "public/apple-touch-icon.png", "public/logo.svg",
         "public/logo.png", "*/favicon.svg"]
# Sharper versions of an icon that is too small for the dial.
LARGER = ["apple-touch-icon.png", "favicon-96x96.png", "icon.png",
          "public/apple-touch-icon.png", "public/favicon-96x96.png"]
MIN_PIXELS = 64
PLUS = "plus", 0  # Drawn here instead of read from a file.


def _open(path):
    path = Path(path)
    if path.suffix.lower() == ".svg":
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "icon.png"
            subprocess.run(["/usr/bin/sips", "-s", "format", "png", "-Z", "256", str(path),
                            "--out", str(out)], check=True, capture_output=True, timeout=5)
            data = out.read_bytes()
    else:
        data = path.read_bytes()
    image = Image.open(BytesIO(data))
    image.load()
    return image.convert("RGBA")


@lru_cache(maxsize=64)
def load(icon):
    """Load a (path, modified time) pair. Return None if it cannot be drawn."""
    if icon == PLUS:
        return plus()
    try:
        image = _open(icon[0])
        # Ignore invisible margins so every icon fills its tile equally.
        box = image.getchannel("A").point(lambda a: 255 * (a > 8)).getbbox()
        return image.crop(box) if box else None
    except (OSError, ValueError, SyntaxError, subprocess.SubprocessError,
            Image.DecompressionBombError):
        return None


def plus():
    image = Image.new("RGBA", (256, 256))
    draw = ImageDraw.Draw(image)
    for box in ((112, 0, 143, 255), (0, 112, 255, 143)):
        draw.rounded_rectangle(box, 16, fill="#f7f8ff")
    return image


def _stamp(path):
    return str(path), os.stat(path).st_mtime_ns


def find(root, custom=None):
    """Return a hashable reference to the best icon under root, or None."""
    root = Path(root)
    names = ([custom] if custom else []) + CANDIDATES + EXTRA
    for name in names:
        # A custom path can be absolute. Joining keeps absolute paths as they are.
        paths = sorted(root.glob(name)) if "*" in name else [root / name]
        for path in paths:
            try:
                icon = _stamp(path) if path.is_file() else None
            except OSError:
                continue
            image = icon and load(icon)
            if not image:
                continue
            if name != custom and max(image.size) < MIN_PIXELS:
                for larger in [path.parent / n for n in LARGER[:3]] + [root / n for n in LARGER]:
                    if larger.is_file():
                        better = _stamp(larger)
                        found = load(better)
                        if found and max(found.size) >= MIN_PIXELS:
                            return better
            return icon
    return None


def own_icon():
    """The icon of T3 Dial itself. Its app is beside this file, or one folder up once installed."""
    here = Path(__file__).resolve().parent
    for folder in (here, here.parent):
        path = folder / "T3 Dial.app/Contents/Resources/icon.icns"
        if path.is_file():
            return _stamp(path)
    return None


def tile_color(image):
    """Pick a backing tile for a cut-out icon. None means it fills the tile."""
    alpha = image.getchannel("A")
    if ImageStat.Stat(alpha).mean[0] > 255 * .75 and .8 < image.width / image.height < 1.25:
        return None
    luma = ImageStat.Stat(image.convert("L"), alpha.point(lambda a: 255 * (a > 128))).mean[0]
    return "#eef0f5" if luma < 90 else "#1d2431"
