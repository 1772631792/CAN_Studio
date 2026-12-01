"""Dependency-free CAN frame helpers: hex I/O, bit fields and scaling."""

from __future__ import annotations

from dataclasses import dataclass, field
import math
import re
import time

DIR_RX = "RX"
DIR_TX = "TX"
DIR_REPLAY = "回放"

_HEX_SEPARATORS = re.compile(r"[\s,;:\-\.]+")


def clean_hex_text(text: str) -> str:
    """Strip common separators (space, comma, colon, dash, 0x) from hex text."""
    value = (text or "").strip()
    value = value.replace("0x", "").replace("0X", "")
    value = _HEX_SEPARATORS.sub("", value)
    return value


def parse_hex_bytes(text: str, max_bytes: int = 8) -> bytes:
    """Parse a loose hex string into bytes.

    Accepts ``01 02 0A``, ``01020A``, ``0x01,0x02`` and colon separated input.
    Raises ``ValueError`` with a readable Chinese message on bad input.
    """
    value = clean_hex_text(text)
    if not value:
        return b""
    if not re.fullmatch(r"[0-9a-fA-F]+", value):
        raise ValueError("数据中包含非十六进制字符")
    if len(value) % 2:
        raise ValueError("十六进制字符个数必须为偶数")
    data = bytes.fromhex(value)
    if len(data) > max_bytes:
        raise ValueError(f"经典 CAN 帧最多 {max_bytes} 字节，当前 {len(data)} 字节")
    return data


def hex_bytes(data: bytes) -> str:
    """Upper-case space separated hex used across the UI."""
    return " ".join(f"{value:02X}" for value in data)


def parse_id_text(text: str) -> tuple[int, bool]:
    """Return ``(can_id, extended)`` from user text like ``201`` or ``0x18FF50E5``."""
    value = (text or "").strip().replace("_", "")
    if not value:
        raise ValueError("ID 不能为空")
    try:
        can_id = int(value, 16) if not value.lower().startswith("0x") else int(value, 16)
    except ValueError as exc:
        raise ValueError("ID 必须是十六进制数字") from exc
    if can_id < 0:
        raise ValueError("ID 不能为负数")
    extended = can_id > 0x7FF
    if extended and can_id > 0x1FFFFFFF:
        raise ValueError("扩展帧 ID 最大 0x1FFFFFFF")
    return can_id, extended


def estimate_bits(dlc: int) -> int:
    """Approximate on-wire bits for a classic CAN data frame (with stuffing)."""
    return int((47 + 8 * max(0, min(8, dlc))) * 1.15)


@dataclass(slots=True)
class CanFrame:
    """One classic CAN frame as seen by the UI."""

    can_id: int
    data: bytes = b""
    direction: str = DIR_RX
    extended: bool = False
    remote: bool = False
    error: bool = False
    timestamp: float = field(default_factory=time.time)
    channel: str = ""

    @property
    def dlc(self) -> int:
        return len(self.data)

    @property
    def data_hex(self) -> str:
        return hex_bytes(self.data)

    @property
    def id_text(self) -> str:
        return f"{self.can_id:08X}" if self.extended else f"{self.can_id:03X}"

    @property
    def key(self) -> tuple[int, bool]:
        return (self.can_id, self.extended)

    @property
    def bits(self) -> int:
        return estimate_bits(self.dlc)

    def with_timestamp(self, timestamp: float, direction: str | None = None) -> "CanFrame":
        return CanFrame(
            can_id=self.can_id,
            data=self.data,
            direction=direction or self.direction,
            extended=self.extended,
            remote=self.remote,
            error=self.error,
            timestamp=timestamp,
            channel=self.channel,
        )


# ---------------------------------------------------------------------------
# Bit field helpers (Intel numbering, optional Motorola / MSB-first order)
# ---------------------------------------------------------------------------


