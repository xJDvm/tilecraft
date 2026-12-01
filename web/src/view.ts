/**
 * Camera and viewport geometry of the slippy map.
 *
 * The camera looks at a point of the normalized world square (see `tiles.ts`)
 * with a fractional zoom. At zoom `z` the world is `TILE_PX * 2^z` CSS pixels
 * across, so a tile of zoom `z` is `TILE_PX` pixels wide at that zoom. Screen
 * coordinates are CSS pixels with the origin at the top-left of the viewport.
 */

import { type Bounds, MAX_ZOOM, type TileId, tileBounds } from "./tiles";

/** Edge of a tile at its own zoom level, in CSS pixels. */
export const TILE_PX = 256;

/** The view: the normalized point at the screen centre, and the zoom level. */
export interface Camera {
  /** Normalized `u` of the screen centre, within `[0, 1]`. */
  readonly centerU: number;
  /** Normalized `v` of the screen centre, within `[0, 1]`. */
  readonly centerV: number;
  /** Zoom level within `[0, MAX_ZOOM]`; fractional values scale continuously. */
  readonly zoom: number;
}

/** Size of the drawing area in CSS pixels. */
export interface Viewport {
  readonly width: number;
  readonly height: number;
}

/** Screen placement of a square tile: its top-left corner and its side, in CSS pixels. */
export interface TileRect {
  readonly left: number;
  readonly top: number;
  readonly size: number;
}

/**
 * Restricts a camera to the world: the centre stays inside the unit square
 * and the zoom inside `[0, MAX_ZOOM]`.
 *
 * @throws {RangeError} if a field is NaN.
 */
export function clampCamera(camera: Camera): Camera {
  return {
    centerU: clamp(camera.centerU, 0, 1),
    centerV: clamp(camera.centerV, 0, 1),
    zoom: clamp(camera.zoom, 0, MAX_ZOOM),
  };
}

/** Side of the whole world square at `zoom`, in CSS pixels. */
export function worldSize(zoom: number): number {
  return TILE_PX * 2 ** zoom;
}

/**
 * Returns the camera that shows the normalized `bounds` as large as the
 * viewport allows, centred on them. The zoom is capped at `MAX_ZOOM`.
 *
 * @throws {RangeError} if the viewport is not strictly positive in both axes.
 */
export function fitCamera(bounds: Bounds, viewport: Viewport): Camera {
  checkViewport(viewport);
  if (viewport.width <= 0 || viewport.height <= 0) {
    throw new RangeError(
      `viewport must have a positive size, got ${viewport.width}x${viewport.height}`,
    );
  }
  const [u0, v0, u1, v1] = bounds;
  const zoomU = Math.log2(viewport.width / (TILE_PX * (u1 - u0)));
  const zoomV = Math.log2(viewport.height / (TILE_PX * (v1 - v0)));
  return clampCamera({
    centerU: (u0 + u1) / 2,
    centerV: (v0 + v1) / 2,
    zoom: Math.min(zoomU, zoomV),
  });
}

/**
 * Lists the tiles that intersect the viewport at the integer zoom
 * `floor(camera.zoom)`, in row-major order (by `y`, then by `x`).
 *
 * Tiles that only touch the viewport along an edge are left out. The result
 * always holds at least one tile, even for an empty viewport.
 *
 * @throws {RangeError} if the viewport has a negative or non-finite size.
 */
export function visibleTiles(camera: Camera, viewport: Viewport): TileId[] {
  checkViewport(viewport);
  const { centerU, centerV, zoom } = clampCamera(camera);
  const z = Math.floor(zoom);
  const size = worldSize(zoom);
  const halfU = viewport.width / 2 / size;
  const halfV = viewport.height / 2 / size;
  const n = 2 ** z;
  const x0 = Math.min(Math.floor(clamp(centerU - halfU, 0, 1) * n), n - 1);
  const x1 = Math.max(x0, Math.min(Math.ceil(clamp(centerU + halfU, 0, 1) * n) - 1, n - 1));
  const y0 = Math.min(Math.floor(clamp(centerV - halfV, 0, 1) * n), n - 1);
  const y1 = Math.max(y0, Math.min(Math.ceil(clamp(centerV + halfV, 0, 1) * n) - 1, n - 1));
  const tiles: TileId[] = [];
  for (let y = y0; y <= y1; y++) {
    for (let x = x0; x <= x1; x++) {
      tiles.push({ z, x, y });
    }
  }
  return tiles;
}

/** Maps a normalized point to CSS pixels. */
export function unitToScreen(
  camera: Camera,
  viewport: Viewport,
  u: number,
  v: number,
): [x: number, y: number] {
  const size = worldSize(camera.zoom);
  return [
    viewport.width / 2 + (u - camera.centerU) * size,
    viewport.height / 2 + (v - camera.centerV) * size,
  ];
}

/** Maps CSS pixels to a normalized point; the inverse of {@link unitToScreen}. */
export function screenToUnit(
  camera: Camera,
  viewport: Viewport,
  x: number,
  y: number,
): [u: number, v: number] {
  const size = worldSize(camera.zoom);
  return [
    camera.centerU + (x - viewport.width / 2) / size,
    camera.centerV + (y - viewport.height / 2) / size,
  ];
}

/** Screen placement of a tile under the camera. */
export function tileRect(camera: Camera, viewport: Viewport, tile: TileId): TileRect {
  const [u0, v0, u1] = tileBounds(tile);
  const [left, top] = unitToScreen(camera, viewport, u0, v0);
  return { left, top, size: (u1 - u0) * worldSize(camera.zoom) };
}

/** Moves the view so that the content follows a drag of `dx, dy` CSS pixels. */
export function panBy(camera: Camera, dx: number, dy: number): Camera {
  const size = worldSize(camera.zoom);
  return clampCamera({
    centerU: camera.centerU - dx / size,
    centerV: camera.centerV - dy / size,
    zoom: camera.zoom,
  });
}

/**
 * Changes the zoom to `zoom` while keeping the point under the screen
 * position `(x, y)` fixed. The zoom is clamped to `[0, MAX_ZOOM]`.
 */
export function zoomAt(
  camera: Camera,
  viewport: Viewport,
  x: number,
  y: number,
  zoom: number,
): Camera {
  const [u, v] = screenToUnit(camera, viewport, x, y);
  const next = clamp(zoom, 0, MAX_ZOOM);
  const size = worldSize(next);
  return clampCamera({
    centerU: u - (x - viewport.width / 2) / size,
    centerV: v - (y - viewport.height / 2) / size,
    zoom: next,
  });
}

function checkViewport(viewport: Viewport): void {
  if (!(viewport.width >= 0 && Number.isFinite(viewport.width))) {
    throw new RangeError(`viewport width must be finite and non-negative, got ${viewport.width}`);
  }
  if (!(viewport.height >= 0 && Number.isFinite(viewport.height))) {
    throw new RangeError(`viewport height must be finite and non-negative, got ${viewport.height}`);
  }
}

function clamp(value: number, low: number, high: number): number {
  if (Number.isNaN(value)) {
    throw new RangeError("expected a number, got NaN");
  }
  return Math.min(Math.max(value, low), high);
}
