"""Tests for the strict GeoJSON loader."""

from __future__ import annotations

import contextlib
import json

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tilecraft.geojson import GeoJSONError, Limits, load_geojson
from tilecraft.mercator import lonlat_to_unit

SQUARE = "[[0,0],[10,0],[10,10],[0,10],[0,0]]"
HOLE = "[[2,2],[4,2],[4,4],[2,2]]"


def _feat(geometry: str, props: str = "null") -> str:
    """Return the JSON text of a feature with the given geometry and properties."""
    return f'{{"type":"Feature","geometry":{geometry},"properties":{props}}}'


def _doc(*features: str) -> bytes:
    """Return a FeatureCollection document holding the given feature texts."""
    return ('{"type":"FeatureCollection","features":[' + ",".join(features) + "]}").encode()


def _point_doc(coords: str, props: str = "null") -> bytes:
    """Return a one-feature document with a Point at ``coords``."""
    return _doc(_feat(f'{{"type":"Point","coordinates":{coords}}}', props))


def _polygon_doc(rings: str) -> bytes:
    """Return a one-feature document with a Polygon made of ``rings``."""
    return _doc(_feat(f'{{"type":"Polygon","coordinates":{rings}}}'))


# Each case is one error kind: the document, the limits in force and the
# path the error must point at.
ERROR_CASES: list[tuple[str, bytes, Limits, str]] = [
    ("invalid-json", b'{"type": ', Limits(), ""),
    ("invalid-utf8", b'{"type": "\xff"}', Limits(), ""),
    ("deeply-nested", b"[" * 100_000 + b"]" * 100_000, Limits(), ""),
    ("input-too-large", _point_doc("[0,0]"), Limits(max_bytes=10), ""),
    ("not-a-feature-collection", b'{"type":"Feature"}', Limits(), "type"),
    ("features-not-array", b'{"type":"FeatureCollection","features":{}}', Limits(), "features"),
    (
        "too-many-features",
        _doc(
            _feat('{"type":"Point","coordinates":[0,0]}'),
            _feat('{"type":"Point","coordinates":[1,1]}'),
        ),
        Limits(max_features=1),
        "features",
    ),
    ("feature-not-object", _doc("3"), Limits(), "features[0]"),
    ("feature-type", _doc('{"type":"Thing","geometry":null}'), Limits(), "features[0].type"),
    ("geometry-null", _doc('{"type":"Feature","geometry":null}'), Limits(), "features[0].geometry"),
    (
        "unsupported-geometry",
        _doc(_feat('{"type":"GeometryCollection","geometries":[]}')),
        Limits(),
        "features[0].geometry.type",
    ),
    (
        "empty-multipoint",
        _doc(_feat('{"type":"MultiPoint","coordinates":[]}')),
        Limits(),
        "features[0].geometry.coordinates",
    ),
    ("position-length", _point_doc("[0]"), Limits(), "features[0].geometry.coordinates"),
    ("position-three-values", _point_doc("[0,0,0]"), Limits(), "features[0].geometry.coordinates"),
    ("bool-coordinate", _point_doc("[true,0]"), Limits(), "features[0].geometry.coordinates[0]"),
    ("string-coordinate", _point_doc('["1",0]'), Limits(), "features[0].geometry.coordinates[0]"),
    ("nan-coordinate", _point_doc("[NaN,0]"), Limits(), "features[0].geometry.coordinates[0]"),
    (
        "infinite-coordinate",
        _point_doc("[0,-Infinity]"),
        Limits(),
        "features[0].geometry.coordinates[1]",
    ),
    ("overflowing-float", _point_doc("[0,1e400]"), Limits(), "features[0].geometry.coordinates[1]"),
    (
        "int64-overflow",
        _point_doc("[9223372036854775808,0]"),
        Limits(),
        "features[0].geometry.coordinates[0]",
    ),
    ("longitude-range", _point_doc("[180.5,0]"), Limits(), "features[0].geometry.coordinates[0]"),
    ("latitude-range", _point_doc("[0,-90.5]"), Limits(), "features[0].geometry.coordinates[1]"),
    (
        "line-too-short",
        _doc(_feat('{"type":"LineString","coordinates":[[0,0]]}')),
        Limits(),
        "features[0].geometry.coordinates",
    ),
    (
        "ring-too-short",
        _polygon_doc("[[[0,0],[1,0],[0,0]]]"),
        Limits(),
        "features[0].geometry.coordinates[0]",
    ),
    (
        "ring-open",
        _polygon_doc("[[[0,0],[10,0],[10,10],[0,10]]]"),
        Limits(),
        "features[0].geometry.coordinates[0][3]",
    ),
    (
        "hole-open",
        _polygon_doc(f"[{SQUARE},[[2,2],[4,2],[4,4],[2,3]]]"),
        Limits(),
        "features[0].geometry.coordinates[1][3]",
    ),
    ("polygon-without-rings", _polygon_doc("[]"), Limits(), "features[0].geometry.coordinates"),
    (
        "too-many-vertices",
        _doc(
            _feat('{"type":"Point","coordinates":[0,0]}'),
            _feat('{"type":"Point","coordinates":[1,1]}'),
        ),
        Limits(max_vertices=1),
        "features[1]",
    ),
    (
        "properties-not-object",
        _doc(_feat('{"type":"Point","coordinates":[0,0]}', "[1]")),
        Limits(),
        "features[0].properties",
    ),
    (
        "too-many-properties",
        _point_doc("[0,0]", '{"a":1,"b":2}'),
        Limits(max_properties=1),
        "features[0].properties",
    ),
    (
        "key-too-long",
        _point_doc("[0,0]", '{"abcdef":1}'),
        Limits(max_key_length=3),
        "features[0].properties",
    ),
    (
        "string-too-long",
        _point_doc("[0,0]", '{"name":"abcdef"}'),
        Limits(max_string_length=3),
        "features[0].properties.name",
    ),
    (
        "nested-property",
        _point_doc("[0,0]", '{"meta":{"x":1}}'),
        Limits(),
        "features[0].properties.meta",
    ),
    (
        "array-property",
        _point_doc("[0,0]", '{"tags":["a"]}'),
        Limits(),
        "features[0].properties.tags",
    ),
    (
        "int64-overflow-property",
        _point_doc("[0,0]", '{"n":9223372036854775808}'),
        Limits(),
        "features[0].properties.n",
    ),
    (
        "lone-surrogate-property",
        _point_doc("[0,0]", '{"name":"\\ud800"}'),
        Limits(),
        "features[0].properties.name",
    ),
]


