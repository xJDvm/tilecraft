import struct
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from itertools import groupby

import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

from tilecraft.mvt import DEFAULT_EXTENT, MvtFeature, MvtValue, Point, encode_tile
from tilecraft.pbf import PbfReader

_TYPE_BY_KIND = {"point": 1, "line": 2, "polygon": 3}


# ---------------------------------------------------------------------------
# Minimal MVT decoder used only by the tests.
# ---------------------------------------------------------------------------


@dataclass
class _Path:
    """One decoded path: its points and whether a ClosePath followed it."""

    points: list[Point] = field(default_factory=list)
    closed: bool = False


@dataclass(frozen=True)
class _DecodedFeature:
    id: int | None
    geometry_type: int
    paths: list[list[Point]]
    closed: list[bool]
    props: dict[str, MvtValue]


@dataclass(frozen=True)
class _DecodedLayer:
    name: str
    version: int
    extent: int
    keys: list[str]
    values: list[MvtValue]
    features: list[_DecodedFeature]


def _unzigzag(n: int) -> int:
    return (n >> 1) ^ -(n & 1)


def _as_bytes(value: int | bytes) -> bytes:
    assert isinstance(value, bytes)
    return value


def _as_int(value: int | bytes) -> int:
    assert isinstance(value, int)
    return value


def _decode_commands(commands: Sequence[int]) -> list[_Path]:
    """Walk a geometry command stream, tracking the persistent cursor."""
    paths: list[_Path] = []
    x = y = 0
    current: _Path | None = None
    index = 0
    while index < len(commands):
        command = commands[index]
        index += 1
        command_id, count = command & 0x7, command >> 3
        if command_id == 7:
            assert current is not None and count == 1
            current.closed = True
            continue
        assert command_id in (1, 2)
        for _ in range(count):
            x += _unzigzag(commands[index])
            y += _unzigzag(commands[index + 1])
            index += 2
            if command_id == 1 or current is None:
                current = _Path()
                paths.append(current)
            current.points.append((x, y))
    assert index == len(commands)
    return paths


def _decode_value(data: bytes) -> MvtValue:
    result: MvtValue | None = None
    for number, _wire, value in PbfReader(data):
        if number == 1:
            result = _as_bytes(value).decode("utf-8")
        elif number == 3:
            result = struct.unpack("<d", _as_bytes(value))[0]
        elif number == 5:
            result = _as_int(value)
        elif number == 6:
            result = _unzigzag(_as_int(value))
        elif number == 7:
            result = bool(_as_int(value))
    assert result is not None
    return result


def _decode_feature(
    data: bytes, keys: Sequence[str], values: Sequence[MvtValue]
) -> _DecodedFeature:
    feature_id: int | None = None
    tags: list[int] = []
    geometry_type = 0
    commands: list[int] = []
    for number, _wire, value in PbfReader(data):
        if number == 1:
            feature_id = _as_int(value)
        elif number == 2:
            tags = PbfReader.read_packed_uint32(_as_bytes(value))
        elif number == 3:
            geometry_type = _as_int(value)
        elif number == 4:
            commands = PbfReader.read_packed_uint32(_as_bytes(value))
    assert len(tags) % 2 == 0
    props = {keys[tags[i]]: values[tags[i + 1]] for i in range(0, len(tags), 2)}
    paths = _decode_commands(commands)
    return _DecodedFeature(
        id=feature_id,
        geometry_type=geometry_type,
        paths=[path.points for path in paths],
        closed=[path.closed for path in paths],
        props=props,
    )


def _decode_layer(data: bytes) -> _DecodedLayer:
    name = ""
    version = 0
    extent = DEFAULT_EXTENT
    keys: list[str] = []
    values: list[MvtValue] = []
    feature_blobs: list[bytes] = []
    for number, _wire, value in PbfReader(data):
        if number == 1:
            name = _as_bytes(value).decode("utf-8")
        elif number == 2:
            feature_blobs.append(_as_bytes(value))
        elif number == 3:
            keys.append(_as_bytes(value).decode("utf-8"))
        elif number == 4:
            values.append(_decode_value(_as_bytes(value)))
        elif number == 5:
            extent = _as_int(value)
        elif number == 15:
            version = _as_int(value)
    features = [_decode_feature(blob, keys, values) for blob in feature_blobs]
    return _DecodedLayer(name, version, extent, keys, values, features)


