import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

import { decodeTile, type Feature, MAX_TILE_BYTES, MvtError } from "../src/mvt";

import {
  bytesField,
  encodeLayer,
  encodeTile,
  mulberry32,
  randomBytes,
  type TestFeature,
  valueBool,
  valueDouble,
  valueFloat,
  valueInt,
  valueSint,
  valueString,
  valueUint,
  varintField,
} from "./support";

const FIXTURE = fileURLToPath(new URL("./fixtures/tile.mvt", import.meta.url));

const POINT = 1;
const LINE = 2;
const POLYGON = 3;

/** Geometry command ids and the `CommandInteger` helper. */
const MOVE_TO = 1;
const LINE_TO = 2;
const CLOSE_PATH = 7;
const command = (id: number, count: number): number => (count << 3) | id;

/** Decodes a tile holding one layer with the given feature; returns that feature. */
function decodeSingle(feature: TestFeature, keys: readonly string[] = []): Feature {
  const [layer] = decodeTile(encodeTile([encodeLayer({ features: [feature], keys })]));
  const decoded = layer?.features[0];
  if (decoded === undefined) {
    throw new Error("the test tile holds no feature");
  }
  return decoded;
}

/** Asserts that `decode` throws an MvtError and nothing else. */
function expectMvtError(decode: () => unknown): void {
  let caught: unknown;
  try {
    decode();
  } catch (error) {
    caught = error;
  }
  expect(caught).toBeInstanceOf(MvtError);
}

const fixture = new Uint8Array(readFileSync(FIXTURE));

describe("fixture tile written by the backend", () => {
  const [layer, ...others] = decodeTile(fixture);

  it("holds exactly one layer named features with extent 4096", () => {
    expect(others).toHaveLength(0);
    expect(layer?.name).toBe("features");
    expect(layer?.extent).toBe(4096);
    expect(layer?.version).toBe(2);
  });

  it("holds 28 points, 16 lines and 20 polygons", () => {
    const counts: Record<string, number> = {};
    for (const feature of layer?.features ?? []) {
      counts[feature.type] = (counts[feature.type] ?? 0) + 1;
    }
    expect(counts).toEqual({ point: 28, line: 16, polygon: 20 });
  });

  it("gives every polygon closed rings of at least three points", () => {
    for (const feature of layer?.features ?? []) {
      if (feature.type !== "polygon") {
        continue;
      }
      for (const part of feature.geometry) {
        expect(part.closed).toBe(true);
        expect(part.points.length).toBeGreaterThanOrEqual(3);
      }
    }
  });

  it("gives every feature string kind and name properties", () => {
    for (const feature of layer?.features ?? []) {
      expect(typeof feature.properties.get("kind")).toBe("string");
      expect(typeof feature.properties.get("name")).toBe("string");
    }
  });

  it("keeps every coordinate inside the tile plus its 64-unit buffer", () => {
    for (const feature of layer?.features ?? []) {
      for (const part of feature.geometry) {
        for (const [x, y] of part.points) {
          expect(x).toBeGreaterThanOrEqual(-64);
          expect(x).toBeLessThanOrEqual(4096 + 64);
          expect(y).toBeGreaterThanOrEqual(-64);
          expect(y).toBeLessThanOrEqual(4096 + 64);
        }
      }
    }
  });
});

describe("examples from the MVT specification", () => {
  it("decodes the point example (25, 17) from [9, 50, 34]", () => {
    const feature = decodeSingle({ type: POINT, geometry: [9, 50, 34] });
    expect(feature.type).toBe("point");
    expect(feature.geometry).toEqual([{ points: [[25, 17]], closed: false }]);
  });

  it("decodes the linestring example from [9, 4, 4, 18, 0, 16, 16, 0]", () => {
    const feature = decodeSingle({ type: LINE, geometry: [9, 4, 4, 18, 0, 16, 16, 0] });
    expect(feature.type).toBe("line");
    expect(feature.geometry).toEqual([
      {
        points: [
          [2, 2],
          [2, 10],
          [10, 10],
        ],
        closed: false,
      },
    ]);
  });

  it("decodes the polygon example from [9, 6, 12, 18, 10, 12, 24, 44, 15]", () => {
    const feature = decodeSingle({ type: POLYGON, geometry: [9, 6, 12, 18, 10, 12, 24, 44, 15] });
    expect(feature.type).toBe("polygon");
    expect(feature.geometry).toEqual([
      {
        points: [
          [3, 6],
          [8, 12],
          [20, 34],
        ],
        closed: true,
      },
    ]);
  });
});

