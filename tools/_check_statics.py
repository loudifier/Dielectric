import os
import sys

sys.path.insert(0, "tools")
from fontTools.ttLib import TTFont
from fontTools.pens.boundsPen import BoundsPen

DIST = "build/dist"
ok = True
for fn in sorted(os.listdir(DIST)):
    if not fn.endswith(".ttf") or fn == "Dielectric_variable.ttf":
        continue
    f = TTFont(os.path.join(DIST, fn))
    names = {n.nameID: n.toUnicode() for n in f["name"].names
             if n.platformID == 3 and n.nameID in (1, 2, 3, 4, 6)}
    mac = {n.nameID for n in f["name"].names if n.platformID == 1}
    w = f["OS/2"].usWeightClass
    fs = f["OS/2"].fsSelection
    ms = f["head"].macStyle
    has_fvar = "fvar" in f
    bp = BoundsPen(None)
    f["glyf"]["H"].draw(bp, f.getGlyphSet())
    print(f"{fn:28s} w={w:4d} fs={fs:3d} macStyle={ms} fvar={has_fvar} "
          f"H=({bp.bounds[0]},{bp.bounds[1]},{bp.bounds[2]},{bp.bounds[3]}) "
          f"names={names} macIDs={sorted(mac)}")
    if has_fvar:
        ok = False
        print("  !! fvar still present")
print("OK" if ok else "PROBLEMS")