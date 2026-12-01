"""Tests for tile rendering: selection, clipping, simplification, budgets and encoding."""

from __future__ import annotations

import json
import math
import struct
from dataclasses import dataclass
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from tilecraft.geojson import Dataset, load_geojson
from tilecraft.pbf import PbfReader
from tilecraft.tiler import Tiler, TileResult
from tilecraft.tiles import TileId

EXTENT = 4096
BUFFER = 64
POLYGON_TYPE = 3
POINT_TYPE = 1
LINE_TYPE = 2

# ---------------------------------------------------------------------------
# Minimal MVT decoder, local to these tests.
# ---------------------------------------------------------------------------

Value = str | int | float | bool


@dataclass(frozen=True)
class _Decoded:
    """One decoded feature: its id, geometry type, paths and properties."""

    id: int | None
    geometry_type: int
    paths: list[list[tuple[int, int]]]
    props: dict[str, Value]


@dataclass(frozen=True)
class _Layer:
    """One decoded layer."""

    name: str
    extent: int
    features: list[_Decoded]


def _unzigzag(n: int) -> int:
    return (n >> 1) ^ -(n & 1)


def _decode_geometry(commands: list[int]) -> list[list[tuple[int, int]]]:
    """Walk a command stream with its persistent cursor and return the paths."""
    paths: list[list[tuple[int, int]]] = []
    x = y = 0
    pos = 0
    while pos < len(commands):
        command_id, count = commands[pos] & 0x7, commands[pos] >> 3
        pos += 1
        if command_id == 7:
            continue
        for _ in range(count):
            x += _unzigzag(commands[pos])
            y += _unzigzag(commands[pos + 1])
            pos += 2
            if command_id == 1 or not paths:
                paths.append([])
            paths[-1].append((x, y))
    return paths


def _decode_value(data: bytes) -> Value:
    number, _wire, raw = next(iter(PbfReader(data)))
    if number == 1 and isinstance(raw, bytes):
        return raw.decode("utf-8")
    if number == 3 and isinstance(raw, bytes):
        return float(struct.unpack("<d", raw)[0])
    if number == 5 and isinstance(raw, int):
        return raw
    if number == 6 and isinstance(raw, int):
        return _unzigzag(raw)
    if number == 7 and isinstance(raw, int):
        return bool(raw)
    raise AssertionError(f"unexpected value field {number}")


def _decode_feature(data: bytes, keys: list[str], values: list[Value]) -> _Decoded:
    feature_id: int | None = None
    geometry_type = 0
    tags: list[int] = []
    commands: list[int] = []
    for number, _wire, raw in PbfReader(data):
        if number == 1 and isinstance(raw, int):
            feature_id = raw
        elif number == 2 and isinstance(raw, bytes):
            tags = PbfReader.read_packed_uint32(raw)
        elif number == 3 and isinstance(raw, int):
            geometry_type = raw
        elif number == 4 and isinstance(raw, bytes):
            commands = PbfReader.read_packed_uint32(raw)
    props = {keys[tags[i]]: values[tags[i + 1]] for i in range(0, len(tags), 2)}
    return _Decoded(feature_id, geometry_type, _decode_geometry(commands), props)


def _decode_layer(data: bytes) -> _Layer:
    name = ""
    extent = 0
    keys: list[str] = []
    values: list[Value] = []
    blobs: list[bytes] = []
    for number, _wire, raw in PbfReader(data):
        if number == 1 and isinstance(raw, bytes):
            name = raw.decode("utf-8")
        elif number == 2 and isinstance(raw, bytes):
            blobs.append(raw)
        elif number == 3 and isinstance(raw, bytes):
            keys.append(raw.decode("utf-8"))
        elif number == 4 and isinstance(raw, bytes):
            values.append(_decode_value(raw))
        elif number == 5 and isinstance(raw, int):
            extent = raw
    features = [_decode_feature(blob, keys, values) for blob in blobs]
    return _Layer(name, extent, features)


def _decode_single_layer(data: bytes) -> _Layer:
    """Decode a tile that must hold exactly one layer."""
    layers = [raw for number, _wire, raw in PbfReader(data) if number == 3]
    assert len(layers) == 1
    layer_bytes = layers[0]
    assert isinstance(layer_bytes, bytes)
    return _decode_layer(layer_bytes)


def _all_points(layer: _Layer) -> list[tuple[int, int]]:
    return [point for feature in layer.features for path in feature.paths for point in path]


# ---------------------------------------------------------------------------
# Dataset helpers.
# ---------------------------------------------------------------------------


def _dataset(features: list[dict[str, Any]]) -> Dataset:
    document = {"type": "FeatureCollection", "features": features}
    return load_geojson(json.dumps(document).encode())


def _feature(
    geometry_type: str,
    coordinates: object,
    properties: dict[str, Value] | None = None,
) -> dict[str, Any]:
    return {
        "type": "Feature",
        "geometry": {"type": geometry_type, "coordinates": coordinates},
        "properties": properties,
    }


