import { expect, test, type ConsoleMessage, type Page } from "@playwright/test";

/** Wheel delta (pixels) that zooms the map in by a visible amount. */
const ZOOM_IN_DELTA = -300;

/** Parses a `stat-zoom` value such as `3.25`. */
function parseZoom(text: string | null): number {
  const zoom = Number(text);
  if (!Number.isFinite(zoom)) {
    throw new Error(`stat-zoom is not a number: ${String(text)}`);
  }
  return zoom;
}

/**
 * The browser requests `/favicon.ico` on its own and the viewer declares no
 * icon, so that 404 is not an application error.
 */
const FAVICON_URL = /\/favicon\.ico$/;

/** Collects console errors and uncaught page exceptions for the whole test. */
function trackErrors(page: Page): string[] {
  const errors: string[] = [];
  page.on("console", (message: ConsoleMessage) => {
    if (message.type() === "error" && !FAVICON_URL.test(message.location().url)) {
      errors.push(message.text());
    }
  });
  page.on("pageerror", (error: Error) => {
    errors.push(error.message);
  });
  return errors;
}

test.describe("viewer", () => {
  test("loads tiles from the server", async ({ page }) => {
    const errors = trackErrors(page);
    await page.goto("/");

    await expect
      .poll(
        async () => {
          const text = await page.getByTestId("stat-tiles").textContent();
          return Number(text?.split("/")[0]);
        },
        { timeout: 10_000 },
      )
      .toBeGreaterThan(0);
    expect(errors).toEqual([]);
  });

  test("wheel over the canvas zooms in", async ({ page }) => {
    const errors = trackErrors(page);
    await page.goto("/");
    const canvas = page.getByTestId("canvas");
    const statZoom = page.getByTestId("stat-zoom");
    await expect(canvas).toBeVisible();
    await expect.poll(async () => (await statZoom.textContent()) ?? "", { timeout: 10_000 })
      .not.toBe("-");

    const before = parseZoom(await statZoom.textContent());
    const box = await canvas.boundingBox();
    if (box === null) {
      throw new Error("canvas has no bounding box");
    }
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await page.mouse.wheel(0, ZOOM_IN_DELTA);

    await expect
      .poll(async () => parseZoom(await statZoom.textContent()), { timeout: 5_000 })
      .toBeGreaterThan(before);
    expect(errors).toEqual([]);
  });

  test("grid toggle changes the canvas", async ({ page }) => {
    const errors = trackErrors(page);
    await page.goto("/");
    const canvas = page.getByTestId("canvas");
    await expect
      .poll(async () => Number((await page.getByTestId("stat-tiles").textContent())?.split("/")[0]), {
        timeout: 10_000,
      })
      .toBeGreaterThan(0);

    const before = await canvas.evaluate((element) => (element as HTMLCanvasElement).toDataURL());
    await page.getByTestId("toggle-grid").check();

    await expect
      .poll(async () => canvas.evaluate((element) => (element as HTMLCanvasElement).toDataURL()), {
        timeout: 5_000,
      })
      .not.toBe(before);
    expect(errors).toEqual([]);
  });
});