def extract_bits(data: bytes, start_bit: int, length: int, byte_order: str = "little") -> int:
    """Extract an unsigned integer from ``data`` starting at ``start_bit``.

    ``little`` uses Intel numbering: bit 0 is the LSB of byte 0, and multi-byte
    fields are read least-significant byte first.  ``big`` (Motorola) treats the
    frame as an MSB-first bit stream: bit 0 is the most significant bit of byte
    0, which matches RoboMaster / DAMIAO frames — including 12-bit fields that
    straddle two bytes.
    """
    if length <= 0:
        return 0
    if byte_order == "big":
        raw = 0
        for index in range(length):
            bit = start_bit + index
            byte_index = bit // 8
            if byte_index >= len(data):
                break
            raw = (raw << 1) | ((data[byte_index] >> (7 - bit % 8)) & 1)
        return raw
    raw = 0
    for index in range(length):
        bit = start_bit + index
        byte_index = bit // 8
        if byte_index >= len(data):
            break
        if (data[byte_index] >> (bit % 8)) & 1:
            raw |= 1 << index
    return raw


def sign_extend(value: int, length: int) -> int:
    if length <= 0:
        return 0
    if value & (1 << (length - 1)):
        value -= 1 << length
    return value


def decode_field(
    data: bytes,
    start_bit: int,
    length: int,
    *,
    signed: bool = False,
    byte_order: str = "little",
) -> int:
    raw = extract_bits(data, start_bit, length, byte_order)
    return sign_extend(raw, length) if signed else raw


def insert_bits(buffer: bytearray, start_bit: int, length: int, value: int, byte_order: str = "little") -> None:
    """Write ``value`` into ``buffer``; ``big`` uses MSB-first bit order."""
    if length <= 0:
        return
    value &= (1 << length) - 1
    if byte_order == "big":
        for index in range(length):
            bit = start_bit + index
            byte_index = bit // 8
            if byte_index >= len(buffer):
                break
            mask = 1 << (7 - bit % 8)
            if (value >> (length - 1 - index)) & 1:
                buffer[byte_index] |= mask
            else:
                buffer[byte_index] &= ~mask & 0xFF
        return
    for index in range(length):
        bit = start_bit + index
        byte_index = bit // 8
        if byte_index >= len(buffer):
            break
        mask = 1 << (bit % 8)
        if (value >> index) & 1:
            buffer[byte_index] |= mask
        else:
            buffer[byte_index] &= ~mask & 0xFF


# ---------------------------------------------------------------------------
# Scaling helpers shared by protocols, custom decoders and the composer
# ---------------------------------------------------------------------------


def clamp(value: float, minimum: float, maximum: float) -> float:
    return max(minimum, min(maximum, value))


def scale_physical(raw: float, scale: float, offset: float) -> float:
    return raw * scale + offset


def unscale_physical(value: float, scale: float, offset: float) -> float:
    if not scale:
        return value
    return (value - offset) / scale


def float_to_uint(value: float, minimum: float, maximum: float, bits: int) -> int:
    """DAMIAO-style linear mapping from a float range onto an unsigned int."""
    span = maximum - minimum
    if span == 0:
        return 0
    normalized = (float(value) - minimum) / span
    normalized = clamp(normalized, 0.0, 1.0)
    return int(normalized * ((1 << bits) - 1))


def uint_to_float(raw: int, minimum: float, maximum: float, bits: int) -> float:
    span = maximum - minimum
    maximum_raw = (1 << bits) - 1
    if maximum_raw == 0:
        return minimum
    return raw / maximum_raw * span + minimum


def format_float(value: float, decimals: int = 3) -> str:
    if value is None or not math.isfinite(float(value)):
        return "—"
    number = float(value)
    if abs(number) >= 1000:
        return f"{number:,.1f}"
    if abs(number) >= 100:
        return f"{number:.2f}"
    if abs(number) >= 1:
        return f"{number:.{decimals}f}".rstrip("0").rstrip(".")
    return f"{number:.{max(3, decimals)}f}".rstrip("0").rstrip(".")
