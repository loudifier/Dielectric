"""skelfont.py — skeleton-first font pipeline for PCB-style stroke typefaces.

The design source of truth is a set of *skeleton* glyphs: centerline strokes
(polylines on a grid, 45-degree friendly) that get "stroked" with a round pen
of a given width to produce filled outlines.  From the same skeletons this
module can emit:

  * UFO3 masters + a designspace  -> fontmake -> variable TTF (wght = stroke width)
  * an SVG 1.1 stroke font        -> Inkscape "Hershey Text" / plotters / CNC
  * JSON stroke data              -> G-code generators, viewers, etc.
  * KiCad "newstroke" encoded data-> demo of KiCad's native stroke-font format
  * SVG preview sheets

Skeleton source: a KiCad symbol-library project (kicad_input.py; see kicad/ —
font.kicad_sym + charlist.txt).  Each symbol's polylines are centreline
skeletons on the 1.27 mm grid, converted into the design coordinate system
below.

Coordinate notes for the Dielectric design grid:
  * the SFD works in an em of 26 units (ascent 20 + descent 6)
  * cap height ink = 20 units, baseline = 0, monospace advance = 12 units
  * target font: unitsPerEm 2048 (drop-in metrics for the existing TTF)
"""

import bisect
import json
import math
import os
import re
import sys

from shapely.geometry import LineString, Point, Polygon
from shapely.geometry.polygon import orient
from shapely.ops import unary_union
from fontTools.ufoLib.filenames import userNameToFileName

# ----------------------------------------------------------------------------
# design constants
# ----------------------------------------------------------------------------

SFD_EM = 26.0          # FontForge SFD em size (ascent 20 + descent 6)
UPEM = 2048            # target units-per-em (matches the existing TTF)
SCALE = UPEM / SFD_EM  # 78.77 font units per SFD unit

# stroke width (in SFD units) as a function of the wght axis value.
# wght 400 -> 2.0 SFD units, which is the width of the current design.
def stroke_sfd(wght: float) -> float:
    return wght / 200.0

# Round-cap resolution of the shipped segment capsules: arc samples per full
# circle (a capsule contour has CAP_POINTS + 2 points, a dot CAP_POINTS).
# The max radial error of the inscribed polygon is r*(1 - cos(pi/N)); at the
# UltraBlack master's cap radius (4.0 SFD units = 315 units) that is 2.7 units
# for N=24, 6.1 for N=16, 0.38 for N=64.
CAP_POINTS = 24

# Masters shipped by default.  Because every shipped contour is an analytic
# capsule whose vertices all have the form P + r*u with u independent of the
# pen radius r, and r = stroke_sfd(wght)/2 * SCALE is linear in wght, the
# whole outline is *affine in wght*: two extrema plus the axis-default master
# describe the entire axis exactly (up to integer rounding of master
# coordinates).  Intermediate masters are therefore redundant -- they only buy
# accuracy for glyphs that fall back to the union pipeline, where the boolean
# union boundary really does move nonlinearly.  Pass --masters to add some.
MASTER_WEIGHTS = [100, 400, 1600]

STYLE_NAMES = {100: "Thin", 150: "ExtraLight", 200: "ExtraLight",
               250: "Light", 300: "Light", 400: "Regular", 500: "Medium",
               600: "SemiBold", 700: "Bold", 800: "ExtraBold",
               850: "ExtraHeavy", 900: "Heavy", 950: "Heavy", 1000: "Black",
               1200: "SuperBlack", 1600: "UltraBlack"}


def style_name(wght: float) -> str:
    """OS/2-style style name for a wght value (falls back to the number)."""
    return STYLE_NAMES.get(int(wght), str(int(wght)))

# aliases for Refer targets whose unicode is not in the SFD Encoding table
REFER_ALIASES = {730: "ring", 956: "uni03BC", 181: "mu"}

# glyphs that are legitimately blank
BLANK_GLYPHS = {"space", "uni00A0", ".notdef"}


# ----------------------------------------------------------------------------
# skeleton extraction
# ----------------------------------------------------------------------------


def _dedupe(points):
    out = []
    for p in points:
        if not out or (abs(p[0] - out[-1][0]) > 1e-9 or abs(p[1] - out[-1][1]) > 1e-9):
            out.append(p)
    return out


def compose_skeletons(glyphs, uni2name, verbose=True):
    """Resolve every glyph to a list of strokes (SFD units), following Refer
    components recursively.  Returns (skeletons, missing) where skeletons maps
    glyph name -> list of strokes and missing is a list of (glyph, reason)."""
    cache = {}
    visiting = set()
    missing = []

    def resolve_target(ref):
        name = uni2name.get(ref["unicode"])
        if name is None:
            name = REFER_ALIASES.get(ref["unicode"])
        return name

    def compose(name):
        if name in cache:
            return cache[name]
        if name in visiting:
            if verbose:
                print(f"  ! component cycle at {name}")
            return []
        visiting.add(name)
        g = glyphs.get(name)
        if g is None:
            visiting.discard(name)
            return []
        strokes = []
        problems = []
        if g["refs"]:
            for ref in g["refs"]:
                tgt = resolve_target(ref)
                if tgt is None or tgt not in glyphs:
                    problems.append(f"unresolved ref uni={ref['unicode']}")
                    continue
                a, b, c, d, dx, dy = ref["mat"]
                for s in compose(tgt):
                    strokes.append(_dedupe([(a * x + c * y + dx, b * x + d * y + dy)
                                            for x, y in s]))
        elif g["strokes"]:
            strokes = [_dedupe(s) for s in g["strokes"] if len(s) >= 1]
        else:
            if name not in BLANK_GLYPHS:
                problems.append("no skeleton strokes and no components")
        visiting.discard(name)
        if problems:
            missing.append((name, "; ".join(problems)))
        cache[name] = strokes
        return strokes

    for name in glyphs:
        compose(name)

    # keep only glyphs that actually have geometry (or are intentionally blank)
    skeletons = {}
    for name, strokes in cache.items():
        if strokes or name in BLANK_GLYPHS:
            skeletons[name] = strokes
    return skeletons, missing


# ----------------------------------------------------------------------------
# stroking
# ----------------------------------------------------------------------------

def _snap_ring(pts):
    """Round to the integer grid and drop consecutive duplicates (incl.
    wrap).  Masters are snapped before correspondence/varLib so glyf
    integer rounding can never create duplicate points, collapsed edges or
    pinch self-intersections that were not in the design."""
    out = []
    for x, y in pts:
        p = (int(math.floor(x + 0.5)), int(math.floor(y + 0.5)))
        if not out or p != out[-1]:
            out.append(p)
    if len(out) > 1 and out[0] == out[-1]:
        out.pop()
    return out


def _canonical_ring(pts):
    """Rotate a ring so it starts at its lexicographically smallest point.

    Both masters generate corresponding contours from the same skeleton;
    aligning the start vertex this way keeps point i of one master
    semantically aligned with point i of the other (gvar interpolation
    matches points by index, so an unaligned start would twist the glyph)."""
    if not pts:
        return pts
    k = min(range(len(pts)), key=lambda i: (pts[i][0], pts[i][1]))
    return pts[k:] + pts[:k]


def _repair_snapped(ring, is_hole):
    """Return [(is_hole, pts)] for a stroked ring.  Sub-unit slivers (snap
    to <3 points) are dropped.  Rings whose integer snap is valid (or a
    tolerable zero-area pinch) pass through as the float original.  Rings
    whose snap truly crosses are repaired via buffer(0); resulting pieces
    keep the winding convention (outer CW / hole CCW in y-up coords)."""
    snapped = _snap_ring(ring)
    if len(snapped) < 3:
        return []
    if _ring_pinch_ok(snapped):
        return [(is_hole, ring)]
    fixed = Polygon(snapped).buffer(0)
    out = []
    for p in getattr(fixed, "geoms", [fixed]):
        if p.geom_type != "Polygon" or p.is_empty:
            continue
        for r, hole in [(p.exterior, is_hole)] + [(r, not is_hole) for r in p.interiors]:
            pts = _snap_ring([(x, y) for x, y in r.coords[:-1]])
            if len(pts) < 3:
                continue
            a = 0.0
            for i in range(len(pts)):
                x1, y1 = pts[i]
                x2, y2 = pts[(i + 1) % len(pts)]
                a += x1 * y2 - x2 * y1
            if (a > 0) != hole:
                pts.reverse()
            out.append((hole, pts))
    return out


def stroke_glyph(strokes, r, quad_segs=16, min_area=0.5):
    """Stroke skeleton strokes (SFD units) with a round pen of radius r
    (font units).  Returns a list of contours; each contour is a list of
    (x, y) font-unit points.  Outer contours are clockwise, holes
    counter-clockwise (TrueType convention, matches the existing TTF).

    Contours are canonically ordered (outergons by descending area, then
    holes) and each ring starts at a canonical vertex, so the same glyph
    stroked at two different radii yields structurally identical output
    whenever the union topology is unchanged — required for 2-master
    variable-font interpolation."""
    scale = SCALE
    polys = []
    for s in strokes:
        pts = [(x * scale, y * scale) for x, y in s]
        if len(pts) == 1:
            polys.append(Point(*pts[0]).buffer(r, quad_segs=quad_segs))
        elif len(pts) >= 2:
            polys.append(LineString(pts).buffer(r, cap_style=1, join_style=1,
                                                quad_segs=quad_segs))
    if not polys:
        return []
    u = unary_union(polys)
    # Repair rare self-touching rings: unions of exactly-tangent strokes can
    # pinch at a point, which is invalid in a font master.  buffer(0) splits
    # or merges cleanly without moving the boundary (measure-zero change).
    if not u.is_valid:
        u = u.buffer(0)
    geoms = getattr(u, "geoms", [u])
    outers, holes = [], []
    for g in geoms:
        if g.is_empty or g.geom_type != "Polygon" or g.area < min_area:
            continue
        g = orient(g, sign=-1.0)  # exterior CW, interiors CCW
        for pts, is_hole in [(g.exterior, False)] + [(r, True) for r in g.interiors]:
            raw = [(x, y) for x, y in pts.coords[:-1]]
            for hole, fixed in _repair_snapped(raw, is_hole):
                (holes if hole else outers).append((g.area, _canonical_ring(fixed)))
    outers.sort(key=lambda t: -t[0])
    holes.sort(key=lambda t: -t[0])
    return [c for _, c in outers] + [c for _, c in holes]


