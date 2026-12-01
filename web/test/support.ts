/**
 * Test-only protobuf and MVT writers, plus a seeded generator for fuzzing.
 *
 * The decoder under test never imports this module; the writers exist so
 * tests can state the bytes of a case in readable form.
 */

import {
  WIRE_FIXED32,
  WIRE_FIXED64,
  WIRE_LENGTH_DELIMITED,
  WIRE_VARINT,
  type WireType,
} from "../src/pbf";

const encoder = new TextEncoder();

/** Encodes a non-negative integer as a protobuf varint. */
export function varint(value: bigint | number): number[] {
  const out: number[] = [];
  let rest = BigInt(value);
  do {
    let byte = Number(rest & 0x7fn);
    rest >>= 7n;
    if (rest > 0n) {
      byte |= 0x80;
    }
    out.push(byte);
  } while (rest > 0n);
  return out;
}

/** Maps a signed integer to its ZigZag form. */
export function zigzag(n: number): number {
  return n >= 0 ? n * 2 : -n * 2 - 1;
}

/** Encodes a field tag. */
export function tag(field: number, wire: WireType): number[] {
  return varint(field * 8 + wire);
}

/** Encodes a varint field. */
export function varintField(field: number, value: bigint | number): number[] {
  return [...tag(field, WIRE_VARINT), ...varint(value)];
}

/** Encodes a length-delimited field. */
export function bytesField(field: number, payload: readonly number[] | Uint8Array): number[] {
  return [...tag(field, WIRE_LENGTH_DELIMITED), ...varint(payload.length), ...payload];
}

/** Encodes a string field. */
export function stringField(field: number, text: string): number[] {
  return bytesField(field, encoder.encode(text));
}

/** Encodes a packed repeated varint field. */
export function packedField(field: number, values: readonly number[]): number[] {
  return bytesField(field, values.flatMap((value) => varint(value)));
}

/** Encodes a `double` value as its eight little-endian bytes. */
export function doubleBytes(value: number): number[] {
  const view = new DataView(new ArrayBuffer(8));
  view.setFloat64(0, value, true);
  return [...new Uint8Array(view.buffer)];
}

/** Encodes a `float` value as its four little-endian bytes. */
export function floatBytes(value: number): number[] {
  const view = new DataView(new ArrayBuffer(4));
  view.setFloat32(0, value, true);
  return [...new Uint8Array(view.buffer)];
}

/** One feature of a test layer, before encoding. */
export interface TestFeature {
  readonly id?: number;
  readonly tags?: readonly number[];
  readonly type?: number;
  readonly geometry?: readonly number[];
}

/** One test layer, before encoding. Features are written before keys and values. */
export interface TestLayer {
  readonly name?: string;
  readonly version?: number;
  readonly extent?: number;
  readonly features?: readonly TestFeature[];
  readonly keys?: readonly string[];
  /** Each entry is an already encoded `Value` message. */
  readonly values?: readonly (readonly number[])[];
}

/** Encodes one `Feature` message. */
export function encodeFeature(feature: TestFeature): number[] {
  const out: number[] = [];
  if (feature.id !== undefined) {
    out.push(...varintField(1, feature.id));
  }
  if (feature.tags !== undefined) {
    out.push(...packedField(2, feature.tags));
  }
  if (feature.type !== undefined) {
    out.push(...varintField(3, feature.type));
  }
  if (feature.geometry !== undefined) {
    out.push(...packedField(4, feature.geometry));
  }
  return out;
}

/** Encodes one `Layer` message. */
export function encodeLayer(layer: TestLayer): number[] {
  const out: number[] = [];
  out.push(...stringField(1, layer.name ?? "features"));
  for (const feature of layer.features ?? []) {
    out.push(...bytesField(2, encodeFeature(feature)));
  }
  for (const key of layer.keys ?? []) {
    out.push(...stringField(3, key));
  }
  for (const value of layer.values ?? []) {
    out.push(...bytesField(4, value));
  }
  out.push(...varintField(5, layer.extent ?? 4096));
  out.push(...varintField(15, layer.version ?? 2));
  return out;
}

/** Encodes a `Tile` message holding the given layers. */
export function encodeTile(layers: readonly (readonly number[])[]): Uint8Array {
  const out: number[] = [];
  for (const layer of layers) {
    out.push(...bytesField(3, layer));
  }
  return Uint8Array.from(out);
}

/** Encodes a `Value` message holding a string. */
export function valueString(text: string): number[] {
  return stringField(1, text);
}

/** Encodes a `Value` message holding a `uint`. */
export function valueUint(value: number): number[] {
  return varintField(5, value);
}

/** Encodes a `Value` message holding a `float`. */
export function valueFloat(value: number): number[] {
  return [...tag(2, WIRE_FIXED32), ...floatBytes(value)];
}

/** Encodes a `Value` message holding a `double`. */
export function valueDouble(value: number): number[] {
  return [...tag(3, WIRE_FIXED64), ...doubleBytes(value)];
}

/** Encodes a `Value` message holding an `int` (a 64-bit two's complement varint). */
export function valueInt(value: bigint): number[] {
  return varintField(4, BigInt.asUintN(64, value));
}

/** Encodes a `Value` message holding a `sint` (ZigZag varint). */
export function valueSint(value: number): number[] {
  return varintField(6, zigzag(value));
}

/** Encodes a `Value` message holding a `bool`. */
export function valueBool(value: boolean): number[] {
  return varintField(7, value ? 1 : 0);
}

/**
 * Returns a deterministic pseudo-random generator (mulberry32) yielding
 * floats in `[0, 1)`. The same seed always gives the same sequence.
 */
export function mulberry32(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let t = state;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** Returns `length` pseudo-random bytes drawn from `random`. */
export function randomBytes(random: () => number, length: number): Uint8Array {
  const out = new Uint8Array(length);
  for (let i = 0; i < length; i++) {
    out[i] = Math.floor(random() * 256);
  }
  return out;
}
