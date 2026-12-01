"""
Core geometry for flat-board (sheet material) products.

Coordinate conventions (used everywhere: engine, API, and the Three.js studio):
  * Units are millimetres.
  * World space is right-handed with +Y up.
  * Each component is a flat plate drawn in its own local XY plane. The plate
    occupies local z in [-t/2, +t/2] (centred on its mid-plane).
  * Placement = position [x, y, z] + rotation [rx, ry, rz] in DEGREES using the
    intrinsic Euler order 'XYZ' — identical to THREE.Euler's default, i.e. the
    rotation matrix is R = Rx · Ry · Rz. The API also returns the full 4x4
    world matrix so renderers never re-derive the transform.
"""
import itertools
import math

EPS = 1e-9


# ---------------------------------------------------------------------------
# Small vector helpers (plain tuples/lists, no numpy dependency)
# ---------------------------------------------------------------------------

def v_add(a, b):
    return [a[0] + b[0], a[1] + b[1], a[2] + b[2]]


def v_sub(a, b):
    return [a[0] - b[0], a[1] - b[1], a[2] - b[2]]


def v_scale(a, s):
    return [a[0] * s, a[1] * s, a[2] * s]


def v_dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def v_cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def v_len(a):
    return math.sqrt(v_dot(a, a))


def v_norm(a):
    n = v_len(a)
    return [a[0] / n, a[1] / n, a[2] / n] if n > EPS else [0.0, 0.0, 0.0]


# ---------------------------------------------------------------------------
# Rigid transforms
# ---------------------------------------------------------------------------

def mat_mul(a, b):
    return [[sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)] for i in range(3)]


def rotation_matrix(rotation_deg):
    """R = Rx · Ry · Rz (THREE.Euler order 'XYZ')."""
    rx, ry, rz = (math.radians(v) for v in rotation_deg)
    cx, sx = math.cos(rx), math.sin(rx)
    cy, sy = math.cos(ry), math.sin(ry)
    cz, sz = math.cos(rz), math.sin(rz)
    Rx = [[1, 0, 0], [0, cx, -sx], [0, sx, cx]]
    Ry = [[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]]
    Rz = [[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]]
    return mat_mul(mat_mul(Rx, Ry), Rz)


class Frame:
    """World placement of a plate: local -> world and back."""

    def __init__(self, position, rotation_deg):
        self.p = [float(c) for c in position]
        self.R = rotation_matrix(rotation_deg)

    def axis(self, i):
        return [self.R[0][i], self.R[1][i], self.R[2][i]]

    @property
    def normal(self):
        return self.axis(2)

    def to_world(self, local):
        x, y = local[0], local[1]
        z = local[2] if len(local) > 2 else 0.0
        R = self.R
        return [R[0][0] * x + R[0][1] * y + R[0][2] * z + self.p[0],
                R[1][0] * x + R[1][1] * y + R[1][2] * z + self.p[1],
                R[2][0] * x + R[2][1] * y + R[2][2] * z + self.p[2]]

    def dir_to_world(self, local):
        x, y = local[0], local[1]
        z = local[2] if len(local) > 2 else 0.0
        R = self.R
        return [R[0][0] * x + R[0][1] * y + R[0][2] * z,
                R[1][0] * x + R[1][1] * y + R[1][2] * z,
                R[2][0] * x + R[2][1] * y + R[2][2] * z]

    def to_local(self, world):
        d = v_sub(world, self.p)
        R = self.R  # inverse of a rotation matrix is its transpose
        return [R[0][0] * d[0] + R[1][0] * d[1] + R[2][0] * d[2],
                R[0][1] * d[0] + R[1][1] * d[1] + R[2][1] * d[2],
                R[0][2] * d[0] + R[1][2] * d[1] + R[2][2] * d[2]]

    def dir_to_local(self, world):
        R = self.R
        return [R[0][0] * world[0] + R[1][0] * world[1] + R[2][0] * world[2],
                R[0][1] * world[0] + R[1][1] * world[1] + R[2][1] * world[2],
                R[0][2] * world[0] + R[1][2] * world[1] + R[2][2] * world[2]]

    def matrix4(self):
        """Column-major 4x4 (THREE.Matrix4.fromArray layout)."""
        R, p = self.R, self.p
        return [R[0][0], R[1][0], R[2][0], 0,
                R[0][1], R[1][1], R[2][1], 0,
                R[0][2], R[1][2], R[2][2], 0,
                p[0], p[1], p[2], 1]


# ---------------------------------------------------------------------------
# 2D polygon helpers
# ---------------------------------------------------------------------------

