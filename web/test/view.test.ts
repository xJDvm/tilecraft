import { describe, expect, it } from "vitest";

import { MAX_ZOOM, type Bounds, type TileId } from "../src/tiles";
import {
  type Camera,
  clampCamera,
  fitCamera,
  panBy,
  tileRect,
  TILE_PX,
  unitToScreen,
  screenToUnit,
  visibleTiles,
  worldSize,
  zoomAt,
} from "../src/view";

import { mulberry32 } from "./support";

const WORLD_CENTER = (zoom: number): Camera => ({ centerU: 0.5, centerV: 0.5, zoom });

function keys(tiles: readonly TileId[]): string[] {
  return tiles.map((tile) => `${tile.z}/${tile.x}/${tile.y}`);
}

describe("visibleTiles", () => {
  it("shows the single world tile at zoom 0", () => {
    expect(keys(visibleTiles(WORLD_CENTER(0), { width: 256, height: 256 }))).toEqual(["0/0/0"]);
  });

  it("covers the four tiles around the centre at zoom 1", () => {
    expect(keys(visibleTiles(WORLD_CENTER(1), { width: 256, height: 256 }))).toEqual([
      "1/0/0",
      "1/1/0",
      "1/0/1",
      "1/1/1",
    ]);
  });

  it("omits tiles that only touch the viewport along an edge", () => {
    // Centred on tile 1/0/0 exactly: its right and bottom edges are at the
    // viewport edges, so the neighbours are not visible.
    const camera: Camera = { centerU: 0.25, centerV: 0.25, zoom: 1 };
    expect(keys(visibleTiles(camera, { width: 256, height: 256 }))).toEqual(["1/0/0"]);
  });

  it("returns a single tile at a corner of the world", () => {
    const camera: Camera = { centerU: 0, centerV: 0, zoom: 2 };
    expect(keys(visibleTiles(camera, { width: 100, height: 100 }))).toEqual(["2/0/0"]);
  });

  it("clamps to the world when the viewport is larger than it", () => {
    expect(keys(visibleTiles(WORLD_CENTER(0), { width: 4000, height: 3000 }))).toEqual([
      "0/0/0",
    ]);
  });

  it("uses the integer zoom floor for fractional zoom", () => {
    const tiles = visibleTiles(WORLD_CENTER(1.9), { width: 100, height: 100 });
    expect(tiles.every((tile) => tile.z === 1)).toBe(true);
  });

  it("returns at least one tile for an empty viewport", () => {
    expect(keys(visibleTiles(WORLD_CENTER(3), { width: 0, height: 0 }))).toHaveLength(1);
  });

  it("lists tiles row by row, left to right", () => {
    const tiles = visibleTiles(WORLD_CENTER(3), { width: 900, height: 700 });
    for (let i = 1; i < tiles.length; i++) {
      const previous = tiles[i - 1];
      const current = tiles[i];
      if (previous === undefined || current === undefined) {
        throw new Error("index out of range");
      }
      const ordered =
        previous.y < current.y || (previous.y === current.y && previous.x < current.x);
      expect(ordered).toBe(true);
    }
  });

  it("clamps the zoom and the centre before tiling", () => {
    const tiles = visibleTiles({ centerU: 2, centerV: -1, zoom: 99 }, { width: 10, height: 10 });
    expect(tiles.every((tile) => tile.z === MAX_ZOOM)).toBe(true);
    expect(tiles.every((tile) => tile.y === 0)).toBe(true);
  });

  it("rejects a negative or non-finite viewport", () => {
    expect(() => visibleTiles(WORLD_CENTER(0), { width: -1, height: 10 })).toThrow(RangeError);
    expect(() => visibleTiles(WORLD_CENTER(0), { width: 10, height: Infinity })).toThrow(
      RangeError,
    );
  });

  it("matches a brute-force scan of the tiles on screen", () => {
    const random = mulberry32(7);
    for (let trial = 0; trial < 300; trial++) {
      const zoom = random() * 6;
      const camera: Camera = { centerU: random(), centerV: random(), zoom };
      const viewport = { width: 1 + random() * 1500, height: 1 + random() * 1500 };
      const z = Math.floor(zoom);
      const n = 2 ** z;
      const expected: string[] = [];
      for (let y = 0; y < n; y++) {
        for (let x = 0; x < n; x++) {
          const rect = tileRect(camera, viewport, { z, x, y });
          const overlaps =
            rect.left < viewport.width &&
            rect.left + rect.size > 0 &&
            rect.top < viewport.height &&
            rect.top + rect.size > 0;
          if (overlaps) {
            expected.push(`${z}/${x}/${y}`);
          }
        }
      }
      expect(keys(visibleTiles(camera, viewport))).toEqual(expected);
    }
  });
});

