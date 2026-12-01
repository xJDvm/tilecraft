import { describe, expect, it } from "vitest";

import { MAX_TILE_BYTES } from "../src/mvt";
import { TILE_CACHE_CAPACITY, TileStore, type FetchTile, tileUrl } from "../src/tileStore";
import type { TileId } from "../src/tiles";

import { encodeLayer, encodeTile } from "./support";

const EMPTY_TILE = encodeTile([encodeLayer({})]);

const tileA: TileId = { z: 3, x: 1, y: 2 };
const tileB: TileId = { z: 3, x: 2, y: 2 };

/** Lets every pending promise and timer of the store settle. */
function settle(): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, 0));
}

/** Creates a store whose network calls are recorded and answered by `respond`. */
function harness(respond: (url: string, signal: AbortSignal) => Promise<Response>): {
  store: TileStore;
  urls: string[];
  changes: { count: number };
} {
  const urls: string[] = [];
  const changes = { count: 0 };
  const fetch: FetchTile = (url, { signal }) => {
    urls.push(url);
    return respond(url, signal);
  };
  const store = new TileStore({
    fetch,
    onChange: () => {
      changes.count += 1;
    },
  });
  return { store, urls, changes };
}

function tileResponse(body: Uint8Array, headers: Record<string, string> = {}): Response {
  const defaults = { "X-Tile-Cache": "miss", "X-Tile-Ms": "2.5" };
  return new Response(body.slice(), { headers: { ...defaults, ...headers } });
}

/** A request that never completes but rejects when its signal aborts. */
function hang(_url: string, signal: AbortSignal): Promise<Response> {
  return new Promise((_resolve, reject) => {
    signal.addEventListener("abort", () => {
      reject(new DOMException("aborted", "AbortError"));
    });
  });
}

describe("TileStore loading", () => {
  it("requests the MVT endpoint of a visible tile and decodes it", async () => {
    const { store, urls, changes } = harness(() => Promise.resolve(tileResponse(EMPTY_TILE)));
    store.sync([tileA]);
    expect(store.get(tileA)).toBeUndefined();
    await settle();
    expect(urls).toEqual([tileUrl(tileA)]);
    expect(urls[0]).toBe("/tiles/3/1/2.mvt");
    const record = store.get(tileA);
    expect(record?.state).toBe("ready");
    expect(record?.bytes).toBe(EMPTY_TILE.length);
    expect(record?.ms).toBe(2.5);
    expect(record?.layers).toHaveLength(1);
    expect(changes.count).toBe(1);
  });

  it("does not request a tile twice while it is loading or loaded", async () => {
    const { store, urls } = harness(() => Promise.resolve(tileResponse(EMPTY_TILE)));
    store.sync([tileA]);
    store.sync([tileA]);
    await settle();
    store.sync([tileA]);
    expect(urls).toHaveLength(1);
  });

  it("treats a bad or missing timing header as zero", async () => {
    const { store } = harness(() =>
      Promise.resolve(tileResponse(EMPTY_TILE, { "X-Tile-Ms": "soon" })),
    );
    store.sync([tileA]);
    await settle();
    expect(store.get(tileA)?.ms).toBe(0);
  });

  it("marks a tile failed on an HTTP error and on undecodable bytes", async () => {
    const statuses = [new Response("boom", { status: 500 }), tileResponse(Uint8Array.of(0xff))];
    const { store } = harness(() => Promise.resolve(statuses.shift() ?? tileResponse(EMPTY_TILE)));
    store.sync([tileA, tileB]);
    await settle();
    expect(store.get(tileA)).toMatchObject({ state: "failed", bytes: 0, layers: [] });
    expect(store.get(tileB)).toMatchObject({ state: "failed", bytes: 0, layers: [] });
  });

  it("rejects a body declared above the tile size limit without reading it", async () => {
    const declared = new Response(EMPTY_TILE.slice(), {
      headers: { "Content-Length": String(MAX_TILE_BYTES + 1) },
    });
    const { store } = harness(() => Promise.resolve(declared));
    store.sync([tileA]);
    await settle();
    expect(store.get(tileA)?.state).toBe("failed");
  });

  it("does not retry a failed tile while it stays in view", async () => {
    const { store, urls } = harness(() => Promise.resolve(new Response("", { status: 404 })));
    store.sync([tileA]);
    await settle();
    store.sync([tileA]);
    await settle();
    expect(urls).toHaveLength(1);
    expect(store.get(tileA)?.state).toBe("failed");
  });

  it("retries a failed tile after it left the view and came back", async () => {
    let calls = 0;
    const { store, urls } = harness(() => {
      calls += 1;
      const response =
        calls === 1 ? new Response("", { status: 500 }) : tileResponse(EMPTY_TILE);
      return Promise.resolve(response);
    });
    store.sync([tileA]);
    await settle();
    store.sync([tileB]);
    store.sync([tileA]);
    await settle();
    expect(urls).toHaveLength(3);
    expect(store.get(tileA)?.state).toBe("ready");
  });
});

