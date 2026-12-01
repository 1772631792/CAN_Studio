"""Per-motor control mode and PID tuning dialog."""

from __future__ import annotations

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from ..core.control import MODE_LABELS, PidGains
from ..core.protocols import Device


class GainBox(QDoubleSpinBox):
    """Gain field without arrows; double-click selects the whole number."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        edit = self.lineEdit()
        if edit is not None:
            edit.installEventFilter(self)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is self.lineEdit() and event.type() == QEvent.Type.MouseButtonDblClick:
            self.lineEdit().selectAll()
            return True
        return super().eventFilter(obj, event)


class PidDialog(QDialog):
    """Edit the control mode plus the speed and position loops of one motor."""

    def __init__(self, device: Device, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"控制参数 · {device.name}")
        self.setModal(True)
        self.setMinimumWidth(470)
        self.device = device

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 12)
        root.setSpacing(10)

        head = QLabel(f"{device.name} · {device.info.get('name', device.model)}", objectName="sectionTitle")
        root.addWidget(head)
        hint = QLabel(
            "速度环输出电流（圆括号内为电压），位置环输出转速；"
            "积分项按输出限幅自动抗饱和。",
            objectName="muted",
        )
        hint.setWordWrap(True)
        root.addWidget(hint)

        form = QFormLayout()
        form.setSpacing(6)
        self.mode_combo = QComboBox()
        for mode in device.control_modes:
            self.mode_combo.addItem(MODE_LABELS.get(mode, mode), mode)
        index = self.mode_combo.findData(device.control_mode)
        self.mode_combo.setCurrentIndex(index if index >= 0 else 0)
        self.mode_combo.setEnabled(len(device.control_modes) > 1)
        form.addRow("控制模式", self.mode_combo)
        root.addLayout(form)

        speed_card, self.speed_boxes = self._gain_card(root, "速度环", device.speed_pid)
        position_card, self.position_boxes = self._gain_card(root, "位置环", device.position_pid)

        unit = "mV" if device.family == "dji_voltage" else "A"
        speed_note = QLabel(
            f"速度环：误差单位 rpm，输出 {unit}；Kp 建议从 "
            f"{device.speed_pid.kp:.3g} 起调。",
            objectName="hint",
        )
        position_note = QLabel(
            f"位置环：误差单位 °，输出转速 rpm；Kp 建议从 {device.position_pid.kp:.3g} 起调。",
            objectName="hint",
        )
        for label in (speed_note, position_note):
            label.setWordWrap(True)
            root.addWidget(label)

        if device.is_dm:
            dm_note = QLabel(
                "达妙电机由驱动内部完成位置闭环，这里的目标角与 MIT 帧的 Kp / Kd 直接生效。",
                objectName="hint",
            )
            dm_note.setWordWrap(True)
            root.addWidget(dm_note)
            speed_card.setVisible(False)
            position_card.setVisible(False)
            speed_note.setVisible(False)
            position_note.setVisible(False)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("应用")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _gain_card(
        self, root: QVBoxLayout, title: str, gains: PidGains
    ) -> tuple[QFrame, list[GainBox]]:
        card = QFrame(objectName="composerCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(12, 9, 12, 9)
        layout.setSpacing(6)
        layout.addWidget(QLabel(title, objectName="muted"))
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(4)
        boxes: list[GainBox] = []
        for column, (name, value) in enumerate(
            (("Kp", gains.kp), ("Ki", gains.ki), ("Kd", gains.kd))
        ):
            grid.addWidget(QLabel(name, objectName="hint"), 0, column)
            box = GainBox()
            box.setDecimals(6)
            box.setRange(-1_000_000.0, 1_000_000.0)
            box.setSingleStep(0.001)
            box.setValue(float(value))
            box.setKeyboardTracking(False)
            box.setFixedWidth(132)
            box.setToolTip("双击全选后直接输入数值")
            grid.addWidget(box, 1, column)
            boxes.append(box)
        layout.addLayout(grid)
        root.addWidget(card)
        return card, boxes

    def values(self) -> tuple[str, PidGains, PidGains]:
        mode = str(self.mode_combo.currentData() or "current")
        speed = PidGains(*(box.value() for box in self.speed_boxes))
        position = PidGains(*(box.value() for box in self.position_boxes))
        return mode, speed, position


def run_pid_dialog(device: Device, parent: QWidget | None = None) -> bool:
    dialog = PidDialog(device, parent)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return False
    mode, speed, position = dialog.values()
    device.set_control_mode(mode)
    device.speed_pid = speed
    device.position_pid = position
    return True
