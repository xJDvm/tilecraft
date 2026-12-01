# tilecraft

A small vector tile server that turns GeoJSON into Mapbox Vector Tiles (MVT 2.1),
written from first principles: no geometry library and no protobuf library.

## Why this is hard

Web maps do not send GeoJSON to the browser. They cut the world into `z/x/y`
tiles, and each tile must carry only the geometry inside it, already clipped,
simplified for that zoom level, quantized to an integer grid and encoded in a
compact binary format. Each step has edge cases:

- **Clipping** polygons with holes can leave degenerate edges along the tile
  boundary, and a hole can vanish while its exterior survives.
- **Simplification** must use a tolerance tied to the zoom level. Too little
  keeps wasted vertices; too much makes shapes visibly wrong.
- **Winding** is part of the MVT spec: exterior rings and holes need opposite
  orientations in tile coordinates, or renderers fill the wrong areas.
- **Quantization** can collapse short segments and small rings into nothing,
  so features must be dropped or kept deliberately after rounding.
- **Budgets** matter: a dense tile can hold far more features than a client
  should download, so per-tile work must be bounded.

tilecraft implements each of these steps directly, checks the geometry against
written invariants, and serves the result over HTTP with a cache and a small
viewer that decodes the tiles itself.

## Screenshots

![Viewer with the tile grid and cost overlay](docs/screenshot.png)

At zoom 10, with the raw vertex overlay enabled, the simplified outline and the
tile clipping are visible ([full size](docs/zoomed.png)):

![Zoomed view with raw vertices](docs/zoomed.png)

The screenshots are generated from the synthetic sample by the Playwright
capture spec, which is skipped unless `CAPTURE=1` is set:

```sh
CAPTURE=1 npm run e2e -- e2e/capture.spec.ts
```

## Architecture

```mermaid
flowchart LR
    G["GeoJSON<br/>(file or synthetic sample)"] --> L["loader<br/>validate, project to world units"]
    L --> Q["quadtree<br/>index of feature bboxes"]
    Q --> T["tiler<br/>clip, simplify, quantize"]
    T --> M["MVT encoder<br/>hand-written protobuf"]
    M --> C["LRU cache<br/>bounded by bytes"]
    C --> H["HTTP<br/>/tiles/{z}/{x}/{y}.mvt"]
    H --> V["viewer<br/>own MVT decoder, canvas"]
```

The backend is Python 3.11 with FastAPI and uvicorn. The viewer is vanilla
TypeScript built with Vite and draws to a `<canvas>` without a map library.

## Quick start

