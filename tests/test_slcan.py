"""SLCAN text protocol helpers used by the COM-port USB-CAN backend."""

from __future__ import annotations

from can_studio.core.bus import create_backend
from can_studio.core.can_codec import CanFrame, DIR_RX
from can_studio.core.slcan import (
    BITRATE_CODES,
    _port_sort_key,
    format_slcan_frame,
    parse_slcan_line,
)


def test_parse_slcan_standard_frame():
    frame = parse_slcan_line("t20580102030405060708")
    assert frame is not None
    assert (frame.can_id, frame.extended, frame.remote) == (0x205, False, False)
    assert frame.data == bytes(range(1, 9))
    assert frame.direction == DIR_RX


def test_parse_slcan_extended_and_remote_frames():
    extended = parse_slcan_line("T18FF50E5102")
    assert extended is not None
    assert extended.can_id == 0x18FF50E5
    assert extended.extended is True
    assert extended.data == b"\x02"
    remote = parse_slcan_line("r123")
    assert remote is not None
    assert (remote.can_id, remote.remote, remote.data) == (0x123, True, b"")


def test_parse_slcan_rejects_bad_lines():
    assert parse_slcan_line("") is None
    assert parse_slcan_line("V1234") is None
    assert parse_slcan_line("t20") is None
    assert parse_slcan_line("t2059") is None
    assert parse_slcan_line("t7FF8ZZ") is None


def test_format_slcan_round_trip():
    frame = CanFrame(can_id=0x205, data=b"\x01\x02\x03")
    assert format_slcan_frame(frame) == b"t2053010203\r"
    decoded = parse_slcan_line("t2053010203")
    assert decoded is not None
    assert (decoded.can_id, decoded.data, decoded.direction) == (0x205, b"\x01\x02\x03", DIR_RX)
    extended = CanFrame(can_id=0x18FF50E5, data=b"\xaa", extended=True)
    assert format_slcan_frame(extended) == b"T18FF50E51AA\r"
    remote = CanFrame(can_id=0x321, remote=True)
    assert format_slcan_frame(remote) == b"r3210\r"


def test_bitrates_cover_top_bar_choices():
    for bitrate in (100_000, 125_000, 250_000, 500_000, 1_000_000):
        assert bitrate in BITRATE_CODES


def test_port_sort_orders_com_numbers_naturally():
    names = ["COM10", "COM2", "ttyUSB0"]
    assert sorted(names, key=_port_sort_key) == ["COM2", "COM10", "ttyUSB0"]


def test_create_backend_supports_serial_kind():
    backend = create_backend("slcan", {"port": "COM3"})
    assert backend.name == "slcan"