describe("TileStore cancellation", () => {
  it("aborts the request of a tile that leaves the view", async () => {
    let aborted = false;
    const { store, urls, changes } = harness((url, signal) => {
      signal.addEventListener("abort", () => {
        aborted = true;
      });
      return hang(url, signal);
    });
    store.sync([tileA]);
    store.sync([tileB]);
    await settle();
    expect(aborted).toBe(true);
    expect(store.get(tileA)).toBeUndefined();
    expect(urls).toEqual([tileUrl(tileA), tileUrl(tileB)]);
    expect(changes.count).toBe(0);
  });

  it("keeps the request of a tile that stays in view", async () => {
    const { store, urls } = harness((url, signal) => {
      if (url === tileUrl(tileA)) {
        return hang(url, signal);
      }
      return Promise.resolve(tileResponse(EMPTY_TILE));
    });
    store.sync([tileA]);
    store.sync([tileA, tileB]);
    await settle();
    expect(urls).toHaveLength(2);
    expect(store.get(tileA)).toBeUndefined();
    expect(store.get(tileB)?.state).toBe("ready");
  });

  it("ignores a response that arrives after its request was aborted", async () => {
    const late: { respond?: (response: Response) => void } = {};
    const { store, changes } = harness(
      () =>
        new Promise<Response>((resolve) => {
          late.respond = resolve;
        }),
    );
    store.sync([tileA]);
    store.sync([]);
    late.respond?.(tileResponse(EMPTY_TILE));
    await settle();
    expect(store.get(tileA)).toBeUndefined();
    expect(changes.count).toBe(0);
  });
});

describe("TileStore capacity", () => {
  /** The 256 tiles of zoom 8, the largest set that fits the cache alone. */
  function fullGrid(): TileId[] {
    const tiles: TileId[] = [];
    for (let y = 0; y < 16; y++) {
      for (let x = 0; x < 16; x++) {
        tiles.push({ z: 8, x, y });
      }
    }
    return tiles;
  }

  const first: TileId = { z: 8, x: 0, y: 0 };
  const second: TileId = { z: 8, x: 1, y: 0 };
  const newcomer: TileId = { z: 9, x: 0, y: 0 };

  it("evicts the least recently used tile that is off screen", async () => {
    const { store } = harness(() => Promise.resolve(tileResponse(EMPTY_TILE)));
    const grid = fullGrid();
    expect(grid).toHaveLength(TILE_CACHE_CAPACITY);
    store.sync(grid);
    await settle();
    store.sync([newcomer]);
    expect(store.get(first)).toBeUndefined();
    expect(store.get(second)?.state).toBe("ready");
    await settle();
    expect(store.get(newcomer)?.state).toBe("ready");
  });

  it("keeps a tile that came back into view when others are evicted", async () => {
    const { store } = harness(() => Promise.resolve(tileResponse(EMPTY_TILE)));
    store.sync(fullGrid());
    await settle();
    store.sync([first]);
    store.sync([newcomer]);
    expect(store.get(first)?.state).toBe("ready");
    expect(store.get(second)).toBeUndefined();
  });
});

describe("TileStore hit rate", () => {
  it("is undefined before any response", () => {
    expect(harness(hang).store.hitRate()).toBeUndefined();
  });

  it("counts server cache hits and misses", async () => {
    const responses = [
      tileResponse(EMPTY_TILE, { "X-Tile-Cache": "hit" }),
      tileResponse(EMPTY_TILE, { "X-Tile-Cache": "miss" }),
      tileResponse(EMPTY_TILE, { "X-Tile-Cache": "hit" }),
      tileResponse(EMPTY_TILE, { "X-Tile-Cache": "hit" }),
    ];
    const { store } = harness(() => Promise.resolve(responses.shift() ?? tileResponse(EMPTY_TILE)));
    store.sync([tileA, tileB, { z: 3, x: 0, y: 0 }, { z: 3, x: 3, y: 0 }]);
    await settle();
    expect(store.hitRate()).toBe(0.75);
  });

  it("ignores responses without the cache header", async () => {
    const bare = new Response(EMPTY_TILE.slice());
    const { store } = harness(() => Promise.resolve(bare));
    store.sync([tileA]);
    await settle();
    expect(store.hitRate()).toBeUndefined();
  });
});
