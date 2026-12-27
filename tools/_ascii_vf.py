"""ASCII-rasterize glyphs straight from the compiled VF so the shapes can be
inspected without any image library.  Uses DecomposingRecordingPen (curves ->
line segments) then even-odd point-in-polygon fill."""
import sys

from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont
from fontTools.pens.recordingPen import RecordingPen

VF = r"build\Dielectric[wght].ttf"


def glyph_polys(font, gname):
    gs = font.getGlyphSet()
    pen = RecordingPen()          # compiled glyphs are pure polygons (no curves)
    gs[gname].draw(pen)
    polys, cur = [], []
    for op, args in pen.value:
        if op == "moveTo":
            if len(cur) > 2:
                polys.append(cur)
            cur = [args[0]]
        elif op == "lineTo":
            cur.append(args[0])
        elif op == "closePath":
            if len(cur) > 2:
                polys.append(cur)
            cur = []
    if len(cur) > 2:
        polys.append(cur)
    return polys


def inside(polys, x, y):
    """Even-odd crossing number."""
    cnt = 0
    for poly in polys:
        n = len(poly)
        for i in range(n):
            x0, y0 = poly[i]
            x1, y1 = poly[(i + 1) % n]
            if (y0 > y) != (y1 > y):
                xin = x0 + (y - y0) * (x1 - x0) / (y1 - y0)
                if xin > x:
                    cnt += 1
    return cnt % 2 == 1


def raster(font, gname, cols=44, rows=26):
    polys = glyph_polys(font, gname)
    if not polys:
        print(f"  {gname}: (empty)")
        return
    xs = [p[0] for poly in polys for p in poly]
    ys = [p[1] for poly in polys for p in poly]
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(ys), max(ys)
    # keep aspect ratio roughly (font units are square)
    pad = 0.06 * max(x1 - x0, y1 - y0, 1)
    x0 -= pad; x1 += pad; y0 -= pad; y1 += pad
    out = []
    for r in range(rows):
        yy = y1 - (r + 0.5) * (y1 - y0) / rows   # top -> bottom
        line = []
        for c in range(cols):
            xx = x0 + (c + 0.5) * (x1 - x0) / cols
            line.append("#" if inside(polys, xx, yy) else " ")
        out.append("".join(line).rstrip())
    print(f"  {gname}  ({len(polys)} contour(s)):")
    print("\n".join("    " + ln for ln in out))


for wght in (400, 100):
    f = TTFont(VF)
    inst = instantiateVariableFont(f, {"wght": wght}, inplace=True)
    print(f"\n===== wght {wght} =====")
    for g in ("H", "A", "R", "zero"):
        raster(inst, g)
