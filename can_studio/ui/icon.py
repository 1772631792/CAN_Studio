"""Runtime-drawn application icon (no binary assets required)."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPen, QPixmap


def app_pixmap(size: int = 64) -> QPixmap:
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    gradient = QLinearGradient(0, 0, size, size)
    gradient.setColorAt(0.0, QColor("#0b3b53"))
    gradient.setColorAt(0.55, QColor("#087a97"))
    gradient.setColorAt(1.0, QColor("#12c4b6"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(gradient)
    radius = size * 0.24
    painter.drawRoundedRect(QRectF(1, 1, size - 2, size - 2), radius, radius)

    glow = QColor("#ffffff")
    glow.setAlpha(36)
    painter.setBrush(glow)
    painter.drawEllipse(QRectF(size * 0.16, size * 0.10, size * 0.68, size * 0.68))

    pen = QPen(QColor("#f2fffd"), max(1.6, size * 0.075))
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    points = [
        (0.13, 0.55),
        (0.28, 0.55),
        (0.34, 0.34),
        (0.44, 0.72),
        (0.54, 0.40),
        (0.62, 0.62),
        (0.72, 0.55),
        (0.87, 0.55),
    ]
    previous = None
    for x, y in points:
        point = QPointF(size * x, size * y)
        if previous is not None:
            painter.drawLine(previous, point)
        previous = point

    painter.setPen(QPen(QColor(255, 255, 255, 120), max(1.0, size * 0.035)))
    painter.drawLine(QPointF(size * 0.16, size * 0.80), QPointF(size * 0.84, size * 0.80))
    painter.end()
    return pixmap


def app_icon() -> QIcon:
    icon = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        icon.addPixmap(app_pixmap(size))
    return icon
