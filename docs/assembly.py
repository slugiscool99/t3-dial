"""Render the README's assembly pictures from the STL files in enclosure/.

Run in a separate environment, since VTK is large:
  python3 -m venv .local/render && .local/render/bin/pip install vtk pillow
  .local/render/bin/python docs/assembly.py

The dial, cable and coins are simplified stand-ins. Run docs/screens.py first for the picture on the glass.
"""
import math
from pathlib import Path
import tempfile

from PIL import Image, ImageChops, ImageDraw, ImageFont
import vtk

HERE = Path(__file__).resolve().parent
OUT, PARTS = HERE / "images", HERE.parent / "enclosure"
PAPER = "#eef0f4"
BLACK, CUP, WHITE, ORANGE = "#1c1d20", "#59606e", "#ffffff", "#ff7a1a"
RING = "#2b2d32"  # Black metal, light enough to stand out from the glass.
SCALE = 3
# Keep these in step with enclosure/build.py.
TILT, DECK, DECK_Z, CUP_BOTTOM, BASE_R, BASE_Y = 35, -16, 40, -41, 44, 8.5
POSTS = [(2.98, -5.15), (2.98, 5.15), (-5.95, 0)]
COINS = [(-13.6, 20, 7), (13.6, 20, 7), (-13.6, -7, 1), (13.6, -7, 1)]
PEGS = [(-3.2, 42), (3.2, 38), (-3.2, 34)]


def rgb(value):
    return [int(value[i:i + 2], 16) / 255 for i in (1, 3, 5)]


def world():
    """From the dial's frame, where +z points out of the glass, to the desk's."""
    t = vtk.vtkTransform()
    t.Translate(0, 0, DECK_Z)
    t.RotateX(TILT)
    t.Translate(0, 0, -DECK)
    return t


def point(x, y, z):
    return world().TransformPoint(x, y, z)


def smooth(source):
    n = vtk.vtkPolyDataNormals()
    source.Update()
    n.SetInputData(source.GetOutput())
    n.SetFeatureAngle(32)
    n.SplittingOn()
    return n


def actor(source, color, shine=.25, transform=None):
    mapper = vtk.vtkPolyDataMapper()
    source.Update()  # VTK does not keep a filter alive for its output, so take the result now.
    mapper.SetInputData(source.GetOutput())
    mapper.ScalarVisibilityOff()
    a = vtk.vtkActor()
    a.SetMapper(mapper)
    p = a.GetProperty()
    p.SetColor(rgb(color))
    p.SetAmbient(.3)
    p.SetDiffuse(.75)
    p.SetSpecular(shine)
    p.SetSpecularPower(28)
    if transform:
        a.SetUserTransform(transform)
    return a


def stl(name, color, transform):
    r = vtk.vtkSTLReader()
    r.SetFileName(str(PARTS / f"{name}.stl"))
    return actor(smooth(r), color, transform=transform)


def turned(profile, color, transform=None, x=0, y=0, shine=.4):
    """Spin a list of (radius, height) around the z axis."""
    points, line = vtk.vtkPoints(), vtk.vtkCellArray()
    line.InsertNextCell(len(profile))
    for i, (r, z) in enumerate(profile):
        points.InsertNextPoint(r, 0, z)
        line.InsertCellPoint(i)
    data = vtk.vtkPolyData()
    data.SetPoints(points)
    data.SetLines(line)
    spin = vtk.vtkRotationalExtrusionFilter()
    spin.SetInputData(data)
    spin.SetResolution(120)
    t = vtk.vtkTransform()
    if transform:
        t.SetMatrix(transform.GetMatrix())
    t.Translate(x, y, 0)
    return actor(smooth(spin), color, shine, t)


def disc(r, z0, z1, *args, bevel=.4, **more):
    return turned([(0, z0), (r - bevel, z0), (r, z0 + bevel), (r, z1 - bevel), (r - bevel, z1), (0, z1)], *args, **more)


