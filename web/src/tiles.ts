/**
 * Tile addressing on the Web Mercator grid, mirroring
 * `backend/src/tilecraft/mercator.py` and `backend/src/tilecraft/tiles.py`.
 *
 * Normalized coordinates `u, v` lie in `[0, 1]`; `u` grows eastward and `v`
 * southward. At zoom `z` the square is cut into `2^z` by `2^z` tiles.
 */

/** Highest zoom level served; zoom 0 is a single tile covering the world. */
export const MAX_ZOOM = 14;

/** Latitude, in degrees, at which the projected square is closed. */
export const MAX_LAT = 85.0511287798066;

/** Sphere radius used by EPSG:3857, in meters. */
const EARTH_RADIUS = 6378137;

/** Side of the projected world square, in meters. */
const WORLD_SIZE = 2 * Math.PI * EARTH_RADIUS;

/** Address of a tile `z/x/y`. */
export interface TileId {
  readonly z: number;
  readonly x: number;
  readonly y: number;
}

/** Normalized rectangle `[u0, v0, u1, v1]` with `u0 <= u1` and `v0 <= v1`. */
export type Bounds = readonly [u0: number, v0: number, u1: number, v1: number];

/**
 * Builds a validated tile address.
 *
 * @throws {RangeError} if `z` is not an integer in `[0, MAX_ZOOM]`, or `x` or
 * `y` is not an integer in `[0, 2^z)`.
 */
export function tileId(z: number, x: number, y: number): TileId {
  checkZoom(z);
  const n = 2 ** z;
  if (!Number.isInteger(x) || x < 0 || x >= n) {
    throw new RangeError(`x must be within [0, ${n}) at zoom ${z}, got ${x}`);
  }
  if (!Number.isInteger(y) || y < 0 || y >= n) {
    throw new RangeError(`y must be within [0, ${n}) at zoom ${z}, got ${y}`);
  }
  return { z, x, y };
}

/**
 * Projects degrees to normalized `[u, v]`. Latitude is clamped to
 * `[-MAX_LAT, MAX_LAT]`.
 *
 * @throws {RangeError} if a coordinate is not finite or longitude is outside
 * `[-180, 180]`.
 */
export function lonlatToUnit(lon: number, lat: number): [number, number] {
  if (!Number.isFinite(lon) || !Number.isFinite(lat)) {
    throw new RangeError(`coordinates must be finite, got lon=${lon} lat=${lat}`);
  }
  if (lon < -180 || lon > 180) {
    throw new RangeError(`longitude must be within [-180, 180], got ${lon}`);
  }
  const clamped = Math.min(Math.max(lat, -MAX_LAT), MAX_LAT);
  const x = EARTH_RADIUS * ((lon * Math.PI) / 180);
  const y =
    EARTH_RADIUS * Math.log(Math.tan(Math.PI / 4 + (clamped * Math.PI) / 360));
  const u = x / WORLD_SIZE + 0.5;
  const v = 0.5 - y / WORLD_SIZE;
  // Round-off can overshoot the edges by one ulp.
  return [clamp01(u), clamp01(v)];
}

/** Inverse of {@link lonlatToUnit}, returning `[lon, lat]` in degrees. */
export function unitToLonlat(u: number, v: number): [number, number] {
  const x = (u - 0.5) * WORLD_SIZE;
  const y = (0.5 - v) * WORLD_SIZE;
  const lon = (x / EARTH_RADIUS) * (180 / Math.PI);
  const lat = (2 * Math.atan(Math.exp(y / EARTH_RADIUS)) - Math.PI / 2) * (180 / Math.PI);
  return [lon, lat];
}

/** Returns the normalized bounds `[u0, v0, u1, v1]` of a tile. */
export function tileBounds(tile: TileId): Bounds {
  const size = 1 / 2 ** tile.z;
  const u0 = tile.x * size;
  const v0 = tile.y * size;
  return [u0, v0, u0 + size, v0 + size];
}

/**
 * Returns the tile at zoom `z` that contains the normalized point `(u, v)`.
 * Points on a shared edge belong to the tile east or south of it; the right
 * and bottom edges of the square belong to the last tile.
 *
 * @throws {RangeError} if `z` is out of range or `u` or `v` leaves `[0, 1]`.
 */
export function tileForUnit(u: number, v: number, z: number): TileId {
  checkZoom(z);
  checkUnit("u", u);
  checkUnit("v", v);
  const n = 2 ** z;
  return { z, x: Math.min(Math.floor(u * n), n - 1), y: Math.min(Math.floor(v * n), n - 1) };
}

/**
 * Returns every tile at zoom `z` that touches the normalized rectangle, in
 * row-major order (by `y`, then by `x`). Tiles sharing only an edge are kept.
 *
 * @throws {RangeError} if `z` is out of range, or `bbox` is unordered or
 * leaves the unit square.
 */
export function tilesForBbox(bbox: Bounds, z: number): TileId[] {
  checkZoom(z);
  const [u0, v0, u1, v1] = bbox;
  checkUnit("u0", u0);
  checkUnit("v0", v0);
  checkUnit("u1", u1);
  checkUnit("v1", v1);
  if (u0 > u1 || v0 > v1) {
    throw new RangeError(`bbox must be ordered (min <= max), got ${bbox.join(", ")}`);
  }
  const n = 2 ** z;
  const x0 = Math.min(Math.floor(u0 * n), n - 1);
  const x1 = Math.min(Math.floor(u1 * n), n - 1);
  const y0 = Math.min(Math.floor(v0 * n), n - 1);
  const y1 = Math.min(Math.floor(v1 * n), n - 1);
  const tiles: TileId[] = [];
  for (let y = y0; y <= y1; y++) {
    for (let x = x0; x <= x1; x++) {
      tiles.push({ z, x, y });
    }
  }
  return tiles;
}

function checkZoom(z: number): void {
  if (!Number.isInteger(z) || z < 0 || z > MAX_ZOOM) {
    throw new RangeError(`zoom must be an integer within [0, ${MAX_ZOOM}], got ${z}`);
  }
}

function checkUnit(name: string, value: number): void {
  if (!(value >= 0 && value <= 1)) {
    throw new RangeError(`${name} must be within [0, 1], got ${value}`);
  }
}

function clamp01(value: number): number {
  return Math.min(Math.max(value, 0), 1);
}
