/**
 * Sequential colour ramp for tile costs (bytes or milliseconds).
 *
 * The ramp runs from dark violet through teal to yellow. It stays readable on
 * the dark theme and keeps its order for common colour-vision deficiencies.
 */

/** An sRGB colour with 8-bit channels. */
export type Rgb = readonly [red: number, green: number, blue: number];

/** Colour stops, evenly spaced along the ramp from cheapest to costliest. */
const STOPS: readonly Rgb[] = [
  [68, 1, 84],
  [59, 82, 139],
  [33, 145, 140],
  [94, 201, 98],
  [253, 231, 37],
];

/**
 * Colour at position `t` of the ramp, linearly interpolated between stops.
 * Values of `t` outside `[0, 1]` are clamped.
 *
 * @throws {RangeError} if `t` is NaN.
 */
export function rampColour(t: number): Rgb {
  if (Number.isNaN(t)) {
    throw new RangeError("ramp position must be a number, got NaN");
  }
  const position = Math.min(Math.max(t, 0), 1) * (STOPS.length - 1);
  const index = Math.min(Math.floor(position), STOPS.length - 2);
  const from = STOPS[index];
  const to = STOPS[index + 1];
  if (from === undefined || to === undefined) {
    throw new RangeError(`no colour stops around position ${position}`);
  }
  const fraction = position - index;
  const mix = (a: number, b: number): number => Math.round(a + (b - a) * fraction);
  return [mix(from[0], to[0]), mix(from[1], to[1]), mix(from[2], to[2])];
}

/**
 * CSS colour of a cost on the ramp, scaled so that `maxCost` is the top of
 * the ramp. A `maxCost` of zero maps every cost to the cheapest colour.
 *
 * @returns an `rgba()` string.
 * @throws {RangeError} if a cost is negative or not finite, or `alpha` is
 * outside `[0, 1]`.
 */
export function costFill(cost: number, maxCost: number, alpha: number): string {
  if (!(cost >= 0 && Number.isFinite(cost))) {
    throw new RangeError(`cost must be finite and non-negative, got ${cost}`);
  }
  if (!(maxCost >= 0 && Number.isFinite(maxCost))) {
    throw new RangeError(`maximum cost must be finite and non-negative, got ${maxCost}`);
  }
  if (!(alpha >= 0 && alpha <= 1)) {
    throw new RangeError(`alpha must be within [0, 1], got ${alpha}`);
  }
  const t = maxCost > 0 ? cost / maxCost : 0;
  const [red, green, blue] = rampColour(t);
  return `rgba(${red}, ${green}, ${blue}, ${alpha})`;
}

/** CSS `linear-gradient` that paints the whole ramp from left to right. */
export function rampGradient(): string {
  const colours = STOPS.map(([red, green, blue]) => `rgb(${red}, ${green}, ${blue})`);
  return `linear-gradient(to right, ${colours.join(", ")})`;
}
