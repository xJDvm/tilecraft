import { describe, expect, it } from "vitest";

import { costFill, rampColour, rampGradient } from "../src/ramp";

import { mulberry32 } from "./support";

describe("rampColour", () => {
  it("starts at the cheapest colour and ends at the costliest", () => {
    expect(rampColour(0)).toEqual([68, 1, 84]);
    expect(rampColour(1)).toEqual([253, 231, 37]);
  });

  it("passes through the interior stops exactly", () => {
    expect(rampColour(0.25)).toEqual([59, 82, 139]);
    expect(rampColour(0.5)).toEqual([33, 145, 140]);
    expect(rampColour(0.75)).toEqual([94, 201, 98]);
  });

  it("clamps positions outside the unit interval", () => {
    expect(rampColour(-3)).toEqual(rampColour(0));
    expect(rampColour(7.5)).toEqual(rampColour(1));
    expect(rampColour(Number.POSITIVE_INFINITY)).toEqual(rampColour(1));
    expect(rampColour(Number.NEGATIVE_INFINITY)).toEqual(rampColour(0));
  });

  it("returns integer channels within 0..255", () => {
    const random = mulberry32(11);
    for (let i = 0; i < 500; i++) {
      const colour = rampColour(random() * 2 - 0.5);
      for (const channel of colour) {
        expect(Number.isInteger(channel)).toBe(true);
        expect(channel).toBeGreaterThanOrEqual(0);
        expect(channel).toBeLessThanOrEqual(255);
      }
    }
  });

  it("changes gently between neighbouring positions", () => {
    let previous = rampColour(0);
    for (let step = 1; step <= 1000; step++) {
      const current = rampColour(step / 1000);
      for (let channel = 0; channel < 3; channel++) {
        expect(Math.abs((current[channel] ?? 0) - (previous[channel] ?? 0))).toBeLessThanOrEqual(2);
      }
      previous = current;
    }
  });

  it("rejects NaN", () => {
    expect(() => rampColour(Number.NaN)).toThrow(RangeError);
  });
});

describe("costFill", () => {
  it("maps the largest cost to the top of the ramp", () => {
    expect(costFill(500, 500, 0.5)).toBe("rgba(253, 231, 37, 0.5)");
  });

  it("maps zero cost to the bottom of the ramp", () => {
    expect(costFill(0, 500, 1)).toBe("rgba(68, 1, 84, 1)");
  });

  it("maps every cost to the bottom when the maximum is zero", () => {
    expect(costFill(0, 0, 0.4)).toBe("rgba(68, 1, 84, 0.4)");
  });

  it("scales the cost by the maximum before picking the colour", () => {
    const [red, green, blue] = rampColour(0.2);
    expect(costFill(20, 100, 1)).toBe(`rgba(${red}, ${green}, ${blue}, 1)`);
  });

  it("clamps a cost above the maximum to the top of the ramp", () => {
    expect(costFill(900, 100, 1)).toBe("rgba(253, 231, 37, 1)");
  });

  it("rejects negative, non-finite or out-of-range arguments", () => {
    expect(() => costFill(-1, 10, 1)).toThrow(RangeError);
    expect(() => costFill(Number.NaN, 10, 1)).toThrow(RangeError);
    expect(() => costFill(1, Number.POSITIVE_INFINITY, 1)).toThrow(RangeError);
    expect(() => costFill(1, 10, 1.5)).toThrow(RangeError);
    expect(() => costFill(1, 10, -0.1)).toThrow(RangeError);
  });
});

describe("rampGradient", () => {
  it("lists the ramp stops from left to right", () => {
    const gradient = rampGradient();
    const stops = [
      "rgb(68, 1, 84)",
      "rgb(59, 82, 139)",
      "rgb(33, 145, 140)",
      "rgb(94, 201, 98)",
      "rgb(253, 231, 37)",
    ];
    expect(gradient).toBe(`linear-gradient(to right, ${stops.join(", ")})`);
  });
});
