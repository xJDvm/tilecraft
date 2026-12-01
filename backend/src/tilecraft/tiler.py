"""Render one tile: select features, clip, simplify, quantize and encode them.

For a tile at zoom ``z`` the pipeline is:

1. query the dataset's quadtree with the tile rectangle grown by the buffer;
2. clip each candidate to that buffered rectangle, in unit coordinates;
3. simplify with a tolerance of ``tolerance_px`` screen pixels at this zoom;
4. quantize to the integer tile grid and encode one MVT layer.

Per-tile budgets bound the work. Once ``max_features`` candidates or
``max_vertices`` stored vertices have been considered, the scan stops and the
result is marked ``truncated``; nothing is raised for an over-budget tile.
"""

from __future__ import annotations

import math
import time
from dataclasses import asdict, dataclass
from typing import cast

from tilecraft.geojson import Dataset, Feature, Polygon
from tilecraft.geometry import (
    BBox,
    Line,
    Point,
    Ring,
    clip_line,
    clip_polygon,
    simplify,
    simplify_ring,
)
from tilecraft.mvt import DEFAULT_EXTENT, MvtFeature, encode_tile
from tilecraft.tiles import TileId, tile_bounds

LAYER_NAME = "features"
"""Name of the single MVT layer every tile carries."""

_MAX_EXTENT = 1 << 16
_MAX_BUFFER = 1 << 16

TilePoint = tuple[int, int]
"""Integer tile coordinates ``(x, y)`` with y growing downwards."""

_Piece = tuple[tuple[TilePoint, ...], ...]
"""One geometry of a feature in tile coordinates: a tuple of parts (rings or lines)."""


@dataclass(frozen=True, slots=True)
class TileStats:
    """Work and output counters for one rendered tile.

    Attributes:
        features_in: Candidate features considered within the budget.
        features_out: Considered features that keep geometry after clipping and
            simplification.
        vertices_in: Stored vertices of the considered features.
        vertices_out: Vertices written into the tile, after quantization and
            before the encoder removes consecutive duplicates.
        bytes: Length of the encoded tile.
        elapsed_ms: Wall-clock time spent rendering, in milliseconds.
        truncated: True when a feature or vertex budget stopped the scan early.
    """

    features_in: int
    features_out: int
    vertices_in: int
    vertices_out: int
    bytes: int
    elapsed_ms: float
    truncated: bool

    def to_dict(self) -> dict[str, int | float | bool]:
        """Return the counters as a JSON-ready mapping keyed by field name."""
        return asdict(self)


@dataclass(frozen=True, slots=True)
class TileResult:
    """An encoded tile together with the statistics of rendering it.

    Attributes:
        data: The MVT ``Tile`` message. Empty (zero-length) when the tile holds
            no geometry.
        stats: Counters for this render.
    """

    data: bytes
    stats: TileStats


@dataclass(frozen=True, slots=True)
class _Frame:
    """Coordinate frame of one tile.

    Attributes:
        origin: Normalized ``(u0, v0)`` corner of the tile.
        size: Side of the tile in normalized units.
        extent: Tile extent in integer units.
        window: Buffered clip rectangle in normalized units.
        tolerance: Simplification tolerance in normalized units.
    """

    origin: tuple[float, float]
    size: float
    extent: int
    window: BBox
    tolerance: float

    def to_tile(self, point: Point) -> TilePoint:
        """Quantize a normalized point onto the integer tile grid."""
        u, v = point
        scale = self.extent / self.size
        return (
            round((u - self.origin[0]) * scale),
            round((v - self.origin[1]) * scale),
        )


