"""kicad_input.py — load Dielectric glyphs from KiCad sources.

The KiCad project in ``kicad/`` mirrors the *structure* of KiCad's own
NewStroke font project (``tools/newstroke`` in the KiCad source tree): glyphs
are drawn in KiCad's symbol editor, one symbol per glyph, and a ``charlist``
file maps Unicode code points to glyph names.  This module is an original
parser for that project layout (KiCad file format = s-expressions); no code
from KiCad or from its fontconv tool is included.

Input layout (a directory, conventionally ``kicad/``):

  font.kicad_sym   KiCad 8/9 symbol library.  Each glyph is a top-level
                   ``(symbol "NAME" ...)`` whose drawing sub-symbol holds
                     * ``polyline`` items — the strokes.  Points are mm,
                       y-up, origin at the centre of the advance width,
                       snapped to the 1.27 mm grid (1 grid unit = 1 SFD
                       unit of this project).
                     * ``pin`` items — anchors.  Pins named ``P``/``S``
                       (or unnamed ``~`` pins: ``P`` if x <= 0 else ``S``)
                       carry the left/right bearing metrics; the font unit
                       is measured from the P anchor.  Other named pins
                       are composition anchors (kept in the glyph dict,
                       currently unused by the pipeline).
  charlist.txt     Codepoint map, in the NewStroke line vocabulary:
                       startchar N   set the current code point
                       font NAME     informational font name
                       + NAME        assign NAME to current cp, advance 1
                       skipcodes N   leave N code points unassigned
                       # ... / // ...comments
                   Deliberately no combine/mirror directives: Dielectric
                   glyphs are precomposed, so every entry is a single glyph.

Returns the same ``(glyphs, uni2name)`` shape as ``skelfont.parse_sfd`` —
``glyphs[name] = {unicode, width (SFD units), strokes, refs}`` with
``refs == []`` (KiCad glyphs are self-contained) — so composition, stroking
and all writers in skelfont.py work unchanged.
"""

import os

MM_PER_UNIT = 1.27  # mm per SFD unit (the KiCad drawing grid unit)


# ----------------------------------------------------------------------------
# s-expression reader (KiCad library files are nested parenthesised lists;
# quoted strings are tagged ('S', text) so they stay distinct from atoms)
# ----------------------------------------------------------------------------

def _tokenize(text):
    toks = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c in " \t\r\n":
            i += 1
        elif c == "(":
            toks.append("(")
            i += 1
        elif c == ")":
            toks.append(")")
            i += 1
        elif c == '"':
            i += 1
            buf = []
            while i < n and text[i] != '"':
                if text[i] == "\\" and i + 1 < n:
                    nxt = text[i + 1]
                    if nxt == '"':
                        buf.append('"')
                    elif nxt == "\\":
                        buf.append("\\")
                    else:  # keep other escapes (e.g. \n) verbatim, two chars
                        buf.append(text[i])
                        buf.append(nxt)
                    i += 2
                else:
                    buf.append(text[i])
                    i += 1
            i += 1  # closing quote
            toks.append(("S", "".join(buf)))
        else:
            j = i
            while j < n and text[j] not in " \t\r\n()\"":
                j += 1
            toks.append(text[i:j])
            i = j
    return toks


def _parse_all(text):
    """Parse s-expressions -> list of nested lists / atoms / ('S', str)."""
    toks = _tokenize(text)
    pos = 0

    def parse_one():
        nonlocal pos
        t = toks[pos]
        pos += 1
        if t == "(":
            lst = []
            while toks[pos] != ")":
                lst.append(parse_one())
            pos += 1  # consume ')'
            return lst
        return t

    out = []
    while pos < len(toks):
        out.append(parse_one())
    return out


def _is_quoted(v):
    return isinstance(v, tuple) and len(v) == 2 and v[0] == "S"


def _f(v):
    return float(v)


# ----------------------------------------------------------------------------
# .kicad_sym parsing
# ----------------------------------------------------------------------------

def _walk(node):
    """Yield every sub-list of `node`, depth-first (including node itself)."""
    if isinstance(node, list):
        yield node
        for ch in node:
            yield from _walk(ch)


def _parse_polyline(node):
    """(polyline (pts (xy x y) ...) ...) -> [(x, y), ...] in mm."""
    pts = []
    for sub in node[1:]:
        if isinstance(sub, list) and sub and sub[0] == "pts":
            for p in sub[1:]:
                if isinstance(p, list) and len(p) >= 3 and p[0] == "xy":
                    pts.append((_f(p[1]), _f(p[2])))
            break
    return pts


def _parse_pin(node):
    """(pin ...) -> (name, (x, y)) or None."""
    name = None
    at = None
    for sub in node[1:]:
        if not isinstance(sub, list) or not sub:
            continue
        if sub[0] == "at" and len(sub) >= 3:
            at = (_f(sub[1]), _f(sub[2]))
        elif sub[0] == "name" and len(sub) >= 2 and _is_quoted(sub[1]):
            name = sub[1][1]
    if at is None:
        return None
    return name, at


