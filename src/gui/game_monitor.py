"""Game performance monitor: background watcher, Gaming-page card and report window."""

from __future__ import annotations

import time
from datetime import datetime

from PyQt6.QtCore import QPointF, Qt, QThread, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import (QCheckBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QListWidget,
                             QListWidgetItem, QMessageBox, QPushButton, QScrollArea, QVBoxLayout, QWidget)

from src.gui.dashboard import DashboardCard
from src.gui.security_view import chip, dot, rgba

LEVEL_COLOURS = {"red": "#ff5c5c", "amber": "#f5a623", "green": "#3ecf6e"}
FPS_COLOUR, GPU_COLOUR = "#b388ff", "#3ecf6e"


class GameWatcher(QThread):
    """Watches for games, measures them while they run and reports when they close."""

    status = pyqtSignal(str)
    session_finished = pyqtSignal(dict)

    SCAN_SECONDS = 5
    LIBRARY_REFRESH_SECONDS = 600

    def __init__(self, refresh_hz: float | None = None, parent=None):
        super().__init__(parent)
        self.refresh_hz = refresh_hz
        self._stop = False
        self.library_size = 0

    def stop(self):
        self._stop = True

    def _sleep(self, seconds):
        end = time.monotonic() + seconds
        while not self._stop and time.monotonic() < end:
            time.sleep(0.2)

    def run(self):
        from src.core.game_library import GameLibrary, ProcessScanner
        scanner, library, loaded = ProcessScanner(), None, 0.0
        while not self._stop:
            if library is None or time.monotonic() - loaded > self.LIBRARY_REFRESH_SECONDS:
                library, loaded = GameLibrary(), time.monotonic()
                self.library_size = len(library)
            self.status.emit(f"Watching for games · {self.library_size} found in your game libraries.")
            try:
                running = scanner.scan(library)
            except Exception:
                running = None
            if running is not None:
                self._record(running)
                continue
            self._sleep(self.SCAN_SECONDS)

    def _record(self, running):
        import psutil
        from src.core import game_session as gs
        name = running.game.name
        try:
            process = psutil.Process(running.pid)
            created = process.create_time()
        except psutil.Error:
            return
        hardware = gs.hardware_snapshot()
        sampler = gs.SystemSampler(running.pid)
        recorder, fps_note = None, ""
        if gs.presentmon_path() is None:
            fps_note = "Frame rate wasn't measured — set up frame-rate measurement on the Gaming page."
        else:
            recorder = gs.FrameRecorder(running.pid)
            if not recorder.start():
                fps_note, recorder = recorder.error, None
        started = time.time()
        samples = []
        try:
            while not self._stop:
                try:
                    alive = process.is_running() and process.create_time() == created
                except psutil.Error:
                    alive = False
                if not alive:
                    break
                minutes = int(time.time() - started) // 60
                self.status.emit(f"Recording {name} · {minutes} min so far. The report appears when you close the game.")
                sample = sampler.sample()
                sample["t"] = round(time.time() - started)
                sample["fps"] = recorder.fps_since_last() if recorder else None
                samples.append(sample)
                self._sleep(gs.SAMPLE_SECONDS)
        finally:
            sampler.close()
            frame_times = []
            if recorder:
                recorder.stop()
                frame_times = recorder.parser.frame_times()
                if not frame_times and recorder.error:
                    fps_note = recorder.error
        ended = time.time()
        if ended - started < gs.MIN_SESSION_SECONDS or len(samples) < 5:
            return
        report = gs.build_report(name, running.exe, started, ended, samples, frame_times, hardware,
                                 self.refresh_hz, fps_note)
        try:
            report["_path"] = gs.save_report(report)
        except OSError:
            pass
        self.session_finished.emit(report)


class FrameRateSetupWorker(QThread):
    """Downloads PresentMon (verified) and asks Windows for permission to read frame timings."""

    progress = pyqtSignal(str)
    done = pyqtSignal(bool, str)

    def __init__(self, grant_permission: bool, parent=None):
        super().__init__(parent)
        self.grant_permission = grant_permission

    def run(self):
        from src.core import game_session as gs
        try:
            if gs.presentmon_path() is None:
                def report(done, total):
                    if total:
                        self.progress.emit(f"Downloading PresentMon… {done * 100 // total}%")
                self.progress.emit("Downloading PresentMon from Intel…")
                gs.download_presentmon(report)
            if self.grant_permission:
                self.progress.emit("Waiting for the administrator prompt…")
                ok, message = gs.set_frame_time_permission(True)
                if not ok:
                    self.done.emit(False, message)
                    return
            self.done.emit(True, "")
        except Exception as error:
            self.done.emit(False, str(error) or type(error).__name__)


