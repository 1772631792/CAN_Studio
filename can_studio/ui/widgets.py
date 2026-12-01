"""Self-drawn widgets: side navigation, oscilloscope, gauge, bitmap and cards."""

from __future__ import annotations

from collections import deque
from itertools import islice
import math

from PySide6.QtCore import QPoint, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPalette,
    QPen,
    QRegion,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSizePolicy,
    QSlider,
    QTabBar,
    QVBoxLayout,
    QWidget,
)

from ..core.control import MODE_LABELS
from ..core.protocols import Device, model_info


def _is_dark(widget: QWidget) -> bool:
    app = QApplication.instance()
    theme = app.property("theme") if app is not None else None
    if theme in ("light", "dark"):
        return theme == "dark"
    return widget.palette().color(QPalette.ColorRole.Window).lightness() < 110


class HorizontalTextSideTabBar(QTabBar):
    """Rounded east-side navigation with horizontal labels and hover glow."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._hovered_index = -1
        self.setObjectName("sideNavTabs")
        self.setDrawBase(False)
        self.setExpanding(False)
        self.setMouseTracking(True)

    def tabSizeHint(self, index: int) -> QSize:  # noqa: N802
        return QSize(max(96, self.fontMetrics().horizontalAdvance(self.tabText(index)) + 28), 52)

    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        dark = _is_dark(self)

        if self.count():
            group_rect = self.tabRect(0)
            for index in range(1, self.count()):
                group_rect = group_rect.united(self.tabRect(index))
            painter.setPen(QPen(QColor("#26364b" if dark else "#d2dbe5"), 1))
            painter.setBrush(QColor("#111b29" if dark else "#e3e9ef"))
            painter.drawRoundedRect(QRectF(group_rect).adjusted(0.5, 0.5, -0.5, -0.5), 12, 12)

        for index in range(self.count()):
            rect = QRectF(self.tabRect(index)).adjusted(4, 4, -4, -4)
            selected = index == self.currentIndex()
            hovered = index == self._hovered_index and not selected
            if hovered:
                glow = QColor("#23d5bc" if dark else "#51b6e5")
                glow.setAlpha(26)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(glow)
                painter.drawRoundedRect(rect.adjusted(-2, -2, 2, 2), 11, 11)
                painter.setBrush(QColor("#182538" if dark else "#edf6fb"))
                painter.drawRoundedRect(rect, 9, 9)
            elif selected:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor("#203047" if dark else "#ffffff"))
                painter.drawRoundedRect(rect, 9, 9)

            if selected:
                painter.setPen(QColor("#23d5bc" if dark else "#0877bb"))
            elif hovered:
                painter.setPen(QColor("#b8dbea" if dark else "#176f9f"))
            else:
                painter.setPen(QColor("#8290a3" if dark else "#68778a"))
            font = painter.font()
            font.setPointSize(13)
            font.setBold(selected)
            painter.setFont(font)
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self.tabText(index))

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        index = self.tabAt(event.position().toPoint())
        if index != self._hovered_index:
            self._hovered_index = index
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hovered_index = -1
        self.update()
        super().leaveEvent(event)


class GlassMenu(QMenu):
    """A clipped rounded menu that keeps the treatment for submenus."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.setWindowOpacity(1.0)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()), 12, 12)
        self.setMask(QRegion(path.toFillPolygon().toPolygon()))

    def addMenu(self, menu_or_title):  # noqa: N802
        if isinstance(menu_or_title, str):
            submenu = GlassMenu(menu_or_title, self)
            super().addMenu(submenu)
            return submenu
        return super().addMenu(menu_or_title)


