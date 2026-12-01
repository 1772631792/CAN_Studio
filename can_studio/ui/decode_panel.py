"""Lightweight signal-definition editor for unknown CAN IDs."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core.can_codec import format_float, parse_hex_bytes, parse_id_text
from ..core.protocols import FrameRule, SignalSpec, custom_signal_preview


class DecodePanel(QWidget):
    rules_changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._rules: list[FrameRule] = []
        self._loading = False
        self.setMinimumWidth(300)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 6, 14, 16)
        root.setSpacing(9)
        hint = QLabel(
            "常见电机选型号即协议，直接「登记为设备」；这里只处理厂商自定义帧。",
            objectName="muted",
        )
        hint.setWordWrap(True)
        root.addWidget(hint)

        self.rule_list = QListWidget()
        self.rule_list.setMaximumHeight(110)
        self.rule_list.currentRowChanged.connect(self._rule_selected)
        root.addWidget(self.rule_list)
        list_buttons = QHBoxLayout()
        add_rule = QPushButton("新建规则")
        add_rule.clicked.connect(self._add_rule)
        list_buttons.addWidget(add_rule)
        delete_rule = QPushButton("删除", objectName="danger")
        delete_rule.clicked.connect(self._delete_rule)
        list_buttons.addWidget(delete_rule)
        root.addLayout(list_buttons)

        editor = QFrame(objectName="composerCard")
        editor_layout = QVBoxLayout(editor)
        editor_layout.setContentsMargins(12, 10, 12, 12)
        editor_layout.setSpacing(8)
        form = QFormLayout()
        form.setSpacing(6)
        self.rule_name = QLineEdit()
        self.rule_name.setPlaceholderText("例如：电池状态")
        form.addRow("规则名称", self.rule_name)
        self.rule_id = QLineEdit()
        self.rule_id.setPlaceholderText("十六进制，如 180")
        form.addRow("CAN ID", self.rule_id)
        self.rule_extended = QCheckBox("扩展帧")
        form.addRow("帧类型", self.rule_extended)
        editor_layout.addLayout(form)

        editor_layout.addWidget(QLabel("信号定义", objectName="muted"))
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
        self.signal_table.setMinimumHeight(150)
        self.signal_table.setMaximumHeight(230)
        self.signal_table.itemChanged.connect(self._preview)
        editor_layout.addWidget(self.signal_table)
        signal_buttons = QHBoxLayout()
        add_signal = QPushButton("添加信号")
        add_signal.clicked.connect(self._add_signal)
        signal_buttons.addWidget(add_signal)
        delete_signal = QPushButton("删除信号")
        delete_signal.clicked.connect(self._delete_signal)
        signal_buttons.addWidget(delete_signal)
        editor_layout.addLayout(signal_buttons)
        intel_hint = QLabel(
            "起始位为 Intel 编号：0 = 第 1 字节最低位；多字节信号可选大端字节序",
            objectName="hint",
        )
        intel_hint.setWordWrap(True)
        editor_layout.addWidget(intel_hint)
        save = QPushButton("保存规则", objectName="primary")
        save.clicked.connect(self._save_rule)
        editor_layout.addWidget(save)
        root.addWidget(editor)

        preview_card = QFrame(objectName="pollStatusCard")
        preview_layout = QVBoxLayout(preview_card)
        preview_layout.setContentsMargins(10, 8, 10, 8)
        preview_layout.setSpacing(5)
        preview_layout.addWidget(QLabel("用示例数据试解析", objectName="muted"))
        preview_row = QHBoxLayout()
        self.sample_data = QLineEdit("01 02 03 04 05 06 07 08")
        self.sample_data.textChanged.connect(self._preview)
        preview_row.addWidget(self.sample_data, 1)
        preview_button = QPushButton("预览")
        preview_button.clicked.connect(self._preview)
        preview_row.addWidget(preview_button)
        preview_layout.addLayout(preview_row)
        self.preview_label = QLabel("—", objectName="mono")
        self.preview_label.setWordWrap(True)
        preview_layout.addWidget(self.preview_label)
        root.addWidget(preview_card)
        self.status_label = QLabel("", objectName="hint")
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)
        root.addStretch()

    # -- rules -------------------------------------------------------------
    def rules(self) -> list[FrameRule]:
        return self._rules

    def set_rules(self, rules: list[FrameRule]) -> None:
        self._rules = [FrameRule.from_dict(rule.to_dict()) for rule in rules]
        self._rebuild_list()

    def _rebuild_list(self) -> None:
        self.rule_list.blockSignals(True)
        self.rule_list.clear()
        for rule in self._rules:
            item = QListWidgetItem(f"{rule.name}  ·  0x{rule.can_id:03X}  ·  {len(rule.signals)} 信号")
            self.rule_list.addItem(item)
        if not self._rules:
            placeholder = QListWidgetItem("还没有规则 · 点「新建规则」给未知 ID 定义位域")
            placeholder.setFlags(Qt.ItemFlag.NoItemFlags)
            self.rule_list.addItem(placeholder)
        self.rule_list.blockSignals(False)
        if self._rules:
            self.rule_list.setCurrentRow(0)
        else:
            self._clear_editor()

    def _clear_editor(self) -> None:
        self._loading = True
        self.rule_name.clear()
        self.rule_id.clear()
        self.rule_extended.setChecked(False)
        self.signal_table.setRowCount(0)
        self._loading = False
        self.preview_label.setText("—")

    def _rule_selected(self, row: int) -> None:
        if row < 0 or row >= len(self._rules):
            return
        rule = self._rules[row]
        self._loading = True
        self.rule_name.setText(rule.name)
        self.rule_id.setText(f"{rule.can_id:X}")
        self.rule_extended.setChecked(rule.extended)
        self.signal_table.setRowCount(0)
        for signal in rule.signals:
            self._append_signal_row(signal)
        self._loading = False
        self._preview()

    def _append_signal_row(self, signal: SignalSpec) -> None:
        row = self.signal_table.rowCount()
        self.signal_table.insertRow(row)
        name_item = QTableWidgetItem(signal.name)
        self.signal_table.setItem(row, 0, name_item)
        for column, value in enumerate(
            (
                str(signal.start_bit),
                str(signal.length),
            ),
            start=1,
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

    def _add_rule(self) -> None:
        used = {rule.can_id for rule in self._rules}
        candidate = 0x100
        while candidate in used:
            candidate += 1
        rule = FrameRule(
            can_id=candidate,
            name=f"自定义 {len(self._rules) + 1}",
            signals=[SignalSpec(name="数值", start_bit=0, length=8)],
        )
        self._rules.append(rule)
        self._rebuild_list()
        self.rule_list.setCurrentRow(len(self._rules) - 1)

    def _delete_rule(self) -> None:
        row = self.rule_list.currentRow()
        if row < 0:
            return
        del self._rules[row]
        self._rebuild_list()
        self.rules_changed.emit()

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
        self._append_signal_row(SignalSpec(name=f"信号 {self.signal_table.rowCount() + 1}", start_bit=min(start, 56), length=8))
        self._preview()

    def _delete_signal(self) -> None:
        row = self.signal_table.currentRow()
        if row >= 0:
            self.signal_table.removeRow(row)
            self._preview()

    # -- editing -----------------------------------------------------------
    def _collect_rule(self) -> FrameRule:
        can_id, _extended = parse_id_text(self.rule_id.text())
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
            scale_text = (self.signal_table.item(row, 4).text() if self.signal_table.item(row, 4) else "1") or "1"
            offset_text = (self.signal_table.item(row, 5).text() if self.signal_table.item(row, 5) else "0") or "0"
            try:
                scale = float(scale_text)
                offset = float(offset_text)
            except ValueError as exc:
                raise ValueError(f"第 {row + 1} 行：缩放和偏移必须是数字") from exc
            unit_item = self.signal_table.item(row, 6)
            order_item = self.signal_table.item(row, 7)
            signals.append(
                SignalSpec(
                    name=name,
                    start_bit=start,
                    length=length,
                    signed=bool(signed_item and signed_item.checkState() == Qt.CheckState.Checked),
                    scale=scale,
                    offset=offset,
                    unit=(unit_item.text().strip() if unit_item else ""),
                    byte_order="big" if order_item and "大" in order_item.text() else "little",
                )
            )
        if not signals:
            raise ValueError("至少需要一个带名称的信号")
        return FrameRule(
            can_id=can_id,
            name=self.rule_name.text().strip() or f"0x{can_id:03X}",
            extended=self.rule_extended.isChecked(),
            signals=signals,
        )

    def _save_rule(self) -> None:
        row = self.rule_list.currentRow()
        try:
            rule = self._collect_rule()
        except ValueError as exc:
            self.status_label.setText(str(exc))
            self.status_label.setStyleSheet("color:#e35a68")
            return
        for index, existing in enumerate(self._rules):
            if index != row and existing.can_id == rule.can_id and existing.extended == rule.extended:
                self.status_label.setText(f"0x{rule.can_id:03X} 已被其他规则使用")
                self.status_label.setStyleSheet("color:#e35a68")
                return
        if row < 0 or row >= len(self._rules):
            self._rules.append(rule)
            row = len(self._rules) - 1
        else:
            self._rules[row] = rule
        self.status_label.setText(f"已保存「{rule.name}」，共 {len(rule.signals)} 个信号")
        self.status_label.setStyleSheet("color:#0b8a72")
        self._rebuild_list()
        self.rule_list.setCurrentRow(row)
        self.rules_changed.emit()

    def _preview(self, *_args) -> None:
        if self._loading:
            return
        try:
            rule = self._collect_rule()
            data = parse_hex_bytes(self.sample_data.text())
        except ValueError as exc:
            self.preview_label.setText(str(exc))
            return
        fields = custom_signal_preview(rule, data)
        if not fields:
            self.preview_label.setText("—")
            return
        self.preview_label.setText(
            "　".join(f"{name} {value}{unit}" for name, value, unit in fields)
        )
