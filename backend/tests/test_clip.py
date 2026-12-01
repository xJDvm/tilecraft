"""Tests for clipping lines and polygons to rectangles."""

from __future__ import annotations

from itertools import pairwise

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st

from tilecraft.geometry import BBox, Point, Ring, clip_line, clip_polygon, ring_area

# Slack for floating point error when checking that output lies in the rectangle.
_EPS = 1e-9

# Grid values create exact ties with the rectangle edges, which are the cases
# where clipping most often produces degenerate output.
_grid = st.integers(min_value=-4, max_value=4).map(lambda v: v * 2.5)
_coord = st.one_of(_grid, st.floats(min_value=-10.0, max_value=10.0, allow_nan=False))
_point = st.tuples(_coord, _coord)
_rect = st.tuples(_coord, _coord, _coord, _coord).map(
    lambda v: (min(v[0], v[2]), min(v[1], v[3]), max(v[0], v[2]), max(v[1], v[3]))
)


def _clamp(p: Point, rect: BBox) -> Point:
    """Move ``p`` into ``rect`` independently of the code under test."""
    return (min(max(p[0], rect[0]), rect[2]), min(max(p[1], rect[1]), rect[3]))


def _inside(p: Point, rect: BBox) -> bool:
    """Return True if ``p`` lies in ``rect`` up to the floating point slack."""
    return rect[0] - _EPS <= p[0] <= rect[2] + _EPS and rect[1] - _EPS <= p[1] <= rect[3] + _EPS


def test_line_entering_and_leaving_twice_gives_two_parts() -> None:
    rect: BBox = (0.0, 0.0, 10.0, 10.0)
    line = [(-5.0, 5.0), (15.0, 5.0), (15.0, 8.0), (-5.0, 8.0)]
    assert clip_line(line, rect) == [[(0.0, 5.0), (10.0, 5.0)], [(10.0, 8.0), (0.0, 8.0)]]


def test_line_crossing_rect_is_cut_at_boundary() -> None:
    rect: BBox = (0.0, 0.0, 10.0, 10.0)
    assert clip_line([(-5.0, 5.0), (15.0, 5.0)], rect) == [[(0.0, 5.0), (10.0, 5.0)]]


def test_inside_vertices_are_kept_and_outside_ones_removed() -> None:
    rect: BBox = (0.0, 0.0, 10.0, 10.0)
    line = [(-2.0, 2.0), (2.0, 2.0), (4.0, 6.0), (20.0, 6.0), (20.0, 20.0)]
    assert clip_line(line, rect) == [[(0.0, 2.0), (2.0, 2.0), (4.0, 6.0), (10.0, 6.0)]]


def test_line_fully_inside_is_unchanged() -> None:
    rect: BBox = (0.0, 0.0, 10.0, 10.0)
    line = [(1.0, 1.0), (5.0, 2.0), (9.0, 9.0)]
    assert clip_line(line, rect) == [line]


def test_line_fully_outside_yields_nothing() -> None:
    rect: BBox = (0.0, 0.0, 10.0, 10.0)
    assert clip_line([(-5.0, -5.0), (-1.0, 20.0), (-3.0, 30.0)], rect) == []


def test_line_touching_corner_only_is_dropped() -> None:
    rect: BBox = (0.0, 0.0, 10.0, 10.0)
    assert clip_line([(-1.0, 1.0), (1.0, -1.0)], rect) == []


def test_short_lines_yield_nothing() -> None:
    rect: BBox = (0.0, 0.0, 10.0, 10.0)
    assert clip_line([], rect) == []
    assert clip_line([(5.0, 5.0)], rect) == []


def test_line_crossing_zero_width_rect_collapses_to_nothing() -> None:
    rect: BBox = (3.0, 0.0, 3.0, 10.0)
    assert clip_line([(0.0, 5.0), (6.0, 5.0)], rect) == []


def test_malformed_rect_raises() -> None:
    with pytest.raises(ValueError):
        clip_line([(0.0, 0.0), (1.0, 1.0)], (2.0, 0.0, 1.0, 1.0))
    with pytest.raises(ValueError):
        clip_polygon([[(0.0, 0.0), (1.0, 0.0), (1.0, 1.0)]], (0.0, 2.0, 1.0, 1.0))


