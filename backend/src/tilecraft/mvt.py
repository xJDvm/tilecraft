"""Mapbox Vector Tile (MVT 2.1) encoder for a single layer.

Geometry arrives already projected to integer tile coordinates. The encoder
removes consecutive duplicate points, drops geometry that collapses, fixes
polygon winding, and writes the protobuf structures through
:class:`tilecraft.pbf.PbfWriter`.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal

from tilecraft.pbf import PbfWriter

__all__ = ["DEFAULT_EXTENT", "MvtFeature", "MvtValue", "encode_tile"]

DEFAULT_EXTENT = 4096
"""Tile extent used when the caller does not choose one (MVT default)."""

MvtValue = str | bool | int | float
"""Attribute value: ``bool``, ``int`` (uint or sint), ``float`` (double) or ``str``."""

Point = tuple[int, int]
"""Integer tile coordinates ``(x, y)`` with y growing downwards."""

Kind = Literal["point", "line", "polygon"]

_MAX_EXTENT = 1 << 16
_MAX_COORD = 1 << 24
_MAX_UINT64 = (1 << 64) - 1
_MIN_INT64 = -(1 << 63)

_TILE_LAYERS = 3
_LAYER_VERSION = 2
_LAYER_VERSION_FIELD = 15
_LAYER_NAME = 1
_LAYER_FEATURES = 2
_LAYER_KEYS = 3
_LAYER_VALUES = 4
_LAYER_EXTENT = 5
_FEATURE_ID = 1
_FEATURE_TAGS = 2
_FEATURE_TYPE = 3
_FEATURE_GEOMETRY = 4
_VALUE_STRING = 1
_VALUE_DOUBLE = 3
_VALUE_UINT = 5
_VALUE_SINT = 6
_VALUE_BOOL = 7

_GEOMETRY_TYPE: dict[Kind, int] = {"point": 1, "line": 2, "polygon": 3}
_MOVE_TO = 1
_LINE_TO = 2
_CLOSE_PATH = 7


@dataclass(frozen=True, slots=True)
class MvtFeature:
    """One feature to encode into a layer.

    ``parts`` is interpreted according to ``kind``:

    * ``point``: every point in every part is emitted as a separate point.
    * ``line``: each part is one linestring; parts with fewer than two distinct
      consecutive points are dropped.
    * ``polygon``: the first part is the exterior ring and the remaining parts
      are holes. A degenerate exterior drops the whole polygon; a degenerate
      hole is dropped on its own.

    Rings may be given open or explicitly closed (last point equal to first).

    Attributes:
        id: Optional unsigned 64-bit feature identifier.
        kind: Geometry type of the feature.
        parts: Coordinates in integer tile units.
        props: Attribute values keyed by name.
    """

    id: int | None
    kind: Kind
    parts: tuple[tuple[Point, ...], ...]
    props: Mapping[str, MvtValue] = field(default_factory=dict)


def encode_tile(
    layer_name: str,
    features: Iterable[MvtFeature],
    extent: int = DEFAULT_EXTENT,
) -> bytes:
    """Encode one MVT layer wrapped in a ``Tile`` message.

    Keys and values are deduplicated in first-seen order. Features whose
    geometry is empty after normalisation are omitted.

    Args:
        layer_name: Name of the layer.
        features: Features in tile coordinates.
        extent: Tile extent, between 1 and 65536.

    Returns:
        The encoded ``Tile`` message.

    Raises:
        ValueError: If the extent, a coordinate, an id or a value is out of range.
        TypeError: If a property value is not of a supported type.
    """
    if not 1 <= extent <= _MAX_EXTENT:
        raise ValueError(f"extent {extent} is outside [1, {_MAX_EXTENT}]")
    keys: dict[str, int] = {}
    values: dict[tuple[type[object], MvtValue], int] = {}
    encoded_features: list[PbfWriter] = []
    for feature in features:
        encoded = _encode_feature(feature, keys, values)
        if encoded is not None:
            encoded_features.append(encoded)

    layer = PbfWriter()
    layer.uint_field(_LAYER_VERSION_FIELD, _LAYER_VERSION)
    layer.string_field(_LAYER_NAME, layer_name)
    for encoded in encoded_features:
        layer.message(_LAYER_FEATURES, encoded)
    for key in keys:
        layer.string_field(_LAYER_KEYS, key)
    for _, value in values:
        layer.message(_LAYER_VALUES, _encode_value(value))
    layer.uint_field(_LAYER_EXTENT, extent)

    tile = PbfWriter()
    tile.message(_TILE_LAYERS, layer)
    return tile.getvalue()


def _encode_feature(
    feature: MvtFeature,
    keys: dict[str, int],
    values: dict[tuple[type[object], MvtValue], int],
) -> PbfWriter | None:
    """Encode one feature, registering its keys and values; None if it is empty."""
    if feature.id is not None and not 0 <= feature.id <= _MAX_UINT64:
        raise ValueError(f"feature id {feature.id} is outside [0, 2**64)")
    commands = _encode_geometry(feature)
    if not commands:
        return None
    writer = PbfWriter()
    if feature.id is not None:
        writer.uint_field(_FEATURE_ID, feature.id)
    tags: list[int] = []
    for name, value in feature.props.items():
        key_index = keys.setdefault(name, len(keys))
        value_key = (type(value), value)
        value_index = values.setdefault(value_key, len(values))
        tags.extend((key_index, value_index))
    writer.packed_uint32(_FEATURE_TAGS, tags)
    writer.uint_field(_FEATURE_TYPE, _GEOMETRY_TYPE[feature.kind])
    writer.packed_uint32(_FEATURE_GEOMETRY, commands)
    return writer


def _encode_value(value: MvtValue) -> PbfWriter:
    """Encode one attribute value as an MVT ``Value`` message."""
    writer = PbfWriter()
    if isinstance(value, bool):
        writer.bool_field(_VALUE_BOOL, value)
    elif isinstance(value, int):
        if value >= 0:
            writer.uint_field(_VALUE_UINT, value)
        else:
            if value < _MIN_INT64:
                raise ValueError(f"integer property {value} is below -2**63")
            writer.sint_field(_VALUE_SINT, value)
    elif isinstance(value, float):
        writer.double_field(_VALUE_DOUBLE, value)
    elif isinstance(value, str):
        writer.string_field(_VALUE_STRING, value)
    else:
        raise TypeError(f"unsupported property value type {type(value).__name__}")
    return writer


def _encode_geometry(feature: MvtFeature) -> list[int]:
    """Return the command stream for ``feature``, or an empty list if it collapses."""
    for part in feature.parts:
        for x, y in part:
            if abs(x) > _MAX_COORD or abs(y) > _MAX_COORD:
                raise ValueError(f"coordinate ({x}, {y}) is outside [-2**24, 2**24]")
    encoder = _CommandEncoder()
    if feature.kind == "point":
        points = [point for part in feature.parts for point in part]
        if points:
            encoder.emit(_MOVE_TO, points)
    elif feature.kind == "line":
        for part in feature.parts:
            line = _dedupe_consecutive(part)
            if len(line) >= 2:
                encoder.emit(_MOVE_TO, line[:1])
                encoder.emit(_LINE_TO, line[1:])
    else:
        for ring in _polygon_rings(feature.parts):
            encoder.emit(_MOVE_TO, ring[:1])
            encoder.emit(_LINE_TO, ring[1:])
            encoder.close()
    return encoder.commands


def _polygon_rings(parts: Sequence[Sequence[Point]]) -> list[list[Point]]:
    """Return the valid open rings of a polygon, exterior first.

    The exterior is wound with positive shoelace area and holes with negative
    area. An empty result means the whole polygon is degenerate.
    """
    if not parts:
        return []
    exterior = _open_ring(parts[0])
    if exterior is None:
        return []
    if _twice_area(exterior) < 0:
        exterior = _reverse_ring(exterior)
    rings = [exterior]
    for part in parts[1:]:
        hole = _open_ring(part)
        if hole is None:
            continue
        if _twice_area(hole) > 0:
            hole = _reverse_ring(hole)
        rings.append(hole)
    return rings


def _open_ring(points: Sequence[Point]) -> list[Point] | None:
    """Normalise a ring to open form; None if it has no area or too few points."""
    ring = _dedupe_consecutive(points)
    while len(ring) > 1 and ring[-1] == ring[0]:
        ring.pop()
    if len(ring) < 3 or _twice_area(ring) == 0:
        return None
    return ring


def _dedupe_consecutive(points: Sequence[Point]) -> list[Point]:
    """Drop each point that equals its predecessor."""
    result: list[Point] = []
    for point in points:
        if not result or result[-1] != point:
            result.append(point)
    return result


def _twice_area(ring: Sequence[Point]) -> int:
    """Twice the signed shoelace area of an open ring (positive for y-down clockwise)."""
    total = 0
    for (x1, y1), (x2, y2) in zip(ring, [*ring[1:], ring[0]], strict=True):
        total += x1 * y2 - x2 * y1
    return total


def _reverse_ring(ring: list[Point]) -> list[Point]:
    """Reverse traversal order while keeping the first point as the start."""
    return [ring[0], *reversed(ring[1:])]


class _CommandEncoder:
    """Builds a geometry command stream with a cursor that persists across commands."""

    def __init__(self) -> None:
        self.commands: list[int] = []
        self._x = 0
        self._y = 0

    def emit(self, command: int, points: Sequence[Point]) -> None:
        """Append ``command`` with ``points`` as zigzag deltas from the cursor."""
        if not points:
            return
        self.commands.append((command & 0x7) | (len(points) << 3))
        for x, y in points:
            self.commands.append(PbfWriter.zigzag32(x - self._x))
            self.commands.append(PbfWriter.zigzag32(y - self._y))
            self._x, self._y = x, y

    def close(self) -> None:
        """Append a ClosePath command; the cursor is unchanged."""
        self.commands.append((_CLOSE_PATH & 0x7) | (1 << 3))
