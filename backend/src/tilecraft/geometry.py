"""Planar geometry helpers: bounding boxes, areas and Douglas-Peucker simplification.

Coordinates are ``(x, y)`` float pairs in normalized world space. A line is a
list of points; a ring is a list of points that is closed implicitly (the last
point is never repeated). Bounding boxes are ``(minx, miny, maxx, maxy)``
tuples, the same representation used by :mod:`tilecraft.quadtree`.
"""

from __future__ import annotations

import math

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