class Tiler:
    """Renders tiles of one dataset as Mapbox Vector Tiles.

    Args:
        dataset: The validated dataset to render.
        extent: Integer tile extent, between 1 and 65536.
        buffer: Margin around the tile, in extent units, kept so that lines and
            polygons continue across tile edges. Between 0 and 65536.
        tolerance_px: Simplification tolerance in extent units of the tile;
            a finite value ``>= 0``. Zero keeps every vertex.
        max_features: Maximum number of candidate features considered per tile.
        max_vertices: Maximum number of stored vertices considered per tile.

    Raises:
        ValueError: If one of the settings is outside its range.
    """

    def __init__(
        self,
        dataset: Dataset,
        extent: int = DEFAULT_EXTENT,
        buffer: int = 64,
        tolerance_px: float = 1.0,
        max_features: int = 20_000,
        max_vertices: int = 200_000,
    ) -> None:
        if not 1 <= extent <= _MAX_EXTENT:
            raise ValueError(f"extent must be within [1, {_MAX_EXTENT}], got {extent}")
        if not 0 <= buffer <= _MAX_BUFFER:
            raise ValueError(f"buffer must be within [0, {_MAX_BUFFER}], got {buffer}")
        if not 0.0 <= tolerance_px < math.inf:
            raise ValueError(f"tolerance_px must be finite and >= 0, got {tolerance_px!r}")
        if max_features < 0:
            raise ValueError(f"max_features must be >= 0, got {max_features}")
        if max_vertices < 0:
            raise ValueError(f"max_vertices must be >= 0, got {max_vertices}")
        self._dataset = dataset
        self._extent = extent
        self._buffer = buffer
        self._tolerance_px = tolerance_px
        self._max_features = max_features
        self._max_vertices = max_vertices

    def render(self, tile: TileId) -> TileResult:
        """Render ``tile`` and return its MVT bytes and statistics.

        Features whose geometry vanishes inside the buffered tile are left out.
        A polygon feature with several polygons yields one MVT feature per
        polygon, because the MVT encoder reads every ring after the first as a
        hole; only the first of them carries the feature id.
        """
        started = time.perf_counter()
        u0, v0, u1, v1 = tile_bounds(tile)
        size = u1 - u0
        margin = self._buffer * size / self._extent
        frame = _Frame(
            origin=(u0, v0),
            size=size,
            extent=self._extent,
            window=(u0 - margin, v0 - margin, u1 + margin, v1 + margin),
            tolerance=self._tolerance_px * size / self._extent,
        )

        encoded: list[MvtFeature] = []
        features_in = features_out = vertices_in = vertices_out = 0
        truncated = False
        for feature_id in self._dataset.index.query(frame.window):
            feature = self._dataset.features[feature_id]
            count = _stored_vertices(feature)
            if features_in >= self._max_features or vertices_in + count > self._max_vertices:
                truncated = True
                break
            features_in += 1
            vertices_in += count
            pieces = _clip_feature(feature, frame)
            if not pieces:
                continue
            features_out += 1
            for index, piece in enumerate(pieces):
                vertices_out += sum(len(part) for part in piece)
                encoded.append(
                    MvtFeature(
                        id=feature.id if index == 0 else None,
                        kind=feature.kind,
                        parts=piece,
                        props=feature.props,
                    )
                )

        data = encode_tile(LAYER_NAME, encoded, self._extent) if encoded else b""
        stats = TileStats(
            features_in=features_in,
            features_out=features_out,
            vertices_in=vertices_in,
            vertices_out=vertices_out,
            bytes=len(data),
            elapsed_ms=(time.perf_counter() - started) * 1000.0,
            truncated=truncated,
        )
        return TileResult(data=data, stats=stats)


def _stored_vertices(feature: Feature) -> int:
    """Return the number of stored vertices of ``feature``."""
    if feature.kind == "point":
        return len(feature.parts)
    if feature.kind == "line":
        return sum(len(cast(Line, part)) for part in feature.parts)
    return sum(len(ring) for polygon in feature.parts for ring in cast(Polygon, polygon))


def _inside(point: Point, rect: BBox) -> bool:
    """Return True if ``point`` lies in the closed rectangle ``rect``."""
    return rect[0] <= point[0] <= rect[2] and rect[1] <= point[1] <= rect[3]


def _clip_feature(feature: Feature, frame: _Frame) -> list[_Piece]:
    """Clip and simplify ``feature`` for ``frame``; return its surviving pieces.

    Points are kept when inside the buffered window and form one piece. Lines
    form one piece holding their surviving parts. Each polygon of the feature
    becomes its own piece. An empty list means nothing is left.
    """
    if feature.kind == "point":
        points = [cast(Point, part) for part in feature.parts]
        inside = [p for p in points if _inside(p, frame.window)]
        return [(tuple(frame.to_tile(p) for p in inside),)] if inside else []
    if feature.kind == "line":
        parts = tuple(
            tuple(frame.to_tile(p) for p in simplify(part, frame.tolerance))
            for line in feature.parts
            for part in clip_line(cast(Line, line), frame.window)
        )
        return [parts] if parts else []
    pieces: list[_Piece] = []
    for polygon in feature.parts:
        rings = _polygon_rings(cast(Polygon, polygon), frame)
        if rings:
            pieces.append(tuple(tuple(frame.to_tile(p) for p in ring) for ring in rings))
    return pieces


def _polygon_rings(polygon: Polygon, frame: _Frame) -> list[Ring]:
    """Clip and simplify one polygon; empty when its exterior vanishes.

    Holes that vanish after clipping or simplification are dropped.
    """
    clipped = clip_polygon(polygon, frame.window)
    if not clipped:
        return []
    exterior = simplify_ring(clipped[0], frame.tolerance)
    if not exterior:
        return []
    holes = (simplify_ring(hole, frame.tolerance) for hole in clipped[1:])
    return [exterior, *(hole for hole in holes if hole)]
