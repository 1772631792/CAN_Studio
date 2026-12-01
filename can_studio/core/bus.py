"""Bus backends: a hardware-free simulator and optional python-can support."""

from __future__ import annotations

import threading
import time
from typing import Any

from PySide6.QtCore import QObject, Signal

from .can_codec import CanFrame, DIR_RX, DIR_TX


class CanBackend(QObject):
    """Common interface used by the main window."""

    frames_received = Signal(object)  # list[CanFrame]
    connection_changed = Signal(bool, str)
    error_occurred = Signal(str)

    name = "backend"
    display_name = "后端"

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        super().__init__()
        self.config = dict(config or {})
        self._open = False

    @property
    def is_open(self) -> bool:
        return self._open

    def open(self) -> bool:
        raise NotImplementedError

    def close(self) -> None:
        raise NotImplementedError

    def send(self, frame: CanFrame) -> bool:
        raise NotImplementedError

    @staticmethod
    def available_drivers() -> list[str]:
        return ["模拟器"]


class PythonCanBackend(CanBackend):
    """python-can adapter covering PCAN, Kvaser, Vector, SLCAN, SocketCAN ..."""

    name = "python-can"
    display_name = "硬件（python-can）"

    INTERFACE_HINTS = {
        "pcan": "PCAN_USBBUS1",
        "kvaser": "0",
        "vector": "0",
        "slcan": "COM3",
        "socketcan": "can0",
        "ixxat": "0",
        "usb2can": "0",
        "etas": "0",
    }

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        super().__init__(config)
        self._bus = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    @staticmethod
    def available_drivers() -> list[str]:
        try:
            import can  # noqa: F401
        except Exception:
            return []
        return list(PythonCanBackend.INTERFACE_HINTS)

    def open(self) -> bool:
        try:
            import can
        except Exception:
            self.error_occurred.emit(
                "未安装 python-can。请先执行 pip install python-can，或切换到内置模拟器。"
            )
            return False
        interface = str(self.config.get("interface", "pcan"))
        channel = str(self.config.get("channel", "") or self.INTERFACE_HINTS.get(interface, "0"))
        bitrate = int(self.config.get("bitrate", 1_000_000))
        options: dict[str, Any] = {"interface": interface, "channel": channel}
        if interface in ("socketcan",):
            options["bitrate"] = bitrate
        elif interface == "slcan":
            options["bitrate"] = bitrate
        else:
            options["bitrate"] = bitrate
            if self.config.get("sample_point"):
                options["sample_point"] = float(self.config["sample_point"]) / 100.0
        try:
            self._bus = can.Bus(**options)
        except Exception as exc:  # driver missing, wrong channel, permission ...
            self._bus = None
            self.error_occurred.emit(f"打开 {interface}:{channel} 失败：{exc}")
            return False
        self._stop.clear()
        self._thread = threading.Thread(target=self._reader, name="can-reader", daemon=True)
        self._thread.start()
        self._open = True
        self.connection_changed.emit(True, f"{interface} · {channel} · {bitrate // 1000} kbit/s")
        return True

    def _reader(self) -> None:
        import can

        batch: list[CanFrame] = []
        last_flush = time.monotonic()
        while not self._stop.is_set():
            try:
                message = self._bus.recv(timeout=0.02) if self._bus else None
            except Exception as exc:
                self.error_occurred.emit(f"接收失败：{exc}")
                # A dead bus must not stay green in the top bar.
                if self._open:
                    self._open = False
                    self.connection_changed.emit(False, "接收中断")
                break
            if message is not None:
                batch.append(
                    CanFrame(
                        can_id=int(message.arbitration_id),
                        data=bytes(message.data),
                        direction=DIR_RX,
                        extended=bool(message.is_extended_id),
                        remote=bool(getattr(message, "is_remote_frame", False)),
                        error=bool(getattr(message, "is_error_frame", False)),
                        timestamp=float(getattr(message, "timestamp", 0.0) or time.time()),
                        channel=str(getattr(message, "channel", "")),
                    )
                )
            now = time.monotonic()
            if batch and (len(batch) >= 64 or now - last_flush >= 0.02):
                self.frames_received.emit(batch)
                batch = []
                last_flush = now
        if self._stop.is_set():
            self._open = False
            self.connection_changed.emit(False, "已断开")

    def close(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=0.5)
        self._thread = None
        if self._bus is not None:
            try:
                self._bus.shutdown()
            except Exception:
                pass
        self._bus = None
        if self._open:
            self._open = False
            self.connection_changed.emit(False, "已断开")

    def send(self, frame: CanFrame) -> bool:
        if self._bus is None:
            return False
        try:
            import can

            message = can.Message(
                arbitration_id=frame.can_id,
                data=frame.data,
                is_extended_id=frame.extended,
                is_remote_frame=frame.remote,
            )
            self._bus.send(message)
            return True
        except Exception as exc:
            self.error_occurred.emit(f"发送失败：{exc}")
            return False


def create_backend(kind: str, config: dict[str, Any] | None = None) -> CanBackend:
    if kind == "python-can":
        return PythonCanBackend(config)
    if kind == "slcan":
        from .slcan import SlcanBackend

        return SlcanBackend(config)
    from .simulation import DemoBackend

    return DemoBackend(config)