def signed_area(poly):
    a = 0.0
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        a += x1 * y2 - x2 * y1
    return a / 2.0


def bbox(poly):
    xs = [p[0] for p in poly]
    ys = [p[1] for p in poly]
    return min(xs), min(ys), max(xs), max(ys)


def _orient(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def segments_intersect(p1, p2, p3, p4):
    """Proper or touching intersection test for segments p1p2 and p3p4."""
    d1 = _orient(p3, p4, p1)
    d2 = _orient(p3, p4, p2)
    d3 = _orient(p1, p2, p3)
    d4 = _orient(p1, p2, p4)
    if ((d1 > EPS and d2 < -EPS) or (d1 < -EPS and d2 > EPS)) and \
       ((d3 > EPS and d4 < -EPS) or (d3 < -EPS and d4 > EPS)):
        return True

    def on_seg(a, b, c):
        return min(a[0], b[0]) - EPS <= c[0] <= max(a[0], b[0]) + EPS and \
            min(a[1], b[1]) - EPS <= c[1] <= max(a[1], b[1]) + EPS
    if abs(d1) <= EPS and on_seg(p3, p4, p1):
        return True
    if abs(d2) <= EPS and on_seg(p3, p4, p2):
        return True
    if abs(d3) <= EPS and on_seg(p1, p2, p3):
        return True
    if abs(d4) <= EPS and on_seg(p1, p2, p4):
        return True
    return False


_SELF_X = {}                    # outline -> its crossings, for big outlines (gears, splines) repeated across a design


def self_intersections(poly):
    """Return list of (i, j) edge index pairs that intersect (non-adjacent edges), sorted. Only edges whose x ranges
    overlap are tested (a sweep), and big outlines are remembered: a gear repeated 20 times is checked once."""
    n = len(poly)
    key = tuple(map(tuple, poly)) if n > 64 else None
    if key is not None and key in _SELF_X:
        return list(_SELF_X[key])
    boxes = []
    for i in range(n):
        (x1, y1), (x2, y2) = poly[i][:2], poly[(i + 1) % n][:2]
        boxes.append((min(x1, x2), max(x1, x2), min(y1, y2), max(y1, y2), i))
    boxes.sort()
    hits = []
    for k, (ax0, ax1, ay0, ay1, i) in enumerate(boxes):
        for bx0, _bx1, by0, by1, j in boxes[k + 1:]:
            if bx0 > ax1:
                break
            if by0 > ay1 or ay0 > by1:
                continue
            lo, hi = (i, j) if i < j else (j, i)
            if (lo + 1) % n == hi or (hi + 1) % n == lo:
                continue
            if segments_intersect(poly[lo], poly[(lo + 1) % n], poly[hi], poly[(hi + 1) % n]):
                hits.append((lo, hi))
    hits.sort()
    if key is not None:
        if len(_SELF_X) > 20_000:
            _SELF_X.clear()
        _SELF_X[key] = tuple(hits)
    return hits


def point_in_polygon(pt, poly):
    x, y = pt
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if (yi > y) != (yj > y):
            xint = (xj - xi) * (y - yi) / (yj - yi) + xi
            if x < xint:
                inside = not inside
        j = i
    return inside


def dist_point_segment(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    l2 = dx * dx + dy * dy
    t = 0.0 if l2 < EPS else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / l2))
    qx, qy = a[0] + t * dx, a[1] + t * dy
    return math.hypot(p[0] - qx, p[1] - qy)


def dist_to_boundary(p, poly):
    n = len(poly)
    return min(dist_point_segment(p, poly[i], poly[(i + 1) % n]) for i in range(n))


def near_boundary(p, poly, tol):
    """True if p is within tol of any polygon edge (early exit, bbox-rejected per segment)."""
    px, py = p
    n = len(poly)
    for i in range(n):
        a, b = poly[i], poly[(i + 1) % n]
        if px < min(a[0], b[0]) - tol or px > max(a[0], b[0]) + tol or \
           py < min(a[1], b[1]) - tol or py > max(a[1], b[1]) + tol:
            continue
        if dist_point_segment(p, a, b) <= tol:
            return True
    return False


def _rect_bounds_if_axis_aligned(poly):
    """If `poly` is a 4-vertex axis-aligned rectangle, return (x0, y0, x1, y1); else None."""
    if len(poly) != 4:
        return None
    xs = sorted({round(p[0], 9) for p in poly})
    ys = sorted({round(p[1], 9) for p in poly})
    if len(xs) != 2 or len(ys) != 2:
        return None
    # Verify all 4 corners are distinct (non-degenerate axis-aligned rectangle)
    pts = {(round(p[0], 9), round(p[1], 9)) for p in poly}
    if len(pts) != 4:
        return None
    return min(p[0] for p in poly), min(p[1] for p in poly), max(p[0] for p in poly), max(p[1] for p in poly)


