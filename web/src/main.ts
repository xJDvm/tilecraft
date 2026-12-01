/**
 * Viewer entry point: wires the camera, the tile store, the canvas renderer,
 * pointer and wheel input, the controls and the stats panel together.
 */

import "./style.css";
import { formatBytes, formatMs } from "./format";
import { loadMeta } from "./meta";
import { rampGradient } from "./ramp";
import { drawScene, type TileCost, type ViewTile } from "./render";
import { type TileRecord, TileStore } from "./tileStore";
import type { Bounds, TileId } from "./tiles";
import { type Camera, fitCamera, panBy, type Viewport, visibleTiles, zoomAt } from "./view";

/** Unit of the grid cost colours. */
type CostMetric = "bytes" | "ms";

/** A point in CSS pixels relative to the canvas. */
interface Point2 {
  readonly x: number;
  readonly y: number;
}

/** Bounds of the whole world, used when the dataset bounds are unavailable. */
const WORLD: Bounds = [0, 0, 1, 1];

/** Zoom levels changed per CSS pixel of wheel movement. */
const WHEEL_ZOOM_PER_PX = 0.002;

/** CSS pixels per wheel line, for browsers that report wheel deltas in lines. */
const WHEEL_LINE_PX = 16;

/** Returns the element with the given `data-testid`, checked against its expected type. */
function byTestId<T extends HTMLElement>(testId: string, kind: { new (): T }): T {
  const element = document.querySelector(`[data-testid="${testId}"]`);
  if (!(element instanceof kind)) {
    throw new Error(`viewer markup lacks a ${kind.name} with data-testid "${testId}"`);
  }
  return element;
}

/** The cost of a loaded tile in the selected unit. */
function costOf(record: TileRecord, metric: CostMetric): TileCost {
  return metric === "bytes"
    ? { value: record.bytes, label: formatBytes(record.bytes) }
    : { value: record.ms, label: formatMs(record.ms) };
}