def _decode_tile(data: bytes) -> list[_DecodedLayer]:
    return [_decode_layer(_as_bytes(v)) for n, _w, v in PbfReader(data) if n == 3]


def _single(data: bytes, number: int) -> bytes:
    found = [_as_bytes(v) for n, _w, v in PbfReader(data) if n == number]
    assert len(found) == 1
    return found[0]


def _raw_geometry(tile: bytes) -> list[int]:
    """Return the packed geometry commands of the only feature of the only layer."""
    feature = _single(_single(tile, 3), 2)
    return PbfReader.read_packed_uint32(_single(feature, 4))


# ---------------------------------------------------------------------------
# Reference helpers for property tests.
# ---------------------------------------------------------------------------


def _twice_area(ring: Sequence[Point]) -> int:
    return sum(
        x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(ring, [*ring[1:], ring[0]], strict=True)
    )


def _open_ring(points: Sequence[Point]) -> list[Point] | None:
    ring = [key for key, _ in groupby(points)]
    if len(ring) > 1 and ring[0] == ring[-1]:
        ring.pop()
    if len(ring) < 3 or _twice_area(ring) == 0:
        return None
    return ring


def _expected_paths(feature: MvtFeature) -> list[list[Point]] | None:
    """Independent model of what the encoder must keep, with winding applied."""
    if feature.kind == "point":
        paths = [[point] for part in feature.parts for point in part]
    elif feature.kind == "line":
        lines = [[key for key, _ in groupby(part)] for part in feature.parts]
        paths = [line for line in lines if len(line) >= 2]
    else:
        paths = []
        exterior = _open_ring(feature.parts[0]) if feature.parts else None
        if exterior is not None:
            paths.append(_oriented(exterior, positive=True))
            for part in feature.parts[1:]:
                hole = _open_ring(part)
                if hole is not None:
                    paths.append(_oriented(hole, positive=False))
    return paths or None


def _oriented(ring: list[Point], *, positive: bool) -> list[Point]:
    """Return ``ring`` traversed so that its area has the requested sign."""
    if (_twice_area(ring) > 0) == positive:
        return ring
    return [ring[0], *reversed(ring[1:])]


# ---------------------------------------------------------------------------
# Spec examples (MVT 2.1 section 4.3.5).
# ---------------------------------------------------------------------------


def _one(feature: MvtFeature) -> bytes:
    return encode_tile("layer", [feature])


@pytest.mark.parametrize(
    ("kind", "parts", "expected"),
    [
        pytest.param("point", (((25, 17),),), [9, 50, 34], id="point"),
        pytest.param("point", (((5, 7), (3, 2)),), [17, 10, 14, 3, 9], id="multipoint"),
        pytest.param(
            "line",
            (((2, 2), (2, 10), (10, 10)),),
            [9, 4, 4, 18, 0, 16, 16, 0],
            id="linestring",
        ),
        pytest.param(
            "line",
            (((2, 2), (2, 10), (10, 10)), ((1, 1), (3, 5))),
            [9, 4, 4, 18, 0, 16, 16, 0, 9, 17, 17, 10, 4, 8],
            id="multilinestring",
        ),
        pytest.param(
            "polygon",
            (((3, 6), (8, 12), (20, 34), (3, 6)),),
            [9, 6, 12, 18, 10, 12, 24, 44, 15],
            id="polygon",
        ),
        pytest.param(
            "polygon",
            (((3, 6), (20, 34), (8, 12)),),
            [9, 6, 12, 18, 10, 12, 24, 44, 15],
            id="polygon-reversed-input-is-rewound",
        ),
    ],
)
def test_spec_examples(
    kind: str, parts: tuple[tuple[Point, ...], ...], expected: list[int]
) -> None:
    feature = MvtFeature(None, kind, parts)  # type: ignore[arg-type]
    assert _raw_geometry(_one(feature)) == expected


# ---------------------------------------------------------------------------
# Example-based behaviour.
# ---------------------------------------------------------------------------


def test_layer_header_fields() -> None:
    layer = _decode_tile(encode_tile("roads", []))[0]
    assert (layer.name, layer.version, layer.extent) == ("roads", 2, DEFAULT_EXTENT)
    assert layer.features == []
    assert layer.keys == []
    assert layer.values == []


def test_custom_extent_is_written() -> None:
    layer = _decode_tile(encode_tile("l", [], extent=512))[0]
    assert layer.extent == 512


