"""Shared widgets for the Ghosty control room."""

from collections import deque

from PyQt6.QtCore import Qt, QRectF, QPointF, QSize
from PyQt6.QtGui import (
    QPainter, QColor, QPen, QFont, QPainterPath, QPixmap, QPaintEvent, QResizeEvent, QLinearGradient,
)
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QFrame,
    QGridLayout, QProgressBar, QSizePolicy, QStackedWidget, QLayout, QTextBrowser, QAbstractButton,
)

from src.gui.icons import tool_icon
from src.utils.helpers import get_resource_path


class WorkspaceStack(QStackedWidget):
    """Size the scrollable workspace to the active page, not the largest tool."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.layout().setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self.currentChanged.connect(self.updateGeometry)

    def sizeHint(self):
        page = self.currentWidget()
        return page.sizeHint() if page else super().sizeHint()

    def minimumSizeHint(self):
        page = self.currentWidget()
        return QSize(0, page.minimumSizeHint().height()) if page else super().minimumSizeHint()


class NavButton(QPushButton):
    def __init__(self, title, subtitle="", icon_text="", count=None, parent=None):
        super().__init__(parent)
        self._title = title
        self.search_text = f"{title} {subtitle}".casefold()
        self.setObjectName("NavButton")
        self.setCheckable(True)
        self.setFixedHeight(34)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(subtitle or title)
        self.setAccessibleName(title)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 0, 12, 0)
        layout.setSpacing(12)
        self.icon_label = QLabel()
        self.icon_label.setFixedSize(20, 20)
        self.icon_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout.addWidget(self.icon_label)
        self.title_label = QLabel(title)
        self.title_label.setObjectName("NavTitle")
        self.title_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout.addWidget(self.title_label)
        layout.addStretch()
        self.chevron_label = QLabel("›")
        self.chevron_label.setObjectName("NavChevron")
        self.chevron_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout.addWidget(self.chevron_label)
        self._accent = "#78e6c4"
        self._inactive = "#849691"
        self.toggled.connect(self.update_style)
        self.update_style()

    def text(self):
        return self._title

    def set_accent(self, color):
        self._accent = color
        self.update_style()

    def set_colors(self, accent, inactive):
        self._accent = accent
        self._inactive = inactive
        self.update_style()

    def update_style(self):
        color = self._accent if self.isChecked() else self._inactive
        self.icon_label.setPixmap(tool_icon(self._title, color, 18).pixmap(18, 18))


class CircularProgressBar(QWidget):
    """The existing health-score interface, presented as a segmented readout."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._value = 0
        self._has_reading = False
        self._status = "Waiting for a reading"
        self._color = QColor("#78e6c4")
        self.setFixedSize(210, 108)
        self.setAccessibleName("System health score")

    @property
    def value(self):
        return self._value

    @value.setter
    def value(self, val):
        self._value = max(0, min(100, int(val)))
        self._has_reading = True
        self.setAccessibleDescription(f"{self._value} out of 100. {self._status}")
        self.update()

    @property
    def status(self):
        return self._status

    @status.setter
    def status(self, val):
        self._status = val
        self.setAccessibleDescription(f"{self._value} out of 100. {self._status}")
        self.update()

    def paintEvent(self, event: QPaintEvent | None = None) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(self.palette().windowText().color())
        painter.setFont(QFont("Segoe UI", 38, QFont.Weight.DemiBold))
        painter.drawText(QRectF(0, 0, 110, 63), Qt.AlignmentFlag.AlignLeft, str(self._value) if self._has_reading else "—")
        painter.setPen(getattr(self, "muted", QColor("#81958e")))
        painter.setFont(QFont("Segoe UI", 11))
        painter.drawText(QRectF(114, 29, 90, 28), Qt.AlignmentFlag.AlignLeft, "/ 100")
        painter.setPen(self._color)
        painter.setFont(QFont("Segoe UI", 9, QFont.Weight.Medium))
        painter.drawText(QRectF(0, 65, 210, 20), Qt.AlignmentFlag.AlignLeft, self._status)
        painter.setPen(Qt.PenStyle.NoPen)
        for index in range(20):
            active = self._value > index * 5
            painter.setBrush(self._color if active else getattr(self, "track", QColor("#293b35")))
            painter.drawRoundedRect(QRectF(index * 10.5, 96, 7, 5), 1.5, 1.5)


