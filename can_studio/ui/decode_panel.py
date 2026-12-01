"""Register received CAN IDs as motors or custom-frame decode rules."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core.can_codec import format_float
from ..core.protocols import MODEL_INFO, FrameRule, SignalSpec

PROTOCOLS = (
    ("不解析", "skip"),
    ("M3508 · C620", "m3508"),
    ("M2006 · C610", "m2006"),
    ("GM6020", "gm6020"),
    ("达妙 DM4310", "dm4310"),
    ("自定义位域", "custom"),
)


class DecodePanel(QWidget):
    """Pick a received ID, say what it is, and register it."""

    rules_changed = Signal()
    device_requested = Signal(int, bool, str, str, int)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._rules: list[FrameRule] = []
        self._live: dict[tuple[int, bool], dict] = {}
        self._registered: dict[tuple[int, bool], dict] = {}
        self._row_keys: list[tuple[int, bool]] = []
        self._current_key: tuple[int, bool] | None = None
        self._rows_ready = False
        self._loading = False
        self._default_name = ""
        self.setMinimumWidth(300)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 4, 14, 10)
        root.setSpacing(8)
        hint = QLabel(
            "收到的 ID 都汇总在这里：选一个，定协议或自定义位域；"
            "登记后进设备库，帧流按它解码。",
            objectName="muted",
        )
        hint.setWordWrap(True)
        root.addWidget(hint)

        root.addWidget(QLabel("收到的 ID", objectName="sectionTitle"))
        self.id_list = QListWidget()
        self.id_list.setMinimumHeight(84)
        self.id_list.setMaximumHeight(118)
        self.id_list.currentRowChanged.connect(self._selection_changed)
        root.addWidget(self.id_list)
        self.list_hint = QLabel(
            "还没有收到帧 · 先在「实时帧流」看到数据，或打开右上角「模拟模式」",
            objectName="hint",
        )
        self.list_hint.setWordWrap(True)
        root.addWidget(self.list_hint)

        self.editor = QFrame(objectName="composerCard")
        editor_layout = QVBoxLayout(self.editor)
        editor_layout.setContentsMargins(12, 10, 12, 12)
        editor_layout.setSpacing(8)
        self.target_label = QLabel("未选择 ID", objectName="muted")
        editor_layout.addWidget(self.target_label)

        form = QFormLayout()
        form.setSpacing(6)
        self.protocol_combo = QComboBox()
        for label, key in PROTOCOLS:
            self.protocol_combo.addItem(label, key)
        self.protocol_combo.currentIndexChanged.connect(self._protocol_changed)
        form.addRow("解析方式", self.protocol_combo)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("留空则自动命名，如 M3508 #1")
        form.addRow("名称", self.name_edit)

        control_row = QWidget()
        control_layout = QHBoxLayout(control_row)
        control_layout.setContentsMargins(0, 0, 0, 0)
        control_layout.setSpacing(6)
        self.control_label = QLabel("—", objectName="mono")
        control_layout.addWidget(self.control_label, 1)
        self.control_spin = QSpinBox()
        self.control_spin.setRange(1, 127)
        self.control_spin.setVisible(False)
        control_layout.addWidget(self.control_spin)
        form.addRow("控制 ID", control_row)
        editor_layout.addLayout(form)

        self.custom_box = QWidget()
        custom_layout = QVBoxLayout(self.custom_box)
        custom_layout.setContentsMargins(0, 0, 0, 0)
        custom_layout.setSpacing(6)
        custom_layout.addWidget(QLabel("信号定义", objectName="muted"))
        self.signal_table = QTableWidget(0, 8)
        self.signal_table.setHorizontalHeaderLabels(
            ["名称", "起始", "长度", "符号", "缩放", "偏移", "单位", "序"]
        )
        for column, tip in enumerate(
            (
                "信号名称",
                "起始位（Intel 编号，0 = 第 1 字节最低位）",
                "位宽",
                "勾选为有符号（补码）",
                "物理值 = 原始值 × 缩放 + 偏移",
                "物理值偏移",
                "显示单位",
                "字节序：小端 / 大端",
            )
        ):
            item = self.signal_table.horizontalHeaderItem(column)
            if item is not None:
                item.setToolTip(tip)
        self.signal_table.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self.signal_table.setStyleSheet(
            "QTableWidget::item { padding: 2px 3px; }"
            "QHeaderView::section { padding: 4px 3px; }"
        )
        self.signal_table.verticalHeader().hide()
        self.signal_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.signal_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        header = self.signal_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in range(1, 8):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self.signal_table.setMinimumHeight(110)
        self.signal_table.setMaximumHeight(150)
        custom_layout.addWidget(self.signal_table)
        signal_buttons = QHBoxLayout()
        add_signal = QPushButton("添加信号")
        add_signal.clicked.connect(self._add_signal)
        signal_buttons.addWidget(add_signal)
        delete_signal = QPushButton("删除信号")
        delete_signal.clicked.connect(self._delete_signal)
        signal_buttons.addWidget(delete_signal)
        custom_layout.addLayout(signal_buttons)
        intel_hint = QLabel(
            "起始位为 Intel 编号：0 = 第 1 字节最低位；多字节信号可选大端字节序",
            objectName="hint",
        )
        intel_hint.setWordWrap(True)
        custom_layout.addWidget(intel_hint)
        self.custom_box.setVisible(False)
        editor_layout.addWidget(self.custom_box)

        self.apply_button = QPushButton("登记为设备", objectName="primary")
        self.apply_button.clicked.connect(self._apply)
        editor_layout.addWidget(self.apply_button)
        self.status_label = QLabel("", objectName="hint")
        self.status_label.setWordWrap(True)
        editor_layout.addWidget(self.status_label)
        self.editor.setEnabled(False)
        root.addWidget(self.editor)
        root.addStretch()

    # -- rules -------------------------------------------------------------
    def rules(self) -> list[FrameRule]:
        return self._rules

    def set_rules(self, rules: list[FrameRule]) -> None:
        self._rules = [FrameRule.from_dict(rule.to_dict()) for rule in rules]
        self._rows_ready = False
        self._sync_rows()

    # -- live data ---------------------------------------------------------
    def set_live_data(
        self, received: list[dict], registered: dict[tuple[int, bool], dict]
    ) -> None:
        self._registered = dict(registered)
        live: dict[tuple[int, bool], dict] = {}
        for row in received:
            live[(int(row["id"]), bool(row["extended"]))] = row
        self._live = live
        self._sync_rows()
        self._update_row_texts()
        if self._current_key is not None and self._current_key in self._registered:
            self._refresh_registered_state()

    def focus_id(self, can_id: int, extended: bool) -> None:
        key = (int(can_id), bool(extended))
        if key not in self._row_keys:
            self._live.setdefault(
                key,
                {"id": key[0], "extended": key[1], "title": "", "period": 0.0},
            )
            self._rows_ready = False
            self._sync_rows()
        self._select_key(key)

    # -- rows --------------------------------------------------------------
    def _all_keys(self) -> list[tuple[int, bool]]:
        keys = list(self._live.keys())
        for rule in self._rules:
            key = (rule.can_id, rule.extended)
            if key not in keys:
                keys.append(key)
        keys.sort(key=lambda item: (item[1], item[0]))
        return keys

    def _sync_rows(self) -> None:
        keys = self._all_keys()
        if self._rows_ready and keys == self._row_keys:
            return
        self._row_keys = keys
        self._rows_ready = True
        self.id_list.blockSignals(True)
        self.id_list.clear()
        for key in keys:
            item = QListWidgetItem(self._row_text(key))
            item.setData(Qt.ItemDataRole.UserRole, key)
            self.id_list.addItem(item)
        self.id_list.blockSignals(False)
        self.list_hint.setVisible(not keys)
        if not keys:
            self._current_key = None
            self._clear_editor()
            return
        target = self._current_key if self._current_key in keys else keys[0]
        self._select_key(target)

    def _row_text(self, key: tuple[int, bool]) -> str:
        live = self._live.get(key)
        label = f"0x{key[0]:08X}" if key[1] else f"0x{key[0]:03X}"
        title = (live or {}).get("title") or ""
        title = title.replace("未识别帧", "").strip()
        period = float((live or {}).get("period") or 0.0)
        timing = f"{period * 1000:.1f} ms" if period > 0 else "—"
        device = self._registered.get(key)
        if device is not None:
            state = f"已登记 · {device.get('name', '')}"
        elif self._rule_for(key) is not None:
            state = "自定义解析"
        elif live is not None:
            state = "未解析"
        else:
            state = "未收到"
        parts = [label, title or ("已收到" if live else "未收到"), timing, state]
        return "   ".join(part for part in parts if part)

    def _update_row_texts(self) -> None:
        if self.id_list.count() != len(self._row_keys):
            return
        for index, key in enumerate(self._row_keys):
            item = self.id_list.item(index)
            if item is not None:
                text = self._row_text(key)
                if item.text() != text:
                    item.setText(text)

    def _select_key(self, key: tuple[int, bool]) -> None:
        for index, row_key in enumerate(self._row_keys):
            if row_key == key:
                if self.id_list.currentRow() != index:
                    self.id_list.setCurrentRow(index)
                else:
                    self._load_key(key)
                return

    def _selection_changed(self, row: int) -> None:
        item = self.id_list.item(row)
        if item is None:
            return
        key = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(key, tuple):
            key = (int(key[0]), bool(key[1]))
            if key == self._current_key:
                return
            self._load_key(key)

    # -- editor ------------------------------------------------------------
    def _rule_for(self, key: tuple[int, bool]) -> FrameRule | None:
        for rule in self._rules:
            if (rule.can_id, rule.extended) == key:
                return rule
        return None

    def _guess_protocol(self, key: tuple[int, bool]) -> str:
        if key[1]:
            return "custom"
        if 0x201 <= key[0] <= 0x20B:
            return "gm6020" if key[0] >= 0x209 else "m3508"
        return "custom"

    def _control_for(self, key: tuple[int, bool], model: str) -> int:
        if model == "dm4310":
            return self.control_spin.value() or 1
        base = MODEL_INFO[model].get("feedback_base")
        if base is None:
            return key[0]
        return key[0] - int(base)

    def _auto_name(self, key: tuple[int, bool], protocol: str) -> str:
        if protocol in MODEL_INFO:
            control = self._control_for(key, protocol)
            short = MODEL_INFO[protocol]["short"]
            return f"{short} #{control}" if control >= 1 else f"{short} #{key[0]:X}"
        if protocol == "custom":
            return f"0x{key[0]:03X} 数据"
        return ""

    def _load_key(self, key: tuple[int, bool]) -> None:
        self._current_key = key
        self.editor.setEnabled(True)
        device = self._registered.get(key)
        rule = self._rule_for(key)
        self._loading = True
        if device is not None:
            index = self.protocol_combo.findData(device.get("model", "m3508"))
            self.protocol_combo.setCurrentIndex(index if index >= 0 else 1)
            self.name_edit.setText(device.get("name", ""))
        elif rule is not None:
            index = self.protocol_combo.findData("custom")
            self.protocol_combo.setCurrentIndex(index)
            self.name_edit.setText(rule.name)
            self._load_signals(rule)
        else:
            protocol = self._guess_protocol(key)
            index = self.protocol_combo.findData(protocol)
            self.protocol_combo.setCurrentIndex(index if index >= 0 else 0)
            self._default_name = self._auto_name(key, protocol)
            self.name_edit.setText("")
            self._load_signals(None)
        self._loading = False
        self._sync_editor()

    def _load_signals(self, rule: FrameRule | None) -> None:
        self._loading = True
        self.signal_table.setRowCount(0)
        if rule is not None:
            for signal in rule.signals:
                self._append_signal_row(signal)
        self._loading = False

    def _clear_editor(self) -> None:
        self._loading = True
        self.protocol_combo.setCurrentIndex(0)
        self.name_edit.clear()
        self.control_label.setText("—")
        self.signal_table.setRowCount(0)
        self._loading = False
        self.target_label.setText("未选择 ID")
        self.editor.setEnabled(False)
        self.status_label.clear()

    def _protocol_changed(self, _index: int) -> None:
        if self._loading:
            return
        self._sync_editor()

    def _sync_editor(self) -> None:
        key = self._current_key
        protocol = str(self.protocol_combo.currentData() or "skip")
        if key is None:
            return
        label = f"0x{key[0]:08X}（扩展帧）" if key[1] else f"0x{key[0]:03X}"
        device = self._registered.get(key)
        if device is not None:
            self.target_label.setText(f"{label} · 已在设备库「{device.get('name', '')}」")
        else:
            self.target_label.setText(f"{label} · 收到即可解析")
        self.custom_box.setVisible(protocol == "custom")
        if protocol == "custom" and self.signal_table.rowCount() == 0:
            self._append_signal_row(SignalSpec(name="数值", start_bit=0, length=8))
        is_dm = protocol == "dm4310"
        self.control_spin.setVisible(is_dm)
        self.control_label.setVisible(not is_dm)
        if protocol in MODEL_INFO and not is_dm:
            control = self._control_for(key, protocol)
            base = MODEL_INFO[protocol].get("feedback_base")
            if base is not None and 1 <= control <= 8:
                self.control_label.setText(f"{control}（发送帧 0x{base + control:03X}）")
            else:
                self.control_label.setText(f"—（该 ID 不在 0x{base or 0:03X}+1~8 范围）")
        elif is_dm:
            self.control_label.setText("—")
            self.control_spin.setValue(max(1, self.control_spin.value()))
        else:
            self.control_label.setText("—")

        name = self.name_edit.text().strip()
        if not name:
            self._default_name = self._auto_name(key, protocol)
            self.name_edit.setPlaceholderText(
                f"自动：{self._default_name}" if self._default_name else "名称"
            )

        if device is not None:
            self.apply_button.setEnabled(False)
            self.apply_button.setText("已在设备库")
        elif protocol == "skip":
            self.apply_button.setEnabled(False)
            self.apply_button.setText("选择解析方式")
        elif protocol == "custom":
            self.apply_button.setEnabled(True)
            self.apply_button.setText("保存解析")
        else:
            valid = True
            if protocol != "dm4310":
                base = MODEL_INFO[protocol].get("feedback_base")
                valid = base is None or 1 <= self._control_for(key, protocol) <= 8
            self.apply_button.setEnabled(valid)
            self.apply_button.setText("登记为设备")

    def _refresh_registered_state(self) -> None:
        key = self._current_key
        if key is None:
            return
        if self._registered.get(key) is not None:
            self._loading = True
            device = self._registered[key]
            index = self.protocol_combo.findData(device.get("model", "m3508"))
            self.protocol_combo.setCurrentIndex(index if index >= 0 else 1)
            self.name_edit.setText(device.get("name", ""))
            self._loading = False
            self._sync_editor()
        self._update_row_texts()

    # -- signal table ------------------------------------------------------
    def _append_signal_row(self, signal: SignalSpec) -> None:
        row = self.signal_table.rowCount()
        self.signal_table.insertRow(row)
        name_item = QTableWidgetItem(signal.name)
        self.signal_table.setItem(row, 0, name_item)
        for column, value in enumerate(
            (str(signal.start_bit), str(signal.length)), start=1
        ):
            self.signal_table.setItem(row, column, QTableWidgetItem(value))
        signed_item = QTableWidgetItem("")
        signed_item.setFlags(
            Qt.ItemFlag.ItemIsUserCheckable
            | Qt.ItemFlag.ItemIsEnabled
            | Qt.ItemFlag.ItemIsSelectable
        )
        signed_item.setCheckState(
            Qt.CheckState.Checked if signal.signed else Qt.CheckState.Unchecked
        )
        self.signal_table.setItem(row, 3, signed_item)
        self.signal_table.setItem(row, 4, QTableWidgetItem(format_float(signal.scale, 4)))
        self.signal_table.setItem(row, 5, QTableWidgetItem(format_float(signal.offset, 4)))
        self.signal_table.setItem(row, 6, QTableWidgetItem(signal.unit))
        self.signal_table.setItem(
            row, 7, QTableWidgetItem("大端" if signal.byte_order == "big" else "小端")
        )

    def _add_signal(self) -> None:
        start = 0
        if self.signal_table.rowCount():
            last = self.signal_table.rowCount() - 1
            try:
                start = int(self.signal_table.item(last, 1).text()) + int(
                    self.signal_table.item(last, 2).text()
                )
            except (TypeError, ValueError, AttributeError):
                start = 0
        self._append_signal_row(
            SignalSpec(
                name=f"信号 {self.signal_table.rowCount() + 1}",
                start_bit=min(start, 56),
                length=8,
            )
        )

    def _delete_signal(self) -> None:
        row = self.signal_table.currentRow()
        if row >= 0:
            self.signal_table.removeRow(row)

    def _collect_signals(self) -> list[SignalSpec]:
        signals: list[SignalSpec] = []
        for row in range(self.signal_table.rowCount()):
            name_item = self.signal_table.item(row, 0)
            start_item = self.signal_table.item(row, 1)
            length_item = self.signal_table.item(row, 2)
            name = (name_item.text() if name_item else "").strip()
            if not name:
                continue
            try:
                start = int((start_item.text() if start_item else "0").strip())
                length = int((length_item.text() if length_item else "8").strip())
            except ValueError as exc:
                raise ValueError(f"第 {row + 1} 行：起始位和长度必须是整数") from exc
            if start < 0 or start > 63:
                raise ValueError(f"第 {row + 1} 行：起始位需在 0~63")
            if length < 1 or start + length > 64:
                raise ValueError(f"第 {row + 1} 行：位长度超出 64 位范围")
            signed_item = self.signal_table.item(row, 3)
            scale_item = self.signal_table.item(row, 4)
            offset_item = self.signal_table.item(row, 5)
            try:
                scale = float((scale_item.text() if scale_item else "1") or "1")
                offset = float((offset_item.text() if offset_item else "0") or "0")
            except ValueError as exc:
                raise ValueError(f"第 {row + 1} 行：缩放和偏移必须是数字") from exc
            unit_item = self.signal_table.item(row, 6)
            order_item = self.signal_table.item(row, 7)
            signals.append(
                SignalSpec(
                    name=name,
                    start_bit=start,
                    length=length,
                    signed=bool(
                        signed_item and signed_item.checkState() == Qt.CheckState.Checked
                    ),
                    scale=scale,
                    offset=offset,
                    unit=(unit_item.text().strip() if unit_item else ""),
                    byte_order="big" if order_item and "大" in order_item.text() else "little",
                )
            )
        if not signals:
            raise ValueError("至少需要一个带名称的信号")
        return signals

    # -- apply -------------------------------------------------------------
    def _apply(self) -> None:
        key = self._current_key
        if key is None:
            return
        protocol = str(self.protocol_combo.currentData() or "skip")
        if protocol == "skip":
            return
        if self._registered.get(key) is not None:
            return
        name = self.name_edit.text().strip() or self._auto_name(key, protocol)
        if protocol == "custom":
            try:
                signals = self._collect_signals()
            except ValueError as exc:
                self.status_label.setText(str(exc))
                self.status_label.setStyleSheet("color:#e35a68")
                return
            rule = FrameRule(
                can_id=key[0],
                name=name or f"0x{key[0]:03X} 数据",
                extended=key[1],
                signals=signals,
            )
            previous = self._rule_for(key)
            if previous is not None:
                self._rules[self._rules.index(previous)] = rule
            else:
                self._rules.append(rule)
            self.status_label.setText(
                f"已保存「{rule.name}」· {len(rule.signals)} 个信号，帧流按此解析"
            )
            self.status_label.setStyleSheet("color:#0b8a72")
            self.rules_changed.emit()
            self._rows_ready = False
            self._sync_rows()
            return
        if protocol not in MODEL_INFO:
            return
        if key[1]:
            self.status_label.setText("电机协议只适用于标准帧 ID")
            self.status_label.setStyleSheet("color:#e35a68")
            return
        control = self._control_for(key, protocol)
        base = MODEL_INFO[protocol].get("feedback_base")
        if base is not None and not 1 <= control <= 8:
            self.status_label.setText(
                f"0x{key[0]:03X} 不在该协议的反馈区间，请换协议"
            )
            self.status_label.setStyleSheet("color:#e35a68")
            return
        if protocol == "dm4310":
            control = self.control_spin.value()
        self._default_name = name
        self.name_edit.setText(name)
        self.device_requested.emit(key[0], key[1], protocol, name, control)
