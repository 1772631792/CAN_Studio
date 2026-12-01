"""Main application window: trace, dashboard, scope and tool panels."""

from __future__ import annotations

import json
from pathlib import Path
import time

from PySide6.QtCore import QModelIndex, QSortFilterProxyModel, Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QCloseEvent, QFont, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QStatusBar,
    QTabBar,
    QTabWidget,
    QTableView,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core.bus import CanBackend, create_backend
from ..core.can_codec import (
    CanFrame,
    DIR_REPLAY,
    DIR_RX,
    DIR_TX,
    hex_bytes,
    parse_hex_bytes,
    parse_id_text,
)
from ..core.protocols import (
    DEVICE_COLORS,
    DM_CLEAR_ERROR,
    DM_DISABLE,
    DM_ENABLE,
    DM_SET_ZERO,
    MODEL_INFO,
    MODEL_ORDER,
    DecodedFrame,
    Device,
    Rig,
    default_rig,
    describe_control_frame,
    dm_special_frame,
    model_info,
)
from ..core.control import MODE_LABELS, PidGains, PidLoop, clamp, wrap_degrees
from ..core.recorder import Recorder, frame_time_text
from ..core.settings import Settings
from .composer import ComposerPanel
from .decode_panel import DecodePanel
from .device_panel import DevicePanel
from .icon import app_icon
from .pid_dialog import run_pid_dialog
from .record_panel import RecordPanel
from .styles import style_for
from .widgets import (
    BitMatrixWidget,
    HorizontalTextSideTabBar,
    LivePlotWidget,
    MotorCard,
)


