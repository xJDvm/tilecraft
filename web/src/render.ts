/**
 * Canvas drawing of decoded tiles, the tile grid and the raw vertex overlay.
 *
 * Passes run over all tiles at once so that a feature drawn from one tile
 * never covers a feature of the buffer of a neighbouring tile: land first,
 * then lakes, roads, towns and labels, then the overlays. Islands are filled
 * with the even-odd rule, so lakes stored as holes show the water beneath.
 */

import type { Feature, Layer, Part } from "./mvt";
import { costFill } from "./ramp";
import type { TileId } from "./tiles";
import { type Camera, tileRect, type TileRect, type Viewport } from "./view";

/** Lowest tile zoom at which town names are drawn. */
const LABEL_MIN_ZOOM = 6;

/** Tiles narrower than this, in CSS pixels, get no grid label. */
const GRID_LABEL_MIN_PX = 64;

/** Fill opacity of the cost colour over a grid tile. */
const GRID_FILL_ALPHA = 0.4;

const COLOURS = {
  background: "#0b1020",
  land: "#2b4a36",
  landEdge: "#3f6b4f",
  water: "#16344f",
  road: "#d4a72c",
  town: "#f0f6fc",
  label: "#e6edf3",
  halo: "#0b1020",
  grid: "rgba(139, 152, 169, 0.8)",
  vertex: "#ff5d8f",
} as const;

/** Cost of one tile in the unit selected in the viewer. */
export interface TileCost {
  /** Value that positions the tile on the colour ramp. */
  readonly value: number;
  /** Text shown in the grid label, for example `1.2 KiB`. */
  readonly label: string;
}

/** One tile to draw: its address, its decoded layers and its cost once loaded. */
export interface ViewTile {
  readonly tile: TileId;
  readonly layers: readonly Layer[];
  readonly cost?: TileCost;
}

/** Everything {@link drawScene} needs for one frame. */
export interface Scene {
  readonly camera: Camera;
  readonly viewport: Viewport;
  readonly tiles: readonly ViewTile[];
  /** Draw the tile grid with the `z/x/y` labels and the cost colours. */
  readonly grid: boolean;
  /** Draw every decoded vertex as a dot. */
  readonly vertices: boolean;
}

/** A layer of one tile, placed on screen. */
interface Frame {
  readonly left: number;
  readonly top: number;
  /** CSS pixels per tile coordinate unit. */
  readonly scale: number;
  readonly zoom: number;
  readonly features: readonly Feature[];
}

/**
 * Paints one frame into a context whose transform maps CSS pixels to the
 * canvas. The context is cleared first.
 */
export function drawScene(ctx: CanvasRenderingContext2D, scene: Scene): void {
  const { width, height } = scene.viewport;
  ctx.fillStyle = COLOURS.background;
  ctx.fillRect(0, 0, width, height);

  const frames = placeFrames(scene);
  fillPolygons(ctx, frames, COLOURS.land, false);
  fillPolygons(ctx, frames, COLOURS.water, true);
  strokeLines(ctx, frames);
  drawTowns(ctx, frames);
  if (scene.grid) {
    drawGrid(ctx, scene);
  }
  if (scene.vertices) {
    drawVertices(ctx, frames);
  }
}

/** Places every layer of every tile on screen. */
function placeFrames(scene: Scene): Frame[] {
  const frames: Frame[] = [];
  for (const view of scene.tiles) {
    const rect = tileRect(scene.camera, scene.viewport, view.tile);
    for (const layer of view.layers) {
      frames.push({
        left: rect.left,
        top: rect.top,
        scale: rect.size / layer.extent,
        zoom: view.tile.z,
        features: layer.features,
      });
    }
  }
  return frames;
}

/** Maps a tile coordinate to CSS pixels. */
function toScreen(frame: Frame, [x, y]: readonly [number, number]): [number, number] {
  return [frame.left + x * frame.scale, frame.top + y * frame.scale];
}

/** Adds every part of a feature to the current path. */
function tracePath(ctx: CanvasRenderingContext2D, frame: Frame, parts: readonly Part[]): void {
  for (const part of parts) {
    let first = true;
    for (const point of part.points) {
      const [x, y] = toScreen(frame, point);
      if (first) {
        ctx.moveTo(x, y);
        first = false;
      } else {
        ctx.lineTo(x, y);
      }
    }
  }
}

