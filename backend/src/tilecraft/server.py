"""Read-only HTTP API that serves the tiles of one dataset.

:func:`create_app` builds a FastAPI application around a single dataset that is
loaded once at startup. Tiles are rendered in a worker thread, at most
``render_concurrency`` at a time, and kept in a :class:`~tilecraft.cache.ByteLRU`
keyed by dataset version and tile address. There are no write endpoints.

Endpoints:
    ``GET /healthz``: liveness probe.
    ``GET /meta``: dataset name, bounds in degrees, counts and zoom range.
    ``GET /tiles/{z}/{x}/{y}.mvt``: one Mapbox Vector Tile.
    ``GET /tiles/{z}/{x}/{y}/stats``: the render statistics of one tile as JSON.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from tilecraft.cache import ByteLRU
from tilecraft.config import Settings
from tilecraft.geojson import Dataset, Limits, load_geojson
from tilecraft.mercator import unit_to_lonlat
from tilecraft.sample import generate_sample
from tilecraft.tiler import Tiler, TileResult
from tilecraft.tiles import MAX_ZOOM, TileId

MVT_MEDIA_TYPE = "application/vnd.mapbox-vector-tile"
"""Media type of an encoded tile."""

CACHE_CONTROL = "public, max-age=60"
"""Cache policy of tile responses."""

_EXPOSED_HEADERS = (
    "ETag",
    "X-Tile-Cache",
    "X-Tile-Features",
    "X-Tile-Ms",
    "X-Tile-Truncated",
    "X-Tile-Vertices",
)
"""Response headers a browser script may read across origins."""

_ENTRY_OVERHEAD = 128
"""Approximate bytes per cache entry besides the tile body: key and statistics."""

CacheKey = tuple[str, int, int, int]
"""Cache key: dataset version, zoom, x and y."""


def load_dataset(settings: Settings) -> Dataset:
    """Load the dataset named by ``settings``, or the generated sample when none is set.

    The file is read up to the loader's size limit, so an oversized file is
    rejected without being read in full.

    Raises:
        OSError: If the data file cannot be read.
        GeoJSONError: If the document is invalid or exceeds a limit.
    """
    if settings.data is None:
        sample = json.dumps(generate_sample(), separators=(",", ":"))
        return load_geojson(sample.encode("utf-8"))
    limit = Limits().max_bytes
    with settings.data.open("rb") as handle:
        return load_geojson(handle.read(limit + 1))


class _TileService:
    """Renders tiles through the cache, bounding the number of concurrent renders."""

    def __init__(self, dataset: Dataset, cache_bytes: int, render_concurrency: int) -> None:
        self.dataset = dataset
        self._tiler = Tiler(dataset)
        self._cache: ByteLRU[CacheKey, TileResult] = ByteLRU(cache_bytes)
        self._renders = asyncio.Semaphore(render_concurrency)

    async def fetch(self, tile: TileId) -> tuple[TileResult, bool]:
        """Return the result for ``tile`` and whether it came from the cache."""
        key = (self.dataset.version, tile.z, tile.x, tile.y)
        cached = self._cache.get(key)
        if cached is not None:
            return cached, True
        async with self._renders:
            result = await run_in_threadpool(self._tiler.render, tile)
        self._cache.put(key, result, len(result.data) + _ENTRY_OVERHEAD)
        return result, False


def create_app(settings: Settings, dataset: Dataset | None = None) -> FastAPI:
    """Build the tile server application.

    Args:
        settings: Runtime configuration: cache budget, render concurrency, CORS.
        dataset: Dataset to serve. When omitted it is loaded from
            ``settings.data``, or the generated sample if no path is set.

    Returns:
        A FastAPI application exposing the read-only tile API.

    Raises:
        OSError: If the data file named in ``settings`` cannot be read.
        GeoJSONError: If the data file is invalid.
    """
    data = dataset if dataset is not None else load_dataset(settings)
    service = _TileService(data, settings.cache_bytes, settings.render_concurrency)
    name = settings.data.stem if settings.data is not None else "sample"
    app = FastAPI(title="tilecraft", version="0.1.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins),
        allow_methods=["GET"],
        expose_headers=list(_EXPOSED_HEADERS),
    )

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/meta")
    def meta() -> dict[str, Any]:
        return _meta(name, data)

    @app.get("/tiles/{z}/{x}/{y}.mvt")
    async def tile_mvt(z: int, x: int, y: int) -> Response:
        tile = _checked_tile(z, x, y)
        if isinstance(tile, JSONResponse):
            return tile
        result, hit = await service.fetch(tile)
        stats = result.stats
        headers = {
            "Cache-Control": CACHE_CONTROL,
            "ETag": f'"{data.version}-{z}-{x}-{y}"',
            "X-Tile-Cache": "hit" if hit else "miss",
            "X-Tile-Features": str(stats.features_out),
            "X-Tile-Vertices": str(stats.vertices_out),
            "X-Tile-Ms": f"{stats.elapsed_ms:.3f}",
            "X-Tile-Truncated": "true" if stats.truncated else "false",
        }
        return Response(content=result.data, media_type=MVT_MEDIA_TYPE, headers=headers)

    @app.get("/tiles/{z}/{x}/{y}/stats")
    async def tile_stats(z: int, x: int, y: int) -> Response:
        tile = _checked_tile(z, x, y)
        if isinstance(tile, JSONResponse):
            return tile
        result, _ = await service.fetch(tile)
        return JSONResponse(result.stats.to_dict())

    return app


def _checked_tile(z: int, x: int, y: int) -> TileId | JSONResponse:
    """Return the tile address, or a 404 response when it is outside the grid."""
    try:
        return TileId(z, x, y)
    except ValueError as exc:
        return JSONResponse(status_code=404, content={"error": str(exc)})


def _meta(name: str, data: Dataset) -> dict[str, Any]:
    """Describe ``data`` for the ``/meta`` endpoint; bounds are ``[west, south, east, north]``."""
    u0, v0, u1, v1 = data.bbox
    west, north = unit_to_lonlat(u0, v0)
    east, south = unit_to_lonlat(u1, v1)
    return {
        "name": name,
        "bounds": [west, south, east, north],
        "features": len(data.features),
        "vertices": data.vertices,
        "minzoom": 0,
        "maxzoom": MAX_ZOOM,
        "version": data.version,
    }