def polygon_distance(pa, pb):
    """Minimum distance between two polygon boundaries (0 if they cross)."""
    ra, rb = _rect_bounds_if_axis_aligned(pa), _rect_bounds_if_axis_aligned(pb)
    if ra is not None and rb is not None:
        # Disjoint or overlapping axis-aligned rectangles
        if ra[0] < rb[2] - EPS and rb[0] < ra[2] - EPS and ra[1] < rb[3] - EPS and rb[1] < ra[3] - EPS:
            # Check if one lies strictly inside the other without crossing boundaries
            if (ra[0] > rb[0] + EPS and ra[2] < rb[2] - EPS and ra[1] > rb[1] + EPS and ra[3] < rb[3] - EPS):
                return min(ra[0] - rb[0], rb[2] - ra[2], ra[1] - rb[1], rb[3] - ra[3])
            if (rb[0] > ra[0] + EPS and rb[2] < ra[2] - EPS and rb[1] > ra[1] + EPS and rb[3] < ra[3] - EPS):
                return min(rb[0] - ra[0], ra[2] - rb[2], rb[1] - ra[1], ra[3] - rb[3])
            return 0.0
        dx = max(0.0, ra[0] - rb[2], rb[0] - ra[2])
        dy = max(0.0, ra[1] - rb[3], rb[1] - ra[3])
        return math.hypot(dx, dy)
    na, nb = len(pa), len(pb)
    for i in range(na):
        for j in range(nb):
            if segments_intersect(pa[i], pa[(i + 1) % na], pb[j], pb[(j + 1) % nb]):
                return 0.0
    d = min(dist_to_boundary(p, pb) for p in pa)
    return min(d, min(dist_to_boundary(p, pa) for p in pb))


def polygons_overlap(pa, pb):
    """True if the two polygon *areas* share interior points."""
    ra, rb = _rect_bounds_if_axis_aligned(pa), _rect_bounds_if_axis_aligned(pb)
    if ra is not None and rb is not None:
        return ra[0] < rb[2] - EPS and rb[0] < ra[2] - EPS and ra[1] < rb[3] - EPS and rb[1] < ra[3] - EPS
    na, nb = len(pa), len(pb)
    for i in range(na):
        for j in range(nb):
            if segments_intersect(pa[i], pa[(i + 1) % na], pb[j], pb[(j + 1) % nb]):
                return True
    return point_in_polygon(pa[0], pb) or point_in_polygon(pb[0], pa)


def rect_polygon(center, width, height, angle_deg=0.0):
    cx, cy = center
    a = math.radians(angle_deg)
    ca, sa = math.cos(a), math.sin(a)
    hw, hh = width / 2.0, height / 2.0
    pts = []
    for lx, ly in ((-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)):
        pts.append([cx + lx * ca - ly * sa, cy + lx * sa + ly * ca])
    return pts


def circle_polygon(center, diameter, segments=32):
    r = diameter / 2.0
    return [[center[0] + r * math.cos(2 * math.pi * i / segments),
             center[1] + r * math.sin(2 * math.pi * i / segments)] for i in range(segments)]


def offset_convex_polygon(poly, d):
    """Offset a CCW convex polygon outward by d (mitred corners)."""
    n = len(poly)
    lines = []
    for i in range(n):
        a, b = poly[i], poly[(i + 1) % n]
        dx, dy = b[0] - a[0], b[1] - a[1]
        L = math.hypot(dx, dy)
        nx, ny = dy / L, -dx / L  # outward normal for CCW
        lines.append(((a[0] + nx * d, a[1] + ny * d), (dx, dy)))
    out = []
    for i in range(n):
        (p1, d1), (p2, d2) = lines[i - 1], lines[i]
        den = d1[0] * d2[1] - d1[1] * d2[0]
        t = ((p2[0] - p1[0]) * d2[1] - (p2[1] - p1[1]) * d2[0]) / den
        out.append([p1[0] + d1[0] * t, p1[1] + d1[1] * t])
    return out


def angle_diff_mod180(a, b):
    d = (a - b) % 180.0
    return min(d, 180.0 - d)


