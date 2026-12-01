import { describe, expect, it } from "vitest";

import {
  decodeZigzag,
  MAX_FIELD_NUMBER,
  PbfError,
  PbfReader,
  WIRE_FIXED32,
  WIRE_FIXED64,
  WIRE_LENGTH_DELIMITED,
  WIRE_VARINT,
} from "../src/pbf";

import {
  bytesField,
  doubleBytes,
  tag,
  floatBytes,
  mulberry32,
  randomBytes,
  varint,
  varintField,
  zigzag,
} from "./support";

const reader = (bytes: readonly number[]): PbfReader => new PbfReader(Uint8Array.from(bytes));

/** Asserts that `read` throws a PbfError and nothing else. */
function expectPbfError(read: () => unknown): void {
  let caught: unknown;
  try {
    read();
  } catch (error) {
    caught = error;
  }
  expect(caught).toBeInstanceOf(PbfError);
}

describe("varint examples from the protobuf encoding guide", () => {
  it.each([
    [0, [0x00]],
    [1, [0x01]],
    [127, [0x7f]],
    [128, [0x80, 0x01]],
    [150, [0x96, 0x01]],
    [300, [0xac, 0x02]],
  ])("reads %i from its documented bytes", (value, encoded) => {
    const r = reader(encoded);
    expect(r.readUint()).toBe(value);
    expect(r.done).toBe(true);
  });

  it("reads the documented Test2 message with field b set to testing", () => {
    const r = reader([0x12, 0x07, ...new TextEncoder().encode("testing")]);
    expect(r.readTag()).toEqual({ field: 2, wire: WIRE_LENGTH_DELIMITED });
    expect(new TextDecoder().decode(r.readBytes())).toBe("testing");
    expect(r.done).toBe(true);
  });
});

describe("zigzag", () => {
  it.each([
    [0, 0],
    [1, -1],
    [2, 1],
    [3, -2],
    [4294967294, 2147483647],
    [4294967295, -2147483648],
  ])("maps %i to %i", (encoded, decoded) => {
    expect(decodeZigzag(encoded)).toBe(decoded);
  });

  it("round-trips random sint32 values", () => {
    const random = mulberry32(7);
    for (let i = 0; i < 2000; i++) {
      const value = Math.floor(random() * 2 ** 32) - 2 ** 31;
      expect(reader(varint(zigzag(value))).readSint()).toBe(value);
    }
  });
});

describe("varint round-trip", () => {
  it("reads random safe integers exactly", () => {
    const random = mulberry32(11);
    const samples = [0, 1, 2 ** 31, 2 ** 32 - 1, Number.MAX_SAFE_INTEGER];
    for (let i = 0; i < 2000; i++) {
      samples.push(Math.floor(random() * Number.MAX_SAFE_INTEGER));
    }
    for (const value of samples) {
      expect(reader(varint(value)).readUint()).toBe(value);
    }
  });

  it("reads 64-bit values as bigints", () => {
    expect(reader(varint((1n << 64n) - 1n)).readBigUint()).toBe((1n << 64n) - 1n);
    expect(reader(varint(1n << 63n)).readBigUint()).toBe(1n << 63n);
  });

  it("rejects a safe-range read of a value above MAX_SAFE_INTEGER", () => {
    expectPbfError(() => reader(varint(Number.MAX_SAFE_INTEGER + 1)).readUint());
  });

  it("rejects a 64-bit read of a value that needs 65 bits", () => {
    expectPbfError(() => reader(varint(1n << 64n)).readBigUint());
  });

  it("rejects a varint longer than ten bytes", () => {
    expectPbfError(() => reader([0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x01]).readUint());
  });

  it("rejects a truncated varint", () => {
    expectPbfError(() => reader([0x80]).readUint());
  });
});

describe("tags and fields", () => {
  it("reads the largest legal field number", () => {
    const r = reader(varint(MAX_FIELD_NUMBER * 8 + WIRE_VARINT));
    expect(r.readTag()).toEqual({ field: MAX_FIELD_NUMBER, wire: WIRE_VARINT });
  });

  it("rejects field number 0", () => {
    expectPbfError(() => reader([0x00]).readTag());
  });

  it("rejects a field number above 2^29 - 1", () => {
    expectPbfError(() => reader(varint((MAX_FIELD_NUMBER + 1) * 8)).readTag());
  });

  it.each([3, 4, 6, 7])("rejects the unsupported wire type %i", (wire) => {
    expectPbfError(() => reader([(1 << 3) | wire]).readTag());
  });

  it("rejects a length prefix that overruns the input", () => {
    expectPbfError(() => reader([0x05, 0x01]).readBytes());
  });

  it("reads length-delimited payloads without copying", () => {
    const bytes = Uint8Array.from(bytesField(1, [9, 8, 7]));
    const r = new PbfReader(bytes);
    r.readTag();
    const payload = r.readBytes();
    expect([...payload]).toEqual([9, 8, 7]);
    expect(payload.buffer).toBe(bytes.buffer);
  });

  it("reads little-endian fixed-width values", () => {
    expect(reader(floatBytes(1.5)).readFloat32()).toBe(1.5);
    expect(reader(doubleBytes(-2.25)).readFloat64()).toBe(-2.25);
  });

  it("rejects fixed-width values that are cut short", () => {
    expectPbfError(() => reader([0, 0, 0x80]).readFloat32());
    expectPbfError(() => reader([0, 0, 0, 0, 0, 0, 0]).readFloat64());
  });

  it("skips every supported wire type", () => {
    const bytes = [
      ...varintField(1, 300),
      ...bytesField(2, [1, 2, 3]),
      ...tag(3, WIRE_FIXED64),
      ...doubleBytes(0.5),
      ...tag(4, WIRE_FIXED32),
      ...floatBytes(0.5),
      ...varintField(9, 1),
    ];
    const r = reader(bytes);
    const wires: number[] = [];
    while (!r.done) {
      const { wire } = r.readTag();
      wires.push(wire);
      r.skip(wire);
    }
    expect(wires).toEqual([WIRE_VARINT, WIRE_LENGTH_DELIMITED, WIRE_FIXED64, WIRE_FIXED32, WIRE_VARINT]);
  });
});

describe("fuzzing", () => {
  it("only ever throws PbfError on random input", () => {
    const random = mulberry32(3);
    for (let i = 0; i < 1000; i++) {
      const r = new PbfReader(randomBytes(random, Math.floor(random() * 48)));
      try {
        while (!r.done) {
          r.skip(r.readTag().wire);
        }
      } catch (error) {
        expect(error).toBeInstanceOf(PbfError);
      }
    }
  });
});
