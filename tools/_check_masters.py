"""Every VF instance (masters *and* the weights in between) must have the
bounds of directly-stroked outlines: interpolation may not gain or lose
extent, and non-master weights are part of the contract because segment
masters are affine in wght."""
import json, sys

sys.path.insert(0, "tools")
import skelfont as sk
import kicad_input as ki
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont

PATH = r"build\Dielectric[wght].ttf"
INFO = json.load(open("build/build-info.json", encoding="utf-8"))
MASTERS = INFO["masters"]
# stroke the truth with the same arc resolution the shipped caps use, so the
# only remaining difference is glyf integer rounding
QUAD = max(1, INFO["cap_points"] // 4)
STATIC = set(INFO["static"])
# in-between weights: what interpolation (not the masters) has to deliver
WEIGHTS = sorted(set(MASTERS + [175, 325, 550, 700, 850, 950, 1100, 1150,
                                1300, 1500, 1550]))
TOL = 4.0  # glyf rounding slack (integer masters + integer deltas)

glyphs, uni2name = ki.load_kicad("kicad")
skeletons, _ = sk.compose_skeletons(glyphs, uni2name, verbose=False)
print(f"masters: {MASTERS}  caps: {INFO['cap_points']} points "
      f"({INFO['segment_composed']} segment-composed, {len(STATIC)} static)")


def s_bounds(name, w):
    cs = sk.stroke_glyph(skeletons[name], sk.stroke_sfd(w) / 2 * sk.SCALE,
                         quad_segs=QUAD)
    pts = [p for c in cs for p in c]
    if not pts:
        return None
    return (min(p[0] for p in pts), min(p[1] for p in pts),
            max(p[0] for p in pts), max(p[1] for p in pts))


bad, worst = [], 0.0
for w in WEIGHTS:
    tt = TTFont(PATH)
    instantiateVariableFont(tt, {"wght": w}, inplace=True)
    for name in skeletons:
        if name == ".notdef":
            continue
        exp = s_bounds(name, 400 if name in STATIC else w)
        g = tt["glyf"][name]
        if exp is None:
            if g.numberOfContours:
                bad.append((name, w, "should be blank"))
            continue
        got = (g.xMin, g.yMin, g.xMax, g.yMax)
        dev = max(abs(got[i] - exp[i]) for i in range(4))
        worst = max(worst, dev)
        if dev > TOL:
            bad.append((name, w, f"vf={got} exp={[round(v) for v in exp]}"))
print(f"instances checked: {len(WEIGHTS)} weights x {len(skeletons)} glyphs; "
      f"max bounds deviation {worst:.1f} units")
print(f"bounds mismatches: {len(bad)}")
for b in bad[:20]:
    print("  ", b)
assert not bad
print("MASTERS OK")
