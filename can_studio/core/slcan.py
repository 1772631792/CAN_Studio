"""SLCAN serial backend for USB-CAN adapters that enumerate as a COM port.

The protocol is the de-facto text protocol used by canable/cantact, ZLG-style
SLCAN firmware and many open-source USB-CAN dongles.  It needs only
``QtSerialPort`` (bundled with PySide6), so real hardware works without
installing python-can.
"""

from __future__ import annotations

import re
import time
from typing import Any

from PySide6.QtCore import QEventLoop, QIODevice, QTimer
from PySide6.QtSerialPort import QSerialPort, QSerialPortInfo

from .bus import CanBackend
from .can_codec import CanFrame, DIR_RX

# SLCAN "S" command codes, shared by python-can, canable and cantact.
BITRATE_CODES: dict[int, str] = {
    10_000: "0",
    20_000: "1",
    50_000: "2",
    100_000: "3",
    125_000: "4",
    250_000: "5",
    500_000: "6",
    750_000: "7",
    1_000_000: "8",
}

SERIAL_BAUDS: tuple[int, ...] = (115_200, 921_600, 230_400, 57_600, 9_600)

_FRAME_LINE = re.compile(r"^([tTrR])([0-9a-fA-F]+)$")


def available_ports() -> list[dict[str, str]]:
    """List serial ports as ``name`` / ``description`` / ``detail`` records."""
    ports: list[dict[str, str]] = []
    for info in QSerialPortInfo.availablePorts():
        name = info.portName()
        if not name:
            continue
        description = (info.description() or "").strip()
        manufacturer = (info.manufacturer() or "").strip()
        serial = (info.serialNumber() or "").strip()
        detail = " · ".join(part for part in (description, manufacturer, serial) if part)
        if info.hasVendorIdentifier() and info.hasProductIdentifier():
            vid_pid = f"VID {info.vendorIdentifier():04X}:{info.productIdentifier():04X}"
            detail = f"{detail} · {vid_pid}" if detail else vid_pid
        ports.append(
            {
                "name": name,
                "description": description or manufacturer or "串口设备",
                "detail": detail or name,
            }
        )
    return sorted(ports, key=lambda item: _port_sort_key(item["name"]))


def _port_sort_key(name: str) -> tuple[int, int, str]:
    digits = re.search(r"(\d+)$", name)
    number = int(digits.group(1)) if digits else 0
    if name.upper().startswith("COM"):
        return (0, number, name)
    if digits:
        return (1, number, name)
    return (2, 0, name)


def parse_slcan_line(line: str) -> CanFrame | None:
    """Decode one SLCAN receive line (``t123 8 ...`` style, without CR)."""
    match = _FRAME_LINE.fullmatch(line.strip())
    if match is None:
        return None
    command, payload = match.group(1), match.group(2)
    extended = command.isupper()
    remote = command.lower() == "r"
    id_length = 8 if extended else 3
    if len(payload) < id_length:
        return None
    try:
        can_id = int(payload[:id_length], 16)
        if len(payload) == id_length and remote:
            dlc = 0
        else:
            dlc = int(payload[id_length], 16)
        data_hex = payload[id_length + 1 : id_length + 1 + 2 * dlc]
        if len(data_hex) != 2 * dlc or dlc > 8:
            return None
        data = bytes.fromhex(data_hex) if not remote else b""
    except (ValueError, IndexError):
        return None
    if extended and can_id > 0x1FFFFFFF:
        return None
    if not extended and can_id > 0x7FF:
        return None
    return CanFrame(can_id=can_id, data=data, direction=DIR_RX, extended=extended, remote=remote)


def format_slcan_frame(frame: CanFrame) -> bytes:
    """Encode a frame as an SLCAN transmit command including its trailing CR."""
    if frame.extended:
        if not 0 <= frame.can_id <= 0x1FFFFFFF:
            raise ValueError("扩展帧 ID 超出范围")
        prefix = "T" + f"{frame.can_id:08X}"
    else:
        if not 0 <= frame.can_id <= 0x7FF:
            raise ValueError("标准帧 ID 超出范围")
        prefix = "t" + f"{frame.can_id:03X}"
    prefix = ("R" if frame.extended else "r") + prefix[1:] if frame.remote else prefix
    dlc = min(len(frame.data), 8)
    payload = "" if frame.remote else frame.data[:dlc].hex().upper()
    return f"{prefix}{dlc:X}{payload}\r".encode("ascii")