class LivePlotWidget(QWidget):
    """Dependency-free oscilloscope with zoom, pan, legend toggles and inspection."""

    viewport_changed = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(260)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._series: dict[str, deque[float]] = {}
        self._colors: dict[str, QColor] = {}
        self._hidden: set[str] = set()
        self._capacity = 5000
        self._base_window = 500
        self._x_zoom = 1.0
        self._y_zoom = 1.0
        self._history_offset = 0
        self._drag_origin: QPoint | None = None
        self._drag_offset = 0
        self._cursor_pos: QPoint | None = None
        self._inspection_enabled = False
        self._legend_rows: list[tuple[QRectF, str]] = []
        self._channel_menu_builder = None
        self._repaint_timer = QTimer(self)
        self._repaint_timer.setSingleShot(True)
        self._repaint_timer.setInterval(33)
        self._repaint_timer.timeout.connect(self.update)

    # -- data --------------------------------------------------------------
    def _schedule_repaint(self) -> None:
        if not self._repaint_timer.isActive():
            self._repaint_timer.start()

    def add_sample(self, name: str, value: float, color: str) -> None:
        self.register_series(name, color)
        number = float(value)
        if not math.isfinite(number):
            return
        self._series[name].append(number)
        self._schedule_repaint()

    def register_series(self, name: str, color: str, visible: bool = True) -> None:
        changed = False
        if name not in self._series:
            self._series[name] = deque(maxlen=self._capacity)
            changed = True
        new_color = QColor(color)
        if self._colors.get(name) != new_color:
            self._colors[name] = new_color
            changed = True
        if not visible and name not in self._hidden:
            self._hidden.add(name)
            changed = True
        if changed:
            self._schedule_repaint()

    def set_series_visible(self, name: str, visible: bool) -> None:
        if visible:
            self._hidden.discard(name)
        else:
            self._hidden.add(name)
        self.update()

    def series_names(self) -> list[str]:
        return list(self._series)

    def remove_series(self, name: str) -> None:
        self._series.pop(name, None)
        self._colors.pop(name, None)
        self._hidden.discard(name)
        self._clamp_history_offset()
        self.update()

    def rename_series(self, old_name: str, new_name: str) -> None:
        if old_name == new_name or old_name not in self._series:
            return
        self._series[new_name] = self._series.pop(old_name)
        if old_name in self._colors:
            self._colors[new_name] = self._colors.pop(old_name)
        if old_name in self._hidden:
            self._hidden.remove(old_name)
            self._hidden.add(new_name)
        self.update()

    def clear(self) -> None:
        for series in self._series.values():
            series.clear()
        self._history_offset = 0
        self.update()

    def clear_all_series(self) -> None:
        self._series.clear()
        self._colors.clear()
        self._hidden.clear()
        self._history_offset = 0
        self.update()

    def reset_view(self) -> None:
        self._x_zoom = 1.0
        self._y_zoom = 1.0
        self._history_offset = 0
        self._emit_view_state()
        self.update()

    def view_state(self) -> dict[str, float]:
        return {"x_zoom": self._x_zoom, "y_zoom": self._y_zoom}

    def restore_view_state(self, state: dict) -> None:
        self._x_zoom = max(0.2, min(25.0, float(state.get("x_zoom", 1.0))))
        self._y_zoom = max(0.2, min(50.0, float(state.get("y_zoom", 1.0))))
        self._history_offset = 0
        self._emit_view_state()
        self.update()

    def show_all_channels(self) -> None:
        self._hidden.clear()
        self.update()

    def set_inspection_enabled(self, enabled: bool) -> None:
        self._inspection_enabled = bool(enabled)
        self.update()

    # -- viewport ----------------------------------------------------------
    def _window_size(self) -> int:
        return max(20, int(self._base_window / self._x_zoom))

    def _max_sample_count(self) -> int:
        return max((len(series) for series in self._series.values()), default=0)

    def _clamp_history_offset(self) -> None:
        maximum = max(0, self._max_sample_count() - self._window_size())
        self._history_offset = max(0, min(self._history_offset, maximum))

    def _emit_view_state(self) -> None:
        self.viewport_changed.emit(self._view_state_text())

    def _view_state_text(self) -> str:
        mode = "最新" if self._history_offset == 0 else f"回看 {self._history_offset} 点"
        return f"横向 {self._x_zoom:.2f}×  ·  纵向 {self._y_zoom:.2f}×  ·  {mode}"

    def _plot_rect(self) -> QRectF:
        return QRectF(64, 18, max(20, self.width() - 82), max(20, self.height() - 58))

    def _visible_samples(self, series: deque[float]) -> list[float]:
        newest_first = list(
            islice(
                reversed(series),
                self._history_offset,
                self._history_offset + self._window_size(),
            )
        )
        newest_first.reverse()
        return newest_first

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        steps = event.angleDelta().y() / 120.0
        if not steps:
            return
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self._y_zoom = max(0.2, min(50.0, self._y_zoom * (1.18 ** steps)))
        elif event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self._history_offset += int(-steps * max(1, self._window_size() / 12))
        else:
            old_window = self._window_size()
            self._x_zoom = max(0.2, min(25.0, self._x_zoom * (1.18 ** steps)))
            plot = self._plot_rect()
            ratio = max(0.0, min(1.0, (event.position().x() - plot.left()) / max(1.0, plot.width())))
            self._history_offset += int((old_window - self._window_size()) * (1.0 - ratio))
        self._clamp_history_offset()
        self._emit_view_state()
        self.update()
        event.accept()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            for rect, name in self._legend_rows:
                if rect.contains(event.position()):
                    if name in self._hidden:
                        self._hidden.remove(name)
                    else:
                        self._hidden.add(name)
                    self.update()
                    return
            if self._plot_rect().contains(event.position()):
                self._drag_origin = event.position().toPoint()
                self._drag_offset = self._history_offset
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
        elif event.button() == Qt.MouseButton.RightButton:
            self._show_context_menu(event.globalPosition().toPoint())

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self._cursor_pos = event.position().toPoint()
        if self._drag_origin is not None:
            dx = event.position().x() - self._drag_origin.x()
            samples_per_pixel = self._window_size() / max(1.0, self._plot_rect().width())
            self._history_offset = self._drag_offset + int(dx * samples_per_pixel)
            self._clamp_history_offset()
            self._emit_view_state()
        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_origin = None
            self.unsetCursor()

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._cursor_pos = None
        self.update()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.reset_view()

    def _show_context_menu(self, global_pos: QPoint) -> None:
        menu = GlassMenu(self)
        if self._channel_menu_builder is not None:
            self._channel_menu_builder(menu)
            menu.addSeparator()
        reset = menu.addAction("自动适应 / 复位视图")
        latest = menu.addAction("回到最新数据")
        show_all = menu.addAction("显示全部通道")
        hide_all = menu.addAction("隐藏全部通道")
        chosen = menu.exec(global_pos)
        if chosen == reset:
            self.reset_view()
        elif chosen == latest:
            self._history_offset = 0
            self._emit_view_state()
            self.update()
        elif chosen == show_all:
            self.show_all_channels()
        elif chosen == hide_all:
            self._hidden = set(self._series)
            self.update()

    def set_channel_menu_builder(self, builder) -> None:
        """Let the window add channel-binding submenus to the right-click menu."""
        self._channel_menu_builder = builder

    # -- painting ----------------------------------------------------------
    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        dark = _is_dark(self)
        bg = QColor("#0a1019") if dark else QColor("#ffffff")
        grid = QColor("#233043") if dark else QColor("#e1e7ee")
        text = QColor("#8493a8") if dark else QColor("#738195")
        painter.fillRect(self.rect(), bg)

        plot = self._plot_rect()
        painter.setPen(QPen(grid, 1))
        for step in range(6):
            y = plot.top() + plot.height() * step / 5
            painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
        for step in range(11):
            x = plot.left() + plot.width() * step / 10
            painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))

        visible_data = {
            name: self._visible_samples(series)
            for name, series in self._series.items()
            if name not in self._hidden
        }
        values = [value for series in visible_data.values() for value in series]
        painter.setPen(text)
        if values:
            low, high = min(values), max(values)
            if low == high:
                padding = max(abs(low) * 0.1, 1.0)
                low -= padding
                high += padding
            else:
                padding = (high - low) * 0.08
                low -= padding
                high += padding
            center = (low + high) / 2
            half = (high - low) / (2 * self._y_zoom)
            low, high = center - half, center + half

            if low < 0 < high:
                zero_y = plot.bottom() - (0 - low) / max(1e-15, high - low) * plot.height()
                painter.setPen(QPen(QColor("#c9d4df" if not dark else "#2b3b50"), 1, Qt.PenStyle.DashLine))
                painter.drawLine(QPointF(plot.left(), zero_y), QPointF(plot.right(), zero_y))

            painter.setFont(QFont("Cascadia Mono", 8))
            painter.drawText(QRectF(2, plot.top() - 8, 57, 18), Qt.AlignmentFlag.AlignRight, f"{high:.4g}")
            painter.drawText(QRectF(2, plot.bottom() - 9, 57, 18), Qt.AlignmentFlag.AlignRight, f"{low:.4g}")
            for name, samples in visible_data.items():
                if not samples:
                    continue
                path = QPainterPath()
                divisor = max(1, len(samples) - 1)
                for index, value in enumerate(samples):
                    x = plot.left() + plot.width() * index / divisor
                    y = plot.bottom() - (value - low) / max(1e-15, high - low) * plot.height()
                    if index == 0:
                        path.moveTo(x, y)
                    else:
                        path.lineTo(x, y)
                painter.setPen(QPen(self._colors.get(name, QColor("#08b9a1")), 1.7))
                painter.drawPath(path)
        else:
            message = (
                "已绑定通道，等待对应 ID 的数据"
                if self._series
                else "右键绑定通道：选择 ID → 信号"
            )
            painter.setFont(QFont("Microsoft YaHei UI", 10))
            painter.drawText(plot, Qt.AlignmentFlag.AlignCenter, message)

        self._legend_rows.clear()
        if self._series:
            names = list(self._series)[:12]
            row_height = 21
            legend_width = min(260, max(155, max((len(name) for name in names), default=8) * 11 + 44))
            legend = QRectF(
                plot.right() - legend_width - 8,
                plot.top() + 8,
                legend_width,
                12 + row_height * len(names),
            )
            legend_bg = QColor(15, 24, 36, 220) if dark else QColor(255, 255, 255, 232)
            painter.setPen(QPen(grid, 1))
            painter.setBrush(legend_bg)
            painter.drawRoundedRect(legend, 6, 6)
            painter.setFont(QFont("Microsoft YaHei UI", 9))
            for index, name in enumerate(names):
                row = QRectF(
                    legend.left() + 5,
                    legend.top() + 6 + index * row_height,
                    legend.width() - 10,
                    row_height,
                )
                self._legend_rows.append((row, name))
                color = self._colors.get(name, QColor("#08b9a1"))
                if name in self._hidden:
                    color.setAlpha(70)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(color)
                painter.drawEllipse(QRectF(row.left() + 5, row.top() + 5, 9, 9))
                painter.setPen(
                    QColor(text.red(), text.green(), text.blue(), 100 if name in self._hidden else 255)
                )
                label = name if len(name) <= 24 else name[:23] + "…"
                painter.drawText(QRectF(row.left() + 22, row.top() + 1, row.width() - 25, 18), label)

        if self._cursor_pos and plot.contains(QPointF(self._cursor_pos)):
            cursor_pen = QPen(QColor(80, 150, 190, 125), 1, Qt.PenStyle.DashLine)
            painter.setPen(cursor_pen)
            painter.drawLine(
                QPointF(self._cursor_pos.x(), plot.top()),
                QPointF(self._cursor_pos.x(), plot.bottom()),
            )
            painter.drawLine(
                QPointF(plot.left(), self._cursor_pos.y()),
                QPointF(plot.right(), self._cursor_pos.y()),
            )
            if self._inspection_enabled and visible_data:
                ratio = max(
                    0.0,
                    min(1.0, (self._cursor_pos.x() - plot.left()) / max(1.0, plot.width())),
                )
                longest = max((len(samples) for samples in visible_data.values()), default=0)
                sample_index = min(max(0, round(ratio * max(0, longest - 1))), max(0, longest - 1))
                rows: list[tuple[str, float, QColor]] = []
                for name, samples in visible_data.items():
                    if not samples:
                        continue
                    index = min(sample_index, len(samples) - 1)
                    value = samples[index]
                    rows.append((name, value, self._colors.get(name, QColor("#08b9a1"))))
                    x = plot.left() + plot.width() * index / max(1, len(samples) - 1)
                    y = plot.bottom() - (value - low) / max(1e-15, high - low) * plot.height()
                    painter.setPen(QPen(bg, 1))
                    painter.setBrush(self._colors.get(name, QColor("#08b9a1")))
                    painter.drawEllipse(QPointF(x, y), 4.5, 4.5)
                if rows:
                    desired_width = max(320.0, max(len(name) for name, _value, _color in rows) * 11.0 + 185.0)
                    panel_width = min(max(220.0, plot.width() - 20.0), min(440.0, desired_width))
                    panel_height = 28.0 + min(12, len(rows)) * 22.0
                    panel_x = self._cursor_pos.x() + 14.0
                    if panel_x + panel_width > plot.right():
                        panel_x = max(plot.left() + 6.0, self._cursor_pos.x() - panel_width - 14.0)
                    panel_y = max(
                        plot.top() + 6.0,
                        min(self._cursor_pos.y() + 12.0, plot.bottom() - panel_height - 6.0),
                    )
                    panel = QRectF(panel_x, panel_y, panel_width, panel_height)
                    painter.setPen(QPen(grid, 1))
                    painter.setBrush(QColor(15, 24, 36, 238) if dark else QColor(255, 255, 255, 245))
                    painter.drawRoundedRect(panel, 6, 6)
                    painter.setFont(QFont("Microsoft YaHei UI", 10))
                    painter.setPen(text)
                    painter.drawText(
                        QRectF(panel.left() + 10, panel.top() + 4, panel.width() - 20, 20),
                        f"样本 #{sample_index + 1}",
                    )
                    for row_index, (name, value, color) in enumerate(rows[:12]):
                        y = panel.top() + 28 + row_index * 22
                        painter.setPen(Qt.PenStyle.NoPen)
                        painter.setBrush(color)
                        painter.drawEllipse(QRectF(panel.left() + 10, y + 5, 8, 8))
                        painter.setPen(text)
                        label = name if len(name) <= 30 else name[:29] + "…"
                        painter.drawText(QRectF(panel.left() + 25, y, panel.width() - 175, 19), label)
                        painter.drawText(
                            QRectF(panel.right() - 145, y, 135, 19),
                            Qt.AlignmentFlag.AlignRight,
                            f"{value:.8g}",
                        )