def parse_symlib(path):
    """Parse a .kicad_sym file -> {glyph_name: {strokes_mm, anchors}}.

    strokes_mm are raw drawing coordinates (mm, origin at advance centre);
    anchors maps pin name -> (x, y) mm ('~'/'' pins already classified to
    'P'/'S' by x sign; '~' remains in the dict under 'P'/'S' only).
    """
    with open(path, "r", encoding="utf-8-sig") as fh:
        roots = _parse_all(fh.read())
    lib = None
    for r in roots:
        if isinstance(r, list) and r and r[0] == "kicad_symbol_lib":
            lib = r
            break
    if lib is None:
        raise ValueError(f"{path}: no (kicad_symbol_lib ...) found")

    glyphs = {}
    for node in lib[1:]:
        if not (isinstance(node, list) and len(node) >= 2
                and node[0] == "symbol" and _is_quoted(node[1])):
            continue
        name = node[1][1]
        # Drawing sub-symbols look like (symbol "NAME_0_1" ...) nested inside,
        # but a flat symbol (graphics directly under the top symbol) works too.
        strokes, pins = [], []
        for sub in _walk(node):
            if sub is node:
                continue
            if sub and sub[0] == "polyline":
                pts = _parse_polyline(sub)
                if pts:
                    strokes.append(pts)
            elif sub and sub[0] == "pin":
                pin = _parse_pin(sub)
                if pin:
                    pins.append(pin)
        anchors = {}
        for pname, (px, py) in pins:
            if pname in (None, "~", ""):
                pname = "P" if px <= 0 else "S"
            anchors[pname] = (px, py)
        glyphs[name] = {"strokes_mm": strokes, "anchors": anchors}
    return glyphs


# ----------------------------------------------------------------------------
# charlist.txt parsing (this project's dialect — see module docstring)
# ----------------------------------------------------------------------------

def parse_charlist(path):
    """charlist.txt -> (codepoint -> glyph_name dict, font_name)."""
    mapping = {}
    font_name = None
    counter = None
    with open(path, "r", encoding="utf-8-sig") as fh:
        for lineno, raw in enumerate(fh, 1):
            line = raw.strip()
            if not line or line.startswith("//"):
                continue
            if "#" in line:  # trailing comment
                line = line[:line.index("#")].strip()
                if not line:
                    continue
            toks = line.split()
            cmd = toks[0]
            if cmd == "startchar":
                counter = int(toks[1])
            elif cmd == "font":
                font_name = toks[1] if len(toks) > 1 else None
            elif cmd == "skipcodes":
                if counter is None:
                    raise ValueError(f"{path}:{lineno}: skipcodes before startchar")
                counter += int(toks[1])
            elif cmd == "+":
                if counter is None:
                    raise ValueError(f"{path}:{lineno}: '+' before startchar")
                if len(toks) != 2:
                    raise ValueError(
                        f"{path}:{lineno}: expected '+ NAME' (single precomposed "
                        f"glyph), got: {raw.strip()!r}")
                mapping[counter] = toks[1]
                counter += 1
            else:
                raise ValueError(f"{path}:{lineno}: unknown charlist command {cmd!r}")
    return mapping, font_name


# ----------------------------------------------------------------------------
# combined loader (same return shape as skelfont.parse_sfd)
# ----------------------------------------------------------------------------

def load_kicad(kicad_dir):
    """Load glyphs from a KiCad font project directory.

    Returns (glyphs, uni2name) where glyphs maps name ->
    {unicode, width, strokes, refs, anchors} in SFD units (x from the left
    bearing anchor, y from the baseline), and uni2name maps codepoint ->
    glyph name.  Diagnostics are printed to stdout.
    """
    sym_path = os.path.join(kicad_dir, "font.kicad_sym")
    char_path = os.path.join(kicad_dir, "charlist.txt")
    raw = parse_symlib(sym_path)
    mapping, font_name = parse_charlist(char_path)
    print(f"  KiCad sources: {len(raw)} symbols in font.kicad_sym, "
          f"{len(mapping)} codepoints in charlist.txt"
          + (f" (font {font_name!r})" if font_name else ""))

    # ':notdef' is the PostScript name; accept the KiCad-friendly alias too.
    if ".notdef" not in raw and "notdef" in raw:
        raw[".notdef"] = raw.pop("notdef")

    glyphs, uni2name = {}, {}
    for name, g in raw.items():
        anchors = g["anchors"]
        p_pt = anchors.get("P")
        s_pt = anchors.get("S")
        strokes_mm = g["strokes_mm"]
        if p_pt is None or s_pt is None:
            if strokes_mm:
                xs = [x for s in strokes_mm for x, _ in s]
                if p_pt is None:
                    p_pt = (min(xs), 0.0)
                if s_pt is None:
                    s_pt = (max(xs), 0.0)
                print(f"  ! {name}: missing P/S anchor pin(s), "
                      f"derived P={p_pt[0]:.2f}mm S={s_pt[0]:.2f}mm from bbox")
            else:
                p_pt = p_pt or (-6 * MM_PER_UNIT, 0.0)   # default 12-unit advance
                s_pt = s_pt or (6 * MM_PER_UNIT, 0.0)
                print(f"  ! {name}: blank glyph without P/S pins, "
                      f"assuming a 12-unit advance")
        px = p_pt[0]
        width = (s_pt[0] - px) / MM_PER_UNIT
        strokes = [[((x - px) / MM_PER_UNIT, y / MM_PER_UNIT)
                    for x, y in s] for s in strokes_mm]
        glyphs[name] = {
            "unicode": None,
            "width": width,
            "strokes": strokes,
            "refs": [],  # KiCad glyphs are self-contained precomposed forms
            "anchors": {k: ((x - px) / MM_PER_UNIT, y / MM_PER_UNIT)
                        for k, (x, y) in anchors.items()},
        }

    for cp, name in sorted(mapping.items()):
        if name not in glyphs:
            print(f"  ! charlist U+{cp:04X}: symbol {name!r} not in font.kicad_sym")
            continue
        uni2name.setdefault(cp, name)
        if glyphs[name]["unicode"] is None:
            glyphs[name]["unicode"] = cp
        elif glyphs[name]["unicode"] != cp:
            print(f"  ! glyph {name!r} mapped to multiple codepoints "
                  f"(U+{glyphs[name]['unicode']:04X} and U+{cp:04X}); "
                  f"keeping the first in the glyph record")

    return glyphs, uni2name
