/**
 * Mapbox Vector Tile (MVT 2.1) decoder.
 *
 * {@link decodeTile} turns the bytes of one `Tile` message into layers of
 * features with integer tile-space geometry. It checks command structure,
 * parameter counts, index bounds, extents and geometry shape per type, and
 * reports every violation as an {@link MvtError}.
 */

import {
  decodeZigzag,
  PbfError,
  PbfReader,
  type FieldTag,
  WIRE_FIXED32,
  WIRE_FIXED64,
  WIRE_LENGTH_DELIMITED,
  type WireType,
  WIRE_VARINT,
} from "./pbf";

/** Largest tile the decoder accepts, in bytes. Tiles from the server stay far below. */
export const MAX_TILE_BYTES = 8 * 1024 * 1024;

/** Extent assumed when a layer does not state one (MVT default). */
const DEFAULT_EXTENT = 4096;

/** Largest extent the decoder accepts. */
const MAX_EXTENT = 1 << 16;

/** Largest absolute tile coordinate: geometry parameters are sint32. */
const MAX_COORDINATE = 2 ** 31 - 1;

/** Largest unsigned 32-bit value, the bound of packed tag and geometry words. */
const UINT32_MAX = 2 ** 32 - 1;

const COMMAND_MOVE_TO = 1;
const COMMAND_LINE_TO = 2;
const COMMAND_CLOSE_PATH = 7;

const TILE_LAYERS_FIELD = 3;
const LAYER_FIELD = {
  name: 1,
  features: 2,
  keys: 3,
  values: 4,
  extent: 5,
  version: 15,
} as const;
const FEATURE_FIELD = { id: 1, tags: 2, type: 3, geometry: 4 } as const;
const VALUE_FIELD = { string: 1, float: 2, double: 3, int: 4, uint: 5, sint: 6, bool: 7 } as const;

const GEOMETRY_TYPES = ["unknown", "point", "line", "polygon"] as const;

/** Geometry kind of a feature, as stored in the `type` field. */
export type GeometryType = (typeof GEOMETRY_TYPES)[number];

/** Attribute value. Integers and floats are decoded to JavaScript numbers. */
export type MvtValue = string | number | boolean;

/** A point in tile coordinates. Both axes may be negative or exceed the extent. */
export type Point = readonly [x: number, y: number];

/**
 * One connected run of a feature's geometry: a line, a point or a ring.
 *
 * Rings are stored without repeating the first point; `closed` is true when
 * the run ended with a ClosePath command.
 */
export interface Part {
  readonly points: readonly Point[];
  readonly closed: boolean;
}

/** A decoded feature. */
export interface Feature {
  readonly id: number;
  readonly type: GeometryType;
  readonly properties: ReadonlyMap<string, MvtValue>;
  readonly geometry: readonly Part[];
}

/** A decoded layer. */
export interface Layer {
  readonly name: string;
  readonly version: number;
  readonly extent: number;
  readonly features: readonly Feature[];
}

/** Raised when tile bytes violate the MVT specification or the decoder limits. */
export class MvtError extends Error {
  constructor(message: string, options?: ErrorOptions) {
    super(message, options);
    this.name = "MvtError";
  }
}

const utf8 = new TextDecoder("utf-8", { fatal: true });

/** Mutable geometry run used while a feature is being decoded. */
interface OpenPart {
  readonly points: Point[];
  closed: boolean;
}

/**
 * Decodes one MVT `Tile` message.
 *
 * Fields of unknown number are skipped, as the protobuf format requires.
 * Tiles with no layers decode to an empty array.
 *
 * @throws {MvtError} if the input is longer than {@link MAX_TILE_BYTES}, is
 * truncated or malformed, or breaks the rules of the MVT specification.
 */
export function decodeTile(bytes: Uint8Array): Layer[] {
  if (bytes.length > MAX_TILE_BYTES) {
    throw new MvtError(`tile of ${bytes.length} bytes exceeds ${MAX_TILE_BYTES} bytes`);
  }
  try {
    return readTile(new PbfReader(bytes));
  } catch (error) {
    if (error instanceof PbfError) {
      throw new MvtError(error.message, { cause: error });
    }
    throw error;
  }
}

function readTile(reader: PbfReader): Layer[] {
  const layers: Layer[] = [];
  while (!reader.done) {
    const tag = reader.readTag();
    if (tag.field === TILE_LAYERS_FIELD) {
      expectWire(tag, WIRE_LENGTH_DELIMITED);
      layers.push(readLayer(reader.readBytes()));
    } else {
      reader.skip(tag.wire);
    }
  }
  return layers;
}

