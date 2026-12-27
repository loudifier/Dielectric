"""Does the shipped master set reproduce true stroking across the axis?

Segment-capsule outlines are affine in the pen radius, so the two extremes
plus the axis-default master should determine *every* weight exactly.  The
built VF is probed at weights with no master nearby:

  1. shape level - every instance contour must coincide with the analytic
     capsule at that radius (contour order is ufo2ft's business, so contours
     are matched by geometry, not index);
  2. fill level  - exact area symmetric difference between the instance fill
     and ground-truth round-pen stroking at the same weight (both at the
     shipped cap resolution), plus the worst distance from an instance point
     to the truth boundary.
"""
import json, os, sys

sys.path.insert(0, "tools")
import skelfont as sk
import kicad_input as ki
from shapely.geometry import Point, Polygon
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont

PATH = r"build\Dielectric[wght].ttf"
INFO = json.load(open("build/build-info.json", encoding="utf-8"))
CAP = INFO["cap_points"]
MASTERS = INFO["masters"]
QUAD = max(1, CAP // 4)
# weights deliberately far from every master: pure interpolation
WEIGHTS = [w for w in (120, 175, 250, 325, 460, 550, 650, 720, 800, 875, 950, 990,
                       1050, 1100, 1150, 1250, 1400, 1500, 1550)
           if all(abs(w - m) > 20 for m in MASTERS)]
VTOL = 2.5      # glyf integer rounding of masters + integer deltas
FILL_TOL = 1.0  # % of the truth area
PROBE = ("A", "H", "S", "a", "e", "g", "m", "s", "w", "z", "eight", "percent",
         "at", "copyright", "registered", "i", "exclam", "dollar", "Q", "section")

glyphs, uni2name = ki.load_kicad("kicad")
skeletons, _ = sk.compose_skeletons(glyphs, uni2name, verbose=False)
names = [n for n in sorted(skeletons)
         if n != ".notdef" and n not in set(INFO["static"])]
print(f"{os.path.getsize(PATH) / 1024:.0f} KiB, {len(MASTERS)} masters "
      f"{MASTERS}, caps {CAP} points, {len(names)} variable glyphs, "
      f"probing {WEIGHTS}")


def instance(w):
    tt = TTFont(PATH)
    instantiateVariableFont(tt, {"wght": w}, inplace=True)
    out = {}
    for name in names:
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


def ring_dev(a, b):
    """Worst coordinate difference between two rings (same point count),
    allowing a rotated start point if the direct comparison fails."""
    dev = lambda s: max(abs(b[(i + s) % len(a)][k] - a[i][k])
                        for i in range(len(a)) for k in (0, 1))
    d = dev(0)
    if d <= VTOL:
        return d
    return min(dev(s) for s in range(1, len(a)))


def match_dev(got, exp):
    """Match instance contours to expected contours by geometry (ufo2ft may
    reorder contours and uses the opposite path-direction convention from our
    internal representation, which is irrelevant under nonzero fill); returns
    the worst deviation, or None if the point structure cannot be matched."""
    if len(got) != len(exp):
        return None, f"contour count {len(got)} != {len(exp)}"
    used, worst = set(), 0.0
    for a in exp:
        cand = []
        for j, b in enumerate(got):
            if j in used or len(b) != len(a):
                continue
            cand.append((min(ring_dev(a, b), ring_dev(a, b[::-1])), j))
        if not cand:
            return None, "no contour with matching point count"
        d, j = min(cand)
        used.add(j)
        worst = max(worst, d)
    return worst, None


def fill_stats(cand_cs, truth_cs):
    """(area symdiff as % of truth, worst instance-point distance to truth
    boundary) -- exact polygon arithmetic, no raster noise.  _filled_geom
    reads each ring's own signed area, so ufo2ft's reversed path direction in
    glyf does not confuse the comparison."""
    cg = sk._filled_geom(cand_cs)
    tg = sk._filled_geom(truth_cs)
    if tg.is_empty:
        return (0.0 if cg.is_empty else 100.0), 0.0
    sym = cg.symmetric_difference(tg).area / tg.area * 100.0
    od = 0.0
    for c in cand_cs:
        for p in c[::3]:
            od = max(od, tg.distance(Point(p)))
    return sym, od


vert_bad, worst_vert, sym_bad, worst_sym = [], 0.0, [], (0.0, None, 0.0, None)
for w in WEIGHTS:
    data = instance(w)
    r = sk.stroke_sfd(w) / 2 * sk.SCALE
    pw, worst_glyph = 0.0, None
    for n in names:
        exp = sk.stroke_outlines_per_segment(skeletons[n], [r], CAP)[0]
        dev, err = match_dev(data[n], exp)
        if dev is None:
            vert_bad.append((n, w, err))
            continue
        if dev > pw:
            pw, worst_glyph = dev, n
        if dev > worst_vert:
            worst_vert = dev
        if dev > VTOL:
            vert_bad.append((n, w, f"vertex dev {dev:.1f}u"))
    sym_worst = (0.0, None, 0.0)
    for n in [p for p in PROBE if p in names]:
        truth = sk.stroke_glyph(skeletons[n], r, quad_segs=QUAD)
        sym, od = fill_stats(data[n], truth)
        if sym > sym_worst[0]:
            sym_worst = (sym, n, od)
    if sym_worst[0] > worst_sym[0]:
        worst_sym = sym_worst + (w,)
    print(f"  wght {w:4d}: worst shape dev {pw:5.2f}u ({worst_glyph})   "
          f"worst fill symdiff {sym_worst[0]:.3f}% ({sym_worst[1]}, "
          f"outside {sym_worst[2]:.2f}u)")

print(f"\nshape deviations over {len(names)} glyphs x {len(WEIGHTS)} weights: "
      f"{len(vert_bad)} above {VTOL}u (worst {worst_vert:.2f}u)")
for b in vert_bad[:15]:
    print("  ", b)
n_pts = sum(len(r) for g in instance(400).values() for r in g)
print(f"glyf points at wght 400: {n_pts}")
print(f"worst fill symdiff vs true stroking: {worst_sym[0]:.3f}% "
      f"({worst_sym[1]} at wght {worst_sym[3]}, outside {worst_sym[2]:.2f}u, "
      f"tolerance {FILL_TOL}%)")
assert not vert_bad, "interpolation does not match analytic capsules"
assert worst_sym[0] <= FILL_TOL, "instances do not match true stroking"
print("INTERPOLATION OK: the shipped masters describe the whole axis")
