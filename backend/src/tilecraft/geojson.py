"""Strict GeoJSON loader with resource limits.

Accepts a ``FeatureCollection`` whose features carry a ``Point``, ``MultiPoint``,
``LineString``, ``MultiLineString``, ``Polygon`` or ``MultiPolygon`` geometry.
Anything else is rejected with :class:`GeoJSONError`, which names the path of the
offending value. Coordinates are projected to normalized Web Mercator unit
coordinates while loading, so the rest of the pipeline works in one space.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from typing import Literal, NamedTuple

from tilecraft.geometry import BBox, Line, Point, Ring, bbox_of
from tilecraft.mercator import lonlat_to_unit
from tilecraft.quadtree import QuadTree

Kind = Literal["point", "line", "polygon"]
"""Geometry family of a feature; all parts of a feature share it."""

Polygon = list[Ring]
"""A polygon as rings: the exterior first, followed by holes."""

Part = Point | Line | Polygon
"""One part of a feature: a point, a line or a polygon."""

Scalar = str | int | float | bool
"""A property value after validation; JSON ``null`` values are dropped."""

_UNIT_BOUNDS: BBox = (0.0, 0.0, 1.0, 1.0)
_INT64_MIN = -(2**63)
_INT64_MAX = 2**63 - 1


@dataclass(frozen=True, slots=True)
class Limits:
    """Resource limits enforced while loading.

    Defaults follow the design: 32 MiB of input, 200 000 features, 2 000 000
    vertices, 64 properties per feature, keys of at most 128 characters and
    string values of at most 1024 characters.
    """

    max_bytes: int = 32 * 1024 * 1024
    max_features: int = 200_000
    max_vertices: int = 2_000_000
    max_properties: int = 64
    max_key_length: int = 128
    max_string_length: int = 1024


_DEFAULT_LIMITS = Limits()


class GeoJSONError(ValueError):
    """A GeoJSON document violates the loader rules.

    Attributes:
        message: What is wrong with the value.
        path: Location of the value, such as ``features[12].geometry.coordinates[0][3]``.
            Empty for the document as a whole.
    """

    def __init__(self, message: str, path: str) -> None:
        super().__init__(f"{path or '<document>'}: {message}")
        self.message = message
        self.path = path


@dataclass(frozen=True, slots=True)
class Feature:
    """A validated feature whose geometry is in unit coordinates.

    Attributes:
        id: Position of the feature in the input ``features`` array.
        kind: Geometry family shared by all ``parts``.
        parts: Points, lines or polygons, depending on ``kind``. Rings omit the
            closing position, so their last point differs from their first.
        props: Non-null properties.
        bbox: Bounding box of all parts.
    """

    id: int
    kind: Kind
    parts: tuple[Part, ...]
    props: dict[str, Scalar]
    bbox: BBox


@dataclass(frozen=True, slots=True)
class Dataset:
    """A loaded and validated collection of features.

    Attributes:
        features: Features in input order.
        bbox: Union of all feature boxes; the unit square when there are none.
        vertices: Stored vertices over all features.
        version: BLAKE2b digest (8 bytes, hex) of the input bytes, used as a cache key.
        index: Quadtree over feature boxes; items are feature ids.
    """

    features: tuple[Feature, ...]
    bbox: BBox
    vertices: int
    version: str
    index: QuadTree[int]


class _Geometry(NamedTuple):
    """A parsed geometry member, before it is attached to a feature."""

    kind: Kind
    parts: tuple[Part, ...]
    bbox: BBox
    vertices: int


def load_geojson(data: bytes, limits: Limits = _DEFAULT_LIMITS) -> Dataset:
    """Validate a GeoJSON ``FeatureCollection`` and project it to unit coordinates.

    Args:
        data: The raw JSON document (UTF-8, UTF-16 or UTF-32).
        limits: Resource limits to enforce.

    Returns:
        The dataset with its spatial index and content version.

    Raises:
        GeoJSONError: If the input exceeds a limit, is not JSON, or breaks a rule
            of the format. ``path`` locates the offending value.
    """
    if len(data) > limits.max_bytes:
        raise GeoJSONError(f"input exceeds {limits.max_bytes} bytes", "")
    document = _object(_parse_json(data), "")
    if document.get("type") != "FeatureCollection":
        raise GeoJSONError('expected "FeatureCollection"', "type")
    raw_features = _array(document.get("features"), "features")
    if len(raw_features) > limits.max_features:
        raise GeoJSONError(f"more than {limits.max_features} features", "features")

    features: list[Feature] = []
    index: QuadTree[int] = QuadTree(_UNIT_BOUNDS)
    vertices = 0
    for position, raw in enumerate(raw_features):
        feature, count = _feature(position, raw, limits)
        vertices += count
        if vertices > limits.max_vertices:
            raise GeoJSONError(f"more than {limits.max_vertices} vertices", f"features[{position}]")
        features.append(feature)
        index.insert(feature.bbox, position)

    return Dataset(
        features=tuple(features),
        bbox=_union_bbox(features),
        vertices=vertices,
        version=hashlib.blake2b(data, digest_size=8).hexdigest(),
        index=index,
    )


def _parse_json(data: bytes) -> object:
    """Decode the document, mapping every JSON failure to :class:`GeoJSONError`.

    ``NaN`` and ``Infinity`` are parsed as non-finite floats, so the number
    checks reject them with the path of the offending value.
    """
    try:
        return json.loads(data, parse_constant=float)
    except RecursionError as exc:
        raise GeoJSONError("document is nested too deeply", "") from exc
    except ValueError as exc:
        raise GeoJSONError(f"invalid JSON: {exc}", "") from exc


def _union_bbox(features: list[Feature]) -> BBox:
    """Return the box enclosing all features, or the unit square when empty."""
    if not features:
        return _UNIT_BOUNDS
    boxes = [feature.bbox for feature in features]
    return (
        min(box[0] for box in boxes),
        min(box[1] for box in boxes),
        max(box[2] for box in boxes),
        max(box[3] for box in boxes),
    )


def _feature(position: int, raw: object, limits: Limits) -> tuple[Feature, int]:
    """Validate one feature; return it with its stored vertex count."""
    path = f"features[{position}]"
    member = _object(raw, path)
    if member.get("type") != "Feature":
        raise GeoJSONError('expected "Feature"', f"{path}.type")
    geometry = _geometry(member.get("geometry"), f"{path}.geometry")
    props = _properties(member.get("properties"), f"{path}.properties", limits)
    feature = Feature(position, geometry.kind, geometry.parts, props, geometry.bbox)
    return feature, geometry.vertices


def _geometry(raw: object, path: str) -> _Geometry:
    """Validate a geometry object and project its coordinates."""
    member = _object(raw, path)
    gtype = member.get("type")
    coords_path = f"{path}.coordinates"
    coords = member.get("coordinates")
    if gtype == "Point":
        point = _position(coords, coords_path)
        return _finish("point", (point,), [point])
    if gtype == "MultiPoint":
        points = [
            _position(item, f"{coords_path}[{i}]")
            for i, item in enumerate(_non_empty(coords, coords_path))
        ]
        return _finish("point", tuple(points), points)
    if gtype == "LineString":
        line = _line(coords, coords_path)
        return _finish("line", (line,), line)
    if gtype == "MultiLineString":
        lines = [
            _line(item, f"{coords_path}[{i}]")
            for i, item in enumerate(_non_empty(coords, coords_path))
        ]
        return _finish("line", tuple(lines), [p for line in lines for p in line])
    if gtype == "Polygon":
        rings = _polygon(coords, coords_path)
        return _finish("polygon", (rings,), [p for ring in rings for p in ring])
    if gtype == "MultiPolygon":
        polygons = [
            _polygon(item, f"{coords_path}[{i}]")
            for i, item in enumerate(_non_empty(coords, coords_path))
        ]
        points = [p for polygon in polygons for ring in polygon for p in ring]
        return _finish("polygon", tuple(polygons), points)
    raise GeoJSONError("unsupported geometry type", f"{path}.type")


def _finish(kind: Kind, parts: tuple[Part, ...], points: list[Point]) -> _Geometry:
    """Assemble a geometry from its parts and the flat list of their stored points."""
    return _Geometry(kind, parts, bbox_of(points), len(points))


def _position(raw: object, path: str) -> Point:
    """Validate a ``[lon, lat]`` position and project it to unit coordinates."""
    lon, lat = _lonlat(raw, path)
    return lonlat_to_unit(lon, lat)


def _lonlat(raw: object, path: str) -> tuple[float, float]:
    """Validate a ``[lon, lat]`` position in degrees."""
    items = _array(raw, path)
    if len(items) != 2:
        raise GeoJSONError("position must be [lon, lat]", path)
    lon = _number(items[0], f"{path}[0]")
    lat = _number(items[1], f"{path}[1]")
    if not -180.0 <= lon <= 180.0:
        raise GeoJSONError("longitude must be within [-180, 180]", f"{path}[0]")
    if not -90.0 <= lat <= 90.0:
        raise GeoJSONError("latitude must be within [-90, 90]", f"{path}[1]")
    return lon, lat


def _line(raw: object, path: str) -> Line:
    """Validate a line of at least two positions."""
    items = _array(raw, path)
    if len(items) < 2:
        raise GeoJSONError("line needs at least 2 positions", path)
    return [_position(item, f"{path}[{i}]") for i, item in enumerate(items)]


def _polygon(raw: object, path: str) -> Polygon:
    """Validate a polygon: at least one ring, the exterior first."""
    items = _non_empty(raw, path)
    return [_ring(item, f"{path}[{i}]") for i, item in enumerate(items)]


def _ring(raw: object, path: str) -> Ring:
    """Validate a closed ring of at least four positions.

    The closing position is checked and then dropped, since rings are closed
    implicitly internally.
    """
    items = _array(raw, path)
    if len(items) < 4:
        raise GeoJSONError("ring needs at least 4 positions", path)
    lonlats = [_lonlat(item, f"{path}[{i}]") for i, item in enumerate(items)]
    if lonlats[0] != lonlats[-1]:
        raise GeoJSONError(
            "ring must be closed: the last position must equal the first",
            f"{path}[{len(items) - 1}]",
        )
    return [lonlat_to_unit(lon, lat) for lon, lat in lonlats[:-1]]


def _properties(raw: object, path: str, limits: Limits) -> dict[str, Scalar]:
    """Validate the ``properties`` member; ``null`` yields no properties."""
    if raw is None:
        return {}
    member = _object(raw, path)
    if len(member) > limits.max_properties:
        raise GeoJSONError(f"more than {limits.max_properties} properties", path)
    props: dict[str, Scalar] = {}
    for key, value in member.items():
        if len(key) > limits.max_key_length:
            raise GeoJSONError(f"key longer than {limits.max_key_length} characters", path)
        _check_text(key, path)
        if value is None:
            continue
        props[key] = _scalar(value, f"{path}.{key}", limits)
    return props


def _scalar(raw: object, path: str, limits: Limits) -> Scalar:
    """Validate a property value: a string, number or boolean."""
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, int):
        _check_int64(raw, path)
        return raw
    if isinstance(raw, float):
        _check_finite(raw, path)
        return raw
    if isinstance(raw, str):
        if len(raw) > limits.max_string_length:
            raise GeoJSONError(f"string longer than {limits.max_string_length} characters", path)
        _check_text(raw, path)
        return raw
    raise GeoJSONError("nested values are not allowed in properties", path)


def _number(raw: object, path: str) -> float:
    """Validate a finite JSON number and return it as a float."""
    if isinstance(raw, bool):
        raise GeoJSONError("boolean is not a number", path)
    if isinstance(raw, int):
        _check_int64(raw, path)
        return float(raw)
    if isinstance(raw, float):
        _check_finite(raw, path)
        return raw
    raise GeoJSONError("expected a number", path)


def _object(raw: object, path: str) -> dict[str, object]:
    """Return ``raw`` as a JSON object or raise."""
    if not isinstance(raw, dict):
        raise GeoJSONError("expected an object", path)
    return raw


def _array(raw: object, path: str) -> list[object]:
    """Return ``raw`` as a JSON array or raise."""
    if not isinstance(raw, list):
        raise GeoJSONError("expected an array", path)
    return raw


def _non_empty(raw: object, path: str) -> list[object]:
    """Return ``raw`` as a non-empty JSON array or raise."""
    items = _array(raw, path)
    if not items:
        raise GeoJSONError("expected at least one entry", path)
    return items


def _check_int64(value: int, path: str) -> None:
    """Reject integers outside the signed 64-bit range."""
    if not _INT64_MIN <= value <= _INT64_MAX:
        raise GeoJSONError("integer outside the int64 range", path)


def _check_finite(value: float, path: str) -> None:
    """Reject NaN and infinities, including overflowed literals such as ``1e400``."""
    if not math.isfinite(value):
        raise GeoJSONError("number must be finite", path)


def _check_text(text: str, path: str) -> None:
    """Reject strings that cannot be encoded as UTF-8 (unpaired surrogates)."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise GeoJSONError("text is not valid Unicode", path) from exc
