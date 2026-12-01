"""Minimal Protocol Buffers wire-format writer and reader.

Only the primitives needed by the MVT encoder are implemented: varints,
ZigZag mapping, fixed 32- and 64-bit values and length-delimited payloads.
The reader works on raw fields and does not model message schemas; it is
used to validate encoder output in tests and to decode simple messages.
"""

import struct
from collections.abc import Iterable, Iterator

__all__ = [
    "WIRE_FIXED32",
    "WIRE_FIXED64",
    "WIRE_LENGTH_DELIMITED",
    "WIRE_VARINT",
    "FieldValue",
    "PbfError",
    "PbfReader",
    "PbfWriter",
]

WIRE_VARINT = 0
"""Wire type for varint-encoded integers (int32, uint64, sint64, bool)."""
WIRE_FIXED64 = 1
"""Wire type for 8-byte little-endian values (double)."""
WIRE_LENGTH_DELIMITED = 2
"""Wire type for varint length followed by that many bytes."""
WIRE_FIXED32 = 5
"""Wire type for 4-byte little-endian values (float)."""

_SUPPORTED_WIRES = (WIRE_VARINT, WIRE_FIXED64, WIRE_LENGTH_DELIMITED, WIRE_FIXED32)
_MAX_VARINT_BYTES = 10
_MAX_UINT32 = (1 << 32) - 1
_MAX_UINT64 = (1 << 64) - 1
_MAX_FIELD_NUMBER = (1 << 29) - 1

FieldValue = int | bytes
"""Decoded field payload: an int for varint fields, raw bytes otherwise.

Fixed-width fields are returned as their little-endian bytes (8 or 4 bytes);
decode them with :mod:`struct`.
"""


class PbfError(ValueError):
    """Raised when protobuf wire-format input is truncated or malformed."""


class PbfWriter:
    """Accumulates protobuf wire-format bytes in memory.

    Every method appends to the internal buffer; :meth:`getvalue` returns the
    encoded message. Out-of-range arguments raise :class:`ValueError`.
    """

    def __init__(self) -> None:
        self._buf = bytearray()

    @staticmethod
    def zigzag32(n: int) -> int:
        """Map a signed 32-bit integer to an unsigned one (ZigZag encoding).

        Raises:
            ValueError: If ``n`` is outside the int32 range.
        """
        if not -(1 << 31) <= n < (1 << 31):
            raise ValueError(f"{n} does not fit in a signed 32-bit integer")
        return ((n << 1) ^ (n >> 31)) & _MAX_UINT32

    @staticmethod
    def zigzag64(n: int) -> int:
        """Map a signed 64-bit integer to an unsigned one (ZigZag encoding).

        Raises:
            ValueError: If ``n`` is outside the int64 range.
        """
        if not -(1 << 63) <= n < (1 << 63):
            raise ValueError(f"{n} does not fit in a signed 64-bit integer")
        return ((n << 1) ^ (n >> 63)) & _MAX_UINT64

    def varint(self, n: int) -> None:
        """Append ``n`` as a base-128 varint.

        Raises:
            ValueError: If ``n`` is negative or not below 2**64.
        """
        if not 0 <= n <= _MAX_UINT64:
            raise ValueError(f"varint {n} is outside [0, 2**64)")
        self._write_varint(n)

    def tag(self, field: int, wire: int) -> None:
        """Append the key that introduces a field.

        Raises:
            ValueError: If the field number is outside [1, 2**29) or the wire
                type is not one of the supported wire types.
        """
        if not 1 <= field <= _MAX_FIELD_NUMBER:
            raise ValueError(f"field number {field} is outside [1, 2**29)")
        if wire not in _SUPPORTED_WIRES:
            raise ValueError(f"unsupported wire type {wire}")
        self._write_varint((field << 3) | wire)

    def uint_field(self, field: int, value: int) -> None:
        """Append an unsigned integer (uint32/uint64/enum) field."""
        self.tag(field, WIRE_VARINT)
        self.varint(value)

    def sint_field(self, field: int, value: int) -> None:
        """Append a signed integer field using ZigZag varint encoding (sint64)."""
        self.tag(field, WIRE_VARINT)
        self._write_varint(self.zigzag64(value))

    def bool_field(self, field: int, value: bool) -> None:
        """Append a boolean field as a varint 0 or 1."""
        self.tag(field, WIRE_VARINT)
        self._write_varint(1 if value else 0)

    def double_field(self, field: int, value: float) -> None:
        """Append a 64-bit IEEE 754 field (little-endian)."""
        self.tag(field, WIRE_FIXED64)
        self._buf += struct.pack("<d", value)

    def float_field(self, field: int, value: float) -> None:
        """Append a 32-bit IEEE 754 field (little-endian).

        Raises:
            ValueError: If ``value`` is finite and too large for float32.
        """
        try:
            payload = struct.pack("<f", value)
        except OverflowError as exc:
            raise ValueError(f"{value} is too large for a 32-bit float") from exc
        self.tag(field, WIRE_FIXED32)
        self._buf += payload

    def bytes_field(self, field: int, value: bytes) -> None:
        """Append a length-delimited field holding raw bytes."""
        self.tag(field, WIRE_LENGTH_DELIMITED)
        self._write_varint(len(value))
        self._buf += value

    def string_field(self, field: int, value: str) -> None:
        """Append a length-delimited field holding the UTF-8 encoding of ``value``.

        Raises:
            UnicodeEncodeError: If ``value`` contains unencodable code points.
        """
        self.bytes_field(field, value.encode("utf-8"))

    def packed_uint32(self, field: int, values: Iterable[int]) -> None:
        """Append a packed repeated uint32 field.

        An empty ``values`` produces no output, as an empty packed field is
        indistinguishable from an absent one.

        Raises:
            ValueError: If any value is outside [0, 2**32).
        """
        payload = PbfWriter()
        for value in values:
            if not 0 <= value <= _MAX_UINT32:
                raise ValueError(f"packed value {value} is outside [0, 2**32)")
            payload.varint(value)
        body = payload.getvalue()
        if body:
            self.bytes_field(field, body)

    def message(self, field: int, writer: "PbfWriter") -> None:
        """Append ``writer``'s encoded bytes as an embedded message field."""
        self.bytes_field(field, writer.getvalue())

    def getvalue(self) -> bytes:
        """Return the encoded bytes accumulated so far."""
        return bytes(self._buf)

    def _write_varint(self, n: int) -> None:
        while n > 0x7F:
            self._buf.append((n & 0x7F) | 0x80)
            n >>= 7
        self._buf.append(n)