function main(): void {
  const canvas = byTestId("canvas", HTMLCanvasElement);
  const canvasContext = canvas.getContext("2d");
  if (canvasContext === null) {
    throw new Error("the browser provides no 2D canvas context");
  }
  const context: CanvasRenderingContext2D = canvasContext;
  const gridToggle = byTestId("toggle-grid", HTMLInputElement);
  const vertexToggle = byTestId("toggle-vertices", HTMLInputElement);
  const metricSelect = byTestId("cost-metric", HTMLSelectElement);
  const statZoom = byTestId("stat-zoom", HTMLElement);
  const statTiles = byTestId("stat-tiles", HTMLElement);
  const statBytes = byTestId("stat-bytes", HTMLElement);
  const statHitRate = byTestId("stat-hit-rate", HTMLElement);
  const statSlowest = byTestId("stat-slowest", HTMLElement);
  const datasetName = byTestId("dataset-name", HTMLElement);
  byTestId("legend", HTMLElement).style.background = rampGradient();

  let camera: Camera = { centerU: 0.5, centerV: 0.5, zoom: 0 };
  let viewport: Viewport = { width: 0, height: 0 };
  let pendingFit: Bounds | undefined;
  let frameQueued = false;

  const scheduleFrame = (): void => {
    if (!frameQueued) {
      frameQueued = true;
      requestAnimationFrame(frame);
    }
  };
  const store = new TileStore({ onChange: scheduleFrame });

  /** Sizes the backing store to the canvas CSS size, scaled for HiDPI screens. */
  const measure = (): void => {
    const dpr = window.devicePixelRatio;
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    viewport = { width, height };
    const pixelWidth = Math.round(width * dpr);
    const pixelHeight = Math.round(height * dpr);
    if (canvas.width !== pixelWidth || canvas.height !== pixelHeight) {
      canvas.width = pixelWidth;
      canvas.height = pixelHeight;
    }
    context.setTransform(dpr, 0, 0, dpr, 0, 0);
  };

  const viewOf = (tile: TileId, metric: CostMetric): ViewTile => {
    const record = store.get(tile);
    if (record?.state !== "ready") {
      return { tile, layers: [] };
    }
    return { tile, layers: record.layers, cost: costOf(record, metric) };
  };

  const updateStats = (visible: number, records: readonly TileRecord[]): void => {
    statZoom.textContent = camera.zoom.toFixed(2);
    statTiles.textContent = `${records.length}/${visible}`;
    const bytes = records.reduce((sum, record) => sum + record.bytes, 0);
    statBytes.textContent = formatBytes(bytes);
    const rate = store.hitRate();
    statHitRate.textContent = rate === undefined ? "-" : `${Math.round(rate * 100)}%`;
    let slowest: TileRecord | undefined;
    for (const record of records) {
      if (slowest === undefined || record.ms > slowest.ms) {
        slowest = record;
      }
    }
    statSlowest.textContent =
      slowest === undefined
        ? "-"
        : `${slowest.tile.z}/${slowest.tile.x}/${slowest.tile.y} ${formatMs(slowest.ms)}`;
  };

  /** Draws one frame: fits the pending bounds, syncs the tiles, paints and updates the stats. */
  function frame(): void {
    frameQueued = false;
    measure();
    if (viewport.width === 0 || viewport.height === 0) {
      return;
    }
    if (pendingFit !== undefined) {
      camera = fitCamera(pendingFit, viewport);
      pendingFit = undefined;
    }
    const tiles = visibleTiles(camera, viewport);
    store.sync(tiles);

    const metric: CostMetric = metricSelect.value === "ms" ? "ms" : "bytes";
    const records = tiles.flatMap((tile) => {
      const record = store.get(tile);
      return record?.state === "ready" ? [record] : [];
    });
    drawScene(context, {
      camera,
      viewport,
      tiles: tiles.map((tile) => viewOf(tile, metric)),
      grid: gridToggle.checked,
      vertices: vertexToggle.checked,
    });
    updateStats(tiles.length, records);
  }

  const localPoint = (event: MouseEvent): Point2 => {
    const rect = canvas.getBoundingClientRect();
    return { x: event.clientX - rect.left, y: event.clientY - rect.top };
  };

  // Pointers in contact with the canvas, by pointer id. Two of them pinch-zoom.
  const pointers = new Map<number, Point2>();
  let pinch: { readonly distance: number; readonly center: Point2 } | undefined;

  canvas.addEventListener("pointerdown", (event) => {
    canvas.setPointerCapture(event.pointerId);
    pointers.set(event.pointerId, localPoint(event));
    pinch = undefined;
  });
  canvas.addEventListener("pointermove", (event) => {
    const previous = pointers.get(event.pointerId);
    if (previous === undefined) {
      return;
    }
    const current = localPoint(event);
    pointers.set(event.pointerId, current);
    const [first, second] = [...pointers.values()];
    if (pointers.size === 1) {
      camera = panBy(camera, current.x - previous.x, current.y - previous.y);
    } else if (first !== undefined && second !== undefined) {
      const center = { x: (first.x + second.x) / 2, y: (first.y + second.y) / 2 };
      const distance = Math.hypot(first.x - second.x, first.y - second.y);
      if (pinch !== undefined && pinch.distance > 0 && distance > 0) {
        camera = zoomAt(
          camera,
          viewport,
          center.x,
          center.y,
          camera.zoom + Math.log2(distance / pinch.distance),
        );
        camera = panBy(camera, center.x - pinch.center.x, center.y - pinch.center.y);
      }
      pinch = { distance, center };
    }
    scheduleFrame();
  });
  const release = (event: PointerEvent): void => {
    pointers.delete(event.pointerId);
    pinch = undefined;
  };
  canvas.addEventListener("pointerup", release);
  canvas.addEventListener("pointercancel", release);

  canvas.addEventListener(
    "wheel",
    (event) => {
      event.preventDefault();
      const pixels =
        event.deltaMode === WheelEvent.DOM_DELTA_LINE ? event.deltaY * WHEEL_LINE_PX : event.deltaY;
      const point = localPoint(event);
      camera = zoomAt(
        camera,
        viewport,
        point.x,
        point.y,
        camera.zoom - pixels * WHEEL_ZOOM_PER_PX,
      );
      scheduleFrame();
    },
    { passive: false },
  );

  for (const control of [gridToggle, vertexToggle, metricSelect]) {
    control.addEventListener("change", scheduleFrame);
  }
  new ResizeObserver(scheduleFrame).observe(canvas);

  loadMeta().then(
    (meta) => {
      datasetName.textContent = meta.name;
      pendingFit = meta.bounds;
      scheduleFrame();
    },
    () => {
      datasetName.textContent = "dataset unavailable";
      pendingFit = WORLD;
      scheduleFrame();
    },
  );
  scheduleFrame();
}

main();
