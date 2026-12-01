"""Planar geometry helpers: bounding boxes, areas, simplification and rectangle clipping.

Coordinates are ``(x, y)`` float pairs in normalized world space. A line is a
list of points; a ring is a list of points that is closed implicitly (the last
point is never repeated). Bounding boxes are ``(minx, miny, maxx, maxy)``
tuples, the same representation used by :mod:`tilecraft.quadtree`.
"""

from __future__ import annotations

import math
from itertools import pairwise

Point = tuple[float, float]
"""A coordinate pair ``(x, y)``."""

Line = list[Point]
"""An open polyline."""

Ring = list[Point]
"""A closed ring; the closing edge from the last point to the first is implied."""

BBox = tuple[float, float, float, float]
"""A bounding box ``(minx, miny, maxx, maxy)``."""


def bbox_of(points: list[Point]) -> BBox:
    """Return the tight bounding box of ``points``.

    Raises:
        ValueError: if ``points`` is empty.
    """
    if not points:
        raise ValueError("cannot compute the bounding box of no points")
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return (min(xs), min(ys), max(xs), max(ys))


def bbox_intersects(a: BBox, b: BBox) -> bool:
    """Return True if the closed boxes ``a`` and ``b`` share at least one point.

    Boxes that merely touch along an edge or at a corner intersect.
    """
    return a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]


def ring_area(ring: Ring) -> float:
    """Return the signed shoelace area of ``ring``.

    Counter-clockwise rings (in a y-up frame) have positive area. Rings with
    fewer than three points have zero area.
    """
    total = 0.0
    count = len(ring)
    for i in range(count):
        x0, y0 = ring[i]
        x1, y1 = ring[(i + 1) % count]
        total += x0 * y1 - x1 * y0
    return total / 2.0


def _distance_to_segment(p: Point, a: Point, b: Point) -> float:
    """Return the distance from ``p`` to the closed segment ``a``-``b``."""
    dx = b[0] - a[0]
    dy = b[1] - a[1]
    length_sq = dx * dx + dy * dy
    if length_sq == 0.0:
        return math.hypot(p[0] - a[0], p[1] - a[1])
    t = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length_sq
    t = min(max(t, 0.0), 1.0)
    return math.hypot(p[0] - (a[0] + t * dx), p[1] - (a[1] + t * dy))


def simplify(points: list[Point], tolerance: float) -> Line:
    """Simplify a polyline with the Douglas-Peucker algorithm.

    The first and last points are always kept. A removed point lies within
    ``tolerance`` of the segment joining its kept neighbours, measured as the
    perpendicular distance to the segment (not to the infinite line). The
    recursion is replaced by an explicit stack of index ranges.

    Args:
        points: The polyline to simplify.
        tolerance: Maximum allowed deviation. A value ``<= 0`` returns a copy.

    Returns:
        A new list containing a subsequence of ``points``.
    """
    count = len(points)
    if tolerance <= 0.0 or count <= 2:
        return list(points)

    keep = [False] * count
    keep[0] = True
    keep[-1] = True
    stack = [(0, count - 1)]
    while stack:
        lo, hi = stack.pop()
        farthest = -1
        farthest_dist = tolerance
        for i in range(lo + 1, hi):
            dist = _distance_to_segment(points[i], points[lo], points[hi])
            if dist > farthest_dist:
                farthest = i
                farthest_dist = dist
        if farthest >= 0:
            keep[farthest] = True
            stack.append((lo, farthest))
            stack.append((farthest, hi))
    return [p for p, kept in zip(points, keep, strict=True) if kept]


def _farthest_from(points: Ring, origin: int) -> int:
    """Return the index of the point farthest from ``points[origin]``."""
    ox, oy = points[origin]
    best = origin
    best_sq = -1.0
    for i, (x, y) in enumerate(points):
        d_sq = (x - ox) * (x - ox) + (y - oy) * (y - oy)
        if d_sq > best_sq:
            best = i
            best_sq = d_sq
    return best


def simplify_ring(ring: Ring, tolerance: float) -> Ring:
    """Simplify a closed ring by splitting it at two far-apart vertices.

    The ring is cut at a pair of vertices that are far apart, each resulting
    open chain is simplified with :func:`simplify`, and the chains are joined
    again. The pair is found with two linear sweeps (farthest vertex from the
    first vertex, then farthest from that one) rather than an exhaustive
    search, so the cost stays linear in the ring length.

    Args:
        ring: The ring to simplify; its closing edge is implicit.
        tolerance: Maximum allowed deviation, as for :func:`simplify`.

    Returns:
        The simplified ring, or an empty list if fewer than three vertices
        remain or the ring has no extent.
    """
    if len(ring) < 3:
        return []
    first = _farthest_from(ring, 0)
    second = _farthest_from(ring, first)
    if ring[first] == ring[second]:
        return []
    lo, hi = min(first, second), max(first, second)

    chain_a = simplify(ring[lo : hi + 1], tolerance)
    chain_b = simplify(ring[hi:] + ring[: lo + 1], tolerance)
    result = chain_a[:-1] + chain_b[:-1]
    return result if len(result) >= 3 else []


def _check_rect(rect: BBox) -> None:
    """Raise ``ValueError`` unless ``rect`` is a well-formed bounding box."""
    if rect[0] > rect[2] or rect[1] > rect[3]:
        raise ValueError(f"malformed rectangle {rect!r}: minimum exceeds maximum")


def _clamp(p: Point, rect: BBox) -> Point:
    """Return ``p`` moved onto the nearest point of ``rect``."""
    return (min(max(p[0], rect[0]), rect[2]), min(max(p[1], rect[1]), rect[3]))


