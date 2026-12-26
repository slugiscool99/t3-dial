"""Send pictures to the dial: icons once, then only the pixels that change."""
import struct
from time import sleep
import zlib

from PIL import ImageColor

from menu import Page
import pages
import reader
import screen

SLOTS = 64
BURST = 32768  # Keep bursts smaller than the dial's receive buffer.


def packed(data):
    squeeze = zlib.compressobj(6, zlib.DEFLATED, -15)
    return squeeze.compress(bytes(data)) + squeeze.flush()


def message(name, payload, *values):
    head = " ".join(str(v) for v in (name, *values, len(payload), zlib.crc32(payload)))
    return head.encode() + b"\n" + bytes(payload)


class Link:
    """Remember what the dial has, so each update stays small."""

    def __init__(self):
        self.moving = False  # The firmware can draw and move the icons itself.
        self.turned = 0      # Clicks heard so far, to match the dial's own count.
        self.reset()

    def reset(self):
        """Forget everything after a restart or a failed transfer."""
        self.slots = {}
        self.texts = {}
        self.paper = None
        self.base = self.number = self.waiting = self.place = None

    def turn(self, text):
        """Read "TURN delta total". Older firmware omits the total."""
        delta, *total = map(int, text.split()[1:])
        self.turned = total[0] if total else self.turned + delta
        return delta

    def shown(self):
        """The dial confirmed the last picture."""
        self.base, self.number, self.place = self.waiting or (None, None, None)
        self.waiting = None

    def picture(self, usb, number, target):
        """Send one screen, with the row of icons if it shows a thread."""
        key, card = target
        page = isinstance(card, Page)
        threads = () if page or not key else card[4]
        parts, place = [], None
        old = self.place
        if threads:
            project, title, state, index, _, notice, _, _, *rest = card
            activity = rest[0] if rest else None
            image = screen.background(project, title, state, index, threads, notice, activity, False)
            size, y = screen.ICON_ROW
            colors = [screen.rgb565(*ImageColor.getrgb(screen.STATES.get(t[0], screen.STATES["idle"])[1]))
                      for t in threads]
            slots = self.icons(threads, parts)
            place = key, index, len(threads)
            # Slide only between two threads of one list. Otherwise start in place.
            snap = not isinstance(old, tuple) or old[0] == key and old[1] != index or old[2] != len(threads)
            parts.append(message("DECK", struct.pack("<BBBBiB", len(threads), index, size, y,
                                                     self.turned, snap)
                                 + bytes(slots) + struct.pack(f"<{len(colors)}H", *colors)))
        elif page and pages.animated(card):
            image, place = pages.background(card), card
            enter = int(not (isinstance(old, Page) and pages.same_view(old, card)))
            if enter and card.kind == "reader" and isinstance(old, Page) and (card.step[0], card.step[2]) < (old.step[0], old.step[2]):
                enter = 2  # Something older comes in from above.
            if card.kind == "note":
                parts.append(message("ORB", pages.orb(card, enter)))
            elif card.kind == "reader":
                if self.paper != card.body:
                    self.paper = card.body
                    rows, size = reader.strip(card.body).tobytes(), reader.WIDTH * 1024
                    for start in range(0, len(rows), size):
                        parts.append(message("PAPER", packed(rows[start:start + size]), start // reader.WIDTH))
                parts.append(message("READER", pages.scroller(card, self.turned, enter)))
            else:
                slots = self.masks(pages.choices(card), parts)
                parts.append(message("WHEEL", pages.wheel(card, slots, self.turned, enter)))
        else:
            image = screen.render_page(card) if page else screen.render(*card)
        if self.base:
            parts.append(message("DELTA", packed(screen.encode_changes(self.base, image)), self.number, number))
        else:
            parts.append(message("FULL", packed(screen.encode(image)), number))
        self.waiting = image, number, place
        data = b"".join(parts)
        for offset in range(0, len(data), BURST):
            if offset:
                sleep(.12)
            usb.write(data[offset:offset + BURST])

    def masks(self, wanted, parts):
        """Upload the choices the dial lacks. Return the slot of each one."""
        if len(self.texts.keys() | set(wanted)) > pages.SLOTS:
            self.texts = {}
        for mask in wanted:
            if mask not in self.texts:
                self.texts[mask] = len(self.texts)
                parts.append(message("TEXT", packed(mask), self.texts[mask]))
        return [self.texts[mask] for mask in wanted]

    def icons(self, threads, parts):
        """Upload the icons the dial lacks. Return the slot of each thread's icon."""
        wanted = {thread[1:]: None for thread in threads}
        if len(wanted | self.slots) > SLOTS:
            self.slots = {}
        for key in list(wanted)[:SLOTS]:
            if key not in self.slots:
                self.slots[key] = len(self.slots)
                parts.append(message("ICON", packed(screen.encode(screen.badge(*key))), self.slots[key]))
        return [self.slots.get(thread[1:], 0) for thread in threads]
