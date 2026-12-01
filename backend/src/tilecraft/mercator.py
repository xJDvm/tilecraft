"""Spherical Web Mercator projection (EPSG:3857).

Longitude and latitude in degrees are mapped to world coordinates in meters
and, from there, to normalized unit coordinates ``u, v`` in ``[0, 1]`` where
``u`` grows eastward and ``v`` grows southward, matching the tile grid.
"""

import math

R = 6378137.0
"""Sphere radius used by EPSG:3857, in meters."""

MAX_LAT = 85.0511287798066
"""Latitude (degrees) at which the projected square is closed; clamp limit."""

_WORLD_SIZE = 2.0 * math.pi * R


def _check_finite(lon: float, lat: float) -> None:
    if not (math.isfinite(lon) and math.isfinite(lat)):
        raise ValueError(f"coordinates must be finite, got lon={lon!r} lat={lat!r}")
    if not -180.0 <= lon <= 180.0:
        raise ValueError(f"longitude must be within [-180, 180], got {lon!r}")


def lonlat_to_world(lon: float, lat: float) -> tuple[float, float]:
    """Project degrees to Web Mercator meters.

    Latitude is clamped to ``[-MAX_LAT, MAX_LAT]``. Longitude must lie in
    ``[-180, 180]``.

    Raises:
        ValueError: if a coordinate is not finite or longitude is out of range.
    """
    _check_finite(lon, lat)
    clamped = min(max(lat, -MAX_LAT), MAX_LAT)
    x = R * math.radians(lon)
    y = R * math.log(math.tan(math.pi / 4.0 + math.radians(clamped) / 2.0))
    return x, y


def world_to_lonlat(x: float, y: float) -> tuple[float, float]:
    """Inverse of :func:`lonlat_to_world`, returning ``(lon, lat)`` in degrees."""
    lon = math.degrees(x / R)
    lat = math.degrees(2.0 * math.atan(math.exp(y / R)) - math.pi / 2.0)
    return lon, lat


def lonlat_to_unit(lon: float, lat: float) -> tuple[float, float]:
    """Project degrees to normalized ``(u, v)`` in ``[0, 1]`` (v grows southward).

    Raises:
        ValueError: under the same conditions as :func:`lonlat_to_world`.
    """
    x, y = lonlat_to_world(lon, lat)
    u = x / _WORLD_SIZE + 0.5
    v = 0.5 - y / _WORLD_SIZE
    # Floating-point round-off can overshoot the edges by one ulp.
    return min(max(u, 0.0), 1.0), min(max(v, 0.0), 1.0)


def unit_to_lonlat(u: float, v: float) -> tuple[float, float]:
    """Inverse of :func:`lonlat_to_unit`, returning ``(lon, lat)`` in degrees."""
    x = (u - 0.5) * _WORLD_SIZE
    y = (0.5 - v) * _WORLD_SIZE
    return world_to_lonlat(x, y)
