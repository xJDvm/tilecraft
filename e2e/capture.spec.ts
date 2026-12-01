import { fileURLToPath } from "node:url";
import { expect, test, type Page } from "@playwright/test";

/**
 * Screenshot capture for the README. Runs only when `CAPTURE=1` is set, so the
 * regular e2e suite never writes files:
 *
 *   CAPTURE=1 npm run e2e -- e2e/capture.spec.ts
 *
 * Writes `docs/screenshot.png` (overview with the tile cost grid) and
 * `docs/zoomed.png` (high zoom with the raw vertex overlay).
 */

const SCREENSHOT = fileURLToPath(new URL("../docs/screenshot.png", import.meta.url));
const ZOOMED = fileURLToPath(new URL("../docs/zoomed.png", import.meta.url));

/** Wheel delta (pixels) that zooms the map in by a visible amount. */
const ZOOM_IN_DELTA = -300;

/** Zoom level the zoomed capture aims for; the viewer caps zoom at 14. */
const ZOOMED_TARGET = 10;

/**
 * Point of the canvas, as fractions of its size, that is zoomed into: the centre
 * of an island in the overview capture. Wheel zoom keeps the point under the
 * cursor fixed, so the island stays in view while the map zooms in.
 */
const ZOOMED_ANCHOR = { x: 0.41, y: 0.52 };

/** Upper bound on wheel events while zooming, so a broken viewer cannot hang the run. */
const MAX_WHEEL_STEPS = 40;

test.use({ deviceScaleFactor: 2, viewport: { width: 1280, height: 800 } });

/** Parses a `stat-zoom` value such as `3.25`. */
function parseZoom(text: string | null): number {
  const zoom = Number(text);
  if (!Number.isFinite(zoom)) {
    throw new Error(`stat-zoom is not a number: ${String(text)}`);
  }
  return zoom;
}

/** Waits until every visible tile is loaded and drawn, i.e. `stat-tiles` reads `n/n`. */
async function waitForAllTiles(page: Page): Promise<void> {
  await expect
    .poll(
      async () => {
        const text = (await page.getByTestId("stat-tiles").textContent()) ?? "";
        const [loaded, visible] = text.split("/").map(Number);
        return loaded !== undefined && loaded > 0 && loaded === visible;
      },
      { timeout: 15_000 },
    )
    .toBe(true);
}

/** Zooms in around `anchor` (canvas fractions) until `stat-zoom` reaches `target`. */
async function zoomTo(
  page: Page,
  target: number,
  anchor: { readonly x: number; readonly y: number },
): Promise<void> {
  const canvas = page.getByTestId("canvas");
  const statZoom = page.getByTestId("stat-zoom");
  const box = await canvas.boundingBox();
  if (box === null) {
    throw new Error("canvas has no bounding box");
  }
  await page.mouse.move(box.x + box.width * anchor.x, box.y + box.height * anchor.y);
  for (let step = 0; step < MAX_WHEEL_STEPS; step += 1) {
    const before = await statZoom.textContent();
    if (parseZoom(before) >= target) {
      return;
    }
    await page.mouse.wheel(0, ZOOM_IN_DELTA);
    await expect.poll(async () => statZoom.textContent(), { timeout: 5_000 }).not.toBe(before);
  }
  throw new Error(`could not reach zoom ${target} within ${MAX_WHEEL_STEPS} wheel steps`);
}

test.describe("README captures", () => {
  test("overview with the tile cost grid", async ({ page }) => {
    test.skip(!process.env["CAPTURE"], "set CAPTURE=1 to write the README screenshots");

    await page.goto("/");
    await waitForAllTiles(page);
    await page.getByTestId("toggle-grid").check();
    await waitForAllTiles(page);

    await page.screenshot({ path: SCREENSHOT });
  });

  test("high zoom with the raw vertex overlay", async ({ page }) => {
    test.skip(!process.env["CAPTURE"], "set CAPTURE=1 to write the README screenshots");

    await page.goto("/");
    await waitForAllTiles(page);
    await page.getByTestId("toggle-grid").check();
    await page.getByTestId("toggle-vertices").check();
    await zoomTo(page, ZOOMED_TARGET, ZOOMED_ANCHOR);
    await waitForAllTiles(page);

    await page.screenshot({ path: ZOOMED });
  });
});