def contour_signature(contours):
    """(n_contours, tuple of point counts) — used to check master compatibility."""
    return (len(contours), tuple(len(c) for c in contours))


# ----------------------------------------------------------------------------
# cross-master point correspondence
#
# gvar interpolation moves point i of one master to point i of another, so
# indices must denote the same outline feature everywhere.  Two failure
# modes: point-count drift (union intersections slide along arcs as radius
# grows) and rotation flips (canonical ring starts jump to another feature
# at a different radius).  Both are avoided by parameterizing every master's
# ring by arc position in the DEFAULT master's ring (nearest-point
# projection) -- a purely geometric parameter, independent of index and of
# where each ring happens to start.  All masters are resampled at the union
# of their parameters (insertions lie on existing segments, so outlines do
# not move), and a midpoint gate (ring validity + perimeter tracking)
# rejects glyphs whose correspondence is still untrustworthy.  Glyphs whose
# contour count itself changes (counters closing) cannot correspond and
# stay static.
# ----------------------------------------------------------------------------

def _ring_cumlen(pts):
    """Cumulative arc lengths at each vertex of a closed ring (+ perimeter)."""
    cum = [0.0]
    for i in range(len(pts)):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % len(pts)]
        cum.append(cum[-1] + math.hypot(x2 - x1, y2 - y1))
    return cum


def _nearest_phi(pts_m, ring_d, cum_d):
    """For each point of pts_m: the arc fraction (on ring_d) of its nearest
    point on ring_d.  Segment-exact, numpy-vectorized."""
    import numpy as np
    P = np.asarray(pts_m, dtype=float)
    A = np.asarray(ring_d, dtype=float)
    cum = np.asarray(cum_d, dtype=float)
    B = np.roll(A, -1, axis=0)
    AB = B - A
    seg2 = np.einsum("ij,ij->i", AB, AB)
    seglen = np.sqrt(seg2)
    AP = P[:, None, :] - A[None, :, :]
    t = np.einsum("mij,ij->mi", AP, AB) / np.where(seg2 == 0, 1.0, seg2)[None, :]
    t = np.clip(t, 0.0, 1.0)
    proj = A[None, :, :] + t[:, :, None] * AB[None, :, :]
    diff = P[:, None, :] - proj
    d2 = np.einsum("mij,mij->mi", diff, diff)
    idx = np.argmin(d2, axis=1)
    arc = cum[idx] + t[np.arange(len(P)), idx] * seglen[idx]
    return list((arc / cum[-1]) % 1.0)


def _dtw_phi(pts_m, ring_d, cum_d):
    """Arc fractions (in ring_d's cumulated space) for pts_m via DTW
    alignment to ring_d.  Used when nearest-point projection folds (its
    parameter is not monotone along the ring): DTW aligns by position with
    a monotone warp, so the resulting fractions are monotone by
    construction.  Returns phis aligned with pts_m's original order."""
    # Rotate pts_m to start at the vertex nearest ring_d's start (same
    # feature), so the linear DTW starts at corresponding points.
    x0, y0 = ring_d[0]
    s0 = min(range(len(pts_m)),
             key=lambda j: (pts_m[j][0] - x0) ** 2 + (pts_m[j][1] - y0) ** 2)
    M = pts_m[s0:] + pts_m[:s0]
    n, m = len(ring_d), len(M)
    # cost matrix (squared distances), plain lists for the DP inner loops
    C = [[(ring_d[i][0] - M[j][0]) ** 2 + (ring_d[i][1] - M[j][1]) ** 2
          for j in range(m)] for i in range(n)]
    INF = float("inf")
    cost = [[INF] * m for _ in range(n)]
    cost[0][0] = C[0][0]
    for i in range(n):
        Ci, Di = C[i], cost[i]
        Dim1 = cost[i - 1] if i > 0 else None
        for j in range(m):
            if i == 0 and j == 0:
                continue
            best = INF
            if Dim1 is not None and Dim1[j] < best:
                best = Dim1[j]
            if j > 0 and Di[j - 1] < best:
                best = Di[j - 1]
            if Dim1 is not None and j > 0 and Dim1[j - 1] < best:
                best = Dim1[j - 1]
            Di[j] = Ci[j] + best
    # backtrack
    i, j = n - 1, m - 1
    path = [(i, j)]
    while i > 0 or j > 0:
        if i == 0:
            j -= 1
        elif j == 0:
            i -= 1
        else:
            _, i, j = min(((cost[i - 1][j - 1], i - 1, j - 1),
                           (cost[i - 1][j], i - 1, j),
                           (cost[i][j - 1], i, j - 1)))
        path.append((i, j))
    path.reverse()
    total = cum_d[-1] or 1.0
    sums = [0.0] * m
    cnts = [0] * m
    for ii, jj in path:
        sums[jj] += cum_d[ii] / total
        cnts[jj] += 1
    phis_rot = [sums[j] / cnts[j] for j in range(m)]
    phis = [0.0] * m
    for k, ph in enumerate(phis_rot):
        phis[(s0 + k) % m] = ph
    return phis


def _walk_phis(ring, D, cum_d, force_dtw=False):
    """Phi walk for one ring against default ring D: nearest-point
    projection, falling back to DTW alignment when the projection folds or
    spans more than one period (long edges whose endpoints project far
    apart, which corrupts bracketing).  Returns (walk, monotone)."""
    if force_dtw:
        return _phi_walk(ring, _dtw_phi(ring, D, cum_d))
    phis = _nearest_phi(ring, D, cum_d)
    walk, mono = _phi_walk(ring, phis)
    span = walk[-1][0] - walk[0][0] if walk else 0.0
    if not mono or span > 1.05:
        phis = _dtw_phi(ring, D, cum_d)
        walk, mono = _phi_walk(ring, phis)
    return walk, mono


def _phi_walk(pts, phis):
    """Rotate the ring to its min-phi vertex.  Returns (entries, monotone):
    entries are (true_phi, order_phi, point) in ring order, unwrapped over
    one period.  order_phi equals true_phi except where the projection
    duplicates/folds: there it is nudged strictly increasing in walk order
    (labels only; points never move) so counts stay exact downstream."""
    if not pts:
        return [], True
    start = min(range(len(pts)), key=lambda i: phis[i])
    out = []
    off = 0.0
    prev = None
    wraps = 0
    monotone = True
    for k in range(len(pts)):
        i = (start + k) % len(pts)
        f = phis[i]
        # A genuine seam crossing drops phi by ~1 once.  Later big drops are
        # projection folds, not wraps -- counting them as wraps would shift
        # the rest of the ring by a full period and truncate it.
        if prev is not None and f < prev - 0.5 and wraps == 0:
            off += 1.0
            wraps += 1
        elif prev is not None and f < prev - 1e-7:
            monotone = False
        true_f = f + off
        order_f = true_f
        if out and order_f <= out[-1][1]:
            order_f = out[-1][1] + 1e-9
        out.append((true_f, order_f, pts[i]))
        prev = f
    return out, monotone


def _insert_at_phis(walk, targets, monotone=True):
    """Insert on-segment points into a phi walk at the target fractions
    (default-space arc fractions in [0, 1)), skipping targets that coincide
    exactly with a walk vertex.  Walk entries are (true_phi, order_phi,
    point); bracketing is by true phi (bisect when monotone, nearest-interval
    linear search on folded walks) so insertions always lie on the ring.
    Returns entries sorted by order_phi in [0, 1) space.  Counts come out
    equal across masters by construction (same target set for everyone)."""
    if not walk:
        return []
    f0o = walk[0][1]
    ext = walk + [(t + 1.0, o + 1.0, p) for t, o, p in walk]
    have_o = {o for _, o, _ in walk}
    out = list(walk)
    for raw in targets:
        fo = raw if raw >= f0o else raw + 1.0
        if fo >= f0o + 1.0:
            fo -= 1.0
        if fo in have_o:
            continue
        ft = fo
        if monotone:
            tphis = [t for t, _, _ in ext]
            j = bisect.bisect_left(tphis, ft)
            (ta, oa, pa), (tb, ob, pb) = ext[j - 1], ext[j]
        else:
            best = None
            for kk in range(len(ext) - 1):
                (ta, oa, pa), (tb, ob, pb) = ext[kk], ext[kk + 1]
                lo, hi = (ta, tb) if ta <= tb else (tb, ta)
                d = 0.0 if lo <= ft <= hi else min(abs(ft - lo), abs(ft - hi))
                if best is None or d < best[0]:
                    best = (d, ta, oa, pa, tb, ob, pb)
                    if d == 0.0:
                        break
            _, ta, oa, pa, tb, ob, pb = best
        t = 0.0 if tb == ta else max(0.0, min(1.0, (ft - ta) / (tb - ta)))
        pt = (pa[0] + t * (pb[0] - pa[0]), pa[1] + t * (pb[1] - pa[1]))
        oo = oa + t * (ob - oa)
        out.append((ft, oo, pt))
    out = [e for e in out if e[1] < f0o + 1.0 + 1e-6]
    out.sort(key=lambda e: e[1] % 1.0)
    return out


def _centroid(ring):
    if not ring:
        return (0.0, 0.0)
    return (sum(p[0] for p in ring) / len(ring),
            sum(p[1] for p in ring) / len(ring))


def _match_contours(masters_cs, default_idx):
    """Reorder each master's contours to the default master's order (greedy
    centroid proximity), so contour index k means the same contour in every
    master.  None if the contour counts differ."""
    n = len(masters_cs[default_idx])
    if any(len(cs) != n for cs in masters_cs):
        return None
    ref = masters_cs[default_idx]
    ref_c = [_centroid(c) for c in ref]
    aligned = [None] * len(masters_cs)
    aligned[default_idx] = list(ref)
    for mi, cs in enumerate(masters_cs):
        if mi == default_idx:
            continue
        cs_c = [_centroid(c) for c in cs]
        pairs = sorted(
            (math.hypot(ref_c[i][0] - cs_c[j][0], ref_c[i][1] - cs_c[j][1]), i, j)
            for i in range(n) for j in range(n))
        assign = [None] * n
        used_j = set()
        for _dist, i, j in pairs:
            if assign[i] is None and j not in used_j:
                assign[i] = cs[j]
                used_j.add(j)
        aligned[mi] = assign
    return aligned