def test_polygon_with_hole_cut_in_half() -> None:
    rect: BBox = (0.0, 0.0, 5.0, 10.0)
    exterior: Ring = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
    hole: Ring = [(2.0, 2.0), (8.0, 2.0), (8.0, 8.0), (2.0, 8.0)]
    result = clip_polygon([exterior, hole], rect)
    assert len(result) == 2
    assert abs(ring_area(result[0])) == pytest.approx(50.0)
    assert abs(ring_area(result[1])) == pytest.approx(18.0)
    assert all(_inside(p, rect) for ring in result for p in ring)


def test_polygon_containing_rect_becomes_rect() -> None:
    rect: BBox = (0.0, 0.0, 1.0, 1.0)
    exterior: Ring = [(-10.0, -10.0), (10.0, -10.0), (10.0, 10.0), (-10.0, 10.0)]
    result = clip_polygon([exterior], rect)
    assert len(result) == 1
    assert sorted(result[0]) == [(0.0, 0.0), (0.0, 1.0), (1.0, 0.0), (1.0, 1.0)]


def test_polygon_fully_outside_yields_nothing() -> None:
    rect: BBox = (0.0, 0.0, 10.0, 10.0)
    exterior: Ring = [(20.0, 20.0), (30.0, 20.0), (30.0, 30.0)]
    assert clip_polygon([exterior], rect) == []


def test_empty_exterior_yields_nothing() -> None:
    rect: BBox = (0.0, 0.0, 10.0, 10.0)
    hole: Ring = [(1.0, 1.0), (2.0, 1.0), (2.0, 2.0)]
    assert clip_polygon([], rect) == []
    assert clip_polygon([[], hole], rect) == []


def test_vanishing_hole_is_dropped() -> None:
    rect: BBox = (0.0, 0.0, 10.0, 10.0)
    exterior: Ring = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
    far_hole: Ring = [(20.0, 20.0), (21.0, 20.0), (21.0, 21.0)]
    empty_hole: Ring = []
    assert clip_polygon([exterior, far_hole, empty_hole], rect) == [exterior]


@settings(max_examples=300, deadline=None)
@given(st.lists(_point, max_size=30), _rect)
def test_g1_clipped_line_points_lie_in_rect(points: list[Point], rect: BBox) -> None:
    for part in clip_line(points, rect):
        assert len(part) >= 2
        assert all(_inside(p, rect) for p in part)


@settings(max_examples=300, deadline=None)
@given(_rect, st.lists(_point, min_size=2, max_size=30))
def test_g2_line_inside_rect_is_unchanged(rect: BBox, points: list[Point]) -> None:
    inside = [_clamp(p, rect) for p in points]
    # A line made only of one repeated point is not geometry, so it is dropped.
    assume(any(p != inside[0] for p in inside))
    assert clip_line(inside, rect) == [inside]


@settings(max_examples=300, deadline=None)
@given(st.lists(st.lists(_point, max_size=12), min_size=1, max_size=4), _rect)
def test_g1_clipped_polygon_points_lie_in_rect(rings: list[Ring], rect: BBox) -> None:
    for ring in clip_polygon(rings, rect):
        assert all(_inside(p, rect) for p in ring)


@settings(max_examples=300, deadline=None)
@given(st.lists(st.lists(_point, min_size=1, max_size=12), min_size=1, max_size=4), _rect)
def test_g2_polygon_inside_rect_is_unchanged(rings: list[Ring], rect: BBox) -> None:
    inside = [[_clamp(p, rect) for p in ring] for ring in rings]
    assert clip_polygon(inside, rect) == inside


@settings(max_examples=300, deadline=None)
@given(st.lists(_point, min_size=2, max_size=30), _rect)
def test_clipped_line_parts_never_exceed_input_segments(points: list[Point], rect: BBox) -> None:
    # Each part is built from at least one input segment, and no segment
    # contributes to two parts, so the part count is bounded by the segment count.
    assert len(clip_line(points, rect)) <= len(list(pairwise(points)))
