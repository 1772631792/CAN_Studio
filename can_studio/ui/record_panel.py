"""Recording and replay controls."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


class RecordPanel(QWidget):
    record_toggled = Signal(bool)
    export_requested = Signal()
    clear_requested = Signal()
    replay_requested = Signal(float)
    replay_stop_requested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._replaying = False
        self.setMinimumWidth(300)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(10)
        root.addWidget(QLabel("录制与回放", objectName="sectionTitle"))
        hint = QLabel("把现场总线流量留档，导出为 CSV 或按原始节奏回放", objectName="muted")
        hint.setWordWrap(True)
        root.addWidget(hint)

        status_card = QFrame(objectName="pollStatusCard")
        status_grid = QGridLayout(status_card)
        status_grid.setContentsMargins(12, 10, 12, 10)
        status_grid.setHorizontalSpacing(10)
        status_grid.setVerticalSpacing(6)
        self.status_value = QLabel("待机", objectName="pollValue")
        self.count_value = QLabel("0", objectName="pollValue")
        self.duration_value = QLabel("00:00", objectName="pollValue")
        status_grid.addWidget(QLabel("状态", objectName="muted"), 0, 0)
        status_grid.addWidget(self.status_value, 0, 1)
        status_grid.addWidget(QLabel("帧数", objectName="muted"), 0, 2)
        status_grid.addWidget(self.count_value, 0, 3)
        status_grid.addWidget(QLabel("时长", objectName="muted"), 1, 0)
        status_grid.addWidget(self.duration_value, 1, 1)
        status_grid.addWidget(QLabel("容量", objectName="muted"), 1, 2)
        status_grid.addWidget(QLabel("20 万帧", objectName="pollValue"), 1, 3)
        root.addWidget(status_card)

        self.record_button = QPushButton("开始录制", objectName="primary")
        self.record_button.setCheckable(True)
        self.record_button.toggled.connect(self._record_toggled)
        root.addWidget(self.record_button)

        action_row = QHBoxLayout()
        self.export_button = QPushButton("导出 CSV")
        self.export_button.clicked.connect(self.export_requested)
        action_row.addWidget(self.export_button)
        self.clear_button = QPushButton("清空记录", objectName="danger")
        self.clear_button.clicked.connect(self.clear_requested)
        action_row.addWidget(self.clear_button)
        root.addLayout(action_row)

        root.addWidget(QLabel("离线回放", objectName="sectionTitle"))
        speed_row = QHBoxLayout()
        speed_row.addWidget(QLabel("速度", objectName="muted"))
        self.speed_combo = QComboBox()
        for text, value in (("0.5×", 0.5), ("1×", 1.0), ("2×", 2.0), ("4×", 4.0)):
            self.speed_combo.addItem(text, value)
        self.speed_combo.setCurrentIndex(1)
        speed_row.addWidget(self.speed_combo)
        speed_row.addStretch()
        root.addLayout(speed_row)
        self.replay_button = QPushButton("开始回放")
        self.replay_button.clicked.connect(self._toggle_replay)
        root.addWidget(self.replay_button)
        replay_hint = QLabel(
            "回放帧以「回放」方向注入帧列表与波形，不会写入真实总线；开始回放会先断开实时总线。",
            objectName="hint",
        )
        replay_hint.setWordWrap(True)
        root.addWidget(replay_hint)
        record_hint = QLabel(
            "录制保存接收与发送帧，不保存界面状态。CSV 使用 UTF-8 BOM，可直接用 Excel 打开。",
            objectName="hint",
        )
        record_hint.setWordWrap(True)
        root.addWidget(record_hint)
        root.addStretch()

    def _record_toggled(self, checked: bool) -> None:
        self.record_button.setText("停止录制" if checked else "开始录制")
        self.record_toggled.emit(checked)

    def set_status(
        self,
        recording: bool,
        count: int,
        duration_text: str,
        replaying: bool,
    ) -> None:
        self.status_value.setText("录制中" if recording else "回放中" if replaying else "待机")
        self.count_value.setText(f"{count:,}")
        self.duration_value.setText(duration_text)
        self._replaying = replaying
        self.replay_button.setText("停止回放" if replaying else "开始回放")
        if self.record_button.isChecked() != recording:
            self.record_button.blockSignals(True)
            self.record_button.setChecked(recording)
            self.record_button.setText("停止录制" if recording else "开始录制")
            self.record_button.blockSignals(False)
        has_frames = count > 0
        self.export_button.setEnabled(has_frames and not recording)
        self.clear_button.setEnabled(has_frames and not recording and not replaying)

    def _toggle_replay(self) -> None:
        if self._replaying:
            self.replay_stop_requested.emit()
        else:
            self.replay_requested.emit(float(self.speed_combo.currentData()))