@pytest.mark.parametrize(
    ("data", "limits", "path"),
    [case[1:] for case in ERROR_CASES],
    ids=[case[0] for case in ERROR_CASES],
)
def test_error_reports_path(data: bytes, limits: Limits, path: str) -> None:
    with pytest.raises(GeoJSONError) as excinfo:
        load_geojson(data, limits)
    assert excinfo.value.path == path
    assert excinfo.value.message


def test_error_message_names_path_and_reason() -> None:
    with pytest.raises(GeoJSONError, match=r"features\[0\]\.geometry\.coordinates\[0\]: boolean"):
        load_geojson(_point_doc("[false,0]"))


def test_point_is_projected_to_unit_square() -> None:
    dataset = load_geojson(_point_doc("[0,0]"))
    (feature,) = dataset.features
    assert feature.kind == "point"
    (point,) = feature.parts
    assert point == pytest.approx(lonlat_to_unit(0.0, 0.0))
    assert feature.bbox == pytest.approx((0.5, 0.5, 0.5, 0.5))


def test_polygon_with_hole_drops_closing_positions() -> None:
    dataset = load_geojson(_polygon_doc(f"[{SQUARE},{HOLE}]"))
    (feature,) = dataset.features
    assert feature.kind == "polygon"
    (polygon,) = feature.parts
    assert isinstance(polygon, list)
    exterior, hole = polygon
    assert len(exterior) == 4
    assert len(hole) == 3
    assert dataset.vertices == 7


def test_line_and_multi_geometries() -> None:
    doc = _doc(
        _feat('{"type":"LineString","coordinates":[[0,0],[1,1],[2,0]]}'),
        _feat('{"type":"MultiLineString","coordinates":[[[0,0],[1,1]],[[2,2],[3,3]]]}'),
        _feat('{"type":"MultiPoint","coordinates":[[0,0],[5,5]]}'),
        _feat(f'{{"type":"MultiPolygon","coordinates":[[{SQUARE}],[{SQUARE},{HOLE}]]}}'),
    )
    dataset = load_geojson(doc)
    line, multi_line, multi_point, multi_polygon = dataset.features
    assert (line.kind, len(line.parts)) == ("line", 1)
    (first,) = line.parts
    assert isinstance(first, list)
    assert len(first) == 3
    assert (multi_line.kind, len(multi_line.parts)) == ("line", 2)
    assert (multi_point.kind, len(multi_point.parts)) == ("point", 2)
    assert (multi_polygon.kind, len(multi_polygon.parts)) == ("polygon", 2)
    assert dataset.vertices == 3 + 4 + 2 + 4 + 7


def test_properties_keep_scalars_and_drop_nulls() -> None:
    props = '{"name":"Lima","n":1,"f":1.5,"b":true,"gone":null}'
    (feature,) = load_geojson(_point_doc("[0,0]", props)).features
    assert feature.props == {"name": "Lima", "n": 1, "f": 1.5, "b": True}
    assert type(feature.props["n"]) is int
    assert type(feature.props["f"]) is float
    assert type(feature.props["b"]) is bool
    assert "gone" not in feature.props


