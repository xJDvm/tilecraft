"""HTTP tests of the tile server: metadata, tiles, limits, caching, CORS and ETags."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tilecraft.config import Settings
from tilecraft.geojson import Dataset, load_geojson
from tilecraft.pbf import PbfReader
from tilecraft.server import MVT_MEDIA_TYPE, create_app

ALLOWED_ORIGIN = "http://allowed.test"
OTHER_ORIGIN = "http://intruder.test"
BOUNDS = (-10.0, -10.0, 10.0, 10.0)
"""Lon/lat rectangle covered by the test dataset: west, south, east, north."""


# ---------------------------------------------------------------------------
# Minimal MVT decoder, local to these tests.
# ---------------------------------------------------------------------------


@dataclass
class _DecodedLayer:
    """The name of one layer and the geometry type of each of its features."""

    name: str = ""
    geometry_types: list[int] = field(default_factory=list)


def _decode_tile(data: bytes) -> list[_DecodedLayer]:
    """Decode the layers of an MVT ``Tile`` and the geometry type of each feature."""
    layers: list[_DecodedLayer] = []
    for number, _wire, raw in PbfReader(data):
        if number == 3 and isinstance(raw, bytes):
            layers.append(_decode_layer(raw))
    return layers


def _decode_layer(data: bytes) -> _DecodedLayer:
    layer = _DecodedLayer()
    for number, _wire, raw in PbfReader(data):
        if number == 1 and isinstance(raw, bytes):
            layer.name = raw.decode("utf-8")
        elif number == 2 and isinstance(raw, bytes):
            layer.geometry_types.append(_geometry_type(raw))
    return layer


def _geometry_type(feature: bytes) -> int:
    for number, _wire, raw in PbfReader(feature):
        if number == 3 and isinstance(raw, int):
            return raw
    raise AssertionError("feature without geometry type")


# ---------------------------------------------------------------------------
# Fixtures and helpers.
# ---------------------------------------------------------------------------


def _dataset() -> Dataset:
    """A square polygon spanning ``BOUNDS`` and one point inside it."""
    square = [[-10.0, -10.0], [10.0, -10.0], [10.0, 10.0], [-10.0, 10.0], [-10.0, -10.0]]
    document: dict[str, Any] = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {"type": "Polygon", "coordinates": [square]},
                "properties": {"name": "square"},
            },
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [0.0, 0.0]},
                "properties": {"name": "centre"},
            },
        ],
    }
    return load_geojson(json.dumps(document).encode())


@pytest.fixture
def dataset() -> Dataset:
    return _dataset()


@pytest.fixture
def client(dataset: Dataset) -> TestClient:
    settings = Settings(cors_origins=(ALLOWED_ORIGIN,))
    return TestClient(create_app(settings, dataset=dataset))


def _app(dataset: Dataset, **overrides: Any) -> FastAPI:
    return create_app(Settings(cors_origins=(ALLOWED_ORIGIN,), **overrides), dataset=dataset)


# ---------------------------------------------------------------------------
# /meta
# ---------------------------------------------------------------------------


def test_meta_describes_the_dataset(client: TestClient, dataset: Dataset) -> None:
    response = client.get("/meta")
    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "sample"
    assert body["features"] == len(dataset.features) == 2
    assert body["vertices"] == dataset.vertices
    assert body["version"] == dataset.version
    assert body["minzoom"] == 0
    assert body["maxzoom"] == 14
    assert body["bounds"] == pytest.approx(list(BOUNDS), abs=1e-9)


def test_healthz_reports_ok(client: TestClient) -> None:
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


# ---------------------------------------------------------------------------
# Tiles: content, headers and cache.
# ---------------------------------------------------------------------------


def test_zoom_zero_tile_is_a_decodable_mvt(client: TestClient) -> None:
    response = client.get("/tiles/0/0/0.mvt")
    assert response.status_code == 200
    assert response.headers["content-type"] == MVT_MEDIA_TYPE
    layers = _decode_tile(response.content)
    assert len(layers) == 1
    assert layers[0].name
    assert len(layers[0].geometry_types) == int(response.headers["X-Tile-Features"])
    assert set(layers[0].geometry_types) <= {1, 2, 3}


def test_tile_carries_cache_and_render_headers(client: TestClient) -> None:
    response = client.get("/tiles/0/0/0.mvt")
    assert response.headers["Cache-Control"] == "public, max-age=60"
    assert response.headers["X-Tile-Truncated"] == "false"
    assert int(response.headers["X-Tile-Vertices"]) > 0
    assert float(response.headers["X-Tile-Ms"]) >= 0.0


def test_second_request_for_the_same_tile_is_a_cache_hit(client: TestClient) -> None:
    first = client.get("/tiles/0/0/0.mvt")
    second = client.get("/tiles/0/0/0.mvt")
    assert first.headers["X-Tile-Cache"] == "miss"
    assert second.headers["X-Tile-Cache"] == "hit"
    assert second.content == first.content


def test_cache_disabled_renders_every_request(dataset: Dataset) -> None:
    with TestClient(_app(dataset, cache_bytes=0)) as client:
        first = client.get("/tiles/0/0/0.mvt")
        second = client.get("/tiles/0/0/0.mvt")
    assert first.headers["X-Tile-Cache"] == "miss"
    assert second.headers["X-Tile-Cache"] == "miss"
    assert second.content == first.content


def test_etag_is_stable_across_identical_requests(client: TestClient, dataset: Dataset) -> None:
    first = client.get("/tiles/0/0/0.mvt")
    second = client.get("/tiles/0/0/0.mvt")
    assert first.headers["ETag"] == second.headers["ETag"] == f'"{dataset.version}-0-0-0"'


def test_etag_differs_between_tiles(client: TestClient) -> None:
    assert (
        client.get("/tiles/1/0/0.mvt").headers["ETag"]
        != client.get("/tiles/1/1/0.mvt").headers["ETag"]
    )


# ---------------------------------------------------------------------------
# Tiles: address validation.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "/tiles/15/0/0.mvt",
        "/tiles/1/2/0.mvt",
        "/tiles/1/0/2.mvt",
        "/tiles/0/1/0.mvt",
        "/tiles/1/-1/0.mvt",
        "/tiles/0/0/-1.mvt",
        "/tiles/1/0/2/stats",
        "/tiles/15/0/0/stats",
    ],
)
def test_out_of_grid_addresses_are_404_json(client: TestClient, path: str) -> None:
    response = client.get(path)
    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/json")
    assert response.json()["error"]


@pytest.mark.parametrize(
    "path",
    [
        "/tiles/0/abc/0.mvt",
        "/tiles/abc/0/0.mvt",
        "/tiles/0/0/abc.mvt",
        "/tiles/0/0/abc/stats",
        "/tiles/0/1.5/0.mvt",
    ],
)
def test_non_integer_addresses_are_422(client: TestClient, path: str) -> None:
    assert client.get(path).status_code == 422


# ---------------------------------------------------------------------------
# /stats.
# ---------------------------------------------------------------------------


def test_stats_matches_the_tile_headers(client: TestClient) -> None:
    tile = client.get("/tiles/0/0/0.mvt")
    stats = client.get("/tiles/0/0/0/stats")
    assert stats.status_code == 200
    body = stats.json()
    assert body["features_out"] == int(tile.headers["X-Tile-Features"])
    assert body["vertices_out"] == int(tile.headers["X-Tile-Vertices"])
    assert body["truncated"] is False
    assert body["bytes"] == len(tile.content)


def test_stats_lists_every_counter(client: TestClient) -> None:
    body = client.get("/tiles/0/0/0/stats").json()
    assert set(body) == {
        "features_in",
        "features_out",
        "vertices_in",
        "vertices_out",
        "bytes",
        "elapsed_ms",
        "truncated",
    }


# ---------------------------------------------------------------------------
# CORS.
# ---------------------------------------------------------------------------


def test_allowed_origin_receives_allow_origin_header(client: TestClient) -> None:
    response = client.get("/tiles/0/0/0.mvt", headers={"Origin": ALLOWED_ORIGIN})
    assert response.headers["access-control-allow-origin"] == ALLOWED_ORIGIN


def test_other_origin_receives_no_allow_origin_header(client: TestClient) -> None:
    response = client.get("/tiles/0/0/0.mvt", headers={"Origin": OTHER_ORIGIN})
    assert response.status_code == 200
    assert "access-control-allow-origin" not in response.headers


def test_exposed_headers_are_listed_for_browsers(client: TestClient) -> None:
    response = client.get("/tiles/0/0/0.mvt", headers={"Origin": ALLOWED_ORIGIN})
    exposed = response.headers["access-control-expose-headers"]
    for name in ("ETag", "X-Tile-Cache", "X-Tile-Features", "X-Tile-Truncated"):
        assert name in exposed
