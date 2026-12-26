"""Wedge puck enclosure for the Elecrow DHE03921D. Millimetres.

Run: pip install cadquery && python build.py
Writes one STL per part, already turned the way it should print.

Dial frame: z=0 is the front of the knob and +z points at the user. +y is the USB edge.
World frame: z=0 is the desk and -y points at the user.
"""
import math
from pathlib import Path
import cadquery as cq

TILT = 35            # face angle above the desk
GAP = 2.0            # knob to body
RING_BACK = 14.0
DECK = -(RING_BACK + GAP)
DECK_Z = 40.0        # height of the deck centre above the desk
TOP_R = 39.5         # same as the knob
BASE_R, BASE_Y = 44.0, 8.5
BAND = 3.0           # white line at the desk
WALL = 2.6
FIT = 0.25           # radial clearance between printed parts

PCB_R, PCB_FRONT = 24.0, -25.9
TIP = -31.9          # brass standoff tips
POSTS = [(2.98, -5.15), (2.98, 5.15), (-5.95, 0)]
CUP_IN = PCB_R + .3
ARM = 1.4            # thin enough for PLA to flex about 1%
CUP_OUT = CUP_IN + ARM
CUP_BOTTOM = -41.0
FLOOR = 2.5
HOOK = 1.0
BORE = CUP_OUT + FIT
FLANGE = 29.5
SLEEVE_END = -33.0
SNAP_Z = 12.0
SNAP_R = 39.6
COIN_R = 12.13       # US quarter
COINS = [(-13.6, 20, 7), (13.6, 20, 7), (-13.6, -7, 1), (13.6, -7, 1)]  # x, y, count

def cyl(r, z0, z1, x=0, y=0):
    return cq.Workplane("XY").workplane(offset=z0).center(x, y).circle(r).extrude(z1 - z0)
def cone(r0, z0, r1, z1):
    return cq.Workplane("XZ").polyline([(0, z0), (r0, z0), (r1, z1), (0, z1)]).close().revolve(360, (0, 0), (0, 1))
def ring(pts):
    return cq.Workplane("XZ").polyline(pts).close().revolve(360, (0, 0), (0, 1))
def sector(a, half, r=60, z0=-60, z1=60):
    p = [(0, 0)] + [(r*math.cos(math.radians(a+t)), r*math.sin(math.radians(a+t))) for t in (-half, 0, half)]
    return cq.Workplane("XY").workplane(offset=z0).polyline(p).close().extrude(z1 - z0)
def box(x, y, z, w, d, h):
    return cq.Workplane("XY").box(w, d, h).translate((x, y, z))
def world(s):
    """Dial frame to world frame."""
    return s.translate((0, 0, -DECK)).rotate((0, 0, 0), (1, 0, 0), TILT).translate((0, 0, DECK_Z))

def loft(r0, z0, r1, deck):
    a = cq.Wire.makeCircle(r0, cq.Vector(0, BASE_Y, z0), cq.Vector(0, 0, 1))
    b = cq.Wire.makeCircle(r1, cq.Vector(0, 0, deck), cq.Vector(0, 0, 1))
    b = world(cq.Workplane(obj=b)).val()
    return cq.Workplane(obj=cq.Solid.makeLoft([a, b], True))

def cup():
    """Holds the dial. Prints floor down."""
    c = cyl(CUP_OUT, CUP_BOTTOM, CUP_BOTTOM + FLOOR)
    c = c.union(ring([(CUP_IN, CUP_BOTTOM), (CUP_OUT, CUP_BOTTOM), (CUP_OUT, DECK - 1 - (FLANGE - CUP_OUT) - .6),
                      (FLANGE, DECK - 1.6), (FLANGE, DECK - 1), (CUP_IN, DECK - 1)]))
    # Four arms at the diagonals clip over the front edge of the circuit board.
    for a in (45, 135, 225, 315):
        for s in (-1, 1):
            c = c.cut(sector(a + s*13.5, 1.6, z0=CUP_BOTTOM + FLOOR).cut(cyl(CUP_IN - .01, -60, 10)))
        c = c.cut(sector(a, 13.5, z0=PCB_FRONT + 2.2).cut(cyl(CUP_IN - .01, -60, 10)))
        c = c.cut(sector(a, 13.5, z0=PCB_FRONT - 3).cut(cyl(CUP_OUT, -60, 10)))
        h = PCB_FRONT + .2
        hook = ring([(CUP_IN - HOOK, h), (CUP_IN + .4, h), (CUP_IN + .4, h + 2), (CUP_IN, h + 2), (CUP_IN - HOOK, h + .7)])
        c = c.union(hook.intersect(sector(a, 11.9)))
    # Posts carry the press load. Their rims stop the board turning.
    for x, y in POSTS:
        c = c.union(cyl(4.4, CUP_BOTTOM, TIP + 2.4, x, y)).cut(cyl(2.95, TIP, 0, x, y)).cut(cyl(1.7, -60, 0, x, y))
    # Windows for USB, UART and I2C, FPC, and the two buttons.
    for x, y, w, d in ((0, 15.5, 27, 9), (-16.2, 0, 9, 19), (0, -16, 17, 7.5), (15.5, 0, 9, 13)):
        c = c.cut(box(x, y, CUP_BOTTOM, w, d, 2*FLOOR + 1))
    # Two latches catch the lower edge of the body sleeve.
    for a in (0, 180):
        slot = sector(a, 11, z1=DECK - 3.5).cut(sector(a, 8.6)).cut(cyl(CUP_IN - 2.2, -60, 10))
        c = c.cut(slot)
        c = c.cut(sector(a, 11, z1=CUP_BOTTOM + FLOOR + .1).cut(cyl(CUP_IN - 2.2, -60, 10)).intersect(cyl(CUP_IN, -60, 10)))
        z = SLEEVE_END - .2
        latch = ring([(CUP_OUT - .4, z), (CUP_OUT + .9, z), (CUP_OUT + .9, z - .6), (CUP_OUT, z - 1.9), (CUP_OUT - .4, z - 1.9)])
        c = c.union(latch.intersect(sector(a, 8.6)))
    # One key; the body has four slots, so the dial can sit at any quarter turn.
    key = box(0, FLANGE - .6, DECK - 1.9, 4, 3, 1.8)
    return c.union(key)