class GaugeWidget(QWidget):
    """Compact 240° arc gauge used by the motor cards."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._value = 0.0
        self._minimum = -9000.0
        self._maximum = 9000.0
        self._caption = "转速"
        self._unit = "rpm"
        self._color = QColor("#0ea5a4")
        self._symmetric = True
        self.setMinimumSize(150, 104)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

    def set_range(self, minimum: float, maximum: float, symmetric: bool = True) -> None:
        self._minimum = float(minimum)
        self._maximum = float(maximum)
        self._symmetric = symmetric
        self.update()

    def set_caption(self, caption: str, unit: str) -> None:
        self._caption = caption
        self._unit = unit
        self.update()

    def set_color(self, color: str) -> None:
        self._color = QColor(color)
        self.update()

    def set_value(self, value: float) -> None:
        try:
            self._value = float(value)
        except (TypeError, ValueError):
            return
        self.update()

    # -- painting ----------------------------------------------------------
    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        dark = _is_dark(self)
        text = QColor("#f2f7ff" if dark else "#1d2c3f")
        muted = QColor("#7c8ba0" if dark else "#8a97a6")
        track = QColor("#1e2c3d" if dark else "#e6ecf2")

        side = max(80.0, min(self.width() - 10.0, (self.height() - 20.0) * 1.12))
        rect = QRectF((self.width() - side) / 2, 6, side, side)
        thickness = max(7.0, side * 0.055)
        arc_rect = rect.adjusted(thickness, thickness, -thickness, -thickness)

        painter.setPen(QPen(track, thickness, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawArc(arc_rect, 210 * 16, -240 * 16)

        span = self._maximum - self._minimum
        fraction = 0.0 if span == 0 else (self._value - self._minimum) / span
        fraction = max(0.0, min(1.0, fraction))
        start_fraction = 0.5 if self._symmetric else 0.0
        if abs(fraction - start_fraction) > 0.002:
            color = QColor(self._color)
            if not color.isValid():
                color = QColor("#0ea5a4")
            painter.setPen(QPen(color, thickness, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawArc(
                arc_rect,
                int((210 - 240 * start_fraction) * 16),
                int(-240 * (fraction - start_fraction) * 16),
            )

        painter.setPen(QPen(track.darker(108), 1))
        for index in range(9):
            angle = math.radians(210 - 240 * index / 8)
            radius = arc_rect.width() / 2
            center = arc_rect.center()
            inner = radius - thickness / 2 - 4
            outer = inner - 4
            painter.drawLine(
                QPointF(center.x() + math.cos(angle) * inner, center.y() - math.sin(angle) * inner),
                QPointF(center.x() + math.cos(angle) * outer, center.y() - math.sin(angle) * outer),
            )

        value_font = QFont("Cascadia Mono", max(13, int(side * 0.135)))
        value_font.setBold(True)
        painter.setFont(value_font)
        painter.setPen(text)
        value_text = f"{self._value:,.0f}" if abs(self._value) >= 100 else f"{self._value:.2f}"
        center = arc_rect.center()
        painter.drawText(
            QRectF(center.x() - side / 2, center.y() - side * 0.20, side, side * 0.28),
            Qt.AlignmentFlag.AlignCenter,
            value_text,
        )
        painter.setFont(QFont("Microsoft YaHei UI", 9))
        painter.setPen(muted)
        painter.drawText(
            QRectF(center.x() - side / 2, center.y() + side * 0.08, side, 18),
            Qt.AlignmentFlag.AlignCenter,
            f"{self._caption} · {self._unit}",
        )


class BitMatrixWidget(QWidget):
    """Byte/bit grid so the frame payload stops being a wall of hex."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._data = b""
        self.setMinimumHeight(182)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

    def set_data(self, data: bytes) -> None:
        self._data = bytes(data or b"")
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(330, 190)

    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        dark = _is_dark(self)
        text = QColor("#8fa0b5" if dark else "#7b8898")
        strong = QColor("#dce8f6" if dark else "#2b3a4d")
        accent = QColor("#23d5bc" if dark else "#0ea5a4")
        cell_bg = QColor("#101b29" if dark else "#f2f6fa")
        cell_on = QColor(35, 213, 188, 42) if dark else QColor(14, 165, 164, 26)

        left = 34.0
        top = 24.0
        width = self.width() - left - 6
        height = self.height() - top - 22
        cols = 8
        rows = 8
        cell_w = width / cols
        cell_h = height / rows
        gap = 3.0

        painter.setFont(QFont("Cascadia Mono", 8))
        painter.setPen(text)
        for column in range(cols):
            painter.drawText(
                QRectF(left + column * cell_w, 2, cell_w, top - 4),
                Qt.AlignmentFlag.AlignCenter,
                f"B{column}",
            )
        for row in range(rows):
            painter.drawText(
                QRectF(0, top + row * cell_h, left - 6, cell_h),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                f"b{7 - row}",
            )

        for column in range(cols):
            value = self._data[column] if column < len(self._data) else None
            for row in range(rows):
                bit_index = 7 - row
                rect = QRectF(
                    left + column * cell_w + gap,
                    top + row * cell_h + gap,
                    cell_w - gap * 2,
                    cell_h - gap * 2,
                )
                is_set = value is not None and bool((value >> bit_index) & 1)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(cell_on if is_set else cell_bg)
                painter.drawRoundedRect(rect, 3, 3)
                if is_set:
                    painter.setPen(accent)
                else:
                    painter.setPen(QColor(text.red(), text.green(), text.blue(), 90))
                painter.setFont(QFont("Cascadia Mono", 8))
                painter.drawText(
                    rect,
                    Qt.AlignmentFlag.AlignCenter,
                    "1" if is_set else "·" if value is None else "0",
                )

        painter.setFont(QFont("Cascadia Mono", 8))
        painter.setPen(text)
        painter.drawText(
            QRectF(left, self.height() - 16, width, 14),
            Qt.AlignmentFlag.AlignLeft,
            "  ".join(f"{value:02X}" for value in self._data) or "空帧",
        )
        painter.setPen(strong)


