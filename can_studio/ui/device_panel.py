"""Device library and quick control panel."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..core.control import MODE_LABELS
from ..core.protocols import (
    DM_CLEAR_ERROR,
    DM_DISABLE,
    DM_ENABLE,
    DM_SET_ZERO,
    Device,
    Rig,
    model_info,
)
from .widgets import GlassMenu


class DevicePanel(QWidget):
    add_requested = Signal()
    remove_requested = Signal(str)
    dashboard_requested = Signal(str)
    control_toggled = Signal(bool)
    emergency_requested = Signal()
    zero_requested = Signal()
    special_requested = Signal(int, int)
    period_changed = Signal(int)
    selection_changed = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._rig: Rig | None = None
        self._states: dict[str, dict] = {}
        self._targets: dict[str, float] = {}
        self._online: set[str] = set()
        self._dash_ids: set[tuple[int, bool]] = set()
        self.setMinimumWidth(300)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(10)
        root.addWidget(QLabel("设备库", objectName="sectionTitle"))
        hint = QLabel(
            "设备库来自「解析」：选中一台电机，点「添加设备」放到左侧仪表盘",
            objectName="muted",
        )
        hint.setWordWrap(True)
        root.addWidget(hint)

        self.device_list = QListWidget()
        self.device_list.setMinimumHeight(120)
        self.device_list.setMaximumHeight(210)
        self.device_list.currentItemChanged.connect(self._selection_changed)
        self.device_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.device_list.customContextMenuRequested.connect(self._show_device_menu)
        root.addWidget(self.device_list)

        buttons = QHBoxLayout()
        self.add_button = QPushButton("添加设备")
        self.add_button.setToolTip("把设备库选中的电机放到左侧仪表盘")
        self.add_button.clicked.connect(self.add_requested)
        buttons.addWidget(self.add_button)
        self.remove_button = QPushButton("删除", objectName="danger")
        self.remove_button.clicked.connect(self._remove_selected)
        buttons.addWidget(self.remove_button)
        root.addLayout(buttons)

        self.empty_box = QFrame(objectName="composerCard")
        empty_layout = QVBoxLayout(self.empty_box)
        empty_layout.setContentsMargins(12, 10, 12, 10)
        empty_layout.setSpacing(5)
        empty_layout.addWidget(QLabel("设备跟着数据走", objectName="muted"))
        for text in (
            "先在「实时帧流」收到帧，再到「解析」选中 ID、指定型号或位域。",
            "常见型号：M3508·C620、M2006·C610、GM6020、DM4310。",
            "没有硬件时点右上角「模拟模式」即可试跑。",
        ):
            label = QLabel(text, objectName="hint")
            label.setWordWrap(True)
            empty_layout.addWidget(label)
        root.addWidget(self.empty_box)

        info_card = QFrame(objectName="pollStatusCard")
        self.detail_card = info_card
        info = QGridLayout(info_card)
        info.setContentsMargins(12, 9, 12, 9)
        info.setHorizontalSpacing(14)
        info.setVerticalSpacing(5)
        info.setColumnStretch(0, 1)
        info.setColumnStretch(1, 1)
        self.info_values: dict[str, QLabel] = {}
        rows = (
            ("型号", "model"),
            ("模式", "mode"),
            ("控制 ID", "control"),
            ("反馈 ID", "feedback"),
            ("目标", "target"),
            ("状态", "state"),
            ("最近反馈", "last"),
        )
        for index, (title, key) in enumerate(rows):
            pair = QWidget()
            pair_layout = QHBoxLayout(pair)
            pair_layout.setContentsMargins(0, 0, 0, 0)
            pair_layout.setSpacing(5)
            label = QLabel(title, objectName="muted")
            label.setMinimumWidth(44)
            value = QLabel("—", objectName="pollValue")
            value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            value.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
            pair_layout.addWidget(label)
            pair_layout.addWidget(value, 1)
            info.addWidget(pair, index // 2, index % 2)
            self.info_values[key] = value
        root.addWidget(info_card)

        self.control_box = QWidget()
        control_box_layout = QVBoxLayout(self.control_box)
        control_box_layout.setContentsMargins(0, 0, 0, 0)
        control_box_layout.setSpacing(10)
        control_box_layout.addWidget(QLabel("闭环控制", objectName="sectionTitle"))
        control_row = QHBoxLayout()
        self.control_button = QPushButton("启动控制")
        self.control_button.setCheckable(True)
        self.control_button.setObjectName("accent")
        self.control_button.toggled.connect(self._control_toggled)
        control_row.addWidget(self.control_button, 1)
        self.emergency_button = QPushButton("急停", objectName="danger")
        self.emergency_button.setToolTip("立即把所有目标归零并发送一帧停止命令")
        self.emergency_button.clicked.connect(self.emergency_requested)
        control_row.addWidget(self.emergency_button)
        control_box_layout.addLayout(control_row)

        period_row = QHBoxLayout()
        period_row.addWidget(QLabel("控制周期", objectName="muted"))
        self.period_spin = QSpinBox()
        self.period_spin.setRange(5, 500)
        self.period_spin.setValue(20)
        self.period_spin.setSuffix(" ms")
        self.period_spin.valueChanged.connect(self.period_changed)
        period_row.addWidget(self.period_spin)
        period_row.addStretch()
        self.zero_button = QPushButton("全部归零")
        self.zero_button.setToolTip("把所有电机目标电流/位置设为 0")
        self.zero_button.clicked.connect(self.zero_requested)
        period_row.addWidget(self.zero_button)
        control_box_layout.addLayout(period_row)
        control_hint = QLabel("控制运行中会按周期下发组帧；仪表盘卡片上的滑块即为目标值", objectName="hint")
        control_hint.setWordWrap(True)
        control_box_layout.addWidget(control_hint)
        root.addWidget(self.control_box)

        self.special_box = QWidget()
        special_box_layout = QVBoxLayout(self.special_box)
        special_box_layout.setContentsMargins(0, 0, 0, 0)
        special_box_layout.setSpacing(8)
        special_box_layout.addWidget(QLabel("达妙专用命令", objectName="sectionTitle"))
        self.special_buttons: list[QPushButton] = []
        special_wrap = QGridLayout()
        special_wrap.setHorizontalSpacing(6)
        special_wrap.setVerticalSpacing(6)
        for index, (text, command, tip) in enumerate(
            (
                ("使能", DM_ENABLE, "FF FF FF FF FF FF FF FC"),
                ("失能", DM_DISABLE, "FF FF FF FF FF FF FF FD"),
                ("置零", DM_SET_ZERO, "把当前位置设为机械零点"),
                ("清错", DM_CLEAR_ERROR, "清除驱动器错误"),
            )
        ):
            button = QPushButton(text)
            button.setToolTip(tip)
            button.clicked.connect(lambda _checked=False, cmd=command: self._send_special(cmd))
            special_wrap.addWidget(button, index // 2, index % 2)
            self.special_buttons.append(button)
        special_box_layout.addLayout(special_wrap)
        self.special_hint = QLabel("选择一台达妙电机后可用", objectName="hint")
        special_box_layout.addWidget(self.special_hint)
        root.addWidget(self.special_box)
        root.addStretch()

    # -- rig ---------------------------------------------------------------
    def set_rig(self, rig: Rig) -> None:
        selected = self.selected_key()
        self._rig = rig
        self.device_list.blockSignals(True)
        self.device_list.clear()
        for device in rig.devices:
            pixmap = QPixmap(10, 10)
            pixmap.fill(QColor(device.color))
            item = QListWidgetItem(QIcon(pixmap), device.name)
            item.setData(Qt.ItemDataRole.UserRole, device.key)
            item.setToolTip(self._device_tip(device))
            self.device_list.addItem(item)
        if not rig.devices:
            placeholder = QListWidgetItem("还没有设备 · 去「解析」从收到的 ID 登记")
            placeholder.setFlags(Qt.ItemFlag.NoItemFlags)
            self.device_list.addItem(placeholder)
        self.device_list.blockSignals(False)
        if selected:
            self.set_selected(selected)
        elif self.device_list.count():
            self.device_list.setCurrentRow(0)
        self._refresh_visibility()
        self._refresh_special_state()

    def selected_key(self) -> str:
        item = self.device_list.currentItem()
        if item is None:
            return ""
        data = item.data(Qt.ItemDataRole.UserRole)
        return str(data) if data else ""

    def set_dashboard_ids(self, ids) -> None:
        self._dash_ids = {(int(can_id), bool(extended)) for can_id, extended in ids}
        for row in range(self.device_list.count()):
            item = self.device_list.item(row)
            key = item.data(Qt.ItemDataRole.UserRole)
            device = self._rig.get(str(key)) if self._rig is not None and key else None
            if device is not None:
                item.setToolTip(self._device_tip(device))

    def _device_tip(self, device: Device) -> str:
        bound = (device.feedback_id, False) in self._dash_ids
        state = "已在仪表盘上" if bound else "右键可显示到仪表盘"
        return (
            f"{model_info(device.model)['name']}\n"
            f"控制 ID {device.can_id} · 反馈 ID 0x{device.feedback_id:03X}\n{state}"
        )

    def _show_device_menu(self, pos) -> None:
        item = self.device_list.itemAt(pos)
        if item is None or self._rig is None:
            return
        key = item.data(Qt.ItemDataRole.UserRole)
        device = self._rig.get(str(key)) if key else None
        if device is None:
            return
        self.device_list.setCurrentItem(item)
        bound = (device.feedback_id, False) in self._dash_ids
        menu = GlassMenu(self)
        menu.addAction(
            "从仪表盘移除" if bound else "显示到仪表盘",
            lambda: self.dashboard_requested.emit(device.key),
        )
        menu.addSeparator()
        menu.addAction("删除设备", lambda: self.remove_requested.emit(device.key))
        menu.exec(self.device_list.viewport().mapToGlobal(pos))

    def selected_device(self) -> Device | None:
        if self._rig is None:
            return None
        return self._rig.get(self.selected_key())

    def set_selected(self, key: str) -> None:
        for row in range(self.device_list.count()):
            item = self.device_list.item(row)
            if item.data(Qt.ItemDataRole.UserRole) == key:
                self.device_list.setCurrentRow(row)
                break

    def _selection_changed(self, _current, _previous=None) -> None:
        self.remove_button.setEnabled(self.selected_device() is not None)
        self._refresh_visibility()
        self._refresh_info()
        self._refresh_special_state()
        self.selection_changed.emit(self.selected_key())

    def _refresh_visibility(self) -> None:
        device = self.selected_device()
        has_devices = self._rig is not None and bool(self._rig.devices)
        self.remove_button.setEnabled(device is not None)
        self.detail_card.setVisible(device is not None)
        self.control_box.setVisible(has_devices)
        self.special_box.setVisible(device is not None and device.is_dm)
        self.empty_box.setVisible(not has_devices)
        self.device_list.setMinimumHeight(120 if has_devices else 44)
        self.device_list.setMaximumHeight(210 if has_devices else 44)

    def _remove_selected(self) -> None:
        key = self.selected_key()
        if key:
            self.remove_requested.emit(key)

    def _control_toggled(self, checked: bool) -> None:
        self.control_button.setText("停止控制" if checked else "启动控制")
        self.control_toggled.emit(checked)

    def set_control_state(self, active: bool) -> None:
        has_devices = bool(self._rig.devices) if self._rig is not None else False
        self.control_button.setEnabled(has_devices)
        self.zero_button.setEnabled(has_devices)
        self.emergency_button.setEnabled(has_devices)
        if self.control_button.isChecked() != active:
            self.control_button.blockSignals(True)
            self.control_button.setChecked(active)
            self.control_button.setText("停止控制" if active else "启动控制")
            self.control_button.blockSignals(False)

    def _send_special(self, command: int) -> None:
        device = self.selected_device()
        if device is not None and device.is_dm:
            self.special_requested.emit(device.can_id, command)

    def _refresh_special_state(self) -> None:
        device = self.selected_device()
        enabled = device is not None and device.is_dm
        for button in self.special_buttons:
            button.setEnabled(enabled)
        if enabled and device is not None:
            self.special_hint.setText(f"将向 CAN ID 0x{device.can_id:X} 发送特殊帧")
        else:
            self.special_hint.setText("选择一台达妙电机后可用")

    def _refresh_info(self, *_args) -> None:
        device = self.selected_device()
        if device is None:
            for label in self.info_values.values():
                label.setText("—")
            return
        info = model_info(device.model)
        self.info_values["model"].setText(info["name"])
        self.info_values["mode"].setText(
            MODE_LABELS.get(device.control_mode, device.control_mode)
        )
        self.info_values["control"].setText(f"0x{device.can_id:03X}")
        self.info_values["feedback"].setText(f"0x{device.feedback_id:03X}")
        target = self._targets.get(device.key)
        self.info_values["target"].setText(
            "—" if target is None else f"{target:.2f} {device.target_unit()}"
        )
        state = self._states.get(device.key)
        online = device.key in self._online
        self.info_values["state"].setText("在线" if online else "离线")
        if state and online:
            if device.is_dm:
                self.info_values["last"].setText(f"{state.get('position_rad', 0.0):.2f} rad")
            else:
                self.info_values["last"].setText(f"{state.get('speed_rpm', 0.0):,.0f} rpm")
        else:
            self.info_values["last"].setText("—")

    def update_states(
        self,
        states: dict[str, dict],
        targets: dict[str, float],
        online: set[str],
    ) -> None:
        self._states = states
        self._targets = targets
        self._online = online
        self._refresh_info()
