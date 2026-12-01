"""Frame composer: DJI group frames, DAMIAO MIT frames and raw frames."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..core.can_codec import CanFrame, hex_bytes, parse_hex_bytes, parse_id_text
from ..core.protocols import (
    DM_CLEAR_ERROR,
    DM_DISABLE,
    DM_ENABLE,
    DM_SET_ZERO,
    Rig,
    dm_special_frame,
    encode_dm_mit,
)


class ComposerPanel(QWidget):
    """Builds byte-perfect frames from business-level fields."""

    send_requested = Signal(object)
    periodic_changed = Signal(bool)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._rig: Rig | None = None
        self._slot_labels: list[QLabel] = []
        self._gauge_labels: list[QLabel] = []
        self.setMinimumWidth(300)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 6, 14, 16)
        root.setSpacing(9)
        hint = QLabel("填业务值，自动完成位打包、字节序与单位换算", objectName="muted")
        hint.setWordWrap(True)
        root.addWidget(hint)

        self.mode_combo = QComboBox()
        self.mode_combo.addItem("RoboMaster 电流组帧", "dji")
        self.mode_combo.addItem("GM6020 电压组帧", "gm6020")
        self.mode_combo.addItem("达妙 MIT 控制帧", "dm")
        self.mode_combo.addItem("原始数据帧", "raw")
        self.mode_combo.currentIndexChanged.connect(self._mode_changed)
        root.addWidget(self.mode_combo)

        self.pages = QStackedWidget()
        self.pages.addWidget(self._build_dji_page())
        self.pages.addWidget(self._build_gm6020_page())
        self.pages.addWidget(self._build_dm_page())
        self.pages.addWidget(self._build_raw_page())
        root.addWidget(self.pages)

        preview = QFrame(objectName="composerCard")
        preview_layout = QVBoxLayout(preview)
        preview_layout.setContentsMargins(12, 9, 12, 9)
        preview_layout.setSpacing(5)
        head = QHBoxLayout()
        head.addWidget(QLabel("帧预览", objectName="muted"))
        head.addStretch()
        self.preview_id = QLabel("—")
        self.preview_id.setObjectName("mono")
        head.addWidget(self.preview_id)
        self.preview_dlc = QLabel("")
        self.preview_dlc.setObjectName("muted")
        head.addWidget(self.preview_dlc)
        preview_layout.addLayout(head)
        self.preview_hex = QLabel("—")
        self.preview_hex.setObjectName("monoBig")
        self.preview_hex.setWordWrap(True)
        self.preview_hex.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        preview_layout.addWidget(self.preview_hex)
        self.preview_hint = QLabel("参数变化会实时重算字节", objectName="hint")
        self.preview_hint.setWordWrap(True)
        preview_layout.addWidget(self.preview_hint)
        root.addWidget(preview)

        send_row = QHBoxLayout()
        self.send_button = QPushButton("发送一次", objectName="primary")
        self.send_button.setMinimumHeight(38)
        self.send_button.clicked.connect(self._send_once)
        send_row.addWidget(self.send_button, 1)
        self.periodic_check = QCheckBox("周期")
        self.periodic_check.toggled.connect(self._toggle_periodic)
        send_row.addWidget(self.periodic_check)
        self.interval_spin = QSpinBox()
        self.interval_spin.setRange(5, 5000)
        self.interval_spin.setValue(20)
        self.interval_spin.setSuffix(" ms")
        self.interval_spin.setMinimumWidth(88)
        self.interval_spin.valueChanged.connect(self._update_periodic_interval)
        send_row.addWidget(self.interval_spin)
        root.addLayout(send_row)
        periodic_hint = QLabel(
            "周期发送会占用总线，仪表盘控制会自动停止，避免两个发送源冲突",
            objectName="hint",
        )
        periodic_hint.setWordWrap(True)
        root.addWidget(periodic_hint)
        root.addStretch()

        self._timer = QTimer(self)
        self._timer.timeout.connect(lambda: self._send_once(silent=True))

        self._all_editors = [
            widget
            for widget in self.findChildren(QAbstractSpinBox)
            if widget not in (self.interval_spin,)
        ]
        for editor in self._all_editors:
            editor.valueChanged.connect(self._refresh_preview)
        for line_edit in self.findChildren(QLineEdit):
            line_edit.textChanged.connect(self._refresh_preview)
        for checkbox in self.findChildren(QCheckBox):
            if checkbox is not self.periodic_check:
                checkbox.toggled.connect(self._refresh_preview)
        for combo in self.findChildren(QComboBox):
            if combo is not self.mode_combo:
                combo.currentIndexChanged.connect(self._refresh_preview)

        self._refresh_preview()

    # -- pages -------------------------------------------------------------
    def _build_dji_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        form = QFormLayout()
        form.setSpacing(6)
        self.dji_group = QComboBox()
        self.dji_group.addItem("ID 1-4 → 0x200", 0x200)
        self.dji_group.addItem("ID 5-8 → 0x1FF", 0x1FF)
        form.addRow("控制组", self.dji_group)
        self.dji_scale = QComboBox()
        self.dji_scale.addItem("C620 · ±20 A", 20.0)
        self.dji_scale.addItem("C610 · ±10 A", 10.0)
        form.addRow("电流量程", self.dji_scale)
        layout.addLayout(form)
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        for index in range(4):
            label = QLabel(f"ID {index + 1}")
            label.setObjectName("muted")
            spin = QDoubleSpinBox()
            spin.setRange(-20.0, 20.0)
            spin.setDecimals(3)
            spin.setSingleStep(0.5)
            spin.setSuffix(" A")
            spin.setKeyboardTracking(False)
            grid.addWidget(label, index, 0)
            grid.addWidget(spin, index, 1)
            self._slot_labels.append(label)
            self._gauge_labels.append(spin)
        layout.addLayout(grid)
        dji_hint = QLabel("每个槽位对应 2 字节有符号电流，未填写的槽位发送 0", objectName="hint")
        dji_hint.setWordWrap(True)
        layout.addWidget(dji_hint)
        return page

    def _build_gm6020_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        form = QFormLayout()
        self.gm_group = QComboBox()
        self.gm_group.addItem("ID 1-4 → 0x1FF", 0x1FF)
        self.gm_group.addItem("ID 5-7 → 0x2FF", 0x2FF)
        form.addRow("控制组", self.gm_group)
        layout.addLayout(form)
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        self._gm_spins: list[QDoubleSpinBox] = []
        for index in range(4):
            label = QLabel(f"ID {index + 1}")
            label.setObjectName("muted")
            spin = QDoubleSpinBox()
            spin.setRange(-30000.0, 30000.0)
            spin.setDecimals(0)
            spin.setSingleStep(1000.0)
            spin.setSuffix(" mV")
            spin.setKeyboardTracking(False)
            grid.addWidget(label, index, 0)
            grid.addWidget(spin, index, 1)
            self._gm_spins.append(spin)
        layout.addLayout(grid)
        layout.addWidget(
            QLabel("GM6020 电压控制范围 ±30000 mV", objectName="hint")
        )
        return page

    def _build_dm_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        form = QFormLayout()
        form.setSpacing(6)
        self.dm_id = QLineEdit("10")
        self.dm_id.setPlaceholderText("十六进制，如 10")
        form.addRow("CAN ID", self.dm_id)
        self.dm_position = QDoubleSpinBox()
        self.dm_position.setRange(-12.5, 12.5)
        self.dm_position.setDecimals(3)
        self.dm_position.setSingleStep(0.1)
        self.dm_position.setSuffix(" rad")
        form.addRow("位置", self.dm_position)
        self.dm_velocity = QDoubleSpinBox()
        self.dm_velocity.setRange(-30.0, 30.0)
        self.dm_velocity.setDecimals(2)
        self.dm_velocity.setSuffix(" rad/s")
        form.addRow("速度", self.dm_velocity)
        self.dm_kp = QDoubleSpinBox()
        self.dm_kp.setRange(0.0, 500.0)
        self.dm_kp.setDecimals(1)
        self.dm_kp.setValue(20.0)
        form.addRow("Kp", self.dm_kp)
        self.dm_kd = QDoubleSpinBox()
        self.dm_kd.setRange(0.0, 5.0)
        self.dm_kd.setDecimals(2)
        self.dm_kd.setValue(1.0)
        form.addRow("Kd", self.dm_kd)
        self.dm_torque = QDoubleSpinBox()
        self.dm_torque.setRange(-10.0, 10.0)
        self.dm_torque.setDecimals(2)
        self.dm_torque.setSuffix(" Nm")
        form.addRow("前馈力矩", self.dm_torque)
        layout.addLayout(form)
        special = QHBoxLayout()
        self.dm_special_buttons: list[QPushButton] = []
        for text, command, tip in (
            ("使能", DM_ENABLE, "发送 FF FF FF FF FF FF FF FC"),
            ("失能", DM_DISABLE, "发送 FF FF FF FF FF FF FF FD"),
            ("置零", DM_SET_ZERO, "把当前位置设为零点"),
            ("清错", DM_CLEAR_ERROR, "清除驱动错误状态"),
        ):
            button = QPushButton(text)
            button.setToolTip(tip)
            button.clicked.connect(lambda _checked=False, cmd=command: self._send_special(cmd))
            special.addWidget(button)
            self.dm_special_buttons.append(button)
        layout.addLayout(special)
        dm_hint = QLabel(
            "MIT 帧按 16 + 12×4 位打包；位置/速度/力矩量程取 DM4310 默认值",
            objectName="hint",
        )
        dm_hint.setWordWrap(True)
        layout.addWidget(dm_hint)
        return page

    def _build_raw_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        form = QFormLayout()
        form.setSpacing(6)
        self.raw_id = QLineEdit("201")
        self.raw_id.setPlaceholderText("十六进制 ID")
        form.addRow("CAN ID", self.raw_id)
        self.raw_extended = QCheckBox("扩展帧（29 位 ID）")
        form.addRow("帧类型", self.raw_extended)
        self.raw_data = QLineEdit("00 00 00 00 00 00 00 00")
        self.raw_data.setPlaceholderText("如 01 02 03 04")
        form.addRow("数据", self.raw_data)
        layout.addLayout(form)
        raw_hint = QLabel("支持 01 02 0A、01020A、0x01,0x02 等写法，最多 8 字节", objectName="hint")
        raw_hint.setWordWrap(True)
        layout.addWidget(raw_hint)
        return page

    # -- rig binding -------------------------------------------------------
    def set_rig(self, rig: Rig) -> None:
        self._rig = rig
        self._refresh_slot_labels()

    def _refresh_slot_labels(self, *_args) -> None:
        if self._rig is None:
            return
        base = 0 if self.dji_group.currentIndex() == 0 else 4
        for slot, label in enumerate(self._slot_labels):
            motor_id = base + slot + 1
            device = next(
                (
                    item
                    for item in self._rig.devices
                    if item.family != "dm_mit" and item.can_id == motor_id
                ),
                None,
            )
            label.setText(f"ID {motor_id}" + (f" · {device.name}" if device else ""))

    def set_activity_locked(self, locked: bool) -> None:
        if locked and self.periodic_check.isChecked():
            self.periodic_check.setChecked(False)

    # -- preview / send ----------------------------------------------------
    def _mode_changed(self, _index: int) -> None:
        if self.periodic_check.isChecked():
            self.periodic_check.setChecked(False)
        self.pages.setCurrentIndex(self.mode_combo.currentIndex())
        self._refresh_preview()

    def _current_frame(self) -> CanFrame | None:
        mode = self.mode_combo.currentData()
        if mode == "dji":
            group = self.dji_group.currentIndex()
            maximum = float(self.dji_scale.currentData())
            can_id = 0x200 if group == 0 else 0x1FF
            payload = bytearray(8)
            for slot, spin in enumerate(self._gauge_labels):
                raw = int(round(spin.value() / maximum * 16384))
                raw = max(-16384, min(16384, raw))
                payload[slot * 2 : slot * 2 + 2] = raw.to_bytes(2, "big", signed=True)
            return CanFrame(can_id=can_id, data=bytes(payload), direction="TX")
        if mode == "gm6020":
            can_id = 0x1FF if self.gm_group.currentIndex() == 0 else 0x2FF
            payload = bytearray(8)
            for slot, spin in enumerate(self._gm_spins):
                raw = int(max(-30000.0, min(30000.0, spin.value())))
                payload[slot * 2 : slot * 2 + 2] = raw.to_bytes(2, "big", signed=True)
            return CanFrame(can_id=can_id, data=bytes(payload), direction="TX")
        if mode == "dm":
            can_id, _extended = parse_id_text(self.dm_id.text())
            return encode_dm_mit(
                can_id,
                self.dm_position.value(),
                self.dm_velocity.value(),
                self.dm_kp.value(),
                self.dm_kd.value(),
                self.dm_torque.value(),
            )
        can_id, extended = parse_id_text(self.raw_id.text())
        if extended != self.raw_extended.isChecked():
            extended = self.raw_extended.isChecked()
        data = parse_hex_bytes(self.raw_data.text())
        return CanFrame(can_id=can_id, data=data, direction="TX", extended=extended)

    def _refresh_preview(self, *_args) -> None:
        try:
            frame = self._current_frame()
        except ValueError as exc:
            self.preview_id.setText("—")
            self.preview_dlc.setText("")
            self.preview_hex.setText("—")
            self.preview_hint.setText(str(exc))
            self.preview_hint.setStyleSheet("color:#e35a68")
            return
        if frame is None:
            return
        self.preview_hint.setStyleSheet("")
        self.preview_hint.setText("参数变化会实时重算字节")
        self.preview_id.setText(f"0x{frame.can_id:03X}" + (" · 扩展帧" if frame.extended else ""))
        self.preview_dlc.setText(f"DLC {frame.dlc}")
        self.preview_hex.setText(hex_bytes(frame.data) or "（空帧）")

    def _send_once(self, silent: bool = False) -> None:
        try:
            frame = self._current_frame()
        except ValueError as exc:
            if not silent:
                self.preview_hint.setText(str(exc))
                self.preview_hint.setStyleSheet("color:#e35a68")
            self.periodic_check.setChecked(False)
            return
        if frame is None:
            return
        self.send_requested.emit(frame)

    def _send_special(self, command: int) -> None:
        try:
            can_id, _extended = parse_id_text(self.dm_id.text())
        except ValueError:
            return
        self.send_requested.emit(dm_special_frame(can_id, command))

    def _toggle_periodic(self, checked: bool) -> None:
        if checked:
            try:
                self._current_frame()
            except ValueError:
                self.periodic_check.setChecked(False)
                return
            self._timer.setInterval(self.interval_spin.value())
            self._timer.start()
            self.send_button.setEnabled(False)
        else:
            self._timer.stop()
            self.send_button.setEnabled(True)
        self.periodic_changed.emit(checked)

    def _update_periodic_interval(self, value: int) -> None:
        if self._timer.isActive():
            self._timer.setInterval(value)

    def stop_periodic(self) -> None:
        if self.periodic_check.isChecked():
            self.periodic_check.setChecked(False)

    @property
    def periodic_active(self) -> bool:
        return self._timer.isActive()