class MotorCard(QFrame):
    """One motor dashboard card with a live gauge and a target slider."""

    target_changed = Signal(str, float)
    mode_changed = Signal(str, str)
    pid_requested = Signal(str)
    zero_toggled = Signal(str, bool)
    unbind_requested = Signal(int, bool)

    def __init__(self, device: Device, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("motorCard")
        self.device = device
        self._state: dict[str, float] = {}
        self._online = False
        self._touched = False
        self._syncing = False
        self.setMinimumWidth(330)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        info = model_info(device.model)
        root = QVBoxLayout(self)
        root.setContentsMargins(15, 9, 15, 9)
        root.setSpacing(4)

        header = QHBoxLayout()
        header.setSpacing(8)
        dot = QLabel()
        dot.setFixedSize(10, 10)
        dot.setStyleSheet(f"background:{device.color};border-radius:5px;")
        header.addWidget(dot)
        name = QLabel(device.name)
        name.setStyleSheet("font-size:15px;font-weight:700;")
        header.addWidget(name)
        header.addStretch()
        self.mode_combo = QComboBox()
        for mode in device.control_modes:
            self.mode_combo.addItem(MODE_LABELS.get(mode, mode), mode)
        index = self.mode_combo.findData(device.control_mode)
        self.mode_combo.setCurrentIndex(index if index >= 0 else 0)
        self.mode_combo.setFixedWidth(96)
        self.mode_combo.setToolTip("直控：滑块直接给电流/电压；速度环：PID 稳速；位置环：位置→速度串级")
        self.mode_combo.setEnabled(len(device.control_modes) > 1)
        self.mode_combo.currentIndexChanged.connect(self._mode_selected)
        header.addWidget(self.mode_combo)
        self.status_chip = QLabel("离线")
        self.status_chip.setObjectName("chipOffline")
        header.addWidget(self.status_chip)
        unbind = QPushButton("×", objectName="ghost")
        unbind.setFixedWidth(22)
        unbind.setToolTip("从仪表盘移除（设备还在设备库，右键它即可加回）")
        unbind.setStyleSheet("padding:0;min-height:18px;font-size:15px;")
        unbind.clicked.connect(
            lambda: self.unbind_requested.emit(self.device.feedback_id, False)
        )
        header.addWidget(unbind)
        root.addLayout(header)

        body = QHBoxLayout()
        body.setSpacing(10)
        self.gauge = GaugeWidget()
        self.gauge.set_color(device.color)
        if device.family == "dm_mit":
            self.gauge.set_range(-12.5, 12.5)
            self.gauge.set_caption("位置", "rad")
        else:
            self.gauge.set_range(-info.get("gauge_max", 9000.0), info.get("gauge_max", 9000.0))
            self.gauge.set_caption("转速", info.get("gauge_unit", "rpm"))
        body.addWidget(self.gauge, 1)

        metrics = QVBoxLayout()
        metrics.setSpacing(3)
        self.metric_labels: list[tuple[QLabel, QLabel]] = []
        metric_names = (
            ("电流", "A"), ("温度", "°C"), ("机械角", "°")
        ) if device.family != "dm_mit" else (
            ("速度", "rad/s"), ("力矩", "Nm"), ("线圈温度", "°C")
        )
        for title, unit in metric_names:
            row = QHBoxLayout()
            row.setSpacing(6)
            label = QLabel(title)
            label.setObjectName("muted")
            row.addWidget(label)
            row.addStretch()
            value = QLabel("—")
            value.setObjectName("mono")
            value.setStyleSheet("font-weight:650;")
            value.setMinimumWidth(64)
            value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            row.addWidget(value)
            unit_label = QLabel(unit)
            unit_label.setObjectName("muted")
            unit_label.setFixedWidth(46)
            row.addWidget(unit_label)
            metrics.addLayout(row)
            self.metric_labels.append((value, unit_label))
        metrics.addStretch()
        body.addLayout(metrics, 1)
        root.addLayout(body)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        target_caption = QLabel("目标")
        target_caption.setObjectName("muted")
        footer.addWidget(target_caption)
        self.target_slider = QSlider(Qt.Orientation.Horizontal)
        self.target_slider.setRange(-1000, 1000)
        self.target_slider.setValue(0)
        self.target_slider.setToolTip("拖动即写入目标值；启动控制后按 20 ms 周期持续发送")
        self.target_slider.valueChanged.connect(self._slider_changed)
        footer.addWidget(self.target_slider, 1)
        self.target_label = QLabel(f"0.00 {device.target_unit()}")
        self.target_label.setObjectName("mono")
        self.target_label.setMinimumWidth(86)
        self.target_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        footer.addWidget(self.target_label)
        self.zero_button = QPushButton("电流归零", objectName="ghost")
        self.zero_button.setCheckable(True)
        self.zero_button.setFixedWidth(76)
        self.zero_button.setStyleSheet("padding:4px 4px;min-height:18px;")
        self.zero_button.setToolTip("按下后持续把该电机的电流压到 0，再按一次恢复")
        self.zero_button.toggled.connect(self._zero_toggled)
        if device.is_dm:
            self.zero_button.setEnabled(False)
            self.zero_button.setToolTip("达妙电机请用「设备」页的专用「失能」命令")
        footer.addWidget(self.zero_button)
        self.pid_button = QPushButton("参数", objectName="ghost")
        self.pid_button.setFixedWidth(54)
        self.pid_button.setStyleSheet("padding:4px 6px;min-height:18px;")
        self.pid_button.setToolTip("控制模式与 PID 增益")
        self.pid_button.clicked.connect(lambda: self.pid_requested.emit(self.device.key))
        footer.addWidget(self.pid_button)
        root.addLayout(footer)

        self.apply_mode()

    # -- control mode ------------------------------------------------------
    def apply_mode(self) -> None:
        """Re-range the slider and relabel the unit for the active mode."""
        low, high = self.device.target_range()
        self._syncing = True
        self.target_slider.setRange(int(low * 100), int(high * 100))
        self.target_slider.setValue(0)
        self.target_label.setText(f"0.00 {self.device.target_unit()}")
        self._syncing = False
        self._touched = False
        index = self.mode_combo.findData(self.device.control_mode)
        if index >= 0 and index != self.mode_combo.currentIndex():
            blocked = self.mode_combo.blockSignals(True)
            self.mode_combo.setCurrentIndex(index)
            self.mode_combo.blockSignals(blocked)
        unit = self.device.target_unit()
        self.target_slider.setToolTip(
            f"{MODE_LABELS.get(self.device.control_mode, '直控')} · 目标单位 {unit}；"
            "启动控制后按控制周期持续下发"
        )

    def _mode_selected(self, _index: int) -> None:
        mode = str(self.mode_combo.currentData() or "current")
        if mode == self.device.control_mode:
            return
        self.device.control_mode = mode
        self.apply_mode()
        self.mode_changed.emit(self.device.key, mode)

    # -- current latch -----------------------------------------------------
    def _zero_toggled(self, checked: bool) -> None:
        self._style_zero_button(checked)
        self.zero_toggled.emit(self.device.key, bool(checked))

    def _style_zero_button(self, checked: bool) -> None:
        self.zero_button.setText("恢复输出" if checked else "电流归零")
        self.zero_button.setObjectName("danger" if checked else "ghost")
        self.zero_button.style().unpolish(self.zero_button)
        self.zero_button.style().polish(self.zero_button)
        self.zero_button.setToolTip(
            "电流已锁定为 0：再按一次恢复按目标输出"
            if checked
            else "按下后持续把该电机的电流压到 0，再按一次恢复"
        )

    def set_zero_latched(self, checked: bool) -> None:
        checked = bool(checked)
        blocked = self.zero_button.blockSignals(True)
        self.zero_button.setChecked(checked)
        self.zero_button.blockSignals(blocked)
        self._style_zero_button(checked)

    # -- state -------------------------------------------------------------
    def update_state(self, metrics: dict[str, float], online: bool, error: int = 0) -> None:
        self._state = dict(metrics)
        self._online = online
        if self.device.family == "dm_mit":
            position = metrics.get("position_rad", 0.0)
            self.gauge.set_value(position)
            values = (
                metrics.get("velocity_rad_s", 0.0),
                metrics.get("torque_nm", 0.0),
                metrics.get("t_rotor", 0.0),
            )
            if not self._touched and online:
                self._set_slider(position)
            if online:
                chip = "在线"
                if error:
                    chip = "异常"
                    self.status_chip.setObjectName("chipWarn")
                else:
                    self.status_chip.setObjectName("chipOnline")
            else:
                chip = "离线"
                self.status_chip.setObjectName("chipOffline")
        else:
            angle = metrics.get("angle_deg", 0.0)
            if angle > 180.0:
                angle -= 360.0
            self.gauge.set_value(metrics.get("speed_rpm", 0.0))
            values = (
                metrics.get("current_a", 0.0),
                metrics.get("temp_c", 0.0),
                angle,
            )
            if online:
                chip = "在线"
                self.status_chip.setObjectName("chipOnline")
            else:
                chip = "离线"
                self.status_chip.setObjectName("chipOffline")
        texts = (
            f"{values[0]:,.2f}" if abs(values[0]) < 100 else f"{values[0]:,.1f}",
            f"{values[1]:,.1f}",
            f"{values[2]:,.2f}" if abs(values[2]) < 100 else f"{values[2]:,.0f}",
        )
        for (value_label, _unit), text in zip(self.metric_labels, texts):
            value_label.setText(text if online else "—")
        self.status_chip.setText(chip)
        self.status_chip.style().unpolish(self.status_chip)
        self.status_chip.style().polish(self.status_chip)

    def mark_offline(self) -> None:
        if self._online:
            self._online = False
            self.status_chip.setText("离线")
            self.status_chip.setObjectName("chipOffline")
            self.status_chip.style().unpolish(self.status_chip)
            self.status_chip.style().polish(self.status_chip)
            for value_label, _unit in self.metric_labels:
                value_label.setText("—")

    def set_target(self, value: float) -> None:
        self._set_slider(value)

    def _set_slider(self, value: float) -> None:
        low, high = self.device.target_range()
        self._syncing = True
        self.target_slider.setValue(int(max(low, min(high, value)) * 100))
        self._syncing = False
        self.target_label.setText(f"{value:.2f} {self.device.target_unit()}")

    def _slider_changed(self, value: int) -> None:
        target = value / 100.0
        self.target_label.setText(f"{target:.2f} {self.device.target_unit()}")
        if self._syncing:
            return
        self._touched = True
        self.target_changed.emit(self.device.key, target)


MONITOR_METRICS = (
    ("speed_rpm", "转速", "rpm", 0),
    ("current_a", "电流", "A", 2),
    ("temp_c", "温度", "°C", 0),
    ("angle_deg", "机械角", "°", 1),
    ("position_rad", "位置", "rad", 2),
    ("velocity_rad_s", "速度", "rad/s", 1),
    ("torque_nm", "力矩", "Nm", 2),
    ("t_mos", "MOS 温度", "°C", 0),
    ("t_rotor", "转子温度", "°C", 0),
)


class MonitorCard(QFrame):
    """Read-only card for a manually bound CAN ID (no registered device needed)."""

    unbind_requested = Signal(int, bool)

    def __init__(self, can_id: int, extended: bool, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("motorCard")
        self.can_id = int(can_id)
        self.extended = bool(extended)
        self._online = False
        self._span = 9000.0
        self.setMinimumWidth(330)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        root = QVBoxLayout(self)
        root.setContentsMargins(15, 9, 15, 9)
        root.setSpacing(4)

        header = QHBoxLayout()
        header.setSpacing(8)
        self.dot = QLabel()
        self.dot.setFixedSize(10, 10)
        self.dot.setStyleSheet("background:#7c8cf8;border-radius:5px;")
        header.addWidget(self.dot)
        self.id_label = QLabel(
            f"0x{self.can_id:08X}" if self.extended else f"0x{self.can_id:03X}"
        )
        self.id_label.setStyleSheet(
            "font-size:15px;font-weight:700;font-family:'Cascadia Mono',Consolas;"
        )
        header.addWidget(self.id_label)
        self.title_label = QLabel("")
        self.title_label.setObjectName("muted")
        header.addWidget(self.title_label)
        header.addStretch()
        self.status_chip = QLabel("离线")
        self.status_chip.setObjectName("chipOffline")
        header.addWidget(self.status_chip)
        unbind = QPushButton("×", objectName="ghost")
        unbind.setFixedWidth(22)
        unbind.setToolTip("从仪表盘移除这个 ID")
        unbind.setStyleSheet("padding:0;min-height:18px;font-size:15px;")
        unbind.clicked.connect(
            lambda: self.unbind_requested.emit(self.can_id, self.extended)
        )
        header.addWidget(unbind)
        root.addLayout(header)

        body = QHBoxLayout()
        body.setSpacing(10)
        self.gauge = GaugeWidget()
        self.gauge.set_color("#7c8cf8")
        self.gauge.set_range(-9000.0, 9000.0)
        self.gauge.set_caption("转速", "rpm")
        body.addWidget(self.gauge, 1)

        rows = QVBoxLayout()
        rows.setSpacing(3)
        self.metric_rows: list[tuple[QLabel, QLabel, QLabel]] = []
        for _ in range(3):
            row = QHBoxLayout()
            row.setSpacing(6)
            title = QLabel("")
            title.setObjectName("muted")
            row.addWidget(title)
            row.addStretch()
            value = QLabel("—")
            value.setObjectName("mono")
            value.setStyleSheet("font-weight:650;")
            value.setMinimumWidth(64)
            value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            row.addWidget(value)
            unit = QLabel("")
            unit.setObjectName("muted")
            unit.setFixedWidth(46)
            row.addWidget(unit)
            rows.addLayout(row)
            self.metric_rows.append((title, value, unit))
        rows.addStretch()
        body.addLayout(rows, 1)
        root.addLayout(body)
        self.update_metrics({}, "等待帧", False)

    def update_metrics(
        self, metrics: dict[str, float], title: str, online: bool
    ) -> None:
        self._online = bool(online)
        self.title_label.setText(title or "未知帧")
        self.gauge.setVisible(bool(metrics))
        if online:
            self.status_chip.setText("在线")
            self.status_chip.setObjectName("chipOnline")
        else:
            self.status_chip.setText("离线")
            self.status_chip.setObjectName("chipOffline")
        self.status_chip.style().unpolish(self.status_chip)
        self.status_chip.style().polish(self.status_chip)

        if "position_rad" in metrics and "speed_rpm" not in metrics:
            self.gauge.set_caption("位置", "rad")
            self.gauge.set_range(-12.5, 12.5)
            self.gauge.set_value(metrics.get("position_rad", 0.0))
        elif "speed_rpm" in metrics:
            self.gauge.set_caption("转速", "rpm")
            self.gauge.set_range(-self._span, self._span)
            self.gauge.set_value(metrics.get("speed_rpm", 0.0))
        else:
            first = next(
                (
                    (key, label, unit)
                    for key, label, unit, _decimals in MONITOR_METRICS
                    if key in metrics
                ),
                None,
            )
            if first is None:
                self.gauge.set_value(0.0)
            else:
                key, label, unit = first
                value = float(metrics.get(key, 0.0))
                self._span = max(self._span, abs(value) * 1.3)
                self.gauge.set_caption(label, unit)
                self.gauge.set_range(-self._span, self._span)
                self.gauge.set_value(value)

        picked = [
            (label, unit, decimals, metrics[key])
            for key, label, unit, decimals in MONITOR_METRICS
            if key in metrics
        ][:3]
        if not picked:
            for index, (title_label, value_label, unit_label) in enumerate(self.metric_rows):
                title_label.setText("等待数据" if index == 0 else "")
                value_label.setText("")
                unit_label.setText("")
            return
        for index, (title_label, value_label, unit_label) in enumerate(self.metric_rows):
            if index < len(picked):
                label, unit, decimals, value = picked[index]
                title_label.setText(label)
                value_label.setText(f"{value:,.{decimals}f}")
                unit_label.setText(unit)
            else:
                title_label.setText("—")
                value_label.setText("—")
                unit_label.setText("")

    def mark_offline(self) -> None:
        if not self._online:
            return
        self._online = False
        self.status_chip.setText("离线")
        self.status_chip.setObjectName("chipOffline")
        self.status_chip.style().unpolish(self.status_chip)
        self.status_chip.style().polish(self.status_chip)
        for _title, value_label, _unit in self.metric_rows:
            value_label.setText("—")
