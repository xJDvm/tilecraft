"""Tile addressing on the Web Mercator grid.

At zoom ``z`` the unit square is cut into ``2**z`` by ``2**z`` tiles. Tile
``(x, y)`` covers ``[x / n, (x + 1) / n] x [y / n, (y + 1) / n]`` in normalized
coordinates, where ``n = 2**z``.
"""

import math
from dataclasses import dataclass

MAX_ZOOM = 14
"""Highest zoom level served; zoom 0 is a single tile covering the world."""

Bounds = tuple[float, float, float, float]
"""Normalized rectangle ``(u0, v0, u1, v1)`` with ``u0 <= u1`` and ``v0 <= v1``."""


def _check_zoom(z: int) -> None:
    if not 0 <= z <= MAX_ZOOM:
        raise ValueError(f"zoom must be within [0, {MAX_ZOOM}], got {z}")


@dataclass(frozen=True, slots=True)
class TileId:
    """Address of a tile ``z/x/y``, validated on construction.

    Raises:
        ValueError: if ``z`` is outside ``[0, MAX_ZOOM]`` or ``x`` or ``y``
            is outside ``[0, 2**z)``.
    """

    z: int
    x: int
    y: int

    def __post_init__(self) -> None:
        _check_zoom(self.z)
        n = 1 << self.z
        if not 0 <= self.x < n:
            raise ValueError(f"x must be within [0, {n}) at zoom {self.z}, got {self.x}")
        if not 0 <= self.y < n:
            raise ValueError(f"y must be within [0, {n}) at zoom {self.z}, got {self.y}")


def tile_bounds(tile: TileId) -> Bounds:
    """Return the normalized bounds ``(u0, v0, u1, v1)`` of ``tile``."""
    size = 1.0 / (1 << tile.z)
    u0 = tile.x * size
    v0 = tile.y * size
    return u0, v0, u0 + size, v0 + size


def _check_unit(name: str, value: float) -> None:
    if not 0.0 <= value <= 1.0:
        raise ValueError(f"{name} must be within [0, 1], got {value!r}")


def tile_for_unit(u: float, v: float, z: int) -> TileId:
    """Return the tile at zoom ``z`` containing the normalized point ``(u, v)``.

    Points on a shared edge belong to the tile on the east or south side; the
    right and bottom edges of the unit square belong to the last tile.

    Raises:
        ValueError: if ``z`` is out of range or ``u``/``v`` are not in ``[0, 1]``.
    """
    _check_zoom(z)
    _check_unit("u", u)
    _check_unit("v", v)
    n = 1 << z
    return TileId(z, min(math.floor(u * n), n - 1), min(math.floor(v * n), n - 1))


def tiles_for_bbox(bbox: Bounds, z: int) -> list[TileId]:
    """Return every tile at zoom ``z`` that touches the normalized rectangle ``bbox``.

    Tiles that merely share an edge with the rectangle are included, so the
    result always covers the rectangle's corners. Tiles are returned in
    row-major order (by ``y``, then by ``x``).

    Raises:
        ValueError: if ``z`` is out of range, or ``bbox`` is not ordered or
            leaves the unit square.
    """
    _check_zoom(z)
    u0, v0, u1, v1 = bbox
    _check_unit("u0", u0)
    _check_unit("v0", v0)
    _check_unit("u1", u1)
    _check_unit("v1", v1)
    if u0 > u1 or v0 > v1:
        raise ValueError(f"bbox must be ordered (min <= max), got {bbox!r}")
    n = 1 << z
    x0 = min(math.floor(u0 * n), n - 1)
    x1 = min(math.floor(u1 * n), n - 1)
    y0 = min(math.floor(v0 * n), n - 1)
    y1 = min(math.floor(v1 * n), n - 1)
    return [TileId(z, x, y) for y in range(y0, y1 + 1) for x in range(x0, x1 + 1)]
