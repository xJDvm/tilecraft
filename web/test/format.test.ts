import { describe, expect, it } from "vitest";

import { formatBytes, formatMs } from "../src/format";

describe("formatBytes", () => {
  it("uses bytes below one KiB", () => {
    expect(formatBytes(0)).toBe("0 B");
    expect(formatBytes(1023)).toBe("1023 B");
  });

  it("switches to KiB at 1024 and MiB at 1048576", () => {
    expect(formatBytes(1024)).toBe("1.0 KiB");
    expect(formatBytes(1536)).toBe("1.5 KiB");
    expect(formatBytes(1024 * 1024 - 1)).toBe("1024.0 KiB");
    expect(formatBytes(1024 * 1024)).toBe("1.00 MiB");
  });

  it("rejects negative or non-finite counts", () => {
    expect(() => formatBytes(-1)).toThrow(RangeError);
    expect(() => formatBytes(Number.NaN)).toThrow(RangeError);
    expect(() => formatBytes(Number.POSITIVE_INFINITY)).toThrow(RangeError);
  });
});

describe("formatMs", () => {
  it("prints two decimals", () => {
    expect(formatMs(0)).toBe("0.00 ms");
    expect(formatMs(3.14159)).toBe("3.14 ms");
  });

  it("rejects negative or non-finite durations", () => {
    expect(() => formatMs(-0.5)).toThrow(RangeError);
    expect(() => formatMs(Number.NaN)).toThrow(RangeError);
  });
});