class PermissionWorker(QThread):
    """Removes the frame-timing permission without freezing the window during the admin prompt."""
    done = pyqtSignal(bool, str)

    def run(self):
        from src.core import game_session as gs
        self.done.emit(*gs.set_frame_time_permission(False))


class TimelineChart(QWidget):
    """Frame rate (left scale) and graphics-card load (0–100%) over the session."""

    def __init__(self, timeline: list[dict], parent=None):
        super().__init__(parent)
        self.timeline = timeline
        self.setMinimumHeight(170)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.rect().adjusted(40, 10, -10, -22)
        muted = QColor("#8a8f98")
        painter.setPen(QPen(QColor(138, 143, 152, 60), 1))
        for step in range(5):
            y = rect.top() + rect.height() * step / 4
            painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
        points = self.timeline
        if len(points) < 2:
            painter.setPen(muted)
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Not enough data for a chart.")
            return
        span = max(1, (points[-1].get("t") or 0) - (points[0].get("t") or 0))
        fps_values = [p["fps"] for p in points if p.get("fps")]
        fps_top = max(30, (max(fps_values) if fps_values else 60) * 1.15)

        def line(key, top, colour):
            path, started = QPainterPath(), False
            for point in points:
                value = point.get(key)
                if value is None:
                    started = False
                    continue
                x = rect.left() + rect.width() * ((point.get("t") or 0) - (points[0].get("t") or 0)) / span
                y = rect.bottom() - rect.height() * min(value, top) / top
                if started:
                    path.lineTo(x, y)
                else:
                    path.moveTo(x, y)
                    started = True
            painter.setPen(QPen(QColor(colour), 2))
            painter.drawPath(path)

        line("gpu", 100, GPU_COLOUR)
        if fps_values:
            line("fps", fps_top, FPS_COLOUR)
        painter.setPen(muted)
        if fps_values:
            painter.drawText(2, rect.top() + 10, f"{fps_top:.0f}")
        painter.drawText(2, rect.bottom(), "0")
        painter.drawText(rect.left(), self.height() - 4, "start")
        painter.drawText(rect.right() - 60, self.height() - 4, f"{span // 60} min")


def _tile(value: str, caption: str, colour: str | None = None) -> QFrame:
    tile = QFrame()
    tile.setObjectName("MetricTile")
    tile.setStyleSheet("QFrame#MetricTile { border:1px solid rgba(138,143,152,0.35); border-radius:10px; }")
    layout = QVBoxLayout(tile)
    layout.setContentsMargins(12, 8, 12, 8)
    number = QLabel(value)
    number.setStyleSheet(f"font-size:20px; font-weight:700; {'color:' + colour + ';' if colour else ''}")
    layout.addWidget(number)
    label = QLabel(caption)
    label.setObjectName("MutedText")
    layout.addWidget(label)
    return tile