def _status_for(value):
    """Plain-language load status shared by every live card."""
    if value is None:
        return "No reading", "#7d8790"
    if value < 70:
        return "Optimal", "#3ddc97"
    if value < 90:
        return "Busy", "#f5b85a"
    return "High load", "#f2626b"


class RingGauge(QWidget):
    """A circular realtime gauge: a calm track plus a value arc and centred readout."""

    def __init__(self, color="#78e6c4", caption="load", parent=None):
        super().__init__(parent)
        self._value = None
        self.caption = caption
        self.color = QColor(color)
        self.track = QColor("#2a3138")
        self.text_color = QColor("#e9edf4")
        self.setFixedSize(74, 74)
        self.setAccessibleName(f"{caption} gauge")

    @property
    def value(self):
        return self._value

    def set_value(self, value):
        self._value = None if value is None else max(0, min(100, float(value)))
        self.setAccessibleDescription("No reading" if self._value is None else f"{self._value:.0f} percent")
        self.update()

    def set_colors(self, color, track, text):
        self.color, self.track, self.text_color = QColor(color), QColor(track), QColor(text)
        self.update()

    def paintEvent(self, event: QPaintEvent | None = None) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(6, 6, -6, -6)
        start, span = 225 * 16, -270 * 16
        pen = QPen(self.track, 6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawArc(rect, start, span)
        if self._value:
            glow = QColor(self.color)
            glow.setAlpha(55)
            painter.setPen(QPen(glow, 10, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawArc(rect, start, int(span * self._value / 100))
            painter.setPen(QPen(self.color, 6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawArc(rect, start, int(span * self._value / 100))
        painter.setPen(self.text_color)
        painter.setFont(QFont(self.font().family(), 13, QFont.Weight.DemiBold))
        text = "—" if self._value is None else f"{self._value:.0f}%"
        painter.drawText(QRectF(0, 18, self.width(), 28), Qt.AlignmentFlag.AlignCenter, text)
        muted = QColor(self.text_color)
        muted.setAlpha(140)
        painter.setPen(muted)
        painter.setFont(QFont(self.font().family(), 8))
        painter.drawText(QRectF(0, 43, self.width(), 14), Qt.AlignmentFlag.AlignCenter, self.caption)


class Sparkline(QWidget):
    def __init__(self, color, parent=None):
        super().__init__(parent)
        self.samples = deque(maxlen=32)
        self.color = QColor(color)
        self.setMinimumHeight(42)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def add_sample(self, value):
        self.samples.append(max(0, min(100, value)))
        self.update()

    def set_color(self, color):
        self.color = QColor(color)
        self.update()

    def paintEvent(self, event: QPaintEvent | None = None) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        bounds = self.rect().adjusted(1, 4, -1, -3)
        grid = QColor(self.color)
        grid.setAlpha(25)
        painter.setPen(QPen(grid, 1))
        painter.drawLine(bounds.bottomLeft(), bounds.bottomRight())
        painter.drawLine(bounds.left(), bounds.center().y(), bounds.right(), bounds.center().y())
        if len(self.samples) < 2:
            return
        points = [
            QPointF(
                bounds.left() + index * bounds.width() / (len(self.samples) - 1),
                bounds.bottom() - sample * bounds.height() / 100,
            )
            for index, sample in enumerate(self.samples)
        ]
        line = QPainterPath(points[0])
        for point in points[1:]:
            line.lineTo(point)
        fill = QPainterPath(line)
        fill.lineTo(QPointF(bounds.bottomRight()))
        fill.lineTo(QPointF(bounds.bottomLeft()))
        fill.closeSubpath()
        gradient = QLinearGradient(0, bounds.top(), 0, bounds.bottom())
        top = QColor(self.color)
        top.setAlpha(70)
        bottom = QColor(self.color)
        bottom.setAlpha(0)
        gradient.setColorAt(0, top)
        gradient.setColorAt(1, bottom)
        painter.fillPath(fill, gradient)
        painter.setPen(QPen(self.color, 1.7))
        painter.drawPath(line)


class DualGraph(QWidget):
    """Two auto-scaled realtime series on one symmetric chart (e.g. download / upload)."""

    def __init__(self, first="#c5adf3", second="#78e6c4", parent=None):
        super().__init__(parent)
        self.first = deque(maxlen=40)
        self.second = deque(maxlen=40)
        self.colors = [QColor(first), QColor(second)]
        self.setMinimumHeight(48)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def add_sample(self, first, second):
        self.first.append(max(0.0, float(first)))
        self.second.append(max(0.0, float(second)))
        self.update()

    def set_colors(self, first, second):
        self.colors = [QColor(first), QColor(second)]
        self.update()

    def paintEvent(self, event: QPaintEvent | None = None) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        bounds = QRectF(self.rect()).adjusted(1, 4, -1, -2)
        grid = QColor(self.colors[0])
        grid.setAlpha(22)
        painter.setPen(QPen(grid, 1, Qt.PenStyle.DashLine))
        for step in range(1, 4):
            y = bounds.top() + bounds.height() * step / 4
            painter.drawLine(QPointF(bounds.left(), y), QPointF(bounds.right(), y))
        peak = max([1.0, *self.first, *self.second]) * 1.15
        for series, color in ((self.first, self.colors[0]), (self.second, self.colors[1])):
            if len(series) < 2:
                continue
            points = [
                QPointF(bounds.left() + i * bounds.width() / (series.maxlen - 1)
                        + (series.maxlen - len(series)) * bounds.width() / (series.maxlen - 1),
                        bounds.bottom() - value * bounds.height() / peak)
                for i, value in enumerate(series)
            ]
            line = QPainterPath(points[0])
            for point in points[1:]:
                line.lineTo(point)
            fill = QPainterPath(line)
            fill.lineTo(QPointF(points[-1].x(), bounds.bottom()))
            fill.lineTo(QPointF(points[0].x(), bounds.bottom()))
            fill.closeSubpath()
            gradient = QLinearGradient(0, bounds.top(), 0, bounds.bottom())
            top = QColor(color)
            top.setAlpha(85)
            bottom = QColor(color)
            bottom.setAlpha(0)
            gradient.setColorAt(0, top)
            gradient.setColorAt(1, bottom)
            painter.fillPath(fill, gradient)
            painter.setPen(QPen(color, 1.8))
            painter.drawPath(line)


def format_rate(bytes_per_second):
    value = max(0.0, float(bytes_per_second))
    for unit in ("B/s", "KB/s", "MB/s", "GB/s"):
        if value < 1024 or unit == "GB/s":
            return f"{value:.0f} {unit}" if unit == "B/s" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} GB/s"


class PageHeader(QWidget):
    def __init__(self, title, subtitle="", parent=None):
        super().__init__(parent)
        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(0, 0, 0, 12)
        self.layout.setSpacing(6)
        self.title_label = QLabel(title)
        self.title_label.setObjectName("PageTitle")
        self.layout.addWidget(self.title_label)
        if subtitle:
            self.subtitle_label = QLabel(subtitle)
            self.subtitle_label.setObjectName("MutedText")
            self.subtitle_label.setWordWrap(True)
            self.layout.addWidget(self.subtitle_label)


class DashboardCard(QFrame):
    def __init__(self, title, parent=None):
        super().__init__(parent)
        self.setObjectName("DashboardCard")
        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(16, 13, 16, 13)
        self.layout.setSpacing(8)
        self.layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        if title:
            self.title_label = QLabel(title.upper())
            self.title_label.setObjectName("SectionTitle")
            self.layout.addWidget(self.title_label)


class StatusLine(QWidget):
    """A coloured dot followed by a short status, like "● Optimal"."""

    def __init__(self, text="No reading", color="#7d8790", parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(7)
        self.dot = QLabel()
        self.dot.setFixedSize(8, 8)
        layout.addWidget(self.dot)
        self.label = QLabel()
        self.label.setObjectName("StatusText")
        layout.addWidget(self.label)
        layout.addStretch()
        self.set_status(text, color)

    def set_status(self, text, color):
        self.label.setText(text)
        self.dot.setStyleSheet(f"background: {color}; border-radius: 4px;")


class MonitorCard(DashboardCard):
    """Realtime resource card: title, status, ring gauge, history graph and utilisation bar."""

    def __init__(self, title, color="#78e6c4", parent=None):
        super().__init__("", parent)
        self.setObjectName("MonitorCard")
        self.layout.setContentsMargins(14, 12, 14, 10)
        self.layout.setSpacing(4)
        self.setMinimumWidth(200)
        top = QHBoxLayout()
        top.setSpacing(10)
        text = QVBoxLayout()
        text.setSpacing(4)
        self.title_label = QLabel(title)
        self.title_label.setObjectName("CardTitle")
        text.addWidget(self.title_label)
        self.details_label = QLabel("Waiting for a reading")
        self.details_label.setObjectName("MutedText")
        self.details_label.setWordWrap(True)
        text.addWidget(self.details_label)
        self.status_line = StatusLine()
        text.addWidget(self.status_line)
        text.addStretch()
        top.addLayout(text, 1)
        self.gauge = RingGauge(color, "load")
        top.addWidget(self.gauge, 0, Qt.AlignmentFlag.AlignTop)
        self.layout.addLayout(top)
        self.layout.setAlignment(Qt.AlignmentFlag(0))
        self.sparkline = Sparkline(color)
        self.sparkline.setMinimumHeight(26)
        self.sparkline.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.layout.addWidget(self.sparkline, 1)
        util_row = QHBoxLayout()
        util_caption = QLabel("Utilization")
        util_caption.setObjectName("MutedText")
        util_row.addWidget(util_caption)
        util_row.addStretch()
        self.value_label = QLabel("—")
        self.value_label.setObjectName("StatusText")
        util_row.addWidget(self.value_label)
        self.layout.addLayout(util_row)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setFixedHeight(4)
        self.bar.setTextVisible(False)
        self.layout.addWidget(self.bar)
        self.set_color(color)

    def set_color(self, color, track="#2a3138", text="#e9edf4"):
        self._color = color
        self.sparkline.set_color(color)
        self.gauge.set_colors(color, track, text)
        self.bar.setStyleSheet(
            f"QProgressBar {{ background: {track}; border: none; border-radius: 2px; }}"
            f"QProgressBar::chunk {{ background: {color}; border-radius: 2px; }}"
        )

    def set_reading(self, value, details=None):
        value = max(0, min(100, int(value)))
        self.value_label.setText(f"{value}%")
        self.bar.setValue(value)
        self.gauge.set_value(value)
        self.sparkline.add_sample(value)
        self.status_line.set_status(*_status_for(value))
        if details is not None:
            self.details_label.setText(details)

    def set_unavailable(self, details):
        self.value_label.setText("—")
        self.details_label.setText(details)
        self.bar.setValue(0)
        self.gauge.set_value(None)
        self.status_line.set_status(*_status_for(None))
        self.sparkline.samples.clear()
        self.sparkline.update()


class NetworkCard(DashboardCard):
    """Live download / upload throughput with a symmetric dual graph."""

    def __init__(self, parent=None):
        super().__init__("", parent)
        self.setObjectName("MonitorCard")
        self.layout.setContentsMargins(14, 12, 14, 10)
        self.layout.setSpacing(4)
        self.setMinimumWidth(200)
        top = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(4)
        self.title_label = QLabel("Network")
        self.title_label.setObjectName("CardTitle")
        title_col.addWidget(self.title_label)
        self.details_label = QLabel("Live throughput, all adapters")
        self.details_label.setObjectName("MutedText")
        self.details_label.setWordWrap(True)
        title_col.addWidget(self.details_label)
        self.status_line = StatusLine("Checking…")
        title_col.addWidget(self.status_line)
        top.addLayout(title_col, 1)
        rates = QVBoxLayout()
        rates.setSpacing(4)
        self.down_label = QLabel("↓ —")
        self.down_label.setObjectName("StatusText")
        self.down_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.up_label = QLabel("↑ —")
        self.up_label.setObjectName("StatusText")
        self.up_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        rates.addWidget(self.down_label)
        rates.addWidget(self.up_label)
        rates.addStretch()
        top.addLayout(rates)
        self.layout.addLayout(top)
        self.layout.setAlignment(Qt.AlignmentFlag(0))
        self.graph = DualGraph()
        self.layout.addWidget(self.graph, 1)
        legend = QLabel("Download  ·  Upload  ·  last 80 seconds")
        legend.setObjectName("MutedText")
        self.legend = legend
        self.layout.addWidget(legend)
        self.set_colors("#c5adf3", "#78e6c4")

    def set_colors(self, down, up):
        self._colors = (down, up)
        self.graph.set_colors(down, up)
        self.down_label.setStyleSheet(f"color: {down};")
        self.up_label.setStyleSheet(f"color: {up};")

    def set_rates(self, down_bps, up_bps, connected=True):
        self.graph.add_sample(down_bps, up_bps)
        self.down_label.setText(f"↓ {format_rate(down_bps)}")
        self.up_label.setText(f"↑ {format_rate(up_bps)}")
        self.status_line.set_status(*(("Connected", "#3ddc97") if connected else ("Offline", "#f2626b")))


class DashboardPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.layout = QVBoxLayout(self)
        self.layout.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self.layout.setContentsMargins(18, 14, 18, 18)
        self.layout.setSpacing(10)
        self._show_mascot = True

        hero = QFrame()
        hero.setObjectName("DashboardHero")
        self.hero = hero
        hero.setMinimumWidth(200)
        hero_layout = QVBoxLayout(hero)
        hero_layout.setContentsMargins(18, 14, 18, 14)
        hero_layout.setSpacing(5)
        top = QHBoxLayout()
        intro = QVBoxLayout()
        intro.setSpacing(6)
        eyebrow = QLabel("GHOSTY  /  CONTROL ROOM")
        eyebrow.setObjectName("HeroEyebrow")
        eyebrow.setWordWrap(True)
        self.eyebrow = eyebrow
        intro.addWidget(eyebrow)
        self.welcome_label = QLabel("Welcome back")
        self.welcome_label.setObjectName("MutedText")
        intro.addWidget(self.welcome_label)
        self.title_label = QLabel("Your machine.\nYour command.")
        self.title_label.setObjectName("HeroTitle")
        intro.addWidget(self.title_label)
        self.os_label = QLabel("Reading your system…")
        self.os_label.setObjectName("MutedText")
        self.os_label.setWordWrap(True)
        intro.addWidget(self.os_label)
        top.addLayout(intro, 1)
        self.mascot_label = QLabel()
        self.mascot_label.setAccessibleName("Ghosty mascot")
        self.mascot_label.setFixedSize(96, 88)
        self.mascot_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._mascot_source = None
        self._set_mascot("images/ghostmascot.png")
        self.mascot_label.hide()
        top.addWidget(self.mascot_label, 0, Qt.AlignmentFlag.AlignTop)
        hero_layout.addLayout(top)
        hero_layout.addStretch()
        health_title = QLabel("SYSTEM PULSE")
        health_title.setObjectName("SectionTitle")
        hero_layout.addWidget(health_title)
        self.health_circle = CircularProgressBar()
        pulse_row = QHBoxLayout()
        pulse_row.setSpacing(6)
        pulse_row.addWidget(self.health_circle)
        pulse_row.addStretch()
        hero_layout.addLayout(pulse_row)
        self.health_warning = QLabel("Checking CPU, memory and storage…")
        self.health_warning.setObjectName("MutedText")
        self.health_warning.setWordWrap(True)
        hero_layout.addWidget(self.health_warning)
        self.health_details_btn = QPushButton("How is this scored?")
        self.health_details_btn.setObjectName("LinkButton")
        self.health_details_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.health_details_btn.setMaximumWidth(220)
        hero_layout.addWidget(self.health_details_btn)

        self.cpu_card = MonitorCard("Processor", "#78e6c4")
        self.mem_card = MonitorCard("Memory", "#93b8f5")
        self.gpu_card = MonitorCard("Graphics", "#c5adf3")
        self.gpu_card.details_label.setText("Reading GPU load from the display driver…")
        self.net_card = NetworkCard()

        self.actions_card = DashboardCard("Make your next move")
        actions_hint = QLabel("Not sure where to start? Run a security scan first, then a quick tune-up. "
                              "Every change is recorded in the Recovery Centre so it can be undone.")
        actions_hint.setObjectName("MutedText")
        actions_hint.setWordWrap(True)
        self.actions_hint = actions_hint
        self.actions_card.layout.addWidget(actions_hint)
        self.scan_btn = QPushButton("Run security scan")
        self.scan_btn.setObjectName("PrimaryBtn")
        self.scan_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.tune_btn = QPushButton("Quick tune-up")
        self.tune_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        primary_actions = QHBoxLayout()
        primary_actions.setSpacing(8)
        primary_actions.addWidget(self.scan_btn, 1)
        primary_actions.addWidget(self.tune_btn, 1)
        self.actions_card.layout.addLayout(primary_actions)
        self.storage_card = DashboardCard("Storage / space to breathe")
        self.storage_grid = QVBoxLayout()
        self.storage_grid.setSpacing(6)
        self.storage_card.layout.addLayout(self.storage_grid)
        self.alerts_card = DashboardCard("System signals")
        self.activity_card = DashboardCard("Recent activity")

        self.system_card = DashboardCard("Your system / hardware & operating system")
        overview_actions = QHBoxLayout()
        self.system_summary = QLabel("Hardware details are collected in the background.")
        self.system_summary.setObjectName("MutedText")
        self.system_summary.setWordWrap(True)
        overview_actions.addWidget(self.system_summary, 1)
        self.system_details_toggle = QPushButton("System details")
        self.system_details_toggle.setCheckable(True)
        self.system_refresh_btn = QPushButton("Refresh")
        self.system_copy_btn = QPushButton("Copy")
        self.system_copy_btn.setEnabled(False)
        overview_actions.addWidget(self.system_details_toggle)
        overview_actions.addWidget(self.system_refresh_btn)
        overview_actions.addWidget(self.system_copy_btn)
        self.system_card.layout.addLayout(overview_actions)
        self.system_details = QTextBrowser()
        self.system_details.setAccessibleName("Full system overview")
        self.system_details.setMinimumHeight(220)
        self.system_details.setOpenExternalLinks(False)
        self.system_details.hide()
        self.system_details_toggle.toggled.connect(self.system_details.setVisible)
        self.system_details_toggle.toggled.connect(
            lambda expanded: self.system_details_toggle.setText("Hide details" if expanded else "System details")
        )
        self.system_card.layout.addWidget(self.system_details)

        telemetry_heading = QHBoxLayout()
        label = QLabel("LIVE TELEMETRY")
        label.setObjectName("SectionTitle")
        telemetry_heading.addWidget(label)
        telemetry_heading.addStretch()
        note = QLabel("Realtime readouts · refresh every 2 seconds")
        note.setObjectName("MutedText")
        telemetry_heading.addWidget(note)
        self.layout.addLayout(telemetry_heading)

        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(10)
        self.grid.setVerticalSpacing(10)
        self.layout.addLayout(self.grid)
        self.layout.addStretch()
        self._columns = 0
        self._reflow(3)

    def _reflow(self, columns):
        """Keep a symmetric grid: three equal columns, or two on a narrow window."""
        if columns == self._columns:
            return
        self._columns = columns
        cards = (self.hero, self.cpu_card, self.mem_card, self.gpu_card, self.net_card,
                 self.actions_card, self.alerts_card, self.storage_card, self.activity_card, self.system_card)
        for card in cards:
            self.grid.removeWidget(card)
        for column in range(3):
            self.grid.setColumnStretch(column, 0)
        if columns == 3:
            placements = [
                (self.hero, 0, 0, 2, 1), (self.cpu_card, 0, 1, 1, 1), (self.mem_card, 0, 2, 1, 1),
                (self.gpu_card, 1, 1, 1, 1), (self.net_card, 1, 2, 1, 1),
                (self.actions_card, 2, 0, 1, 2), (self.alerts_card, 2, 2, 1, 1),
                (self.storage_card, 3, 0, 1, 2), (self.activity_card, 3, 2, 1, 1),
                (self.system_card, 4, 0, 1, 3),
            ]
        else:
            placements = [
                (self.hero, 0, 0, 1, 2), (self.cpu_card, 1, 0, 1, 1), (self.mem_card, 1, 1, 1, 1),
                (self.gpu_card, 2, 0, 1, 1), (self.net_card, 2, 1, 1, 1),
                (self.actions_card, 3, 0, 1, 2), (self.alerts_card, 4, 0, 1, 1),
                (self.activity_card, 4, 1, 1, 1), (self.storage_card, 5, 0, 1, 2),
                (self.system_card, 6, 0, 1, 2),
            ]
        for widget, row, column, row_span, column_span in placements:
            self.grid.addWidget(widget, row, column, row_span, column_span)
        for column in range(columns):
            self.grid.setColumnStretch(column, 1)

    def apply_theme(self, colors, style):
        """Recolour graphs and gauges so they follow the active theme and design style."""
        surface, text = QColor(colors["surface"]), QColor(colors["text"])
        track = QColor(*(round(a * 0.85 + b * 0.15) for a, b in zip(surface.getRgb()[:3], text.getRgb()[:3]))).name()
        self.cpu_card.set_color(colors["primary"], track, colors["text"])
        self.mem_card.set_color(colors["secondary"], track, colors["text"])
        primary, secondary = QColor(colors["primary"]), QColor(colors["secondary"])
        mix = QColor(*(round((a + b) / 2) for a, b in zip(primary.getRgb()[:3], secondary.getRgb()[:3]))).name()
        self.gpu_card.set_color(colors.get("tertiary", mix), track, colors["text"])
        self.net_card.set_colors(colors["primary"], colors["secondary"])
        self.health_circle._color = QColor(colors["primary"])
        self.health_circle.track = QColor(track)
        self.health_circle.muted = QColor(colors["text"]).darker(160) if QColor(colors["background"]).lightness() < 150 \
            else QColor(colors["text"]).lighter(250)
        self._show_mascot = bool(style.get("mascot", True))
        if style.get("neon"):
            self.mascot_label.setFixedSize(100, 96)
            self._mascot_source = None
            self._set_mascot("images/maintenance_ghost.png")
        else:
            self.mascot_label.setFixedSize(96, 88)
            self._mascot_source = None
            self._set_mascot("images/ghostmascot.png")
        self.eyebrow.setText("GHOSTY CONTROL ROOM" if style.get("neon") else "GHOSTY  /  CONTROL ROOM")
        self._update_mascot()

    def _set_mascot(self, path):
        if path == self._mascot_source:
            return
        mascot = QPixmap(get_resource_path(path))
        if mascot.isNull() and path != "images/ghostmascot.png":
            mascot = QPixmap(get_resource_path("images/ghostmascot.png"))
        self._mascot_source = path
        if not mascot.isNull():
            self.mascot_label.setPixmap(mascot.scaled(
                self.mascot_label.width(), self.mascot_label.height(), Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            ))

    def _update_mascot(self):
        pixmap = self.mascot_label.pixmap()
        hero_width = self.hero.width() if self._columns == 2 else (self.width() - 56) / 3
        self.mascot_label.setVisible(self._show_mascot and self.width() >= 860 and hero_width >= self.mascot_label.width() + 215
                                     and pixmap is not None and not pixmap.isNull())

    def resizeEvent(self, event: QResizeEvent | None = None) -> None:
        super().resizeEvent(event)
        self._reflow(3 if self.width() >= 900 else 2)
        self._update_mascot()


class ToggleSwitch(QAbstractButton):
    """A small on/off switch, drawn to follow the theme accent."""

    def __init__(self, accessible_name="", parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(40, 22)
        self.setAccessibleName(accessible_name)
        self.accent = QColor("#78e6c4")
        self.track = QColor("#3a424b")
        self.toggled.connect(lambda _: self.update())

    def set_colors(self, accent, track):
        self.accent, self.track = QColor(accent), QColor(track)
        self.update()

    def sizeHint(self):
        return QSize(40, 22)

    def paintEvent(self, event: QPaintEvent | None = None) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self.accent if self.isChecked() else self.track)
        painter.drawRoundedRect(QRectF(0, 1, 40, 20), 10, 10)
        painter.setBrush(QColor("#ffffff") if self.isChecked() else QColor("#c9d0d8"))
        x = 21 if self.isChecked() else 3
        painter.drawEllipse(QRectF(x, 4, 14, 14))
        if self.hasFocus():
            painter.setPen(QPen(self.accent, 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(QRectF(0.5, 0.5, 39, 21), 10.5, 10.5)


class BackdropWidget(QWidget):
    """The window's background. In the Ghosty UI style it paints the neon-wave backdrop
    from the maintenance window, recoloured to the colour theme; otherwise it stays plain."""

    RENDER_SIZE = (1600, 1000)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Backdrop")
        self._enabled = False
        self._key = None
        self._pixmap = None
        self._opacity = 1.0

    def set_backdrop(self, enabled, first="#d61cff", second="#00eeff", background="#05041a", soft=False):
        """enabled: draw a backdrop at all. soft: calm colour glow (for glass on the Professional
        style) instead of the Ghosty neon waves."""
        light = QColor(background).lightness() > 150
        key = (enabled, first, second, background, light, soft)
        if key == self._key:
            return
        self._key = key
        self._enabled = enabled
        self._background = QColor(background)
        if enabled and soft:
            self._opacity = 1.0
            self._pixmap = self._paint_soft_glow(first, second, background, light)
        elif enabled:
            from src.gui.maintenance_window import paint_neon_waves
            self._opacity = 0.22 if light else 1.0
            self._pixmap = paint_neon_waves(*self.RENDER_SIZE, first=first, second=second, background=background)
        else:
            self._pixmap = None
        self.update()

    def _paint_soft_glow(self, first, second, background, light):
        """Large, gentle colour pools so glass panels have something to show through."""
        from PyQt6.QtGui import QRadialGradient
        width, height = self.RENDER_SIZE
        pixmap = QPixmap(width, height)
        pixmap.fill(QColor(background))
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        strength = 70 if light else 95
        for cx, cy, radius, colour, alpha in ((0.18, 0.22, 0.55, first, strength), (0.86, 0.78, 0.60, second, strength),
                                              (0.70, 0.12, 0.38, second, strength // 2),
                                              (0.30, 0.92, 0.42, first, strength // 2)):
            gradient = QRadialGradient(QPointF(width * cx, height * cy), width * radius)
            c = QColor(colour)
            c.setAlpha(alpha)
            gradient.setColorAt(0.0, c)
            c.setAlpha(0)
            gradient.setColorAt(1.0, c)
            painter.setBrush(gradient)
            painter.drawRect(QRectF(0, 0, width, height))
        painter.end()
        return pixmap

    @property
    def enabled(self):
        return self._enabled

    def paintEvent(self, event: QPaintEvent | None = None) -> None:
        if not self._enabled or self._pixmap is None:
            return
        painter = QPainter(self)
        painter.fillRect(self.rect(), self._background)
        painter.setOpacity(self._opacity)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawPixmap(QRectF(self.rect()), self._pixmap, QRectF(self._pixmap.rect()))


class GuideBanner(QFrame):
    """Plain-language help for the page that is open. Shown while Guide mode is on."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("GuideBanner")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(20, 6, 14, 6)
        layout.setSpacing(10)
        self.icon_label = QLabel("?")
        self.icon_label.setObjectName("GuideTitle")
        self.icon_label.setFixedWidth(14)
        layout.addWidget(self.icon_label, 0, Qt.AlignmentFlag.AlignTop)
        text = QVBoxLayout()
        text.setSpacing(3)
        self.title_label = QLabel()
        self.title_label.setObjectName("GuideTitle")
        text.addWidget(self.title_label)
        self.body_label = QLabel()
        self.body_label.setWordWrap(True)
        self.body_label.setTextFormat(Qt.TextFormat.RichText)
        text.addWidget(self.body_label)
        layout.addLayout(text, 1)
        self.hide_btn = QPushButton("Hide guides")
        self.hide_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.hide_btn.setToolTip("Turn Guide mode off. Switch it back on in Settings > Appearance.")
        layout.addWidget(self.hide_btn, 0, Qt.AlignmentFlag.AlignTop)

    def set_guide(self, title, body):
        self.title_label.setText(title)
        self.body_label.setText(body)


class NotificationBanner(QFrame):
    def __init__(self, message, button_text="View details", parent=None):
        super().__init__(parent)
        self.setObjectName("NotificationBanner")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(24, 10, 24, 10)
        layout.setSpacing(14)
        self.icon_label = QLabel("↗")
        self.icon_label.setObjectName("HeroEyebrow")
        layout.addWidget(self.icon_label)
        self.msg_label = QLabel(message)
        self.msg_label.setWordWrap(True)
        layout.addWidget(self.msg_label, 1)
        self.action_btn = QPushButton(button_text)
        self.action_btn.setObjectName("PrimaryBtn")
        self.action_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        layout.addWidget(self.action_btn)
