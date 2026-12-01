# tilecraft — design

## 1. Problem

Web maps do not ship raw GeoJSON to the browser: they cut the world into
`z/x/y` tiles, and each tile carries only the geometry that falls inside it,
clipped, simplified for that zoom level, quantized to an integer grid and
encoded as a compact protobuf (Mapbox Vector Tile, MVT 2.1). `tilecraft` is a
small vector tile server built from first principles:

GeoJSON → validated in-memory features → Web Mercator → quadtree index →
per-tile clip + Douglas-Peucker simplification + quantization → hand-written
protobuf/MVT encoder → LRU cache → HTTP. A web viewer (own MVT decoder, canvas)
draws the map and overlays tile boundaries with the cost of each tile.

What it demonstrates: computational geometry with edge cases (clipping
polygons with holes, degenerate rings, antimeridian/pole clamping, numeric
robustness), a binary format implemented and checked against its
specification and across two languages (Python encoder ↔ TypeScript decoder),
spatial indexing, caching, and a visual result.

## 2. Scope

### Night 1 (MVP)
- Projection and tile math (EPSG:3857, zoom 0..14).
- Douglas-Peucker (iterative), rectangle clipping for lines and polygons.
- Quadtree over feature bounding boxes.
- Strict GeoJSON loader with limits.
- Protobuf writer and MVT 2.1 encoder (one layer per dataset, extent 4096,
  buffer 64).
- Tile pipeline with per-tile stats, LRU cache by bytes.
- FastAPI server: `/tiles/{z}/{x}/{y}.mvt`, `/tiles/{z}/{x}/{y}/stats`,
  `/meta`, `/healthz`.
- Deterministic synthetic sample dataset (no third-party data, no licensing
  questions): islands (polygons with lakes as holes), roads (lines), towns
  (points).
- Web viewer: pan/zoom slippy map on a canvas, own MVT decoder, tile grid
  overlay with a cost heatmap, stats panel.
- Property tests (hypothesis, vitest), e2e (Playwright), screenshot, CI.

### Later nights
Multiple layers and per-layer zoom ranges; feature dropping/clustering of
dense points; Visvalingam alternative and topology-preserving simplification;
pre-generation to MBTiles/PMTiles; gzip; GeoJSON upload with quotas; Docker
compose; comparison against a reference encoder in CI.

## 3. Architecture

```
backend/src/tilecraft/
  mercator.py    lon/lat <-> world meters; world <-> tile/pixel
  tiles.py       TileId, tile bounds, tiles covering a bbox
  geometry.py    bbox, simplify (Douglas-Peucker), clip_line, clip_polygon, ring_area
  quadtree.py    QuadTree[T] over bboxes
  geojson.py     load_geojson(bytes, limits) -> Dataset
  pbf.py         protobuf writer (varint, zigzag, tags, length-delimited)
  mvt.py         encode_layer(...) -> bytes (MVT 2.1)
  tiler.py       Tiler(dataset).render(z, x, y) -> TileResult(bytes, stats)
  cache.py       ByteLRU
  sample.py      generate_sample(seed) -> GeoJSON dict
  config.py      Settings.from_env()
  server.py      create_app(settings)
  bench.py       CLI benchmark
  __main__.py    uvicorn entry point
web/src/
  pbf.ts, mvt.ts (decoder), tiles.ts (tile math mirror), view.ts (camera),
  render.ts, main.ts
```

### 3.1 Projection (`mercator.py`, `tiles.py`)
- `R = 6378137`, `MAX_LAT = 85.0511287798066`. `lonlat_to_world(lon, lat)`
  clamps latitude to ±MAX_LAT and returns meters; `world_to_lonlat` inverse.
- Normalized world coordinates `u, v ∈ [0, 1]` (v grows southward) are used
  internally for tiling: `tile_size_z = 1 / 2^z`.
- `TileId(z, x, y)` frozen dataclass, validated: `0 <= z <= 14`,
  `0 <= x, y < 2^z` (ValueError otherwise). `tile_bounds(t) -> (u0, v0, u1, v1)`.
  `tiles_for_bbox(bbox, z)` returns covering tiles in row-major order.

### 3.2 Geometry (`geometry.py`)
Coordinates are `tuple[float, float]`; a line is `list[Point]`; a polygon is
`list[Ring]` (first exterior, rest holes); rings are closed implicitly
(the last point is not repeated internally).
- `simplify(points, tolerance)`: Douglas-Peucker with an explicit stack (no
  recursion), keeps both endpoints, uses perpendicular distance to the
  segment (not the infinite line). `tolerance <= 0` returns a copy. For rings,
  the caller simplifies with the ring split at its two farthest-apart
  vertices; rings with fewer than 3 points after simplification are dropped.
- `clip_line(points, rect) -> list[list[Point]]`: Liang-Barsky per segment,
  merging consecutive segments into parts; parts with < 2 points dropped.
