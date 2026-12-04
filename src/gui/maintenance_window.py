"""The maintenance plan, progress, activity log and verified results."""

from datetime import datetime
import html
from pathlib import Path
import sys

from PyQt6.QtCore import QEasingCurve, QPropertyAnimation, QRect, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QTextCharFormat, QTextCursor
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QDialog, QFileDialog, QFrame, QHBoxLayout, QHeaderView, QLabel,
    QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QScrollArea,
    QStackedWidget, QStyledItemDelegate, QTextEdit, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from src.core.friendly_report import friendly_summary, friendly_text
from src.core.maintenance import MANUAL, READ_ONLY, plan_requires_admin
from src.gui.dashboard import GhostyMascot
from src.utils.helpers import elevate_privileges, is_admin
from src.utils.theme_manager import ThemeManager

# Shown above everything while maintenance runs.  Interrupting DISM/SFC/CHKDSK or
# a package upgrade part-way can leave system files half-repaired, so say so plainly.
WARNING_BEFORE = ("Once maintenance starts, keep your computer on and plugged in, and leave Ghosty Tools open "
                  "until maintenance has finished.")
WARNING_RUNNING = ("Maintenance is running. Do not turn off, restart, sleep or unplug your computer, or close Ghosty "
                   "Tools, until maintenance has finished.")
WARNING_RUNNING_WHY = "Interrupting a repair can leave system files partially repaired."
WARNING_DONE = "Maintenance has finished. It is now safe to use your computer."
WARNING_DONE_RESTART = ("Maintenance has finished. It is now safe to use your computer. Restart when you can so "
                        "Windows can apply the repairs that run at startup.")
ADMIN_NOTICE = ("Ghosty needs administrator access to repair Windows. Without it, Windows blocks almost every step. "
                "Click \"Restart as administrator\" — Ghosty will close, ask Windows for permission, then reopen "
                "this screen so you can start.")
ADMIN_PROMPT = ("Full System Maintenance repairs Windows itself, so it needs administrator access.\n\n"
                "Ghosty Tools will close and reopen as administrator (Windows will ask you to allow it), then this "
                "maintenance screen will open again so you can press Start.")
STATUS_ICON = {"Succeeded": "✓", "Warning": "!", "Failed": "✗", "Skipped": "–", "Unverified": "?", "Running": "●",
               "Pending": "○"}

