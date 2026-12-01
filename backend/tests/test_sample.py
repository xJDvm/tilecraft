"""Tests for the deterministic synthetic sample dataset."""

from __future__ import annotations

import json
from collections import Counter
from typing import Any

from hypothesis import given, settings
from hypothesis import strategies as st

from tilecraft.geojson import load_geojson
from tilecraft.sample import generate_sample

Point = tuple[float, float]


def _encode(seed: int) -> bytes:
    """Serialize the sample for ``seed`` the way a file on disk would hold it."""
    return json.dumps(generate_sample(seed), separators=(",", ":")).encode()


def _rings(doc: dict[str, Any]) -> list[list[list[float]]]:
    """Return every polygon ring of the document."""
    rings: list[list[list[float]]] = []
    for feature in doc["features"]:
        geometry = feature["geometry"]
        if geometry["type"] == "Polygon":
            rings.extend(geometry["coordinates"])
    return rings


def _area(ring: list[list[float]]) -> float:
    """Return the signed shoelace area of a closed ring."""
    total = 0.0
    for (x0, y0), (x1, y1) in zip(ring, ring[1:], strict=False):
        total += x0 * y1 - x1 * y0
    return total / 2


def _inside(point: Point, ring: list[list[float]]) -> bool:
    """Return whether ``point`` lies inside a closed ring (even-odd rule)."""
    x, y = point
    inside = False
    for (x0, y0), (x1, y1) in zip(ring, ring[1:], strict=False):
        if (y0 > y) != (y1 > y):
            crossing = x0 + (y - y0) * (x1 - x0) / (y1 - y0)
            if x < crossing:
                inside = not inside
    return inside


def test_same_seed_gives_identical_bytes() -> None:
    assert _encode(42) == _encode(42)


def test_default_seed_is_42() -> None:
    assert generate_sample() == generate_sample(42)


def test_different_seeds_give_different_output() -> None:
    assert _encode(1) != _encode(2)


def test_loader_accepts_output() -> None:
    doc = json.loads(_encode(42))
    dataset = load_geojson(_encode(42))
    assert len(dataset.features) == len(doc["features"])


def test_composition_matches_design() -> None:
    doc = generate_sample(42)
    kinds = Counter(f["properties"]["kind"] for f in doc["features"])
    assert set(kinds) == {"island", "lake", "road", "town"}
    assert kinds["island"] == 12
    assert 1 <= kinds["lake"] <= kinds["island"]
    assert 24 <= kinds["town"] <= 36
    # Each island with n towns gets n - 1 roads between consecutive towns.
    assert kinds["road"] == kinds["town"] - kinds["island"]


def test_lakes_are_holes_of_their_island() -> None:
    doc = generate_sample(42)
    islands = [f["geometry"]["coordinates"] for f in doc["features"] if _is_island(f)]
    lakes = [f["geometry"]["coordinates"][0] for f in doc["features"] if _is_lake(f)]
    holes = [rings[1] for rings in islands if len(rings) == 2]
    assert holes == lakes
    for shore, hole in (rings for rings in islands if len(rings) == 2):
        assert all(_inside((x, y), shore) for x, y in hole[:-1])


def test_towns_and_roads_lie_on_land() -> None:
    doc = generate_sample(42)
    shores = [f["geometry"]["coordinates"][0] for f in doc["features"] if _is_island(f)]
    for feature in doc["features"]:
        kind = feature["properties"]["kind"]
        if kind == "town":
            points = [feature["geometry"]["coordinates"]]
        elif kind == "road":
            points = feature["geometry"]["coordinates"]
        else:
            continue
        for x, y in points:
            assert any(_inside((x, y), shore) for shore in shores)


def _is_island(feature: dict[str, Any]) -> bool:
    """Return whether a feature is an island polygon."""
    return feature["properties"]["kind"] == "island"


def _is_lake(feature: dict[str, Any]) -> bool:
    """Return whether a feature is a lake polygon."""
    return feature["properties"]["kind"] == "lake"


def test_towns_have_names_and_populations() -> None:
    doc = generate_sample(42)
    names: list[str] = []
    for feature in doc["features"]:
        props = feature["properties"]
        assert isinstance(props["name"], str) and props["name"]
        names.append(props["name"])
        if props["kind"] == "town":
            population = props["population"]
            assert type(population) is int
            assert population > 0
        else:
            assert "population" not in props
    assert len(names) == len(set(names))


def test_coordinates_inside_archipelago_box() -> None:
    doc = generate_sample(42)
    for feature in doc["features"]:
        for ring in _nested_positions(feature["geometry"]["coordinates"]):
            lon, lat = ring
            assert 0.0 <= lon <= 20.0
            assert 30.0 <= lat <= 45.0


def test_rings_closed_and_non_degenerate() -> None:
    doc = generate_sample(42)
    rings = _rings(doc)
    assert rings
    for ring in rings:
        assert len(ring) >= 4
        assert ring[0] == ring[-1]
        assert len({tuple(p) for p in ring}) >= 3
        assert abs(_area(ring)) > 1e-6


def test_lines_have_at_least_two_positions() -> None:
    doc = generate_sample(42)
    for feature in doc["features"]:
        if feature["geometry"]["type"] == "LineString":
            assert len(feature["geometry"]["coordinates"]) >= 2


@settings(max_examples=40, deadline=None)
@given(seed=st.integers(min_value=0, max_value=2**63 - 1))
def test_every_seed_yields_valid_geometry(seed: int) -> None:
    data = _encode(seed)
    dataset = load_geojson(data)
    assert len(dataset.features) > 0
    for ring in _rings(json.loads(data)):
        assert ring[0] == ring[-1]
        assert abs(_area(ring)) > 1e-6


def _nested_positions(coords: Any) -> list[list[float]]:
    """Flatten nested coordinate arrays down to their ``[lon, lat]`` positions."""
    if coords and isinstance(coords[0], (int, float)):
        return [coords]
    positions: list[list[float]] = []
    for item in coords:
        positions.extend(_nested_positions(item))
    return positions