def test_missing_properties_member_means_none() -> None:
    doc = _doc('{"type":"Feature","geometry":{"type":"Point","coordinates":[0,0]}}')
    (feature,) = load_geojson(doc).features
    assert feature.props == {}


def test_ids_follow_input_order_and_index_answers_queries() -> None:
    doc = _doc(
        _feat('{"type":"Point","coordinates":[-100,40]}'),
        _feat('{"type":"Point","coordinates":[100,-40]}'),
    )
    dataset = load_geojson(doc)
    assert [feature.id for feature in dataset.features] == [0, 1]
    west = lonlat_to_unit(-100.0, 40.0)
    assert dataset.index.query(
        (west[0] - 0.01, west[1] - 0.01, west[0] + 0.01, west[1] + 0.01)
    ) == [0]
    assert dataset.index.query((0.0, 0.0, 1.0, 1.0)) == [0, 1]


def test_dataset_bbox_covers_all_features() -> None:
    dataset = load_geojson(
        _doc(
            _feat('{"type":"Point","coordinates":[-180,0]}'),
            _feat('{"type":"Point","coordinates":[180,0]}'),
        )
    )
    minx, miny, maxx, maxy = dataset.bbox
    assert minx == pytest.approx(0.0)
    assert maxx == pytest.approx(1.0)
    assert miny == pytest.approx(0.5)
    assert maxy == pytest.approx(0.5)


def test_empty_collection_loads_with_unit_bounds() -> None:
    dataset = load_geojson(_doc())
    assert dataset.features == ()
    assert dataset.bbox == (0.0, 0.0, 1.0, 1.0)
    assert dataset.vertices == 0


def test_version_is_blake2b_of_input() -> None:
    data = _point_doc("[0,0]")
    version = load_geojson(data).version
    assert len(version) == 16
    assert set(version) <= set("0123456789abcdef")
    assert load_geojson(data).version == version
    assert load_geojson(_point_doc("[0,1]")).version != version


def test_boundary_values_are_accepted() -> None:
    key = "k" * 128
    doc = _doc(
        _feat('{"type":"Point","coordinates":[-180,-90]}', f'{{"{key}":9223372036854775807}}'),
        _feat('{"type":"Point","coordinates":[180,90]}'),
    )
    dataset = load_geojson(doc)
    assert dataset.features[0].props == {key: 2**63 - 1}


def test_ring_with_exactly_four_positions_is_accepted() -> None:
    dataset = load_geojson(_polygon_doc("[[[0,0],[1,0],[1,1],[0,0]]]"))
    (polygon,) = dataset.features[0].parts
    assert isinstance(polygon, list)
    assert len(polygon[0]) == 3


def test_limits_at_exact_threshold_are_accepted() -> None:
    doc = _doc(_feat('{"type":"Point","coordinates":[0,0]}', '{"a":1,"b":2}'))
    limits = Limits(max_bytes=len(doc), max_features=1, max_vertices=1, max_properties=2)
    assert len(load_geojson(doc, limits).features) == 1


def test_default_limits_match_design() -> None:
    limits = Limits()
    assert limits.max_bytes == 32 * 1024 * 1024
    assert limits.max_features == 200_000
    assert limits.max_vertices == 2_000_000
    assert limits.max_properties == 64
    assert limits.max_key_length == 128
    assert limits.max_string_length == 1024


JSON_VALUES = st.recursive(
    st.none() | st.booleans() | st.integers() | st.floats() | st.text(),
    lambda inner: (
        st.lists(inner, max_size=4) | st.dictionaries(st.text(max_size=8), inner, max_size=4)
    ),
    max_leaves=25,
)

GEOMETRY_TYPES = st.sampled_from(
    ["Point", "MultiPoint", "LineString", "MultiLineString", "Polygon", "MultiPolygon"]
)


def _load_or_reject(data: bytes) -> None:
    """Load ``data``; a GeoJSONError is the only exception that may escape."""
    with contextlib.suppress(GeoJSONError):
        load_geojson(data, Limits(max_bytes=1 << 20))


@given(JSON_VALUES)
def test_arbitrary_json_document_raises_only_geojson_error(value: object) -> None:
    _load_or_reject(json.dumps(value).encode())


@given(GEOMETRY_TYPES, JSON_VALUES, JSON_VALUES)
def test_arbitrary_members_inside_feature_raise_only_geojson_error(
    gtype: str, coordinates: object, properties: object
) -> None:
    document = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {"type": gtype, "coordinates": coordinates},
                "properties": properties,
            }
        ],
    }
    _load_or_reject(json.dumps(document).encode())


@given(st.binary(max_size=512))
def test_arbitrary_bytes_raise_only_geojson_error(data: bytes) -> None:
    _load_or_reject(data)