def convex_hull(points):
    """Andrew's monotone chain; CCW, no collinear points."""
    pts = sorted(set((float(p[0]), float(p[1])) for p in points))
    if len(pts) <= 2:
        return [list(p) for p in pts]

    def half(seq):
        h = []
        for p in seq:
            while len(h) >= 2 and _orient(h[-2], h[-1], p) <= EPS:
                h.pop()
            h.append(p)
        return h
    lower, upper = half(pts), half(reversed(pts))
    return [list(p) for p in lower[:-1] + upper[:-1]]


def oriented_rect(poly):
    """Minimum-area bounding rectangle (rotating calipers over the hull edges).

    Returns {'length', 'width', 'angle', 'origin'}: length >= width; `angle` (deg) is the direction of the
    length axis in the polygon's frame; `origin` is the rectangle corner with minimum (u, v) along
    (length axis, width axis). This is the blank a board is cut from, independent of how it is drawn.
    """
    hull = convex_hull(poly)
    best = None
    for i in range(len(hull)):
        a, b = hull[i], hull[(i + 1) % len(hull)]
        L = math.hypot(b[0] - a[0], b[1] - a[1])
        if L < EPS:
            continue
        ux, uy = (b[0] - a[0]) / L, (b[1] - a[1]) / L
        us = [p[0] * ux + p[1] * uy for p in hull]
        vs = [-p[0] * uy + p[1] * ux for p in hull]
        w, h = max(us) - min(us), max(vs) - min(vs)
        # prefer the axis-aligned candidate on (numerical) ties so rectangles drawn square stay at 0 deg
        key = (round(w * h, 6), round(min(abs(math.degrees(math.atan2(uy, ux))) % 90, 90 - abs(math.degrees(math.atan2(uy, ux))) % 90), 6))
        if best is None or key < best[0]:
            best = (key, ux, uy, min(us), min(vs), w, h)
    if best is None:
        return {'length': 0.0, 'width': 0.0, 'angle': 0.0, 'origin': [0.0, 0.0]}
    _k, ux, uy, u0, v0, w, h = best
    if h > w:  # make the long side the length axis (rotate the frame by +90 deg)
        ux, uy, u0, v0, w, h = -uy, ux, v0, -(u0 + w), h, w
    ang = math.degrees(math.atan2(uy, ux))
    if ang <= -90 + 1e-9 or ang > 90 + 1e-9:  # report the length axis pointing towards +x
        ux, uy, u0, v0 = -ux, -uy, -(u0 + w), -(v0 + h)
        ang = math.degrees(math.atan2(uy, ux))
    return {'length': w, 'width': h, 'angle': ang, 'origin': [u0 * ux - v0 * uy, u0 * uy + v0 * ux]}


def offset_edges(poly, inward):
    """Move each edge of a CCW simple polygon inward by inward[i] mm (negative = outward); vertices are
    re-intersected from the moved neighbouring edge lines (collinear neighbours keep the moved point)."""
    n = len(poly)
    lines = []
    for i in range(n):
        a, b = poly[i], poly[(i + 1) % n]
        L = math.hypot(b[0] - a[0], b[1] - a[1]) or 1.0
        nx, ny = -(b[1] - a[1]) / L, (b[0] - a[0]) / L   # inward normal for CCW
        d = inward[i]
        lines.append(((a[0] + nx * d, a[1] + ny * d), (b[0] - a[0], b[1] - a[1])))
    out = []
    for i in range(n):
        (p1, d1), (p2, d2) = lines[i - 1], lines[i]
        den = d1[0] * d2[1] - d1[1] * d2[0]
        if abs(den) < 1e-12:
            out.append([p2[0], p2[1]])
            continue
        t = ((p2[0] - p1[0]) * d2[1] - (p2[1] - p1[1]) * d2[0]) / den
        out.append([p1[0] + d1[0] * t, p1[1] + d1[1] * t])
    return out