def body():
    """Outer shell. Prints with the sloped deck on the bed."""
    b = loft(BASE_R, BAND, TOP_R, DECK).edges().chamfer(.6)
    b = b.cut(loft(BASE_R - WALL - .4, BAND - 1, TOP_R - WALL - .2, DECK - WALL))
    b = b.union(world(cyl(BORE + 2.6, SLEEVE_END, DECK - .5)))
    b = b.union(world(cone(BORE + 2.6, DECK - 11, BORE + 8.6, DECK - 2.5)))
    seat = DECK - 1 - (FLANGE - CUP_OUT) - .6
    cut = cyl(BORE, -60, 5).union(cone(BORE, seat, FLANGE + FIT, DECK - 1.6)).union(cyl(FLANGE + FIT, DECK - 1.6, 5))
    for a in range(4):
        cut = cut.union(box(0, FLANGE - .6, DECK - 1, 4.5, 3.6, 4).rotate((0, 0, 0), (0, 0, 1), 90*a))
    b = b.cut(world(cut.intersect(cyl(60, SLEEVE_END - .01, 5))))
    g = lambda r, z0, z1: cyl(r, z0, z1, 0, BASE_Y)
    outer = loft(BASE_R, BAND, TOP_R, DECK)
    rim = g(60, BAND, SNAP_Z + 3.5).cut(g(SNAP_R, 0, 40)).cut(
        cone(SNAP_R, SNAP_Z + 1.4, SNAP_R + 2.4, SNAP_Z + 3.6).translate((0, BASE_Y, 0)))
    b = b.union(rim.intersect(outer)).cut(g(SNAP_R, 0, SNAP_Z + 1.5).cut(g(31.5, 0, 40)))
    for a in (45, 135, 225, 315):
        n = ring([(SNAP_R - 1, SNAP_Z - 1), (SNAP_R + .8, SNAP_Z - 1), (SNAP_R + .8, SNAP_Z), (SNAP_R - 1, SNAP_Z + 2)])
        b = b.cut(n.intersect(sector(a, 9)).translate((0, BASE_Y, 0)))
    # Cable notch, open at the bottom so the USB plug never passes through a hole.
    notch = [(-2.5, -1), (2.5, -1), (2.5, BAND + 4.3), (1, BAND + 6), (-1, BAND + 6), (-2.5, BAND + 4.3)]
    return b.cut(cq.Workplane("XZ").polyline(notch).close().extrude(-14).translate((0, BASE_Y + BASE_R - 9, 0)))

def base():
    """Bottom plate, the white accent. Prints flat."""
    g = lambda r, z0, z1: cyl(r, z0, z1, 0, BASE_Y)
    b = g(BASE_R, 0, BAND - .3).edges().chamfer(.5).union(g(SNAP_R - FIT, BAND - .4, BAND + 1))
    for a in (45, 135, 225, 315):
        r = SNAP_R - FIT
        t = ring([(r - 1.2, .5), (r, .5), (r, SNAP_Z - .9), (r + .65, SNAP_Z - .5), (r + .65, SNAP_Z - .4), (r, SNAP_Z + 1.2), (r - 1.2, SNAP_Z + 1.2)])
        b = b.union(t.intersect(sector(a, 7.5)).translate((0, BASE_Y, 0)))
        relief = ring([(r - 3, BAND - .3), (r - 1.2, BAND - .3), (r - 1.2, BAND + 2), (r - 3, BAND + 2)])
        b = b.cut(relief.intersect(sector(a, 9)).translate((0, BASE_Y, 0)))
    for x, y, n in COINS:
        b = b.union(cyl(COIN_R + 1.6, BAND - 1.2, BAND - 1.2 + min(n*1.75, 7), x, y).intersect(g(SNAP_R - 2.2, 0, 60)))
    for x, y, n in COINS:
        b = b.cut(cyl(COIN_R + .3, BAND - 1.4, 60, x, y))
    # Pegs bend the cable around a corner so a tug never reaches the socket.
    for x, y in ((-3.2, 42), (3.2, 38), (-3.2, 34)):
        b = b.union(cyl(1.6, BAND - 1, BAND + 6.5, x, y))
    return b.cut(box(0, BASE_Y + BASE_R - 2, BAND + 1.5, 5, 9, 3))

def printable():
    b = body().translate((0, 0, -DECK_Z)).rotate((0, 0, 0), (1, 0, 0), 180 - TILT)
    b = b.rotate((0, 0, 0), (0, 0, 1), 180)  # back of the body to the back of the plate, where the seam goes
    return {"cup": cup().translate((0, 0, -CUP_BOTTOM)), "body": b, "base": base()}

if __name__ == "__main__":
    for name, part in printable().items():
        cq.exporters.export(part, str(Path(__file__).with_name(name + ".stl")), tolerance=.02, angularTolerance=.06)