class PbfReader:
    """Decodes protobuf wire-format bytes field by field.

    Iterating yields ``(field_number, wire_type, value)`` tuples in stream
    order. Malformed input raises :class:`PbfError` lazily, when the offending
    field is reached.
    """

    def __init__(self, data: bytes) -> None:
        self._data = data

    def __iter__(self) -> Iterator[tuple[int, int, FieldValue]]:
        data = self._data
        pos = 0
        while pos < len(data):
            key, pos = _read_varint(data, pos)
            field = key >> 3
            wire = key & 0x7
            if not 1 <= field <= _MAX_FIELD_NUMBER:
                raise PbfError(f"invalid field number {field}")
            value: FieldValue
            if wire == WIRE_VARINT:
                value, pos = _read_varint(data, pos)
            elif wire == WIRE_FIXED64:
                value, pos = _read_bytes(data, pos, 8)
            elif wire == WIRE_LENGTH_DELIMITED:
                length, pos = _read_varint(data, pos)
                value, pos = _read_bytes(data, pos, length)
            elif wire == WIRE_FIXED32:
                value, pos = _read_bytes(data, pos, 4)
            else:
                raise PbfError(f"unsupported wire type {wire}")
            yield field, wire, value

    @staticmethod
    def read_packed_uint32(payload: bytes) -> list[int]:
        """Decode the body of a packed uint32 field.

        Raises:
            PbfError: If the payload is truncated, contains an over-long varint,
                or holds a value outside [0, 2**32).
        """
        values: list[int] = []
        pos = 0
        while pos < len(payload):
            value, pos = _read_varint(payload, pos)
            if value > _MAX_UINT32:
                raise PbfError(f"packed value {value} exceeds uint32")
            values.append(value)
        return values


def _read_varint(data: bytes, pos: int) -> tuple[int, int]:
    """Read a varint starting at ``pos``; return the value and the next position."""
    result = 0
    for index in range(_MAX_VARINT_BYTES):
        if pos >= len(data):
            raise PbfError("truncated varint")
        byte = data[pos]
        pos += 1
        result |= (byte & 0x7F) << (7 * index)
        if byte < 0x80:
            if result > _MAX_UINT64:
                raise PbfError("varint exceeds 64 bits")
            return result, pos
    raise PbfError("varint longer than 10 bytes")


def _read_bytes(data: bytes, pos: int, length: int) -> tuple[bytes, int]:
    """Return ``length`` bytes starting at ``pos`` and the position after them."""
    end = pos + length
    if end > len(data):
        raise PbfError("truncated field payload")
    return data[pos:end], end
