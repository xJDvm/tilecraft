import struct
from collections.abc import Callable

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from tilecraft.pbf import (
    WIRE_FIXED32,
    WIRE_FIXED64,
    WIRE_LENGTH_DELIMITED,
    WIRE_VARINT,
    PbfError,
    PbfReader,
    PbfWriter,
)

UINT64 = st.integers(min_value=0, max_value=(1 << 64) - 1)
INT64 = st.integers(min_value=-(1 << 63), max_value=(1 << 63) - 1)
UINT32 = st.integers(min_value=0, max_value=(1 << 32) - 1)
FIELD = st.integers(min_value=1, max_value=(1 << 29) - 1)


def _unzigzag(value: int) -> int:
    return (value >> 1) ^ -(value & 1)


def _single_field(writer: PbfWriter) -> tuple[int, int, int | bytes]:
    fields = list(PbfReader(writer.getvalue()))
    assert len(fields) == 1
    return fields[0]


def test_varint_known_vector() -> None:
    writer = PbfWriter()
    writer.varint(300)
    assert writer.getvalue() == b"\xac\x02"


def test_varint_boundaries() -> None:
    cases = {0: b"\x00", 127: b"\x7f", 128: b"\x80\x01", (1 << 64) - 1: b"\xff" * 9 + b"\x01"}
    for value, encoded in cases.items():
        writer = PbfWriter()
        writer.varint(value)
        assert writer.getvalue() == encoded


@pytest.mark.parametrize(
    ("value", "expected"),
    [(0, 0), (-1, 1), (1, 2), (-2, 3), (2, 4), (-(1 << 31), (1 << 32) - 1)],
)
def test_zigzag32_known_vectors(value: int, expected: int) -> None:
    assert PbfWriter.zigzag32(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [(0, 0), (-1, 1), (1, 2), (-2, 3), (-(1 << 63), (1 << 64) - 1)],
)
def test_zigzag64_known_vectors(value: int, expected: int) -> None:
    assert PbfWriter.zigzag64(value) == expected


@settings(deadline=None)
@given(st.integers(min_value=-(1 << 31), max_value=(1 << 31) - 1))
def test_zigzag32_matches_zigzag64_and_inverts(n: int) -> None:
    encoded = PbfWriter.zigzag32(n)
    assert encoded < 1 << 32
    assert encoded == PbfWriter.zigzag64(n)
    assert _unzigzag(encoded) == n


@settings(deadline=None)
@given(UINT64)
def test_uint_field_round_trip(value: int) -> None:
    writer = PbfWriter()
    writer.uint_field(3, value)
    assert _single_field(writer) == (3, WIRE_VARINT, value)


@settings(deadline=None)
@given(FIELD, INT64)
def test_sint_field_round_trip(field: int, value: int) -> None:
    writer = PbfWriter()
    writer.sint_field(field, value)
    number, wire, raw = _single_field(writer)
    assert (number, wire) == (field, WIRE_VARINT)
    assert isinstance(raw, int)
    assert _unzigzag(raw) == value


@settings(deadline=None)
@given(st.booleans())
def test_bool_field_round_trip(value: bool) -> None:
    writer = PbfWriter()
    writer.bool_field(1, value)
    assert _single_field(writer) == (1, WIRE_VARINT, int(value))


@settings(deadline=None)
@given(st.floats(allow_nan=True, allow_infinity=True))
def test_double_field_round_trip(value: float) -> None:
    writer = PbfWriter()
    writer.double_field(4, value)
    number, wire, raw = _single_field(writer)
    assert (number, wire) == (4, WIRE_FIXED64)
    assert raw == struct.pack("<d", value)


@settings(deadline=None)
@given(st.floats(width=32, allow_nan=True, allow_infinity=True))
def test_float_field_round_trip(value: float) -> None:
    writer = PbfWriter()
    writer.float_field(5, value)
    number, wire, raw = _single_field(writer)
    assert (number, wire) == (5, WIRE_FIXED32)
    assert raw == struct.pack("<f", value)


@settings(deadline=None)
@given(st.binary(max_size=512))
def test_bytes_field_round_trip(value: bytes) -> None:
    writer = PbfWriter()
    writer.bytes_field(2, value)
    assert _single_field(writer) == (2, WIRE_LENGTH_DELIMITED, value)


@settings(deadline=None)
@given(st.text(max_size=256))
def test_string_field_round_trip(value: str) -> None:
    writer = PbfWriter()
    writer.string_field(1, value)
    assert _single_field(writer) == (1, WIRE_LENGTH_DELIMITED, value.encode("utf-8"))


@settings(deadline=None)
@given(FIELD, st.lists(UINT32, max_size=200))
def test_packed_uint32_round_trip(field: int, values: list[int]) -> None:
    writer = PbfWriter()
    writer.packed_uint32(field, values)
    encoded = writer.getvalue()
    if not values:
        assert encoded == b""
        return
    number, wire, payload = _single_field(writer)
    assert (number, wire) == (field, WIRE_LENGTH_DELIMITED)
    assert isinstance(payload, bytes)
    assert PbfReader.read_packed_uint32(payload) == values