class SlcanBackend(CanBackend):
    """Talk to a COM-port USB-CAN dongle using the SLCAN text protocol."""

    name = "slcan"
    display_name = "串口 USB-CAN（SLCAN）"

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        super().__init__(config)
        self._serial: QSerialPort | None = None
        self._buffer = b""
        self._rejected = False
        self._quiet = False
        self._drain_timer = QTimer(self)
        self._drain_timer.setSingleShot(True)
        self._drain_timer.setInterval(0)
        self._drain_timer.timeout.connect(self._on_ready_read)

    def open(self) -> bool:
        port = str(self.config.get("port", "") or "").strip()
        if not port:
            self.error_occurred.emit("请先在顶部选择 COM 口，再连接总线")
            return False
        bitrate = int(self.config.get("bitrate", 1_000_000))
        code = BITRATE_CODES.get(bitrate)
        if code is None:
            self.error_occurred.emit(f"该适配器不支持 {bitrate // 1000} kbit/s 的 SLCAN 位速率")
            return False

        baud = int(self.config.get("serial_baud", 115_200))
        serial = QSerialPort(port, self)
        serial.setBaudRate(baud)
        serial.setDataBits(QSerialPort.DataBits.D8)
        serial.setParity(QSerialPort.Parity.NoParity)
        serial.setStopBits(QSerialPort.StopBits.One)
        serial.setFlowControl(QSerialPort.FlowControl.NoFlowControl)
        if not serial.open(QIODevice.OpenModeFlag.ReadWrite):
            self.error_occurred.emit(f"无法打开 {port}：{serial.errorString()}")
            return False
        serial.readyRead.connect(self._on_ready_read)
        self._serial = serial
        self._buffer = b""

        # Same bring-up sequence as the common open-source SLCAN tools:
        # flush, close, set CAN bitrate, then open normal / listen-only mode.
        # Some firmware rejects "C" when already closed; that is not fatal.
        self._quiet = True
        self._rejected = False
        self._write(b"")
        self._write(b"C")
        self._wait(80)
        self._quiet = False
        self._rejected = False
        self._write(("S" + code).encode("ascii"))
        self._write(b"L" if self.config.get("listen_only") else b"O")
        self._wait(120)
        if self._rejected:
            self.error_occurred.emit(f"{port} 拒绝了解码器配置命令，请确认它是 SLCAN 适配器")
            self.close()
            return False

        self._open = True
        mode = "只听" if self.config.get("listen_only") else "正常"
        self.connection_changed.emit(True, f"{port} · {bitrate // 1000} kbit/s · {mode}")
        return True

    def _write(self, command: bytes) -> None:
        if self._serial is not None and self._serial.isOpen():
            self._serial.write(command + b"\r")
            self._serial.flush()

    @staticmethod
    def _wait(milliseconds: int) -> None:
        """Let queued serial bytes arrive without blocking the GUI forever."""
        loop = QEventLoop()
        timer = QTimer(loop)
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        timer.start(milliseconds)
        loop.exec()
        timer.stop()

    def _on_ready_read(self) -> None:
        serial = self._serial
        if serial is None:
            return
        self._buffer += bytes(serial.readAll())
        if len(self._buffer) > 8192:
            self._buffer = self._buffer[-4096:]
        batch: list[CanFrame] = []
        while self._buffer and len(batch) < 128:
            cr = self._buffer.find(b"\r")
            bel = self._buffer.find(b"\x07")
            if cr < 0 and bel < 0:
                break
            if 0 <= bel < cr or cr < 0:
                line = self._buffer[:bel]
                self._buffer = self._buffer[bel + 1 :]
                self._rejected = True
                if line.strip() and not self._quiet:
                    self.error_occurred.emit(
                        f"适配器拒绝命令：{line.decode('ascii', errors='replace').strip()}"
                    )
                continue
            line = self._buffer[:cr]
            self._buffer = self._buffer[cr + 1 :]
            if not line.strip():
                continue
            frame = parse_slcan_line(line.decode("ascii", errors="ignore"))
            if frame is not None:
                frame.timestamp = time.time()
                frame.channel = str(self.config.get("port", ""))
                batch.append(frame)
        if batch:
            self.frames_received.emit(batch)
        # Bound the work done in one GUI event; drain the rest immediately
        # after, so a burst at 1 Mbit/s cannot freeze the whole window.
        if b"\r" in self._buffer or b"\x07" in self._buffer:
            self._drain_timer.start()

    def close(self) -> None:
        serial = self._serial
        self._serial = None
        self._quiet = True
        self._drain_timer.stop()
        if serial is not None:
            if serial.isOpen():
                self._write(b"C")
                self._wait(60)
                serial.close()
            serial.deleteLater()
        if self._open:
            self._open = False
            self.connection_changed.emit(False, "已断开")

    def send(self, frame: CanFrame) -> bool:
        if self._serial is None or not self._serial.isOpen():
            return False
        try:
            command = format_slcan_frame(frame)
        except ValueError as exc:
            self.error_occurred.emit(str(exc))
            return False
        self._serial.write(command)
        self._serial.flush()
        return True
