"""Frame recording and background CSV export."""

from __future__ import annotations

import csv
from datetime import datetime
import threading

from PySide6.QtCore import QObject, Signal

from .can_codec import CanFrame, DIR_REPLAY, DIR_TX
from .protocols import Rig, describe_control_frame


def frame_time_text(frame: CanFrame) -> str:
    return datetime.fromtimestamp(frame.timestamp).strftime("%H:%M:%S.%f")[:-3]


class Recorder(QObject):
    """Bounded in-memory recording with a threaded UTF-8 CSV export."""

    export_finished = Signal(str, int)
    export_failed = Signal(str)
    state_changed = Signal(bool, int)

    def __init__(self, max_frames: int = 200_000) -> None:
        super().__init__()
        self.max_frames = max_frames
        self.frames: list[CanFrame] = []
        self.recording = False
        self.started_at = 0.0

    @property
    def count(self) -> int:
        return len(self.frames)

    def start(self) -> None:
        self.frames = []
        self.recording = True
        self.started_at = datetime.now().timestamp()
        self.state_changed.emit(True, 0)

    def stop(self) -> None:
        self.recording = False
        self.state_changed.emit(False, len(self.frames))

    def clear(self) -> None:
        self.frames = []
        self.state_changed.emit(self.recording, 0)

    def add(self, frames: list[CanFrame]) -> None:
        if not self.recording:
            return
        self.frames.extend(frames)
        overflow = len(self.frames) - self.max_frames
        if overflow > 0:
            del self.frames[:overflow]

    def snapshot(self) -> list[CanFrame]:
        return list(self.frames)

    def export_csv(self, path: str, rig: Rig) -> None:
        frames = self.snapshot()
        document = rig.to_document()
        thread = threading.Thread(
            target=self._write_csv,
            args=(path, frames, document),
            name="csv-export",
            daemon=True,
        )
        thread.start()

    def _write_csv(self, path: str, frames: list[CanFrame], document: dict) -> None:
        try:
            rig = Rig()
            rig.load_document(document)
            with open(path, "w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(
                    ["时间戳", "时刻", "方向", "ID", "类型", "DLC", "设备", "摘要", "数据"]
                )
                for frame in frames:
                    if frame.direction == DIR_TX:
                        title = "发送"
                        summary = describe_control_frame(frame, rig)
                    elif frame.direction == DIR_REPLAY:
                        decoded = rig.decode(frame)
                        title = decoded.title
                        summary = decoded.summary
                    else:
                        decoded = rig.decode(frame)
                        title = decoded.title
                        summary = decoded.summary
                    writer.writerow(
                        [
                            f"{frame.timestamp:.6f}",
                            frame_time_text(frame),
                            frame.direction,
                            f"0x{frame.can_id:X}",
                            "扩展帧" if frame.extended else "标准帧",
                            frame.dlc,
                            title,
                            summary,
                            frame.data_hex,
                        ]
                    )
            self.export_finished.emit(path, len(frames))
        except Exception as exc:  # noqa: BLE001 - surfaced to the user
            self.export_failed.emit(str(exc))