- `clip_polygon(rings, rect) -> list[Ring]`: Sutherland-Hodgman per ring
  against the 4 edges. Exterior ring empty → polygon dropped; holes that
  vanish are dropped. Output may contain degenerate edges along the clip
  boundary (accepted, as in other tilers).
- `ring_area(ring)` signed shoelace area.

Invariants (property-tested):
- G1 every output point of `clip_*` lies inside `rect` (with 1e-9 tolerance).
- G2 clipping geometry fully inside `rect` returns it unchanged.
- G3 `simplify` output is a subsequence of the input with the same endpoints,
  and every removed point is within `tolerance` of the simplified polyline.
- G4 `simplify` is idempotent for the same tolerance.

### 3.3 Spatial index (`quadtree.py`)
`QuadTree(bounds, max_items=16, max_depth=16)`, `insert(bbox, item)`,
`query(rect) -> list[item]` without duplicates, in insertion order. Items
whose bbox spans children stay at the node. Invariant Q1: `query` equals a
brute-force bbox intersection scan (property-tested).

### 3.4 GeoJSON loader (`geojson.py`)
`load_geojson(data: bytes, limits: Limits) -> Dataset`. Accepts a
`FeatureCollection` of `Point`, `MultiPoint`, `LineString`,
`MultiLineString`, `Polygon`, `MultiPolygon` (no `GeometryCollection`).
Limits (defaults): 32 MiB input, 200 000 features, 2 000 000 vertices, 64
properties per feature, keys ≤ 128 chars, string values ≤ 1024 chars.
Property values must be `str | int | float | bool`; `null` is skipped; nested
objects/arrays are rejected. Coordinates must be finite, lon ∈ [-180, 180],
lat ∈ [-90, 90]; polygon rings need ≥ 4 positions and must be closed. Any
violation raises `GeoJSONError(message, path)` where `path` is like
`features[12].geometry.coordinates[0][3]`. Integers outside int64 are
rejected. `Dataset` stores features already projected to normalized world
coordinates plus their bboxes, and a `version` (BLAKE2b-8 of the input) used
as cache key.

### 3.5 Protobuf and MVT (`pbf.py`, `mvt.py`)
- `PbfWriter`: `varint(n)` (n ≥ 0, < 2^64), `zigzag32/64`, `tag(field, wire)`,
  `bytes_field`, `string_field`, `uint_field`, `sint_field`, `double_field`,
  `float_field`, `packed_uint32`. `PbfReader` for tests only (same module).
- MVT 2.1: Tile{ layers=3 }, Layer{ version=15 (2), name=1, features=2,
  keys=3, values=4, extent=5 (4096) }, Feature{ id=1, tags=2 packed,
  type=3, geometry=4 packed }, Value{ string=1, float=2, double=3, int=4,
  uint=5, sint=6, bool=7 }.
- Keys and values deduplicated in first-seen order; value typing: bool →
  bool_value, int ≥ 0 → uint, int < 0 → sint, float → double, str → string.
- Commands: MoveTo(1), LineTo(2), ClosePath(7); `CommandInteger =
  (id & 7) | (count << 3)`; parameters are zigzag deltas from the cursor,
  which persists across parts of a feature.
- Quantization: tile-local `round((u - u0) / size * extent)`. After
  quantization, consecutive duplicate points are removed; lines with < 2
  points and rings with < 3 distinct points or zero area are dropped.
- Winding (spec 4.3.4.4): in tile coordinates (y down) the exterior ring has
  positive shoelace area, holes negative; the encoder reverses rings as
  needed. Each exterior ring starts a new polygon in a multipolygon.
- Spec examples are unit tests: point (25, 17) → `[9, 50, 34]`; the
  linestring and polygon examples of spec §4.3.5.

### 3.6 Tiler (`tiler.py`)
`Tiler(dataset, extent=4096, buffer=64, tolerance_px=1.0, max_features=20000,
max_vertices=200000)`. `render(tile) -> TileResult(data: bytes, stats:
TileStats)`. Steps: quadtree query with the buffered tile rect; clip in world
coordinates to the buffered rect; simplify with tolerance
`tolerance_px * tile_size / extent` (zoom-dependent); quantize; encode. Points
outside the unbuffered tile are kept only within the buffer. Stats:
`features_in`, `features_out`, `vertices_in`, `vertices_out`, `bytes`,
`elapsed_ms`, `truncated` (budget exceeded → remaining features skipped,
never an exception). Empty tile → zero-length body (valid MVT).

### 3.7 Cache (`cache.py`)
`ByteLRU(max_bytes=64 MiB)` keyed `(dataset.version, z, x, y)`, evicts least
recently used until under budget; items larger than the budget are not
stored. Counters `hits`, `misses`, `evictions`. Thread-safe (`threading.Lock`).