def block(x, y, z, w, d, h, color, transform):
    c = vtk.vtkCubeSource()
    c.SetCenter(x, y, z)
    c.SetXLength(w)
    c.SetYLength(d)
    c.SetZLength(h)
    return actor(c, color, transform=transform)


def glass(transform, folder, name="working"):
    """The picture on the screen, 53 mm across."""
    image = Image.open(OUT / f"{name}.png").convert("RGB").crop((20, 20, 500, 500)).resize((1440, 1440), Image.Resampling.LANCZOS)
    path = Path(folder) / "glass.png"
    image.save(path)
    reader = vtk.vtkPNGReader()
    reader.SetFileName(str(path))
    texture = vtk.vtkTexture()
    texture.SetInputConnection(reader.GetOutputPort())
    texture.InterpolateOn()
    texture.MipmapOn()
    face = vtk.vtkRegularPolygonSource()
    face.SetNumberOfSides(160)
    face.SetRadius(26.7)
    face.SetCenter(0, 0, .12)
    plane = vtk.vtkTextureMapToPlane()
    plane.SetInputConnection(face.GetOutputPort())
    plane.SetOrigin(-26.7, -26.7, 0)
    plane.SetPoint1(26.7, -26.7, 0)
    plane.SetPoint2(-26.7, 26.7, 0)
    a = actor(plane, "#ffffff", 0, transform)
    a.GetProperty().SetAmbient(1)
    a.GetProperty().SetDiffuse(0)
    a.SetTexture(texture)
    return a


def dial(folder, transform=None):
    t = transform or world()
    parts = [turned([(35.5, -.2), (37.5, 0), (38.6, 0), (39.5, -1), (39.5, -13), (38.5, -14), (0, -14)], RING, t, shine=.7),
             disc(35.8, -1, 0, "#08090b", t, bevel=.1),
             disc(22, -25, -13.5, "#23262c", t),
             disc(24, -27.5, -25.9, "#17604a", t, bevel=.1),
             block(0, 18.5, -29.2, 9, 7.4, 3.2, "#c9cdd4", t),
             glass(t, folder)]
    return parts + [disc(2.6, -31.9, -27.4, "#c9a24a", t, x, y, bevel=.2) for x, y in POSTS]


def cup(t=None):
    m = vtk.vtkTransform()
    m.SetMatrix((t or world()).GetMatrix())
    m.Translate(0, 0, CUP_BOTTOM)
    return stl("cup", CUP, m)


def body():
    """Undo the turn that build.py gives it for printing."""
    t = vtk.vtkTransform()
    t.Translate(0, 0, DECK_Z)
    t.RotateX(-(180 - TILT))
    t.RotateZ(-180)
    return stl("body", BLACK, t)


def base():
    a = stl("base", WHITE, vtk.vtkTransform())
    a.GetProperty().SetAmbient(.52)  # Keeps its shaded side white.
    return a


def quarters(lift=0):
    return [disc(12.13, z + lift, z + 1.7 + lift, "#aeb4bd", None, x, y, bevel=.25, shine=.8)
            for x, y, n in COINS for z in [1.7 + 1.75 * i for i in range(n)]]


def tube(points, radius, color):
    p = vtk.vtkPoints()
    for x in points:
        p.InsertNextPoint(x)
    s = vtk.vtkParametricSpline()
    s.SetPoints(p)
    f = vtk.vtkParametricFunctionSource()
    f.SetParametricFunction(s)
    f.SetUResolution(300)
    t = vtk.vtkTubeFilter()
    t.SetInputConnection(f.GetOutputPort())
    t.SetRadius(radius)
    t.SetNumberOfSides(32)
    t.CappingOn()
    return actor(t, color)


