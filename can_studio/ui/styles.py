"""Light and dark visual systems for CAN Studio."""

from pathlib import Path

LIGHT_STYLE = r"""
* { outline: none; }
QMainWindow, QWidget { background: #eef1f5; color: #253247; }
QLabel { background: transparent; }
QToolTip { background: rgba(38, 54, 74, 238); color: #ffffff; border: none; border-radius: 7px; padding: 7px 9px; }
QFrame#topBar, QFrame#statusCard, QFrame#panel, QFrame#composerCard, QFrame#motorCard, QFrame#healthCard {
    background: rgba(255, 255, 255, 235); border: 1px solid rgba(207, 217, 228, 220); border-radius: 13px;
}
QLabel#brand { color: #056cb5; font-size: 20px; font-weight: 750; letter-spacing: 1px; }
QLabel#muted { color: #7d8998; }
QLabel#hint { color: #8b97a6; font-size: 12px; }
QLabel#sectionTitle { color: #086fb9; font-size: 15px; font-weight: 700; }
QLabel#metric { color: #172a41; font-size: 23px; font-weight: 700; }
QLabel#cardValue { color: #172a41; font-size: 17px; font-weight: 700; }
QLabel#mono { font-family: 'Cascadia Mono', Consolas; }
QLabel#monoBig { font-family: 'Cascadia Mono', Consolas; font-size: 15px; color: #0f6f8d; }
QLabel#chip { border-radius: 9px; padding: 3px 9px; font-size: 12px; font-weight: 650; }
QLabel#chipOnline { background: #e2f6f1; color: #0b8a72; border: 1px solid #c6ecdf; border-radius: 9px; padding: 3px 9px; font-size: 12px; font-weight: 650; }
QLabel#chipOffline { background: #f1f3f6; color: #8a97a7; border: 1px solid #e2e7ed; border-radius: 9px; padding: 3px 9px; font-size: 12px; font-weight: 650; }
QLabel#chipWarn { background: #fdf1e3; color: #b06c12; border: 1px solid #f6dfc0; border-radius: 9px; padding: 3px 9px; font-size: 12px; font-weight: 650; }
QLabel#chipTx { background: #e7f1fb; color: #1b6fb0; border-radius: 9px; padding: 2px 8px; font-size: 11px; font-weight: 700; }
QLabel#chipRx { background: #e4f6ef; color: #0d8a68; border-radius: 9px; padding: 2px 8px; font-size: 11px; font-weight: 700; }
QFrame#pollStatusCard { background: #e7f4f8; border: 1px solid #d1e9f1; border-radius: 10px; }
QFrame#healthCard { padding: 0; }
QFrame#divider { background: #e4e9ef; max-height: 1px; border: none; }
QLabel#pollValue { color: #187195; font-family: 'Cascadia Mono', Consolas; font-weight: 650; }
QPushButton { background: rgba(255, 255, 255, 225); border: 1px solid #ccd5df; border-radius: 9px; padding: 8px 14px; min-height: 22px; color: #354359; }
QPushButton:hover { background: #f3f8fc; border-color: #81afd0; color: #056cb5; }
QPushButton:pressed { background: #e5f0f8; }
QPushButton:checked { background: #e6f4fb; border-color: #58a5d5; color: #056cae; }
QPushButton#primary { background: #0879be; border-color: #0879be; color: #ffffff; font-weight: 700; }
QPushButton#primary:hover { background: #1593d5; }
QPushButton#accent { background: #0ea5a4; border-color: #0ea5a4; color: #ffffff; font-weight: 700; }
QPushButton#accent:hover { background: #16bcb9; }
QPushButton#danger { color: #e35a68; }
QPushButton#danger:hover { background: #fdf1f2; border-color: #eda6ad; }
QPushButton#danger:disabled { color: #bcc3cc; background: #f4f6f8; border-color: #e5e9ee; }
QPushButton#primary:disabled, QPushButton#accent:disabled { background: #e3e8ee; border-color: #dfe4ea; color: #a9b2bd; }
QPushButton#ghost { background: transparent; border-color: transparent; color: #607089; }
QPushButton#ghost:hover { background: #eef4f9; border-color: transparent; color: #056cb5; }
QPushButton#sendButton { min-height: 40px; font-size: 15px; }
QPushButton:disabled { color: #a6aeb9; background: #f1f3f6; border-color: #dfe4e9; }
QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox { background: rgba(255, 255, 255, 230); border: 1px solid #cbd4de; border-radius: 9px; padding: 7px 10px; min-height: 22px; selection-background-color: #1687c7; }
QSpinBox, QDoubleSpinBox { padding-right: 24px; }
QSpinBox:hover, QDoubleSpinBox:hover { border-color: #6faad0; }
QComboBox:hover, QLineEdit:hover { border-color: #6faad0; }
QSpinBox::up-button, QDoubleSpinBox::up-button { subcontrol-origin: border; subcontrol-position: top right; width: 17px; margin: 4px 5px 0 0; border: none; background: transparent; border-top-right-radius: 6px; }
QSpinBox::down-button, QDoubleSpinBox::down-button { subcontrol-origin: border; subcontrol-position: bottom right; width: 17px; margin: 0 5px 4px 0; border: none; background: transparent; border-bottom-right-radius: 6px; }
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow { image: url("{assets}/spin_up_light.png"); width: 11px; height: 8px; }
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow { image: url("{assets}/spin_down_light.png"); width: 11px; height: 8px; }
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover, QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover { background: rgba(22, 135, 199, 90); }
QComboBox::drop-down { border: none; width: 22px; }
QComboBox QAbstractItemView { background: #ffffff; border: 1px solid #c7d1dc; border-radius: 9px; padding: 4px; selection-background-color: #dff2fa; selection-color: #066cae; outline: none; }
QCheckBox { spacing: 8px; color: #526174; background: transparent; }
QCheckBox::indicator { width: 16px; height: 16px; border: 1px solid #9aa9ba; border-radius: 4px; background: #ffffff; }
QCheckBox::indicator:checked { background: #08b9a1; border-color: #08b9a1; }
QTabWidget::pane { border: 1px solid #d7dee7; background: rgba(255, 255, 255, 225); border-radius: 12px; top: -1px; }
QTabBar::tab { background: rgba(232, 237, 242, 220); color: #657387; padding: 11px 15px; min-width: 50px; border: 1px solid #d7dee7; border-bottom: 2px solid transparent; }
QTabBar::tab:first { border-top-left-radius: 10px; }
QTabBar::tab:last { border-top-right-radius: 10px; }
QTabBar::tab:selected { color: #0877bb; background: rgba(255, 255, 255, 240); border-bottom: 2px solid #08b9a1; font-weight: 700; }
QTabBar#mainViewTabs { background: #e3e9ef; border: 1px solid #d2dbe5; border-radius: 11px; padding: 3px; }
QTabBar#mainViewTabs::tab { background: transparent; border: none; border-radius: 8px; padding: 8px 16px; margin: 0 1px; min-width: 64px; }
QTabBar#mainViewTabs::tab:selected { background: #ffffff; color: #0877bb; font-weight: 700; }
QTabBar#mainViewTabs::tab:hover:!selected { background: #edf3f7; color: #276d99; }
QTabWidget#sideTabs::pane { border-radius: 13px; }
QTabWidget#settingsTabs::pane { border: 1px solid #d7dee7; border-radius: 11px; top: -1px; }
QTabWidget#settingsTabs > QTabBar::tab { background: transparent; border: none; border-radius: 8px; padding: 8px 15px; margin: 3px 1px; }
QTabWidget#settingsTabs > QTabBar::tab:selected { background: #ffffff; color: #0877bb; font-weight: 700; }
QTabWidget#settingsTabs > QTabBar::tab:hover:!selected { background: #edf3f7; color: #276d99; }
QTableView, QTableWidget, QTreeWidget, QListWidget { background: #ffffff; alternate-background-color: #f7f9fb; border: none; gridline-color: #e6eaf0; selection-background-color: #dceff8; selection-color: #174d6c; }
QTableWidget::item, QTreeWidget::item, QListWidget::item { padding: 3px 4px; }
QListWidget::item { padding: 6px 6px; border-radius: 6px; }
QTableWidget::item:selected, QTreeWidget::item:selected, QListWidget::item:selected { background: #cbe7f7; color: #075f96; }
QHeaderView::section { background: #f1f4f7; color: #5f6c7d; border: none; border-bottom: 1px solid #dce2e9; padding: 8px; font-weight: 650; }
QPlainTextEdit, QTextEdit { background: #ffffff; border: none; color: #344459; selection-background-color: #bee3f3; font-family: Consolas, 'Cascadia Mono'; }
QPlainTextEdit#rawPreview { background: #f6f9fb; border: 1px solid #dde5ec; border-radius: 9px; color: #0f6f8d; font-family: 'Cascadia Mono', Consolas; font-size: 16px; padding: 8px 10px; }
QScrollBar:vertical { width: 9px; background: transparent; margin: 2px; }
QScrollBar::handle:vertical { background: #c3ccd6; border-radius: 4px; min-height: 28px; }
QScrollBar:horizontal { height: 9px; background: transparent; margin: 2px; }
QScrollBar::handle:horizontal { background: #c3ccd6; border-radius: 4px; min-width: 28px; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollArea { border: none; background: transparent; }
QSplitter::handle { background: #dce2e9; width: 2px; height: 2px; }
QStatusBar { background: #e4e9ef; color: #6b7788; }
QMenu { background: #ffffff; border: 1px solid #c7d1dc; border-radius: 12px; padding: 8px; font-size: 15px; }
QMenu::item { padding: 9px 28px 9px 14px; border-radius: 8px; margin: 1px 0; }
QMenu::item:selected { background: #dff2fa; color: #066cae; }
QMenu::separator { height: 1px; background: rgba(189, 201, 214, 150); margin: 6px 10px; }
QSlider::groove:horizontal { height: 6px; background: #e0e7ee; border-radius: 3px; }
QSlider::sub-page:horizontal { background: #13a8a6; border-radius: 3px; }
QSlider::handle:horizontal { background: #ffffff; border: 2px solid #0ea5a4; width: 14px; height: 14px; margin: -6px 0; border-radius: 9px; }
QSlider::handle:horizontal:hover { border-color: #0879be; }
QSlider::groove:horizontal:disabled { background: #eef1f4; }
QSlider::handle:horizontal:disabled { border-color: #c3ccd6; }
QDialog { background: #f6f8fa; }
"""

