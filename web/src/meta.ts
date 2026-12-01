/**
 * Loader for the `/meta` document served by the tile server.
 *
 * Only the dataset name and its bounds are read. The bounds are converted to
 * normalized world coordinates so the camera can fit them.
 */

import { type Bounds, lonlatToUnit } from "./tiles";

/** Largest `/meta` body accepted, in UTF-16 code units; the real document is far smaller. */
export const MAX_META_CHARS = 16 * 1024;

/** The fields of `/meta` the viewer uses. */
export interface Meta {
  readonly name: string;
  /** Dataset extent as normalized bounds `[u0, v0, u1, v1]`. */
  readonly bounds: Bounds;
}

/**
 * Fetches and validates `/meta`.
 *
 * @throws {Error} if the response is not OK or exceeds {@link MAX_META_CHARS}.
 * @throws {TypeError} if the document is not JSON.
 * @throws {TypeError | RangeError} if the document does not match {@link parseMeta}.
 */
export async function loadMeta(
  fetchImpl: (url: string, init?: RequestInit) => Promise<Response> = fetch,
): Promise<Meta> {
  const response = await fetchImpl("/meta", { headers: { Accept: "application/json" } });
  if (!response.ok) {
    throw new Error(`GET /meta failed with status ${response.status}`);
  }
  const text = await response.text();
  if (text.length > MAX_META_CHARS) {
    throw new RangeError(`/meta document exceeds ${MAX_META_CHARS} characters`);
  }
  return parseMeta(JSON.parse(text) as unknown);
}

/**
 * Validates a parsed `/meta` document.
 *
 * `bounds` must be `[west, south, east, north]` in degrees, with
 * `west <= east` and `south <= north`.
 *
 * @throws {TypeError} if a field is missing or has the wrong type.
 * @throws {RangeError} if the bounds are out of range or unordered.
 */
export function parseMeta(value: unknown): Meta {
  if (typeof value !== "object" || value === null || !("name" in value) || !("bounds" in value)) {
    throw new TypeError("meta document must be an object with name and bounds");
  }
  if (typeof value.name !== "string") {
    throw new TypeError("meta name must be a string");
  }
  if (!isFourNumbers(value.bounds)) {
    throw new TypeError("meta bounds must be four finite numbers");
  }
  const [west, south, east, north] = value.bounds;
  const [u0, v0] = lonlatToUnit(west, north);
  const [u1, v1] = lonlatToUnit(east, south);
  if (u0 > u1 || v0 > v1) {
    throw new RangeError(`meta bounds must be ordered, got ${value.bounds.join(", ")}`);
  }
  return { name: value.name, bounds: [u0, v0, u1, v1] };
}

function isFourNumbers(value: unknown): value is [number, number, number, number] {
  return (
    Array.isArray(value) &&
    value.length === 4 &&
    value.every((item: unknown) => typeof item === "number" && Number.isFinite(item))
  );
}
