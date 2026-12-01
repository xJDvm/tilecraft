/**
 * In-memory store of decoded tiles with request cancellation.
 *
 * {@link TileStore.sync} is called with the tiles on screen. It starts a
 * request for each tile that is not known yet, aborts the requests of tiles
 * that left the view before they finished, and keeps at most
 * {@link TILE_CACHE_CAPACITY} tiles, evicting the least recently used ones
 * that are off screen. A failed tile is retried only after it has left the
 * view, so a broken server does not cause a request loop.
 */

import { type Layer, decodeTile, MAX_TILE_BYTES } from "./mvt";
import type { TileId } from "./tiles";

/** Largest number of tiles held in memory, loaded or in flight. */
export const TILE_CACHE_CAPACITY = 256;

/** Completed tile held by the store. Tiles still loading have no record. */
export interface TileRecord {
  readonly tile: TileId;
  readonly state: "ready" | "failed";
  /** Decoded layers; empty unless ready. */
  readonly layers: readonly Layer[];
  /** Size of the response body in bytes; zero unless ready. */
  readonly bytes: number;
  /** Render time reported by the server in `X-Tile-Ms`; zero unless ready. */
  readonly ms: number;
}

/** Fetch function used by the store; `fetch` in the browser. */
export type FetchTile = (url: string, init: { readonly signal: AbortSignal }) => Promise<Response>;

/** Options of a {@link TileStore}. */
export interface TileStoreOptions {
  /** Called whenever a tile finishes loading, successfully or not. */
  readonly onChange: () => void;
  /** Network access; defaults to the global `fetch`. */
  readonly fetch?: FetchTile;
}

/** Path of the MVT endpoint for a tile, relative so the dev proxy applies. */
export function tileUrl(tile: TileId): string {
  return `/tiles/${tile.z}/${tile.x}/${tile.y}.mvt`;
}

/** Stable key of a tile. */
function tileKey(tile: TileId): string {
  return `${tile.z}/${tile.x}/${tile.y}`;
}

/** Keeps decoded tiles for the current view and cancels the rest. */
export class TileStore {
  readonly #records = new Map<string, TileRecord>();
  readonly #pending = new Map<string, AbortController>();
  readonly #options: TileStoreOptions;
  readonly #fetch: FetchTile;
  #hits = 0;
  #misses = 0;

  /** Creates an empty store. */
  constructor(options: TileStoreOptions) {
    this.#options = options;
    this.#fetch = options.fetch ?? ((url, init) => fetch(url, init));
  }

  /**
   * Brings the store in line with the tiles on screen. Requests of tiles
   * not in `visible` are aborted, failed tiles not in `visible` are
   * forgotten, and missing visible tiles are requested.
   */
  sync(visible: readonly TileId[]): void {
    const wanted = new Set(visible.map(tileKey));
    for (const [key, controller] of this.#pending) {
      if (!wanted.has(key)) {
        controller.abort();
        this.#pending.delete(key);
      }
    }
    for (const [key, record] of this.#records) {
      if (!wanted.has(key) && record.state === "failed") {
        this.#records.delete(key);
      }
    }
    for (const tile of visible) {
      const key = tileKey(tile);
      const record = this.#records.get(key);
      if (record !== undefined) {
        // Re-inserting moves the tile to the most recently used end.
        this.#records.delete(key);
        this.#records.set(key, record);
      } else if (!this.#pending.has(key)) {
        this.#start(tile, key);
      }
    }
    this.#evict(wanted);
  }

  /** Completed record of a tile, or `undefined` if it is unknown or still loading. */
  get(tile: TileId): TileRecord | undefined {
    return this.#records.get(tileKey(tile));
  }

  /**
   * Share of server responses that were cache hits, over the responses
   * received so far; `undefined` before the first response.
   */
  hitRate(): number | undefined {
    const total = this.#hits + this.#misses;
    return total === 0 ? undefined : this.#hits / total;
  }

  #start(tile: TileId, key: string): void {
    const controller = new AbortController();
    this.#pending.set(key, controller);
    void this.#load(tile, key, controller);
  }

  async #load(tile: TileId, key: string, controller: AbortController): Promise<void> {
    let record: TileRecord;
    try {
      record = await this.#fetchRecord(tile, controller.signal);
    } catch {
      record = { tile, state: "failed", layers: [], bytes: 0, ms: 0 };
    }
    if (controller.signal.aborted) {
      return;
    }
    this.#pending.delete(key);
    this.#records.set(key, record);
    this.#options.onChange();
  }

  async #fetchRecord(tile: TileId, signal: AbortSignal): Promise<TileRecord> {
    const response = await this.#fetch(tileUrl(tile), { signal });
    if (!response.ok) {
      throw new Error(`tile request failed with status ${response.status}`);
    }
    const declared = response.headers.get("Content-Length");
    if (declared !== null && Number(declared) > MAX_TILE_BYTES) {
      throw new RangeError(`tile body of ${declared} bytes exceeds the limit`);
    }
    const data = new Uint8Array(await response.arrayBuffer());
    const layers = decodeTile(data);
    const cache = response.headers.get("X-Tile-Cache");
    if (cache === "hit") {
      this.#hits += 1;
    } else if (cache === "miss") {
      this.#misses += 1;
    }
    const ms = Number(response.headers.get("X-Tile-Ms"));
    return {
      tile,
      state: "ready",
      layers,
      bytes: data.length,
      ms: Number.isFinite(ms) && ms >= 0 ? ms : 0,
    };
  }

  #evict(visible: ReadonlySet<string>): void {
    for (const key of this.#records.keys()) {
      if (this.#records.size + this.#pending.size <= TILE_CACHE_CAPACITY) {
        return;
      }
      if (!visible.has(key)) {
        this.#records.delete(key);
      }
    }
  }
}
