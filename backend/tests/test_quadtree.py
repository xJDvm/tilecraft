"""Tests for the bounding-box quadtree."""

from __future__ import annotations

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from tilecraft.quadtree import BBox, QuadTree

WORLD: BBox = (0.0, 0.0, 100.0, 100.0)

# Coordinates on a coarse grid hit quadrant midlines (50.0) and shared edges,
# which exercises the closed-intersection and boundary-placement rules.
_grid = st.integers(min_value=0, max_value=8).map(lambda v: v * 12.5)
_coord = st.one_of(_grid, st.floats(min_value=0.0, max_value=100.0, allow_nan=False))


@st.composite
def boxes(draw: st.DrawFn) -> BBox:
    """Draw a well-formed box inside ``WORLD``."""
    x0, x1 = sorted((draw(_coord), draw(_coord)))
    y0, y1 = sorted((draw(_coord), draw(_coord)))
    return (x0, y0, x1, y1)


def _brute_force(items: list[tuple[BBox, int]], rect: BBox) -> list[int]:
    """Reference implementation of closed-box intersection, scanning linearly."""
    return [
        item
        for (minx, miny, maxx, maxy), item in items
        if minx <= rect[2] and rect[0] <= maxx and miny <= rect[3] and rect[1] <= maxy
    ]


def test_empty_tree() -> None:
    tree: QuadTree[str] = QuadTree(WORLD)
    assert len(tree) == 0
    assert tree.query(WORLD) == []
    assert tree.query((10.0, 10.0, 20.0, 20.0)) == []


def test_len_counts_inserted_items() -> None:
    tree: QuadTree[int] = QuadTree(WORLD, max_items=2)
    for i in range(7):
        tree.insert((float(i), 0.0, float(i) + 1.0, 1.0), i)
    assert len(tree) == 7


def test_box_spanning_quadrants_is_found_from_each_quadrant() -> None:
    tree: QuadTree[str] = QuadTree(WORLD, max_items=2)
    # Fill the four quadrants so the root splits before the spanning box arrives.
    for x, y in [(10, 10), (10, 90), (90, 10), (90, 90), (20, 20)]:
        tree.insert((x, y, x, y), f"point-{x}-{y}")
    tree.insert((40.0, 40.0, 60.0, 60.0), "spanning")

    assert "spanning" in tree.query((45.0, 45.0, 46.0, 46.0))
    assert "spanning" in tree.query((0.0, 0.0, 41.0, 41.0))
    assert "spanning" in tree.query((59.0, 0.0, 100.0, 41.0))
    assert "spanning" in tree.query((0.0, 59.0, 41.0, 100.0))
    assert "spanning" in tree.query((59.0, 59.0, 100.0, 100.0))
    assert "spanning" not in tree.query((0.0, 0.0, 39.0, 39.0))


def test_touching_edges_intersect() -> None:
    tree: QuadTree[str] = QuadTree(WORLD)
    tree.insert((10.0, 10.0, 20.0, 20.0), "box")
    assert tree.query((20.0, 20.0, 30.0, 30.0)) == ["box"]
    assert tree.query((20.1, 20.0, 30.0, 30.0)) == []


def test_query_returns_unique_items_in_insertion_order() -> None:
    tree: QuadTree[int] = QuadTree(WORLD, max_items=1)
    order = [90, 10, 50, 30, 70, 20, 80]
    for i, x in enumerate(order):
        tree.insert((float(x), 0.0, float(x) + 5.0, 100.0), i)
    assert tree.query(WORLD) == list(range(len(order)))


def test_identical_points_stop_at_max_depth() -> None:
    tree: QuadTree[int] = QuadTree(WORLD, max_items=2, max_depth=4)
    for i in range(500):
        tree.insert((50.0, 50.0, 50.0, 50.0), i)
    assert len(tree) == 500
    assert tree.query((49.0, 49.0, 51.0, 51.0)) == list(range(500))
    assert tree.query((0.0, 0.0, 10.0, 10.0)) == []


def test_identical_points_with_default_limits() -> None:
    tree: QuadTree[int] = QuadTree(WORLD)
    for i in range(1000):
        tree.insert((12.5, 87.5, 12.5, 87.5), i)
    assert tree.query((12.5, 87.5, 12.5, 87.5)) == list(range(1000))


def test_max_depth_zero_never_splits() -> None:
    tree: QuadTree[int] = QuadTree(WORLD, max_items=1, max_depth=0)
    for i in range(50):
        tree.insert((float(i), float(i), float(i) + 1.0, float(i) + 1.0), i)
    assert tree.query((0.0, 0.0, 100.0, 100.0)) == list(range(50))


def test_insert_outside_bounds_raises() -> None:
    tree: QuadTree[int] = QuadTree(WORLD)
    for bad in [
        (-1.0, 0.0, 5.0, 5.0),
        (0.0, -1.0, 5.0, 5.0),
        (50.0, 50.0, 101.0, 60.0),
        (50.0, 50.0, 60.0, 101.0),
    ]:
        with pytest.raises(ValueError):
            tree.insert(bad, 0)
    assert len(tree) == 0


@pytest.mark.parametrize(
    "bad",
    [
        (10.0, 0.0, 5.0, 5.0),
        (0.0, 10.0, 5.0, 5.0),
        (float("nan"), 0.0, 5.0, 5.0),
        (0.0, 0.0, float("nan"), 5.0),
    ],
)
def test_malformed_boxes_raise(bad: BBox) -> None:
    tree: QuadTree[int] = QuadTree(WORLD)
    with pytest.raises(ValueError):
        tree.insert(bad, 0)
    with pytest.raises(ValueError):
        tree.query(bad)


def test_malformed_bounds_and_limits_raise() -> None:
    with pytest.raises(ValueError):
        QuadTree[int]((10.0, 0.0, 0.0, 5.0))
    with pytest.raises(ValueError):
        QuadTree[int](WORLD, max_items=0)
    with pytest.raises(ValueError):
        QuadTree[int](WORLD, max_depth=-1)


@settings(deadline=None, max_examples=300)
@given(
    entries=st.lists(boxes(), max_size=60),
    rect=boxes(),
    max_items=st.integers(min_value=1, max_value=4),
    max_depth=st.integers(min_value=0, max_value=6),
)
def test_query_matches_brute_force(
    entries: list[BBox],
    rect: BBox,
    max_items: int,
    max_depth: int,
) -> None:
    """Property Q1: query equals a linear scan, with no duplicates, in insertion order."""
    tree: QuadTree[int] = QuadTree(WORLD, max_items=max_items, max_depth=max_depth)
    indexed = list(enumerate(entries))
    for i, box in indexed:
        tree.insert(box, i)

    expected = _brute_force([(box, i) for i, box in indexed], rect)
    result = tree.query(rect)
    assert result == expected
    assert len(result) == len(set(result))
    assert len(tree) == len(entries)
