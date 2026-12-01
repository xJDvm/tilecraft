"""Deterministic synthetic dataset: an invented archipelago as GeoJSON.

Twelve islands sit on a jittered 4 by 3 grid covering lon 0..20 and lat 30..45.
Each island is a star-shaped polygon with noisy radii, and half of them carry a
lake as a hole. Towns sit on the land, and roads link consecutive towns of the
same island. Every random choice comes from one ``random.Random(seed)``, so a
seed fixes the output exactly. Nothing here is real geography.
"""

from __future__ import annotations

import math
import random
from typing import Any

Position = list[float]
"""A ``[lon, lat]`` position in degrees."""

Ring = list[Position]
"""A closed ring: the first position is repeated as the last one."""

_COLUMNS = 4
_ROWS = 3
_CELL = 5.0
"""Side of one grid cell in degrees."""
_LON_MIN = 0.0
_LAT_MIN = 30.0
_CENTER_JITTER = 0.6
"""Maximum shift of an island centre from its cell centre, in degrees."""
_ISLAND_RADIUS = (0.8, 1.6)
"""Range of the nominal island radius in degrees."""
_VERTEX_NOISE = (0.75, 1.0)
"""Each vertex sits at this fraction of the nominal radius."""
_TOWN_RADIUS = 0.6
"""Towns sit at this fraction of the island radius: inside the shore, outside any lake."""
_LAKE_RADIUS = 0.2
"""Lake radius as a fraction of the island radius."""
_LAKE_OFFSET = 0.3
"""Maximum lake centre offset as a fraction of the island radius."""
_SHORE_VERTICES = (12, 20)
_LAKE_VERTICES = (8, 12)
_TOWNS_PER_ISLAND = (2, 3)
_POPULATION = (120, 90_000)
_PRECISION = 6
"""Decimal places kept for coordinates."""
_CONSONANTS = "bdfgklmnprstvz"
_VOWELS = "aeiou"


def generate_sample(seed: int = 42) -> dict[str, Any]:
    """Build the sample archipelago as a GeoJSON ``FeatureCollection``.

    Args:
        seed: Seed of the random generator. The same seed gives the same document.

    Returns:
        A JSON-compatible dict. Every feature has ``properties.kind``, one of
        ``island``, ``lake``, ``road`` or ``town``, and ``properties.name``. Towns
        also carry an integer ``population``. Each island polygon lists its lake,
        if any, as a hole; the lake is also emitted as its own ``lake`` feature.
    """
    rng = random.Random(seed)
    used_names: set[str] = set()
    features: list[dict[str, Any]] = []
    for row in range(_ROWS):
        for col in range(_COLUMNS):
            _add_island(rng, used_names, features, col, row)
    return {"type": "FeatureCollection", "features": features}


def _add_island(
    rng: random.Random,
    used_names: set[str],
    features: list[dict[str, Any]],
    col: int,
    row: int,
) -> None:
    """Append one island with its optional lake, towns and roads to ``features``."""
    cx = _LON_MIN + (col + 0.5) * _CELL + rng.uniform(-_CENTER_JITTER, _CENTER_JITTER)
    cy = _LAT_MIN + (row + 0.5) * _CELL + rng.uniform(-_CENTER_JITTER, _CENTER_JITTER)
    radius = rng.uniform(*_ISLAND_RADIUS)
    island_name = _make_name(rng, used_names)

    shore = _ring(rng, cx, cy, radius, rng.randint(*_SHORE_VERTICES))
    rings = [shore]
    lake: Ring | None = None
    if rng.random() < 0.5:
        offset = rng.uniform(0.0, _LAKE_OFFSET * radius)
        angle = rng.uniform(0.0, 2 * math.pi)
        lake = _ring(
            rng,
            cx + offset * math.cos(angle),
            cy + offset * math.sin(angle),
            _LAKE_RADIUS * radius,
            rng.randint(*_LAKE_VERTICES),
        )
        rings.append(lake)
    features.append(_feature("island", island_name, _polygon(rings)))
    if lake is not None:
        lake_name = _make_name(rng, used_names)
        features.append(_feature("lake", lake_name, _polygon([lake])))

    towns = _towns(rng, used_names, cx, cy, radius)
    for name, lon_lat, population in towns:
        point = {"type": "Point", "coordinates": lon_lat}
        features.append(_feature("town", name, point, population=population))
    for (name_a, a, _), (name_b, b, _) in zip(towns, towns[1:], strict=False):
        mid = [
            _round((a[0] + b[0]) / 2 + rng.uniform(-0.02, 0.02)),
            _round((a[1] + b[1]) / 2 + rng.uniform(-0.02, 0.02)),
        ]
        road = {"type": "LineString", "coordinates": [a, mid, b]}
        features.append(_feature("road", f"{name_a} to {name_b} road", road))


def _towns(
    rng: random.Random,
    used_names: set[str],
    cx: float,
    cy: float,
    radius: float,
) -> list[tuple[str, Position, int]]:
    """Place the towns of one island evenly around a circle; return name, position, population."""
    count = rng.randint(*_TOWNS_PER_ISLAND)
    base = rng.uniform(0.0, 2 * math.pi)
    step = 2 * math.pi / count
    towns: list[tuple[str, Position, int]] = []
    for i in range(count):
        angle = base + (i + rng.uniform(-0.25, 0.25)) * step
        distance = _TOWN_RADIUS * radius
        position = _pt(cx + distance * math.cos(angle), cy + distance * math.sin(angle))
        towns.append(
            (_make_name(rng, used_names), position, rng.randint(*_POPULATION)),
        )
    return towns


def _ring(rng: random.Random, cx: float, cy: float, radius: float, vertices: int) -> Ring:
    """Return a closed star-shaped ring around ``(cx, cy)`` with noisy vertex radii.

    Vertex angles stay strictly increasing, so the ring is simple.
    """
    step = 2 * math.pi / vertices
    ring: Ring = []
    for i in range(vertices):
        angle = (i + rng.uniform(-0.3, 0.3)) * step
        distance = radius * rng.uniform(*_VERTEX_NOISE)
        ring.append(_pt(cx + distance * math.cos(angle), cy + distance * math.sin(angle)))
    ring.append(list(ring[0]))
    return ring


def _polygon(rings: list[Ring]) -> dict[str, Any]:
    """Return a GeoJSON ``Polygon`` geometry from its rings, exterior first."""
    return {"type": "Polygon", "coordinates": rings}


def _feature(
    kind: str,
    name: str,
    geometry: dict[str, Any],
    *,
    population: int | None = None,
) -> dict[str, Any]:
    """Return a GeoJSON ``Feature`` with ``kind`` and ``name`` properties."""
    props: dict[str, Any] = {"kind": kind, "name": name}
    if population is not None:
        props["population"] = population
    return {"type": "Feature", "geometry": geometry, "properties": props}


def _make_name(rng: random.Random, used_names: set[str]) -> str:
    """Return a pronounceable, previously unused name made of consonant-vowel syllables."""
    while True:
        syllables = rng.randint(2, 3)
        name = "".join(
            rng.choice(_CONSONANTS) + rng.choice(_VOWELS) for _ in range(syllables)
        ).capitalize()
        if name not in used_names:
            used_names.add(name)
            return name


def _pt(x: float, y: float) -> Position:
    """Return the position ``[x, y]`` rounded to the output precision."""
    return [_round(x), _round(y)]


def _round(value: float) -> float:
    """Round a coordinate to the output precision."""
    return round(value, _PRECISION)