def _lerp(a: Point, b: Point, t: float) -> Point:
    """Return the point at parameter ``t`` on the segment ``a``-``b``."""
    return (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))


def _clip_segment(a: Point, b: Point, rect: BBox) -> tuple[Point, Point] | None:
    """Clip the segment ``a``-``b`` to ``rect`` with the Liang-Barsky algorithm.

    Returns the clipped endpoints, or ``None`` if the segment misses the
    rectangle. Endpoints that were not moved are returned exactly, so that
    consecutive inside segments share their joining vertex bit-for-bit.
    """
    dx = b[0] - a[0]
    dy = b[1] - a[1]
    t0 = 0.0
    t1 = 1.0
    # Each boundary contributes the inequality p * t <= q: left, right, bottom, top.
    boundaries = (
        (-dx, a[0] - rect[0]),
        (dx, rect[2] - a[0]),
        (-dy, a[1] - rect[1]),
        (dy, rect[3] - a[1]),
    )
    for p, q in boundaries:
        if p == 0.0:
            if q < 0.0:
                return None
            continue
        r = q / p
        if p < 0.0:
            t0 = max(t0, r)
        else:
            t1 = min(t1, r)
        if t0 > t1:
            return None
    start = a if t0 == 0.0 else _clamp(_lerp(a, b, t0), rect)
    end = b if t1 == 1.0 else _clamp(_lerp(a, b, t1), rect)
    return start, end


def _flush(part: Line, parts: list[Line]) -> None:
    """Append ``part`` to ``parts`` unless it is empty or a single repeated point."""
    if any(p != part[0] for p in part):
        parts.append(part)


def clip_line(points: list[Point], rect: BBox) -> list[Line]:
    """Clip a polyline to a rectangle.

    Each segment is clipped with Liang-Barsky; runs of consecutive inside
    segments are merged into parts. A line that leaves and re-enters the
    rectangle therefore yields several parts. Parts that collapse to a single
    point (a contact at a corner) are dropped.

    Args:
        points: The polyline to clip.
        rect: The clipping rectangle ``(minx, miny, maxx, maxy)``.

    Returns:
        The inside parts, in input order. Every output point lies in ``rect``.

    Raises:
        ValueError: if ``rect`` has its minimum above its maximum.
    """
    _check_rect(rect)
    parts: list[Line] = []
    current: Line = []
    for a, b in pairwise(points):
        segment = _clip_segment(a, b, rect)
        if segment is None:
            _flush(current, parts)
            current = []
            continue
        start, end = segment
        if not current or current[-1] != start:
            _flush(current, parts)
            current = [start]
        current.append(end)
    _flush(current, parts)
    return parts


def _edge_crossing(p: Point, q: Point, axis: int, bound: float, rect: BBox) -> Point:
    """Return where segment ``p``-``q`` crosses the line ``coordinate[axis] == bound``.

    ``p`` and ``q`` must lie on opposite sides of that line, so the parameter
    is well defined. The crossing is snapped onto the line and into ``rect``.
    """
    t = (bound - p[axis]) / (q[axis] - p[axis])
    x, y = _lerp(p, q, t)
    crossing = (bound, y) if axis == 0 else (x, bound)
    return _clamp(crossing, rect)


def _clip_half_plane(ring: Ring, axis: int, bound: float, keep_above: bool, rect: BBox) -> Ring:
    """Run one Sutherland-Hodgman pass against ``coordinate[axis]`` versus ``bound``.

    Keeps the vertices with ``coordinate[axis] >= bound`` when ``keep_above``
    is true, and those with ``<= bound`` otherwise.
    """

    def inside(p: Point) -> bool:
        return p[axis] >= bound if keep_above else p[axis] <= bound

    out: Ring = []
    for i, cur in enumerate(ring):
        prev = ring[i - 1]
        if inside(cur):
            if not inside(prev):
                out.append(_edge_crossing(prev, cur, axis, bound, rect))
            out.append(cur)
        elif inside(prev):
            out.append(_edge_crossing(prev, cur, axis, bound, rect))
    return out


def _clip_ring(ring: Ring, rect: BBox) -> Ring:
    """Clip a closed ring to ``rect`` with Sutherland-Hodgman, one edge at a time."""
    minx, miny, maxx, maxy = rect
    edges = ((0, minx, True), (0, maxx, False), (1, miny, True), (1, maxy, False))
    for axis, bound, keep_above in edges:
        ring = _clip_half_plane(ring, axis, bound, keep_above, rect)
        if not ring:
            break
    return ring


def clip_polygon(rings: list[Ring], rect: BBox) -> list[Ring]:
    """Clip a polygon, given as an exterior ring and holes, to a rectangle.

    Each ring is clipped independently with Sutherland-Hodgman. The output
    may contain degenerate edges along the rectangle boundary.

    Args:
        rings: The exterior ring followed by zero or more holes.
        rect: The clipping rectangle ``(minx, miny, maxx, maxy)``.

    Returns:
        The clipped rings, exterior first. The polygon is dropped (an empty
        list is returned) when the exterior is empty or vanishes; holes that
        vanish are dropped.

    Raises:
        ValueError: if ``rect`` has its minimum above its maximum.
    """
    _check_rect(rect)
    if not rings or not rings[0]:
        return []
    exterior = _clip_ring(rings[0], rect)
    if not exterior:
        return []
    result = [exterior]
    for hole in rings[1:]:
        clipped = _clip_ring(hole, rect)
        if clipped:
            result.append(clipped)
    return result
