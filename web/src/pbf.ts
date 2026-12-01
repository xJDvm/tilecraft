/**
 * Minimal Protocol Buffers wire-format reader.
 *
 * Only what the MVT decoder needs: varints, ZigZag mapping, tags, fixed
 * 32- and 64-bit values and length-delimited payloads. Every read is bounds
 * checked and malformed input raises {@link PbfError}.
 */

/** Wire type of a varint field (int32, uint64, sint64, bool, enum). */
export const WIRE_VARINT = 0;
/** Wire type of an 8-byte little-endian field (fixed64, double). */
export const WIRE_FIXED64 = 1;
/** Wire type of a length-delimited field (string, bytes, message, packed). */
export const WIRE_LENGTH_DELIMITED = 2;
/** Wire type of a 4-byte little-endian field (fixed32, float). */
export const WIRE_FIXED32 = 5;

/** Wire types accepted by the reader. Groups (3 and 4) are not supported. */
export type WireType =
  | typeof WIRE_VARINT
  | typeof WIRE_FIXED64
  | typeof WIRE_LENGTH_DELIMITED
  | typeof WIRE_FIXED32;

/** Largest field number the protobuf format allows (2^29 - 1). */
export const MAX_FIELD_NUMBER = 2 ** 29 - 1;

/** Largest unsigned 64-bit value, the upper bound of a varint. */
const UINT64_MAX = (1n << 64n) - 1n;
/** Longest varint the format allows, in bytes. */
const MAX_VARINT_BYTES = 10;

/** A decoded field tag: the field number and its wire type. */
export interface FieldTag {
  readonly field: number;
  readonly wire: WireType;
}

/** Raised when protobuf wire-format input is truncated or malformed. */
export class PbfError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "PbfError";
  }
}

/** Sequential reader over one protobuf message held in a byte array. */
export class PbfReader {
  readonly #bytes: Uint8Array;
  #pos = 0;

  /** Creates a reader positioned at the first byte of `bytes`. */
  constructor(bytes: Uint8Array) {
    this.#bytes = bytes;
  }

  /** True once every byte of the message has been consumed. */
  get done(): boolean {
    return this.#pos >= this.#bytes.length;
  }

  /**
   * Reads a varint that must fit in a safe JavaScript integer.
   *
   * @throws {PbfError} if the input ends early, the varint is longer than
   * ten bytes, or its value exceeds `Number.MAX_SAFE_INTEGER`.
   */
  readUint(): number {
    let result = 0;
    let scale = 1;
    for (let i = 0; i < MAX_VARINT_BYTES; i++) {
      const byte = this.#byte();
      result += (byte & 0x7f) * scale;
      if ((byte & 0x80) === 0) {
        if (result > Number.MAX_SAFE_INTEGER) {
          throw new PbfError("varint exceeds the safe integer range");
        }
        return result;
      }
      scale *= 128;
    }
    throw new PbfError("varint is longer than 10 bytes");
  }

  /**
   * Reads a full 64-bit varint as a bigint, for fields whose values may
   * exceed the safe integer range.
   *
   * @throws {PbfError} if the input ends early, the varint is longer than
   * ten bytes, or its value does not fit in 64 bits.
   */
  readBigUint(): bigint {
    let result = 0n;
    let shift = 0n;
    for (let i = 0; i < MAX_VARINT_BYTES; i++) {
      const byte = this.#byte();
      result |= BigInt(byte & 0x7f) << shift;
      if ((byte & 0x80) === 0) {
        if (result > UINT64_MAX) {
          throw new PbfError("varint does not fit in 64 bits");
        }
        return result;
      }
      shift += 7n;
    }
    throw new PbfError("varint is longer than 10 bytes");
  }

  /**
   * Reads a ZigZag-encoded signed varint (sint32 or sint64) whose decoded
   * value must fit in a safe integer.
   *
   * @throws {PbfError} under the same conditions as {@link readUint}.
   */
  readSint(): number {
    return decodeZigzag(this.readUint());
  }

  /**
   * Reads a field tag and validates its field number and wire type.
   *
   * @throws {PbfError} if the field number is 0 or above 2^29 - 1, or the wire
   * type is not one of the four supported types.
   */
  readTag(): FieldTag {
    const tag = this.readUint();
    const field = Math.floor(tag / 8);
    const wire = tag % 8;
    if (field < 1 || field > MAX_FIELD_NUMBER) {
      throw new PbfError(`invalid field number ${field}`);
    }
    if (!isWireType(wire)) {
      throw new PbfError(`unsupported wire type ${wire}`);
    }
    return { field, wire };
  }

  /**
   * Reads a length-delimited payload and returns a view of it (no copy).
   *
   * @throws {PbfError} if the length prefix is invalid or overruns the input.
   */
  readBytes(): Uint8Array {
    const length = this.readUint();
    this.#require(length);
    const view = this.#bytes.subarray(this.#pos, this.#pos + length);
    this.#pos += length;
    return view;
  }

  /**
   * Reads a little-endian IEEE 754 single-precision value.
   *
   * @throws {PbfError} if fewer than four bytes remain.
   */
  readFloat32(): number {
    return this.#view(4).getFloat32(0, true);
  }

  /**
   * Reads a little-endian IEEE 754 double-precision value.
   *
   * @throws {PbfError} if fewer than eight bytes remain.
   */
  readFloat64(): number {
    return this.#view(8).getFloat64(0, true);
  }

  /**
   * Skips the value of a field whose tag has already been read.
   *
   * @throws {PbfError} if the value is truncated.
   */
  skip(wire: WireType): void {
    switch (wire) {
      case WIRE_VARINT:
        this.readBigUint();
        return;
      case WIRE_FIXED64:
        this.#require(8);
        this.#pos += 8;
        return;
      case WIRE_LENGTH_DELIMITED:
        this.readBytes();
        return;
      case WIRE_FIXED32:
        this.#require(4);
        this.#pos += 4;
        return;
    }
  }

  #byte(): number {
    this.#require(1);
    const byte = this.#bytes[this.#pos] ?? 0;
    this.#pos += 1;
    return byte;
  }

  #view(length: number): DataView {
    this.#require(length);
    const view = new DataView(this.#bytes.buffer, this.#bytes.byteOffset + this.#pos, length);
    this.#pos += length;
    return view;
  }

  #require(length: number): void {
    if (length > this.#bytes.length - this.#pos) {
      throw new PbfError("unexpected end of protobuf input");
    }
  }
}

/**
 * Maps a ZigZag-encoded non-negative integer back to a signed one:
 * `0, 1, 2, 3, ...` become `0, -1, 1, -2, ...`.
 */
export function decodeZigzag(n: number): number {
  return n % 2 === 0 ? n / 2 : -(n + 1) / 2;
}

function isWireType(wire: number): wire is WireType {
  return (
    wire === WIRE_VARINT ||
    wire === WIRE_FIXED64 ||
    wire === WIRE_LENGTH_DELIMITED ||
    wire === WIRE_FIXED32
  );
}
