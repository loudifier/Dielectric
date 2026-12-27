Dielectric — KiCad glyph project
================================

Edited in KiCad's symbol editor, built into fonts by tools/skelfont.py.
Layout mirrors KiCad's NewStroke font project (tools/newstroke) — minus its
CJK libraries and C++ output: here the pipeline is Python (tools/skelfont.py
--kicad kicad), producing a variable TTF (wght = stroke width) plus
SVG/JSON stroke exports for CNC/plotter use.

Files
-----
font.kicad_sym   the glyph library (one symbol per glyph)
charlist.txt     Unicode codepoint -> glyph symbol name map
font.kicad_sch   coverage sheet (charset text box; open to eyeball coverage)
font.kicad_pro   KiCad project (open this, then Tools > Edit Symbol Library)
sym-lib-table    registers the library above as nickname "font"

Glyph conventions (same as NewStroke)
-------------------------------------
* Each glyph is a symbol whose drawing sub-symbol (NAME_0_1) holds
  `polyline` strokes and `pin` anchors.
* Coordinates are millimetres on a 1.27 mm grid (= 1 font design unit).
  Origin is at the centre of the advance width, baseline at y = 0, y up.
  Cap height is 20 units (25.4 mm); the font is monospace, 12 units wide.
* Pins named P and S mark the left/right bearings (advance = S.x - P.x).
  Keep them at x = -7.62 / +7.62, y = 0 unless you mean to change metrics.
  (Unnamed "~" pins also work: x <= 0 counts as P, x > 0 as S.)
* Dots (i, j, ...) are single-point polylines (written as two identical
  points so the editor shows something).  Draw them as short polylines if
  you prefer; the builder treats a 1-point stroke as a round dot.
* Draw only centreline strokes — the builder expands them to outlines.
  45-degree / grid-snapped geometry keeps the variable font interpolating.

The weight axis
---------------
* A glyph is drawn ONCE.  Each centreline segment is expanded into an analytic
  round capsule whose radius is the pen width for that weight: stroke width =
  wght/200 design units, so wght 400 is a 2-unit (2.54 mm) pen — the width of
  the original design.
* Capsule vertices are all "endpoint + radius x fixed direction", i.e. affine
  in weight, so three masters (Thin 100 / Regular 400 / UltraBlack 1600)
  reproduce *every* weight of build/Dielectric[wght].ttf exactly.  Overlapping capsules
  fill as their union, so counters open and close by themselves as the pen
  grows -- no per-weight drawing, no union of outlines.
* Knobs:  --masters 100,400,1600  (default; must include 400) and
  --cap-points N (default 24: arc samples per full cap circle; a capsule
  contour has N+2 points, cap faceting at UltraBlack is r*(1-cos(pi/N))).
* Because glyphs are composed from overlapping contours, strict QA tools may
  warn about "overlapping contours"; the fill rule (nonzero) renders them as
  the intended union.