@settings(deadline=None)
@given(st.text(max_size=32), UINT64, st.binary(max_size=64))
def test_nested_message_round_trip(name: str, number: int, blob: bytes) -> None:
    inner = PbfWriter()
    inner.uint_field(1, number)
    inner.bytes_field(2, blob)
    outer = PbfWriter()
    outer.string_field(1, name)
    outer.message(2, inner)

    fields = list(PbfReader(outer.getvalue()))
    assert [wire for _, wire, _ in fields] == [WIRE_LENGTH_DELIMITED, WIRE_LENGTH_DELIMITED]
    assert fields[0][2] == name.encode("utf-8")
    embedded = fields[1][2]
    assert isinstance(embedded, bytes)
    assert list(PbfReader(embedded)) == [(1, WIRE_VARINT, number), (2, WIRE_LENGTH_DELIMITED, blob)]


@settings(deadline=None)
@given(st.binary(max_size=256))
def test_reader_only_raises_pbf_error_on_arbitrary_input(data: bytes) -> None:
    try:
        for field, wire, value in PbfReader(data):
            assert field >= 1
            assert wire in (WIRE_VARINT, WIRE_FIXED64, WIRE_LENGTH_DELIMITED, WIRE_FIXED32)
            assert isinstance(value, int | bytes)
    except PbfError:
        pass


@settings(deadline=None)
@given(st.binary(max_size=256))
def test_packed_reader_only_raises_pbf_error_on_arbitrary_input(data: bytes) -> None:
    try:
        values = PbfReader.read_packed_uint32(data)
    except PbfError:
        return
    assert all(0 <= value <= (1 << 32) - 1 for value in values)


@pytest.mark.parametrize(
    "data",
    [
        b"\x08",  # varint field with no value
        b"\x80",  # varint continuation bit with nothing after it
        b"\x12\x05ab",  # length prefix says 5 bytes, only 2 present
        b"\x12",  # length-delimited key with no length
        b"\x09\x00\x00\x00",  # fixed64 needs 8 bytes
        b"\x0d\x00\x00",  # fixed32 needs 4 bytes
        b"\x12\x80\x80\x80\x80\x80\x80\x80\x80\x80\x01",  # huge length, no payload
    ],
)
def test_truncated_input_raises_pbf_error(data: bytes) -> None:
    with pytest.raises(PbfError):
        list(PbfReader(data))


def test_truncated_packed_payload_raises_pbf_error() -> None:
    with pytest.raises(PbfError):
        PbfReader.read_packed_uint32(b"\x81")


def test_overlong_varint_raises_pbf_error() -> None:
    with pytest.raises(PbfError, match="longer than 10 bytes"):
        list(PbfReader(b"\x08" + b"\x80" * 10 + b"\x00"))


def test_eleven_byte_varint_in_packed_payload_raises_pbf_error() -> None:
    with pytest.raises(PbfError):
        PbfReader.read_packed_uint32(b"\xff" * 10 + b"\x01")


def test_varint_exceeding_64_bits_raises_pbf_error() -> None:
    with pytest.raises(PbfError, match="exceeds 64 bits"):
        list(PbfReader(b"\x08" + b"\xff" * 9 + b"\x02"))


def test_max_length_varint_is_accepted() -> None:
    assert list(PbfReader(b"\x08" + b"\xff" * 9 + b"\x01")) == [(1, WIRE_VARINT, (1 << 64) - 1)]


def test_packed_value_above_uint32_raises_pbf_error() -> None:
    payload = PbfWriter()
    payload.varint(1 << 32)
    with pytest.raises(PbfError, match="exceeds uint32"):
        PbfReader.read_packed_uint32(payload.getvalue())


@pytest.mark.parametrize("data", [b"\x00\x00", b"\x00\x01"])
def test_field_number_zero_raises_pbf_error(data: bytes) -> None:
    with pytest.raises(PbfError, match="invalid field number"):
        list(PbfReader(data))


def test_field_number_above_limit_raises_pbf_error() -> None:
    writer = PbfWriter()
    writer.varint((1 << 29) << 3)
    with pytest.raises(PbfError, match="invalid field number"):
        list(PbfReader(writer.getvalue()))


@pytest.mark.parametrize("wire", [3, 4, 6, 7])
def test_unsupported_wire_type_raises_pbf_error(wire: int) -> None:
    with pytest.raises(PbfError, match="unsupported wire type"):
        list(PbfReader(bytes([(1 << 3) | wire])))


def test_empty_input_yields_nothing() -> None:
    assert list(PbfReader(b"")) == []


@pytest.mark.parametrize(
    "call",
    [
        lambda w: w.varint(-1),
        lambda w: w.varint(1 << 64),
        lambda w: w.tag(0, WIRE_VARINT),
        lambda w: w.tag(1 << 29, WIRE_VARINT),
        lambda w: w.tag(1, 3),
        lambda w: w.sint_field(1, 1 << 63),
        lambda w: w.float_field(1, 1e300),
        lambda w: w.packed_uint32(1, [1 << 32]),
        lambda w: w.packed_uint32(1, [-1]),
    ],
)
def test_writer_rejects_out_of_range_arguments(call: Callable[[PbfWriter], object]) -> None:
    with pytest.raises(ValueError):
        call(PbfWriter())


@pytest.mark.parametrize("value", [-(1 << 31) - 1, 1 << 31])
def test_zigzag32_rejects_out_of_range(value: int) -> None:
    with pytest.raises(ValueError):
        PbfWriter.zigzag32(value)


@pytest.mark.parametrize("value", [-(1 << 63) - 1, 1 << 63])
def test_zigzag64_rejects_out_of_range(value: int) -> None:
    with pytest.raises(ValueError):
        PbfWriter.zigzag64(value)


def test_empty_packed_field_emits_nothing() -> None:
    writer = PbfWriter()
    writer.packed_uint32(1, [])
    assert writer.getvalue() == b""