class RecoveryStatusLabel(QLabel):
    def setText(self, text):
        super().setText(text)
        self.setMinimumHeight(self.heightForWidth(self.width()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.setMinimumHeight(self.heightForWidth(event.size().width()))


class MaintenancePlanDelegate(QStyledItemDelegate):
    """Give wrapped plan cells enough vertical space at the current column width."""

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        tree = self.parent()
        padding = 42 if index.column() == 0 else 18
        width = max(1, tree.columnWidth(index.column()) - padding)
        text = index.data(Qt.ItemDataRole.DisplayRole) or ""
        bounds = option.fontMetrics.boundingRect(
            QRect(0, 0, width, 0), Qt.TextFlag.TextWordWrap.value, text
        )
        return QSize(size.width(), max(size.height(), bounds.height() + 18))


class MaintenanceWindow(QDialog):
    start_requested = pyqtSignal(dict)

    def __init__(self, main_window, plan, reduced_motion=False):
        super().__init__(main_window)
        self.main_window = main_window
        self.plan = plan
        self.worker = None
        self.running = False
        self.summary = None
        self.step_items = {}
        self.completed = self.total = 0
        self._awake_requested = False
        self._current_block = None

        self.setObjectName("MaintenanceWindow")
        self.setWindowTitle("Ghosty Tools — Full System Maintenance")
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.resize(1100, 760)
        self.setMinimumSize(720, 500)
        self.setWindowState(Qt.WindowState.WindowFullScreen)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 20, 24, 20)
        outer.setSpacing(16)
        outer.addWidget(self._header())
        outer.addWidget(self._warning_banner())
        cards = QHBoxLayout()
        cards.setSpacing(16)
        self.stack = QStackedWidget()
        self.stack.addWidget(self._plan_page())
        self.stack.addWidget(self._progress_page())
        self.stack.addWidget(self._completion_page())
        self.reduce_motion.setChecked(reduced_motion)
        cards.addWidget(self.stack, 1)
        cards.addWidget(self._log_panel(), 1)
        outer.addLayout(cards, 1)

        footer = QHBoxLayout()
        footer.addStretch()
        self.stop_button = QPushButton("Stop after current step")
        self.stop_button.clicked.connect(self._request_stop)
        self.stop_button.hide()
        footer.addWidget(self.stop_button)
        outer.addLayout(footer)
        self.apply_theme()

    def apply_theme(self):
        manager = getattr(self.main_window, "theme_manager", None) or ThemeManager()
        self.colors = manager.get_theme_colors()
        c = self.colors
        warning_fill = manager._blend(c["surface"], c["warning"], 0.20)
        warning_text = manager.status_color("warning", warning_fill)
        self.setStyleSheet(manager.get_stylesheet() + f"""
            QFrame#MaintPanel, QFrame#MaintWarning {{
                background: {c['surface']}; border: 1px solid {c['border']}; border-radius: 14px;
            }}
            QFrame#MaintWarning[state="ready"], QFrame#MaintWarning[state="running"] {{
                background: {warning_fill}; border-color: {warning_text};
            }}
            QFrame#MaintWarning[state="ready"] QLabel, QFrame#MaintWarning[state="running"] QLabel {{
                color: {warning_text}; font-size: 15px; font-weight: 600;
            }}
            QCheckBox#MaintReduceMotion {{ spacing: 8px; }}
            QCheckBox#MaintReduceMotion::indicator, QTreeWidget#MaintSteps::indicator {{
                width: 16px; height: 16px; border: 1px solid {c["card_muted"]};
                border-radius: 4px; background: {c["surface"]};
            }}
            QCheckBox#MaintReduceMotion::indicator:checked, QTreeWidget#MaintSteps::indicator:checked {{
                border-color: {c["primary"]}; background: {c["primary"]};
            }}
            QCheckBox#MaintReduceMotion::indicator:checked:hover, QTreeWidget#MaintSteps::indicator:checked:hover {{
                border-color: {c["card_text"]};
            }}
            QFrame#MaintWarning[state="done"] QLabel {{ color: {c['good']}; }}
            QFrame#MaintPanel QLabel, QFrame#MaintWarning QLabel, QFrame#MaintPanel QCheckBox {{
                color: {c['card_text']};
            }}
            QLabel#MaintHeaderStatus {{
                color: {c['muted']}; font-size: 11px; font-weight: 600;
                border: 1px solid {c['border']}; border-radius: 10px; padding: 4px 10px;
            }}
            QLabel#MaintHeaderStatus[running="true"] {{
                color: {c['good']}; border-color: {c['good']};
            }}
            QLabel#MaintHeading {{
                font-family: "Space Grotesk", "Inter", "Segoe UI"; font-size: 24px; font-weight: 700;
            }}
            QLabel#MaintStepStatus[role="good"] {{ color: {c["good"]}; }}
            QLabel#MaintStepStatus[role="warning"] {{ color: {c["warning"]}; }}
            QLabel#MaintStepStatus[role="problem"] {{ color: {c["problem"]}; }}
            QLabel#MaintStepStatus[role="pending"] {{ color: {c["card_muted"]}; }}
            QLabel#MaintPercent {{ font-size: 38px; font-weight: 700; }}
            QLabel#MaintCurrent {{ font-size: 17px; font-weight: 600; }}
            QLabel#MaintCardTitle {{
                color: {c['card_muted']}; font-size: 11px; font-weight: 600; letter-spacing: 1.5px;
            }}
            QProgressBar#MaintOverall {{
                background: {c['border']}; border: none; border-radius: 4px;
            }}
            QProgressBar#MaintOverall::chunk {{
                background: {c['primary']}; border-radius: 4px;
            }}
            QFrame#MaintAdminNotice {{
                background: {warning_fill}; border: 1px solid {warning_text}; border-radius: 10px;
            }}
            QFrame#MaintAdminNotice QLabel {{ color: {warning_text}; font-weight: 600; }}
            QLabel#MaintFriendlyHeadline {{
                font-family: "Space Grotesk", "Inter", "Segoe UI"; font-size: 26px; font-weight: 700;
            }}
            QLabel#MaintFriendlyHeadline[tone="good"] {{ color: {c["good"]}; }}
            QLabel#MaintFriendlyHeadline[tone="warning"] {{ color: {c["warning"]}; }}
            QLabel#MaintFriendlyHeadline[tone="problem"] {{ color: {c["problem"]}; }}
            QLabel#MaintFriendlyBody {{ font-size: 15px; }}
            QPlainTextEdit#MaintLog {{
                background: {c['background']}; color: {c['text']};
                font-family: "Consolas", "Menlo", monospace; font-size: 13px;
                border: 1px solid {c['border']}; border-radius: 8px; padding: 8px;
            }}
        """)
        self._refresh_highlight()

    def _header(self):
        header = QWidget()
        layout = QHBoxLayout(header)
        layout.setContentsMargins(0, 0, 0, 0)
        self.mascot = GhostyMascot(96)
        layout.addWidget(self.mascot)
        titles = QVBoxLayout()
        breadcrumb = QLabel("GHOSTY TOOLS  /  MAINTENANCE")
        breadcrumb.setObjectName("SectionTitle")
        titles.addWidget(breadcrumb)
        self.hero_title = QLabel("Full system maintenance")
        self.hero_title.setObjectName("MaintHeading")
        titles.addWidget(self.hero_title)
        layout.addLayout(titles, 1)
        self.header_status = QLabel("Ready")
        self.header_status.setObjectName("MaintHeaderStatus")
        layout.addWidget(self.header_status)
        self.minimise_button = QPushButton("—")
        self.minimise_button.setAccessibleName("Minimise")
        self.minimise_button.clicked.connect(self.showMinimized)
        self.fullscreen_button = QPushButton("☐")
        self.fullscreen_button.setAccessibleName("Toggle full screen")
        self.fullscreen_button.clicked.connect(self.toggle_full_screen)
        self.close_button = QPushButton("✕")
        self.close_button.setAccessibleName("Close")
        self.close_button.clicked.connect(self.close)
        for button in (self.minimise_button, self.fullscreen_button, self.close_button):
            layout.addWidget(button)
        return header

    def _set_header_status(self, text, running=False):
        self.header_status.setText(text)
        self.header_status.setProperty("running", running)
        self.header_status.style().unpolish(self.header_status)
        self.header_status.style().polish(self.header_status)

    def _warning_banner(self):
        """Do-not-interrupt notice; its wording follows the maintenance state."""
        self.warning_banner = QFrame()
        self.warning_banner.setObjectName("MaintWarning")
        layout = QHBoxLayout(self.warning_banner)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(12)
        self.warning_icon = QLabel("⚠")
        self.warning_icon.setObjectName("MaintWarningIcon")
        layout.addWidget(self.warning_icon)
        self.warning_label = QLabel()
        self.warning_label.setObjectName("MaintWarningText")
        self.warning_label.setWordWrap(True)
        layout.addWidget(self.warning_label, 1)
        self._set_warning("ready")
        return self.warning_banner

    def _set_warning(self, state, restart=False):
        text = {"ready": WARNING_BEFORE, "running": WARNING_RUNNING,
                "done": WARNING_DONE_RESTART if restart else WARNING_DONE}[state]
        self.warning_label.setText(text)
        self.warning_banner.setToolTip(text + (" " + WARNING_RUNNING_WHY if state == "running" else ""))
        self.warning_icon.setText("✓" if state == "done" else "⚠")
        self.warning_banner.setProperty("state", state)
        self.warning_banner.style().unpolish(self.warning_banner)
        self.warning_banner.style().polish(self.warning_banner)

    def toggle_full_screen(self):
        if self.isFullScreen() or self.isMaximized():
            self.showNormal()
            self.fullscreen_button.setText("☐")
        else:
            self.showFullScreen()
            self.fullscreen_button.setText("❐")

    def show_full_screen(self):
        """Open (or bring back) the window full screen."""
        self.showFullScreen()
        self.raise_()
        self.activateWindow()

    def _plan_page(self):
        page = QFrame()
        page.setObjectName("MaintPanel")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 14, 18, 14)
        heading = QLabel("Review the maintenance plan")
        heading.setObjectName("MaintHeading")
        layout.addWidget(heading)
        intro = QLabel("Each step shows how it can be recovered. Optional steps are off by default because they are broad "
                       "or cannot be undone. Settings changes create a recovery snapshot first and are verified afterwards.")
        intro.setWordWrap(True)
        intro.setObjectName("MaintMiniText")
        layout.addWidget(intro)
        layout.addWidget(self._admin_notice())
        count = len(self.plan)
        optional = sum(step.optional for step in self.plan)
        noun = "step" if count == 1 else "steps"
        plan_summary = QLabel(f"{count} {noun} · {optional} optional")
        plan_summary.setObjectName("MaintCardTitle")
        layout.addWidget(plan_summary)
        self.plan_tree = QTreeWidget()
        self.plan_tree.setObjectName("MaintSteps")
        self.plan_tree.setHeaderLabels(["Step", "Recovery", "Phase"])
        self.plan_tree.setRootIsDecorated(False)
        self.plan_tree.setMinimumHeight(0)
        capability_labels = {READ_ONLY: "Read-only", MANUAL: "Manual recovery"}
        for step in self.plan:
            title = step.title + (" (optional)" if step.optional else "")
            capability = capability_labels.get(step.capability, step.capability)
            item = QTreeWidgetItem([title, capability, step.phase])
            item.setData(0, Qt.ItemDataRole.UserRole, step.id)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(0, Qt.CheckState.Checked if step.default_enabled else Qt.CheckState.Unchecked)
            if step.id == "recovery_health":
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
            if step.limitation:
                for column in range(3):
                    item.setToolTip(column, step.limitation)
            item.setToolTip(1, "\n".join(filter(None, (step.capability, step.limitation))))
            self.plan_tree.addTopLevelItem(item)
        header = self.plan_tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(1, 122)
        header.resizeSection(2, 96)
        self.plan_tree.setWordWrap(True)
        self.plan_tree.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.plan_tree.setItemDelegate(MaintenancePlanDelegate(self.plan_tree))
        header.sectionResized.connect(self.plan_tree.doItemsLayout)
        layout.addWidget(self.plan_tree, 1)
        row = QHBoxLayout()
        self.reduce_motion = QCheckBox("Reduce animations")
        self.reduce_motion.setObjectName("MaintReduceMotion")
        row.addWidget(self.reduce_motion)
        row.addStretch()
        cancel = QPushButton("Cancel")
        cancel.setObjectName("MaintSecondary")
        cancel.clicked.connect(self.close)
        self.start_button = QPushButton("Start Maintenance")
        self.start_button.setObjectName("PrimaryBtn")
        self.start_button.clicked.connect(self._start_clicked)
        row.addWidget(cancel)
        row.addWidget(self.start_button)
        layout.addLayout(row)
        return page

    def needs_admin(self) -> bool:
        return plan_requires_admin(self.plan) and not is_admin()

    def _admin_notice(self):
        self.admin_notice = QFrame()
        self.admin_notice.setObjectName("MaintAdminNotice")
        row = QHBoxLayout(self.admin_notice)
        row.setContentsMargins(14, 10, 14, 10)
        text = QLabel("🛡  " + ADMIN_NOTICE)
        text.setWordWrap(True)
        row.addWidget(text, 1)
        self.elevate_button = QPushButton("Restart as administrator")
        self.elevate_button.setObjectName("PrimaryBtn")
        self.elevate_button.clicked.connect(self._elevate)
        row.addWidget(self.elevate_button)
        self.admin_notice.setVisible(self.needs_admin())
        return self.admin_notice

    def _ask_to_elevate(self):
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Information)
        box.setWindowTitle("Administrator access needed")
        box.setText("Ghosty needs administrator access first")
        box.setInformativeText(ADMIN_PROMPT)
        restart = box.addButton("Restart as administrator", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Not now", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(restart)
        box.exec()
        if box.clickedButton() is restart:
            self._elevate()

    def _elevate(self):
        self.add_activity({"message": "Restarting Ghosty Tools as administrator for Full System Maintenance"})
        if elevate_privileges(extra_args=["--open-maintenance"]) is False:
            QMessageBox.information(self, "Still running without administrator access",
                                    "Windows didn't give permission, so Ghosty is still running normally. "
                                    "Click \"Restart as administrator\" and choose Yes when Windows asks.")

    def _progress_page(self):
        page = QFrame()
        page.setObjectName("MaintPanel")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 18, 18, 18)
        heading = QLabel("CURRENT STEP")
        heading.setObjectName("MaintCardTitle")
        layout.addWidget(heading)
        self.current_label = QLabel("Preparing maintenance…")
        self.current_label.setObjectName("MaintCurrent")
        self.current_label.setWordWrap(True)
        current_row = QHBoxLayout()
        current_row.addWidget(self.current_label, 1)
        self.percent_label = QLabel("0%")
        self.percent_label.setObjectName("MaintPercent")
        current_row.addWidget(self.percent_label)
        layout.addLayout(current_row)
        self.overall_bar = QProgressBar()
        self.overall_bar.setObjectName("MaintOverall")
        self.overall_bar.setRange(0, 100)
        self.overall_bar.setValue(0)
        self.overall_bar.setTextVisible(False)
        self.overall_bar.setFixedHeight(8)
        layout.addWidget(self.overall_bar)
        self.bar_animation = QPropertyAnimation(self.overall_bar, b"value", self)
        self.bar_animation.setDuration(350)
        self.bar_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.counts_label = QLabel()
        layout.addWidget(self.counts_label)
        steps_heading = QLabel("STEPS")
        steps_heading.setObjectName("MaintCardTitle")
        layout.addWidget(steps_heading)
        self.steps_tree = QScrollArea()
        self.steps_tree.setFrameShape(QFrame.Shape.NoFrame)
        self.steps_tree.setWidgetResizable(True)
        self.steps_tree.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        checklist = QWidget()
        self.checklist = QVBoxLayout(checklist)
        self.checklist.setContentsMargins(0, 8, 8, 0)
        self.checklist.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.recovery_label = RecoveryStatusLabel()
        self.recovery_label.setWordWrap(True)
        self.recovery_label.setText("Recovery status: checking…")
        self.checklist.addWidget(self.recovery_label)
        self.steps_tree.setWidget(checklist)
        layout.addWidget(self.steps_tree, 1)
        return page

    def _completion_page(self):
        page = QFrame()
        page.setObjectName("MaintPanel")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 16)
        self.done_heading = QLabel("Maintenance results")
        self.done_heading.setObjectName("MaintCardTitle")
        layout.addWidget(self.done_heading)
        self.friendly_headline = QLabel()
        self.friendly_headline.setObjectName("MaintFriendlyHeadline")
        self.friendly_headline.setWordWrap(True)
        layout.addWidget(self.friendly_headline)
        self.outcome_label = QLabel()
        self.outcome_label.setObjectName("MaintWizardLine")
        self.outcome_label.setWordWrap(True)
        layout.addWidget(self.outcome_label)
        # Plain-English results for everyone; the technical report is one click away.
        self.friendly_scroll = QScrollArea()
        self.friendly_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.friendly_scroll.setWidgetResizable(True)
        self.friendly_body = QLabel()
        self.friendly_body.setObjectName("MaintFriendlyBody")
        self.friendly_body.setWordWrap(True)
        self.friendly_body.setTextFormat(Qt.TextFormat.RichText)
        self.friendly_body.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.friendly_body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.friendly_scroll.setWidget(self.friendly_body)
        layout.addWidget(self.friendly_scroll, 1)
        self.summary_text = QPlainTextEdit()
        self.summary_text.setObjectName("MaintLog")
        self.summary_text.setReadOnly(True)
        self.summary_text.setMinimumHeight(0)  # scrolls inside the reference-sized card
        self.summary_text.hide()
        layout.addWidget(self.summary_text, 1)
        row = QHBoxLayout()
        self.details_button = QPushButton("Show technical details")
        self.details_button.setObjectName("MaintSecondary")
        self.details_button.setCheckable(True)
        self.details_button.toggled.connect(self._show_technical)
        row.addWidget(self.details_button)
        copy = QPushButton("Copy results")
        copy.setObjectName("MaintSecondary")
        copy.clicked.connect(lambda: QApplication.clipboard().setText(
            friendly_text(self.summary) if self.summary else ""))
        row.addWidget(copy)
        recovery = QPushButton("Open Recovery Centre")
        recovery.setObjectName("MaintSecondary")
        recovery.clicked.connect(self._open_recovery)
        row.addWidget(recovery)
        self.ask_ai_button = QPushButton("Ask AI for help")
        self.ask_ai_button.setObjectName("MaintSecondary")
        self.ask_ai_button.setToolTip("Open the AI Assistant with these results attached")
        self.ask_ai_button.clicked.connect(self._ask_ai)
        ai_enabled = getattr(self.main_window, "ai_buttons_enabled", None)
        self.ask_ai_button.setVisible(bool(ai_enabled and ai_enabled()))
        row.addWidget(self.ask_ai_button)
        row.addStretch()
        close = QPushButton("Close")
        close.setObjectName("PrimaryBtn")
        close.clicked.connect(self.close)
        row.addWidget(close)
        layout.addLayout(row)
        return page

    def _ask_ai(self):
        if not self.summary or not hasattr(self.main_window, "open_ai_assistant"):
            return
        from src.core.ai_assistant import maintenance_context
        self.main_window.open_ai_assistant("Maintenance results", maintenance_context(self.summary))

    def _log_panel(self):
        panel = self.log_panel = QFrame()
        panel.setObjectName("MaintPanel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(18, 18, 18, 18)
        top = QHBoxLayout()
        heading = QLabel("ACTIVITY LOG")
        heading.setObjectName("MaintCardTitle")
        top.addWidget(heading, 1)
        copy = QPushButton("Copy")
        copy.clicked.connect(lambda: QApplication.clipboard().setText(self.log.toPlainText()))
        top.addWidget(copy)
        save = QPushButton("Save")
        save.clicked.connect(self._save_log)
        top.addWidget(save)
        self.log_toggle = QPushButton("–")
        self.log_toggle.setAccessibleName("Collapse or expand activity log")
        self.log_toggle.clicked.connect(self._toggle_log)
        top.addWidget(self.log_toggle)
        layout.addLayout(top)
        self.log = QPlainTextEdit()
        self.log.setObjectName("MaintLog")
        self.log.setReadOnly(True)
        self.log.setPlaceholderText("The log will appear here once maintenance starts.")
        self.log.setMaximumBlockCount(4000)
        layout.addWidget(self.log, 1)
        return panel

    def _save_log(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save maintenance log", "maintenance.log",
                                              "Log files (*.log);;Text files (*.txt)")
        if path:
            try:
                Path(path).write_text(self.log.toPlainText(), encoding="utf-8")
            except OSError as error:
                QMessageBox.warning(self, "Save maintenance log", str(error))

    def _show_technical(self, shown):
        """Swap the plain-English results for the technical report and activity log."""
        self.friendly_scroll.setVisible(not shown)
        self.summary_text.setVisible(shown)
        self.log_panel.setVisible(shown)
        self.details_button.setText("Hide technical details" if shown else "Show technical details")

    def _render_friendly(self, summary):
        view = friendly_summary(summary)
        self.friendly_headline.setText(view["headline"])
        self.friendly_headline.setProperty("tone", view["tone"])
        self.friendly_headline.style().unpolish(self.friendly_headline)
        self.friendly_headline.style().polish(self.friendly_headline)
        sections = []
        for title, icon, rows in (("What Ghosty did", "✓", view["done"]), ("Good to know", "ℹ", view["notes"]),
                                  ("Didn't work", "✗", view["problems"]), ("What to do next", "→", view["next_steps"])):
            if rows:
                items = "".join(f"<tr><td style='padding:3px 10px 3px 0;' valign='top'>{icon}</td>"
                                f"<td style='padding:3px 0;'>{html.escape(item)}</td></tr>" for item in rows)
                sections.append(f"<p style='margin:14px 0 4px 0; font-weight:700;'>{html.escape(title)}</p>"
                                f"<table cellspacing='0'>{items}</table>")
        self.friendly_body.setText("".join(sections) or "<p>Nothing needed doing.</p>")
        return view

    def _toggle_log(self):
        visible = not self.log.isVisible()
        self.log.setVisible(visible)
        self.log_toggle.setText("–" if visible else "+")

    def selected_options(self) -> dict:
        options = {}
        for index in range(self.plan_tree.topLevelItemCount()):
            item = self.plan_tree.topLevelItem(index)
            options[item.data(0, Qt.ItemDataRole.UserRole)] = item.checkState(0) == Qt.CheckState.Checked
        options["recovery_health"] = True
        return options

    def _start_clicked(self):
        if self.needs_admin():
            self._ask_to_elevate()
            return
        self.start_requested.emit(self.selected_options())

    def _request_stop(self):
        if self.worker is not None and self.running:
            self.worker.request_cancel()
            self.stop_button.setEnabled(False)
            self.add_activity({"message": "Stop requested: the current step will finish safely, then the rest is skipped.",
                               "level": "warning"})

    def _open_recovery(self):
        controller = getattr(self.main_window, "recovery_controller", None)
        if controller is not None:
            controller.show()

    def attach(self, worker, steps):
        self.worker = worker
        self.running = True
        self.total = len(steps)
        self.completed = 0
        self.summary = None
        self.current_label.setText("Preparing maintenance…")
        self.stop_button.setEnabled(True)
        self.stop_button.show()
        while self.checklist.count() > 1:
            self.checklist.takeAt(1).widget().deleteLater()
        self.step_items.clear()
        for step in steps:
            label = QLabel()
            label.setObjectName("MaintStepStatus")
            label.setWordWrap(True)
            self.checklist.addWidget(label)
            self.step_items[step.id] = (label, step.title)
            self._set_step_status(step.id, "Pending", f"{step.capability}. {step.limitation}".strip())
        worker.step_started.connect(self.on_step_started)
        worker.step_finished.connect(self.on_step_finished)
        worker.progress_changed.connect(self.on_progress)
        worker.activity.connect(self.add_activity)
        worker.summary_ready.connect(self.on_summary)
        self.stack.setCurrentIndex(1)
        self._set_header_status("Running", running=True)
        self._set_warning("running")
        self._keep_awake(True)
        self.add_activity({"message": "Maintenance started", "level": "info"})
        self.on_progress(0, self.total)

    def add_activity(self, payload, current=False):
        """Append a timestamped line; ``current`` marks the line of the operation now running."""
        stamp = datetime.now().strftime("%H:%M:%S")
        # "▸" marks the running operation, as in the reference; it is removed when it finishes.
        self.log.appendPlainText(f"{'▸' if current else ' '} [{stamp}]  {payload.get('message', '')}")
        if current:
            self._clear_current_marker()
            self._current_block = self.log.document().lastBlock().blockNumber()
        self._refresh_highlight()
        self.log.verticalScrollBar().setValue(self.log.verticalScrollBar().maximum())

    def _clear_current_marker(self):
        if self._current_block is None:
            return
        block = self.log.document().findBlockByNumber(self._current_block)
        if block.isValid() and block.text().startswith("▸"):
            cursor = QTextCursor(block)
            cursor.deleteChar()

    def _refresh_highlight(self):
        """Highlight the active log line until the step finishes."""
        selections = []
        if self._current_block is not None:
            block = self.log.document().findBlockByNumber(self._current_block)
            if block.isValid():
                selection = QTextEdit.ExtraSelection()
                fmt = QTextCharFormat()
                fmt.setForeground(QColor(self.colors["text"]))
                fmt.setFontWeight(700)
                selection.format = fmt
                cursor = QTextCursor(block)
                cursor.select(QTextCursor.SelectionType.LineUnderCursor)
                selection.cursor = cursor
                selections.append(selection)
        self.log.setExtraSelections(selections)

    def _set_step_status(self, step_id, status, detail=""):
        item = self.step_items.get(step_id)
        if item:
            label, title = item
            label.setText(f"{STATUS_ICON.get(status, '?')}  {status} · {title}")
            label.setToolTip(detail)
            role = {"Succeeded": "good", "Warning": "warning", "Unverified": "warning",
                    "Failed": "problem", "Pending": "pending", "Skipped": "pending"}.get(status, "running")
            label.setProperty("role", role)
            label.style().unpolish(label)
            label.style().polish(label)
            if status == "Running":
                self.steps_tree.ensureWidgetVisible(label)

    def on_step_started(self, step):
        self.current_label.setText(step["title"])
        self.current_label.setToolTip(f"{step['title']} · {step['phase']}")
        self.add_activity({"message": f"{step['title']}..."}, current=True)
        self._set_step_status(step["id"], "Running")

    def on_step_finished(self, result):
        self._clear_current_marker()
        self._current_block = None
        self.add_activity({"message": f"{result.get('title', result['id'])}: {result['status']}"})
        self._set_step_status(result["id"], result["status"], result.get("detail", ""))
        if result.get("recovery"):
            rec = result["recovery"]
            self.add_activity({"message": f"Recovery: {rec.get('status')} {rec.get('transaction_id', '')}".strip()})
        if result["id"] == "recovery_health" and result.get("recovery"):
            self.recovery_label.setText(f"Recovery status: {result['recovery']['status']} — {result['detail']}")
        elif result.get("recovery"):
            self.recovery_label.setText(f"Recovery: {result['title']} — {result['recovery'].get('status')} "
                                        f"({result['recovery'].get('transaction_id', '')})")

    def on_progress(self, completed, total):
        self.completed, self.total = completed, total
        percent = int(round(completed * 100 / total)) if total else 0
        self.bar_animation.stop()
        if self.reduce_motion.isChecked() or not self.isVisible():
            self.overall_bar.setValue(percent)
        else:
            self.bar_animation.setStartValue(self.overall_bar.value())
            self.bar_animation.setEndValue(percent)
            self.bar_animation.start()
        self.percent_label.setText(f"{percent}%")
        self.counts_label.setText(f"{completed} of {total} steps")

    def on_summary(self, summary):
        self.summary = summary
        self.running = False
        self.stop_button.hide()
        self._clear_current_marker()
        self._current_block = None
        self._refresh_highlight()
        counts = summary.get("counts", {})
        outcome = summary.get("outcome", "Failed")
        self._set_header_status(f"Maintenance {outcome.lower()}")
        self._keep_awake(False)
        self._set_warning("done", restart=bool(summary.get("restart_recommended")))
        view = self._render_friendly(summary)
        self.outcome_label.setText(view["subline"])
        lines = [f"Overall result: {outcome}", "",
                 f"Completed and verified: {counts.get('Succeeded', 0)}",
                 f"Completed with warnings: {counts.get('Warning', 0)}",
                 f"Completed but unverified: {counts.get('Unverified', 0)}",
                 f"Failed: {counts.get('Failed', 0)}", f"Skipped: {counts.get('Skipped', 0)}",
                 f"Recovery protection: {summary.get('recovery_status', 'Unknown')}", ""]
        for label, wanted in (("FAILED OPERATIONS", {"Failed"}), ("WARNINGS / UNVERIFIED", {"Warning", "Unverified"}),
                              ("SKIPPED OPERATIONS", {"Skipped"}), ("COMPLETED OPERATIONS", {"Succeeded"})):
            rows = [r for r in summary.get("results", []) if r["status"] in wanted]
            if rows:
                lines.append(label)
                lines += [f"  {STATUS_ICON.get(r['status'], '?')} {r['title']}: {r['detail']}" for r in rows]
                lines.append("")
        if summary.get("recovery_actions"):
            lines.append("RECOVERY ACTIONS")
            for row in summary["recovery_actions"]:
                rec = row.get("recovery") or {}
                lines.append(f"  {row['title']}: {rec.get('status')} · transaction {rec.get('transaction_id', '')} · "
                             f"snapshot {rec.get('snapshot', 'n/a')}")
            lines.append("")
        lines.append("VERIFICATION RESULTS")
        for row in summary.get("results", []):
            verdict = {True: "verified", False: "verification failed", None: "not verified"}[row.get("verified")]
            lines.append(f"  {row['title']}: {verdict}")
        if summary.get("restart_recommended"):
            lines += ["", "Restart your computer to finish repairs that Windows applies at startup."]
        if summary.get("error"):
            lines += ["", "Error: " + summary["error"]]
        self.summary_text.setPlainText("\n".join(lines))
        self.add_activity({"message": f"Maintenance completion: {outcome}", "level": "info"})
        self.details_button.setChecked(False)
        self._show_technical(False)  # results get the full width; the log is behind "Show technical details"
        self.stack.setCurrentIndex(2)

    def closeEvent(self, event):  # noqa: N802 - Qt API
        if self.running:
            # Closing never terminates Windows operations mid-way; the window just hides.
            self.hide()
            self.main_window.log_signal.emit("Maintenance continues in the background. Reopen Full System Maintenance "
                                             "to view progress.", "info")
            event.ignore()
            return
        self._keep_awake(False)
        super().closeEvent(event)

    def keyPressEvent(self, event):  # noqa: N802 - Qt API
        # Escape would hide the dialog without warning; while a repair runs, ignore it.
        if event.key() == Qt.Key.Key_Escape and self.running:
            event.ignore()
            return
        super().keyPressEvent(event)

    def _keep_awake(self, enabled):
        """Ask Windows not to sleep while repairs run (SetThreadExecutionState).

        This only blocks idle sleep; it cannot stop someone pressing the power button,
        which is why the warning banner is shown as well.
        """
        if sys.platform != "win32" or enabled == self._awake_requested:
            return
        try:
            import ctypes
            es_continuous, es_system_required = 0x80000000, 0x00000001
            flags = es_continuous | es_system_required if enabled else es_continuous
            ctypes.windll.kernel32.SetThreadExecutionState(flags)
            self._awake_requested = enabled
        except Exception:  # noqa: BLE001 - best effort; the warning still applies
            pass