def test_feature_id_is_optional_and_zero_is_kept() -> None:
    features = [
        MvtFeature(None, "point", (((1, 1),),)),
        MvtFeature(0, "point", (((2, 2),),)),
        MvtFeature((1 << 64) - 1, "point", (((3, 3),),)),
    ]
    layer = _decode_tile(encode_tile("l", features))[0]
    assert [f.id for f in layer.features] == [None, 0, (1 << 64) - 1]


def test_consecutive_duplicate_line_points_are_dropped() -> None:
    feature = MvtFeature(None, "line", (((0, 0), (0, 0), (5, 0), (5, 0), (5, 0)),))
    decoded = _decode_tile(_one(feature))[0].features[0]
    assert decoded.paths == [[(0, 0), (5, 0)]]


def test_multipoint_keeps_repeated_points() -> None:
    feature = MvtFeature(None, "point", (((1, 1), (1, 1)),))
    decoded = _decode_tile(_one(feature))[0].features[0]
    assert decoded.paths == [[(1, 1)], [(1, 1)]]


def test_persistent_cursor_across_parts_is_decoded() -> None:
    feature = MvtFeature(None, "line", (((2, 2), (2, 10)), ((1, 1), (3, 5))))
    decoded = _decode_tile(_one(feature))[0].features[0]
    assert decoded.paths == [[(2, 2), (2, 10)], [(1, 1), (3, 5)]]


@pytest.mark.parametrize(
    "feature",
    [
        MvtFeature(None, "point", ()),
        MvtFeature(None, "point", ((),)),
        MvtFeature(None, "line", (((4, 4), (4, 4)),)),
        MvtFeature(None, "line", (((1, 1),), ())),
        MvtFeature(None, "polygon", ()),
        MvtFeature(None, "polygon", (((0, 0), (5, 5), (10, 10)),)),
        MvtFeature(None, "polygon", (((0, 0), (5, 0)),)),
        MvtFeature(None, "polygon", (((2, 2), (2, 2), (2, 2), (2, 2)),)),
    ],
)
def test_degenerate_geometry_drops_feature(feature: MvtFeature) -> None:
    assert _decode_tile(_one(feature))[0].features == []


def test_degenerate_hole_is_dropped_but_polygon_kept() -> None:
    exterior = ((0, 0), (10, 0), (10, 10), (0, 10))
    collinear_hole = ((2, 2), (4, 2), (6, 2))
    feature = MvtFeature(None, "polygon", (exterior, collinear_hole))
    decoded = _decode_tile(_one(feature))[0].features[0]
    assert len(decoded.paths) == 1


def test_exterior_is_positive_and_hole_negative_after_rewinding() -> None:
    exterior = ((0, 0), (0, 10), (10, 10), (10, 0))
    hole = ((2, 2), (4, 2), (4, 4), (2, 4))
    feature = MvtFeature(None, "polygon", (exterior, hole))
    decoded = _decode_tile(_one(feature))[0].features[0]
    assert decoded.closed == [True, True]
    assert _twice_area(decoded.paths[0]) > 0
    assert _twice_area(decoded.paths[1]) < 0
    assert decoded.paths[1] == [(2, 2), (2, 4), (4, 4), (4, 2)]


def test_closing_point_and_duplicates_are_removed_from_rings() -> None:
    feature = MvtFeature(None, "polygon", (((0, 0), (0, 0), (9, 0), (9, 9), (0, 0)),))
    decoded = _decode_tile(_one(feature))[0].features[0]
    assert decoded.paths == [[(0, 0), (9, 0), (9, 9)]]


def test_keys_and_values_are_deduplicated_in_first_seen_order() -> None:
    features = [
        MvtFeature(None, "point", (((1, 1),),), {"a": 1, "b": True}),
        MvtFeature(None, "point", (((2, 2),),), {"a": 1, "c": True, "b": 1}),
    ]
    layer = _decode_tile(encode_tile("l", features))[0]
    assert layer.keys == ["a", "b", "c"]
    assert layer.values == [1, True]
    assert [type(v) for v in layer.values] == [int, bool]
    assert layer.features[1].props == {"a": 1, "c": True, "b": 1}


@pytest.mark.parametrize(
    ("value", "decoded_type"),
    [
        (0, int),
        ((1 << 64) - 1, int),
        (-1, int),
        (-(1 << 63), int),
        (True, bool),
        (False, bool),
        (1.5, float),
        ("text", str),
    ],
)
def test_value_types_round_trip(value: MvtValue, decoded_type: type) -> None:
    feature = MvtFeature(None, "point", (((0, 0),),), {"v": value})
    decoded = _decode_tile(_one(feature))[0].features[0].props["v"]
    assert decoded == value
    assert type(decoded) is decoded_type