Requirements: Node.js 22 or later, and [uv](https://docs.astral.sh/uv/).

```sh
npm ci && (cd backend && uv sync) && npm run dev
```

Then open <http://127.0.0.1:5173>. The API listens on `http://127.0.0.1:8766`
and serves a generated sample dataset when no data file is configured.

To serve your own data, point `TILECRAFT_DATA` at a GeoJSON `FeatureCollection`
before starting the backend:

```sh
TILECRAFT_DATA=/path/to/data.geojson npm run dev
```

## Usage

Tiles and metadata over HTTP:

```sh
curl -o tile.mvt http://127.0.0.1:8766/tiles/3/4/2.mvt
curl http://127.0.0.1:8766/tiles/3/4/2/stats   # features, vertices, bytes, timing
curl http://127.0.0.1:8766/meta                 # bounds, zoom range, dataset version
curl http://127.0.0.1:8766/healthz
```

Tile responses use `application/vnd.mapbox-vector-tile` and carry the headers
`X-Tile-Features`, `X-Tile-Vertices`, `X-Tile-Ms`, `X-Tile-Cache` (`hit` or
`miss`), `X-Tile-Truncated`, and an `ETag` of the form `version-z-x-y`.

Settings come from environment variables: `TILECRAFT_HOST`, `TILECRAFT_PORT`,
`TILECRAFT_DATA`, `TILECRAFT_CACHE_MB`, and `TILECRAFT_CORS`.

## Pipeline and invariants

1. **Loader.** `load_geojson` accepts `Point`, `MultiPoint`, `LineString`,
   `MultiLineString`, `Polygon` and `MultiPolygon` features. It rejects anything
   else, including `GeometryCollection`, with an error that gives the path of
   the offending value. Features are projected to Web Mercator in normalized
   world coordinates and indexed by bounding box.
2. **Quadtree.** A quadtree over feature bounding boxes answers "which features
   touch this rectangle" for each tile.
3. **Tiler.** For each tile, the buffered rectangle is queried, geometry is
   clipped to it, simplified with a zoom-dependent tolerance, and quantized to a
   4096-unit tile grid with a 64-unit buffer.
4. **Encoder.** A protobuf writer and an MVT 2.1 encoder produce the tile bytes.
5. **Cache and server.** An LRU cache bounded by bytes stores encoded tiles,
   keyed by dataset version and tile address.

The geometry routines carry these invariants, all checked by property tests:

| Id | Statement |
| -- | --------- |
| G1 | Every point output by `clip_line` or `clip_polygon` lies inside the clip rectangle, within 1e-9. |
| G2 | Geometry that lies fully inside the rectangle is returned unchanged. |
| G3 | The output of `simplify` is a subsequence of the input with the same endpoints, and every removed point is within `tolerance` of the simplified line. |
| G4 | `simplify` is idempotent for a given tolerance. |
| Q1 | `QuadTree.query` returns exactly what a brute-force bounding-box scan returns, without duplicates. |

## Format and limits

- **Tiles:** zoom 0 to 14, one layer per dataset, extent 4096, buffer 64.
  Keys and values are deduplicated, and winding follows the MVT specification.
- **Input (GeoJSON):** 32 MiB, 200 000 features, 2 000 000 vertices, 64
  properties per feature, keys up to 128 characters, string values up to 1024
  characters. Property values must be strings, integers, floats or booleans.
  Coordinates must be finite and within WGS 84 bounds. Polygon rings need at
  least four positions and must be closed.
- **Per-tile budget:** at most 20 000 features and 200 000 vertices. Work past
  the budget is skipped and reported as truncated; it is not an error.
- **Cache:** 64 MiB by default. Items larger than the budget are not stored.

## Testing

```sh
cd backend && uv run pytest -q   # unit tests and hypothesis property tests
npm test                         # viewer unit tests (vitest), including the MVT decoder
npm run e2e                      # Playwright: starts both servers and drives the viewer
```

- Backend tests cover each module, the MVT spec examples, the server endpoints
  (headers, cache hits, 404 and 422 responses, `/meta`), and the invariants
  G1 to G4 and Q1. The loader is fuzzed with arbitrary JSON and must raise only
  `GeoJSONError`.
- A cross-language fixture: the backend writes a tile from the sample dataset,
  and the viewer's decoder checks its feature counts and types.
- The Playwright suite checks that the map loads tiles, that zooming changes the
  zoom readout, that the grid overlay toggles, and that the page logs no errors.
  The first run may need `npx playwright install chromium`, or a local Chromium
  path in `PW_CHROMIUM`.
- Lint and type checks: `npm run lint`, `npm run typecheck`, and, in `backend/`,
  `uv run ruff check .`, `uv run ruff format --check .`, and
  `uv run mypy --strict src/tilecraft`.

## Benchmark

```sh
cd backend && uv run python -m tilecraft.bench
```

The benchmark renders every tile from zoom 0 to 6 for the synthetic sample,
using a fresh tiler for each pass so that every pass starts with a cold cache,
and reports the median and 95th percentile time per tile and the encoded size.
Timings depend on the machine. No benchmark results are published in this
repository.

## Design decisions and trade-offs

- **No geometry or protobuf dependencies.** Writing the encoder and the clipping
  by hand is the point of the project, and the dependency list stays small. The
  cost is that correctness rests on the tests and the written invariants rather
  than on a widely used library.
- **Douglas-Peucker with an explicit stack.** It is simple and easy to test
  against G3 and G4. It does not preserve topology, so simplified polygons can
  touch or overlap; Visvalingam and topology-preserving variants are left for
  later.
- **Clip in world coordinates, then simplify and quantize.** Tiles near the
  edge keep a 64-unit buffer so that lines and fills continue across tile
  boundaries. Points outside the tile are kept only inside the buffer.
- **Quadtree over bounding boxes.** Items whose box spans several children stay
  at the parent node. Queries are exact and checked against a brute-force scan.
- **LRU cache bounded by bytes.** Tiles vary a lot in size, so a count-based
  limit would not bound memory. Entries are keyed by dataset version, so
  changing the data changes the keys.
- **Read-only server.** Data is loaded once at startup. There is no upload
  endpoint, so the server never accepts data over HTTP, but a dataset change
  needs a restart.
- **Vanilla viewer.** A map library would hide the tile decoding, which the
  viewer exists to show. It is less featureful than a map library.

## Limitations

- **Single layer.** Each dataset becomes one MVT layer. Multiple layers and
  per-layer zoom ranges are not implemented.
- **No compression.** Tiles are served as raw protobuf. Gzip is not implemented,
  so responses are larger than they would be behind a compressing proxy.
- **Read-only server with no authentication.** It binds to `127.0.0.1` by
  default and has no auth. Do not expose it to a network without a proxy in
  front of it.
- **Synthetic data only.** The default dataset is generated and has no
  real-world geography. The format and limits are not tested against
  large production datasets.
- **Pure-Python backend.** Encoding and clipping run in Python, so throughput is
  limited, and dense tiles are capped by the budgets above rather than by speed.
- **Own decoder, not a conformance suite.** The MVT encoder and the viewer's
  decoder are both written here and checked against the spec examples and each
  other. They have not been validated against the official conformance tests or
  a third-party decoder.
- **Simplification does not preserve topology.** Adjacent polygons can
  overlap or leave gaps after simplification.

## License

MIT. Copyright (c) 2026 Juan Diego Valdés M. See [LICENSE](LICENSE).
