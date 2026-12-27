"""Render sample text from the compiled variable font (not the intermediate
contours) at several wght values, to prove the .ttf works end-to-end.
Writes build/preview/vf-sample.svg."""
import sys

from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont
from fontTools.pens.svgPathPen import SVGPathPen

VF = r"build\Dielectric[wght].ttf"
OUT = r"build\preview\vf-sample.svg"
WEIGHTS = [100, 250, 400]
TEXT = "DIELECTRIC 0123"
UPM = 2048
SCALE = 1.0 / UPM   # font units -> em fractions; multiplied by PX below
PX = 48          # px per em
LINE_H = 90

# discover which characters are actually mapped
probe = TTFont(VF)
cmap = probe.getBestCmap()
missing = [c for c in TEXT if ord(c) not in cmap]
print("characters missing from the VF cmap:", missing or "(none)")


def render_row(font, text, y_offset):
    glyph_set = font.getGlyphSet()
    cmap = font.getBestCmap()
    parts = []
    x = 0.0
    for ch in text:
        gname = cmap.get(ord(ch))
        if gname is None:
            x += 0.6 * PX
            continue
        pen = SVGPathPen(glyph_set)
        glyph_set[gname].draw(pen)
        d = pen.getCommands()
        if d:
            # font units are y-up; SVG is y-down -> flip via transform per glyph
            adv = font["hmtx"][gname][0] * SCALE * PX
            parts.append(
                f'<g transform="translate({x:.2f},{y_offset:.2f}) '
                f'scale({SCALE * PX},{-SCALE * PX})">'
                f'<path d="{d}"/></g>')
            x += adv
    return "\n".join(parts), x


rows = []
width = 0
for i, w in enumerate(WEIGHTS):
    f = TTFont(VF)
    inst = instantiateVariableFont(f, {"wght": w}, inplace=True)
    y = (i + 1) * LINE_H
    row_svg, row_w = render_row(inst, TEXT, y)
    width = max(width, row_w)
    rows.append(f'  <text x="10" y="{y - 60:.0f}" font-size="16" '
                f'font-family="monospace" fill="#888">wght {w}</text>')
    rows.append(row_svg)

svg = [f'<svg xmlns="http://www.w3.org/2000/svg" '
       f'width="{width + 40:.0f}" height="{len(WEIGHTS) * LINE_H + 40}" '
       f'viewBox="0 0 {width + 40:.0f} {len(WEIGHTS) * LINE_H + 40}">',
       '  <rect width="100%" height="100%" fill="white"/>',
       '  <g fill="#111">']
svg += rows
svg += ['  </g>', '</svg>', ""]
with open(OUT, "w", encoding="utf-8") as fh:
    fh.write("\n".join(svg))
print(f"wrote {OUT}")