@pytest.mark.parametrize(
    "value",
    [1 << 64, -(1 << 63) - 1],
)
def test_out_of_range_integer_property_is_rejected(value: int) -> None:
    feature = MvtFeature(None, "point", (((0, 0),),), {"v": value})
    with pytest.raises(ValueError):
        encode_tile("l", [feature])


def test_unsupported_property_type_is_rejected() -> None:
    feature = MvtFeature(None, "point", (((0, 0),),), {"v": b"bytes"})  # type: ignore[dict-item]
    with pytest.raises(TypeError):
        encode_tile("l", [feature])


@pytest.mark.parametrize("extent", [0, -1, (1 << 16) + 1])
def test_extent_out_of_range_is_rejected(extent: int) -> None:
    with pytest.raises(ValueError):
        encode_tile("l", [], extent=extent)


@pytest.mark.parametrize("feature_id", [-1, 1 << 64])
def test_feature_id_out_of_range_is_rejected(feature_id: int) -> None:
    feature = MvtFeature(feature_id, "point", (((0, 0),),))
    with pytest.raises(ValueError):
        encode_tile("l", [feature])


@pytest.mark.parametrize("coordinate", [(1 << 24) + 1, -(1 << 24) - 1])
def test_coordinate_out_of_range_is_rejected(coordinate: int) -> None:
    feature = MvtFeature(None, "point", (((coordinate, 0),),))
    with pytest.raises(ValueError):
        encode_tile("l", [feature])


# ---------------------------------------------------------------------------
# Property-based tests.
# ---------------------------------------------------------------------------

_COORD = st.integers(min_value=-300, max_value=300)
_POINT = st.tuples(_COORD, _COORD)
_PART = st.lists(_POINT, max_size=6).map(tuple)
_VALUE: st.SearchStrategy[MvtValue] = st.one_of(
    st.text(max_size=8),
    st.booleans(),
    st.integers(min_value=-(1 << 63), max_value=(1 << 64) - 1),
    st.floats(allow_nan=False),
)
_PROPS = st.dictionaries(st.text(max_size=6), _VALUE, max_size=4)
_FEATURE = st.builds(
    MvtFeature,
    id=st.none(),
    kind=st.sampled_from(["point", "line", "polygon"]),
    parts=st.lists(_PART, max_size=4).map(tuple),
    props=_PROPS,
)
_FEATURES = st.lists(_FEATURE, max_size=6).map(
    lambda items: [replace(item, id=index) for index, item in enumerate(items)]
)


@given(_FEATURES)
def test_round_trip_preserves_geometry_and_properties(features: list[MvtFeature]) -> None:
    layer = _decode_tile(encode_tile("layer", features))[0]
    expected = [(f, paths) for f in features if (paths := _expected_paths(f)) is not None]

    assert len(set(layer.keys)) == len(layer.keys)
    assert [d.id for d in layer.features] == [f.id for f, _ in expected]
    for decoded, (feature, paths) in zip(layer.features, expected, strict=True):
        assert decoded.geometry_type == _TYPE_BY_KIND[feature.kind]
        assert decoded.paths == paths
        assert decoded.props == dict(feature.props)
        assert {k: type(v) for k, v in decoded.props.items()} == {
            k: type(v) for k, v in feature.props.items()
        }


@given(_FEATURES)
def test_decoded_polygons_have_positive_exterior_and_negative_holes(
    features: list[MvtFeature],
) -> None:
    layer = _decode_tile(encode_tile("layer", features))[0]
    polygons = [f for f in layer.features if f.geometry_type == _TYPE_BY_KIND["polygon"]]
    assume(polygons)
    for polygon in polygons:
        assert all(polygon.closed)
        assert _twice_area(polygon.paths[0]) > 0
        for hole in polygon.paths[1:]:
            assert _twice_area(hole) < 0


@given(st.lists(st.tuples(_COORD, _COORD), max_size=20))
def test_point_feature_round_trip_is_exact(points: list[Point]) -> None:
    feature = MvtFeature(None, "point", (tuple(points),) if points else ())
    layer = _decode_tile(_one(feature))[0]
    if not points:
        assert layer.features == []
    else:
        assert layer.features[0].paths == [[p] for p in points]
