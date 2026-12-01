"""CAN Studio application entry point."""

from __future__ import annotations

import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication

from can_studio.core.settings import Settings
from can_studio.ui.icon import app_icon
from can_studio.ui.main_window import MainWindow
from can_studio.ui.styles import style_for


def main() -> int:
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setApplicationName("CAN Studio")
    app.setOrganizationName("CANStudio")
    app.setWindowIcon(app_icon())

    settings = Settings()
    theme = settings.text("ui/theme", "light")
    app.setProperty("theme", theme)
    app.setFont(QFont("Microsoft YaHei UI", 13))
    app.setStyle("Fusion")
    app.setStyleSheet(style_for(theme))

    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
