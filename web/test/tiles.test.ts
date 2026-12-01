import { describe, expect, it } from "vitest";

import {
  type Bounds,
  lonlatToUnit,
  MAX_LAT,
  MAX_ZOOM,
  tileBounds,
  tileForUnit,
  tileId,
  tilesForBbox,
  unitToLonlat,
} from "../src/tiles";

import { mulberry32 } from "./support";

describe("lonlatToUnit reference values from backend/src/tilecraft/mercator.py", () => {
  it.each([
    [10, 40, 0.5277777777777778, 0.3785791577410809],
    [-122.4194, 37.7749, 0.15994611111111118, 0.38652093672172827],
    [179.9, -60.5, 0.9997222222222222, 0.7123993798677073],
    [0, 0, 0.5, 0.5],
  ])("projects (%f, %f)", (lon, lat, u, v) => {
    const [gotU, gotV] = lonlatToUnit(lon, lat);
    expect(gotU).toBeCloseTo(u, 12);
    expect(gotV).toBeCloseTo(v, 12);
  });

  it("maps the antimeridian and the clamped poles to the square's edges", () => {
    expect(lonlatToUnit(-180, MAX_LAT)).toEqual([0, 0]);
    expect(lonlatToUnit(180, -MAX_LAT)[0]).toBeCloseTo(1, 12);
    expect(lonlatToUnit(180, -MAX_LAT)[1]).toBeCloseTo(1, 12);
  });

  it("clamps latitudes beyond the Mercator limit", () => {
    expect(lonlatToUnit(5, 90)).toEqual(lonlatToUnit(5, MAX_LAT));
    expect(lonlatToUnit(5, -90)).toEqual(lonlatToUnit(5, -MAX_LAT));
  });

  it.each([
    [Number.NaN, 0],
    [0, Number.POSITIVE_INFINITY],
    [180.0001, 0],
    [-180.0001, 0],
  ])("rejects lon=%f lat=%f", (lon, lat) => {
    expect(() => lonlatToUnit(lon, lat)).toThrow(RangeError);
  });
});

describe("unitToLonlat", () => {
  it("inverts lonlatToUnit within 1e-9 degrees across the valid square", () => {
    const random = mulberry32(5);
    for (let i = 0; i < 2000; i++) {
      const lon = random() * 360 - 180;
      const lat = random() * 2 * MAX_LAT - MAX_LAT;
      const [u, v] = lonlatToUnit(lon, lat);
      const [lon2, lat2] = unitToLonlat(u, v);
      expect(Math.abs(lon2 - lon)).toBeLessThan(1e-9);
      expect(Math.abs(lat2 - lat)).toBeLessThan(1e-9);
    }
  });
});

describe("tileId", () => {
  it("accepts the corners of every zoom level", () => {
    expect(tileId(0, 0, 0)).toEqual({ z: 0, x: 0, y: 0 });
    expect(tileId(MAX_ZOOM, 2 ** MAX_ZOOM - 1, 2 ** MAX_ZOOM - 1)).toEqual({
      z: MAX_ZOOM,
      x: 2 ** MAX_ZOOM - 1,
      y: 2 ** MAX_ZOOM - 1,
    });
  });

  it.each([
    ["zoom above the maximum", MAX_ZOOM + 1, 0, 0],
    ["negative zoom", -1, 0, 0],
    ["fractional zoom", 1.5, 0, 0],
    ["x equal to 2^z", 1, 2, 0],
    ["negative x", 1, -1, 0],
    ["fractional y", 2, 0, 0.5],
    ["y equal to 2^z", 2, 0, 4],
  ])("rejects %s", (_name, z, x, y) => {
    expect(() => tileId(z, x, y)).toThrow(RangeError);
  });
});

describe("tileBounds", () => {
  it("returns the normalized rectangle of a tile", () => {
    expect(tileBounds({ z: 3, x: 5, y: 2 })).toEqual([0.625, 0.25, 0.75, 0.375]);
    expect(tileBounds({ z: 0, x: 0, y: 0 })).toEqual([0, 0, 1, 1]);
  });
});

describe("tileForUnit", () => {
  it("finds the containing tile, matching the backend", () => {
    expect(tileForUnit(0.3, 0.7, 2)).toEqual({ z: 2, x: 1, y: 2 });
    expect(tileForUnit(1, 1, 5)).toEqual({ z: 5, x: 31, y: 31 });
    expect(tileForUnit(0.25, 0.5, 2)).toEqual({ z: 2, x: 1, y: 2 });
  });

  it("assigns the square's far edges to the last tile", () => {
    expect(tileForUnit(1, 0, 3)).toEqual({ z: 3, x: 7, y: 0 });
    expect(tileForUnit(0, 1, 3)).toEqual({ z: 3, x: 0, y: 7 });
  });

  it("returns a tile whose bounds contain random points", () => {
    const random = mulberry32(13);
    for (let i = 0; i < 1000; i++) {
      const z = Math.floor(random() * (MAX_ZOOM + 1));
      const u = random();
      const v = random();
      const [u0, v0, u1, v1] = tileBounds(tileForUnit(u, v, z));
      expect(u0).toBeLessThanOrEqual(u);
      expect(v0).toBeLessThanOrEqual(v);
      expect(u1).toBeGreaterThanOrEqual(u);
      expect(v1).toBeGreaterThanOrEqual(v);
    }
  });

  it.each([
    ["u above 1", 1.5, 0.5, 2],
    ["v below 0", 0.5, -0.1, 2],
    ["NaN", Number.NaN, 0.5, 2],
    ["zoom out of range", 0.5, 0.5, MAX_ZOOM + 1],
  ])("rejects %s", (_name, u, v, z) => {
    expect(() => tileForUnit(u, v, z)).toThrow(RangeError);
  });
});

describe("tilesForBbox", () => {
  it("lists tiles in row-major order, matching the backend", () => {
    expect(tilesForBbox([0.2, 0.2, 0.6, 0.4], 2)).toEqual([
      { z: 2, x: 0, y: 0 },
      { z: 2, x: 1, y: 0 },
      { z: 2, x: 2, y: 0 },
      { z: 2, x: 0, y: 1 },
      { z: 2, x: 1, y: 1 },
      { z: 2, x: 2, y: 1 },
    ]);
  });

  it("covers the whole square at zoom 0 with one tile", () => {
    expect(tilesForBbox([0, 0, 1, 1], 0)).toEqual([{ z: 0, x: 0, y: 0 }]);
  });

  it("returns the single tile of a degenerate rectangle", () => {
    expect(tilesForBbox([0.5, 0.5, 0.5, 0.5], 1)).toEqual([{ z: 1, x: 1, y: 1 }]);
  });

  it("includes tiles that only share an edge with the rectangle", () => {
    expect(tilesForBbox([0.25, 0.25, 0.5, 0.5], 2)).toHaveLength(4);
  });

  it.each<[string, Bounds]>([
    ["reversed u", [0.6, 0, 0.2, 1]],
    ["reversed v", [0, 0.6, 1, 0.2]],
    ["an edge outside the square", [0, 0, 1.2, 1]],
  ])("rejects a bbox with %s", (_name, bbox) => {
    expect(() => tilesForBbox(bbox, 2)).toThrow(RangeError);
  });
});
