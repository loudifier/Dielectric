# Dielectric — toolchain research & pipeline

_Status: research + a working proof-of-concept pipeline. This document is the
recommendation; `tools/skelfont.py` is the implementation; `build/` holds the
generated artifacts._

The goal: turn the rough FontForge font (**PCB-routing aesthetic** — grid-snapped
strokes, 45° angles, single uniform stroke width, round endcaps) into

1. a proper **variable typeface** (at minimum a stroke-width axis), and
2. a **Hershey-style single-stroke font** usable for CNC / pen-plotting, and
   ideally with a path to being a **native KiCad** stroke font with mm-based
   height / width / stroke.

---

## TL;DR — the recommendation

**Keep the skeleton (centreline strokes) as the single source of truth and
drive everything from it with scripts.** One set of centreline strokes expands
programmatically into:

| output | how |
|---|---|
| **Variable TTF** (stroke-width axis) | stroke each skeleton at several widths → UFO masters → designspace → `fontmake` |
| **Hershey / SVG 1.1 stroke font** | emit the skeletons directly (they *are* single-stroke paths) |
| **JSON strokes** | emit the skeletons (for custom renderers / CNC post-processors) |
| **KiCad `newstroke`** | emit the skeletons in KiCad's encoded format (format demo / upstream-MR seed) |

Do **not** try to "design in KiCad and convert to font" — KiCad is not a font
tool and cannot even load a custom stroke font (see §4). Do **not** hand-edit
the expanded outlines per weight — that is exactly the pain the skeleton-first
approach removes.

Toolchain verdicts:

- **Build:** `fontmake` + `fontTools` + `ufo2ft` + `shapely` (all open source,
  scriptable, already proven here). This is the right core.
- **Variable-font editor / QA:** **Fontra** (optional, excellent for inspecting
  and nudging the VF; no stroke features, so it complements rather than replaces
  the pipeline).
- **Stroke-font interchange:** **SVG 1.1 font format** — the modern Hershey
  successor, understood by Inkscape's Hershey Text v3 and the CNC ecosystem.
- **CNC:** the SVG stroke font or the JSON, via **hf2gcode**, **Pen-plotter
  studio**, or **GRBL-Plotter**.
- **Native KiCad:** not possible today without an upstream merge request; see
  §4 for the realistic options.

---

## 1. What exists now (the proof of concept — historical; superseded by §7)

`tools/skelfont.py` reads `Dielectric-strokes.sfd`, extracts the skeleton
(centreline) strokes from each glyph's **Back** layer, resolves `Refer:`
components, and emits every artifact above. Verified results:

- **Source:** 539 glyphs in the SFD → **142 resolved to skeletons** (136
  multi-point, 4 dot-only, 2 intentionally blank). **398 glyphs have no
  extractable skeleton** (mostly accented lowercase, `ae`, `germandbls`,
  `Oslash`, `Thorn`, …) — listed in `build/missing-glyphs.txt`. These need to be
  drawn as skeletons or traced; the PoC covers the extractable subset.
- **Variable font:** `build/Dielectric[wght].ttf`
  - axis `wght` **100 → 400**, default **400** (default sits exactly on the
    existing design weight).
  - **130 glyphs** (129 + `.notdef`). **13 glyphs dropped** because their union
    topology changes across the weight range (see §5): `AE, Ccedilla, a, at,
    currency, mu, ordfeminine, r, registered, section, uni03BC, yen, z`.
  - **Verified:** `fvar`/`gvar` present; `A` bounds at the default master match
    the original static `Dielectric-Regular.ttf` **exactly** `(79, 0, 866, 1575)`
    @2048 upem; advance 945; `fsSelection=192`; `usWeightClass` interpolates
    100→400; instantiation at 100/250/400 works. ASCII-rasterised inspection of
    the compiled font confirms `H`, `A`, `R`, `zero` render correctly and the
    weight axis thickens/thins as expected.
