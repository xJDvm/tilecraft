"""Tests for the planar geometry helpers."""

from __future__ import annotations

import math
from itertools import pairwise

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from tilecraft.geometry import (
    BBox,
    Point,
    bbox_intersects,
    bbox_of,
    ring_area,
    simplify,
    simplify_ring,
)

# Coordinates on a coarse grid create collinear runs, exact ties and repeated
# points, which are the cases Douglas-Peucker handles most delicately.
_grid = st.integers(min_value=-4, max_value=4).map(lambda v: v * 2.5)
_coord = st.one_of(_grid, st.floats(min_value=-10.0, max_value=10.0, allow_nan=False))
_point = st.tuples(_coord, _coord)
_polyline = st.lists(_point, min_size=0, max_size=40)
_tolerance = st.one_of(
    st.sampled_from([0.0, -1.0, 0.5, 1.0, 2.5]),
    st.floats(min_value=0.0, max_value=5.0, allow_nan=False),
)

# Slack for floating point error in the distance computed by the test oracle.
_EPS = 1e-9


def _segment_distance(p: Point, a: Point, b: Point) -> float:
    """Distance from ``p`` to the closed segment ``a``-``b``, computed independently."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    length_sq = dx * dx + dy * dy
    if length_sq == 0.0:
        return math.dist(p, a)
    t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length_sq))
    return math.dist(p, (a[0] + t * dx, a[1] + t * dy))


def _polyline_distance(p: Point, line: list[Point]) -> float:
    """Distance from ``p`` to the nearest segment of ``line``."""
    if len(line) == 1:
        return math.dist(p, line[0])
    return min(_segment_distance(p, a, b) for a, b in pairwise(line))


def _is_subsequence(sub: list[Point], seq: list[Point]) -> bool:
    """Return True if ``sub`` can be obtained from ``seq`` by deleting elements."""
    it = iter(seq)
    return all(any(item == candidate for candidate in it) for item in sub)


def test_collinear_points_reduce_to_endpoints() -> None:
    line = [(float(i), 2.0 * i + 1.0) for i in range(20)]
    assert simplify(line, 1e-6) == [line[0], line[-1]]


def test_zero_tolerance_returns_copy() -> None:
    line = [(0.0, 0.0), (1.0, 3.0), (2.0, 0.0), (3.0, 3.0)]
    result = simplify(line, 0.0)
    assert result == line
    assert result is not line


def test_negative_tolerance_returns_copy() -> None:
    line = [(0.0, 0.0), (1.0, 3.0), (2.0, 0.0)]
    assert simplify(line, -1.0) == line


def test_short_inputs_are_returned_unchanged() -> None:
    assert simplify([], 1.0) == []
    assert simplify([(1.0, 1.0)], 1.0) == [(1.0, 1.0)]
    assert simplify([(0.0, 0.0), (5.0, 5.0)], 1.0) == [(0.0, 0.0), (5.0, 5.0)]


def test_distance_is_to_segment_not_infinite_line() -> None:
    # (10, 0.1) is 0.1 from the infinite line through (0, 0) and (1, 0) but
    # about 9 from that segment, so with tolerance 1 it must be kept.
    line = [(0.0, 0.0), (10.0, 0.1), (1.0, 0.0)]
    assert simplify(line, 1.0) == line
    # (5, 0.5) is 0.5 from the segment (0, 0)-(10, 0), so tolerance 1 drops it.
    assert simplify([(0.0, 0.0), (5.0, 0.5), (10.0, 0.0)], 1.0) == [(0.0, 0.0), (10.0, 0.0)]


def test_spike_is_kept_when_above_tolerance() -> None:
    line = [(0.0, 0.0), (5.0, 1.0), (10.0, 0.0)]
    assert simplify(line, 0.5) == line
    assert simplify(line, 1.0) == [(0.0, 0.0), (10.0, 0.0)]


def test_repeated_endpoints_do_not_divide_by_zero() -> None:
    loop = [(0.0, 0.0), (4.0, 0.0), (4.0, 4.0), (0.0, 0.0)]
    result = simplify(loop, 0.1)
    assert result[0] == loop[0]
    assert result[-1] == loop[-1]


@settings(max_examples=200, deadline=None)
@given(_polyline, _tolerance)
def test_g3_subsequence_with_endpoints_and_bounded_deviation(
    points: list[Point], tolerance: float
) -> None:
    result = simplify(points, tolerance)
    assert _is_subsequence(result, points)
    if points:
        assert result[0] == points[0]
        assert result[-1] == points[-1]
    if tolerance <= 0.0:
        assert result == points
        return
    for p in points:
        if p in result:
            continue
        assert _polyline_distance(p, result) <= tolerance + _EPS


@settings(max_examples=200, deadline=None)
@given(_polyline, _tolerance)
def test_g4_idempotent(points: list[Point], tolerance: float) -> None:
    once = simplify(points, tolerance)
    assert simplify(once, tolerance) == once


def test_bbox_of_points() -> None:
    assert bbox_of([(1.0, -2.0), (-3.0, 4.0), (0.5, 0.0)]) == (-3.0, -2.0, 1.0, 4.0)
    assert bbox_of([(2.0, 2.0)]) == (2.0, 2.0, 2.0, 2.0)


def test_bbox_of_empty_raises() -> None:
    with pytest.raises(ValueError):
        bbox_of([])


def test_bbox_intersects_is_closed() -> None:
    a: BBox = (0.0, 0.0, 1.0, 1.0)
    assert bbox_intersects(a, (1.0, 0.0, 2.0, 1.0))  # shared edge
    assert bbox_intersects(a, (1.0, 1.0, 2.0, 2.0))  # shared corner
    assert bbox_intersects(a, (0.25, 0.25, 0.75, 0.75))  # contained
    assert not bbox_intersects(a, (1.0 + 1e-9, 0.0, 2.0, 1.0))
    assert not bbox_intersects(a, (0.0, 2.0, 1.0, 3.0))


_box = st.tuples(_coord, _coord, _coord, _coord).map(
    lambda v: (min(v[0], v[2]), min(v[1], v[3]), max(v[0], v[2]), max(v[1], v[3]))
)


@settings(max_examples=200, deadline=None)
@given(_box, _box)
def test_bbox_intersects_is_symmetric(a: BBox, b: BBox) -> None:
    assert bbox_intersects(a, b) == bbox_intersects(b, a)


def test_ring_area_sign_follows_orientation() -> None:
    square = [(0.0, 0.0), (2.0, 0.0), (2.0, 2.0), (0.0, 2.0)]
    assert ring_area(square) == pytest.approx(4.0)
    assert ring_area(list(reversed(square))) == pytest.approx(-4.0)


def test_ring_area_degenerate_is_zero() -> None:
    assert ring_area([]) == 0.0
    assert ring_area([(1.0, 1.0)]) == 0.0
    assert ring_area([(0.0, 0.0), (1.0, 1.0), (2.0, 2.0)]) == pytest.approx(0.0)


def test_simplify_ring_removes_near_collinear_vertex() -> None:
    ring = [(0.0, 0.0), (5.0, 0.01), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
    result = simplify_ring(ring, 0.1)
    assert (5.0, 0.01) not in result
    assert len(result) == 4
    assert ring_area(result) == pytest.approx(100.0)


def test_simplify_ring_zero_tolerance_keeps_all_vertices() -> None:
    ring = [(0.0, 0.0), (4.0, 0.0), (4.0, 4.0), (0.0, 4.0)]
    assert sorted(simplify_ring(ring, 0.0)) == sorted(ring)


def test_simplify_ring_fewer_than_three_points_is_dropped() -> None:
    assert simplify_ring([], 1.0) == []
    assert simplify_ring([(0.0, 0.0)], 1.0) == []
    assert simplify_ring([(0.0, 0.0), (1.0, 1.0)], 1.0) == []


def test_simplify_ring_without_extent_is_dropped() -> None:
    assert simplify_ring([(1.0, 1.0), (1.0, 1.0), (1.0, 1.0)], 1.0) == []


def test_simplify_ring_collapses_to_empty_when_flat() -> None:
    # A sliver of zero area collapses to two vertices once the middle is removed.
    ring = [(0.0, 0.0), (5.0, 0.0), (10.0, 0.0)]
    assert simplify_ring(ring, 1.0) == []


@settings(max_examples=200, deadline=None)
@given(st.lists(_point, min_size=0, max_size=40), _tolerance)
def test_simplify_ring_output_is_subset_of_input(points: list[Point], tolerance: float) -> None:
    result = simplify_ring(points, tolerance)
    assert len(result) != 1 and len(result) != 2
    assert all(p in points for p in result)
