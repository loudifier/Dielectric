"""Analytic capsule checks: constant structure, winding, exact affinity in the
pen radius (what makes 3-master interpolation exact), snapping safety, and
parity with GEOS buffering at matched arc resolution."""
import math
import sys

sys.path.insert(0, "tools")
import skelfont as sk
from shapely.geometry import LineString, Polygon

SEGMENTS = [((0, 0), (1, 0)), ((0, 0), (0, 1)), ((0, 0), (1, 1)),
            ((3, -2), (3.4, 5)), ((0, 0), (0.02, 0)), ((-5, 2), (7, -3))]
RADII = [0.25, 0.6, 1.0, 2.5, 6.0]


def shoelace(ring):
    a, n = 0.0, len(ring)
    for i in range(n):
        x1, y1 = ring[i]
        x2, y2 = ring[(i + 1) % n]
        a += x1 * y2 - x2 * y1
    return a / 2


def geos_capsule(a, b, r, quad_segs):
    return LineString([(a[0] * sk.SCALE, a[1] * sk.SCALE),
                       (b[0] * sk.SCALE, b[1] * sk.SCALE)]).buffer(
        r, cap_style=1, join_style=1, quad_segs=quad_segs)


bad = []
for cap in (16, 24, 32, 64):
    for (a, b) in SEGMENTS:
        fu = ((a[0] * sk.SCALE, a[1] * sk.SCALE), (b[0] * sk.SCALE, b[1] * sk.SCALE))
        for r in RADII:
            ring = sk._capsule_ring(fu[0], fu[1], r * sk.SCALE, cap)
            if len(ring) != cap + 2:
                bad.append(("point count", cap, a, b, r, len(ring)))
            if shoelace(ring) >= 0:
                bad.append(("winding", cap, a, b, r))
            if len(sk._snap_ring(ring)) < 3:
                bad.append(("snap collapsed", cap, a, b, r))
            if not sk._ring_pinch_ok(sk._snap_ring(ring)):
                bad.append(("snap invalid", cap, a, b, r))
    dot = sk._circle_ring((2, 3), 1.0 * sk.SCALE, cap)
    if len(dot) != cap or shoelace(dot) >= 0:
        bad.append(("dot", cap, len(dot), shoelace(dot)))

# exact affinity: every vertex is P + r*u with u independent of r, so a middle
# master must be the exact linear blend of the extremes (float level)
for cap in (16, 24, 64):
    for (a, b) in SEGMENTS:
        r1, r2, r3 = 0.25 * sk.SCALE, 1.0 * sk.SCALE, 2.5 * sk.SCALE
        v1 = sk._capsule_ring(a, b, r1, cap)
        v2 = sk._capsule_ring(a, b, r2, cap)
        v3 = sk._capsule_ring(a, b, r3, cap)
        t = (r2 - r1) / (r3 - r1)
        dev = max(abs(v2[i][k] - (v1[i][k] + t * (v3[i][k] - v1[i][k])))
                  for i in range(len(v1)) for k in (0, 1))
        if dev > 1e-9:
            bad.append(("affinity", cap, a, b, dev))

# how far the faceted caps sit inside a true round pen, and agreement with
# GEOS at matched resolution
worst_deficit, worst_at = 0.0, None
for (a, b) in SEGMENTS:
    for r in RADII:
        fu = ((a[0] * sk.SCALE, a[1] * sk.SCALE), (b[0] * sk.SCALE, b[1] * sk.SCALE))
        rr = r * sk.SCALE
        true = LineString(fu).buffer(rr, cap_style=1, join_style=1, quad_segs=256)
        mine = Polygon(sk._capsule_ring(fu[0], fu[1], rr, 64))
        d = (true.area - mine.area) / true.area
        if d > worst_deficit:
            worst_deficit, worst_at = d, (a, b, r)

par = []
for (a, b) in SEGMENTS[:4]:
    for r in (0.6, 2.5):
        fu = ((a[0] * sk.SCALE, a[1] * sk.SCALE),
              (b[0] * sk.SCALE, b[1] * sk.SCALE))
        rr = r * sk.SCALE
        mine = Polygon(sk._capsule_ring(fu[0], fu[1], rr, 64))
        theirs = LineString(fu).buffer(rr, cap_style=1, join_style=1, quad_segs=16)
        par.append(round(mine.symmetric_difference(theirs).area
                         / theirs.area * 100, 3))

print("structure / winding / affinity / snapping problems:", len(bad))
for x in bad[:12]:
    print("  ", x)
print(f"worst area deficit of 64-point caps vs true round pen: "
      f"{worst_deficit * 100:.2f}% {worst_at or ''}")
print("analytic vs GEOS capsule symdiff % (matched 64-point arcs):", par)

r_black = sk.stroke_sfd(max(sk.MASTER_WEIGHTS)) / 2 * sk.SCALE
print(f"cap faceting at the heaviest master's pen radius ({r_black:.0f} units):")
for cap in (8, 12, 16, 20, 24, 32, 48, 64):
    err = r_black * (1 - math.cos(math.pi / cap))
    print(f"  cap {cap:3d} ({cap + 2:3d} pts/capsule): max radial error "
          f"{err:5.2f} units = {err / sk.UPEM * 100:.3f}% of em")
assert not bad, "capsule checks failed"
print("CAPSULES OK")