def _square(west: float, south: float, east: float, north: float) -> list[list[float]]:
    """Return a closed counter-clockwise ring around a lon/lat rectangle."""
    return [[west, south], [east, south], [east, north], [west, north], [west, south]]


def _render(dataset: Dataset, z: int, x: int, y: int, **options: Any) -> TileResult:
    return Tiler(dataset, **options).render(TileId(z, x, y))


# A polygon centred on the origin, so it crosses all four tiles at zoom 1.
CROSSING = _dataset([_feature("Polygon", [_square(-10, -10, 10, 10)], {"name": "island"})])


# ---------------------------------------------------------------------------
# Behaviour.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("x", "y"), [(0, 0), (1, 0), (0, 1), (1, 1)])
def test_polygon_crossing_four_tiles_appears_in_each(x: int, y: int) -> None:
    result = _render(CROSSING, 1, x, y)
    layer = _decode_single_layer(result.data)
    assert result.stats.features_out == 1
    assert [f.geometry_type for f in layer.features] == [POLYGON_TYPE]
    assert layer.features[0].props == {"name": "island"}


def test_polygon_is_clipped_to_the_buffer_on_the_inner_edges() -> None:
    # Tile (1, 0, 0) is the north-west quarter: its inner edges are at u = v = 0.5.
    points = _all_points(_decode_single_layer(_render(CROSSING, 1, 0, 0).data))
    assert max(p[0] for p in points) == EXTENT + BUFFER
    assert max(p[1] for p in points) == EXTENT + BUFFER
    assert all(-BUFFER <= px <= EXTENT + BUFFER for px, _ in points)
    assert all(-BUFFER <= py <= EXTENT + BUFFER for _, py in points)


def test_polygon_is_clipped_to_the_buffer_on_the_opposite_corner() -> None:
    points = _all_points(_decode_single_layer(_render(CROSSING, 1, 1, 1).data))
    assert min(p[0] for p in points) == -BUFFER
    assert min(p[1] for p in points) == -BUFFER


def test_empty_tile_renders_zero_length_body() -> None:
    result = _render(CROSSING, 3, 0, 0)
    assert result.data == b""
    assert result.stats.features_in == 0
    assert result.stats.features_out == 0
    assert result.stats.bytes == 0
    assert not result.stats.truncated


def _lon_at_unit(u: float) -> float:
    """Return the longitude whose normalized x coordinate is ``u``."""
    return u * 360.0 - 180.0


def test_points_are_kept_only_within_the_buffer() -> None:
    # At zoom 1 a tile is 0.5 normalized units wide, so one extent unit is 0.5 / EXTENT.
    # 30 units east of the tile's east edge lies inside the 64-unit buffer; 100 does not.
    unit = 0.5 / EXTENT
    near = _feature("Point", [_lon_at_unit(0.5 + 30 * unit), 0.0])
    far = _feature("Point", [_lon_at_unit(0.5 + 100 * unit), 0.0])
    result = _render(_dataset([near, far]), 1, 0, 0)
    layer = _decode_single_layer(result.data)
    assert _all_points(layer) == [(EXTENT + 30, EXTENT)]
    assert [f.geometry_type for f in layer.features] == [POINT_TYPE]
    assert result.stats.features_in == 1


def test_multipolygon_yields_one_feature_per_polygon_with_id_on_first() -> None:
    dataset = _dataset(
        [
            _feature(
                "MultiPolygon",
                [[_square(-20, -20, -15, -15)], [_square(15, 15, 20, 20)]],
                {"kind": "island"},
            )
        ]
    )
    layer = _decode_single_layer(_render(dataset, 0, 0, 0).data)
    assert [f.id for f in layer.features] == [0, None]
    assert all(f.geometry_type == POLYGON_TYPE for f in layer.features)
    assert all(f.props == {"kind": "island"} for f in layer.features)


def test_polygon_hole_survives_clipping_and_is_encoded() -> None:
    hole = _square(-4, -4, 4, 4)[::-1]
    dataset = _dataset([_feature("Polygon", [_square(-30, -30, 30, 30), hole])])
    layer = _decode_single_layer(_render(dataset, 0, 0, 0).data)
    assert len(layer.features) == 1
    assert len(layer.features[0].paths) == 2


def test_line_crossing_tile_is_clipped_and_keeps_props() -> None:
    dataset = _dataset([_feature("LineString", [[-20, 0], [20, 0]], {"road": "A1", "lanes": 2})])
    layer = _decode_single_layer(_render(dataset, 1, 1, 0).data)
    assert len(layer.features) == 1
    feature = layer.features[0]
    assert feature.geometry_type == LINE_TYPE
    assert feature.props == {"road": "A1", "lanes": 2}
    xs = [p[0] for path in feature.paths for p in path]
    assert min(xs) == -BUFFER
    assert max(xs) <= EXTENT + BUFFER


