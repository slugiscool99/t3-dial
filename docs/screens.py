"""Draw the README's screenshots from made-up threads, with the code that draws the real ones.

Run on macOS: .venv/bin/python docs/screens.py
"""
import ctypes
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
from types import SimpleNamespace

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
OUT = HERE / "images"
sys.path[:0] = [str(HERE.parent), str(HERE.parent / "launcher")]
import icon
import icons
import menu
import pages
import reader
import remote
import screen
from activity import preview
from sessions import NEW, Session

BADGE = str(HERE.parent / "launcher/icon.icns"), 0
DIAL, SHOP, NOTES, API = ("T3 Dial", BADGE), ("Bike Shop", None), ("Field Notes", None), ("Weather API", None)
# Left to right on the ring. Working threads come first, and the last is the New thread card.
THREADS = [("running", *DIAL), ("running", *SHOP), ("completed", *NOTES), ("idle", *DIAL), ("waiting", *API),
           ("done", *SHOP), ("completed", *API), ("idle", *NOTES), ("idle", "", icons.PLUS)]
PR = "https://github.com/example/bike-shop/pull/42"
SUMMARY = """Checkout now keeps the cart when a payment fails.

- The cart is saved before the card is charged.
- A failed payment returns to the same step, with the reason shown.
- Orders are created only once, even if the button is pressed twice.

I added tests for all three and they pass."""


def firmware():
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder) / "screens.dylib"
        subprocess.run(["c++", "-std=c++17", "-O2", "-shared", "-Wno-unknown-pragmas",
                        str(HERE / "screens.cpp"), "-o", str(out)], check=True)
        return ctypes.CDLL(str(out))


def draw(code, page):
    """A page as the dial shows it once everything has stopped moving."""
    if not pages.animated(page):
        return screen.render_page(page)
    flat = b"".join(struct.pack("<H", screen.rgb565(*c)) for c in pages.background(page).get_flattened_data())
    view = ctypes.create_string_buffer(flat, len(flat))
    if page.kind == "reader":
        strip = reader.strip(page.body)
        code.read(view, pages.scroller(page, 0, 1), ctypes.create_string_buffer(strip.tobytes(), len(strip.tobytes())))
    else:
        texts = pages.choices(page)
        code.wheel.restype = ctypes.c_bool
        assert code.wheel(view, pages.wheel(page, range(len(texts)), 0, 1),
                          (ctypes.c_char_p * len(texts))(*texts), (ctypes.c_uint32 * len(texts))(*map(len, texts)))
    image = Image.new("RGB", (480, 480))
    image.putdata([((c & 31) * 255 // 31, (c >> 5 & 63) * 255 // 63, (c >> 11) * 255 // 31)
                   for (c,) in struct.iter_unpack("<H", view.raw[:len(flat)])])
    return image


def card(title, index, activity=None, pulls=()):
    state, project, art = THREADS[index]
    return screen.render(project, title, state, index, tuple(THREADS), icon=art, activity=activity, pulls=pulls)


def actions(voice="off", current=None):
    pull = remote.PullRequest(PR, 42, "Keep cart if payment fails", "OPEN", "main", "cart", "squash", "", "",
                              (remote.Comment("sam", "cart.ts:88", "Should this also clear the saved coupon?", PR + "#1"),
                               remote.Comment("sam", "cart.ts:120", "Name this retryPayment.", PR + "#2")), False)
    stub = SimpleNamespace(thread=Session("1", SHOP[0], "Keep cart if payment fails", "completed", "", "", SHOP[1],
                                          (PR,), ((42, "ready"),), True),
                           voice=SimpleNamespace(state=voice, live=voice == "on", error=""),
                           load=lambda key, work, into: into.update({key: pull}))
    found = menu.Actions(stub)
    found.current = current
    comments = menu.Comments(stub, pull)
    return found.page(), comments.page()


def question():
    ask = remote.Question("q", "Forecast", "Which units should the API return by default?",
                          (remote.Option("Metric", "Celsius and km/h", "m"), remote.Option("Imperial", "Fahrenheit and mph", "i"),
                           remote.Option("Let the caller choose", "Fail if units are missing", "c")), False, 1)
    return menu.Ask(SimpleNamespace(thread=Session("2", *API[:1], "Add a forecast endpoint", "waiting", "", "")), "r", (ask,)).page()


def glass(image):
    """Cut out the round glass, with a thin rim that shows on light and dark pages."""
    side, big = 520, 520 * 3
    rim = Image.new("RGBA", (big, big))
    d = ImageDraw.Draw(rim)
    d.ellipse((0, 0, big - 1, big - 1), fill="#59616f")
    d.ellipse((6, 6, big - 7, big - 7), fill="#14171d")
    rim = rim.resize((side, side), Image.Resampling.LANCZOS)
    mask = Image.new("L", (1440, 1440))
    ImageDraw.Draw(mask).ellipse((0, 0, 1439, 1439), fill=255)
    rim.paste(image, (20, 20), mask.resize((480, 480), Image.Resampling.LANCZOS))
    return rim


def main():
    code = firmware()
    menu_page, comments = actions()
    conversation = menu.Page("reader", "Claude", SUMMARY, tuple(menu.Item(str(i), "") for i in range(reader.stops(SUMMARY))),
                             step=(6, 7, 0, 1), voice="agent", voices=("user", "agent", "agent", "user", "agent", "user", "agent"),
                             hint="Press to go back", title=menu.Reading.title)
    pictures = {
        "working": card("Rotate icons with the knob", 0,
                        ("The icons lag behind fast turns because the Mac redraws them. I'm moving that "
                         "animation onto the dial, so they follow your hand right away. Next I'll test it with quick spins.", "Editing", "deck.h",
                         "can the project icons turn along with the knob?")),
        "needs-input": card("Add a forecast endpoint", 4,
                            ("", "", "Push to answer", "Which units should the API return by default?")),
        "done": card("Keep cart if payment fails", 5, (preview(SUMMARY), "", "64% context left",
                                                        "dont lose the cart when a payment fails"), ((42, "ready"),)),
        "new-thread": card(NEW.title, 8, ("", "Press to choose a project", "")),
        "actions": draw(code, menu_page),
        "dictate": draw(code, actions("on", "dictate")[0]),
        "question": draw(code, question()),
        "messages": draw(code, conversation),
        "comments": draw(code, comments),
        "waiting-for-mac": icon.waiting(),
        "guide": icon.guide(),
    }
    OUT.mkdir(exist_ok=True)
    for name, image in pictures.items():
        glass(image).save(OUT / f"{name}.png", optimize=True)


if __name__ == "__main__":
    main()