def _perim(ring):
    n = len(ring)
    return sum(math.hypot(ring[(i + 1) % n][0] - ring[i][0],
                          ring[(i + 1) % n][1] - ring[i][1]) for i in range(n))


def _ring_pinch_ok(ring):
    """True if the ring is valid, degenerate (collapsed to ~a point), or
    invalid only by zero-area point touches (buffer(0) preserves area)."""
    if len(ring) < 3:
        return True
    xs = [p[0] for p in ring]
    ys = [p[1] for p in ring]
    if max(xs) - min(xs) <= 1.5 and max(ys) - min(ys) <= 1.5:
        return True
    poly = Polygon(ring)
    if poly.is_valid:
        return True
    return abs(poly.buffer(0).area - poly.area) <= 2e-3 * max(1.0, poly.area)


def _shoelace(ring):
    """Signed area (positive = counter-clockwise in y-up coordinates)."""
    return sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2)
               in zip(ring, ring[1:] + ring[:1])) / 2.0


def _filled_geom(contours):
    """Filled region of a contour set under nonzero winding, for diagnostics.

    Each ring's role comes from its own signed area, so the result is the same
    for our convention (outers clockwise) and for what ufo2ft writes into glyf
    (outers counter-clockwise); a uniformly reversed set is detected and
    flipped.  Every hole is subtracted from its *parent* outer -- the smallest
    outer that covers it completely -- and the parts are unioned, so a contour
    living inside another contour's hole survives (the C inside copyright's
    ring, the R inside registered's).  Assigning holes by "does the outer
    contain some point of the hole" instead would let a big hole claim a small
    contour inside it and erase it.  For sets with degenerate collapsed
    contours prefer the winding raster in _truth_ok, which needs no such
    special cases."""
    outers, holes = [], []
    for c in contours:
        if len(c) < 3:
            continue
        xs = [p[0] for p in c]
        ys = [p[1] for p in c]
        if max(xs) - min(xs) <= 1.5 and max(ys) - min(ys) <= 1.5:
            continue
        poly = Polygon(c)
        if not poly.is_valid:
            poly = poly.buffer(0)
        if not poly.is_empty:
            (holes if _shoelace(c) > 0 else outers).append(poly)
    if not outers and holes:
        outers, holes = holes, outers
    assigned = {}
    for h in holes:
        parents = [o for o in outers if o.covers(h)]
        if not parents:
            continue
        parent = min(parents, key=lambda o: o.area)
        assigned.setdefault(id(parent), []).append(h)
    parts = []
    for o in outers:
        inside = assigned.get(id(o), [])
        parts.append(o.difference(unary_union(inside)) if inside else o)
    return unary_union(parts) if parts else Polygon()


def _fill_grid(contours, x0, y0, nx, ny, step):
    """Nonzero-winding fill raster of a contour set (step in font units).
    Handles overlapping contours and degenerate collapsed rings naturally:
    winding is accumulated scanline by scanline, so overlapped regions sum
    and collapsed rings contribute nothing."""
    import numpy as np
    grid = np.zeros((ny, nx), dtype=bool)
    rings = [c for c in contours if len(c) >= 3]
    if not rings:
        return grid
    for row in range(ny):
        y = y0 + (row + 0.5) * step
        starts = []
        deltas = []
        for ring in rings:
            n = len(ring)
            for i in range(n):
                ax, ay = ring[i]
                bx, by = ring[(i + 1) % n]
                if ay == by:
                    continue
                if (ay <= y < by) or (by <= y < ay):
                    starts.append(ax + (y - ay) * (bx - ax) / (by - ay))
                    deltas.append(1 if by > ay else -1)
        if not starts:
            continue
        order = np.argsort(starts)
        starts = np.asarray(starts, float)[order]
        csum = np.concatenate([[0], np.cumsum(np.asarray(deltas, float)[order])])
        xs = x0 + (np.arange(nx) + 0.5) * step
        idx = np.searchsorted(starts, xs)
        grid[row] = csum[idx] != 0
    return grid


def _segs_dist(pts, rings):
    """Min distance from each point to any ring segment (numpy)."""
    import numpy as np
    P = np.asarray(pts, dtype=float)
    A_list, B_list = [], []
    for ring in rings:
        n = len(ring)
        for i in range(n):
            A_list.append(ring[i])
            B_list.append(ring[(i + 1) % n])
    if not A_list:
        return np.full(len(P), float("inf"))
    A = np.asarray(A_list, dtype=float)
    B = np.asarray(B_list, dtype=float)
    AB = B - A
    seg2 = np.einsum("ij,ij->i", AB, AB)
    AP = P[:, None, :] - A[None, :, :]
    t = np.einsum("mij,ij->mi", AP, AB) / np.where(seg2 == 0, 1.0, seg2)[None, :]
    t = np.clip(t, 0.0, 1.0)
    proj = A[None, :, :] + t[:, :, None] * AB[None, :, :]
    diff = P[:, None, :] - proj
    d2 = np.einsum("mij,mij->mi", diff, diff)
    return np.sqrt(d2.min(axis=1))


def _truth_ok(cand_cs, truth_cs):
    """Candidate midpoint contours vs ground-truth stroking at the same
    weight, compared as nonzero-winding fills on a coarse grid:
    symmetric-difference <=20% (+200 units^2 abs) and no candidate point
    farther than 3.2 units outside the truth fill (segment distance).
    Catches branch swaps / smears / early merges that preserve perimeter
    and validity, while tolerating legitimate nonlinearities (hole
    closing paths differ from linear collapse; sharp tips cut corners by
    up to ~3 units under linear interpolation)."""
    import numpy as np
    tpts = [p for c in truth_cs for p in c]
    if not tpts:
        return not any(len(c) >= 3 for c in cand_cs)
    xs = [p[0] for p in tpts]
    ys = [p[1] for p in tpts]
    step = 8.0
    x0 = min(xs) - 40.0
    y0 = min(ys) - 40.0
    nx = int((max(xs) + 40.0 - x0) / step) + 1
    ny = int((max(ys) + 40.0 - y0) / step) + 1
    cg = _fill_grid(cand_cs, x0, y0, nx, ny, step)
    tg = _fill_grid(truth_cs, x0, y0, nx, ny, step)
    n_t = int(np.count_nonzero(tg))
    if n_t == 0:
        return not np.any(cg)
    mism = int(np.count_nonzero(cg != tg))
    if mism * step * step > 0.20 * n_t * step * step + 200.0:
        return False
    tol = 3.2 * SCALE
    rings = [c for c in truth_cs if len(c) >= 3]
    for c in cand_cs:
        if len(c) < 3:
            continue
        cxs = [p[0] for p in c]
        cys = [p[1] for p in c]
        if max(cxs) - min(cxs) <= 1.5 and max(cys) - min(cys) <= 1.5:
            continue
        sample = c[::3]
        cols = np.clip(((np.array([p[0] for p in sample]) - x0) / step).astype(int), 0, nx - 1)
        rows = np.clip(((np.array([p[1] for p in sample]) - y0) / step).astype(int), 0, ny - 1)
        outside = [(x, y) for (x, y), j, i in zip(sample, cols, rows) if not tg[i, j]]
        if outside and _segs_dist(outside, rings).max() > tol:
            return False
    return True


def _midpoint_gate(masters_cs, truths=None):
    """True if the candidate correspondence is trustworthy between every
    pair of consecutive masters.  Masters must survive glyf integer
    rounding (zero-area pinch touches tolerated; degenerate collapsed
    contours exempt).  Midpoints must be valid rings (pinch-tolerant) and,
    when ground-truth midpoint stroking is supplied, match it (_truth_ok);
    otherwise perimeters must track the master lerp (<=12%).  Wrong
    correspondence (rotation flips, index shifts, branch swaps) shows up
    here while the masters themselves look perfect."""
    for cs in masters_cs:
        for ring in cs:
            snapped = _snap_ring(ring)
            if len(snapped) < 3:
                xs = [p[0] for p in ring]
                ys = [p[1] for p in ring]
                if ring and max(xs) - min(xs) <= 1.5 and max(ys) - min(ys) <= 1.5:
                    continue
                return False
            if not _ring_pinch_ok(snapped) or not _ring_pinch_ok(ring):
                return False
    for a in range(len(masters_cs) - 1):
        A_, B_ = masters_cs[a], masters_cs[a + 1]
        if len(A_) != len(B_):
            return False
        mids = []
        for ra, rb in zip(A_, B_):
            if len(ra) != len(rb):
                return False
            mid = [((x1 + x2) / 2, (y1 + y2) / 2) for (x1, y1), (x2, y2) in zip(ra, rb)]
            mids.append(mid)
            if not _ring_pinch_ok(mid):
                return False
        if truths is not None:
            if not _truth_ok(mids, truths[a]):
                return False
        else:
            for ra, rb, rm in zip(A_, B_, mids):
                pa, pb, pm = _perim(ra), _perim(rb), _perim(rm)
                if abs(pm - (pa + pb) / 2) > 0.12 * (pa + pb) / 2:
                    return False
    return True