- **Stroke-font exports:** `build/DielectricStroke.svg` (SVG 1.1 stroke font),
  `build/dielectric-strokes.json`, `build/dielectric-kicad-newstroke.txt`
  (94 ASCII glyphs, in KiCad's `newstroke` encoding).
- **Previews:** `build/preview/glyphs.svg`, `weights.svg`, `vf-sample.svg`.

### Design constants used

- upem **2048**; SFD em = **26** (ascent 20 + descent 6), so
  `SCALE = 2048/26`.
- Stroke width mapping: `stroke_sfd_units = wght / 200` (so `wght 400` = the
  current 2-unit "regular" stroke). Pen radius = half that.
- Advance = `round(12 · SCALE) = 945` (matches the existing TTF, monospace).
- Stroking: `shapely` `buffer(cap_style=round, join_style=round, quad_segs=16)`
  — reproduces the Fore-layer geometry (checked: inner apex `19−√2` matches the
  hand-drawn `17.5857864376`).
- Winding: outer CW / holes CCW (TrueType convention) via `orient(poly, -1)`.
- Single-point strokes (period, colon, dieresis …) → circles of stroke-width
  diameter.
- Contour ordering is canonicalised (outers by descending area, then holes; each
  ring rotated to its lexicographically-smallest point) so gvar point indices
  correspond sanely between masters.

### A bug worth recording

The first extraction silently produced a **broken `H`** (two disconnected bars,
no crossbar) and a wrong `ampersand`. Cause: FontForge stores some "straight"
skeleton segments as **degenerate cubic Béziers** (`x1 y1 x2 y2 x y c`), and the
parser read the command letter from the wrong token offset, dropping the curve.
Fixed by parsing the command as the first non-numeric token and **flattening**
cubic/quadratic segments into the polyline (adaptive de Casteljau; the
collinear-control-point "fake curves" collapse to a straight segment, genuine
curves keep the points they need). **Lesson: validate skeleton extraction
glyph-by-glyph — a structurally-wrong skeleton can still pass automated checks.**

---

## 2. Recommended architecture: skeleton-first

```
            ┌─────────────────────────────────────────────┐
            │  centreline skeletons  (the source of truth) │
            │  polylines in a 26-unit em, grid-snapped      │
            └───────────────┬─────────────────────────────┘
                            │
        ┌───────────────────┼─────────────────────────────┐
        │ stroke at width w │ emit as-is                  │ emit as-is
        ▼                   ▼                             ▼
  UFO masters ──► designspace ──► fontmake      SVG 1.1 stroke font   JSON
  (one per wght)                                  (Hershey / CNC)      (renderers)
        │
        ▼
  Variable TTF  (wght axis)
```

Why skeleton-first is the right call for *this* design:

- The aesthetic **is** a set of strokes (uniform width, round caps, 45° grid).
  Representing the glyph as its centreline and *deriving* the outline keeps the
  design intent exact and makes the stroke width a single parameter.
- A **variable stroke-width axis** falls out for free: stroke the same skeleton
  at several widths → masters → `gvar`. (Precedents: **Bloxwap**, **Skel Sans**.)
- The **single-stroke / Hershey** output is the *same* skeleton with no expansion
  — no second design effort, and it stays in sync automatically.
- It is fully **scriptable and diff-able** (text UFOs + a Python generator),
  which suits a grid-snapped, rule-driven design far better than clicking
  outlines in a GUI.

Precedents to study: **Bloxwap** and **Skel Sans** (skeleton→variable),
**LeonSans**, **Inrond**, **Relief SingleLine** (single-stroke / stroke fonts).

---

## 3. Toolchain survey

### 3.1 Font building (the core) — ✅ use this

- **`fontmake`** (github.com/googlefonts/fontmake) — orchestrates
  UFO/designspace → static + variable TTF/OTF. The standard open-source build
  tool. *Used here.*
- **`fontTools`** (github.com/fonttools/fonttools) — the workhorse library:
  `ufoLib`, `designspaceLib`, `varLib` (instancer, builder), `pens`, `ttLib`.
  Everything in the PoC is fontTools-based. *Used here.*
- **`ufo2ft`** — compiles UFO → OpenType (handles winding, `fsSelection`,
  feature compilation). *Used here (via fontmake).*
- **`shapely`** — polygon boolean + `buffer()` for stroking skeletons with round
  caps/joins. *Used here.*
- **`svgwrite`** — writing the SVG stroke-font / previews. *Used here.*

Verdict: this open-source core is correct and sufficient. No commercial font
tool is *required* to build the VF.

### 3.2 Variable-font editor / QA — Fontra (optional, recommended for viewing)

- **Fontra** (github.com/fontra/fontra, docs.fontra.xyz) — open-source
  (GPL-3.0), **browser-based, variable-first** font editor by Black[Foundry] /
  Just van Rossum / Google. Actively developed (v2026.10.x as of late 2026).
  - **Reads & writes UFO and designspace natively; reads TTF/OTF incl. variable;
    exports compiled VF** via **Fontra Pak** (self-contained desktop app for
    Win/mac/Linux). Also a `fontra-glyphs` plugin for `.glyphs` files.
  - Great for **inspecting the VF**: axis sliders, live interpolation, per-source
    glyph editing, source-compatibility ("bug") indicators — i.e. exactly the
    topology-compatibility problems in §5 become visible.
  - **Limitation for us:** it is an **outline** editor. There are **no stroke /
    centreline features** (plugins are only "planned"). So Fontra **complements**
    the skeleton pipeline (view/nudge the compiled VF) but **cannot replace** the
    skeleton→stroke generation.
  - Roadmap notes shaping/OTF-feature support still maturing; direct binary
    TTF/OTF editing is "currently not planned" (export step required).

Verdict: **use Fontra (Pak) as the VF viewer/QA/nudge tool.** Open
`build/Dielectric.designspace` (or the built VF) in it, scrub the `wght` axis,
and spot-check compatibility. Keep generating outlines from skeletons.

Commercial alternatives if a GUI outline editor is wanted later: **Glyphs 3**
(Mac), **FontLab 9** (Win/Mac), **FontCreator 16** (Win) — all can edit VFs and
some (FontCreator, FontLab) have stroke/contour tooling, but none turn a
centreline skeleton set into a stroke-width VF the way the script does.

### 3.3 Source of truth / design input

- Current source is the **KiCad symbol library** (`kicad/font.kicad_sym` +
  `charlist.txt`, §7), with centrelines as polylines on the 1.27 mm grid.
  `tools/kicad_input.py` parses it directly (original s-expression parser —
  no KiCad or FontForge dependency). The original FontForge SFD source and
  its parser were removed once the migration to KiCad was verified; the
  SFD→KiCad migration itself is recorded in §7.

### 3.4 Stroke-font interchange & CNC — SVG 1.1 font format

The modern replacement for the original Hershey `.jhf` data is the **SVG 1.1
font format** (`<font>`/`<glyph>` with stroke-based `<path>`), used by
**Hershey Text v3** for Inkscape and the **oskay/svg-fonts** collection
(gitlab.com/oskay/svg-fonts, Evil Mad Scientist). The PoC emits
`build/DielectricStroke.svg` in this format.

Ecosystem / tools:

- **Inkscape → Extensions → Text → Hershey Text (v3)** — renders text with an
  SVG stroke font to paths; can load custom SVG fonts. (Bundled since Inkscape
  1.0.)
- **Custom Stroke Font** Inkscape extension (github.com/Shriinivas/
  inkscapestrokefont) — create/edit stroke fonts in Inkscape.
- **oskay/svg-fonts** — curated SVG 1.1 fonts; contributions (incl. a matched
  SVG+TTF pair) are welcome — a natural home to publish Dielectric's stroke font.
- **hf2gcode** (github.com/Andy1978/hf2gcode) — Hershey font → **G-code** for
  CNC/GRBL (pen plotter / engraver). `--scale` sets size; z-up/z-down for pen.
- **Pen-plotter studio** (geekychris.github.io/tools/pen-plotter, Nov 2026) —
  SVG + Hershey single-stroke text → **GRBL G-code / HPGL / AxiDraw SVG**, with
  stroke reordering (nearest-neighbour + 2-opt) to cut pen-up travel.
- **GRBL-Plotter** (grbl-plotter.de) — "Create Text" with single-line (Hershey)
  or system fonts, letter height in mm.
- **HersheyFonts** (PyPI, github.com/apshu/HersheyFonts) — Python library with
  built-in fonts + line/stroke iterators (handy for custom post-processing).
- **jvolker/single-line-font-renderer** — browser tool, SVG-font → SVG for CNC.

Verdict: publish the **SVG 1.1 stroke font** (already generated) for
Inkscape/Hershey-Text/CAM use, and keep the **JSON** for custom CNC
post-processors. For direct G-code, feed the SVG/JSON through hf2gcode or
Pen-plotter studio. Note the PoC's SVG/JSON currently cover the extractable
skeleton subset (ASCII-heavy); coverage grows as §5 gaps are filled.

### 3.5 KiCad as a font target — limited (see §4)

KiCad's internal stroke font ("NewStroke"/"Default") is **compiled into the
binary**; there is no supported way to load a custom stroke font. The PoC still
emits `build/dielectric-kicad-newstroke.txt` in KiCad's exact encoding (useful
as a format demo and as the seed for an upstream MR), but KiCad won't read it
without a code change.

