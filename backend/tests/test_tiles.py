import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from tilecraft.tiles import MAX_ZOOM, TileId, tile_bounds, tile_for_unit, tiles_for_bbox

zooms = st.integers(min_value=0, max_value=MAX_ZOOM)
# A world-sized bbox at zoom 14 covers 2**28 tiles, so bbox properties use lower zooms.
bbox_zooms = st.integers(min_value=0, max_value=6)
units = st.floats(min_value=0.0, max_value=1.0)


@st.composite
def bboxes(draw: st.DrawFn) -> tuple[float, float, float, float]:
    u0, u1 = sorted((draw(units), draw(units)))
    v0, v1 = sorted((draw(units), draw(units)))
    return u0, v0, u1, v1


def test_zoom_zero_has_single_tile() -> None:
    assert tiles_for_bbox((0.0, 0.0, 1.0, 1.0), 0) == [TileId(0, 0, 0)]
    assert tile_bounds(TileId(0, 0, 0)) == (0.0, 0.0, 1.0, 1.0)


def test_tile_for_unit_center_and_far_corner() -> None:
    assert tile_for_unit(0.5, 0.5, 1) == TileId(1, 1, 1)
    assert tile_for_unit(0.0, 0.0, 3) == TileId(3, 0, 0)
    assert tile_for_unit(1.0, 1.0, 3) == TileId(3, 7, 7)


def test_tile_bounds_of_known_tile() -> None:
    assert tile_bounds(TileId(2, 1, 3)) == (0.25, 0.75, 0.5, 1.0)


@pytest.mark.parametrize(
    ("z", "x", "y"),
    [
        (1, 2, 0),
        (1, 0, 2),
        (1, -1, 0),
        (0, 1, 0),
        (-1, 0, 0),
        (MAX_ZOOM + 1, 0, 0),
    ],
)
def test_invalid_tile_id_raises(z: int, x: int, y: int) -> None:
    with pytest.raises(ValueError):
        TileId(z, x, y)


def test_tile_id_is_frozen() -> None:
    tile = TileId(1, 0, 1)
    with pytest.raises(AttributeError):
        tile.x = 1  # type: ignore[misc]


@pytest.mark.parametrize(
    ("u", "v", "z"),
    [
        (-0.1, 0.5, 1),
        (0.5, 1.1, 1),
        (float("nan"), 0.5, 1),
        (0.5, 0.5, -1),
        (0.5, 0.5, MAX_ZOOM + 1),
    ],
)
def test_tile_for_unit_rejects_invalid_input(u: float, v: float, z: int) -> None:
    with pytest.raises(ValueError):
        tile_for_unit(u, v, z)


@pytest.mark.parametrize(
    "bbox",
    [
        (0.6, 0.0, 0.4, 1.0),
        (0.0, 0.6, 1.0, 0.4),
        (-0.1, 0.0, 1.0, 1.0),
        (0.0, 0.0, 1.0, 1.1),
        (0.0, 0.0, float("nan"), 1.0),
    ],
)
def test_tiles_for_bbox_rejects_invalid_bbox(bbox: tuple[float, float, float, float]) -> None:
    with pytest.raises(ValueError):
        tiles_for_bbox(bbox, 2)


def test_tiles_for_bbox_row_major_order() -> None:
    tiles = tiles_for_bbox((0.2, 0.2, 0.8, 0.6), 2)
    assert tiles == [
        TileId(2, 0, 0),
        TileId(2, 1, 0),
        TileId(2, 2, 0),
        TileId(2, 3, 0),
        TileId(2, 0, 1),
        TileId(2, 1, 1),
        TileId(2, 2, 1),
        TileId(2, 3, 1),
        TileId(2, 0, 2),
        TileId(2, 1, 2),
        TileId(2, 2, 2),
        TileId(2, 3, 2),
    ]


def test_tiles_for_point_bbox_is_single_tile() -> None:
    assert tiles_for_bbox((0.3, 0.3, 0.3, 0.3), 4) == [tile_for_unit(0.3, 0.3, 4)]


def test_tiles_for_bbox_at_max_zoom_includes_touching_tiles() -> None:
    edge = 1.0 / (1 << MAX_ZOOM)
    assert tiles_for_bbox((0.0, 0.0, edge, edge), MAX_ZOOM) == [
        TileId(MAX_ZOOM, 0, 0),
        TileId(MAX_ZOOM, 1, 0),
        TileId(MAX_ZOOM, 0, 1),
        TileId(MAX_ZOOM, 1, 1),
    ]


@settings(deadline=None)
@given(u=units, v=units, z=zooms)
def test_tile_for_unit_contains_point(u: float, v: float, z: int) -> None:
    u0, v0, u1, v1 = tile_bounds(tile_for_unit(u, v, z))
    assert u0 <= u <= u1
    assert v0 <= v <= v1


@settings(deadline=None)
@given(bbox=bboxes(), z=bbox_zooms)
def test_tiles_for_bbox_covers_corners(bbox: tuple[float, float, float, float], z: int) -> None:
    u0, v0, u1, v1 = bbox
    tiles = tiles_for_bbox(bbox, z)
    for u in (u0, u1):
        for v in (v0, v1):
            assert tile_for_unit(u, v, z) in tiles


@settings(deadline=None)
@given(bbox=bboxes(), z=bbox_zooms)
def test_tiles_for_bbox_is_unique_row_major_and_in_grid(
    bbox: tuple[float, float, float, float], z: int
) -> None:
    tiles = tiles_for_bbox(bbox, z)
    keys = [(t.y, t.x) for t in tiles]
    assert keys == sorted(set(keys))
    assert all(t.z == z for t in tiles)
    assert tiles