function readLayer(bytes: Uint8Array): Layer {
  const reader = new PbfReader(bytes);
  let name = "";
  let version = 1;
  let extent = DEFAULT_EXTENT;
  const keys: string[] = [];
  const values: MvtValue[] = [];
  // Features may precede keys and values on the wire, so they are decoded last.
  const rawFeatures: Uint8Array[] = [];
  while (!reader.done) {
    const tag = reader.readTag();
    switch (tag.field) {
      case LAYER_FIELD.name:
        expectWire(tag, WIRE_LENGTH_DELIMITED);
        name = readString(reader.readBytes());
        break;
      case LAYER_FIELD.features:
        expectWire(tag, WIRE_LENGTH_DELIMITED);
        rawFeatures.push(reader.readBytes());
        break;
      case LAYER_FIELD.keys:
        expectWire(tag, WIRE_LENGTH_DELIMITED);
        keys.push(readString(reader.readBytes()));
        break;
      case LAYER_FIELD.values:
        expectWire(tag, WIRE_LENGTH_DELIMITED);
        values.push(readValue(reader.readBytes()));
        break;
      case LAYER_FIELD.extent:
        expectWire(tag, WIRE_VARINT);
        extent = reader.readUint();
        if (extent < 1 || extent > MAX_EXTENT) {
          throw new MvtError(`extent must be within [1, ${MAX_EXTENT}], got ${extent}`);
        }
        break;
      case LAYER_FIELD.version:
        expectWire(tag, WIRE_VARINT);
        version = reader.readUint();
        break;
      default:
        reader.skip(tag.wire);
    }
  }
  const features = rawFeatures.map((raw) => readFeature(raw, keys, values));
  return { name, version, extent, features };
}

function readValue(bytes: Uint8Array): MvtValue {
  const reader = new PbfReader(bytes);
  let value: MvtValue | undefined;
  while (!reader.done) {
    const tag = reader.readTag();
    switch (tag.field) {
      case VALUE_FIELD.string:
        expectWire(tag, WIRE_LENGTH_DELIMITED);
        value = readString(reader.readBytes());
        break;
      case VALUE_FIELD.float:
        expectWire(tag, WIRE_FIXED32);
        value = reader.readFloat32();
        break;
      case VALUE_FIELD.double:
        expectWire(tag, WIRE_FIXED64);
        value = reader.readFloat64();
        break;
      case VALUE_FIELD.int:
        expectWire(tag, WIRE_VARINT);
        value = Number(BigInt.asIntN(64, reader.readBigUint()));
        break;
      case VALUE_FIELD.uint:
        expectWire(tag, WIRE_VARINT);
        value = Number(reader.readBigUint());
        break;
      case VALUE_FIELD.sint:
        expectWire(tag, WIRE_VARINT);
        value = zigzag64(reader.readBigUint());
        break;
      case VALUE_FIELD.bool:
        expectWire(tag, WIRE_VARINT);
        value = reader.readBigUint() !== 0n;
        break;
      default:
        reader.skip(tag.wire);
    }
  }
  if (value === undefined) {
    throw new MvtError("value message holds no value");
  }
  return value;
}

function readFeature(
  bytes: Uint8Array,
  keys: readonly string[],
  values: readonly MvtValue[],
): Feature {
  const reader = new PbfReader(bytes);
  let id = 0;
  let typeCode = 0;
  const tags: number[] = [];
  const commands: number[] = [];
  while (!reader.done) {
    const tag = reader.readTag();
    switch (tag.field) {
      case FEATURE_FIELD.id:
        expectWire(tag, WIRE_VARINT);
        id = reader.readUint();
        break;
      case FEATURE_FIELD.tags:
        expectWire(tag, WIRE_LENGTH_DELIMITED);
        readPacked(reader.readBytes(), tags);
        break;
      case FEATURE_FIELD.type:
        expectWire(tag, WIRE_VARINT);
        typeCode = reader.readUint();
        break;
      case FEATURE_FIELD.geometry:
        expectWire(tag, WIRE_LENGTH_DELIMITED);
        readPacked(reader.readBytes(), commands);
        break;
      default:
        reader.skip(tag.wire);
    }
  }
  const type = GEOMETRY_TYPES[typeCode];
  if (type === undefined) {
    throw new MvtError(`unknown geometry type ${typeCode}`);
  }
  const geometry = readGeometry(commands);
  checkGeometry(type, geometry);
  return { id, type, properties: readProperties(tags, keys, values), geometry };
}