### 3.8 Server (`config.py`, `server.py`)
`Settings`: host `127.0.0.1`, port `8766`, data path (`TILECRAFT_DATA`;
default: generated sample, seed 42), max zoom 14, cache bytes, CORS origins
(default `http://127.0.0.1:5173`). The server is read-only: data is loaded at
startup; there is no upload endpoint.
- `GET /healthz` → `{"status": "ok"}`.
- `GET /meta` → `{name, bounds:[w,s,e,n], features, vertices, minzoom, maxzoom, version}`.
- `GET /tiles/{z}/{x}/{y}.mvt` → `application/vnd.mapbox-vector-tile`,
  headers `X-Tile-Features`, `X-Tile-Vertices`, `X-Tile-Ms`, `X-Tile-Cache:
  hit|miss`, `X-Tile-Truncated`, `Cache-Control: public, max-age=60`,
  `ETag` = `version-z-x-y`. Path params parsed as ints by FastAPI; out of range
  → 404 with JSON error; non-integer → 422.
- `GET /tiles/{z}/{x}/{y}/stats` → JSON `TileStats` (uses the cache).
- Rendering runs in the threadpool (`run_in_threadpool`); a semaphore caps
  concurrent renders (default 4). uvicorn with `timeout_keep_alive=5`,
  `limit_concurrency=64`.

### 3.9 Web viewer
Vanilla TypeScript + Vite (no map library: the point is the own decoder).
- `pbf.ts` reader, `mvt.ts` `decodeTile(buf) -> Layer[]` (validates
  command counts, bounds of field numbers, extent; throws `MvtError`).
- `view.ts` camera (center in normalized world coords, fractional zoom),
  `visibleTiles(camera, viewport)`; wheel/pinch zoom around the cursor,
  drag to pan.
- `render.ts`: polygons filled, lakes as holes (even-odd), roads stroked,
  towns as dots with labels at z ≥ 6; overlay toggles: tile grid with
  `z/x/y` label and colored by cost (bytes or ms, sequential ramp), and
  "raw vertices" dots to show simplification.
- Stats panel (`data-testid` `stat-zoom`, `stat-tiles`, `stat-bytes`,
  `stat-hit-rate`, `stat-slowest`).
- In-memory tile cache (Map, max 256 tiles), abort in-flight fetches for
  tiles leaving the view.

## 4. Testing
- Unit tests per module; spec examples for MVT.
- Property tests (hypothesis): mercator round-trip (|Δ| < 1e-9 deg inside
  ±MAX_LAT), tile containment, G1–G4, Q1, varint/zigzag round-trip, MVT
  encode → `PbfReader` decode round-trip of geometry within quantization,
  winding of decoded polygons, loader never raises anything but
  `GeoJSONError` on arbitrary JSON.
- Cross-language: a test writes `web/test/fixtures/tile.mvt` from the sample
  dataset at a fixed tile; vitest decodes it and checks feature counts/types
  written in the test.
- Server tests with `TestClient`: headers, cache hit on the second request,
  404/422, `/meta`.
- e2e Playwright: map loads tiles, zoom in changes `stat-zoom`, grid overlay
  toggles, no console errors.
- Benchmark: `python -m tilecraft.bench` renders all tiles z0..z6 for the
  sample, cold and warm cache; reports median ms/tile. Only measured numbers
  go into the README.

## 5. Security
- Input validation with limits (3.4); the GeoJSON is trusted-at-startup but
  still validated (hypothesis on arbitrary JSON).
- Per-tile work budget (`max_features`, `max_vertices`) to bound CPU and
  response size; render semaphore; z/x/y range checks.
- Bind to `127.0.0.1` by default; CORS restricted; no write endpoints.
- No `eval`, `pickle` or shell. RNG (`random.Random(seed)`) only for sample
  data.

## 6. Dependencies (pinned exactly)
Python 3.11: `fastapi`, `uvicorn` (runtime). Dev: `pytest`, `hypothesis`,
`httpx`, `ruff`, `mypy`, `pip-audit`. No geometry or protobuf library: they
are the point of the project. Node (dev only): `vite`, `typescript`,
`vitest`, `eslint`, `@eslint/js`, `typescript-eslint`, `globals`,
`@playwright/test`, `concurrently`, `@types/node`.

## 7. Commit plan
1. docs: add design document
2. chore: scaffold uv backend and npm workspace
3. feat(mercator): add Web Mercator projection and tile math
4. feat(geometry): add iterative Douglas-Peucker simplification
5. feat(geometry): clip lines and polygons to rectangles
6. feat(index): add quadtree over bounding boxes
7. feat(geojson): load and validate GeoJSON with limits
8. feat(pbf): add protobuf writer and reader
9. feat(mvt): encode Mapbox Vector Tile layers
10. feat(tiler): render tiles with clipping, simplification and stats
11. feat(sample): generate deterministic synthetic dataset
12. feat(server): serve tiles over HTTP with an LRU cache
13. test(server): cover endpoints, limits and caching
14. feat(bench): add tile rendering benchmark
15. feat(web): add viewer scaffold and MVT decoder
16. feat(web): add slippy map with tile cost overlay
17. test(e2e): drive the viewer with Playwright
18. docs: add README with screenshot and limitations
19. ci: add GitHub Actions for backend, web and e2e
20. chore: add CHANGELOG for v0.1.0