Editing workflow
----------------
1. Open font.kicad_pro in KiCad 9 and open the Symbol Editor (KiCad start
   page icon, or from the Schematic Editor's Tools menu).  Select the
   "font" library in the editor's library dropdown.
2. To add a glyph: create a new symbol (name = the glyph name used in
   charlist.txt), copy the boilerplate (properties + P/S pins) from an
   existing glyph, then add the matching "+ NAME" line to charlist.txt
   (mind the sequential codepoint counter: "startchar"/"skipcodes").
3. Rebuild:  python tools/skelfont.py --kicad kicad --build
   (add --build to also run fontmake and refresh build/Dielectric[wght].ttf)

Coverage (generated at migration, 2026-12-17; migration script since removed)
-----------------------------------------------------
GF Latin Core codepoints covered: 128 of 318.
Glyphs in the library: 129 (including blank space/nbsp and .notdef).

GF Latin Core behaviour notes:
  * .notdef has no strokes yet (empty symbol) — the builder emits an empty
    .notdef; draw a box skeleton here if you want a visible missing glyph.
  * Static glyphs: none — every glyph interpolates
    (The builder establishes cross-master point correspondence per segment
    without moving outlines; anything it cannot certify ships at the
    default weight only.  Redesigning such a glyph's skeleton -- roomier
    counters, less tangent geometry -- makes it interpolate too.)

GF Latin Core codepoints the font does not have yet (draw them in the
symbol editor above, then add charlist lines):
  U+00CC Igrave
  U+00CD Iacute
  U+00CE Icircumflex
  U+00CF Idieresis
  U+00D0 Eth
  U+00D1 Ntilde
  U+00D2 Ograve
  U+00D3 Oacute
  U+00D4 Ocircumflex
  U+00D5 Otilde
  U+00D6 Odieresis
  U+00D7 multiply
  U+00D8 Oslash
  U+00D9 Ugrave
  U+00DA Uacute
  U+00DB Ucircumflex
  U+00DC Udieresis
  U+00DD Yacute
  U+00DE Thorn
  U+00DF germandbls
  U+00E0 agrave
  U+00E1 aacute
  U+00E2 acircumflex
  U+00E3 atilde
  U+00E4 adieresis
  U+00E5 aring
  U+00E6 ae
  U+00E7 ccedilla
  U+00E8 egrave
  U+00E9 eacute
  U+00EA ecircumflex
  U+00EB edieresis
  U+00EC igrave
  U+00ED iacute
  U+00EE icircumflex
  U+00EF idieresis
  U+00F0 eth
  U+00F1 ntilde
  U+00F2 ograve
  U+00F3 oacute
  U+00F4 ocircumflex
  U+00F5 otilde
  U+00F6 odieresis
  U+00F7 divide
  U+00F8 oslash
  U+00F9 ugrave
  U+00FA uacute
  U+00FB ucircumflex
  U+00FC udieresis
  U+00FD yacute
  U+00FE thorn
  U+00FF ydieresis
  U+0100 Amacron
  U+0101 amacron
  U+0102 Abreve
  U+0103 abreve
  U+0104 Aogonek
  U+0105 aogonek
  U+0106 Cacute
  U+0107 cacute
  U+010A Cdotaccent
  U+010B cdotaccent
  U+010C Ccaron
  U+010D ccaron
  U+010E Dcaron
  U+010F dcaron
  U+0110 Dcroat
  U+0111 dcroat
  U+0112 Emacron
  U+0113 emacron
  U+0116 Edotaccent
  U+0117 edotaccent
  U+0118 Eogonek
  U+0119 eogonek
  U+011A Ecaron
  U+011B ecaron
  U+011E Gbreve
  U+011F gbreve
  U+0120 Gdotaccent
  U+0121 gdotaccent
  U+0122 Gcommaaccent
  U+0123 gcommaaccent
  U+0126 Hbar
  U+0127 hbar
  U+012A Imacron
  U+012B imacron
  U+012E Iogonek
  U+012F iogonek
  U+0130 Idotaccent
  U+0131 idotless
  U+0136 Kcommaaccent
  U+0137 kcommaaccent
  U+0139 Lacute
  U+013A lacute
  U+013B lcommaaccent
  U+013D Lcaron
  U+013E lcaron
  U+0141 Lslash
  U+0142 lslash
  U+0143 Nacute
  U+0144 nacute
  U+0145 Ncommaaccent
  U+0146 ncommaaccent
  U+0147 Ncaron
  U+0148 ncaron
  U+0150 Ohungarumlaut
  U+0151 ohungarumlaut
  U+0152 OE
  U+0153 oe
  U+0154 Racute
  U+0155 racute
  U+0158 Rcaron
  U+0159 rcaron
  U+015A Sacute
  U+015B sacute
  U+015E Scedilla
  U+015F scedilla
  U+0160 Scaron
  U+0161 scaron
  U+0164 Tcaron
  U+0165 tcaron
  U+016A Umacron
  U+016B umacron
  U+016E Uring
  U+016F uring
  U+0170 Uhungarumlaut
  U+0171 uhungarumlaut
  U+0172 Uogonek
  U+0173 uogonek
  U+0174 Wcircumflex
  U+0175 wcircumflex
  U+0176 Ycircumflex
  U+0177 ycircumflex
  U+0178 Ydieresis
  U+0179 Zacute
  U+017A zacute
  U+017B Zdotaccent
  U+017C zdotaccent
  U+017D Zcaron
  U+017E zcaron
  U+0218 Scommaaccent
  U+0219 scommaaccent
  U+021A Tcommaaccent
  U+021B tcommaaccent
  U+0237 jdotless
  U+02C6 circumflex
  U+02C7 caron
  U+02D8 breve
  U+02D9 dotaccent
  U+02DB ogonek
  U+02DC tilde
  U+02DD hungarumlaut
  U+0300 gravecomb
  U+0301 acutecomb
  U+0302 circumflexcomb
  U+0303 tildecomb
  U+0304 macroncomb
  U+0306 brevecomb
  U+0307 dotaccentcomb
  U+0308 dieresiscomb
  U+030A ringcomb
  U+030B hungarumlautcomb
  U+030C caroncomb
  U+0326 commaaccentcomb
  U+0327 cedillacomb
  U+0328 ogonekcomb
  U+1E80 Wgrave
  U+1E81 wgrave
  U+1E82 Wacute
  U+1E83 wacute
  U+1E84 Wdieresis
  U+1E85 wdieresis
  U+1E9E Germandbls
  U+1EF2 Ygrave
  U+1EF3 ygrave
  U+2013 endash
  U+2014 emdash
  U+2018 quoteleft
  U+2019 quoteright
  U+201A quotesinglbase
  U+201C quotedblleft
  U+201D quotedblright
  U+201E quotedblbase
  U+2022 bullet
  U+2026 ellipsis
  U+2039 guilsinglleft
  U+203A guilsinglright
  U+20AC euro
  U+2122 trademark
  U+2212 minus

Glyphs you drew that are outside GF Latin Core and therefore NOT in this
library (they were SFD-only; the SFD itself has since been removed — they
survive only in git history):
  brokenbar
  currency
  fourdemoninator
  logicalnot
  mu
  onehalf
  onequarter
  plusminus
  threequarters
  uni00AD
  uni00B2
  uni00B3
  uni00B9
  uni03BC

Licensing
---------
The KiCad project files here are data generated from your own former SFD
designs. tools/kicad_input.py is original project code — no KiCad (GPL) code
is included or linked.  Transient validation with the installed KiCad 9.0 CLI only.
