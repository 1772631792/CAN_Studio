"""Unit tests for CAN frame helpers."""

from __future__ import annotations

import pytest

from can_studio.core.can_codec import (
    CanFrame,
    decode_field,
    extract_bits,
    float_to_uint,
    hex_bytes,
    insert_bits,
    parse_hex_bytes,
    parse_id_text,
    sign_extend,
    uint_to_float,
)


def test_parse_hex_accepts_common_separators():
    assert parse_hex_bytes("01 02 0A") == b"\x01\x02\x0a"
    assert parse_hex_bytes("01020A") == b"\x01\x02\x0a"
    assert parse_hex_bytes("0x01, 0x02; 0x0A") == b"\x01\x02\x0a"
    assert parse_hex_bytes("01:02-0A") == b"\x01\x02\x0a"
    assert parse_hex_bytes("") == b""


def test_parse_hex_rejects_bad_input():
    with pytest.raises(ValueError):
        parse_hex_bytes("01 0")
    with pytest.raises(ValueError):
        parse_hex_bytes("GG")
    with pytest.raises(ValueError):
        parse_hex_bytes("00 01 02 03 04 05 06 07 08")


def test_hex_bytes_round_trip():
    data = bytes(range(8))
    assert hex_bytes(data) == "00 01 02 03 04 05 06 07"
    assert parse_hex_bytes(hex_bytes(data)) == data


def test_parse_id_detects_extended():
    assert parse_id_text("201") == (0x201, False)
    assert parse_id_text("0x18FF50E5") == (0x18FF50E5, True)
    assert parse_id_text("7FF") == (0x7FF, False)
    with pytest.raises(ValueError):
        parse_id_text("")
    with pytest.raises(ValueError):
        parse_id_text("XYZ")


def test_intel_bit_fields():
    data = bytes([0b1010_0101, 0b0000_0011])
    assert extract_bits(data, 0, 4) == 0b0101
    assert extract_bits(data, 4, 4) == 0b1010
    assert extract_bits(data, 8, 4) == 0b0011
    assert decode_field(data, 0, 8) == 0xA5
    assert decode_field(bytes([0xFF]), 0, 8, signed=True) == -1
    assert sign_extend(0b1000, 4) == -8


def test_insert_bits_round_trip():
    buffer = bytearray(8)
    insert_bits(buffer, 4, 12, 0xABC)
    assert extract_bits(buffer, 4, 12) == 0xABC
    insert_bits(buffer, 0, 4, 0x5)
    assert buffer[0] & 0x0F == 0x05
    assert extract_bits(buffer, 4, 12) == 0xABC  # neighbouring field untouched
    insert_bits(buffer, 0, 8, 0xFF)
    assert buffer[0] == 0xFF  # a full-byte write covers the low nibble


def test_big_endian_unaligned_12bit_field():
    data = bytes([0x12, 0x34, 0xAB, 0xCD])
    assert extract_bits(data, 0, 16, byte_order="big") == 0x1234
    assert extract_bits(data, 4, 12, byte_order="big") == 0x234
    buffer = bytearray(4)
    insert_bits(buffer, 4, 12, 0x234, byte_order="big")
    assert extract_bits(bytes(buffer), 4, 12, byte_order="big") == 0x234


def test_big_endian_byte_aligned_field():
    buffer = bytearray(8)
    insert_bits(buffer, 0, 16, 0x1234, byte_order="big")
    assert buffer[:2] == b"\x12\x34"
    assert extract_bits(bytes(buffer), 0, 16, byte_order="big") == 0x1234


def test_damiao_float_mapping():
    assert float_to_uint(0.0, -12.5, 12.5, 16) == 32767
    assert float_to_uint(12.5, -12.5, 12.5, 16) == 65535
    assert float_to_uint(-12.5, -12.5, 12.5, 16) == 0
    assert uint_to_float(32767, -12.5, 12.5, 16) == pytest.approx(0.0, abs=1e-3)
    for value in (-30.0, -10.0, 0.0, 7.5, 30.0):
        raw = float_to_uint(value, -30.0, 30.0, 12)
        assert uint_to_float(raw, -30.0, 30.0, 12) == pytest.approx(value, abs=0.02)


def test_frame_properties():
    frame = CanFrame(can_id=0x201, data=bytes(8), extended=False)
    assert frame.id_text == "201"
    assert frame.dlc == 8
    assert frame.data_hex == "00 00 00 00 00 00 00 00"
    assert frame.bits > 47
    assert frame.with_timestamp(123.0, "回放").timestamp == 123.0
    assert CanFrame(can_id=0x18FF50E5, extended=True).id_text == "18FF50E5"
