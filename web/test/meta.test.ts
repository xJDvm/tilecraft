import { describe, expect, it } from "vitest";

import { loadMeta, MAX_META_CHARS, parseMeta } from "../src/meta";
import { lonlatToUnit } from "../src/tiles";

const VALID = {
  name: "sample",
  bounds: [0, 30, 20, 45],
  features: 3,
  version: "abc",
};

describe("parseMeta", () => {
  it("converts the bounds to normalized coordinates", () => {
    const meta = parseMeta(VALID);
    expect(meta.name).toBe("sample");
    const [u0, v0] = lonlatToUnit(0, 45);
    const [u1, v1] = lonlatToUnit(20, 30);
    expect(meta.bounds).toEqual([u0, v0, u1, v1]);
    expect(meta.bounds[0]).toBeLessThan(meta.bounds[2]);
    expect(meta.bounds[1]).toBeLessThan(meta.bounds[3]);
  });

  it("rejects values that are not objects", () => {
    expect(() => parseMeta(null)).toThrow(TypeError);
    expect(() => parseMeta("meta")).toThrow(TypeError);
    expect(() => parseMeta([])).toThrow(TypeError);
  });

  it("rejects a missing or non-string name", () => {
    expect(() => parseMeta({ bounds: [0, 0, 1, 1] })).toThrow(TypeError);
    expect(() => parseMeta({ name: 3, bounds: [0, 0, 1, 1] })).toThrow(TypeError);
  });

  it("rejects bounds that are not four finite numbers", () => {
    expect(() => parseMeta({ name: "x" })).toThrow(TypeError);
    expect(() => parseMeta({ name: "x", bounds: [0, 0, 1] })).toThrow(TypeError);
    expect(() => parseMeta({ name: "x", bounds: [0, 0, 1, "1"] })).toThrow(TypeError);
    expect(() => parseMeta({ name: "x", bounds: [0, 0, 1, Number.NaN] })).toThrow(TypeError);
  });

  it("rejects longitudes and latitudes out of range", () => {
    expect(() => parseMeta({ name: "x", bounds: [-181, 0, 0, 1] })).toThrow(RangeError);
    expect(() => parseMeta({ name: "x", bounds: [0, 0, 181, 1] })).toThrow(RangeError);
  });

  it("rejects unordered bounds", () => {
    expect(() => parseMeta({ name: "x", bounds: [10, 0, 5, 1] })).toThrow(RangeError);
    expect(() => parseMeta({ name: "x", bounds: [0, 10, 1, 5] })).toThrow(RangeError);
  });

  it("accepts a degenerate extent", () => {
    expect(() => parseMeta({ name: "x", bounds: [3, 4, 3, 4] })).not.toThrow();
  });
});

describe("loadMeta", () => {
  it("parses a successful response", async () => {
    const fetchMeta = (): Promise<Response> =>
      Promise.resolve(new Response(JSON.stringify(VALID), { status: 200 }));
    const meta = await loadMeta(fetchMeta);
    expect(meta.name).toBe("sample");
  });

  it("requests the /meta path", async () => {
    const urls: string[] = [];
    const fetchMeta = (url: string): Promise<Response> => {
      urls.push(url);
      return Promise.resolve(new Response(JSON.stringify(VALID)));
    };
    await loadMeta(fetchMeta);
    expect(urls).toEqual(["/meta"]);
  });

  it("rejects a failed status", async () => {
    const fetchMeta = (): Promise<Response> =>
      Promise.resolve(new Response("nope", { status: 503 }));
    await expect(loadMeta(fetchMeta)).rejects.toThrow("503");
  });

  it("rejects a document over the size limit before parsing it", async () => {
    const fetchMeta = (): Promise<Response> =>
      Promise.resolve(new Response("x".repeat(MAX_META_CHARS + 1)));
    await expect(loadMeta(fetchMeta)).rejects.toThrow(RangeError);
  });

  it("rejects text that is not JSON", async () => {
    const fetchMeta = (): Promise<Response> => Promise.resolve(new Response("{not json"));
    await expect(loadMeta(fetchMeta)).rejects.toThrow(SyntaxError);
  });
});