def _best_rotation(ref, ring):
    """Rotate ring to best match ref (subsampled cost search).  Keeps the
    original rotation unless another is clearly better (<70% of the cost),
    so already-correct rings are left untouched."""
    n = len(ref)
    if len(ring) != n or n == 0:
        return ring
    step = max(1, n // 64)

    def cost(s):
        return sum((ring[(i + s) % n][0] - ref[i][0]) ** 2 +
                   (ring[(i + s) % n][1] - ref[i][1]) ** 2
                   for i in range(0, n, step))

    c0 = cost(0)
    s_best, c_best = min(((s, cost(s)) for s in range(n)), key=lambda t: t[1])
    if s_best == 0 or c_best > 0.7 * c0:
        return ring
    return ring[s_best:] + ring[:s_best]


def _contour_walks(rings, D, cum_d, base_pos, force_dtw=False, prefer_angle=False):
    """Phi walks for one contour across masters, with a consistent
    parameterization: DTW-forced, else angle-around-D-centroid if every
    ring's angle walk is monotone and tighter (round rings drift
    tangentially under projection), else per-ring projection with DTW
    fallback on fold/span."""
    walks, monos = [], []
    total_d = cum_d[-1] or 1.0
    for mi, ring in enumerate(rings):
        if mi == base_pos:
            w, m = _phi_walk(ring, [c / total_d for c in cum_d[:-1]])
        elif force_dtw:
            w, m = _phi_walk(ring, _dtw_phi(ring, D, cum_d))
        else:
            w, m = _walk_phis(ring, D, cum_d)
        walks.append(w)
        monos.append(m)
    if force_dtw:
        return walks, monos
    cx = sum(p[0] for p in D) / len(D)
    cy = sum(p[1] for p in D) / len(D)
    awals = []
    for ring in rings:
        aphis = [math.atan2(y - cy, x - cx) / (2 * math.pi) % 1.0 for x, y in ring]
        awals.append(_phi_walk(ring, aphis))

    def _maxgap(wk):
        ph = [e[0] for e in wk]
        return max((ph[i + 1] - ph[i] for i in range(len(ph) - 1)), default=0.0)

    angle_ok = all(m and (not w or w[-1][0] - w[0][0] <= 1.05) for w, m in awals)
    if angle_ok and (prefer_angle or
                     sum(_maxgap(w) for w, _ in awals) < 0.5 * sum(_maxgap(w) for w in walks)):
        return [w for w, _ in awals], [m for _, m in awals]
    return walks, monos


def _project_resample(aligned, default_idx, force_dtw=False, prefer_angle=False):
    """Resample every master at the union of default-space arc parameters
    (nearest-point projection).  Insertions lie on existing segments, so no
    outline moves; counts equalize by construction.  None on failure."""
    n = len(aligned[default_idx])
    out = [[None] * n for _ in aligned]
    for k in range(n):
        D = aligned[default_idx][k]
        if len(D) < 3 or any(len(aligned[mi][k]) < 3 for mi in range(len(aligned))):
            return None
        cum_d = _ring_cumlen(D)
        total_d = cum_d[-1] or 1.0
        walks, monos = _contour_walks([aligned[mi][k] for mi in range(len(aligned))],
                                      D, cum_d, default_idx, force_dtw, prefer_angle)
        U = set()
        for walk in walks:
            U |= {o % 1.0 for _, o, _ in walk}
        U = sorted(U)
        pairs = []
        for mi in range(len(aligned)):
            # _insert_at_phis returns entries sorted by order_phi in [0, 1)
            # default space, so index j denotes parameter U[j] in EVERY
            # master (common origin; per-ring min-phi starts would shift
            # indices rotationally).
            pairs.append(_insert_at_phis(walks[mi], U, monos[mi]))
        if len({len(p) for p in pairs}) != 1:
            return None
        for mi in range(len(aligned)):
            new_ring = [p for _, _, p in pairs[mi]]
            # Zero-distortion invariant: insertions lie on segments, so the
            # resampled ring must have exactly the original area.  Any
            # deviation means bracketing went wrong (folded projection) --
            # reject rather than ship a mangled master.
            old_area = Polygon(aligned[mi][k]).area
            if abs(Polygon(new_ring).area - old_area) > 1e-6 * max(1.0, old_area):
                return None
            out[mi][k] = new_ring
    return out


def _ring_kind(ring):
    """'outer' or 'hole' from winding (stroke_glyph orients outers CW =
    negative shoelace in y-up coords and holes CCW = positive)."""
    a = 0.0
    n = len(ring)
    for i in range(n):
        x1, y1 = ring[i]
        x2, y2 = ring[(i + 1) % n]
        a += x1 * y2 - x2 * y1
    return "hole" if a > 0 else "outer"


def _match_tracks(masters_cs, default_idx):
    """Group contours into tracks across masters by kind + centroid
    proximity.  Default master's contours seed tracks (in order); contours
    in other masters join the best-matching track of the same kind, or
    start a new track.  Each track is [kind, [ring-or-None per master]]."""
    n_masters = len(masters_cs)
    tracks = []
    for ring in masters_cs[default_idx]:
        tr = [None] * n_masters
        tr[default_idx] = ring
        tracks.append([_ring_kind(ring), tr])
    for mi in range(n_masters):
        if mi == default_idx:
            continue
        pool = list(masters_cs[mi])
        pairs = []
        for ti, (kind, rings) in enumerate(tracks):
            if rings[mi] is not None:
                continue
            ref = rings[default_idx]
            if ref is None:
                ref = next((r for r in rings if r is not None), None)
            if ref is None:
                continue
            rc = _centroid(ref)
            for pj, ring in enumerate(pool):
                if _ring_kind(ring) != kind:
                    continue
                pc = _centroid(ring)
                pairs.append((math.hypot(rc[0] - pc[0], rc[1] - pc[1]), ti, pj))
        pairs.sort()
        used_t, used_p = set(), set()
        for _d, ti, pj in pairs:
            if ti in used_t or pj in used_p:
                continue
            tracks[ti][1][mi] = pool[pj]
            used_t.add(ti)
            used_p.add(pj)
        for pj, ring in enumerate(pool):
            if pj not in used_p:
                tr = [None] * n_masters
                tr[mi] = ring
                tracks.append([_ring_kind(ring), tr])
    return tracks


def _resample_track(rings, base_pos, force_dtw=False, native_rot=False, prefer_angle=False):
    """Resample one contour across masters (rings aligned by index in
    `rings`); base_pos is the projection anchor.  Zero distortion
    (on-segment insertions, area invariant enforced).  None on failure.
    With native_rot and equal counts, rings are rotation-aligned natively
    instead (no resampling)."""
    if native_rot and len({len(r) for r in rings}) == 1:
        base = rings[base_pos]
        return [list(r) if i == base_pos else _best_rotation(base, r)
                for i, r in enumerate(rings)]
    D = rings[base_pos]
    if len(D) < 3 or any(len(r) < 3 for r in rings):
        return None
    cum_d = _ring_cumlen(D)
    total_d = cum_d[-1] or 1.0
    walks, monos = _contour_walks(rings, D, cum_d, base_pos, force_dtw, prefer_angle)
    if not all(monos):
        return None
    U = set()
    for walk in walks:
        U |= {o % 1.0 for _, o, _ in walk}
    U = sorted(U)
    pairs = [_insert_at_phis(walks[mi], U, monos[mi]) for mi in range(len(rings))]
    if len({len(p) for p in pairs}) != 1:
        return None
    out = []
    for mi in range(len(rings)):
        new_ring = [p for _, _, p in pairs[mi]]
        old_area = Polygon(rings[mi]).area
        if abs(Polygon(new_ring).area - old_area) > 1e-6 * max(1.0, old_area):
            return None
        out.append(new_ring)
    return out


def _reconcile_glyph(masters_cs, default_idx, force_dtw=False, native_rot=False, prefer_angle=False):
    """Topology reconciliation: where a contour track is absent in some
    master (counter closed, blob absorbed, contour split off), synthesize
    it there as a degenerate ring collapsed to the track's centroid in the
    nearest present master -- zero area, renders as nothing, but keeps
    point indices aligned so the contour shrinks/grows smoothly through
    intermediate weights.  Present masters are correspondence-resampled
    per track.  None if not applicable or any track fails."""
    tracks = _match_tracks(masters_cs, default_idx)
    if not tracks:
        return None
    if all(all(r is not None for r in rings) for _, rings in tracks):
        return None  # no absences: earlier strategies own this glyph
    out = [[None] * len(tracks) for _ in masters_cs]
    for ti, (kind, rings) in enumerate(tracks):
        present = [mi for mi, r in enumerate(rings) if r is not None]
        present_rings = [rings[mi] for mi in present]
        if default_idx in present:
            base_pos = present.index(default_idx)
        else:
            base_pos = min(range(len(present)),
                           key=lambda i: abs(present[i] - default_idx))
        if len(present) == 1:
            resampled = present_rings
        else:
            resampled = _resample_track(present_rings, base_pos, force_dtw, native_rot, prefer_angle)
            if resampled is None:
                return None
        n_pts = len(resampled[0])
        src = rings[default_idx] if rings[default_idx] is not None else present_rings[base_pos]
        cx, cy = _centroid(src)
        for pi, mi in enumerate(present):
            out[mi][ti] = resampled[pi]
        for mi in range(len(masters_cs)):
            if rings[mi] is None:
                # Collapse toward the pinch point -- the closest pair
                # between the source ring and this master's outlines, where
                # the contour actually vanishes -- else the source centroid.
                tx, ty = cx, cy
                if masters_cs[mi]:
                    best = None
                    for (sx, sy) in src:
                        for cs_ring in masters_cs[mi]:
                            for (ox, oy) in cs_ring:
                                d = (sx - ox) ** 2 + (sy - oy) ** 2
                                if best is None or d < best[0]:
                                    best = (d, (sx + ox) / 2, (sy + oy) / 2)
                    if best is not None:
                        tx, ty = best[1], best[2]
                out[mi][ti] = [(int(round(tx)), int(round(ty)))] * n_pts
    return out


def _stroke_pieces(stroke_pts, r):
    """Buffered outline pieces of one skeleton stroke: [(is_hole, ring)].
    No union with other strokes -- glyphs are composed from these, relying
    on nonzero-winding fill (overlaps render as their union)."""
    pts = [(x * SCALE, y * SCALE) for x, y in stroke_pts]
    if len(pts) == 1:
        poly = Point(*pts[0]).buffer(r, quad_segs=16)
    else:
        poly = LineString(pts).buffer(r, cap_style=1, join_style=1, quad_segs=16)
    if not poly.is_valid:
        poly = poly.buffer(0)
    out = []
    for g in getattr(poly, "geoms", [poly]):
        if g.is_empty or g.geom_type != "Polygon":
            continue
        g = orient(g, sign=-1.0)
        for ring, is_hole in [(g.exterior, False)] + [(rr, True) for rr in g.interiors]:
            raw = [(x, y) for x, y in ring.coords[:-1]]
            out.extend(_repair_snapped(raw, is_hole))
    return out


def _stroke_contours_aligned(pieces_per_master, base_pos, mode="rot"):
    """Align one stroke's contour pieces across masters (pieces_per_master
    [mi] = [(is_hole, ring)]).  Returns per-master ring lists in consistent
    order, or None if the stroke cannot be aligned.  mode='rot' prefers
    rotation-aligned native indices when counts match; mode='proj' goes
    straight to projection resampling."""
    lists = [[ring for _, ring in p] for p in pieces_per_master]
    aligned = _match_contours(lists, base_pos)
    if aligned is not None:
        counts_ok = all(
            len(aligned[mi][k]) == len(aligned[base_pos][k])
            for mi in range(len(lists)) for k in range(len(aligned[base_pos])))
        if counts_ok and mode == "rot":
            out = [list(cs) for cs in aligned]
            for mi in range(len(lists)):
                if mi == base_pos:
                    continue
                for k in range(len(aligned[base_pos])):
                    out[mi][k] = _best_rotation(aligned[base_pos][k], aligned[mi][k])
            return out
        if mode == "rot":
            return None  # strict: let dtw/proj trials handle drift cases
        proj = _project_resample(aligned, base_pos, force_dtw=(mode == "dtw"),
                                 prefer_angle=(mode == "angle"))
        if proj is not None:
            return proj
    return _reconcile_glyph(lists, base_pos, force_dtw=(mode == "dtw"),
                            prefer_angle=(mode == "angle"))


def _segment_strokes(strokes):
    """Split every polyline stroke into single-segment strokes (single-point
    dot strokes stay as-is).  Each segment strokes to a fixed-structure
    capsule, so glyphs compose segment-by-segment with trivial
    correspondence."""
    out = []
    for s in strokes:
        if len(s) < 2:
            out.append(s)
            continue
        for a, b in zip(s, s[1:]):
            if a != b:
                out.append([a, b])
    return out


def _circle_ring(c, r, cap_points=CAP_POINTS):
    """Round pen on a single point: CAP_POINTS-gon, clockwise (y-up),
    every vertex c + r*u with u independent of r."""
    n = max(4, int(cap_points))
    n += (-n) % 4
    step = 2.0 * math.pi / n
    return [(c[0] + r * math.cos(step * i), c[1] + r * math.sin(step * i))
            for i in range(n)][::-1]


def _capsule_ring(a, b, r, cap_points=CAP_POINTS):
    """Analytic round-pen stroke of ONE segment: a capsule with
    `cap_points + 2` vertices (two semicircular caps of cap_points/2 + 1
    samples each, joined by the two side edges).

    Every vertex has the form P + r*u, where P is a skeleton endpoint and u a
    unit direction that does not depend on r.  The ring is therefore exactly
    affine in the pen radius -- and hence in wght -- so masters with identical
    vertex parameterization interpolate *exactly* at every weight: no
    intermediate masters, no boolean union, no correspondence search, and no
    dependence on GEOS buffer internals (which are free to change arc counts
    with radius).  The direction is derived from a -> b, so the same skeleton
    segment always produces the same parameterization.  Returned clockwise
    (y-up outer convention)."""
    n = max(4, int(cap_points))
    n += (-n) % 4
    half = n // 2
    dx, dy = b[0] - a[0], b[1] - a[1]
    ln = math.hypot(dx, dy)
    if ln:
        dx, dy = dx / ln, dy / ln
    else:
        dx, dy = 1.0, 0.0
    nx, ny = -dy, dx                    # rotate segment direction by +90 deg
    step = math.pi / half               # half turn in `half` steps
    ring = []
    for k in range(half + 1):           # cap around b: -90 -> +90 degrees
        phi = -math.pi / 2 + step * k
        c, s = math.cos(phi), math.sin(phi)
        ring.append((b[0] + r * (c * dx + s * nx), b[1] + r * (c * dy + s * ny)))
    for k in range(half + 1):           # cap around a: +90 -> +270 degrees
        phi = math.pi / 2 + step * k
        c, s = math.cos(phi), math.sin(phi)
        ring.append((a[0] + r * (c * dx + s * nx), a[1] + r * (c * dy + s * ny)))
    return ring[::-1]                   # -> clockwise


def stroke_outlines_per_segment(strokes, radii, cap_points=CAP_POINTS):
    """Primary outline path: compose a glyph one skeleton *segment* at a time
    from analytic capsules, concatenating contours in stroke order with no
    boolean union.  Overlaps fill as their union under nonzero winding, so
    counters open, close and merge exactly where the segments meet -- at every
    weight, because the rasterizer unions the instance, not the master.

    Point counts and vertex parameterization are identical for every radius by
    construction, so no alignment/resampling is needed.  Returns per-radius
    contour lists, or None if the skeleton is not expressible as segments and
    dots (caller falls back to the per-stroke / union pipeline)."""
    segs = _segment_strokes(strokes)
    if any(len(s) > 2 for s in segs):
        return None
    scale = SCALE
    segs = [[(x * scale, y * scale) for x, y in s] for s in segs]  # font units
    per_master = []
    for r in radii:
        contours = []
        for s in segs:
            ring = (_circle_ring(s[0], r, cap_points) if len(s) == 1
                    else _capsule_ring(s[0], s[1], r, cap_points))
            # convex, so integer snapping only ever needs the rare pinch repair
            for _is_hole, fixed in _repair_snapped(ring, False):
                contours.append(fixed)
        per_master.append(contours)
    return per_master


def stroke_outlines_per_stroke(strokes, radii, base_pos, mode="rot"):
    """Compose glyph contours stroke-by-stroke (no union): each stroke is
    buffered independently and contours are concatenated in stroke order.
    Overlapping contours fill as their union under nonzero winding, so
    counters form and close exactly where the strokes meet -- no topology
    surgery needed.  Per-stroke alignment handles point-count drift and
    single-stroke hole closing (degenerate collapse).  Returns per-radius
    contour lists, or None if any stroke cannot be aligned (caller falls
    back to the union pipeline)."""
    per_master = [[] for _ in radii]
    for s in _segment_strokes(strokes):
        pieces = [_stroke_pieces(s, r) for r in radii]
        aligned = _stroke_contours_aligned(pieces, base_pos, mode)
        if aligned is None:
            return None
        for mi in range(len(radii)):
            per_master[mi].extend(aligned[mi])
    return per_master


def correspond_glyph(masters_cs, default_idx, truths=None):
    """Establish index correspondence across masters, least-invasive first:

      1. native indices (as stroked; then with centroid-matched contour
         order),
      2. rotation-aligned to the default master,
      3. default-space projection resampling (equalizes point counts;
         DTW-parameterized variant retried on gate failure),
      4. topology reconciliation (degenerate collapse where a contour is
         absent in some master: counters closing, blobs merging; likewise
         with a DTW-forced retry).

    Each candidate must pass _midpoint_gate.  Returns contour lists per
    master (consistent contour order/indexing) or None if the glyph must go
    static (contour structure changes with weight, or no candidate passes).
    """
    # 1a. native, as stroked
    if _midpoint_gate(masters_cs, truths):
        return masters_cs
    aligned = _match_contours(masters_cs, default_idx)
    if aligned is not None:
        # 1b. native, centroid-matched contour order
        if _midpoint_gate(aligned, truths):
            return aligned
        # 2. rotation-aligned
        counts_ok = all(
            len(aligned[mi][k]) == len(aligned[default_idx][k])
            for mi in range(len(aligned)) for k in range(len(aligned[default_idx])))
        if counts_ok:
            rot = [list(cs) for cs in aligned]
            for mi in range(len(aligned)):
                if mi == default_idx:
                    continue
                for k in range(len(aligned[default_idx])):
                    rot[mi][k] = _best_rotation(aligned[default_idx][k], aligned[mi][k])
            if rot != aligned and _midpoint_gate(rot, truths):
                return rot
        # 3. projection resampling
        proj = _project_resample(aligned, default_idx)
        if proj is not None and _midpoint_gate(proj, truths):
            return proj
        # 3b. projection resampling with DTW parameterization forced
        proj = _project_resample(aligned, default_idx, force_dtw=True)
        if proj is not None and _midpoint_gate(proj, truths):
            return proj
    # 4. topology reconciliation: contours that appear/disappear between
    # masters (counters closing, blobs merging) are collapsed to their
    # centroid where absent, keeping indices aligned.
    recon = _reconcile_glyph(masters_cs, default_idx)
    if recon is not None and _midpoint_gate(recon, truths):
        return recon
    # 4b. reconciliation with rotation-aligned native tracks
    recon = _reconcile_glyph(masters_cs, default_idx, native_rot=True)
    if recon is not None and _midpoint_gate(recon, truths):
        return recon
    # 4c. reconciliation with DTW-forced track resampling
    recon = _reconcile_glyph(masters_cs, default_idx, force_dtw=True)
    if recon is not None and _midpoint_gate(recon, truths):
        return recon
    return None


# ----------------------------------------------------------------------------
# writers: UFO / designspace
# ----------------------------------------------------------------------------

GLIF_TEMPLATE = """<?xml version="1.0" encoding="UTF-8"?>
<glyph name="{name}" format="2">
  <advance width="{advance}"/>
{unicode}{outline}</glyph>
"""


def _fmt(v):
    s = f"{v:.3f}".rstrip("0").rstrip(".")
    return s if s not in ("", "-0") else "0"


def write_glif(path, name, uni, advance, contours):
    u = f'  <unicode hex="{uni:04X}"/>\n' if uni is not None and uni >= 0 else ""
    if contours:
        ol = "  <outline>\n"
        for c in contours:
            ol += "    <contour>\n"
            for x, y in c:
                ol += f'      <point x="{_fmt(x)}" y="{_fmt(y)}" type="line"/>\n'
            ol += "    </contour>\n"
        ol += "  </outline>\n"
    else:
        ol = ""
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(GLIF_TEMPLATE.format(name=name, advance=advance, unicode=u, outline=ol))


FONTINFO_TEMPLATE = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>familyName</key><string>Dielectric</string>
  <key>styleName</key><string>{style}</string>
  <key>unitsPerEm</key><integer>{upem}</integer>
  <key>ascender</key><integer>{ascender}</integer>
  <key>descender</key><integer>{descender}</integer>
  <key>capHeight</key><integer>1575</integer>
  <key>xHeight</key><integer>945</integer>
  <key>openTypeOS2TypoAscender</key><integer>1575</integer>
  <key>openTypeOS2TypoDescender</key><integer>-473</integer>
  <key>openTypeOS2TypoLineGap</key><integer>0</integer>
  <key>openTypeOS2WinAscent</key><integer>2048</integer>
  <key>openTypeOS2WinDescent</key><integer>934</integer>
  <key>openTypeOS2WeightClass</key><integer>{weight}</integer>
  <key>openTypeOS2WidthClass</key><integer>5</integer>
  <key>styleMapStyleName</key><string>regular</string>
  <key>openTypeOS2Selection</key>
  <array><integer>7</integer></array>
  <key>glyphOrder</key>
  <array>
{glyph_order}
  </array>
</dict>
</plist>
"""

METAINFO = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>creator</key><string>tools/skelfont.py</string>
  <key>formatVersion</key><integer>3</integer>
</dict>
</plist>
"""

LAYERCONTENTS = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<array>
  <array>
    <string>public.default</string>
    <string>glyphs</string>
  </array>
</array>
</plist>
"""


def write_ufo(dirpath, style, weight, glyphs_data, glyph_order):
    if os.path.isdir(dirpath):
        import shutil
        shutil.rmtree(dirpath)  # stale glif names from earlier runs would linger
    os.makedirs(dirpath, exist_ok=True)
    os.makedirs(os.path.join(dirpath, "glyphs"), exist_ok=True)
    with open(os.path.join(dirpath, "metainfo.plist"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(METAINFO)
    with open(os.path.join(dirpath, "layercontents.plist"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(LAYERCONTENTS)
    go = "\n".join(f"    <string>{n}</string>" for n in glyph_order)
    with open(os.path.join(dirpath, "fontinfo.plist"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(FONTINFO_TEMPLATE.format(style=style, upem=UPEM, ascender=2048,
                                          descender=-934,
                                          # OS/2 weight classes are capped at
                                          # 1000; the designspace location
                                          # (which drives the axis) is not
                                          weight=min(int(weight), 1000),
                                          glyph_order=go))
    # glif file names follow the UFO3 convention (fontTools.ufoLib.filenames):
    # upper-case letters get a trailing underscore ("A" -> "A_.glif"), so
    # "A" and "a" cannot collide on case-insensitive filesystems.
    file_names = {}
    existing = set()
    for n in glyph_order:
        fn = userNameToFileName(n, existing=existing, suffix=".glif")
        file_names[n] = fn
        existing.add(fn.lower())
    # contents.plist: glyph name -> file name (fontTools.ufoLib requires it)
    cd = ["<?xml version=\"1.0\" encoding=\"UTF-8\"?>",
          "<!DOCTYPE plist PUBLIC \"-//Apple//DTD PLIST 1.0//EN\" "
          "\"http://www.apple.com/DTDs/PropertyList-1.0.dtd\">",
          "<plist version=\"1.0\">", "<dict>"]
    for n in glyph_order:
        cd.append(f"  <key>{n}</key>")
        cd.append(f"  <string>{file_names[n]}</string>")
    cd += ["</dict>", "</plist>", ""]
    with open(os.path.join(dirpath, "glyphs", "contents.plist"), "w",
              encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(cd))
    for name, (uni, advance, contours) in glyphs_data.items():
        write_glif(os.path.join(dirpath, "glyphs", file_names[name]),
                   name, uni, advance, contours)


# STAT named instances for the canonical wght ladder.  These are pure
# metadata (AxisValues in STAT); they need no master, because segment-capsule
# interpolation is exact at every weight.  Only values inside the axis range
# are emitted, so a narrower --masters set still gets its matching labels.
NAMED_INSTANCES = [(100, "Thin"), (200, "ExtraLight"), (300, "Light"),
                   (400, "Regular"), (500, "Medium"), (600, "SemiBold"),
                   (700, "Bold"), (800, "ExtraBold"), (900, "Heavy"),
                   (1000, "Black"), (1200, "SuperBlack"),
                   (1600, "UltraBlack")]


def write_designspace(path, masters, axis_min=100, axis_max=400, axis_default=400):
    """Write the designspace with fontTools' own designspaceLib, so the XML
    is exactly what fontmake's reader expects (nested <location><dimension>
    elements keyed by axis NAME in format 5.0)."""
    from fontTools.designspaceLib import (
        AxisDescriptor, AxisLabelDescriptor, DesignSpaceDocument, SourceDescriptor)
    doc = DesignSpaceDocument()
    axis = AxisDescriptor(tag="wght", name="Weight",
                          minimum=axis_min, maximum=axis_max,
                          default=axis_default, hidden=False)
    # STAT named instances: axis labels, not masters.  They label every
    # canonical weight inside the range (including weights with no source),
    # which is safe because capsule interpolation is exact at all weights.
    for wght, style in NAMED_INSTANCES:
        if axis_min <= wght <= axis_max:
            axis.axisLabels.append(AxisLabelDescriptor(
                name=style, userValue=wght, elidable=(wght == axis_default)))
    doc.axes.append(axis)
    for fname, style, wght in masters:
        src = SourceDescriptor()
        src.filename = fname
        src.name = style
        src.familyName = "Dielectric"
        src.styleName = style
        src.location = {"Weight": wght}
        doc.sources.append(src)
    doc.write(path)


# ----------------------------------------------------------------------------
# writers: stroke-font exports (SVG 1.1 / JSON / KiCad)
# ----------------------------------------------------------------------------

def _svg_escape_char(ch):
    o = ord(ch)
    if ch in "<>&":
        return {"<": "&lt;", ">": "&gt;", "&": "&amp;"}[ch]
    if o < 0x20 or o > 0x7E:
        return f"&#x{o:X};"
    return ch


def strokes_to_svg_d(strokes, scale1000, dot_r):
    """Build an SVG path 'd' from skeleton strokes (SFD units -> 1000 upem, y-up)."""
    parts = []
    for s in strokes:
        if len(s) == 1:
            x, y = s[0][0] * scale1000, s[0][1] * scale1000
            r = dot_r
            parts.append(f"M {_fmt(x)} {_fmt(y + r)} L {_fmt(x + r)} {_fmt(y)} "
                         f"L {_fmt(x)} {_fmt(y - r)} L {_fmt(x - r)} {_fmt(y)} Z")
        else:
            d = "M " + " L ".join(f"{_fmt(x * scale1000)} {_fmt(y * scale1000)}"
                                  for x, y in s)
            parts.append(d)
    return " ".join(parts)


def write_svg_font(path, skeletons, glyphs, scale1000, dot_r):
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" '
           '"http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd" >',
           '',
           '<svg xmlns="http://www.w3.org/2000/svg" version="1.1">',
           '<metadata>',
           'Dielectric Stroke — a single-stroke (engraving) font generated from the',
           'Dielectric skeleton designs. Compatible with the Inkscape Hershey Text',
           'extension (Render > Text > Hershey Text, choose "Other" and point at this',
           'file) and with pen plotters / laser / CNC workflows.',
           '',
           'Skeletons from the KiCad symbol library (kicad/font.kicad_sym).',
           'Copyright (c) 2024, Jeff Davis. Licensed under the SIL Open Font License 1.1.',
           '</metadata>',
           '<defs>',
           '<font id="DielectricStroke" horiz-adv-x="461">',
           '<font-face font-family="Dielectric Stroke" units-per-em="1000" '
           'ascent="1000" descent="-456" cap-height="769" x-height="461"/>',
           '<missing-glyph horiz-adv-x="461"/>']
    for name in sorted(skeletons):
        uni = glyphs[name]["unicode"]
        d = strokes_to_svg_d(skeletons[name], scale1000, dot_r)
        ua = ""
        if uni is not None and uni >= 0:
            ua = ' unicode="' + "".join(_svg_escape_char(chr(uni))) + '"'
        out.append(f'<glyph{ua} glyph-name="{name}" horiz-adv-x="461" d="{d}"/>')
    out += ['</font>', '</defs>', '</svg>', '']
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(out))


def write_json_strokes(path, skeletons, glyphs, scale1000):
    data = {
        "meta": {
            "name": "Dielectric Stroke",
            "description": "Single-stroke skeleton font (centerline polylines), "
                           "generated from the KiCad symbol library "
                           "(kicad/font.kicad_sym).",
            "unitsPerEm": 1000,
            "coordinateSystem": "y-up, baseline at y=0, origin at left sidebearing",
            "monospace": True,
            "advanceWidth": round(12 * scale1000),
            "capHeight": round(20 * scale1000),
            "xHeight": round(12 * scale1000),
            "descent": round(-6 * scale1000),
            "license": "OFL-1.1",
        },
        "glyphs": {},
    }
    for name in sorted(skeletons):
        uni = glyphs[name]["unicode"]
        strokes = [[[round(x * scale1000, 2), round(y * scale1000, 2)]
                    for x, y in s] for s in skeletons[name]]
        data["glyphs"][name] = {
            "unicode": f"U+{uni:04X}" if uni is not None and uni >= 0 else None,
            "advance": round(12 * scale1000),
            "strokes": strokes,
        }
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(data, fh, indent=1)


def write_kicad_newstroke(path, skeletons, glyphs):
    """Encode glyphs in KiCad's native 'newstroke' (Hershey-derived) format.

    Verified against KiCad master, common/font/stroke_font.cpp:
      * coordinate char = chr('R' + value), one unit = 1/21 em
        (STROKE_FONT_SCALE = 1/21)
      * x is stored absolute:  point.x = (c0-'R')/21 - glyphStartX
      * y is stored with FONT_OFFSET = -8:
            point.y = (c1-'R'-8)/21   =>  char value = round(y_em*21 + 8)
        so the baseline encodes as 'Z' and descenders as chars < 'Z'
      * the FIRST TWO chars give glyphStartX/glyphEndX in the same units;
        glyphWidth = endX - startX is the advance width.  KiCad's built-in
        font is monospaced, so we store startX = 0 and endX = the 12/26-em
        monospace advance for every glyph.
      * ' R' (space + 'R') lifts the pen
      * glyphs are addressed by ASCII code (c - ' '), range 32..126 only.

    NOTE: 1/21-em quantization is coarse (~3% advance error; ~0.05 mm steps at
    1 mm text height).  KiCad itself only loads its built-in font (LoadFont
    returns nullptr for any other name), so this export demonstrates the
    encoding and could seed an upstream KiCad MR adding custom stroke fonts
    (e.g. as newstroke_font.cpp data).  For real CNC/plotter work use the
    SVG 1.1 or JSON stroke exports, which are exact.
    """
    K = 21.0                      # stroke units per em
    advance_em = 12.0 / SFD_EM    # monospace advance, em
    start_char = chr(82)          # glyphStartX = 0 -> 'R'
    end_char = chr(82 + int(round(advance_em * K)))

    def ch(v):
        c = chr(82 + int(round(v)))
        if not (32 <= ord(c) <= 126):
            raise ValueError(f"KiCad stroke coordinate {v} outside ASCII range")
        return c

    uni2name = {}
    for n, g in glyphs.items():
        u = g["unicode"]
        if u is not None and 32 <= u <= 126:
            uni2name.setdefault(u, n)

    lines = [
        "# Dielectric in KiCad 'newstroke' (Hershey-derived) stroke-font encoding",
        "# Format (verified against KiCad common/font/stroke_font.cpp):",
        "#   coordinate char = chr('R' + round(value)), 1 unit = 1/21 em",
        "#   x stored absolute; y stored as round(y_em*21) + 8 (FONT_OFFSET -8,",
        "#     i.e. baseline -> 'Z'); ' R' = pen up",
        "#   first two chars = glyphStartX/glyphEndX; advance width = endX-startX",
        "#     (stored here as startX=0, endX=monospace advance -> uniform width)",
        "#   glyphs are indexed by ASCII code (c - ' '), 32..126 only",
        "",
        "# NOTE: KiCad only loads its built-in stroke font today (LoadFont returns",
        "# nullptr for other names).  This file documents the encoding and can be",
        "# turned into newstroke_font.cpp data for an upstream KiCad MR.",
        "",
    ]
    n_ok = 0
    for uni in range(32, 127):
        name = uni2name.get(uni)
        strokes = [s for s in skeletons.get(name, []) if s] if name else []
        enc = [start_char, end_char]
        for s in strokes:
            enc.append(" R")
            for x, y in s:
                enc.append(ch(x / SFD_EM * K))
                enc.append(ch(y / SFD_EM * K + 8))
        if strokes:
            n_ok += 1
        lines.append(f"# U+{uni:04X} {chr(uni)!r} {name or '-'}")
        lines.append("".join(enc))
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(lines) + "\n")
    return n_ok


# ----------------------------------------------------------------------------
# preview
# ----------------------------------------------------------------------------

def contours_to_svg_path(contours, scale1000, ox=0.0, oy=0.0):
    """Convert font-unit contours to an SVG path (y-flipped, 1000-upem-like space
    where oy is the baseline position in SVG coords)."""
    parts = []
    for c in contours:
        if not c:
            continue
        d = "M " + " L ".join(
            f"{_fmt(ox + x * scale1000 / UPEM)} {_fmt(oy - y * scale1000 / UPEM)}"
            for x, y in c)
        parts.append(d + " Z")
    return " ".join(parts)


def write_preview_glyphs(path, glyph_contours, names, cols=12, cell=1.6):
    """grid sheet of outlined glyphs at default weight"""
    scale1000 = 1000 / UPEM
    rows = math.ceil(len(names) / cols)
    W, H = cols * cell * 1000, rows * cell * 1000
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W:.0f} {H:.0f}" '
           f'width="{W/2:.0f}" height="{H/2:.0f}">',
           '<rect width="100%" height="100%" fill="white"/>']
    for i, name in enumerate(names):
        cx, cy = i % cols, i // cols
        ox = cx * cell * 1000 + 0.2 * 1000
        baseline = (cy + 0.75) * cell * 1000
        out.append(f'<path d="{contours_to_svg_path(glyph_contours[name], scale1000, ox, baseline)}" '
                   'fill="#1a5fb4" fill-rule="nonzero"/>')
        out.append(f'<line x1="{cx*cell*1000:.0f}" y1="{baseline:.0f}" '
                   f'x2="{(cx+1)*cell*1000:.0f}" y2="{baseline:.0f}" stroke="#dddddd"/>')
    out.append("</svg>")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(out))


def write_preview_text(path, text, wghts, glyphs, skeletons):
    """sample text rendered at several wght locations (stroked outlines)"""
    scale1000 = 1000 / UPEM
    adv = 0.62 * 1000  # advance in preview units
    line_h = 1.5 * 1000
    W = max(len(text), 1) * adv + 200
    H = len(wghts) * line_h + 100
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W:.0f} {H:.0f}" '
           f'width="{W/2:.0f}" height="{H/2:.0f}">',
           '<rect width="100%" height="100%" fill="white"/>']
    colors = ["#999999", "#1a5fb4", "#a51d2d", "#26a269"]
    uni2name = {}
    for n, g in glyphs.items():
        if g["unicode"] is not None and g["unicode"] >= 0:
            uni2name.setdefault(g["unicode"], n)

    from shapely.geometry import LineString as LS, Point as P
    for li, w in enumerate(wghts):
        r = stroke_sfd(w) / 2 * SCALE * scale1000  # pen radius in preview units
        baseline = li * line_h + 1.15 * 1000
        for ci, ch in enumerate(text):
            name = uni2name.get(ord(ch))
            if name is None or name not in skeletons:
                continue
            ox = 100 + ci * adv
            polys = []
            for s in skeletons[name]:
                pts = [(x * scale1000, y * scale1000) for x, y in s]
                if len(pts) == 1:
                    polys.append(P(*pts[0]).buffer(r, quad_segs=16))
                else:
                    polys.append(LS(pts).buffer(r, cap_style=1, join_style=1,
                                                quad_segs=16))
            if not polys:
                continue
            u = unary_union(polys)
            for g in getattr(u, "geoms", [u]):
                if g.is_empty or g.geom_type != "Polygon":
                    continue
                g = orient(g, sign=1.0)
                d = ("M " + " L ".join(
                    f"{_fmt(ox + x)} {_fmt(baseline - y)}"
                    for x, y in list(g.exterior.coords)[:-1])) + " Z"
                out.append(f'<path d="{d}" fill="{colors[li % len(colors)]}"/>')
                for ring in g.interiors:
                    d = ("M " + " L ".join(
                        f"{_fmt(ox + x)} {_fmt(baseline - y)}"
                        for x, y in list(ring.coords)[:-1])) + " Z"
                    out.append(f'<path d="{d}" fill="white"/>')
        out.append(f'<text x="10" y="{baseline:.0f}" font-size="60" '
                   f'fill="#666">wght={w}</text>')
    out.append("</svg>")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(out))


# ----------------------------------------------------------------------------
# driver
# ----------------------------------------------------------------------------

GLIF_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9._]*$")


def main():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    # --- arguments: --kicad DIR [--masters W,...] [--cap-points N] [--build] --
    # --kicad DIR is the design source: a KiCad symbol-library project
    # (font.kicad_sym + charlist.txt).  --masters overrides the shipped
    # weights (must include 400), --cap-points the round cap resolution.
    # --build additionally runs fontmake for the variable TTF.
    kicad_dir, do_build = None, False
    master_weights = list(MASTER_WEIGHTS)
    cap_points = CAP_POINTS
    argv = sys.argv[1:]
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--kicad":
            kicad_dir = argv[i + 1]
            i += 2
        elif a == "--build":
            do_build = True
            i += 1
        elif a.startswith("--kicad="):
            kicad_dir = a.split("=", 1)[1]
            i += 1
        elif a == "--masters":
            master_weights = [int(v) for v in argv[i + 1].split(",") if v.strip()]
            i += 2
        elif a.startswith("--masters="):
            master_weights = [int(v) for v in a.split("=", 1)[1].split(",") if v.strip()]
            i += 1
        elif a == "--cap-points":
            cap_points = int(argv[i + 1])
            i += 2
        elif a.startswith("--cap-points="):
            cap_points = int(a.split("=", 1)[1])
            i += 1
        else:
            sys.exit(f"unknown argument: {a!r} (usage: --kicad DIR "
                     "[--masters W,...] [--cap-points N] [--build])")
    if 400 not in master_weights:
        sys.exit("--masters must include the axis default 400")
    if cap_points < 8 or cap_points % 4:
        sys.exit("--cap-points must be a multiple of 4 >= 8 "
                 "(capsule contours have cap_points + 2 points)")
    master_weights = sorted(set(master_weights))
    if not kicad_dir:
        sys.exit("--kicad DIR is required (design source: KiCad symbol library)")
    if not os.path.isabs(kicad_dir):
        kicad_dir = os.path.join(root, kicad_dir)
    from kicad_input import load_kicad
    print(f"loading KiCad sources from {kicad_dir} ...")
    glyphs, uni2name = load_kicad(kicad_dir)
    print(f"  {len(glyphs)} glyphs in KiCad library")
    build = os.path.join(root, "build")
    preview_dir = os.path.join(build, "preview")
    os.makedirs(preview_dir, exist_ok=True)

    skeletons, missing = compose_skeletons(glyphs, uni2name)
    n_multi = sum(1 for s in skeletons.values() if any(len(st) >= 2 for st in s))
    n_dots = sum(1 for s in skeletons.values() if s and all(len(st) == 1 for st in s))
    print(f"  {len(skeletons)} glyphs resolved to skeletons: {n_multi} multi-point, "
          f"{n_dots} dot-only, {len(skeletons) - n_multi - n_dots} intentionally blank")
    print(f"  {len(missing)} glyphs have no extractable skeleton "
          "(details in build/missing-glyphs.txt)")

    # skip glyph names that are invalid as PostScript / fontTools names
    # (.notdef is exempted: it is handled specially below)
    for n in sorted(skeletons):
        if n != ".notdef" and not GLIF_NAME_RE.match(n):
            print(f"  ! skipping glyph with invalid name: {n!r}")
            del skeletons[n]

    # ---- variable-font masters ---------------------------------------------
    # NOTE on the axis range: with a fixed skeleton, growing the stroke width
    # eventually changes the stroked outline's structure (tangent caps stitch
    # differently, counters close), which TrueType gvar cannot interpolate
    # directly -- the segment capsules plus correspond_glyph handle that, and
    # anything that cannot be certified ships static.
    # Default masters: the two axis extremes plus the axis default (Regular
    # 400).  Segment-capsule outlines are affine in wght, so these three
    # reproduce every weight exactly; pass --masters 100,250,400,...,1000 for a
    # STAT with more named instances (or if a glyph needs the union pipeline,
    # whose boolean boundary does move nonlinearly).
    _used_styles = set()
    master_specs = []
    for w in master_weights:
        style = style_name(w)
        if style in _used_styles:          # e.g. 200 and 250 both map to Light
            style = f"{style}{w}"
        _used_styles.add(style)
        master_specs.append((f"Dielectric-{style}", style, w))
    # contours are filled in per glyph below (segment capsules, or union
    # stroking for the rare fallback glyph)
    per_master = {dirname: {} for dirname, _, _ in master_specs}

    # TrueType gvar interpolation requires identical, correctly-corresponding
    # point structure in all masters.  Analytic segment capsules provide that by
    # construction (constant point count, vertices affine in pen radius);
    # correspond_glyph establishes it for the union fallback path (see its
    # section comment).  Glyphs that neither path can certify ship in the default
    # master only -- present at every weight, but unvaried -- rather than being
    # dropped from the font.
    keep, static, matched, seg_names, per_stroke_names = [], [], [], [], []
    default_idx = next(i for i, (_, _, w) in enumerate(master_specs) if w == 400)
    radii_all = [stroke_sfd(w) / 2.0 * SCALE for _, _, w in master_specs]
    for name in sorted(skeletons):
        truths = []
        for _i in range(len(master_specs) - 1):
            wmid = (master_specs[_i][2] + master_specs[_i + 1][2]) / 2
            truths.append(stroke_glyph(skeletons[name],
                                       stroke_sfd(wmid) / 2.0 * SCALE))
        # Primary path: analytic per-segment capsules -- constant point count
        # and vertex parameterization at every radius, so the masters
        # interpolate exactly (no alignment step).  Falls back to buffered
        # per-stroke outlines, then to the union + correspondence pipeline, if
        # the truth gate trips.
        aligned = None
        cand = stroke_outlines_per_segment(skeletons[name], radii_all, cap_points)
        if cand is not None and _midpoint_gate(cand, truths):
            aligned = cand
            seg_names.append(name)
        if aligned is None:
            for _mode in ("rot", "dtw", "proj"):
                cand = stroke_outlines_per_stroke(skeletons[name], radii_all,
                                                  default_idx, _mode)
                if cand is not None and _midpoint_gate(cand, truths):
                    aligned = cand
                    per_stroke_names.append(name)
                    break
        if aligned is None:
            # union fallback: stroke the boolean union at every master and
            # establish index correspondence by resampling
            mcs = [stroke_glyph(skeletons[name], r) for r in radii_all]
            aligned = correspond_glyph(mcs, default_idx, truths)
            if aligned is not None and aligned != mcs:
                matched.append(name)
        if aligned is None:
            static.append(name)
            # present at every weight, but unvaried: keep the default master's
            # shape instead of dropping the glyph
            per_master[master_specs[default_idx][0]][name] = mcs[default_idx]
            continue
        for (d, _, _), ac in zip(master_specs, aligned):
            per_master[d][name] = ac
        keep.append(name)
    if seg_names:
        n_c = sum(len(per_master[master_specs[0][0]][n]) for n in seg_names)
        n_p = sum(len(c) for n in seg_names
                  for c in per_master[master_specs[0][0]][n])
        print(f"  {len(seg_names)} glyph(s) composed from analytic segment "
              f"capsules ({cap_points}+2 points each; {n_c} contours, {n_p} "
              f"points at wght {master_specs[0][2]}; no union, overlaps fill "
              f"as union)")
    if per_stroke_names:
        print(f"  {len(per_stroke_names)} glyph(s) needed the buffered "
              f"per-stroke fallback:")
        print("      " + ", ".join(per_stroke_names))
    if matched:
        print(f"  {len(matched)} glyph(s) re-parameterized for cross-master "
              f"correspondence (outlines unchanged):")
        print("      " + ", ".join(matched))
    if static:
        print(f"  ! {len(static)} glyph(s) ship at the default weight only "
              f"(outline structure changes with stroke width):")
        print("      " + ", ".join(static))

    # unicode assignment: first glyph (alphabetical) wins duplicates
    present = sorted(set(keep) | set(static))
    glyph_order = [".notdef"] + [n for n in present if n != ".notdef"]
    uni_map = {".notdef": None}
    seen = set()
    for name in present:
        u = glyphs[name]["unicode"]
        if u is not None and u >= 0 and u not in seen:
            seen.add(u)
            uni_map[name] = u
        else:
            uni_map[name] = None

    adv_default = round(12 * SCALE)  # 945 — matches the existing static TTF
    for dirname, style, wght in master_specs:
        is_default = (wght == 400)  # the axis default master (see master_specs)
        names_here = present if is_default else keep
        order_here = [".notdef"] + [n for n in present
                                    if n != ".notdef" and n in names_here]
        data = {".notdef": (None, adv_default, [])}
        for name in names_here:
            if name == ".notdef":
                continue
            w = glyphs[name]["width"] or 12
            data[name] = (uni_map[name], round(w * SCALE), per_master[dirname][name])
        write_ufo(os.path.join(build, f"{dirname}.ufo"), style, wght, data, order_here)
        print(f"  wrote build/{dirname}.ufo  (wght {wght})")

    write_designspace(os.path.join(build, "Dielectric.designspace"),
                      [(f"{d}.ufo", s, w) for d, s, w in master_specs],
                      axis_min=min(w for _, _, w in master_specs),
                      axis_max=max(w for _, _, w in master_specs),
                      axis_default=400)
    print("  wrote build/Dielectric.designspace")

    # ---- stroke-font exports -------------------------------------------------
    scale1000 = 1000.0 / SFD_EM   # SFD units -> 1000-upem skeleton units
    write_svg_font(os.path.join(build, "DielectricStroke.svg"),
                   skeletons, glyphs, scale1000, 12.0)
    write_json_strokes(os.path.join(build, "dielectric-strokes.json"),
                       skeletons, glyphs, scale1000)
    n_ascii = write_kicad_newstroke(os.path.join(build, "dielectric-kicad-newstroke.txt"),
                                    skeletons, glyphs)
    print("  wrote build/DielectricStroke.svg (SVG 1.1 stroke font)")
    print("  wrote build/dielectric-strokes.json")
    print(f"  wrote build/dielectric-kicad-newstroke.txt ({n_ascii} ASCII glyphs)")

    # ---- previews --------------------------------------------------------------
    r400 = stroke_sfd(400) / 2.0 * SCALE
    preview_names = [n for n in present if n != ".notdef"]
    default_contours = {n: stroke_glyph(skeletons[n], r400) for n in preview_names}
    write_preview_glyphs(os.path.join(preview_dir, "glyphs.svg"),
                         default_contours, preview_names, cols=12, cell=1.3)
    write_preview_text(os.path.join(preview_dir, "weights.svg"),
                       "Dielectric 0123 (gjpqy)",
                       list(range(min(master_weights), max(master_weights) + 1, 100)),
                       glyphs, skeletons)
    print("  wrote build/preview/glyphs.svg and build/preview/weights.svg")

    # ---- report ------------------------------------------------------------------
    with open(os.path.join(build, "build-info.json"), "w", encoding="utf-8") as fh:
        json.dump({"masters": [w for _, _, w in master_specs],
                   "axis": [min(master_weights), 400, max(master_weights)],
                   "cap_points": cap_points,
                   "glyphs": len(glyph_order),
                   "segment_composed": len(seg_names),
                   "per_stroke_fallback": per_stroke_names,
                   "static": static}, fh, indent=2)
        fh.write("\n")
    with open(os.path.join(build, "missing-glyphs.txt"), "w", encoding="utf-8",
              newline="\n") as fh:
        fh.write("# Glyphs with no extractable skeleton (redesign or trace these)\n")
        for name, reason in sorted(missing):
            fh.write(f"{name}\t{reason}\n")
        if static:
            fh.write("\n# Static in the variable font (default weight only; "
                     "stroked outline point count changes with stroke width)\n")
            for name in static:
                fh.write(f"{name}\n")

    print()
    if do_build:
        import subprocess
        out_ttf = os.path.join(build, "Dielectric[wght].ttf")
        cmd = ["fontmake", "-m", os.path.join(build, "Dielectric.designspace"),
               "-o", "variable", "--output-path", out_ttf]
        print("building variable font:")
        print("  " + " ".join(cmd))
        r = subprocess.run(cmd, capture_output=True, text=True)
        ok = r.returncode == 0 and os.path.isfile(out_ttf)
        print(f"  fontmake rc={r.returncode}  "
              f"output={'OK' if ok else 'FAILED'}: build/Dielectric[wght].ttf")
        if not ok:
            tail = ((r.stderr or "") + "\n" + (r.stdout or "")).splitlines()
            print("\n".join(tail[-30:]))
            sys.exit(1)
    else:
        print("next step:")
        print('  fontmake -m build/Dielectric.designspace -o variable '
              '--output-path "build/Dielectric[wght].ttf"')
        print('  (or re-run with --build to do this automatically)')


if __name__ == "__main__":
    main()