describe("feature and layer fields", () => {
  it("reads the feature id and resolves tags through keys and values", () => {
    // Features are written before keys and values, as many encoders do.
    const layer = encodeLayer({
      features: [{ id: 77, type: POINT, tags: [0, 0, 1, 1, 2, 2], geometry: [9, 50, 34] }],
      keys: ["name", "population", "capital"],
      values: [valueString("Ardo"), valueUint(120), valueBool(true)],
    });
    const [decoded] = decodeTile(encodeTile([layer]))[0]?.features ?? [];
    expect(decoded?.id).toBe(77);
    expect([...(decoded?.properties ?? new Map()).entries()]).toEqual([
      ["name", "Ardo"],
      ["population", 120],
      ["capital", true],
    ]);
  });

  it("decodes every value type", () => {
    const layer = encodeLayer({
      features: [{ type: POINT, tags: [0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6], geometry: [9, 50, 34] }],
      keys: ["string", "uint", "int", "sint", "float", "double", "bool"],
      values: [
        valueString("text"),
        valueUint(3_000_000_000),
        valueInt(-1n),
        valueSint(-7),
        valueFloat(1.5),
        valueDouble(-2.25),
        valueBool(false),
      ],
    });
    const [decoded] = decodeTile(encodeTile([layer]))[0]?.features ?? [];
    expect(Object.fromEntries(decoded?.properties ?? [])).toEqual({
      string: "text",
      uint: 3_000_000_000,
      int: -1,
      sint: -7,
      float: 1.5,
      double: -2.25,
      bool: false,
    });
  });

  it("decodes int64 extremes through the 64-bit path", () => {
    const layer = encodeLayer({
      features: [{ type: POINT, tags: [0, 0, 1, 1], geometry: [9, 50, 34] }],
      keys: ["min", "max"],
      values: [valueInt(-(1n << 63n)), valueInt((1n << 63n) - 1n)],
    });
    const [decoded] = decodeTile(encodeTile([layer]))[0]?.features ?? [];
    expect(decoded?.properties.get("min")).toBe(-(2 ** 63));
    expect(decoded?.properties.get("max")).toBe(2 ** 63);
  });

  it("decodes a tile without layers to an empty array", () => {
    expect(decodeTile(new Uint8Array(0))).toEqual([]);
  });

  it("decodes a feature without geometry as unknown with no parts", () => {
    expect(decodeSingle({})).toMatchObject({ id: 0, type: "unknown", geometry: [] });
  });

  it("decodes a MoveTo with count two as two single-point parts", () => {
    const feature = decodeSingle({ type: POINT, geometry: [command(MOVE_TO, 2), 2, 2, 2, 2] });
    expect(feature.geometry).toEqual([
      { points: [[1, 1]], closed: false },
      { points: [[2, 2]], closed: false },
    ]);
  });

  it("skips unknown fields at tile, layer and feature level", () => {
    const feature = [...varintField(3, POINT), ...varintField(9, 1), ...bytesField(4, [9, 50, 34])];
    const layer = [...encodeLayer({}), ...varintField(9, 1), ...bytesField(2, feature)];
    const tile = [...bytesField(3, layer), ...varintField(4, 1)];
    const [decoded] = decodeTile(Uint8Array.from(tile));
    expect(decoded?.features[0]?.geometry).toEqual([{ points: [[25, 17]], closed: false }]);
  });
});

describe("invalid tiles", () => {
  it("rejects a tile longer than MAX_TILE_BYTES", () => {
    expectMvtError(() => decodeTile(new Uint8Array(MAX_TILE_BYTES + 1)));
  });

  it("rejects a tile whose last layer is cut short", () => {
    expectMvtError(() => decodeTile(fixture.subarray(0, fixture.length - 1)));
  });

  it("rejects a field with an unsupported wire type", () => {
    expectMvtError(() => decodeTile(Uint8Array.from([0x0b])));
  });

  it("rejects a layer name whose wire type is not length-delimited", () => {
    expectMvtError(() => decodeTile(encodeTile([varintField(1, 5)])));
  });

  it("rejects a layer name that is not valid UTF-8", () => {
    expectMvtError(() => decodeTile(encodeTile([bytesField(1, [0xff])])));
  });

  it("rejects a key that is not valid UTF-8", () => {
    expectMvtError(() => decodeTile(encodeTile([bytesField(3, [0xff])])));
  });

  it.each([0, 65537])("rejects extent %i", (extent) => {
    expectMvtError(() => decodeTile(encodeTile([encodeLayer({ extent })])));
  });

  it("rejects a value message that holds no value", () => {
    expectMvtError(() => decodeTile(encodeTile([encodeLayer({ values: [[]] })])));
  });

  it("rejects an unknown geometry type", () => {
    expectMvtError(() => decodeSingle({ type: 4, geometry: [9, 50, 34] }));
  });

  it("rejects an odd number of tag indices", () => {
    expectMvtError(() => decodeSingle({ type: POINT, tags: [0], geometry: [9, 50, 34] }, ["a"]));
  });

  it("rejects a key index outside the layer keys", () => {
    expectMvtError(() =>
      decodeSingle({ type: POINT, tags: [1, 0], geometry: [9, 50, 34] }, ["a"]),
    );
  });

  it("rejects a value index outside the layer values", () => {
    const layer = encodeLayer({
      features: [{ type: POINT, tags: [0, 3], geometry: [9, 50, 34] }],
      keys: ["a"],
      values: [valueString("x")],
    });
    expectMvtError(() => decodeTile(encodeTile([layer])));
  });

  it("rejects a packed word above uint32", () => {
    expectMvtError(() => decodeSingle({ type: POINT, geometry: [2 ** 32] }));
  });
});