---

## 4. Your specific questions, answered

**Q: Design glyphs in KiCad → convert to font?**
No. KiCad is a PCB tool, not a font editor. Its stroke font is a fixed,
built-in C array (`newstroke_font`); `STROKE_FONT::LoadFont(name)` returns
`nullptr` for any name except the built-in, and `FONT::IsStroke()` only matches
"Default Font". Confirmed in current master, in 8.0.0, and across forum threads
(2018 → 2025): the maintainers' position is that custom stroke fonts would
require building the feature in + an MR, and it's considered niche. **Design the
skeletons in a font/script workflow (FontForge Back layer, or plain text), not in
KiCad.** KiCad is a *consumer* at best (via the options below), never the source.

**Q: Fontra or scripts (KiCad→UFO)?**
**Scripts** for generation (that's the PoC), **Fontra** optionally as the VF
viewer/QA tool. There is no meaningful "KiCad→UFO" path (KiCad has no font
source to convert *from*). The productive conversion is **skeleton → UFO → VF**,
which is exactly what `tools/skelfont.py` does. Fontra can open the resulting
`.designspace`/`.ufo`/VF and let you scrub the axis and fix outlines, but it
has no stroke tooling, so it sits *after* the script, not instead of it.

**Q: Make it variable (at least stroke width)?**
Yes — demonstrated. `wght` 100→400 drives stroke width
(`stroke = wght/200` SFD units). The default master is pinned at the existing
design weight so the VF reproduces the current TTF exactly at `wght 400`. Other
axes (e.g. a hypothetical `wght`-independent "cap-height"/`opsz`) are possible
later, but stroke width is the natural axis for this design. Extending the range
heavier is constrained by topology (§5) and by ink overflowing the em box at very
heavy weights (at `wght 900` the cap would reach ~1674 > 1575 design cap).

**Q: Hershey-style single-stroke font for CNC?**
Yes — the skeleton *is* a single-stroke font. The PoC emits an **SVG 1.1 stroke
font** (`build/DielectricStroke.svg`) and **JSON** (`build/dielectric-strokes.json`).
Use Inkscape Hershey Text v3 / oskay-svg-fonts for CAM, or hf2gcode /
Pen-plotter studio / GRBL-Plotter for G-code. Consider contributing the SVG font
to **oskay/svg-fonts** for distribution.

**Q: Native KiCad font with mm-based height/width/stroke (vs fixed-height TTF)?**
KiCad cannot load a custom stroke font today, so "native" means one of:
1. **Upstream MR** — implement `STROKE_FONT::LoadFont` for external files (the
   existing `// TODO: support for other stroke fonts?`), seeded by
   `dielectric-kicad-newstroke.txt`. Real work, uncertain uptake (maintainers
   call it niche), but the only route to a true native stroke font.
2. **Use the VF/outline TTF** — KiCad *can* load normal TrueType/OpenType fonts
   (via harfbuzz) for its outline-font path; you'd set size in KiCad's units and
   lose the "stroke width in mm" control (stroke scales with size).
3. **Python API / script** — place strokes programmatically (e.g. emit KiCad
   graphical items / a pedalboard or IPC-style script), giving full mm control
   without changing KiCad's font system.
Recommendation: ship the **SVG stroke font + VF TTF** now (both work everywhere),
and treat the **KiCad MR** as an optional stretch goal.

---

## 5. PoC limitations & roadmap

**Coverage gap — 398 glyphs have no skeleton.** The SFD's Back layer only carries
centreline strokes for ~142 glyphs. Accented lowercase (`agrave` …), `ae`,
`germandbls`, `Oslash`, `Thorn`, etc. were never given a Back-layer skeleton (and
have no `Refer:` components to synthesise from). They must be **drawn as
skeletons** (or traced from the Fore outlines) before they can enter the VF.
`build/missing-glyphs.txt` is the worklist.

**Topology ceiling — 13 glyphs drop out of the VF.** With a *fixed* skeleton,
growing the stroke width eventually changes the **union topology** (a counter
closes, or tangent stroke-caps stitch together differently). TrueType `gvar`
cannot interpolate a change in contour structure, so any glyph whose outline
topology differs between the two masters must be dropped. A sweep over master
pairs showed **`(100, 400)` keeps the most glyphs**; heavier maxima lose more
(`100..475` → 26 lost, `100..525` → 33, `100..900` → ~49+). The 13 dropped
glyphs (`a, r, z, at, currency, mu/uni03BC, yen, section, registered, Ccedilla,
AE, ordfeminine`) fail because their strokes **touch tangentially or are
collinear** — e.g. `a`'s second stroke ends exactly on the first stroke's
centreline (cap circle internally tangent), `r`/`z` have collinear shared
endpoints. **Fix at the skeleton level** (open the counters / widen the gaps by a
hair), then the axis can extend toward 900. (Simplification/resampling does *not*
fix this — these are genuine tangencies, not vertex jitter.)
> **Refined 2026-12-15:** a signature diagnostic showed all 13 keep the *same
> contour count* at both weights — only point counts change (union vertices
> appear/disappear at the tangencies). They now ship as **static glyphs**
> (default master only) instead of being dropped; see §7.

**Mid-axis deviation.** Two-master interpolation is exact where union
topology/vertex correspondence holds. Arc–arc intersection vertices move
nonlinearly with radius (line–line intersections are linear), so a few glyphs may
deviate slightly mid-axis. Fine for `gvar`; add an intermediate master if a
specific glyph needs it.

**Next steps, in order:**
1. Fill the 398-glyph skeleton gap (draw Back-layer skeletons / trace Fore).
2. Fix the 13 tangent/collinear skeletons → re-run the master-pair sweep → extend
   `wght` toward 900 if desired.
3. Publish the SVG stroke font to oskay/svg-fonts; wire hf2gcode / Pen-plotter
   studio for CNC G-code.
4. (Optional) Open an MR against KiCad to load external stroke fonts, seeded by
   `dielectric-kicad-newstroke.txt`.
5. (Optional) Move the skeleton source from SFD to plain text (JSON/DSL) for
   cleaner diffs and easier authoring.

---

## 6. Reproduce

```powershell
# 1. generate UFO masters + designspace from the KiCad glyph library
python tools/skelfont.py --kicad kicad

# 2. build the variable font (quote the bracketed path in PowerShell)
#    (or pass --build on step 1 to run fontmake for you)
fontmake -m build/Dielectric.designspace -o variable --output-path "build/Dielectric[wght].ttf"

# 3. verify the KiCad-built VF (fvar/gvar, metrics, GF Latin Core coverage, STAT)
python tools/_verify_kicad_vf.py

# 4. optional: render sample text from the compiled VF, and ASCII-inspect glyphs
python tools/_render_vf.py     # -> build/preview/vf-sample.svg
python tools/_ascii_vf.py      # terminal raster of H/A/R/zero at wght 400 & 100
```

Dependencies: `fonttools`, `fontmake`, `ufoLib2`, `shapely`, `svgwrite`
(Python 3.14 here). Inspect the VF in **Fontra Pak** by opening
`build/Dielectric.designspace`.

---

## 7. KiCad front-end — implemented (2026-12-15)

The SFD is no longer the design source. Glyphs now live in a KiCad 9.0
project mirroring NewStroke's layout. The upstream was studied from a
snapshot fetched 2026-12-14, pinned to commit
`aaa4194c9911046c1205e165c645f37f51b129a9` (2026-07-06, the last commit
touching `tools/newstroke` before the fetch):
https://gitlab.com/kicad/code/kicad/-/tree/aaa4194c9911046c1205e165c645f37f51b129a9/tools/newstroke
The snapshot is **not** vendored in this repo — fetch from that commit if the
format spec is ever needed again.

Upstream licensing is mixed, despite its README claiming CC0 for the whole
directory: the Latin/Greek/Cyrillic/punctuation/math glyph data and
`fontconv.py` are CC0-1.0 (README + compiler stamp), but `font_header.cpp`
carries an explicit GPL-2.0-or-later header, and the CJK/Japanese glyph data
is OFL-1.1 (Adobe Source Han Sans) + MIT (Lingdong Huang's conversion).
Nothing upstream is imported or linked into this build; `tools/kicad_input.py`
is original code written against the format.

| File | Role |
|---|---|
| `kicad/font.kicad_sym` | glyph library — one symbol per glyph: polylines (1.27 mm grid, origin at advance centre, y-up) + P/S bearing pins |
| `kicad/charlist.txt` | codepoint → glyph map (NewStroke vocabulary: `startchar` / `+ NAME` / `skipcodes`) |
| `kicad/font.kicad_sch` | coverage sheet (charset text box) |
| `kicad/font.kicad_pro`, `kicad/sym-lib-table` | project scaffolding |
| `kicad/README.txt` | conventions, editing workflow, coverage gaps |

* **One-time migration (done 2026-12-17):** the SFD Back-layer skeletons were
  converted into the KiCad files. Nothing was drawn fresh: only glyphs that
  already had skeletons were migrated. The migration script and the FontForge
  source itself have since been removed — KiCad is now the only design source.
* **Scope: GF Latin Core** (Google Fonts' minimum Latin set, 318 codepoints).
  **128 covered** (your existing skeletons), **190 gaps** listed in
  `kicad/README.txt` — draw them in the symbol editor, add charlist lines.
  14 drawn glyphs outside GF Core (`mu`, `onehalf`, `uni00B2`, …) were SFD-only;
  with the SFD removed they survive only in git history. `.notdef` is an empty
  symbol for now (no skeleton drawn).
* **Build:** `python tools/skelfont.py --kicad kicad --build` —
  `tools/kicad_input.py` (original s-expression/charlist parser; no KiCad or
  fontconv code copied) feeds the skeleton pipeline, then fontmake produces
  `build/Dielectric[wght].ttf`. The run writes
  `build/build-info.json` (masters, cap resolution, statics) that the check
  scripts read.
* **Analytic segment capsules (the wght 100–1600 fix):** every centreline
  segment is expanded into an analytic round capsule — two semicircular caps
  of `CAP_POINTS` samples plus the two side edges (26 points at the default
  24) — computed directly as `endpoint + radius × fixed direction`, never
  via a boolean union. Each vertex is therefore *affine in the pen radius*,
  and the radius is linear in wght, so the outline is affine in wght: the
  two axis extremes plus the default master reproduce every weight exactly
  (up to integer rounding; measured ≤0.56 units across 128 glyphs × 18
  non-master weights, ≤0.64% fill area vs. true stroking). Contours overlap
  and fill as their union under the nonzero rule, so counters open and
  close where segments meet, and dots are independent strokes. The
  shapely-buffered per-stroke pipeline (rotation / projection / DTW
  resampling, pinch-point collapse) and the union + `correspond_glyph`
  pipeline (native → rotation → projection → DTW → reconciliation) remain
  as fallbacks; currently zero glyphs need them. Every candidate must pass
  a midpoint truth gate (nonzero-winding raster vs. ground-truth stroking,
  snapped-master validity). The axis is **100–1600** with **three masters
  (100/400/1600)**; STAT still carries all twelve named instances
  (Thin…UltraBlack) as axis labels, which need no master. Knobs: `--masters`
  (must include 400), `--cap-points` (default 24; a capsule has N+2
  points, cap faceting at UltraBlack is r·(1−cos(π/N)) = 2.7 units). The old
  9-master, 66-point build was 901 KiB; the current default build is
  **153 KiB** and builds in ~16 s. Verified by `tools/_check_capsules.py`
  (analytic capsule ≡ GEOS buffer at matched resolution; exact affinity),
  `tools/_check_interpolation.py`, `tools/_sweep_weights.py` (128 glyphs ×
  16 weights, 0 problems), `tools/_check_masters.py` (bounds within 0.9
  units of direct stroking at 9 weights), and ASCII rasters.
* **Verified:** KiCad 9.0 `kicad-cli sym/sch export` loads the generated
  files cleanly (native 9.0 format, no migration); 'A' apex-up in export;
  SFD→KiCad→parse round-trip max deviation 4×10⁻⁵ units; VF 'A' bounds at
  wght 400 match the reference TTF exactly (79, 0, 866, 1575; advance 945).