DARK_STYLE = r"""
* { outline: none; }
QMainWindow, QWidget { background: #0c111b; color: #dce5f2; }
QLabel { background: transparent; }
QToolTip { background: rgba(32, 42, 58, 238); color: #eef5ff; border: 1px solid #384962; border-radius: 7px; padding: 7px 9px; }
QFrame#topBar, QFrame#statusCard, QFrame#panel, QFrame#composerCard, QFrame#motorCard, QFrame#healthCard {
    background: rgba(18, 26, 39, 235); border: 1px solid rgba(43, 59, 80, 220); border-radius: 13px;
}
QLabel#brand { color: #f4f8ff; font-size: 20px; font-weight: 700; letter-spacing: 1px; }
QLabel#muted { color: #78879b; }
QLabel#hint { color: #67768a; font-size: 12px; }
QLabel#sectionTitle { color: #dff3ff; font-size: 15px; font-weight: 650; }
QLabel#metric { color: #f7fbff; font-size: 23px; font-weight: 700; }
QLabel#cardValue { color: #f7fbff; font-size: 17px; font-weight: 700; }
QLabel#mono { font-family: 'Cascadia Mono', Consolas; }
QLabel#monoBig { font-family: 'Cascadia Mono', Consolas; font-size: 15px; color: #5fd6d2; }
QLabel#chip { border-radius: 9px; padding: 3px 9px; font-size: 12px; font-weight: 650; }
QLabel#chipOnline { background: #102a29; color: #4be0bd; border: 1px solid #1b403c; border-radius: 9px; padding: 3px 9px; font-size: 12px; font-weight: 650; }
QLabel#chipOffline { background: #141b27; color: #68768a; border: 1px solid #202a39; border-radius: 9px; padding: 3px 9px; font-size: 12px; font-weight: 650; }
QLabel#chipWarn { background: #2c2417; color: #f0b662; border: 1px solid #483721; border-radius: 9px; padding: 3px 9px; font-size: 12px; font-weight: 650; }
QLabel#chipTx { background: #12283b; color: #7cc4ff; border-radius: 9px; padding: 2px 8px; font-size: 11px; font-weight: 700; }
QLabel#chipRx { background: #102a24; color: #46dcae; border-radius: 9px; padding: 2px 8px; font-size: 11px; font-weight: 700; }
QFrame#pollStatusCard { background: #10252d; border: 1px solid #1c3c47; border-radius: 10px; }
QFrame#divider { background: #1d2938; max-height: 1px; border: none; }
QLabel#pollValue { color: #70d5e8; font-family: 'Cascadia Mono', Consolas; font-weight: 650; }
QPushButton { background: rgba(25, 35, 52, 225); border: 1px solid #2a384d; border-radius: 9px; padding: 8px 14px; min-height: 22px; color: #dbe6f4; }
QPushButton:hover { background: #223048; border-color: #3e526d; color: #f4f8ff; }
QPushButton:pressed { background: #152032; }
QPushButton:checked { background: #173a44; border-color: #2a7a72; color: #6ff0df; }
QPushButton#primary { background: #00bfa5; border-color: #00bfa5; color: #061b18; font-weight: 700; }
QPushButton#primary:hover { background: #1bd7bc; }
QPushButton#accent { background: #17c3c1; border-color: #17c3c1; color: #05201f; font-weight: 700; }
QPushButton#accent:hover { background: #31dbd8; }
QPushButton#danger { color: #ff7e8d; }
QPushButton#danger:hover { background: #2a1a20; border-color: #5c3038; }
QPushButton#danger:disabled { color: #5a6575; background: #131b27; border-color: #222d3d; }
QPushButton#primary:disabled, QPushButton#accent:disabled { background: #172231; border-color: #243044; color: #5f6c80; }
QPushButton#ghost { background: transparent; border-color: transparent; color: #8695a9; }
QPushButton#ghost:hover { background: #182538; border-color: transparent; color: #dff3ff; }
QPushButton#sendButton { min-height: 40px; font-size: 15px; }
QPushButton:disabled { color: #566277; background: #141b27; border-color: #202a39; }
QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox { background: rgba(13, 20, 32, 230); border: 1px solid #29374b; border-radius: 9px; padding: 7px 10px; min-height: 22px; selection-background-color: #00a58f; }
QSpinBox, QDoubleSpinBox { padding-right: 24px; }
QSpinBox:hover, QDoubleSpinBox:hover { border-color: #3c506b; }
QComboBox:hover, QLineEdit:hover { border-color: #3c506b; }
QSpinBox::up-button, QDoubleSpinBox::up-button { subcontrol-origin: border; subcontrol-position: top right; width: 17px; margin: 4px 5px 0 0; border: none; background: transparent; border-top-right-radius: 6px; }
QSpinBox::down-button, QDoubleSpinBox::down-button { subcontrol-origin: border; subcontrol-position: bottom right; width: 17px; margin: 0 5px 4px 0; border: none; background: transparent; border-bottom-right-radius: 6px; }
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow { image: url("{assets}/spin_up_dark.png"); width: 11px; height: 8px; }
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow { image: url("{assets}/spin_down_dark.png"); width: 11px; height: 8px; }
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover, QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover { background: rgba(35, 213, 188, 80); }
QComboBox::drop-down { border: none; width: 22px; }
QComboBox QAbstractItemView { background: #111b29; border: 1px solid #29374b; border-radius: 9px; padding: 4px; selection-background-color: #1d5266; selection-color: #eafffb; outline: none; }
QCheckBox { spacing: 8px; color: #adbacb; background: transparent; }
QCheckBox::indicator { width: 16px; height: 16px; border: 1px solid #40516a; border-radius: 4px; background: #0d1420; }
QCheckBox::indicator:checked { background: #00bfa5; border-color: #00bfa5; }
QTabWidget::pane { border: 1px solid #202d3f; background: rgba(16, 24, 36, 225); border-radius: 12px; top: -1px; }
QTabBar::tab { background: rgba(16, 23, 35, 220); color: #8290a3; padding: 11px 15px; min-width: 50px; border-bottom: 2px solid transparent; }
QTabBar::tab:selected { color: #23d5bc; background: rgba(22, 34, 50, 240); border-bottom: 2px solid #23d5bc; }
QTabBar#mainViewTabs { background: #111b29; border: 1px solid #26364b; border-radius: 11px; padding: 3px; }
QTabBar#mainViewTabs::tab { background: transparent; border: none; border-radius: 8px; padding: 8px 16px; margin: 0 1px; min-width: 64px; }
QTabBar#mainViewTabs::tab:selected { background: #203047; color: #23d5bc; font-weight: 700; }
QTabBar#mainViewTabs::tab:hover:!selected { background: #182538; color: #b8c8db; }
QTabWidget#sideTabs::pane { border-radius: 13px; }
QTabWidget#settingsTabs::pane { border: 1px solid #202d3f; border-radius: 11px; top: -1px; }
QTabWidget#settingsTabs > QTabBar::tab { background: transparent; border: none; border-radius: 8px; padding: 8px 15px; margin: 3px 1px; }
QTabWidget#settingsTabs > QTabBar::tab:selected { background: #203047; color: #23d5bc; font-weight: 700; }
QTabWidget#settingsTabs > QTabBar::tab:hover:!selected { background: #182538; color: #b8c8db; }
QTableView, QTableWidget, QTreeWidget, QListWidget { background: #0e1520; alternate-background-color: #111b29; border: none; gridline-color: #1b2636; selection-background-color: #183b42; selection-color: #eafffb; }
QTableWidget::item, QTreeWidget::item, QListWidget::item { padding: 3px 4px; }
QListWidget::item { padding: 6px 6px; border-radius: 6px; }
QTableWidget::item:selected, QTreeWidget::item:selected, QListWidget::item:selected { background: #1b4a5e; color: #eafffb; }
QHeaderView::section { background: #141e2c; color: #8190a5; border: none; border-bottom: 1px solid #233146; padding: 8px; font-weight: 600; }
QPlainTextEdit, QTextEdit { background: #0a1019; border: none; color: #b8c8db; selection-background-color: #155e56; font-family: Consolas, 'Cascadia Mono'; }
QPlainTextEdit#rawPreview { background: #0b1620; border: 1px solid #1e3040; border-radius: 9px; color: #6fe3dd; font-family: 'Cascadia Mono', Consolas; font-size: 16px; padding: 8px 10px; }
QScrollBar:vertical { width: 9px; background: transparent; margin: 2px; }
QScrollBar::handle:vertical { background: #2c394b; border-radius: 4px; min-height: 28px; }
QScrollBar:horizontal { height: 9px; background: transparent; margin: 2px; }
QScrollBar::handle:horizontal { background: #2c394b; border-radius: 4px; min-width: 28px; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollArea { border: none; background: transparent; }
QSplitter::handle { background: #151f2d; width: 2px; height: 2px; }
QStatusBar { background: #0a0f17; color: #75849a; }
QMenu { background: rgba(22, 32, 47, 238); border: 1px solid rgba(64, 82, 108, 210); border-radius: 12px; padding: 8px; font-size: 15px; }
QMenu::item { padding: 9px 28px 9px 14px; border-radius: 8px; margin: 1px 0; }
QMenu::item:selected { background: rgba(39, 59, 84, 225); }
QMenu::separator { height: 1px; background: rgba(79, 97, 122, 150); margin: 6px 10px; }
QSlider::groove:horizontal { height: 6px; background: #1b293b; border-radius: 3px; }
QSlider::sub-page:horizontal { background: #12b3ad; border-radius: 3px; }
QSlider::handle:horizontal { background: #0d1620; border: 2px solid #35ded4; width: 14px; height: 14px; margin: -6px 0; border-radius: 9px; }
QSlider::handle:horizontal:hover { border-color: #7cf5e8; }
QSlider::groove:horizontal:disabled { background: #182333; }
QSlider::handle:horizontal:disabled { border-color: #33455c; }
QDialog { background: #0f1825; }
"""

APP_STYLE = LIGHT_STYLE

_ASSET_DIR = Path(__file__).with_name("assets").as_posix()


def style_for(theme: str) -> str:
    base = DARK_STYLE if theme == "dark" else LIGHT_STYLE
    return base.replace("{assets}", _ASSET_DIR)