describe("fitCamera", () => {
  it("centres on the bounds and shows them inside the viewport", () => {
    const bounds: Bounds = [0.2, 0.3, 0.45, 0.4];
    const viewport = { width: 800, height: 600 };
    const camera = fitCamera(bounds, viewport);
    expect(camera.centerU).toBeCloseTo(0.325, 12);
    expect(camera.centerV).toBeCloseTo(0.35, 12);
    const [left, top] = unitToScreen(camera, viewport, bounds[0], bounds[1]);
    const [right, bottom] = unitToScreen(camera, viewport, bounds[2], bounds[3]);
    expect(left).toBeGreaterThanOrEqual(-1e-9);
    expect(top).toBeGreaterThanOrEqual(-1e-9);
    expect(right).toBeLessThanOrEqual(viewport.width + 1e-9);
    expect(bottom).toBeLessThanOrEqual(viewport.height + 1e-9);
  });

  it("caps the zoom at the maximum for a degenerate extent", () => {
    expect(fitCamera([0.5, 0.5, 0.5, 0.5], { width: 300, height: 300 }).zoom).toBe(MAX_ZOOM);
  });

  it("rejects a viewport without area", () => {
    expect(() => fitCamera([0, 0, 1, 1], { width: 0, height: 300 })).toThrow(RangeError);
  });
});

describe("screen geometry", () => {
  it("places a tile of the camera's own zoom at TILE_PX pixels", () => {
    const camera = WORLD_CENTER(2.5);
    const rect = tileRect(camera, { width: 0, height: 0 }, { z: 2, x: 0, y: 0 });
    expect(rect.size).toBeCloseTo(TILE_PX * 2 ** 0.5, 9);
  });

  it("round-trips screen and normalized coordinates", () => {
    const camera: Camera = { centerU: 0.3, centerV: 0.6, zoom: 4.2 };
    const viewport = { width: 640, height: 480 };
    const [u, v] = screenToUnit(camera, viewport, 123.5, 77.25);
    const [x, y] = unitToScreen(camera, viewport, u, v);
    expect(x).toBeCloseTo(123.5, 9);
    expect(y).toBeCloseTo(77.25, 9);
  });

  it("keeps the point under the cursor fixed while zooming", () => {
    const camera: Camera = { centerU: 0.4, centerV: 0.4, zoom: 3 };
    const viewport = { width: 500, height: 400 };
    const before = screenToUnit(camera, viewport, 90, 310);
    const zoomed = zoomAt(camera, viewport, 90, 310, 5.5);
    const after = screenToUnit(zoomed, viewport, 90, 310);
    expect(zoomed.zoom).toBe(5.5);
    expect(after[0]).toBeCloseTo(before[0], 9);
    expect(after[1]).toBeCloseTo(before[1], 9);
  });

  it("clamps zoom requests to the supported range", () => {
    const viewport = { width: 300, height: 300 };
    expect(zoomAt(WORLD_CENTER(2), viewport, 150, 150, -4).zoom).toBe(0);
    expect(zoomAt(WORLD_CENTER(2), viewport, 150, 150, 40).zoom).toBe(MAX_ZOOM);
  });

  it("pans so that the content follows the pointer", () => {
    const camera = WORLD_CENTER(1);
    const moved = panBy(camera, 128, 0);
    // One pixel of drag at zoom 1 is 1 / 512 of the world.
    expect(moved.centerU).toBeCloseTo(0.5 - 128 / worldSize(1), 12);
    expect(moved.centerV).toBe(0.5);
  });

  it("keeps the centre inside the world while panning", () => {
    const moved = panBy(WORLD_CENTER(1), -1e6, 1e6);
    expect(moved.centerU).toBe(1);
    expect(moved.centerV).toBe(0);
  });

  it("rejects NaN in camera fields", () => {
    expect(() => clampCamera({ centerU: Number.NaN, centerV: 0, zoom: 0 })).toThrow(RangeError);
  });
});
