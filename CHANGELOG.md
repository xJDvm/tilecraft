# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.1.0] - 2026-12-01

### Added

- **Projection and tile math:** Web Mercator projection and `z/x/y` tile
  addressing for zoom 0 to 14.
- **Protobuf and MVT:** hand-written protobuf writer and reader, and a Mapbox
  Vector Tile 2.1 encoder with deduplicated keys and values and
  spec-compliant winding. Extent 4096, buffer 64.
- **Geometry:** iterative Douglas-Peucker simplification, and line and polygon
  clipping to rectangles. Invariants G1 to G4 are checked by property tests.
- **Quadtree index:** spatial index over feature bounding boxes, checked
  against a brute-force scan (invariant Q1).
- **GeoJSON loader:** validation for `Point`, `MultiPoint`, `LineString`,
  `MultiLineString`, `Polygon` and `MultiPolygon` features, with limits on
  file size, feature count, vertex count, properties and string lengths.
  Errors report the path of the offending value. Fuzzed with arbitrary JSON.
- **Tiler:** clips, simplifies and quantizes features per tile, with a
  zoom-dependent tolerance and a per-tile budget on features and vertices.
  Work past the budget is reported as truncated.
- **Synthetic sample:** deterministic generator for a sample dataset, used when
  no data file is configured.
- **HTTP server:** FastAPI service with tile, stats, metadata and health
  endpoints, an LRU cache bounded by bytes, `X-Tile-*` response headers, and
  `ETag` values derived from the dataset version. Configured through
  `TILECRAFT_*` environment variables.
- **Benchmark CLI:** `python -m tilecraft.bench` renders tiles for zoom 0 to 6
  of the sample dataset and reports per-tile timing percentiles and encoded
  size.
- **Web viewer:** vanilla TypeScript map drawn on a `<canvas>`, with its own MVT
  decoder, a tile grid overlay, a tile cost overlay, and a raw vertex overlay.
- **Playwright e2e:** browser tests that start both servers and check tile
  loading, zoom, grid toggling and the absence of console errors. A capture
  spec generates the README screenshots when `CAPTURE=1` is set.
- **CI workflow:** GitHub Actions workflow with backend lint, format, type
  check, tests and dependency audit, and web lint, type check, unit tests and
  e2e tests.

### Notes

- The server is read-only. Data is loaded once at startup, and there is no
  upload endpoint.
- Only synthetic data is included. The sample dataset has no real-world
  geography.
- Each dataset is exposed as a single MVT layer.
- Tiles are served without compression.

[Unreleased]: https://github.com/xJDvm/tilecraft/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/xJDvm/tilecraft/releases/tag/v0.1.0