describe("invalid geometry", () => {
  it.each([
    ["unknown command id 3", [command(3, 1), 0, 0]],
    ["LineTo before any MoveTo", [command(LINE_TO, 1), 2, 2]],
    ["ClosePath before any MoveTo", [command(CLOSE_PATH, 1)]],
    ["MoveTo with count zero", [command(MOVE_TO, 0), 2, 2]],
    ["ClosePath with count two", [command(MOVE_TO, 1), 2, 2, command(CLOSE_PATH, 2)]],
    ["parameters cut short", [command(MOVE_TO, 1), 50]],
    ["LineTo after ClosePath", [command(MOVE_TO, 1), 2, 2, command(CLOSE_PATH, 1), command(LINE_TO, 1), 2, 2]],
    ["ClosePath twice", [command(MOVE_TO, 1), 2, 2, command(CLOSE_PATH, 1), command(CLOSE_PATH, 1)]],
    [
      "coordinate beyond sint32",
      [command(MOVE_TO, 1), 4294967294, 0, command(MOVE_TO, 1), 4294967294, 0],
    ],
  ])("rejects %s", (_name, geometry) => {
    expectMvtError(() => decodeSingle({ type: POLYGON, geometry }));
  });

  it("rejects a line with a single point", () => {
    expectMvtError(() => decodeSingle({ type: LINE, geometry: [9, 50, 34] }));
  });

  it("rejects a point feature that carries a LineTo", () => {
    expectMvtError(() => decodeSingle({ type: POINT, geometry: [9, 50, 34, 10, 2, 2] }));
  });

  it("rejects a polygon ring that is never closed", () => {
    expectMvtError(() => decodeSingle({ type: POLYGON, geometry: [9, 6, 12, 18, 10, 12, 24, 44] }));
  });

  it("rejects a polygon ring of two points", () => {
    expectMvtError(() => decodeSingle({ type: POLYGON, geometry: [9, 6, 12, 10, 12, 15] }));
  });

  it("accepts a polygon ring of exactly three points", () => {
    const feature = decodeSingle({ type: POLYGON, geometry: [9, 6, 12, 18, 2, 2, 2, 2, 15] });
    expect(feature.geometry[0]?.points).toHaveLength(3);
  });
});

describe("fuzzing", () => {
  it("accepts or rejects every prefix of the fixture with an MvtError", () => {
    for (let length = 0; length < fixture.length; length++) {
      const prefix = fixture.subarray(0, length);
      try {
        decodeTile(prefix);
      } catch (error) {
        expect(error).toBeInstanceOf(MvtError);
      }
    }
  });

  it("accepts or rejects single-byte mutations of the fixture with an MvtError", () => {
    const random = mulberry32(19);
    for (let i = 0; i < 1000; i++) {
      const mutated = fixture.slice();
      const index = Math.floor(random() * mutated.length);
      mutated[index] = Math.floor(random() * 256);
      try {
        decodeTile(mutated);
      } catch (error) {
        expect(error).toBeInstanceOf(MvtError);
      }
    }
  });

  it("accepts or rejects random bytes with an MvtError", () => {
    const random = mulberry32(23);
    for (let i = 0; i < 1000; i++) {
      const bytes = randomBytes(random, Math.floor(random() * 96));
      try {
        decodeTile(bytes);
      } catch (error) {
        expect(error).toBeInstanceOf(MvtError);
      }
    }
  });
});
