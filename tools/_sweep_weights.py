"""Sweep the built VF: per-glyph validity + perimeter deviation at master
and non-master weights, plus ASCII rasters of key glyphs at wght 700."""
import math, sys
sys.path.insert(0, "tools")
from fontTools.designspaceLib import DesignSpaceDocument
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont
from shapely.geometry import Polygon

PATH = r"build\Dielectric[wght].ttf"
DS = r"build\Dielectric.designspace"
MASTERS = sorted(int(s.location["Weight"]) for s in
                 DesignSpaceDocument.fromfile(DS).sources)
# weights away from the masters: what interpolation (not the masters) delivers
WEIGHTS = sorted(set(MASTERS + [175, 325, 500, 650, 700, 750, 875, 950, 1100, 1150,
                                1300, 1500, 1550]))

def rings_at(w):
    tt = TTFont(PATH)
    instantiateVariableFont(tt, {"wght": w}, inplace=True)
    out = {}
    for name in tt.getGlyphOrder():
        if name == ".notdef":
            continue
        g = tt["glyf"][name]
        if g.numberOfContours == 0:
            out[name] = []
            continue
        coords, endpts, _ = g.getCoordinates(tt["glyf"])
        rings, start = [], 0
        for e in endpts:
            rings.append(list(coords[start:e + 1]))
            start = e + 1
        out[name] = rings
    return out

def perim(ring):
    n = len(ring)
    return sum(math.hypot(ring[(i + 1) % n][0] - ring[i][0],
                          ring[(i + 1) % n][1] - ring[i][1]) for i in range(n))

def expected_perim(name, ri, w):
    """Piecewise-linear perimeter through the master weights."""
    ps = []
    for mw in MASTERS:
        cs = data[mw][name]
        ps.append(perim(cs[ri]) if ri < len(cs) else 0.0)
    for i in range(len(MASTERS) - 1):
        if MASTERS[i] <= w <= MASTERS[i + 1]:
            t = (w - MASTERS[i]) / (MASTERS[i + 1] - MASTERS[i])
            return ps[i] + t * (ps[i + 1] - ps[i])
    return ps[-1]

data = {w: rings_at(w) for w in WEIGHTS}
names = sorted(data[400])
print(f"sweeping {len(names)} glyphs x {len(WEIGHTS)} weights")
problems = []
for name in names:
    for w in WEIGHTS:
        rings = data[w][name]
        for ri, ring in enumerate(rings):
            if len(ring) < 3:
                continue
            _xs = [p[0] for p in ring]
            _ys = [p[1] for p in ring]
            if max(_xs) - min(_xs) <= 1.5 and max(_ys) - min(_ys) <= 1.5:
                continue  # intentionally collapsed degenerate contour
            _poly = Polygon(ring)
            if not _poly.is_valid:
                # Zero-area pinch touches pass the build gate (render fine);
                # only true crossings (area-changing) are problems here.
                if abs(_poly.buffer(0).area - _poly.area) > 2e-3 * max(1.0, _poly.area):
                    problems.append((name, w, f"ring{ri} invalid"))
                    continue
            exp = expected_perim(name, ri, w)
            got = perim(ring)
            if exp > 0 and abs(got - exp) / exp > 0.12:
                problems.append((name, w, f"ring{ri} perim dev {abs(got-exp)/exp*100:.0f}%"))
print(f"problems: {len(problems)}")
for p in problems[:30]:
    print("  ", p)

def raster(rings, cols=44, rows=20):
    """Nonzero-winding raster (TrueType fill rule; overlapping per-stroke
    contours must fill as their union, not even-odd)."""
    pts = [p for r in rings for p in r]
    if not pts:
        return "(blank)"
    x0 = min(p[0] for p in pts); x1 = max(p[0] for p in pts)
    y0 = min(p[1] for p in pts); y1 = max(p[1] for p in pts)
    lines = []
    for ry in range(rows):
        y = y1 - (ry + 0.5) * (y1 - y0) / rows
        crossings = []
        for ring in rings:
            n = len(ring)
            for i in range(n):
                ax, ay = ring[i]; bx, by = ring[(i + 1) % n]
                if ay == by:
                    continue
                if (ay <= y < by) or (by <= y < ay):
                    crossings.append((ax + (y - ay) * (bx - ax) / (by - ay),
                                      1 if by > ay else -1))
        crossings.sort()
        row = []
        wn = 0
        ci = 0
        for cx in range(cols):
            x = x0 + (cx + 0.5) * (x1 - x0) / cols
            while ci < len(crossings) and crossings[ci][0] < x:
                wn += crossings[ci][1]
                ci += 1
            row.append("#" if wn != 0 else " ")
        lines.append("".join(row))
    return "\n".join(lines)

for nm in ("w", "S", "M", "H"):
    print(f"\n=== {nm} at wght 700 ===")
    print(raster(data[700][nm]))