def arrow(start, end, r=1.5):
    """A straight arrow between two points."""
    v = [b - a for a, b in zip(start, end)]
    length = math.hypot(*v)
    t = vtk.vtkTransform()
    t.Translate(start)
    t.RotateWXYZ(math.degrees(math.acos(v[2] / length)), -v[1], v[0], 0) if v[0] or v[1] else t.RotateX(0 if v[2] > 0 else 180)
    a = turned([(0, 0), (r, 0), (r, length - r * 4), (r * 2.4, length - r * 4), (0, length)], ORANGE, t, shine=0)
    a.GetProperty().SetAmbient(.6)
    return a


def moved(parts, x, y, z):
    for a in parts:
        t = vtk.vtkTransform()
        t.Translate(x, y, z)
        t.Concatenate(a.GetUserTransform() or vtk.vtkTransform())
        a.SetUserTransform(t)
    return parts


def along(distance):
    """A move straight out of the glass."""
    return 0, -math.sin(math.radians(TILT)) * distance, math.cos(math.radians(TILT)) * distance


def render(name, parts, eye, size=(1200, 900), labels=(), up=(0, 0, 1)):
    """Draw parts from the direction of eye. Labels are (text, point, offset in pixels)."""
    ren = vtk.vtkRenderer()
    ren.SetBackground(rgb(PAPER))
    for a in parts:
        ren.AddActor(a)
    ren.RemoveAllLights()
    for where, power in (((-.5, .9, 1), .75), ((1, .3, .6), .35), ((0, -.6, .6), .25)):
        light = vtk.vtkLight()
        light.SetLightTypeToCameraLight()
        light.SetPosition(where)
        light.SetIntensity(power)
        ren.AddLight(light)
    camera = ren.GetActiveCamera()
    camera.SetFocalPoint(0, 0, 0)
    camera.SetPosition(eye)
    camera.SetViewUp(up)
    camera.SetViewAngle(18)
    ren.ResetCamera()
    camera.Zoom(1.1)
    ren.ResetCameraClippingRange()
    shade = vtk.vtkSSAOPass()
    steps = vtk.vtkRenderStepsPass()
    shade.SetDelegatePass(steps)
    shade.SetRadius(9)
    shade.SetBias(.15)
    shade.SetKernelSize(160)
    shade.BlurOn()
    ren.SetPass(shade)
    window = vtk.vtkRenderWindow()
    window.SetOffScreenRendering(1)
    window.SetMultiSamples(0)
    window.SetSize(size[0] * SCALE, size[1] * SCALE)
    window.AddRenderer(ren)
    window.Render()
    grab = vtk.vtkWindowToImageFilter()
    grab.SetInput(window)
    grab.ReadFrontBufferOff()
    with tempfile.TemporaryDirectory() as folder:
        writer = vtk.vtkPNGWriter()
        writer.SetFileName(folder + "/x.png")
        writer.SetInputConnection(grab.GetOutputPort())
        writer.Write()
        image = Image.open(folder + "/x.png").convert("RGB")
    # Frame the parts with an even margin, leaving room for labels.
    empty = Image.new("RGB", image.size, image.getpixel((2, 2)))
    x0, y0, x1, y1 = ImageChops.difference(image, empty).convert("L").point(lambda v: 255 * (v > 6)).getbbox()
    wide = max((x1 - x0) * (1.5 if labels else 1.16), (y1 - y0) * 1.16 * size[0] / size[1])
    tall = wide * size[1] / size[0]
    left, top = (x0 + x1 - wide) / 2, (y0 + y1 - tall) / 2
    height, grow = image.height, size[0] * SCALE / wide
    image = image.transform((size[0] * SCALE, size[1] * SCALE), Image.Transform.AFFINE,
                            (1 / grow, 0, left, 0, 1 / grow, top), Image.Resampling.BICUBIC, fillcolor=empty.getpixel((0, 0)))
    draw = ImageDraw.Draw(image)
    face = ImageFont.truetype("/System/Library/Fonts/SFNS.ttf", 30 * SCALE)
    face.set_variation_by_name("Semibold")
    for text, at, (dx, dy) in labels:
        ren.SetWorldPoint(*at, 1)
        ren.WorldToDisplay()
        x, y, _ = ren.GetDisplayPoint()
        x, y = (x - left) * grow, (height - y - top) * grow
        tx, ty = x + dx * SCALE, y + dy * SCALE
        draw.line((x, y, tx, ty), fill="#6b7280", width=2 * SCALE)
        draw.ellipse((x - 5 * SCALE, y - 5 * SCALE, x + 5 * SCALE, y + 5 * SCALE), fill="#6b7280")
        draw.text((tx + (10 if dx >= 0 else -10) * SCALE, ty), text, font=face, anchor="lm" if dx >= 0 else "rm", fill="#20242c")
    image.resize(size, Image.Resampling.LANCZOS).save(OUT / f"{name}.png", optimize=True)


