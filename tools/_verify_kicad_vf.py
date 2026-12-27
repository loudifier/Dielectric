"""Verify the KiCad-built VF against the reference TTF + GF Latin Core."""
import json
import sys

sys.path.insert(0, "tools")
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont
from gf_core import gf_latin_core_codepoints

INFO = json.load(open("build/build-info.json", encoding="utf-8"))
vf = TTFont(r"build\Dielectric[wght].ttf")
ref = TTFont("Dielectric-Regular.ttf")
glyphs = vf.getGlyphOrder()
cmap = vf.getBestCmap()
print(f"VF glyphs: {len(glyphs)}  (expect 129 = .notdef + 128 GF-covered)")
print(f"build: masters {INFO['masters']}, caps {INFO['cap_points']} points, "
      f"{INFO['segment_composed']} segment-composed, {len(INFO['static'])} static")
print(f"fvar axes: {[(a.axisTag, a.minValue, a.defaultValue, a.maxValue) for a in vf['fvar'].axes]}")
print(f"gvar present: {'gvar' in vf}, glyphs with deltas: {len(vf['gvar'].variations)}")

_FONTS = {}


def font_at(wght):
    if wght not in _FONTS:
        t = TTFont(r"build\Dielectric[wght].ttf")
        instantiateVariableFont(t, {"wght": wght}, inplace=True)
        _FONTS[wght] = t
    return _FONTS[wght]


def rings_at(wght, name):
    g = font_at(wght)["glyf"][name]
    if g.numberOfContours == 0:
        return []
    c, e, _ = g.getCoordinates(font_at(wght)["glyf"])
    rings, start = [], 0
    for end in e:
        rings.append(list(c[start:end + 1]))
        start = end + 1
    return rings


def bounds_at(wght, name):
    t = font_at(wght)
    g = t["glyf"][name]
    if g.numberOfContours == 0:
        return None
    c, _, _ = g.getCoordinates(t["glyf"])
    xs = [p[0] for p in c]; ys = [p[1] for p in c]
    adv = t["hmtx"][name][0]
    return (min(xs), min(ys), max(xs), max(ys)), adv

for name in ("A", "H", "a", "r", "z", "at", "AE"):
    print(f"  {name:3s} wght400={bounds_at(400, name)}  wght100={bounds_at(100, name)}")

print(f"ref 'A' bounds: {ref['glyf']['A'].xMin, ref['glyf']['A'].yMin, ref['glyf']['A'].xMax, ref['glyf']['A'].yMax} adv={ref['hmtx']['A'][0]}")

gf = gf_latin_core_codepoints()
covered = sorted(cp for cp in gf if cp in cmap)
missing = sorted(cp for cp in gf if cp not in cmap)
print(f"GF Latin Core cps in cmap: {len(covered)}/{len(gf)}; not yet drawn: {len(missing)}")
extra = sorted(set(cmap) - set(gf))
print(f"cmap cps outside GF Core: {[f'U+{c:04X}' for c in extra]}")
print("static check: 'a' same at 100/400:", bounds_at(100, "a") == bounds_at(400, "a"))
print("varying check: 'A' differs:", bounds_at(100, "A") != bounds_at(400, "A"))
assert bounds_at(400, "A")[0] == (79, 0, 866, 1575), bounds_at(400, "A")
assert bounds_at(400, "A")[1] == 945
ax = vf["fvar"].axes[0]
print(f"fvar wght: min={ax.minValue} default={ax.defaultValue} max={ax.maxValue}")
assert (ax.minValue, ax.defaultValue, ax.maxValue) == tuple(INFO["axis"]), INFO["axis"]
n_pts = sum(len(r) for n in glyphs for r in rings_at(400, n))
print(f"glyf points at wght 400: {n_pts}; "
      f"OS/2.usWeightClass: {vf['OS/2'].usWeightClass}")
if "STAT" in vf:
    st = vf["STAT"].table
    vals = []
    for r in (getattr(st.AxisValueArray, "AxisValue", None) or []):
        nid = getattr(r, "ValueNameID", None)
        vals.append((getattr(r, "Value", None),
                     vf["name"].getDebugName(nid) if nid is not None else None))
    print(f"STAT named instances: {sorted(vals, key=lambda t: t[0] or 0)}")
    assert st.AxisValueCount == len(vals), "STAT count mismatch"
# padding-rescued glyphs: outlines at 400 unchanged, now vary to the axis top
TOP = INFO["axis"][2]
assert bounds_at(400, "r")[0] == (158, 0, 788, 945), bounds_at(400, "r")
assert bounds_at(400, "z")[0] == (79, 0, 866, 945), bounds_at(400, "z")
assert bounds_at(100, "z")[0] == (138, 59, 807, 886), bounds_at(100, "z")  # thin capsule exact
assert bounds_at(100, "r") != bounds_at(TOP, "r"), "r must vary to top"
assert bounds_at(100, "z") != bounds_at(TOP, "z"), "z must vary to top"
assert bounds_at(400, "H") != bounds_at(TOP, "H"), "H must vary to top"
# midpoint sanity (no explosion/twist): bounds nest between masters
for nm in ("r", "z", "H"):
    b100, b250, b400 = bounds_at(100, nm)[0], bounds_at(250, nm)[0], bounds_at(400, nm)[0]
    for i in range(4):
        lo, hi = min(b100[i], b400[i]), max(b100[i], b400[i])
        assert lo - 2 <= b250[i] <= hi + 2, (nm, i, b250)
print(f"r/z/H vary to {TOP}, 400-outlines unchanged, midpoints sane")
# counters close by themselves: overlapping capsules, no degenerate contours
assert bounds_at(100, "a") != bounds_at(TOP, "a"), "a must vary"
assert bounds_at(100, "e") != bounds_at(TOP, "e"), "e must vary"
assert all(len(r) in (INFO["cap_points"], INFO["cap_points"] + 2)
           for r in rings_at(TOP, "a")), "a must be pure segment capsules"
print("'a'/'e' vary; 'a' contours are all capsules (no patched contours)")
print("VF VERIFIED")