def test_larger_tolerance_reduces_vertices_out() -> None:
    wiggle = [[lon, 2.0 * math.sin(lon / 7.0)] for lon in range(-170, 171)]
    dataset = _dataset([_feature("LineString", wiggle)])
    fine = _render(dataset, 0, 0, 0, tolerance_px=0.5)
    coarse = _render(dataset, 0, 0, 0, tolerance_px=50.0)
    assert fine.stats.vertices_out > coarse.stats.vertices_out
    assert coarse.stats.vertices_out == 2
    assert fine.stats.vertices_in == coarse.stats.vertices_in


def test_zero_tolerance_keeps_every_vertex() -> None:
    wiggle = [[lon, 2.0 * math.sin(lon / 7.0)] for lon in range(-50, 51)]
    dataset = _dataset([_feature("LineString", wiggle)])
    result = _render(dataset, 0, 0, 0, tolerance_px=0.0)
    assert result.stats.vertices_out == len(wiggle)


def test_feature_budget_truncates_without_raising() -> None:
    points = [_feature("Point", [float(lon), 0.0]) for lon in range(5)]
    dataset = _dataset(points)
    result = _render(dataset, 0, 0, 0, max_features=3)
    assert result.stats.features_in == 3
    assert result.stats.truncated
    layer = _decode_single_layer(result.data)
    assert len(layer.features) == result.stats.features_out <= 3


def test_feature_budget_equal_to_candidate_count_is_not_truncated() -> None:
    dataset = _dataset([_feature("Point", [float(lon), 0.0]) for lon in range(5)])
    result = _render(dataset, 0, 0, 0, max_features=5)
    assert result.stats.features_in == 5
    assert not result.stats.truncated


def test_vertex_budget_truncates_without_raising() -> None:
    line = [[float(lon), 0.0] for lon in range(10)]
    dataset = _dataset([_feature("LineString", line), _feature("LineString", line)])
    result = _render(dataset, 0, 0, 0, max_vertices=15)
    assert result.stats.features_in == 1
    assert result.stats.vertices_in == 10
    assert result.stats.truncated


def test_vertex_budget_at_exact_total_is_not_truncated() -> None:
    line = [[float(lon), 0.0] for lon in range(10)]
    dataset = _dataset([_feature("LineString", line), _feature("LineString", line)])
    result = _render(dataset, 0, 0, 0, max_vertices=20)
    assert result.stats.features_in == 2
    assert not result.stats.truncated


def test_stats_to_dict_lists_every_counter() -> None:
    result = _render(CROSSING, 1, 0, 0)
    stats = result.stats.to_dict()
    assert set(stats) == {
        "features_in",
        "features_out",
        "vertices_in",
        "vertices_out",
        "bytes",
        "elapsed_ms",
        "truncated",
    }
    assert stats["bytes"] == len(result.data)
    assert stats["truncated"] is False
    assert isinstance(stats["elapsed_ms"], float)


@pytest.mark.parametrize(
    "options",
    [
        {"extent": 0},
        {"extent": (1 << 16) + 1},
        {"buffer": -1},
        {"buffer": 1 << 17},
        {"tolerance_px": -0.5},
        {"tolerance_px": math.nan},
        {"tolerance_px": math.inf},
        {"max_features": -1},
        {"max_vertices": -1},
    ],
)
def test_invalid_settings_are_rejected(options: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        Tiler(CROSSING, **options)


# ---------------------------------------------------------------------------
# Properties.
# ---------------------------------------------------------------------------

_MIXED = _dataset(
    [
        _feature(
            "Polygon",
            [_square(-30, -20, 30, 20), _square(-10, -5, 10, 5)[::-1]],
            {"name": "lake"},
        ),
        _feature("LineString", [[lon, 3.0 * math.sin(lon / 5.0)] for lon in range(-90, 91, 2)]),
        _feature("MultiPoint", [[lon, lat] for lon in (-60, 0, 60) for lat in (-40, 40)]),
    ]
)


@st.composite
def _tiles(draw: st.DrawFn) -> TileId:
    z = draw(st.integers(min_value=0, max_value=4))
    n = 1 << z
    return TileId(z, draw(st.integers(0, n - 1)), draw(st.integers(0, n - 1)))


@settings(max_examples=80, deadline=None)
@given(tile=_tiles())
def test_rendered_tiles_decode_and_stay_inside_the_buffer(tile: TileId) -> None:
    result = Tiler(_MIXED).render(tile)
    assert result.stats.bytes == len(result.data)
    assert result.stats.features_out <= result.stats.features_in
    if not result.data:
        assert result.stats.features_out == 0
        return
    layer = _decode_single_layer(result.data)
    assert layer.extent == EXTENT
    for feature in layer.features:
        for path in feature.paths:
            for px, py in path:
                assert -BUFFER <= px <= EXTENT + BUFFER
                assert -BUFFER <= py <= EXTENT + BUFFER
