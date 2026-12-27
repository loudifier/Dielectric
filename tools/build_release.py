#!/usr/bin/env python3
"""Stage the release bundle in build/dist/.

Input : build/Dielectric[wght].ttf   (from tools/skelfont.py --kicad kicad --build)
Output: build/dist/Dielectric_variable.ttf     the variable font
        build/dist/Dielectric-<Style>.ttf      one static per named weight
        build/dist/OFL.txt                     the font license

The statics are instanced from the variable font.  That is exact for this
design: every outline is an analytic capsule whose vertices are affine in
wght, so instancing only loses integer rounding (measured <= 0.56 units
against true stroking).  Each static gets RIBBI name records, an OS/2 weight
class, and the bold fsSelection/macStyle bits so it behaves as a standalone
style in applications.

The weight list is imported from skelfont.NAMED_INSTANCES so the STAT axis
labels and the shipped statics can never drift apart.
"""

import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont

from skelfont import NAMED_INSTANCES

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VF = os.path.join(ROOT, "build", "Dielectric[wght].ttf")
LICENSE = os.path.join(ROOT, "OFL.txt")
DIST = os.path.join(ROOT, "build", "dist")

FAMILY = "Dielectric"
DEFAULT_WEIGHT = 400
BOLD_MIN = 600          # weights at/above this get the BOLD bits


def style_names(weight, style):
    """nameID -> string records for one static (RIBBI naming)."""
    default = weight == DEFAULT_WEIGHT
    return {
        1: FAMILY,                                          # family
        2: "Regular" if default else style,                 # subfamily
        3: FAMILY if default else f"{FAMILY}-{style}",      # unique ID
        4: FAMILY if default else f"{FAMILY} {style}",      # full name
        6: f"{FAMILY}-Regular" if default else f"{FAMILY}-{style}",  # PS name
    }


def instance(weight, style):
    font = TTFont(VF)
    # Names, weight class and bold bits are set explicitly below, so let the
    # instancer leave the name table alone.
    instantiateVariableFont(font, {"wght": weight}, inplace=True,
                            updateFontNames=False)

    names = style_names(weight, style)
    for name_id, value in names.items():
        # Windows (UTF-16BE) and classic Mac (Roman) name records.
        font["name"].setName(value, name_id, 3, 1, 0x409)
        font["name"].setName(value, name_id, 1, 0, 0)

    os2 = font["OS/2"]
    os2.usWeightClass = weight
    bold = weight >= BOLD_MIN
    # keep USE_TYPO_METRICS and friends; set exactly one of REGULAR/BOLD
    os2.fsSelection = (os2.fsSelection & ~0x60) | (0x20 if bold else 0x40)
    font["head"].macStyle = (font["head"].macStyle & ~1) | (1 if bold else 0)
    return font


def main():
    if not os.path.exists(VF):
        sys.exit(f"missing {VF} - run `python tools/skelfont.py --kicad kicad --build` first")
    os.makedirs(DIST, exist_ok=True)

    vf_out = os.path.join(DIST, "Dielectric_variable.ttf")
    shutil.copyfile(VF, vf_out)
    print(f"  {os.path.relpath(vf_out, ROOT).replace(os.sep, '/')}")

    for weight, style in NAMED_INSTANCES:
        font = instance(weight, style)
        out = os.path.join(DIST, f"{FAMILY}-{style}.ttf")
        font.save(out)
        print(f"  {os.path.relpath(out, ROOT).replace(os.sep, '/')}  (wght {weight})")

    shutil.copyfile(LICENSE, os.path.join(DIST, "OFL.txt"))
    print("  OFL.txt")
    print(f"staged {len(NAMED_INSTANCES) + 2} files in build/dist/")


if __name__ == "__main__":
    main()