/** Pairs the tag list into `key, value` index pairs and resolves them. */
function readProperties(
  tags: readonly number[],
  keys: readonly string[],
  values: readonly MvtValue[],
): ReadonlyMap<string, MvtValue> {
  if (tags.length % 2 !== 0) {
    throw new MvtError("feature tags hold an odd number of indices");
  }
  const properties = new Map<string, MvtValue>();
  for (let i = 0; i < tags.length; i += 2) {
    const key = lookup(keys, tags[i], "key");
    properties.set(key, lookup(values, tags[i + 1], "value"));
  }
  return properties;
}

/**
 * Decodes a geometry command stream into parts.
 *
 * A MoveTo starts a new part for every point it carries; LineTo extends the
 * open part; ClosePath closes it. Parameters are ZigZag deltas from a cursor
 * that persists across commands.
 */
function readGeometry(commands: readonly number[]): Part[] {
  const parts: OpenPart[] = [];
  let current: OpenPart | undefined;
  const cursor = { x: 0, y: 0, index: 0 };

  const nextWord = (): number => {
    const word = commands[cursor.index];
    if (word === undefined) {
      throw new MvtError("geometry ends in the middle of a command");
    }
    cursor.index += 1;
    return word;
  };
  const nextPoint = (): Point => {
    cursor.x += decodeZigzag(nextWord());
    cursor.y += decodeZigzag(nextWord());
    if (Math.abs(cursor.x) > MAX_COORDINATE || Math.abs(cursor.y) > MAX_COORDINATE) {
      throw new MvtError("geometry coordinate exceeds the sint32 range");
    }
    return [cursor.x, cursor.y];
  };

  while (cursor.index < commands.length) {
    const command = nextWord();
    const id = command & 7;
    const count = command >>> 3;
    if (count === 0) {
      throw new MvtError("geometry command count must be positive");
    }
    switch (id) {
      case COMMAND_MOVE_TO:
        for (let k = 0; k < count; k++) {
          current = { points: [nextPoint()], closed: false };
          parts.push(current);
        }
        break;
      case COMMAND_LINE_TO:
        if (current === undefined || current.closed) {
          throw new MvtError("LineTo without an open part");
        }
        for (let k = 0; k < count; k++) {
          current.points.push(nextPoint());
        }
        break;
      case COMMAND_CLOSE_PATH:
        if (count !== 1) {
          throw new MvtError("ClosePath must have count 1");
        }
        if (current === undefined || current.closed) {
          throw new MvtError("ClosePath without an open part");
        }
        current.closed = true;
        break;
      default:
        throw new MvtError(`unknown geometry command ${id}`);
    }
  }
  return parts;
}

/** Enforces the shape each geometry type requires. */
function checkGeometry(type: GeometryType, parts: readonly Part[]): void {
  for (const part of parts) {
    const count = part.points.length;
    switch (type) {
      case "point":
        if (count !== 1 || part.closed) {
          throw new MvtError("point geometry must hold single unclosed points");
        }
        break;
      case "line":
        if (count < 2 || part.closed) {
          throw new MvtError("line geometry must hold unclosed parts of two or more points");
        }
        break;
      case "polygon":
        if (count < 3 || !part.closed) {
          throw new MvtError("polygon geometry must hold closed rings of three or more points");
        }
        break;
      case "unknown":
        break;
    }
  }
}

/** Appends every varint of a packed payload to `out`, bounded to uint32. */
function readPacked(bytes: Uint8Array, out: number[]): void {
  const reader = new PbfReader(bytes);
  while (!reader.done) {
    const value = reader.readUint();
    if (value > UINT32_MAX) {
      throw new MvtError("packed value exceeds uint32");
    }
    out.push(value);
  }
}

function readString(bytes: Uint8Array): string {
  try {
    return utf8.decode(bytes);
  } catch {
    throw new MvtError("string is not valid UTF-8");
  }
}

function lookup<T>(items: readonly T[], index: number | undefined, what: string): T {
  const item = index === undefined ? undefined : items[index];
  if (item === undefined) {
    throw new MvtError(`${what} index ${index} is out of range`);
  }
  return item;
}

function zigzag64(encoded: bigint): number {
  return Number((encoded >> 1n) ^ -(encoded & 1n));
}

function expectWire(tag: FieldTag, expected: WireType): void {
  if (tag.wire !== expected) {
    throw new MvtError(`field ${tag.field} has wire type ${tag.wire}, expected ${expected}`);
  }
}
