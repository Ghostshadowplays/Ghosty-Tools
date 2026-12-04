"""Shared widgets for the Ghosty control room."""

from collections import deque
from datetime import date, timedelta
import sys

from PyQt6.QtCore import QLocale, Qt, QRectF, QPointF, QSize, QTimer
from PyQt6.QtGui import QPainter, QColor, QLinearGradient, QPen, QFont, QPainterPath, QPixmap, QPaintEvent, QResizeEvent
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QFrame,
    QGridLayout, QSizePolicy, QStackedWidget, QLayout, QTextBrowser,
)

from src.gui.checkup_view import CheckupPanel
from src.gui.icons import tool_icon
from src.utils.helpers import get_resource_path


def _western_easter(year):
    """Calculate Gregorian Easter Sunday using Oudin's algorithm."""
    # https://aa.usno.navy.mil/faq/easter
    century = year // 100
    lunar_cycle = year % 19
    correction = max(0, century - 17) // 25
    moon = (century - century // 4 - (century - correction) // 3 + 19 * lunar_cycle + 15) % 30
    moon -= (moon // 28) * (1 - (moon // 28) * (29 // (moon + 1)) * ((21 - lunar_cycle) // 11))
    weekday = (year + year // 4 + moon + 2 - century + century // 4) % 7
    return date(year, 3, 28) + timedelta(days=moon - weekday)


def _mascot_region():
    if sys.platform == "win32":
        import ctypes

        try:
            region = ctypes.create_unicode_buffer(16)
            if ctypes.windll.kernel32.GetUserDefaultGeoName(region, len(region)):
                return region.value
        except (AttributeError, OSError):
            pass
    return QLocale.territoryToCode(QLocale.system().territory())


def _mascot_filename(today, region):
    if (today.month, today.day) in ((12, 31), (1, 1)):
        return "Neon_New_Year_Ghost_Mascot.png"
    if region == "GB" and (today.month, today.day) == (11, 5):
        return "Neon_Bonfire_Ghost_Mascot.png"
    if region == "US" and today.month == 11:
        first_day = date(today.year, 11, 1)
        thanksgiving = first_day + timedelta(days=(3 - first_day.weekday()) % 7 + 21)
        if 0 <= (today - thanksgiving).days <= 3:
            return "Neon_Thanksgiving_Ghost_Mascot.png"
    if today.month == 12 and today.day <= 25:
        return "Neon_Santa_Ghost Mascot.png"
    if today.month == 10 and today.day >= 25:
        return "Neon_Halloween_Ghost_Mascot.png"
    if today.month in (3, 4) and -2 <= (today - _western_easter(today.year)).days <= 1:
        return "Neon_Easter_Ghost_Mascot.png"
    return "Neon_ghost_mascot.png"


class GhostyMascot(QLabel):
    def __init__(self, size, parent=None):
        super().__init__(parent)
        self.setAccessibleName("Ghosty mascot")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setFixedSize(size, size)
        self._artwork_name = None
        self.artwork = QPixmap()
        self._refresh_artwork()
        self._season_timer = QTimer(self)
        self._season_timer.timeout.connect(self._refresh_artwork)
        self._season_timer.start(60_000)

    def _refresh_artwork(self):
        name = _mascot_filename(date.today(), _mascot_region())
        if name == self._artwork_name:
            return
        self._artwork_name = name
        self.artwork = QPixmap(get_resource_path(f"images/{name}"))
        if self.artwork.isNull():
            self.artwork = QPixmap(get_resource_path("images/Neon_ghost_mascot.png"))
        if self.artwork.isNull():
            original = QPixmap(get_resource_path("images/ghostmascot.png"))
            self.artwork = original.copy(376, 142, 736, 810) if not original.isNull() else original
        self._scale_artwork()

    def set_display_size(self, size):
        if self.width() == size and self.height() == size:
            return
        self.setFixedSize(size, size)
        self._scale_artwork()

    def _scale_artwork(self):
        if not self.artwork.isNull():
            self.setPixmap(self.artwork.scaled(
                self.size(), Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            ))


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

    def heightForWidth(self, width):
        # Pages with wrapping text make the scroll area ask for height-for-width, and QStackedLayout answers
        # with the tallest page of all — so every page was as tall as the Recovery Centre. Answer for the
        # page on screen instead.
        page = self.currentWidget()
        if page is None:
            return super().heightForWidth(width)
        height = page.heightForWidth(width) if page.hasHeightForWidth() else -1
        return height if height > 0 else page.sizeHint().height()


class NavButton(QPushButton):
    def __init__(self, title, subtitle="", icon_text="", count=None, parent=None):
        super().__init__(parent)
        self._title = title
        self.search_text = f"{title} {subtitle}".casefold()
        self.setObjectName("NavButton")
        self.setCheckable(True)
        self.setFixedHeight(39)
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
    """System Pulse score on a circular track."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._value = 0
        self._has_reading = False
        self._status = "Waiting for a reading"
        self._color = self.palette().highlight().color()
        self._track = self.palette().mid().color()
        self._ink = self.palette().windowText().color()
        self.setFixedSize(92, 92)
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
        bounds = QRectF(6, 6, 80, 80)
        painter.setPen(QPen(self._track, 7))
        painter.drawEllipse(bounds)
        if self._has_reading and self._value:
            painter.setPen(QPen(self._color, 7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawArc(bounds, 90 * 16, round(-360 * 16 * self._value / 100))
        painter.setPen(self._ink)
        font = QFont()
        font.setFamilies(["Space Grotesk", "Inter", "Segoe UI"])
        font.setPixelSize(30)
        font.setWeight(QFont.Weight.Bold)
        painter.setFont(font)
        painter.drawText(bounds, Qt.AlignmentFlag.AlignCenter, str(self._value) if self._has_reading else "—")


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
        shade = QColor(self.color)
        shade.setAlpha(20)
        transparent = QColor(shade)
        transparent.setAlpha(0)
        crest = min(point.y() for point in points)
        fade_end = min(crest + 18, bounds.bottom() + 1)
        wash = QLinearGradient(0, crest, 0, fade_end)
        wash.setColorAt(0, shade)
        wash.setColorAt(1, transparent)
        painter.fillPath(fill, wash)
        painter.setPen(QPen(self.color, 1.7))
        painter.drawPath(line)


def show_when_filled(widget, hint: "QLabel | None" = None):
    """Hide a results list or text box while it's empty (and show ``hint`` instead) — no big empty boxes."""
    from PyQt6 import sip
    if hasattr(widget, "count"):
        has_content = lambda: widget.count() > 0  # noqa: E731
        model = widget.model()
        model.rowsInserted.connect(lambda *_: update())
        model.rowsRemoved.connect(lambda *_: update())
        # clear() only emits modelReset — and so does the list's destructor, when touching the widget would
        # crash. So look again a moment later, once we can tell whether the widget still exists.
        model.modelReset.connect(lambda *_: QTimer.singleShot(0, update))
    else:
        has_content = lambda: bool(widget.toPlainText().strip())  # noqa: E731
        widget.textChanged.connect(lambda: update())

    def update():
        if sip.isdeleted(widget) or (hint is not None and sip.isdeleted(hint)):
            return
        filled = has_content()
        widget.setVisible(filled)
        if hint is not None:
            hint.setVisible(not filled)

    update()
    return hint


def hint_label(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("MutedText")
    label.setWordWrap(True)
    return label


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
        self.layout.setContentsMargins(20, 18, 20, 18)
        self.layout.setSpacing(12)
        self.layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        if title:
            self.title_label = QLabel(title.upper())
            self.title_label.setObjectName("SectionTitle")
            self.layout.addWidget(self.title_label)


class MonitorCard(DashboardCard):
    def __init__(self, title, parent=None):
        super().__init__(title, parent)
        self.setObjectName("MonitorCard")
        self.layout.setContentsMargins(18, 14, 18, 14)
        self.layout.setSpacing(8)
        self.value_label = QLabel("—")
        self.value_label.setObjectName("MetricValue")
        self.layout.addWidget(self.value_label)
        self.details_label = QLabel("Waiting for a reading")
        self.details_label.setObjectName("MutedText")
        self.details_label.setWordWrap(True)
        self.layout.addWidget(self.details_label)
        self.sparkline = Sparkline(self.palette().highlight().color())
        self.layout.addWidget(self.sparkline)
    def set_reading(self, value, details=None):
        value = max(0, min(100, int(value)))
        self.value_label.setText(f"{value}%")
        self.sparkline.add_sample(value)
        if details is not None:
            self.details_label.setText(details)

    def set_unavailable(self, details):
        self.value_label.setText("—")
        self.details_label.setText(details)
        self.sparkline.samples.clear()
        self.sparkline.update()


class DashboardPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.layout = QVBoxLayout(self)
        self.layout.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self.layout.setContentsMargins(28, 26, 28, 26)
        self.layout.setSpacing(16)

        hero = QFrame()
        hero.setObjectName("DashboardHero")
        hero_layout = QHBoxLayout(hero)
        hero_layout.setContentsMargins(20, 18, 20, 18)
        hero_layout.setSpacing(22)
        intro = QVBoxLayout()
        intro.setSpacing(8)
        eyebrow = QLabel("YOUR MACHINE. YOUR COMMAND.")
        eyebrow.setObjectName("HeroEyebrow")
        intro.addWidget(eyebrow)
        self.title_label = QLabel("Checking how your PC is doing…")
        self.title_label.setWordWrap(True)
        self.title_label.setObjectName("HeroTitle")
        intro.addWidget(self.title_label)
        self.attention_summary = QLabel()
        self.attention_summary.setObjectName("MutedText")
        self.attention_summary.setWordWrap(True)
        self.attention_summary.hide()
        intro.addWidget(self.attention_summary)
        self.os_label = QLabel("Reading your system…")
        self.os_label.setObjectName("MutedText")
        self.os_label.setWordWrap(True)
        intro.addWidget(self.os_label)
        hero_layout.addLayout(intro, 3)
        self.mascot_label = GhostyMascot(132)
        hero_layout.insertWidget(0, self.mascot_label)
        health = QVBoxLayout()
        health.setSpacing(6)
        health_title = QLabel("SYSTEM PULSE")
        health_title.setObjectName("SectionTitle")
        health.addWidget(health_title)
        self.health_circle = CircularProgressBar()
        hero_layout.addWidget(self.health_circle)
        self.health_status = QLabel("Waiting for a reading")
        self.health_status.setObjectName("PulseStatus")
        health.addWidget(self.health_status)
        self.health_warning = QLabel("Checking CPU, memory and storage…")
        self.health_warning.setObjectName("MutedText")
        self.health_warning.setWordWrap(True)
        self.health_warning.setMinimumWidth(235)
        health.addWidget(self.health_warning)
        self.health_details_btn = QPushButton("How is this scored?")
        self.health_details_btn.setObjectName("LinkButton")
        self.health_details_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.health_details_btn.setFlat(True)
        self.health_details_btn.setMaximumWidth(250)
        health.addWidget(self.health_details_btn)
        hero_layout.addLayout(health, 2)
        self.layout.addWidget(hero)

        # "Start here": the one-click check-up, full width under the hero.
        self.attention_card = DashboardCard("Check-up")
        self.checkup = CheckupPanel()
        self.attention_card.layout.addWidget(self.checkup)
        self.attention_rows = self.checkup.extra_rows
        self.layout.addWidget(self.attention_card)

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
        self.system_details.setMinimumHeight(260)
        self.system_details.setOpenExternalLinks(False)
        self.system_details.hide()
        self.system_details_toggle.toggled.connect(self.system_details.setVisible)
        self.system_details_toggle.toggled.connect(
            lambda expanded: self.system_details_toggle.setText("Hide details" if expanded else "System details")
        )
        self.system_card.layout.addWidget(self.system_details)

        monitors = QHBoxLayout()
        monitors.setSpacing(16)
        self.cpu_card = MonitorCard("Processor")
        self.mem_card = MonitorCard("Memory")
        self.gpu_card = MonitorCard("Graphics")
        self.gpu_card.details_label.setText("Reading GPU load from the display driver…")
        for card in (self.cpu_card, self.mem_card, self.gpu_card):
            monitors.addWidget(card, 1)
        self.layout.addLayout(monitors)

        lower = QHBoxLayout()
        lower.setSpacing(16)
        left = QVBoxLayout()
        right = QVBoxLayout()
        left.setSpacing(16)
        right.setSpacing(16)
        lower.addLayout(left, 6)
        lower.addLayout(right, 5)
        self.actions_card = DashboardCard("Quick actions")
        self.scan_btn = QPushButton("Run security scan")
        self.scan_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.tune_btn = QPushButton("Quick tune-up")
        self.tune_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.quick_actions = QGridLayout()
        self.quick_actions.setSpacing(8)
        self.quick_actions.addWidget(self.scan_btn, 0, 0)
        self.quick_actions.addWidget(self.tune_btn, 0, 1)
        self.actions_card.layout.addLayout(self.quick_actions)
        self.storage_card = DashboardCard("Storage")
        self.storage_grid = QVBoxLayout()
        self.storage_grid.setSpacing(8)
        self.storage_card.layout.addLayout(self.storage_grid)
        self.alerts_card = DashboardCard("System signals")
        self.activity_card = DashboardCard("Recent activity")
        left.addWidget(self.actions_card)
        left.addWidget(self.activity_card, 1)
        right.addWidget(self.storage_card)
        right.addWidget(self.alerts_card, 1)
        self.layout.addLayout(lower)
        self.layout.addStretch()

    def set_pulse_headline(self, score):
        if score is None:
            headline = "Checking how your PC is doing…"
        elif score >= 80:
            headline = "Your PC is in good shape."
        elif score >= 60:
            headline = "Your PC is doing fine. A few things are worth a look."
        else:
            headline = "Your PC needs attention."
        self.title_label.setText(headline)

    def set_attention_summary(self, count, last_scan):
        noun = "thing needs" if count == 1 else "things need"
        detail = f"{count} {noun} attention"
        if last_scan:
            detail += f" · last scan {last_scan['time']}"
        self.attention_summary.setText(detail)
        self.attention_summary.setVisible(count > 0)

    def set_pulse_status(self, status):
        self.health_status.setText(status)
        role = {"Excellent": "good", "Good": "good", "Fair": "warning", "Poor": "problem"}.get(status)
        self.health_status.setProperty("role", role)
        self.health_status.style().unpolish(self.health_status)
        self.health_status.style().polish(self.health_status)

    def apply_theme(self, colors):
        for card, role in ((self.cpu_card, "primary"), (self.mem_card, "secondary"),
                           (self.gpu_card, "primary")):
            card.sparkline.color = QColor(colors[role])
            card.sparkline.update()
        self.health_circle._track = QColor(colors["border"])
        self.health_circle._color = QColor(colors["primary"])
        self.health_circle._ink = QColor(colors["card_text"])
        self.health_circle.update()

    def resizeEvent(self, event: QResizeEvent | None = None) -> None:
        super().resizeEvent(event)
        self.mascot_label.set_display_size(132 if self.width() >= 840 else 96)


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