def near_pairs(boxes, gap):
    """Index pairs (i < j, sorted: the order a full double loop visits them) of axis-aligned boxes [(lo, hi), ...]
    (any number of axes; points are boxes with lo == hi) that are at most `gap` apart on every axis - a superset of every pair a proximity check can match.
    A uniform grid keeps this near-linear for thousands of boards wherever they are; boxes far larger than a cell (a
    base plate under everything) are compared with every box directly instead of filling thousands of cells."""
    n = len(boxes)
    if n < 2:
        return []
    dim, h = len(boxes[0][0]), gap / 2.0
    grown = [([lo[k] - h for k in range(dim)], [hi[k] + h for k in range(dim)]) for lo, hi in boxes]
    cell = []                                               # per axis: flat boards are thin along different axes
    for k in range(dim):
        ext = sorted(hi[k] - lo[k] for lo, hi in grown)
        cell.append(max(ext[len(ext) // 2], gap, 1e-3))     # the median board spans about one cell
    limit = 4 ** dim if dim > 3 else 64 if dim == 3 else 256    # cells a box may cover before it counts as "large"
    grid, large, first = {}, [], [None] * n            # first: each box's lowest cell on every axis
    for i, (lo, hi) in enumerate(grown):
        span = [(int(math.floor(lo[k] / cell[k])), int(math.floor(hi[k] / cell[k]))) for k in range(dim)]
        cells = 1
        for a, b in span:
            cells *= b - a + 1
        if cells > limit:
            large.append(i)
            continue
        first[i] = tuple(a for a, _b in span)
        for key in itertools.product(*(range(a, b + 1) for a, b in span)):
            grid.setdefault(key, []).append(i)

    def close(i, j):
        (alo, ahi), (blo, bhi) = grown[i], grown[j]
        for k in range(dim):
            if alo[k] > bhi[k] or blo[k] > ahi[k]:
                return False
        return True
    pairs = []
    for key, members in grid.items():
        for p in range(len(members)):
            i = members[p]
            fi = first[i]
            for q in range(p + 1, len(members)):
                j = members[q]
                # two overlapping boxes share every cell of their overlap: report the pair only from its first cell
                fj = first[j]
                if all(key[k] == (fi[k] if fi[k] > fj[k] else fj[k]) for k in range(dim)) and close(i, j):
                    pairs.append((i, j) if i < j else (j, i))
    big = set(large)
    for i in large:
        for j in range(n):
            if j != i and (j not in big or j > i) and close(i, j):
                pairs.append((i, j) if i < j else (j, i))
    pairs.sort()
    return pairs


def aabb_candidate_pairs(boxes, pad=0.0):
    """Sweep-and-prune broad phase over 3D boxes ``[(lo, hi), ...]``.

    Returns sorted index pairs ``(i, j)`` with ``i < j`` whose AABBs overlap
    when expanded by ``pad`` on every axis.
    """
    n = len(boxes)
    if n < 2:
        return []
    # Sweep along the axis with widest min-bound spread so stacked or elongated assemblies still prune well.
    best_ax = 0
    best_span = -1.0
    for ax in range(3):
        vals = [b[0][ax] for b in boxes]
        span = max(vals) - min(vals)
        if span > best_span:
            best_span = span
            best_ax = ax
    ax1, ax2 = (1, 2) if best_ax == 0 else (0, 2) if best_ax == 1 else (0, 1)
    order = sorted(range(n), key=lambda idx: boxes[idx][0][best_ax])
    pairs = []
    for p in range(n):
        i = order[p]
        loi, hii = boxes[i]
        limit = hii[best_ax] + pad
        loi1, hii1 = loi[ax1] - pad, hii[ax1] + pad
        loi2, hii2 = loi[ax2] - pad, hii[ax2] + pad
        for q in range(p + 1, n):
            j = order[q]
            loj, hij = boxes[j]
            if loj[best_ax] > limit:
                break
            if loj[ax1] <= hii1 and hij[ax1] >= loi1 and loj[ax2] <= hii2 and hij[ax2] >= loi2:
                pairs.append((i, j) if i < j else (j, i))
    pairs.sort()
    return pairs


def bbox_candidate_pairs_2d(boxes, pad=0.0):
    """Sweep-and-prune broad phase over 2D boxes ``[(x0, y0, x1, y1), ...]``.

    Returns sorted index pairs ``(i, j)`` with ``i < j`` within ``pad`` on both axes.
    """
    n = len(boxes)
    if n < 2:
        return []
    span_x = max(b[0] for b in boxes) - min(b[0] for b in boxes)
    span_y = max(b[1] for b in boxes) - min(b[1] for b in boxes)
    ax, other = (0, 1) if span_x >= span_y else (1, 0)
    order = sorted(range(n), key=lambda idx: boxes[idx][ax])
    pairs = []
    for p in range(n):
        i = order[p]
        bi = boxes[i]
        limit = bi[ax + 2] + pad
        lo_o, hi_o = bi[other] - pad, bi[other + 2] + pad
        for q in range(p + 1, n):
            j = order[q]
            bj = boxes[j]
            if bj[ax] > limit:
                break
            if bj[other] <= hi_o and bj[other + 2] >= lo_o:
                pairs.append((i, j) if i < j else (j, i))
    pairs.sort()
    return pairs