/** Fills the polygons of one kind: lakes when `lake` is true, land otherwise. */
function fillPolygons(
  ctx: CanvasRenderingContext2D,
  frames: readonly Frame[],
  colour: string,
  lake: boolean,
): void {
  ctx.fillStyle = colour;
  ctx.strokeStyle = COLOURS.landEdge;
  ctx.lineWidth = 1;
  for (const frame of frames) {
    for (const feature of frame.features) {
      if (feature.type !== "polygon" || isLake(feature) !== lake) {
        continue;
      }
      ctx.beginPath();
      tracePath(ctx, frame, feature.geometry);
      ctx.fill("evenodd");
      if (!lake) {
        ctx.stroke();
      }
    }
  }
}

function strokeLines(ctx: CanvasRenderingContext2D, frames: readonly Frame[]): void {
  ctx.strokeStyle = COLOURS.road;
  ctx.lineWidth = 2;
  ctx.lineCap = "round";
  ctx.lineJoin = "round";
  for (const frame of frames) {
    for (const feature of frame.features) {
      if (feature.type !== "line") {
        continue;
      }
      ctx.beginPath();
      tracePath(ctx, frame, feature.geometry);
      ctx.stroke();
    }
  }
}

function drawTowns(ctx: CanvasRenderingContext2D, frames: readonly Frame[]): void {
  ctx.fillStyle = COLOURS.town;
  for (const frame of frames) {
    for (const feature of frame.features) {
      if (feature.type !== "point") {
        continue;
      }
      const name = feature.properties.get("name");
      for (const part of feature.geometry) {
        for (const point of part.points) {
          const [x, y] = toScreen(frame, point);
          ctx.beginPath();
          ctx.arc(x, y, 3.5, 0, 2 * Math.PI);
          ctx.fill();
          if (frame.zoom >= LABEL_MIN_ZOOM && typeof name === "string") {
            drawText(ctx, name, x + 6, y + 4, COLOURS.label);
          }
        }
      }
    }
  }
}

function drawGrid(ctx: CanvasRenderingContext2D, scene: Scene): void {
  const maxCost = scene.tiles.reduce((max, view) => Math.max(max, view.cost?.value ?? 0), 0);
  ctx.lineWidth = 1;
  ctx.strokeStyle = COLOURS.grid;
  for (const view of scene.tiles) {
    const rect = tileRect(scene.camera, scene.viewport, view.tile);
    if (view.cost !== undefined) {
      ctx.fillStyle = costFill(view.cost.value, maxCost, GRID_FILL_ALPHA);
      ctx.fillRect(rect.left, rect.top, rect.size, rect.size);
    }
    ctx.strokeRect(rect.left, rect.top, rect.size, rect.size);
    if (rect.size >= GRID_LABEL_MIN_PX) {
      drawGridLabel(ctx, view, rect);
    }
  }
}

function drawGridLabel(ctx: CanvasRenderingContext2D, view: ViewTile, rect: TileRect): void {
  const { z, x, y } = view.tile;
  const lines = [`${z}/${x}/${y}`];
  if (view.cost !== undefined) {
    lines.push(view.cost.label);
  }
  lines.forEach((line, index) => {
    drawText(ctx, line, rect.left + 6, rect.top + 16 + index * 14, COLOURS.label);
  });
}

function drawVertices(ctx: CanvasRenderingContext2D, frames: readonly Frame[]): void {
  ctx.fillStyle = COLOURS.vertex;
  for (const frame of frames) {
    for (const feature of frame.features) {
      for (const part of feature.geometry) {
        for (const point of part.points) {
          const [x, y] = toScreen(frame, point);
          ctx.fillRect(x - 1, y - 1, 2, 2);
        }
      }
    }
  }
}

/** Draws text with a dark halo so it stays legible over any fill. */
function drawText(
  ctx: CanvasRenderingContext2D,
  text: string,
  x: number,
  y: number,
  colour: string,
): void {
  ctx.save();
  ctx.font = "12px system-ui, sans-serif";
  ctx.lineJoin = "round";
  ctx.lineWidth = 3;
  ctx.strokeStyle = COLOURS.halo;
  ctx.strokeText(text, x, y);
  ctx.fillStyle = colour;
  ctx.fillText(text, x, y);
  ctx.restore();
}

function isLake(feature: Feature): boolean {
  return feature.properties.get("kind") === "lake";
}