class FrameFilter(QSortFilterProxyModel):
    """Search / direction / registered-device filters for the ID table."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._text = ""
        self._direction = ""
        self._only_devices = False

    def set_text(self, text: str) -> None:
        self._text = (text or "").strip().upper()
        self.invalidateFilter()

    def set_direction(self, direction: str) -> None:
        self._direction = direction or ""
        self.invalidateFilter()

    def set_only_devices(self, enabled: bool) -> None:
        self._only_devices = bool(enabled)
        self.invalidateFilter()

    def filterAcceptsRow(self, source_row, source_parent) -> bool:  # noqa: N802
        model = self.sourceModel()
        if model is None:
            return True
        if self._direction:
            direction = str(model.index(source_row, 2).data() or "")
            if direction != self._direction:
                return False
        if self._only_devices:
            known = model.index(source_row, 1).data(Qt.ItemDataRole.UserRole + 1)
            if not known:
                return False
        if self._text:
            haystack = " ".join(
                str(model.index(source_row, column).data() or "") for column in (0, 1, 6)
            ).upper()
            if self._text not in haystack:
                return False
        return True


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.settings = Settings()
        self.theme = self.settings.text("ui/theme", "light")
        self.rig = self._load_rig()
        self.backend: CanBackend | None = None
        self.backend_open = False

        self.states: dict[str, dict[str, float]] = {}
        self.last_seen: dict[str, float] = {}
        self.targets: dict[str, float] = {}
        self.cards: dict[str, MotorCard] = {}
        self._angle_total: dict[str, float] = {}
        self._prev_angle: dict[str, float] = {}
        self._pid_loops: dict[tuple[str, str], PidLoop] = {}
        self._demo_keys: set[str] = set()
        self._sim_guard = False
        self._detail_frame: CanFrame | None = None
        self._paused = False
        self._manual_stop = False

        self.control_active = False
        self.control_period = max(5, self.settings.number("control/period", 20))
        self._sync_tx = 0
        self._last_control_text = "—"
        self._last_ctrl_payloads: dict[int, bytes] = {}

        self._id_stats: dict[tuple, dict] = {}
        self._last_frames: dict[tuple, CanFrame] = {}
        self._row_index: dict[tuple, int] = {}
        self._dirty_keys: set[tuple] = set()

        self.rx_frames = 0
        self.tx_frames = 0
        self.error_frames = 0
        self.total_bits = 0
        self._health_last = time.monotonic()
        self._health_frames = 0
        self._health_bits = 0
        self.health_fps = 0.0
        self.health_load = 0.0

        self.recorder = Recorder()
        self._replay_frames: list[CanFrame] = []
        self._replay_index = 0
        self._replay_base_ts = 0.0
        self._replay_wall = 0.0
        self._replay_speed = 1.0
        self._replaying = False

        self._backend_kind = self.settings.text("bus/backend", "simulator")
        self._bitrate = self.settings.number("bus/bitrate", 1_000_000)
        self._interface = self.settings.text("bus/interface", "pcan")
        self._channel = self.settings.text("bus/channel", "")
        self._sample_point = self.settings.text("bus/sample_point", "87.5")
        self._active_view = self.settings.number("ui/view", 0)

        self.setWindowTitle("CAN Studio · 电机调试台")
        self.setWindowIcon(app_icon())
        self.resize(1380, 860)
        self.setMinimumSize(1120, 700)
        self._build_ui()
        self._apply_theme(save=False)
        self.device_panel.set_rig(self.rig)
        self._rebuild_cards()
        self._restore_window_state()
        self._update_backend_chip()
        self._set_connection_state(False, "未连接总线")

        self._ui_timer = QTimer(self)
        self._ui_timer.setInterval(120)
        self._ui_timer.timeout.connect(self._refresh_ui)
        self._ui_timer.start()

        self._health_timer = QTimer(self)
        self._health_timer.setInterval(1000)
        self._health_timer.timeout.connect(self._refresh_health)
        self._health_timer.start()

        self._control_timer = QTimer(self)
        self._control_timer.setInterval(self.control_period)
        self._control_timer.timeout.connect(self._control_tick)

        self._replay_timer = QTimer(self)
        self._replay_timer.setInterval(20)
        self._replay_timer.timeout.connect(self._replay_tick)

        self.recorder.state_changed.connect(lambda *_: self._refresh_record_panel())
        self.recorder.export_finished.connect(self._export_finished)
        self.recorder.export_failed.connect(self._export_failed)


    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        root = QWidget()
        root_layout = QVBoxLayout(root)
        root_layout.setContentsMargins(12, 10, 12, 8)
        root_layout.setSpacing(9)
        root_layout.addWidget(self._build_top_bar())

        self.body_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.body_splitter.setChildrenCollapsible(False)
        self.body_splitter.addWidget(self._build_workspace())
        self.body_splitter.addWidget(self._build_right_tabs())
        self.body_splitter.setStretchFactor(0, 1)
        self.body_splitter.setSizes([840, 520])
        root_layout.addWidget(self.body_splitter, 1)
        self.setCentralWidget(root)

        status = QStatusBar()
        status.setSizeGripEnabled(False)
        self.status_label = QLabel("就绪 · 在「设备」页添加电机并连接总线；没有硬件可点「模拟模式」试用")
        status.addWidget(self.status_label, 1)
        self.counter_label = QLabel("RX 0   TX 0")
        self.counter_label.setObjectName("muted")
        status.addPermanentWidget(self.counter_label)
        status.addPermanentWidget(QLabel("CAN 2.0B"))
        self.setStatusBar(status)

    def _build_top_bar(self) -> QWidget:
        bar = QFrame(objectName="topBar")
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(16, 10, 12, 10)
        layout.setSpacing(9)

        logo = QLabel()
        logo.setPixmap(app_icon().pixmap(40, 40))
        logo.setFixedSize(40, 40)
        logo.setToolTip("CAN Studio")
        layout.addWidget(logo)
        title_box = QVBoxLayout()
        title_box.setSpacing(0)
        title_box.addWidget(QLabel("CAN STUDIO", objectName="brand"))
        title_box.addWidget(QLabel("把 8 字节讲成人话的 CAN 调试台", objectName="muted"))
        layout.addLayout(title_box)
        layout.addStretch()

        self.backend_chip = QLabel("未连接")
        self.backend_chip.setObjectName("chipOffline")
        layout.addWidget(self.backend_chip)

        self.sim_button = QPushButton("模拟模式")
        self.sim_button.setCheckable(True)
        self.sim_button.setMinimumWidth(92)
        self.sim_button.setToolTip(
            "用内置模拟器驱动演示电机（4×M3508 + DM4310）试跑参数；\n"
            "退出模拟模式会断开总线并移除演示电机，真实设备不受影响"
        )
        self.sim_button.toggled.connect(self._sim_mode_toggled)
        layout.addWidget(self.sim_button)

        self.bitrate_combo = QComboBox()
        for text, value in (
            ("1 Mbit/s", 1_000_000),
            ("500 kbit/s", 500_000),
            ("250 kbit/s", 250_000),
            ("125 kbit/s", 125_000),
            ("100 kbit/s", 100_000),
        ):
            self.bitrate_combo.addItem(text, value)
        index = self.bitrate_combo.findData(self._bitrate)
        self.bitrate_combo.setCurrentIndex(index if index >= 0 else 0)
        self.bitrate_combo.setFixedWidth(112)
        self.bitrate_combo.setToolTip("总线波特率，修改后需重新连接")
        layout.addWidget(self.bitrate_combo)

        self.connect_button = QPushButton("连接总线", objectName="primary")
        self.connect_button.setMinimumWidth(104)
        self.connect_button.clicked.connect(self.toggle_connection)
        layout.addWidget(self.connect_button)

        return bar

    def _build_workspace(self) -> QWidget:
        panel = QFrame(objectName="panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        toolbar = QWidget()
        tools = QHBoxLayout(toolbar)
        tools.setContentsMargins(14, 9, 10, 9)
        tools.setSpacing(6)
        self.view_tabs = QTabBar(objectName="mainViewTabs")
        self.view_tabs.setDrawBase(False)
        self.view_tabs.setExpanding(False)
        self.view_tabs.setUsesScrollButtons(False)
        for label in ("实时帧流", "电机仪表", "实时波形"):
            self.view_tabs.addTab(label)
        self.view_tabs.setCurrentIndex(min(max(self._active_view, 0), 2))
        self.view_tabs.currentChanged.connect(self._switch_view)
        tools.addWidget(self.view_tabs)
        tools.addStretch()
        self.pause_button = QPushButton("暂停显示")
        self.pause_button.setCheckable(True)
        self.pause_button.toggled.connect(self._toggle_pause)
        tools.addWidget(self.pause_button)
        clear_button = QPushButton("清空", objectName="danger")
        clear_button.clicked.connect(self.clear_view_data)
        tools.addWidget(clear_button)
        layout.addWidget(toolbar)

        self.views = QStackedWidget()
        self.views.addWidget(self._build_frame_view())
        self.views.addWidget(self._build_dashboard_view())
        self.views.addWidget(self._build_waveform_view())
        self.views.setCurrentIndex(self.view_tabs.currentIndex())
        layout.addWidget(self.views, 1)
        return panel

    def _setup_table(self, table: QTableView, stretch_columns: tuple[int, ...]) -> None:
        table.setAlternatingRowColors(True)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setShowGrid(False)
        table.verticalHeader().hide()
        table.verticalHeader().setDefaultSectionSize(34)
        table.setWordWrap(False)
        header = table.horizontalHeader()
        header.setHighlightSections(False)
        for column in stretch_columns:
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        table_font = QFont(table.font())
        table_font.setPointSize(max(12, table_font.pointSize()))
        table.setFont(table_font)

    def _build_frame_view(self) -> QWidget:
        page = QWidget()
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(10, 8, 10, 10)
        page_layout.setSpacing(6)
        page_layout.addWidget(self._build_metric_strip())

        filters = QWidget()
        filter_row = QHBoxLayout(filters)
        filter_row.setContentsMargins(4, 0, 4, 0)
        filter_row.setSpacing(7)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("搜索 ID / 设备 / 数据")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setMinimumWidth(210)
        self.search_edit.textChanged.connect(self._apply_filters)
        filter_row.addWidget(self.search_edit, 1)
        self.direction_combo = QComboBox()
        self.direction_combo.addItem("全部方向", "")
        self.direction_combo.addItem("接收 RX", DIR_RX)
        self.direction_combo.addItem("发送 TX", DIR_TX)
        self.direction_combo.addItem("回放", DIR_REPLAY)
        self.direction_combo.currentIndexChanged.connect(self._apply_filters)
        filter_row.addWidget(self.direction_combo)
        self.only_devices_check = QCheckBox("只看设备")
        self.only_devices_check.toggled.connect(self._apply_filters)
        filter_row.addWidget(self.only_devices_check)
        filter_row.addWidget(QLabel("每个 ID 一行 · 只更新数值", objectName="hint"))
        page_layout.addWidget(filters)

        self.frame_splitter = QSplitter(Qt.Orientation.Vertical)
        self.frame_splitter.setChildrenCollapsible(False)

        self.frame_model = QStandardItemModel(0, 8, self)
        self.frame_model.setHorizontalHeaderLabels(
            ["ID", "设备 / 名称", "方向", "帧率", "周期", "数量", "最近数据", "时间"]
        )
        self.frame_proxy = FrameFilter(self)
        self.frame_proxy.setSourceModel(self.frame_model)
        self.frame_table = QTableView()
        self.frame_table.setModel(self.frame_proxy)
        self._setup_table(self.frame_table, (1,))
        for column, width in enumerate((82, 0, 54, 76, 80, 72, 198, 108)):
            if width:
                self.frame_table.setColumnWidth(column, width)
        self.frame_table.setToolTip("同一 ID 只保留一行，收到新帧就地更新数值，不追加、不滚动")
        self.frame_table.selectionModel().selectionChanged.connect(self._show_selected_row)
        self.frame_splitter.addWidget(self.frame_table)

        detail = QWidget()
        detail_layout = QVBoxLayout(detail)
        detail_layout.setContentsMargins(12, 6, 12, 8)
        detail_layout.setSpacing(5)
        head = QHBoxLayout()
        self.detail_title = QLabel("帧详情", objectName="sectionTitle")
        head.addWidget(self.detail_title)
        self.detail_subtitle = QLabel("点一行查看该 ID 的最新解码与位分布", objectName="muted")
        head.addWidget(self.detail_subtitle)
        head.addStretch()
        self.copy_button = QPushButton("复制到发送器")
        self.copy_button.setEnabled(False)
        self.copy_button.clicked.connect(self._copy_frame_to_composer)
        head.addWidget(self.copy_button)
        self.filter_id_button = QPushButton("只看此 ID")
        self.filter_id_button.setEnabled(False)
        self.filter_id_button.clicked.connect(self._filter_detail_id)
        head.addWidget(self.filter_id_button)
        self.register_button = QPushButton("登记为设备")
        self.register_button.setEnabled(False)
        self.register_button.clicked.connect(self._register_detail_device)
        head.addWidget(self.register_button)
        detail_layout.addLayout(head)

        content = QHBoxLayout()
        content.setSpacing(12)
        self.detail_tree = QTreeWidget()
        self.detail_tree.setColumnCount(2)
        self.detail_tree.setHeaderLabels(["字段", "值"])
        self.detail_tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.detail_tree.header().resizeSection(0, 108)
        self.detail_tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.detail_tree.setRootIsDecorated(False)
        self.detail_tree.setAlternatingRowColors(True)
        self.detail_tree.setMinimumWidth(230)
        self.detail_tree.setMaximumWidth(360)
        content.addWidget(self.detail_tree)
        self.bit_matrix = BitMatrixWidget()
        content.addWidget(self.bit_matrix, 1)
        side = QVBoxLayout()
        side.setSpacing(4)
        side.addWidget(QLabel("原始数据", objectName="muted"))
        self.detail_raw = QLabel("—")
        self.detail_raw.setObjectName("mono")
        self.detail_raw.setWordWrap(True)
        self.detail_raw.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        side.addWidget(self.detail_raw)
        self.detail_meta = QLabel("")
        self.detail_meta.setObjectName("hint")
        self.detail_meta.setWordWrap(True)
        side.addWidget(self.detail_meta)
        side.addStretch()
        content.addLayout(side, 1)
        detail_layout.addLayout(content)
        self.frame_splitter.addWidget(detail)
        self.frame_splitter.setStretchFactor(0, 3)
        self.frame_splitter.setStretchFactor(1, 2)
        self.frame_splitter.setSizes([420, 250])
        page_layout.addWidget(self.frame_splitter, 1)
        return page

    def _build_dashboard_view(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(14, 12, 14, 14)
        layout.setSpacing(8)
        header = QHBoxLayout()
        title_box = QVBoxLayout()
        title_box.setSpacing(1)
        title_box.addWidget(QLabel("电机仪表盘", objectName="sectionTitle"))
        title_box.addWidget(
            QLabel("拖动卡片滑块设定目标，启动控制后按周期下发；反馈实时回填", objectName="muted")
        )
        header.addLayout(title_box)
        header.addStretch()
        self.control_chip = QLabel("控制停止")
        self.control_chip.setObjectName("chipOffline")
        header.addWidget(self.control_chip)
        self.dashboard_control_button = QPushButton("启动控制")
        self.dashboard_control_button.setCheckable(True)
        self.dashboard_control_button.setObjectName("accent")
        self.dashboard_control_button.toggled.connect(self._dashboard_control_toggled)
        header.addWidget(self.dashboard_control_button)
        self.dashboard_stop_button = QPushButton("急停", objectName="danger")
        self.dashboard_stop_button.clicked.connect(self.emergency_stop)
        header.addWidget(self.dashboard_stop_button)
        layout.addLayout(header)

        self.card_scroll = QScrollArea()
        self.card_scroll.setWidgetResizable(True)
        self.card_scroll.setFrameShape(QFrame.Shape.NoFrame)
        container = QWidget()
        self.card_grid = QGridLayout(container)
        self.card_grid.setContentsMargins(0, 2, 6, 2)
        self.card_grid.setSpacing(12)
        self.card_scroll.setWidget(container)
        layout.addWidget(self.card_scroll, 1)
        self.dashboard_hint = QLabel(
            "未登记设备。右侧「设备」页添加 M3508 / GM6020 / 达妙电机，或连接模拟器自动体验。",
            objectName="hint",
        )
        layout.addWidget(self.dashboard_hint)
        return page

    def _build_waveform_view(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(14, 12, 14, 14)
        layout.setSpacing(8)
        header = QHBoxLayout()
        title_box = QVBoxLayout()
        title_box.setSpacing(1)
        title_box.addWidget(QLabel("实时波形", objectName="sectionTitle"))
        title_box.addWidget(
            QLabel("点击图例显隐通道 · 滚轮缩放 · 拖拽回看 · 双击复位", objectName="muted")
        )
        header.addLayout(title_box)
        header.addStretch()
        reset_button = QPushButton("适应视图")
        reset_button.clicked.connect(lambda: self.plot.reset_view())
        header.addWidget(reset_button)
        clear_button = QPushButton("清空波形")
        clear_button.clicked.connect(lambda: self.plot.clear())
        header.addWidget(clear_button)
        layout.addLayout(header)
        self.plot = LivePlotWidget()
        saved = self.settings.document("ui/plot", None)
        if isinstance(saved, dict):
            self.plot.restore_view_state(saved)
        layout.addWidget(self.plot, 1)
        footer = QHBoxLayout()
        self.plot_state = QLabel("横向 1.00×  ·  纵向 1.00×  ·  最新", objectName="muted")
        self.plot.viewport_changed.connect(self.plot_state.setText)
        footer.addWidget(self.plot_state)
        footer.addStretch()
        footer.addWidget(
            QLabel("暂停后悬停查看点值 · Ctrl+滚轮纵向缩放 · 仅保留最近 5000 点", objectName="hint")
        )
        layout.addLayout(footer)
        return page

    def _build_metric_strip(self) -> QWidget:
        strip = QFrame(objectName="statusCard")
        row = QHBoxLayout(strip)
        row.setContentsMargins(16, 5, 16, 5)
        row.setSpacing(8)
        self.health_values: dict[str, QLabel] = {}
        for key, title, color, tip in (
            ("fps", "帧率", "#39d9c1", "每秒帧数，每秒刷新一次"),
            ("load", "负载", "#67a9ff", "按经典帧 47 + 8×DLC 位并计入填充位估算"),
            ("online", "在线设备", "#77e29a", "最近 2 秒内有过反馈的设备"),
            ("errors", "错误帧", "#ff7185", "后端报告的收发错误累计"),
        ):
            if self.health_values:
                row.addSpacing(14)
            caption = QLabel(title, objectName="muted")
            caption.setToolTip(tip)
            row.addWidget(caption)
            value = QLabel("0", objectName="cardValue")
            value.setStyleSheet(f"color:{color}")
            value.setMinimumWidth(44)
            value.setToolTip(tip)
            self.health_values[key] = value
            row.addWidget(value)
        row.addStretch()
        return strip

    def _scroll_wrap(self, widget: QWidget) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(widget)
        return scroll

    def _build_right_tabs(self) -> QWidget:
        self.right_tabs = QTabWidget(objectName="sideTabs")
        self.right_tabs.setTabBar(HorizontalTextSideTabBar())
        self.right_tabs.setTabPosition(QTabWidget.TabPosition.East)
        self.right_tabs.setMinimumWidth(490)
        self.right_tabs.setMaximumWidth(660)

        self.device_panel = DevicePanel()
        self.device_panel.period_spin.blockSignals(True)
        self.device_panel.period_spin.setValue(self.control_period)
        self.device_panel.period_spin.blockSignals(False)
        self.device_panel.add_requested.connect(self._add_device_dialog)
        self.device_panel.remove_requested.connect(self._remove_device)
        self.device_panel.control_toggled.connect(self._toggle_control)
        self.device_panel.emergency_requested.connect(self.emergency_stop)
        self.device_panel.zero_requested.connect(self.zero_all_targets)
        self.device_panel.special_requested.connect(self._send_dm_special)
        self.device_panel.period_changed.connect(self._control_period_changed)
        self.device_panel.selection_changed.connect(self._device_selected)
        self.right_tabs.addTab(self._scroll_wrap(self.device_panel), "设备")

        self.composer_panel = ComposerPanel()
        self.composer_panel.set_rig(self.rig)
        self.composer_panel.send_requested.connect(self._send_composer_frame)
        self.composer_panel.periodic_changed.connect(self._composer_periodic_changed)

        self.decode_panel = DecodePanel()
        self.decode_panel.set_rules(self.rig.rules)
        self.decode_panel.rules_changed.connect(self._rules_changed)
        self.right_tabs.addTab(self._build_custom_tab(), "自定义帧")

        self.record_panel = RecordPanel()
        self.record_panel.record_toggled.connect(self._toggle_recording)
        self.record_panel.export_requested.connect(self._export_recording)
        self.record_panel.clear_requested.connect(self._clear_recording)
        self.record_panel.replay_requested.connect(self._start_replay)
        self.record_panel.replay_stop_requested.connect(self._stop_replay)
        self.right_tabs.addTab(self._scroll_wrap(self.record_panel), "录制")

        self.right_tabs.addTab(self._scroll_wrap(self._build_settings_tab()), "设置")
        self.right_tabs.setCurrentIndex(0)
        return self.right_tabs

    def _build_custom_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        head = QHBoxLayout()
        head.setContentsMargins(14, 12, 14, 4)
        head.setSpacing(8)
        self.custom_tabs = QTabBar(objectName="mainViewTabs")
        self.custom_tabs.setDrawBase(False)
        self.custom_tabs.setExpanding(False)
        self.custom_tabs.setUsesScrollButtons(False)
        self.custom_tabs.addTab("发送")
        self.custom_tabs.addTab("解析")
        self.custom_tabs.currentChanged.connect(self._custom_tab_changed)
        head.addWidget(self.custom_tabs)
        head.addStretch()
        layout.addLayout(head)

        self.custom_stack = QStackedWidget()
        self.custom_stack.addWidget(self._scroll_wrap(self.composer_panel))
        self.custom_stack.addWidget(self._scroll_wrap(self.decode_panel))
        layout.addWidget(self.custom_stack, 1)
        return page

    def _custom_tab_changed(self, index: int) -> None:
        self.custom_stack.setCurrentIndex(index)

    def _open_custom_tab(self, index: int) -> None:
        self.right_tabs.setCurrentIndex(1)
        self.custom_tabs.setCurrentIndex(index)

    def _build_settings_tab(self) -> QWidget:
        page = QWidget()
        page.setMinimumWidth(300)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)
        layout.addWidget(QLabel("外观", objectName="sectionTitle"))
        theme_form = QFormLayout()
        theme_form.setSpacing(6)
        self.theme_combo = QComboBox()
        self.theme_combo.addItem("明亮", "light")
        self.theme_combo.addItem("深色", "dark")
        index = self.theme_combo.findData(self.theme)
        self.theme_combo.setCurrentIndex(index if index >= 0 else 0)
        self.theme_combo.currentIndexChanged.connect(self._theme_changed)
        theme_form.addRow("主题", self.theme_combo)
        layout.addLayout(theme_form)

        layout.addWidget(QLabel("总线后端", objectName="sectionTitle"))
        backend_form = QFormLayout()
        backend_form.setSpacing(6)
        self.backend_combo = QComboBox()
        self.backend_combo.addItem("内置模拟器（无需硬件）", "simulator")
        self.backend_combo.addItem("硬件适配器（python-can）", "python-can")
        index = self.backend_combo.findData(self._backend_kind)
        self.backend_combo.setCurrentIndex(index if index >= 0 else 0)
        backend_form.addRow("后端", self.backend_combo)

        self.interface_combo = QComboBox()
        for name in ("pcan", "kvaser", "vector", "slcan", "socketcan", "ixxat", "usb2can"):
            self.interface_combo.addItem(name, name)
        index = self.interface_combo.findData(self._interface)
        self.interface_combo.setCurrentIndex(index if index >= 0 else 0)
        self.interface_combo.currentIndexChanged.connect(self._interface_changed)
        backend_form.addRow("驱动接口", self.interface_combo)

        self.channel_edit = QLineEdit(self._channel)
        self.channel_edit.setPlaceholderText("PCAN_USBBUS1 / can0 / COM3")
        backend_form.addRow("通道", self.channel_edit)

        self.sample_point_spin = QDoubleSpinBox()
        self.sample_point_spin.setRange(0.0, 100.0)
        self.sample_point_spin.setDecimals(1)
        self.sample_point_spin.setSuffix(" %")
        self.sample_point_spin.setValue(float(self._sample_point or 87.5))
        backend_form.addRow("采样点", self.sample_point_spin)
        layout.addLayout(backend_form)

        apply_row = QHBoxLayout()
        self.apply_backend_button = QPushButton("应用并重连")
        self.apply_backend_button.clicked.connect(self._apply_backend_settings)
        apply_row.addWidget(self.apply_backend_button, 1)
        layout.addLayout(apply_row)
        self.backend_hint = QLabel("", objectName="hint")
        self.backend_hint.setWordWrap(True)
        layout.addWidget(self.backend_hint)
        self._refresh_backend_hint()

        layout.addWidget(QLabel("工程配置", objectName="sectionTitle"))
        project_row = QHBoxLayout()
        export_button = QPushButton("导出 JSON")
        export_button.clicked.connect(self._export_project)
        project_row.addWidget(export_button)
        import_button = QPushButton("导入 JSON")
        import_button.clicked.connect(self._import_project)
        project_row.addWidget(import_button)
        layout.addLayout(project_row)
        restore_button = QPushButton("恢复演示设备")
        restore_button.clicked.connect(self._restore_default_rig)
        layout.addWidget(restore_button)
        project_hint = QLabel(
            "JSON 含设备库与解析规则，可直接交给 AI 修改；导入不会自动连接或启动控制。",
            objectName="hint",
        )
        project_hint.setWordWrap(True)
        layout.addWidget(project_hint)

        tips = QFrame(objectName="composerCard")
        tips_layout = QVBoxLayout(tips)
        tips_layout.setContentsMargins(12, 10, 12, 10)
        tips_layout.setSpacing(5)
        tips_layout.addWidget(QLabel("上手三步", objectName="muted"))
        for text in (
            "1. 到「设备」页点「添加设备」，选型号即完成协议登记。",
            "2. 连接总线；没有硬件就点顶部「模拟模式」，演示电机会自动就位。",
            "3. 拖卡片滑块设目标并「启动控制」，帧率与负载常驻在帧流顶部。",
        ):
            label = QLabel(text, objectName="hint")
            label.setWordWrap(True)
            tips_layout.addWidget(label)
        layout.addWidget(tips)
        layout.addStretch()
        return page

    # ==================================================================
    # Part 2 handlers are implemented below.
    # ==================================================================
    # ------------------------------------------------------------------
    # Rig / preferences
    # ------------------------------------------------------------------
    def _load_rig(self) -> Rig:
        document = self.settings.document("rig/document", None)
        if isinstance(document, dict) and isinstance(document.get("devices"), list):
            try:
                rig = Rig()
                rig.load_document(document)
                if rig.devices or rig.rules:
                    return rig
            except (TypeError, ValueError):
                pass
        # A fresh install is a real-hardware tool: no demo motors until the
        # user adds devices or switches on 模拟模式.
        return Rig()

    def _save_rig(self) -> None:
        document = self.rig.to_document()
        if self._demo_keys:
            document["devices"] = [
                item for item in document["devices"] if item.get("key") not in self._demo_keys
            ]
        self.settings.set_document("rig/document", document)

    def _after_rig_change(self) -> None:
        self._save_rig()
        self.device_panel.set_rig(self.rig)
        self.composer_panel.set_rig(self.rig)
        self._rebuild_cards()
        self.plot.clear_all_series()
        self._clear_frame_rows()
        self._id_stats.clear()
        self._last_frames.clear()
        for key in list(self.states):
            if self.rig.get(key) is None:
                self.states.pop(key, None)
                self.last_seen.pop(key, None)
                self.targets.pop(key, None)
                self._angle_total.pop(key, None)
                self._prev_angle.pop(key, None)
        for loop_key in list(self._pid_loops):
            if self.rig.get(loop_key[0]) is None:
                self._pid_loops.pop(loop_key, None)

    def _apply_rig(self, rig: Rig) -> None:
        self._stop_control(send_stop=False)
        self.composer_panel.stop_periodic()
        self.rig = rig
        self.states.clear()
        self.last_seen.clear()
        self.targets.clear()
        self.decode_panel.set_rules(rig.rules)
        self._after_rig_change()
        self.status_label.setText("工程配置已应用 · 总线保持断开")

    # ------------------------------------------------------------------
    # View helpers
    # ------------------------------------------------------------------
    def _switch_view(self, index: int) -> None:
        self.views.setCurrentIndex(index)
        self.settings.set("ui/view", index)
        if index == 2:
            self.plot.update()

    def _apply_filters(self, *_args) -> None:
        self.frame_proxy.set_text(self.search_edit.text())
        self.frame_proxy.set_direction(self.direction_combo.currentData() or "")
        self.frame_proxy.set_only_devices(self.only_devices_check.isChecked())

    def _direction_color(self, direction: str) -> str:
        if direction == DIR_TX:
            return "#1b6fb0" if self.theme == "light" else "#7cc4ff"
        if direction == DIR_REPLAY:
            return "#8b5cf6" if self.theme == "light" else "#b79cff"
        return "#0b8a72" if self.theme == "light" else "#46dcae"

    def _decode(self, frame: CanFrame) -> DecodedFrame:
        if frame.direction == DIR_TX:
            title = "发送帧"
            if frame.can_id in (0x200, 0x1FF, 0x2FF):
                title = "电机组控帧"
            else:
                device = self.rig.dm_for_control(frame.can_id)
                if device is not None:
                    if frame.data[:7] == b"\xff" * 7:
                        title = "达妙特殊帧"
                    else:
                        title = "DM MIT 控制帧"
            return DecodedFrame(
                title=title,
                subtitle="本机发送",
                fields=[
                    ("ID", f"0x{frame.can_id:X}", ""),
                    ("长度", f"{frame.dlc} 字节", ""),
                    ("数据", frame.data_hex or "—", ""),
                ],
                summary=describe_control_frame(frame, self.rig),
                family="tx",
            )
        return self.rig.decode(frame)

    # ------------------------------------------------------------------
    # Frame pipeline
    # ------------------------------------------------------------------
    def _on_frames(self, frames) -> None:
        frames = list(frames or [])
        if not frames:
            return
        now = time.time()
        recorded: list[CanFrame] = []
        for frame in frames:
            key = (frame.direction, frame.can_id, frame.extended)
            self._record_stats(frame, key)
            self._last_frames[key] = frame
            self.total_bits += frame.bits
            self._health_frames += 1
            self._health_bits += frame.bits
            if frame.direction == DIR_RX:
                self.rx_frames += 1
            elif frame.direction == DIR_TX:
                self.tx_frames += 1
            if frame.error:
                self.error_frames += 1
            if frame.direction != DIR_REPLAY:
                recorded.append(frame)

            decoded = self._decode(frame)
            entry = self._id_stats.get(key)
            if entry is not None:
                entry["decoded"] = decoded
            self._dirty_keys.add(key)
            if decoded.device_key and frame.direction != DIR_TX:
                self.states[decoded.device_key] = dict(decoded.metrics)
                self.last_seen[decoded.device_key] = now
                device = self.rig.get(decoded.device_key)
                if device is not None and not device.is_dm:
                    angle = decoded.metrics.get("angle_deg")
                    if angle is not None:
                        previous = self._prev_angle.get(decoded.device_key)
                        if previous is None:
                            self._angle_total[decoded.device_key] = float(angle)
                        else:
                            self._angle_total[decoded.device_key] = self._angle_total.get(
                                decoded.device_key, float(previous)
                            ) + wrap_degrees(float(previous), float(angle))
                        self._prev_angle[decoded.device_key] = float(angle)
                if (
                    device is not None
                    and device.is_dm
                    and decoded.device_key not in self.targets
                ):
                    self.targets[decoded.device_key] = decoded.metrics.get(
                        "position_rad", 0.0
                    )
            if not self._paused and frame.direction != DIR_TX:
                self._feed_plot(decoded)
        if recorded and self.recorder.recording:
            self.recorder.add(recorded)

    def _record_stats(self, frame: CanFrame, key: tuple) -> None:
        entry = self._id_stats.get(key)
        if entry is None:
            if len(self._id_stats) > 600:
                return
            entry = {
                "count": 0,
                "first": frame.timestamp,
                "last": frame.timestamp,
                "period": 0.0,
                "frame": frame,
            }
            self._id_stats[key] = entry
        gap = frame.timestamp - entry["last"]
        if 0 < gap < 5.0:
            entry["period"] = gap if entry["period"] <= 0 else entry["period"] * 0.85 + gap * 0.15
        elif gap >= 5.0:
            entry["period"] = 0.0
        entry["count"] += 1
        entry["last"] = frame.timestamp
        entry["frame"] = frame

    def _feed_plot(self, decoded: DecodedFrame) -> None:
        if not decoded.device_key:
            return
        device = self.rig.get(decoded.device_key)
        if device is None or not decoded.metrics:
            return
        secondary = QColor(device.color).lighter(145).name()
        if device.is_dm:
            self._plot_sample(
                f"{device.name} · 位置", decoded.metrics.get("position_rad", 0.0), device.color, True
            )
            self._plot_sample(
                f"{device.name} · 速度",
                decoded.metrics.get("velocity_rad_s", 0.0),
                secondary,
                False,
            )
        else:
            self._plot_sample(
                f"{device.name} · 转速", decoded.metrics.get("speed_rpm", 0.0), device.color, True
            )
            self._plot_sample(
                f"{device.name} · 电流",
                decoded.metrics.get("current_a", 0.0),
                secondary,
                False,
            )

    def _plot_sample(self, name: str, value: float, color: str, visible: bool) -> None:
        if name not in self.plot.series_names():
            self.plot.register_series(name, color, visible=visible)
        self.plot.add_sample(name, value, color)

    def _create_row(self, key: tuple, entry: dict) -> int | None:
        if len(self._row_index) >= 400:
            return None
        frame = entry["frame"]
        decoded = entry.get("decoded") or self._decode(frame)
        mono_color = "#9fb2c8" if self.theme == "dark" else "#4a5a70"
        device = self.rig.get(decoded.device_key) if decoded.device_key else None
        id_color = (
            device.color
            if device
            else ("#8b5cf6" if frame.direction == DIR_REPLAY else mono_color)
        )
        items = [QStandardItem("") for _ in range(8)]
        for item in items:
            item.setEditable(False)
        items[0].setText(
            f"0x{frame.can_id:08X}" if frame.extended else f"0x{frame.can_id:03X}"
        )
        items[1].setText(decoded.title)
        items[2].setText(frame.direction)
        mono = QFont("Cascadia Mono", 10)
        items[0].setFont(mono)
        items[0].setForeground(QBrush(QColor(id_color)))
        items[0].setData(frame, Qt.ItemDataRole.UserRole)
        items[0].setToolTip("按方向 + ID 一行；数值随后续帧就地更新")
        items[1].setForeground(QBrush(QColor(id_color)))
        items[1].setToolTip(decoded.subtitle)
        items[1].setData(bool(decoded.device_key), Qt.ItemDataRole.UserRole + 1)
        items[2].setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        items[2].setForeground(QBrush(QColor(self._direction_color(frame.direction))))
        for column in (3, 4, 5):
            items[column].setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        items[6].setFont(mono)
        items[6].setForeground(QBrush(QColor(mono_color)))
        items[7].setFont(mono)
        items[7].setForeground(QBrush(QColor(mono_color)))
        self.frame_model.appendRow(items)
        row = self.frame_model.rowCount() - 1
        self._row_index[key] = row
        return row

    @staticmethod
    def _set_cell(item: QStandardItem | None, text: str) -> None:
        # Only touch the model when the text really changed: rewriting the same
        # string on every frame made the row repaint and flicker.
        if item is not None and item.text() != text:
            item.setText(text)

    def _refresh_frame_rows(self) -> None:
        """Apply pending frames to their rows in place (no append, no re-sort)."""
        if not self._dirty_keys:
            return
        keys = list(self._dirty_keys)
        self._dirty_keys.clear()
        if self._paused:
            self._dirty_keys.update(keys)
            return
        model = self.frame_model
        table = self.frame_table
        selection = table.selectionModel()
        detail_row = -1
        if selection is not None:
            rows = selection.selectedRows()
            if rows:
                detail_row = self.frame_proxy.mapToSource(rows[0]).row()
        table.setUpdatesEnabled(False)
        try:
            for key in keys:
                entry = self._id_stats.get(key)
                if entry is None:
                    continue
                row = self._row_index.get(key)
                if row is None:
                    row = self._create_row(key, entry)
                    if row is None:
                        continue
                frame = entry["frame"]
                period = float(entry["period"])
                self._set_cell(model.item(row, 3), f"{1.0 / period:.1f} Hz" if period > 0 else "—")
                self._set_cell(
                    model.item(row, 4), f"{period * 1000.0:.1f} ms" if period > 0 else "—"
                )
                self._set_cell(model.item(row, 5), f"{entry['count']:,}")
                self._set_cell(model.item(row, 6), frame.data_hex or "—")
                self._set_cell(model.item(row, 7), frame_time_text(frame))
                if row == detail_row and frame is not self._detail_frame:
                    self._show_frame_detail(frame)
        finally:
            table.setUpdatesEnabled(True)
            table.viewport().update()

    # ------------------------------------------------------------------
    # Detail panel
    # ------------------------------------------------------------------
    def _show_selected_row(self, *_args) -> None:
        selection = self.frame_table.selectionModel()
        if selection is None:
            return
        rows = selection.selectedRows()
        if not rows:
            return
        source = self.frame_proxy.mapToSource(rows[0])
        item = self.frame_model.item(source.row(), 0)
        if item is None:
            return
        frame = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(frame, CanFrame):
            self._show_frame_detail(frame)

    def _show_frame_detail(self, frame: CanFrame) -> None:
        decoded = self._decode(frame)
        self._detail_frame = frame
        self.detail_title.setText(decoded.title)
        direction_text = {DIR_RX: "接收", DIR_TX: "发送", DIR_REPLAY: "回放"}.get(
            frame.direction, frame.direction
        )
        subtitle = (
            f"{direction_text} · 0x{frame.can_id:03X} · {frame.dlc} 字节 · "
            f"{frame_time_text(frame)}"
        )
        self.detail_subtitle.setText(subtitle)
        self.detail_subtitle.setToolTip(decoded.subtitle)

        self.detail_tree.clear()
        value_font = QFont("Cascadia Mono", 10)
        for name, value, unit in decoded.fields:
            text = f"{value} {unit}".strip() if unit else str(value)
            item = QTreeWidgetItem([str(name), text])
            item.setFont(1, value_font)
            self.detail_tree.addTopLevelItem(item)
        if not decoded.fields:
            self.detail_tree.addTopLevelItem(QTreeWidgetItem(["数据", frame.data_hex or "空帧"]))

        self.bit_matrix.set_data(frame.data)
        self.detail_raw.setText(frame.data_hex or "（空帧）")
        self.detail_meta.setText(
            f"ID 0x{frame.can_id:X} · "
            f"{'扩展帧' if frame.extended else '标准帧'} · DLC {frame.dlc} · "
            f"约 {frame.bits} 位"
        )
        self.copy_button.setEnabled(True)
        self.filter_id_button.setEnabled(True)
        registerable = (
            decoded.device_key is None
            and frame.direction != DIR_TX
            and not frame.extended
            and (0x201 <= frame.can_id <= 0x20B or frame.can_id <= 0x7F)
        )
        self.register_button.setEnabled(registerable)

    def _copy_frame_to_composer(self) -> None:
        if self._detail_frame is None:
            return
        frame = self._detail_frame
        self._open_custom_tab(0)
        self.composer_panel.mode_combo.setCurrentIndex(3)
        self.composer_panel.raw_id.setText(f"{frame.can_id:X}")
        self.composer_panel.raw_extended.setChecked(frame.extended)
        self.composer_panel.raw_data.setText(frame.data_hex)

    def _filter_detail_id(self) -> None:
        if self._detail_frame is None:
            return
        self.direction_combo.setCurrentIndex(0)
        self.search_edit.setText(f"{self._detail_frame.can_id:03X}")
        self.view_tabs.setCurrentIndex(0)

    def _register_detail_device(self) -> None:
        frame = self._detail_frame
        if frame is None:
            return
        if 0x201 <= frame.can_id <= 0x20B:
            suggest_can = frame.can_id - 0x200
            suggest_feedback = frame.can_id
            suggest_model = "m3508"
        elif frame.can_id <= 0x7F:
            suggest_can = frame.can_id
            suggest_feedback = frame.can_id
            suggest_model = "dm4310"
        else:
            suggest_can = frame.can_id
            suggest_feedback = frame.can_id
            suggest_model = "m3508"
        self._open_device_dialog(
            suggest_can_id=suggest_can,
            suggest_feedback_id=suggest_feedback,
            suggest_model=suggest_model,
        )

    # ------------------------------------------------------------------
    # Periodic UI refresh
    # ------------------------------------------------------------------
    def _refresh_ui(self) -> None:
        now = time.time()
        online = {key for key, seen in self.last_seen.items() if now - seen <= 1.2}
        self.online = online
        for key, card in self.cards.items():
            state = self.states.get(key)
            if state and key in online:
                card.update_state(state, True, int(state.get("error", 0)))
            else:
                card.mark_offline()
        self.device_panel.update_states(self.states, self.targets, online)
        self._refresh_frame_rows()
        self._refresh_record_panel()
        self._update_control_chip()
        self.dashboard_stop_button.setEnabled(self.backend_open or self.control_active)
        self.counter_label.setText(f"RX {self.rx_frames:,}   TX {self.tx_frames:,}")

    def _refresh_health(self) -> None:
        now = time.monotonic()
        elapsed = max(0.001, now - self._health_last)
        self.health_fps = self._health_frames / elapsed
        bitrate = int(self.bitrate_combo.currentData() or 1_000_000)
        self.health_load = self._health_bits / elapsed / bitrate * 100.0
        self._health_last = now
        self._health_frames = 0
        self._health_bits = 0

        self.health_values["fps"].setText(f"{self.health_fps:,.0f}")
        self.health_values["load"].setText(f"{self.health_load:.1f} %")
        self.health_values["online"].setText(str(len(self.online)))
        self.health_values["errors"].setText(str(self.error_frames))

    def _refresh_record_panel(self) -> None:
        recording = self.recorder.recording
        count = self.recorder.count
        frames = self.recorder.frames
        if recording and self.recorder.started_at:
            seconds = max(0.0, time.time() - self.recorder.started_at)
        elif frames:
            seconds = max(0.0, frames[-1].timestamp - frames[0].timestamp)
        else:
            seconds = 0.0
        duration = f"{int(seconds) // 60:02d}:{int(seconds) % 60:02d}"
        self.record_panel.set_status(recording, count, duration, self._replaying)

    # ------------------------------------------------------------------
    # Dashboard cards
    # ------------------------------------------------------------------
    def _rebuild_cards(self) -> None:
        while self.card_grid.count():
            item = self.card_grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self.cards.clear()
        if not self.rig.devices:
            label = QLabel(
                "还没有登记设备。\n在右侧「设备」页添加自己的电机（M3508 / M2006 / GM6020 / 达妙），\n"
                "或点右上角「模拟模式」用演示电机试跑参数。",
                objectName="muted",
            )
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.card_grid.addWidget(label, 0, 0, 1, 2)
            self.dashboard_hint.setText(
                "提示：设备入库后仪表盘自动生成，控制模式与 PID 在卡片上设置。"
            )
            return
        for index, device in enumerate(self.rig.devices):
            card = MotorCard(device)
            card.target_changed.connect(self._card_target_changed)
            card.mode_changed.connect(self._card_mode_changed)
            card.pid_requested.connect(self._card_pid_requested)
            target = self.targets.get(device.key)
            if target is not None:
                card.set_target(target)
            self.cards[device.key] = card
            self.card_grid.addWidget(card, index // 2, index % 2)
        self.card_grid.setColumnStretch(0, 1)
        self.card_grid.setColumnStretch(1, 1)
        self.card_grid.setRowStretch((len(self.rig.devices) + 1) // 2, 1)
        self.dashboard_hint.setText(
            f"已登记 {len(self.rig.devices)} 台设备 · 每张卡片可选直控 / 速度环 / 位置环 · "
            f"启动控制后按 {self.control_period} ms 周期下发"
        )

    def _card_target_changed(self, key: str, value: float) -> None:
        self.targets[key] = value

    def _card_mode_changed(self, key: str, mode: str) -> None:
        device = self.rig.get(key)
        if device is None:
            return
        mode = device.set_control_mode(mode)
        if mode == "position":
            self.targets[key] = round(self._current_angle(key), 1)
        else:
            self.targets[key] = 0.0
        card = self.cards.get(key)
        if card is not None:
            card.set_target(self.targets[key])
        self._reset_loops(key)
        self._save_rig()
        self.status_label.setText(
            f"{device.name} 切换为{MODE_LABELS.get(mode, mode)} · 目标单位 {device.target_unit()}"
        )

    def _card_pid_requested(self, key: str) -> None:
        device = self.rig.get(key)
        if device is None:
            return
        if not run_pid_dialog(device, self):
            return
        self._reset_loops(key)
        card = self.cards.get(key)
        if card is not None:
            card.apply_mode()
        self._save_rig()
        self.status_label.setText(
            f"{device.name} 控制参数已更新 · {MODE_LABELS.get(device.control_mode, device.control_mode)}"
        )

    def _position_speed_cap(self, device: Device) -> float:
        """Keep the commanded speed below the single-turn unwrapping limit.

        Angle feedback only spans 0..360°, so turning more than half a rev
        between two feedback frames aliases the accumulated angle.  The cap
        follows the measured frame period and falls back to 20 ms.
        """
        period = 0.0
        for key in ((DIR_RX, device.feedback_id, False), (DIR_RX, device.feedback_id, True)):
            entry = self._id_stats.get(key)
            if entry and entry.get("period", 0.0) > 0.0:
                period = float(entry["period"])
                break
        period = period if 0.0002 <= period <= 0.2 else 0.02
        return min(device.speed_scale, 24.0 / period)

    def _current_angle(self, key: str) -> float:
        """Best known absolute angle: unwrapped total, else the raw feedback."""
        if key in self._angle_total:
            return float(self._angle_total[key])
        state = self.states.get(key) or {}
        return float(state.get("angle_deg", 0.0))

    def _reset_loops(self, key: str) -> None:
        for (loop_key, _name), loop in list(self._pid_loops.items()):
            if loop_key == key:
                loop.reset()

    def _loop(self, key: str, name: str) -> PidLoop:
        loop = self._pid_loops.get((key, name))
        if loop is None:
            loop = PidLoop()
            self._pid_loops[(key, name)] = loop
        return loop

    # ------------------------------------------------------------------
    # Connection / backend
    # ------------------------------------------------------------------
    def _current_backend_config(self) -> dict:
        return {
            "interface": self.interface_combo.currentData() or "pcan",
            "channel": self.channel_edit.text().strip(),
            "bitrate": int(self.bitrate_combo.currentData() or 1_000_000),
            "sample_point": self.sample_point_spin.value(),
        }

    def toggle_connection(self) -> None:
        if self.backend_open:
            self._stop_backend()
        else:
            self._start_backend()

    def _start_backend(self) -> None:
        if self.backend_open:
            return
        self._save_backend_preferences()
        kind = self.backend_combo.currentData() or "simulator"
        self._backend_kind = str(kind)
        config = self._current_backend_config()
        self.status_label.setText("正在打开总线…")
        backend = create_backend(str(kind), config)
        backend.frames_received.connect(self._on_frames)
        backend.connection_changed.connect(self._on_connection_changed)
        backend.error_occurred.connect(self._on_backend_error)
        self.backend = backend
        if not backend.open():
            self.backend = None
            backend.deleteLater()
            self._set_connection_state(False, "连接失败")
            self.status_label.setText("总线打开失败，请检查驱动、通道与波特率")
            return
        if not self.backend_open:
            self._set_connection_state(True, "总线已连接")
        self._health_last = time.monotonic()
        self._health_frames = 0
        self._health_bits = 0
        self._update_backend_chip()
        self._sync_sim_button(self.backend_open and self._backend_kind == "simulator")

    def _stop_backend(self) -> None:
        self._stop_control(send_stop=True)
        self.composer_panel.stop_periodic()
        self._stop_replay()
        backend = self.backend
        self.backend = None
        if backend is not None:
            backend.close()
            backend.deleteLater()
        self.backend_open = False
        self._set_connection_state(False, "已断开总线")
        self._sync_sim_button(False)
        self._remove_demo_rig()
        self.status_label.setText("总线已断开")

    def _on_connection_changed(self, connected: bool, detail: str) -> None:
        self.backend_open = bool(connected)
        self._set_connection_state(connected, detail)
        if connected:
            self._health_last = time.monotonic()
            self._health_frames = 0
            self._health_bits = 0
            self.status_label.setText(f"已连接 · {detail}")
        else:
            self._stop_control(send_stop=False)
            self.composer_panel.stop_periodic()
            self.status_label.setText(f"总线断开 · {detail}")

    def _on_backend_error(self, message: str) -> None:
        self.status_label.setText(message)
        self.backend_hint.setText(message)
        self.backend_hint.setStyleSheet("color:#e35a68")

    def _set_connection_state(self, connected: bool, detail: str) -> None:
        self.backend_open = bool(connected)
        self.connect_button.setText("断开总线" if connected else "连接总线")
        self.dashboard_stop_button.setEnabled(connected or self.control_active)
        self._set_chip(self.backend_chip, "chipOnline" if connected else "chipOffline")
        self._update_backend_chip()

    def _update_backend_chip(self) -> None:
        if not self.backend_open:
            self.backend_chip.setText("未连接")
            return
        if self._backend_kind == "python-can":
            interface = self.interface_combo.currentData() or "pcan"
            text = f"硬件 · {interface}"
        else:
            text = "模拟总线"
        self.backend_chip.setText(text)

    def _set_chip(self, label: QLabel, object_name: str) -> None:
        if label.objectName() != object_name:
            label.setObjectName(object_name)
            label.style().unpolish(label)
            label.style().polish(label)

    def _apply_backend_settings(self) -> None:
        was_open = self.backend_open
        self._backend_kind = str(self.backend_combo.currentData() or "simulator")
        self._save_backend_preferences()
        self._refresh_backend_hint()
        self._update_backend_chip()
        if was_open:
            self._stop_backend()
            self._start_backend()
        else:
            self.status_label.setText("连接设置已保存，点击「连接总线」生效")

    def _interface_changed(self, *_args) -> None:
        hints = {
            "pcan": "PCAN_USBBUS1",
            "kvaser": "0",
            "vector": "0",
            "slcan": "COM3",
            "socketcan": "can0",
            "ixxat": "0",
            "usb2can": "0",
        }
        interface = str(self.interface_combo.currentData() or "pcan")
        self.channel_edit.setPlaceholderText(hints.get(interface, "0"))
        self._update_backend_chip()
        self._refresh_backend_hint()

    def _refresh_backend_hint(self) -> None:
        if self._backend_kind != "python-can":
            self.backend_hint.setText("模拟后端内置，无需安装驱动；切到硬件适配器时再检查 python-can。")
            self.backend_hint.setStyleSheet("")
            return
        try:
            import can  # noqa: F401

            text = f"已检测到 python-can {can.__version__}，可连接 PCAN / Kvaser / SLCAN 等适配器。"
            self.backend_hint.setStyleSheet("")
        except Exception:
            text = "未安装 python-can：执行 pip install python-can 后重启；内置模拟器无需依赖。"
            self.backend_hint.setStyleSheet("color:#b06c12")
        self.backend_hint.setText(text)

    def _save_backend_preferences(self) -> None:
        self._backend_kind = str(self.backend_combo.currentData() or "simulator")
        self._interface = str(self.interface_combo.currentData() or "pcan")
        self._channel = self.channel_edit.text().strip()
        self._sample_point = f"{self.sample_point_spin.value():g}"
        self._bitrate = int(self.bitrate_combo.currentData() or 1_000_000)
        self.settings.set("bus/backend", self._backend_kind)
        self.settings.set("bus/bitrate", self._bitrate)
        self.settings.set("bus/interface", self._interface)
        self.settings.set("bus/channel", self._channel)
        self.settings.set("bus/sample_point", self._sample_point)

    # ------------------------------------------------------------------
    # Simulator mode (explicit, never automatic)
    # ------------------------------------------------------------------
    def _sim_mode_toggled(self, enabled: bool) -> None:
        if self._sim_guard:
            return
        if enabled:
            self._enter_sim_mode()
        else:
            self._exit_sim_mode()

    def _enter_sim_mode(self) -> None:
        if self.backend_open:
            self._stop_backend()
        index = self.backend_combo.findData("simulator")
        if index >= 0 and self.backend_combo.currentIndex() != index:
            blocked = self.backend_combo.blockSignals(True)
            self.backend_combo.setCurrentIndex(index)
            self.backend_combo.blockSignals(blocked)
        self._backend_kind = "simulator"
        self._seed_demo_rig()
        self._start_backend()
        if not self.backend_open:
            self._sync_sim_button(False)
            self.status_label.setText("模拟总线打开失败")
            return
        self.status_label.setText(
            "模拟模式 · 演示电机已接入，拖动滑块并「启动控制」即可试跑 PID"
        )

    def _exit_sim_mode(self) -> None:
        if self._backend_kind == "simulator" and self.backend_open:
            self._stop_backend()
        self._remove_demo_rig()
        self.status_label.setText("已退出模拟模式，演示电机已移除")

    def _sync_sim_button(self, checked: bool) -> None:
        self._sim_guard = True
        self.sim_button.setChecked(bool(checked))
        self._sim_guard = False

    def _seed_demo_rig(self) -> None:
        """Create the practice set only when the library is still empty."""
        if self.rig.devices:
            return
        demo = default_rig()
        self._demo_keys = {device.key for device in demo.devices}
        self.rig.devices = list(demo.devices)
        self._after_rig_change()

    def _remove_demo_rig(self) -> None:
        if not self._demo_keys:
            return
        remaining = [d for d in self.rig.devices if d.key not in self._demo_keys]
        if len(remaining) == len(self.rig.devices):
            self._demo_keys.clear()
            return
        self.rig.devices = remaining
        self._demo_keys.clear()
        self._after_rig_change()


    # ------------------------------------------------------------------
    # Closed loop control
    # ------------------------------------------------------------------
    def _toggle_control(self, active: bool) -> None:
        if active:
            if not self.backend_open:
                if self._backend_kind == "simulator":
                    self._start_backend()
                if not self.backend_open:
                    self.device_panel.set_control_state(False)
                    self.status_label.setText("请先连接总线，再启动闭环控制")
                    return
            self.composer_panel.stop_periodic()
            self._pid_loops.clear()
            for device in self.rig.devices:
                if device.is_dm and device.key not in self.targets:
                    state = self.states.get(device.key, {})
                    self.targets[device.key] = state.get("position_rad", 0.0)
                elif device.control_mode == "position" and device.key not in self.targets:
                    self.targets[device.key] = round(self._current_angle(device.key), 1)
            self.control_active = True
            self._last_ctrl_payloads.clear()
            self._control_timer.setInterval(self.control_period)
            self._control_timer.start()
            self.device_panel.set_control_state(True)
            self._update_control_chip()
            self.status_label.setText(
                f"闭环控制运行中 · {self.control_period} ms · 共 {len(self.rig.devices)} 台设备"
            )
        else:
            self._stop_control()

    def _stop_control(self, send_stop: bool = True, message: str | None = None) -> None:
        was_active = self.control_active
        self.control_active = False
        if hasattr(self, "_control_timer"):
            self._control_timer.stop()
        if hasattr(self, "device_panel"):
            self.device_panel.set_control_state(False)
        if hasattr(self, "control_chip"):
            self._update_control_chip()
        if send_stop and was_active and self.backend_open and self.backend is not None:
            stop_targets = {
                device.key: 0.0
                for device in self.rig.devices
                if not device.is_dm and device.control_enabled
            }
            changed: list[CanFrame] = []
            for frame in self.rig.build_control_frames(stop_targets):
                if self.backend.send(frame):
                    self._count_tx_frame(frame)
                    if self._last_ctrl_payloads.get(frame.can_id) != frame.data:
                        self._last_ctrl_payloads[frame.can_id] = frame.data
                        changed.append(frame)
            if changed:
                self._log_tx_rows(changed)
            self._last_ctrl_payloads.clear()
        if message:
            self.status_label.setText(message)
        elif was_active:
            self.status_label.setText("控制已停止")

    def _control_outputs(self, dt: float) -> dict[str, float]:
        """Map targets to actuator commands, running PID where configured."""
        outputs: dict[str, float] = {}
        wall = time.time()
        for device in self.rig.devices:
            if not device.control_enabled:
                continue
            target = float(self.targets.get(device.key, 0.0))
            if device.is_dm or device.control_mode == "current":
                outputs[device.key] = target
                continue
            seen = self.last_seen.get(device.key, 0.0)
            state = self.states.get(device.key) or {}
            if not state or wall - seen > 0.6:
                outputs[device.key] = 0.0
                self._reset_loops(device.key)
                continue
            speed = float(state.get("speed_rpm", 0.0))
            limit = device.actuator_max
            if device.control_mode == "speed":
                loop = self._loop(device.key, "speed")
                loop.gains = device.speed_pid
                outputs[device.key] = loop.update(target - speed, dt, limit, 8.0)
                continue
            angle = self._angle_total.get(device.key, 0.0)
            position_loop = self._loop(device.key, "position")
            position_loop.gains = device.position_pid
            cap = self._position_speed_cap(device)
            speed_target = position_loop.update(target - angle, dt, cap, 1.0)
            speed_loop = self._loop(device.key, "speed")
            # Inner loop of the cascade runs P-only: the position loop already
            # supplies the integral action, and a low-speed integrator would
            # hunt around the setpoint.
            speed_loop.gains = PidGains(device.speed_pid.kp, device.speed_pid.ki * 0.2, device.speed_pid.kd)
            outputs[device.key] = speed_loop.update(speed_target - speed, dt, limit)
        return outputs

    def _control_tick(self) -> None:
        if not self.control_active:
            return
        if not self.backend_open or self.backend is None:
            self._stop_control(send_stop=False)
            self.status_label.setText("总线未连接，闭环控制已停止")
            return
        dt = max(0.001, self.control_period / 1000.0)
        frames = self.rig.build_control_frames(self._control_outputs(dt))
        changed: list[CanFrame] = []
        for frame in frames:
            if self.backend.send(frame):
                self._count_tx_frame(frame)
                if self._last_ctrl_payloads.get(frame.can_id) != frame.data:
                    self._last_ctrl_payloads[frame.can_id] = frame.data
                    changed.append(frame)
        if changed:
            self._log_tx_rows(changed)

    def _log_tx_rows(self, frames: list[CanFrame]) -> None:
        if frames and self.recorder.recording:
            self.recorder.add(frames)

    def _count_tx_frame(self, frame: CanFrame) -> None:
        self.tx_frames += 1
        self.total_bits += frame.bits
        self._health_frames += 1
        self._health_bits += frame.bits
        key = (DIR_TX, frame.can_id, frame.extended)
        self._record_stats(frame, key)
        self._last_frames[key] = frame
        self._dirty_keys.add(key)

    def _control_period_changed(self, value: int) -> None:
        self.control_period = int(value)
        if hasattr(self, "_control_timer"):
            self._control_timer.setInterval(self.control_period)
        self.settings.set("control/period", self.control_period)
        if self.control_active:
            self.status_label.setText(f"控制周期已调整为 {self.control_period} ms")
        if self.rig.devices:
            self.dashboard_hint.setText(
                f"已登记 {len(self.rig.devices)} 台设备 · 拖动滑块设定目标，启动控制后按 "
                f"{self.control_period} ms 周期下发组帧"
            )

    def _update_control_chip(self) -> None:
        if self.control_active:
            self.control_chip.setText("控制运行中")
            self._set_chip(self.control_chip, "chipOnline")
        else:
            self.control_chip.setText("控制停止")
            self._set_chip(self.control_chip, "chipOffline")
        if hasattr(self, "dashboard_control_button"):
            blocked = self.dashboard_control_button.blockSignals(True)
            self.dashboard_control_button.setChecked(self.control_active)
            self.dashboard_control_button.setText(
                "停止控制" if self.control_active else "启动控制"
            )
            self.dashboard_control_button.blockSignals(blocked)
        if hasattr(self, "dashboard_control_button"):
            self.dashboard_control_button.setEnabled(bool(self.rig.devices))
            self.dashboard_control_button.setToolTip(
                "运行闭环控制：按控制周期下发每台电机的目标或 PID 输出"
            )
        if hasattr(self, "dashboard_stop_button"):
            self.dashboard_stop_button.setEnabled(
                bool(self.rig.devices) and (self.backend_open or self.control_active)
            )
        if hasattr(self, "device_panel"):
            self.device_panel.set_control_state(self.control_active)

    def _dashboard_control_toggled(self, checked: bool) -> None:
        self._toggle_control(checked)

    def emergency_stop(self) -> None:
        self._stop_control(send_stop=False)
        if self.backend_open and self.backend is not None:
            stop_targets = {
                device.key: 0.0
                for device in self.rig.devices
                if not device.is_dm and device.control_enabled
            }
            stopped: list[CanFrame] = []
            for frame in self.rig.build_control_frames(stop_targets):
                if self.backend.send(frame):
                    self._count_tx_frame(frame)
                    stopped.append(frame)
            self._log_tx_rows(stopped)
            disabled: list[CanFrame] = []
            for device in self.rig.devices:
                if device.is_dm and device.control_enabled:
                    frame = dm_special_frame(device.can_id, DM_DISABLE)
                    frame.timestamp = time.time()
                    if self.backend.send(frame):
                        disabled.append(frame)
            if disabled:
                self._on_frames(disabled)
            self._last_ctrl_payloads.clear()
        for device in self.rig.devices:
            if device.is_dm:
                self.targets[device.key] = self.states.get(device.key, {}).get(
                    "position_rad", 0.0
                )
            elif device.control_mode == "position":
                self.targets[device.key] = round(self._current_angle(device.key), 1)
            else:
                self.targets[device.key] = 0.0
        for key, card in self.cards.items():
            card.set_target(self.targets.get(key, 0.0))
        self.status_label.setText("急停已执行：电流归零，达妙电机已失能")

    def zero_all_targets(self) -> None:
        for device in self.rig.devices:
            if device.is_dm:
                target = self.states.get(device.key, {}).get("position_rad", 0.0)
            elif device.control_mode == "position":
                target = round(self._current_angle(device.key), 1)
            else:
                target = 0.0
            self.targets[device.key] = target
            card = self.cards.get(device.key)
            if card is not None:
                card.set_target(target)
        if self.control_active:
            self._control_tick()
        self.status_label.setText("全部目标已归零（达妙电机保持当前位置）")

    def _send_dm_special(self, can_id: int, command: int) -> None:
        if not self.backend_open or self.backend is None:
            self.status_label.setText("总线未连接，特殊命令未发送")
            return
        frame = dm_special_frame(can_id, command)
        frame.timestamp = time.time()
        if self.backend.send(frame):
            self._on_frames([frame])
            self.status_label.setText(
                f"已发送达妙特殊命令 0x{command:02X} 到 CAN ID 0x{can_id:X}"
            )

    # ------------------------------------------------------------------
    # Composer
    # ------------------------------------------------------------------
    def _send_composer_frame(self, frame: CanFrame) -> None:
        if not self.backend_open or self.backend is None:
            self.status_label.setText("总线未连接，帧未发送")
            self.composer_panel.stop_periodic()
            return
        frame.timestamp = time.time()
        if self.backend.send(frame):
            self._on_frames([frame])
        else:
            self.status_label.setText("发送失败，请检查总线状态")
            self.composer_panel.stop_periodic()

    def _composer_periodic_changed(self, active: bool) -> None:
        if active:
            if not self.backend_open:
                self.composer_panel.stop_periodic()
                self.status_label.setText("总线未连接，无法周期发送")
                return
            if self.control_active:
                self._stop_control(
                    send_stop=True,
                    message="仪表盘控制已停止，发送器接管总线",
                )
            self.status_label.setText("发送器周期发送中")
        else:
            self.status_label.setText("周期发送已停止")

    # ------------------------------------------------------------------
    # Device management
    # ------------------------------------------------------------------
    def _add_device_dialog(self) -> None:
        self._open_device_dialog()

    def _open_device_dialog(
        self,
        suggest_can_id: int | None = None,
        suggest_feedback_id: int | None = None,
        suggest_model: str | None = None,
    ) -> None:
        dialog = DeviceDialog(
            self.rig,
            self,
            suggest_can_id=suggest_can_id,
            suggest_feedback_id=suggest_feedback_id,
            suggest_model=suggest_model,
        )
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.device is not None:
            self.rig.add(dialog.device)
            self._after_rig_change()
            self.status_label.setText(f"已添加设备 {dialog.device.name}")

    def _remove_device(self, key: str) -> None:
        device = self.rig.get(key)
        if device is None:
            return
        answer = QMessageBox.question(
            self,
            "删除设备",
            f"确认从设备库删除「{device.name}」？\n只影响软件配置，不会操作电机。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._stop_control(send_stop=False)
        self.rig.remove(key)
        self.targets.pop(key, None)
        self.states.pop(key, None)
        self.last_seen.pop(key, None)
        self._after_rig_change()
        self.status_label.setText(f"已删除设备 {device.name}")

    def _device_selected(self, key: str) -> None:
        card = self.cards.get(key)
        if card is not None:
            self.card_scroll.ensureWidgetVisible(card)

    def _rules_changed(self) -> None:
        self.rig.rules = self.decode_panel.rules()
        self._save_rig()
        self.status_label.setText(f"自定义解析规则已更新 · {len(self.rig.rules)} 条")

    def _restore_default_rig(self) -> None:
        answer = QMessageBox.question(
            self,
            "恢复演示设备",
            "将用 4×M3508 与 1×DM4310 的演示配置替换当前设备库，是否继续？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._apply_rig(default_rig())

    # ------------------------------------------------------------------
    # Recording / replay
    # ------------------------------------------------------------------
    def _toggle_recording(self, checked: bool) -> None:
        if checked:
            self.recorder.start()
            self.status_label.setText("开始录制 · 最多保留 20 万帧")
        else:
            self.recorder.stop()
            self.status_label.setText(f"录制结束 · 共 {self.recorder.count:,} 帧")
        self._refresh_record_panel()

    def _export_recording(self) -> None:
        if self.recorder.count == 0:
            self.status_label.setText("没有可导出的录制帧")
            return
        default_name = f"can_log_{time.strftime('%Y%m%d_%H%M%S')}.csv"
        path, _filter = QFileDialog.getSaveFileName(
            self,
            "导出录制 CSV",
            str(Path.home() / default_name),
            "CSV 文件 (*.csv)",
        )
        if not path:
            return
        self.recorder.export_csv(path, self.rig)
        self.status_label.setText(f"正在后台导出 {self.recorder.count:,} 帧…")

    def _export_finished(self, path: str, count: int) -> None:
        self.status_label.setText(f"已导出 {count:,} 帧到 {path}")

    def _export_failed(self, message: str) -> None:
        self.status_label.setText(f"导出失败：{message}")

    def _clear_recording(self) -> None:
        self._stop_replay()
        self.recorder.clear()
        self._refresh_record_panel()
        self.status_label.setText("录制缓存已清空")

    def _start_replay(self, speed: float) -> None:
        frames = self.recorder.snapshot()
        if not frames:
            self.status_label.setText("没有可回放的录制帧")
            return
        if self.backend_open:
            self._stop_backend()
        self._stop_control(send_stop=False)
        self.composer_panel.stop_periodic()
        self.clear_view_data()
        if self.pause_button.isChecked():
            self.pause_button.setChecked(False)
        self._replay_frames = frames
        self._replay_index = 0
        self._replay_base_ts = frames[0].timestamp
        self._replay_wall = time.monotonic()
        self._replay_speed = max(0.1, float(speed))
        self._replaying = True
        self._replay_timer.start()
        self._refresh_record_panel()
        self.status_label.setText(
            f"回放中 · {len(frames):,} 帧 · {self._replay_speed:g}× · 实时总线已断开"
        )

    def _replay_tick(self) -> None:
        if not self._replaying:
            return
        elapsed = (time.monotonic() - self._replay_wall) * self._replay_speed
        now = time.time()
        batch: list[CanFrame] = []
        while self._replay_index < len(self._replay_frames):
            frame = self._replay_frames[self._replay_index]
            if frame.timestamp - self._replay_base_ts > elapsed or len(batch) >= 300:
                break
            self._replay_index += 1
            batch.append(frame.with_timestamp(now, DIR_REPLAY))
        if batch:
            self._on_frames(batch)
        if self._replay_index >= len(self._replay_frames):
            self._stop_replay()
            self.status_label.setText("回放结束")

    def _stop_replay(self) -> None:
        if not self._replaying:
            return
        self._replay_timer.stop()
        self._replaying = False
        self._refresh_record_panel()

    # ------------------------------------------------------------------
    # Display controls
    # ------------------------------------------------------------------
    def _toggle_pause(self, paused: bool) -> None:
        self._paused = bool(paused)
        self.pause_button.setText("继续显示" if paused else "暂停显示")
        self.plot.set_inspection_enabled(paused and self.views.currentIndex() == 2)
        self.status_label.setText(
            "显示已暂停 · 接收、统计与录制仍在后台继续" if paused else "显示已恢复"
        )
        if not paused:
            self._dirty_keys.update(self._id_stats.keys())

    def _clear_frame_rows(self) -> None:
        self.frame_model.removeRows(0, self.frame_model.rowCount())
        self._row_index.clear()
        self._dirty_keys.clear()

    def clear_view_data(self) -> None:
        self._clear_frame_rows()
        self._id_stats.clear()
        self._last_frames.clear()
        self.states.clear()
        self.last_seen.clear()
        self.rx_frames = 0
        self.tx_frames = 0
        self.error_frames = 0
        self.total_bits = 0
        self._health_frames = 0
        self._health_bits = 0
        self.health_fps = 0.0
        self.health_load = 0.0
        self.plot.clear()
        self.bit_matrix.set_data(b"")
        self.detail_title.setText("帧详情")
        self.detail_subtitle.setText("点一行查看该 ID 的最新解码与位分布")
        self.detail_raw.setText("—")
        self.detail_meta.setText("")
        self.detail_tree.clear()
        self._detail_frame = None
        self.status_label.setText("显示数据已清空（录制缓存保留）")

    # ------------------------------------------------------------------
    # Theme / project files / window state
    # ------------------------------------------------------------------
    def _apply_theme(self, save: bool = True) -> None:
        app = QApplication.instance()
        if app is not None:
            app.setProperty("theme", self.theme)
            app.setStyleSheet(style_for(self.theme))
        if save:
            self.settings.set("ui/theme", self.theme)
        if hasattr(self, "plot"):
            self.plot.update()
        if hasattr(self, "bit_matrix"):
            self.bit_matrix.set_data(self._detail_frame.data if self._detail_frame else b"")
        for card in getattr(self, "cards", {}).values():
            card.gauge.update()
        if hasattr(self, "_row_index"):
            # Row colors are baked into the items; rebuild them for the new theme.
            self._clear_frame_rows()
            self._dirty_keys.update(self._id_stats.keys())
        if hasattr(self, "backend_chip"):
            self._set_connection_state(self.backend_open, "")

    def _theme_changed(self, _index: int) -> None:
        theme = str(self.theme_combo.currentData() or "light")
        if theme == self.theme:
            return
        self.theme = theme
        self._apply_theme(save=True)
        self.status_label.setText("主题已切换为深色" if theme == "dark" else "主题已切换为明亮")

    def _project_document(self) -> dict:
        return {
            "app": "CAN Studio",
            "version": 1,
            "rig": self.rig.to_document(),
            "preferences": {
                "theme": self.theme,
                "backend": str(self.backend_combo.currentData() or "simulator"),
                "interface": str(self.interface_combo.currentData() or "pcan"),
                "channel": self.channel_edit.text().strip(),
                "sample_point": self.sample_point_spin.value(),
                "bitrate": int(self.bitrate_combo.currentData() or 1_000_000),
                "control_period": self.control_period,
                "view": self.views.currentIndex(),
            },
        }

    def _export_project(self) -> None:
        path, _filter = QFileDialog.getSaveFileName(
            self,
            "导出工程 JSON",
            str(Path.home() / "can_studio_project.json"),
            "JSON 文件 (*.json)",
        )
        if not path:
            return
        try:
            Path(path).write_text(
                json.dumps(self._project_document(), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError as exc:
            QMessageBox.warning(self, "导出失败", str(exc))
            return
        self.status_label.setText(f"工程配置已导出到 {path}")

    def _import_project(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(
            self,
            "导入工程 JSON",
            str(Path.home()),
            "JSON 文件 (*.json)",
        )
        if not path:
            return
        try:
            document = json.loads(Path(path).read_text(encoding="utf-8"))
            if not isinstance(document, dict):
                raise ValueError("根节点必须是对象")
            rig_document = document.get("rig")
            if not isinstance(rig_document, dict):
                rig_document = {
                    "devices": document.get("devices", []),
                    "rules": document.get("rules", []),
                }
            rig = Rig()
            rig.load_document(rig_document)
            if not rig.devices and not rig.rules:
                raise ValueError("配置中没有设备或解析规则")
            if len(rig.devices) > 64 or len(rig.rules) > 64:
                raise ValueError("设备或规则数量超出限制")
        except (OSError, ValueError, TypeError, KeyError) as exc:
            QMessageBox.warning(self, "导入失败", f"工程配置无效：{exc}")
            return

        if self.backend_open:
            self._stop_backend()
        self._apply_rig(rig)

        preferences = document.get("preferences")
        if isinstance(preferences, dict):
            theme = preferences.get("theme")
            if theme in ("light", "dark"):
                self.theme = theme
                index = self.theme_combo.findData(theme)
                if index >= 0:
                    self.theme_combo.blockSignals(True)
                    self.theme_combo.setCurrentIndex(index)
                    self.theme_combo.blockSignals(False)
                self._apply_theme(save=True)
            backend = preferences.get("backend")
            if backend in ("simulator", "python-can"):
                index = self.backend_combo.findData(backend)
                self.backend_combo.setCurrentIndex(index if index >= 0 else 0)
            interface = preferences.get("interface")
            index = self.interface_combo.findData(interface)
            if index >= 0:
                self.interface_combo.setCurrentIndex(index)
            channel = preferences.get("channel")
            if isinstance(channel, str):
                self.channel_edit.setText(channel)
            sample_point = preferences.get("sample_point")
            if isinstance(sample_point, (int, float)):
                self.sample_point_spin.setValue(float(sample_point))
            bitrate = preferences.get("bitrate")
            index = self.bitrate_combo.findData(bitrate)
            if index >= 0:
                self.bitrate_combo.setCurrentIndex(index)
            period = preferences.get("control_period")
            if isinstance(period, int) and 5 <= period <= 500:
                self.device_panel.period_spin.setValue(period)
        self._save_preferences()
        self.status_label.setText(f"工程配置已导入 · {len(self.rig.devices)} 台设备 · 总线保持断开")

    def _restore_window_state(self) -> None:
        geometry = self.settings.value("ui/geometry", None)
        if geometry:
            self.restoreGeometry(geometry)
        sizes = self.settings.document("ui/body_splitter", None)
        if isinstance(sizes, list) and len(sizes) == 2:
            try:
                self.body_splitter.setSizes([int(sizes[0]), int(sizes[1])])
            except (TypeError, ValueError):
                pass

    def _save_preferences(self) -> None:
        self.settings.set("ui/theme", self.theme)
        self.settings.set("ui/view", self.views.currentIndex())
        self.settings.set("ui/geometry", self.saveGeometry())
        self.settings.set_document("ui/body_splitter", self.body_splitter.sizes())
        self.settings.set_document("ui/plot", self.plot.view_state())
        self.settings.set_document("rig/document", self.rig.to_document())
        self.settings.set("control/period", self.control_period)
        self._save_backend_preferences()
        self.settings.sync()

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        self._stop_control(send_stop=True)
        self.composer_panel.stop_periodic()
        self._stop_replay()
        self._save_preferences()
        if self.backend is not None:
            backend = self.backend
            self.backend = None
            backend.close()
            backend.deleteLater()
        super().closeEvent(event)


class DeviceDialog(QDialog):
    """Add a motor or joint to the device library."""

    def __init__(
        self,
        rig: Rig,
        parent=None,
        suggest_can_id: int | None = None,
        suggest_feedback_id: int | None = None,
        suggest_model: str | None = None,
    ) -> None:
        super().__init__(parent)
        self.rig = rig
        self.device: Device | None = None
        self.setWindowTitle("添加设备")
        self.setMinimumWidth(420)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)
        layout.addWidget(QLabel("登记新设备", objectName="sectionTitle"))
        layout.addWidget(
            QLabel("控制 ID 是发送帧仲裁 ID，反馈 ID 用于匹配回传帧", objectName="muted")
        )
        form = QFormLayout()
        form.setSpacing(7)
        self.model_combo = QComboBox()
        for key in MODEL_ORDER:
            self.model_combo.addItem(MODEL_INFO[key]["name"], key)
        if suggest_model in MODEL_ORDER:
            self.model_combo.setCurrentIndex(self.model_combo.findData(suggest_model))
        form.addRow("设备型号", self.model_combo)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("例如：底盘左前 3508")
        form.addRow("显示名称", self.name_edit)

        self.can_id_spin = QSpinBox()
        self.can_id_spin.setRange(1, 8)
        self.can_id_spin.setValue(int(suggest_can_id or 1))
        form.addRow("控制 ID", self.can_id_spin)

        feedback_row = QWidget()
        feedback_layout = QHBoxLayout(feedback_row)
        feedback_layout.setContentsMargins(0, 0, 0, 0)
        feedback_layout.setSpacing(8)
        self.feedback_spin = QSpinBox()
        self.feedback_spin.setRange(0, 0x7FF)
        self.feedback_spin.setToolTip("反馈帧仲裁 ID，默认按型号自动推导")
        feedback_layout.addWidget(self.feedback_spin, 1)
        self.auto_feedback = QCheckBox("自动")
        self.auto_feedback.setChecked(True)
        feedback_layout.addWidget(self.auto_feedback)
        form.addRow("反馈 ID", feedback_row)

        self.control_check = QCheckBox("纳入闭环控制组帧")
        self.control_check.setChecked(True)
        form.addRow("控制", self.control_check)

        self.color_combo = QComboBox()
        color_names = ("青绿", "天蓝", "玫红", "橙色", "紫色", "绿色", "粉色", "青色")
        for index, name in enumerate(color_names):
            self.color_combo.addItem(name, DEVICE_COLORS[index % len(DEVICE_COLORS)])
        if rig.devices:
            self.color_combo.setCurrentIndex(len(rig.devices) % len(DEVICE_COLORS))
        form.addRow("主题色", self.color_combo)
        layout.addLayout(form)

        hint = QLabel(
            "M3508/M2006 反馈 ID = 0x200 + 控制 ID；GM6020 反馈 ID = 0x204 + 控制 ID。",
            objectName="hint",
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.warning = QLabel("", objectName="hint")
        self.warning.setStyleSheet("color:#e35a68")
        self.warning.setWordWrap(True)
        layout.addWidget(self.warning)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("添加")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self._confirm)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.model_combo.currentIndexChanged.connect(self._model_changed)
        self.can_id_spin.valueChanged.connect(self._sync_feedback)
        self.auto_feedback.toggled.connect(self._sync_feedback)
        if suggest_feedback_id:
            expected = self._computed_feedback()
            if suggest_model == "dm4310" and suggest_feedback_id != expected:
                self.auto_feedback.setChecked(False)
                self.feedback_spin.setValue(int(suggest_feedback_id))
        self._model_changed()

    def _model_key(self) -> str:
        return str(self.model_combo.currentData() or "m3508")

    def _model_changed(self, *_args) -> None:
        model = self._model_key()
        info = MODEL_INFO[model]
        if info.get("family") == "dm_mit":
            self.can_id_spin.setRange(1, 127)
            if self.can_id_spin.value() > 127:
                self.can_id_spin.setValue(1)
        else:
            self.can_id_spin.setRange(1, 8)
        self._sync_feedback()

    def _computed_feedback(self) -> int:
        info = MODEL_INFO[self._model_key()]
        base = info.get("feedback_base")
        if base is None:
            return self.can_id_spin.value()
        return int(base) + self.can_id_spin.value()

    def _sync_feedback(self, *_args) -> None:
        auto = self.auto_feedback.isChecked()
        self.feedback_spin.setEnabled(not auto)
        if auto:
            self.feedback_spin.setValue(self._computed_feedback())

    def _confirm(self) -> None:
        model = self._model_key()
        can_id = self.can_id_spin.value()
        feedback = 0 if self.auto_feedback.isChecked() else self.feedback_spin.value()
        device = Device(
            model=model,
            name=self.name_edit.text().strip(),
            can_id=can_id,
            feedback_id=feedback,
            color=str(self.color_combo.currentData() or DEVICE_COLORS[0]),
            control_enabled=self.control_check.isChecked(),
        )
        if not device.name:
            device.name = f"{MODEL_INFO[model]['short']} #{can_id}"
        for existing in self.rig.devices:
            if (
                existing.family != "dm_mit"
                and device.family != "dm_mit"
                and existing.can_id == device.can_id
                and existing.feedback_id == device.feedback_id
            ):
                self.warning.setText(f"控制 ID {can_id} 已被「{existing.name}」使用")
                return
            if (
                existing.family == "dm_mit"
                and device.family == "dm_mit"
                and existing.feedback_id == device.feedback_id
            ):
                self.warning.setText(f"反馈 ID 0x{device.feedback_id:03X} 已被「{existing.name}」使用")
                return
        self.device = device
        self.accept()