def main():
    with tempfile.TemporaryDirectory() as folder:
        plug = [point(0, 18.5, z) for z in (-31, -36, -44)]
        # From the socket, down between the pegs and out of the notch at the back.
        lead = [point(0, 18.5, -46), point(0, 18.5, -52), (0, 30, 10), (.5, 33, 6.5), (-.3, 38, 6), (.3, 42, 5.8), (0, 48, 5), (0, 56, 4.5)]
        tail = [(0, 70, 2.5), (6, 90, 2), (20, 110, 2)]
        cable = lambda end=(): [tube(plug, 3.6, "#1d2026"), tube(lead + list(end), 1.45, "#1d2026")]

        shift = lambda at, by: tuple(a + b for a, b in zip(at, by))
        render("hero", dial(folder) + [cup(), body(), base()] + cable(tail[:2]), (-120, -330, 190), (1200, 800))

        far, near = along(100), along(50)
        render("parts", moved(dial(folder), *far) + moved([cup()], *near) + [body()] + moved(quarters(), 0, 0, -36) + moved([base()], 0, 0, -58),
               (-330, -260, 150), (1200, 1200),
               [("Dial", shift(point(30, -25, -7), far), (70, 20)), ("Cup", shift(point(19, -17, -34), near), (110, 30)),
                ("Body", (24, -28, 18), (110, 10)), ("16 quarters", (21, -16, -33), (120, -10)), ("Base", (27, -26, -56), (110, 20))])

        out = along(38)
        render("step-1", moved(dial(folder), *out) + [cup(), arrow(shift(point(-52, 0, -5), out), point(-52, 0, -18))],
               (-190, 240, 100), labels=[("USB socket", shift(point(0, 22.2, -29.2), out), (-210, 30)), ("Tab", point(0, 30.4, -17), (-190, -10))])
        out = along(45)
        render("step-2", moved(dial(folder) + [cup()], *out) + [body(), arrow(shift(point(-54, 0, -8), out), point(-54, 0, -8))], (-260, -250, 170))
        render("step-3", dial(folder) + [cup(), body()] + cable(tail[:1]), (-60, 60, -300), up=(0, 1, .4),
               labels=[("USB IN", point(0, 18.5, -40), (330, -60)), ("Notch", (0, 51, 4), (170, -50))])
        render("step-4", [base()] + quarters() + [tube([(0, 24, 26)] + lead[2:] + tail[:1], 1.45, "#1d2026")], (-120, 200, 260),
               labels=[("7 quarters", (-20, 20, 14), (290, 50)), ("1 quarter", (13.6, -7, 3.4), (-250, -90)), ("Pegs", (3.2, 38, 9.5), (-230, 60))])
        render("step-5", moved(dial(folder) + [cup(), body()], 0, 0, 34) + [base()] + quarters()
               + [tube([(0, 20, 50), (0, 25, 30)] + lead[2:] + tail[:1], 1.45, "#1d2026"), arrow((-56, 8, 40), (-56, 8, 14))], (-200, 260, 80))


if __name__ == "__main__":
    main()