class GameReportDialog(QDialog):
    def __init__(self, report: dict, main_window=None, parent=None):
        super().__init__(parent or main_window)
        self.report, self.main_window = report, main_window
        self.setWindowTitle(f"Game report · {report.get('game', 'Game')}")
        self.resize(780, 760)
        outer = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setSpacing(14)
        scroll.setWidget(body)
        outer.addWidget(scroll)

        when = report.get("started", "")
        try:
            when = datetime.fromisoformat(when).strftime("%d %b %Y at %H:%M")
        except ValueError:
            pass
        title = QLabel(report.get("game", "Game"))
        title.setStyleSheet("font-size:22px; font-weight:700;")
        layout.addWidget(title)
        sub = QLabel(f"Played {when} for {max(1, report.get('duration_s', 0) // 60)} min · "
                     f"{report.get('hardware', {}).get('gpu') or 'Unknown graphics card'}")
        sub.setObjectName("MutedText")
        layout.addWidget(sub)

        colour = LEVEL_COLOURS.get(report.get("level"), "#8a8f98")
        verdict = report.get("verdict", {})
        banner = QFrame()
        banner.setObjectName("Verdict")
        banner.setStyleSheet(f"QFrame#Verdict {{ border:1px solid {rgba(colour, 0.45)}; border-radius:12px; "
                             f"background:{rgba(colour, 0.10)}; }}")
        banner_layout = QVBoxLayout(banner)
        headline = QLabel(verdict.get("title", ""))
        headline.setStyleSheet(f"font-size:17px; font-weight:700; color:{colour};")
        headline.setWordWrap(True)
        banner_layout.addWidget(headline)
        detail = QLabel(verdict.get("detail", ""))
        detail.setWordWrap(True)
        banner_layout.addWidget(detail)
        layout.addWidget(banner)
        if report.get("game_note"):
            note = QLabel(f"<b>About {report.get('settings_profile') or report.get('game')}:</b> {report['game_note']}")
            note.setWordWrap(True)
            note.setObjectName("MutedText")
            layout.addWidget(note)

        metrics = report.get("metrics", {})
        fps = metrics.get("fps") or {}
        grid = QGridLayout()
        grid.setSpacing(10)

        def fmt(value, unit="", digits=0):
            return "—" if value is None else f"{value:.{digits}f}{unit}"

        vram = metrics.get("vram_peak_gb")
        vram_text = "—" if vram is None else f"{vram:.1f}/{metrics.get('vram_total_gb') or '?'} GB"
        tiles = [(fmt(fps.get("avg")), "Average FPS", FPS_COLOUR), (fmt(fps.get("low1")), "1% low FPS", None),
                 (fmt(metrics.get("gpu_busy"), "%"), "Graphics card busy", GPU_COLOUR),
                 (fmt(metrics.get("cpu_busiest_core"), "%"), "Busiest processor core", None),
                 (vram_text, "Video memory peak", None), (fmt(metrics.get("gpu_temp_peak"), " °C"), "GPU temperature peak", None)]
        for index, (value, caption, tint) in enumerate(tiles):
            grid.addWidget(_tile(value, caption, tint), index // 3, index % 3)
        layout.addLayout(grid)
        if report.get("fps_note"):
            note = QLabel(report["fps_note"])
            note.setObjectName("MutedText")
            note.setWordWrap(True)
            layout.addWidget(note)

        chart_title = QLabel(f'<span style="color:{FPS_COLOUR}">━</span> Frame rate &nbsp; '
                             f'<span style="color:{GPU_COLOUR}">━</span> Graphics card busy (0–100%)')
        chart_title.setObjectName("MutedText")
        layout.addWidget(chart_title)
        layout.addWidget(TimelineChart(report.get("timeline", [])))

        others = report.get("findings", [])[1:]
        if others:
            also = QLabel("ALSO NOTICED")
            also.setObjectName("SectionTitle")
            layout.addWidget(also)
            for finding in others:
                label = QLabel(f"<b>{finding['title']}</b> — {finding['detail']}")
                label.setWordWrap(True)
                layout.addWidget(label)

        profile_name = report.get("settings_profile")
        tips_title = QLabel(f"WHAT TO CHANGE IN {profile_name.upper()}" if profile_name
                            else "WHAT TO CHANGE IN THE GAME'S SETTINGS")
        tips_title.setObjectName("SectionTitle")
        layout.addWidget(tips_title)
        for number, tip in enumerate(report.get("tips", []), start=1):
            label = QLabel(f"<b>{number}.</b> {tip}")
            label.setWordWrap(True)
            layout.addWidget(label)
        hint = QLabel("Change one setting at a time and play for a few minutes — the next report will show "
                      "whether it helped." + ("" if profile_name else " Ghosty doesn't have settings advice "
                      "specific to this game yet; “Ask AI” can name its exact menu options."))
        hint.setObjectName("MutedText")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        layout.addStretch()

        buttons = QHBoxLayout()
        buttons.addStretch()
        if main_window is not None and getattr(main_window, "ai_buttons_enabled", lambda: False)():
            ask = QPushButton("Ask AI for settings for this game")
            ask.clicked.connect(self._ask_ai)
            buttons.addWidget(ask)
        close = QPushButton("Close")
        close.setObjectName("PrimaryBtn")
        close.clicked.connect(self.close)
        buttons.addWidget(close)
        outer.addLayout(buttons)

    def _ask_ai(self):
        from src.core.game_session import report_context
        game = self.report.get('game') or 'this game'
        self.main_window.open_ai_assistant(f"{game} performance", report_context(self.report),
                                           f"Which settings should I change in {game}'s menus, and to what?")


class GamePerformanceCard(DashboardCard):
    """Gaming-page card: on/off, frame-rate setup and recent reports."""

    def __init__(self, main_window):
        super().__init__("")
        self.main_window = main_window
        top = QHBoxLayout()
        self.status = QLabel("Starting the game watcher…")
        self.status.setStyleSheet("font-size:14px; font-weight:600;")
        self.status.setWordWrap(True)
        top.addWidget(self.status, 1)
        self.enabled = QCheckBox("Watch for games")
        self.enabled.setToolTip("Turn automatic game reports on or off")
        self.enabled.setChecked(main_window._app_settings.get("game_monitor_enabled", True))
        self.enabled.toggled.connect(main_window.set_game_monitor_enabled)
        top.addWidget(self.enabled, 0, Qt.AlignmentFlag.AlignTop)
        self.layout.addLayout(top)
        intro = QLabel("Play any game with Ghosty open. When you close it, you'll get a report saying what held "
                       "it back and which settings to change. Ghosty only watches from outside the game, so it's "
                       "safe with anti-cheat.")
        intro.setWordWrap(True)
        intro.setObjectName("MutedText")
        self.layout.addWidget(intro)

        fps_row = QHBoxLayout()
        self.fps_status = QLabel()
        self.fps_status.setWordWrap(True)
        self.fps_status.setObjectName("MutedText")
        fps_row.addWidget(self.fps_status, 1)
        self.fps_button = QPushButton("Set up frame-rate measurement…")
        self.fps_button.clicked.connect(self.setup_frame_rate)
        fps_row.addWidget(self.fps_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.undo_button = QPushButton("Remove permission")
        self.undo_button.setToolTip("Take your account out of Windows' Performance Log Users group again")
        self.undo_button.clicked.connect(self.remove_permission)
        fps_row.addWidget(self.undo_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.layout.addLayout(fps_row)

        list_header = QHBoxLayout()
        recent = QLabel("RECENT REPORTS")
        recent.setObjectName("SectionTitle")
        list_header.addWidget(recent)
        list_header.addStretch()
        self.open_button = QPushButton("Open report")
        self.open_button.clicked.connect(lambda: self.open_report(self.reports.currentItem()))
        list_header.addWidget(self.open_button)
        self.layout.addLayout(list_header)
        self.reports = QListWidget()
        self.reports.setStyleSheet("QListWidget::item { padding: 0px; }")
        self.reports.setMinimumHeight(260)
        self.reports.itemDoubleClicked.connect(lambda item: self.open_report(item))
        self.reports.currentItemChanged.connect(
            lambda item, _old: self.open_button.setEnabled(bool(item and item.data(Qt.ItemDataRole.UserRole))))
        self.layout.addWidget(self.reports)
        self.refresh_frame_rate_status()
        self.refresh_reports()

    def refresh_frame_rate_status(self):
        from src.core import game_session as gs
        import sys
        if sys.platform != "win32":
            self.fps_status.setText("Frame-rate measurement is available on Windows. Other readings still work.")
            self.fps_button.hide()
            return
        from src.utils.helpers import is_admin
        installed = gs.presentmon_path() is not None
        allowed = gs.can_read_frame_times()
        pending = self.main_window._app_settings.get("game_monitor_permission_requested")
        self.undo_button.setVisible(bool(pending) and not is_admin())
        if installed and allowed:
            self.fps_status.setText('<span style="color:#3ecf6e">●</span> Frame rate is measured with Intel '
                                    "PresentMon.")
            self.fps_button.hide()
        elif installed and pending:
            self.fps_status.setText('<span style="color:#f5a623">●</span> Almost ready — sign out of Windows and '
                                    "back in once so the new permission takes effect.")
            self.fps_button.setText("Try setup again…")
            self.fps_button.show()
        else:
            self.fps_status.setText('<span style="color:#8a8f98">●</span> Frame rate isn\'t measured yet. '
                                    "Graphics card, processor, memory and temperature still are.")
            self.fps_button.setText("Set up frame-rate measurement…")
            self.fps_button.show()

    def setup_frame_rate(self):
        from src.core import game_session as gs
        needs_permission = not gs.can_read_frame_times()
        steps = ["• Download Intel PresentMon (free and open source, about 1 MB). Ghosty checks Intel's "
                 "signature and checksum before keeping it."]
        if needs_permission:
            steps.append("• Add your account to Windows' “Performance Log Users” group, which lets programs "
                         "read frame timings without running as administrator. Windows will ask for "
                         "administrator approval, and you'll need to sign out and back in once.")
        text = "To measure frame rate, Ghosty needs to:\n\n" + "\n\n".join(steps)
        if needs_permission:
            text += "\n\nYou can undo the permission at any time from this page."
        if QMessageBox.question(self, "Frame-rate measurement", text) != QMessageBox.StandardButton.Yes:
            return
        self.fps_button.setEnabled(False)
        worker = FrameRateSetupWorker(needs_permission, self)
        worker.progress.connect(self.fps_status.setText)
        worker.done.connect(lambda ok, message: self._setup_done(ok, message, needs_permission))
        self._setup_worker = worker
        worker.start()

    def _setup_done(self, ok, message, needed_permission):
        self.fps_button.setEnabled(True)
        if ok and needed_permission:
            self.main_window._app_settings["game_monitor_permission_requested"] = True
            self.main_window._save_json(self.main_window.settings_path, self.main_window._app_settings)
            self.main_window.log_activity("Game reports: added this account to Performance Log Users")
        if not ok:
            QMessageBox.warning(self, "Frame-rate measurement", f"Setup didn't finish: {message}")
        self.refresh_frame_rate_status()

    def remove_permission(self):
        if QMessageBox.question(self, "Frame-rate measurement",
                                "Remove your account from Windows' Performance Log Users group? Ghosty will stop "
                                "measuring frame rate after you sign out and back in. Windows will ask for "
                                "administrator approval.") != QMessageBox.StandardButton.Yes:
            return
        self.undo_button.setEnabled(False)
        worker = PermissionWorker(self)
        worker.done.connect(self._permission_removed)
        self._permission_worker = worker
        worker.start()

    def _permission_removed(self, ok, message):
        self.undo_button.setEnabled(True)
        if ok or "not a member" in message.lower():
            self.main_window._app_settings["game_monitor_permission_requested"] = False
            self.main_window._save_json(self.main_window.settings_path, self.main_window._app_settings)
            self.main_window.log_activity("Game reports: removed this account from Performance Log Users")
            QMessageBox.information(self, "Frame-rate measurement",
                                    "Done. The change takes full effect after you sign out of Windows and back in.")
        else:
            QMessageBox.warning(self, "Frame-rate measurement", f"The permission wasn't removed: {message}")
        self.refresh_frame_rate_status()

    def set_status(self, text):
        self.status.setText(text)

    def refresh_reports(self):
        from src.core.game_session import load_reports
        self.reports.clear()
        for report in load_reports():
            when = report.get("started", "")
            try:
                when = datetime.fromisoformat(when).strftime("%d %b %H:%M")
            except ValueError:
                pass
            colour = LEVEL_COLOURS.get(report.get("level"), "#8a8f98")
            fps = (report.get("metrics", {}).get("fps") or {}).get("avg")
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, report)
            item.setData(Qt.ItemDataRole.AccessibleTextRole, f"{report.get('game')}: {report.get('verdict', {}).get('title', '')}")
            row = QWidget()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(10, 6, 10, 6)
            row_layout.setSpacing(12)
            row_layout.addWidget(dot(colour), 0, Qt.AlignmentFlag.AlignVCenter)
            text = QVBoxLayout()
            text.setSpacing(1)
            name = QLabel(report.get("game", "Game"))
            name.setStyleSheet("font-weight:600;")
            text.addWidget(name)
            verdict = QLabel(report.get("verdict", {}).get("title", ""))
            verdict.setObjectName("MutedText")
            text.addWidget(verdict)
            row_layout.addLayout(text, 1)
            if fps:
                row_layout.addWidget(chip(f"{fps:.0f} FPS", FPS_COLOUR))
            when_label = QLabel(when)
            when_label.setObjectName("MutedText")
            row_layout.addWidget(when_label)
            self.reports.addItem(item)
            item.setSizeHint(row.sizeHint())
            self.reports.setItemWidget(item, row)
        if not self.reports.count():
            placeholder = QListWidgetItem()
            placeholder.setFlags(Qt.ItemFlag.NoItemFlags)
            empty = QLabel("No reports yet.\nPlay any game for at least a minute with Ghosty open — "
                           "your first report appears here when you close it.")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setWordWrap(True)
            empty.setObjectName("MutedText")
            empty.setContentsMargins(20, 60, 20, 60)
            self.reports.addItem(placeholder)
            placeholder.setSizeHint(empty.sizeHint())
            self.reports.setItemWidget(placeholder, empty)
        else:
            self.reports.setCurrentRow(0)
        self.open_button.setEnabled(self.reports.currentItem() is not None
                                    and self.reports.currentItem().data(Qt.ItemDataRole.UserRole) is not None)

    def open_report(self, item):
        report = item.data(Qt.ItemDataRole.UserRole) if item else None
        if report:
            dialog = GameReportDialog(report, self.main_window)
            dialog.show()
            self._dialog = dialog
