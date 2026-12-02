"""Full System Maintenance window.

Professional GhostyWare styling; the Ghosty Wizard personality lives in the
text.  The window only displays what ``MaintenanceWorker`` reports: progress is
the number of finished steps, the running step shows an indeterminate bar, and
the completion screen is built from verified step results.  The lore panel runs
on its own timers and animations, independently of maintenance execution.
"""

from __future__ import annotations

from datetime import datetime
import itertools

from PyQt6.QtCore import QEasingCurve, QPropertyAnimation, QTimer, Qt, pyqtSignal
from PyQt6.QtWidgets import (QCheckBox, QDialog, QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel,
                             QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QStackedWidget, QTreeWidget,
                             QTreeWidgetItem, QVBoxLayout, QWidget)

PURPLE = "#C586F0"
CYAN = "#00C8FF"

LORE = [
    ("ENTRY 001 — THE STORY BEHIND GHOSTYWARE", "A project built differently.",
     "GhostyWare was created with one simple idea: useful system tools shouldn't have to come with unnecessary costs, "
     "subscriptions or complicated software.\n\nBuilt independently by Ghostshadow, GhostyWare aims to give people more "
     "control over their computers, their privacy and their system maintenance.\n\nPRIVATE. SECURE. GHOSTWARE."),
    ("ENTRY 002 — WHY GHOSTYWARE EXISTS", "Technology should work for you.",
     "Technology should empower people, not make their lives more complicated.\n\nGhostyWare is built around making "
     "useful tools accessible to everyone, without unnecessary barriers or complications."),
    ("ENTRY 003 — BUILT INDEPENDENTLY", "One project. Countless possibilities.",
     "Behind every tool is a project built through experimentation, learning, persistence and a determination to create "
     "something worthwhile.\n\nGhostyWare continues to grow through development, feedback and new ideas."),
    ("ENTRY 004 — PRIVACY MATTERS", "Your computer. Your control.",
     "Your computer belongs to you.\n\nGhostyWare believes users should have more control over their systems and "
     "understand the tools they choose to run.\n\nPrivacy and security should always be important parts of software "
     "development."),
    ("ENTRY 005 — THE JOURNEY CONTINUES", "Building something that lasts.",
     "GhostyWare isn't just about what exists today.\n\nIt's about continuously improving, building better tools and "
     "creating something that lasts."),
]

# Operation-specific rotating lines, keyed by step category.
WIZARD_LINES = {
    "recovery": ["The wizard is inspecting your system runes...", "Checking that the recovery wards are intact..."],
    "repair": ["Consulting the ancient scrolls of system integrity...", "Mending the enchanted component store...",
               "Re-binding the old runes to their stones..."],
    "cleanup": ["The dust bunnies are being banished!", "Tidying up the wizard's workshop...",
                "Sweeping the cobwebs from the temporary dungeons..."],
    "registry": ["Pruning ghost entries from the registry tree...", "Reading the registry's dusty pages..."],
    "services": ["Waking the sleeping guardians...", "Making sure every guardian is at its post..."],
    "network": ["Checking the magical network pathways...", "Listening to the whispers of the network adapters..."],
    "disk": ["Examining the storage crystals for cracks...", "Sharpening the solid-state runestones..."],
    "performance": ["Waving the wand of system optimisation...", "Recording every setting before the spell is cast..."],
    "verification": ["Double-checking the protective wards...", "Reading the final omens..."],
    "check": ["Peering into the crystal ball...", "Taking careful notes in the spellbook..."],
    "update": ["Gathering news from the package realms...", "Upgrading the wizard's toolkit..."],
}
STATUS_ICON = {"Succeeded": "✓", "Warning": "!", "Failed": "✗", "Skipped": "–", "Unverified": "?", "Running": "●",
               "Pending": "○"}

STYLE = f"""
QDialog#MaintenanceWindow {{ background-color: #0b0b10; }}
QWidget#MaintBody, QStackedWidget#MaintStack, QScrollArea#MaintScroll > QWidget > QWidget {{ background: transparent; }}
QLabel {{ color: #e6e6eb; }}
QLabel#MaintBrand {{ color: {PURPLE}; font-size: 15px; font-weight: 700; letter-spacing: 3px; }}
QLabel#MaintByline {{ color: #9a9aa6; font-size: 11px; }}
QLabel#MaintSection {{ color: {CYAN}; font-size: 13px; font-weight: 700; letter-spacing: 2px; }}
QLabel#MaintSubtle {{ color: #9a9aa6; font-size: 12px; }}
QLabel#MaintHeading {{ color: #ffffff; font-size: 22px; font-weight: 700; }}
QLabel#MaintWizardLine {{ color: {PURPLE}; font-size: 14px; font-style: italic; }}
QLabel#MaintCurrent {{ color: #ffffff; font-size: 13px; }}
QLabel#MaintPercent {{ color: {CYAN}; font-size: 20px; font-weight: 700; }}
QLabel#MaintLoreTag {{ color: {CYAN}; font-size: 10px; letter-spacing: 2px; }}
QLabel#MaintLoreTitle {{ color: {PURPLE}; font-size: 15px; font-weight: 700; }}
QLabel#MaintLoreBody {{ color: #c8c8d0; font-size: 12px; }}
QFrame#MaintPanel {{ background-color: #13131a; border: 1px solid #2a2140; border-radius: 10px; }}
QFrame#MaintHeader {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #16101f, stop:1 #0d1820);
                      border-bottom: 1px solid #2a2140; }}
QProgressBar#MaintOverall {{ background-color: #1b1b24; border: 1px solid #2a2140; border-radius: 6px; height: 12px;
                             text-align: center; color: transparent; }}
QProgressBar#MaintOverall::chunk {{ border-radius: 5px; background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                                    stop:0 {PURPLE}, stop:1 {CYAN}); }}
QProgressBar#MaintStep {{ background-color: #1b1b24; border: none; border-radius: 2px; max-height: 4px; }}
QProgressBar#MaintStep::chunk {{ background-color: {CYAN}; }}
QPlainTextEdit#MaintLog, QTreeWidget#MaintSteps {{ background-color: #0f0f15; color: #c8c8d0; border: 1px solid #22222c;
                                                  border-radius: 6px; font-family: Consolas, 'Cascadia Mono', monospace;
                                                  font-size: 11px; }}
QPushButton#MaintPrimary {{ background-color: {PURPLE}; color: #0b0b10; border: none; border-radius: 6px;
                            padding: 8px 18px; font-weight: 700; }}
QPushButton#MaintPrimary:disabled {{ background-color: #4a3b5a; color: #888; }}
QPushButton#MaintSecondary, QPushButton#MaintLoreNav {{ background: transparent; color: #c8c8d0;
                            border: 1px solid #2a2140; border-radius: 6px; padding: 6px 14px; }}
QPushButton#MaintSecondary:hover, QPushButton#MaintLoreNav:hover {{ border-color: {CYAN}; color: #ffffff; }}
QCheckBox {{ color: #c8c8d0; }}
QTreeWidget#MaintSteps::indicator {{ width: 12px; height: 12px; border: 1px solid #5a4a75; border-radius: 3px;
                                     background: #0f0f15; }}
QTreeWidget#MaintSteps::indicator:checked {{ background: {PURPLE}; border-color: {PURPLE}; }}
QTreeWidget#MaintSteps::indicator:disabled {{ background: #4a3b5a; border-color: #4a3b5a; }}
QScrollArea#MaintScroll, QScrollArea#MaintScroll > QWidget {{ background-color: #0b0b10; border: none; }}
QHeaderView::section {{ background-color: #16161f; color: #9a9aa6; border: none; border-bottom: 1px solid #2a2140;
                        padding: 4px 6px; }}
QScrollBar:vertical {{ background: #0f0f15; width: 10px; margin: 0; }}
QScrollBar::handle:vertical {{ background: #2a2140; border-radius: 4px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: {PURPLE}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar:horizontal {{ background: #0f0f15; height: 10px; }}
QScrollBar::handle:horizontal {{ background: #2a2140; border-radius: 4px; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
"""


class LorePanel(QFrame):
    """Rotating GhostyWare lore with fade-out → pause → fade-in transitions.

    Runs entirely on its own QTimers/animations, so slow or failed maintenance
    never freezes it, and manual navigation never touches the maintenance worker.
    """

    FADE_MS, PAUSE_MS, READ_MS = 1000, 300, 10000

    def __init__(self, parent=None, reduced_motion=False):
        super().__init__(parent)
        self.setObjectName("MaintPanel")
        self.index = 0
        self.reduced_motion = reduced_motion
        self._pending = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 12, 18, 12)
        top = QHBoxLayout()
        section = QLabel("GHOSTYWARE LORE")
        section.setObjectName("MaintSection")
        top.addWidget(section)
        top.addStretch()
        self.prev_button = QPushButton("‹")
        self.next_button = QPushButton("›")
        for button, step in ((self.prev_button, -1), (self.next_button, 1)):
            button.setObjectName("MaintLoreNav")
            button.setFixedWidth(34)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _=False, s=step: self.navigate(s))
            top.addWidget(button)
        layout.addLayout(top)
        self.content = QWidget()
        content = QVBoxLayout(self.content)
        content.setContentsMargins(0, 0, 0, 0)
        self.tag = QLabel()
        self.tag.setObjectName("MaintLoreTag")
        self.title = QLabel()
        self.title.setObjectName("MaintLoreTitle")
        self.body = QLabel()
        self.body.setObjectName("MaintLoreBody")
        self.body.setWordWrap(True)
        self.body.setMinimumHeight(70)
        for widget in (self.tag, self.title, self.body):
            content.addWidget(widget)
        layout.addWidget(self.content)
        # Title and body share one opacity effect so they transition together.
        self.effect = QGraphicsOpacityEffect(self.content)
        self.effect.setOpacity(1.0)
        self.content.setGraphicsEffect(self.effect)
        self.animation = QPropertyAnimation(self.effect, b"opacity", self)
        self.animation.setEasingCurve(QEasingCurve.Type.InOutQuad)
        self.animation.finished.connect(self._animation_finished)
        self.rotate_timer = QTimer(self)
        self.rotate_timer.setSingleShot(True)
        self.rotate_timer.timeout.connect(lambda: self.navigate(1, automatic=True))
        self.pause_timer = QTimer(self)
        self.pause_timer.setSingleShot(True)
        self.pause_timer.timeout.connect(self._fade_in)
        self._show(0)

    def _show(self, index):
        self.index = index % len(LORE)
        tag, title, body = LORE[self.index]
        self.tag.setText(tag)
        self.title.setText(title)
        self.body.setText(body)

    def start(self):
        self.rotate_timer.start(self.READ_MS)

    def stop(self):
        for timer in (self.rotate_timer, self.pause_timer):
            timer.stop()
        self.animation.stop()
        self.effect.setOpacity(1.0)

    def set_reduced_motion(self, reduced):
        self.reduced_motion = bool(reduced)

    def navigate(self, step, automatic=False):
        target = (self.index + step) % len(LORE)
        self.rotate_timer.stop()
        if self.reduced_motion:
            self._show(target)
            self.rotate_timer.start(self.READ_MS)
            return
        self.pause_timer.stop()
        self.animation.stop()
        self._pending = target
        self._phase = "out"
        self.animation.setDuration(self.FADE_MS if automatic else self.FADE_MS // 3)
        self.animation.setStartValue(self.effect.opacity())
        self.animation.setEndValue(0.0)
        self.animation.start()

    def _animation_finished(self):
        if getattr(self, "_phase", "") == "out":
            self._show(self._pending)
            self._phase = "pause"
            self.pause_timer.start(self.PAUSE_MS)
        elif getattr(self, "_phase", "") == "in":
            self._phase = ""
            self.rotate_timer.start(self.READ_MS)

    def _fade_in(self):
        self._phase = "in"
        self.animation.setDuration(self.FADE_MS)
        self.animation.setStartValue(0.0)
        self.animation.setEndValue(1.0)
        self.animation.start()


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
        self.completed = 0
        self.total = 0
        self.current_category = "check"
        self.setObjectName("MaintenanceWindow")
        self.setWindowTitle("Ghosty Tools — System Maintenance")
        self.setStyleSheet(STYLE)
        self.resize(900, 820)
        self.setMinimumSize(640, 560)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._header())
        scroll = QScrollArea()
        scroll.setObjectName("MaintScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        body.setObjectName("MaintBody")
        self.body_layout = QVBoxLayout(body)
        self.body_layout.setContentsMargins(22, 16, 22, 16)
        self.body_layout.setSpacing(14)
        self.stack = QStackedWidget()
        self.stack.setObjectName("MaintStack")
        self.stack.addWidget(self._plan_page())
        self.stack.addWidget(self._progress_page())
        self.stack.addWidget(self._completion_page())
        self.body_layout.addWidget(self.stack, 1)
        self.body_layout.addWidget(self._log_panel())
        self.lore = LorePanel(self, reduced_motion)
        self.body_layout.addWidget(self.lore)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)
        self.wizard_timer = QTimer(self)
        self.wizard_timer.timeout.connect(self._rotate_wizard_line)
        self._wizard_cycle = itertools.cycle([""])
        self.lore.start()

    # ── layout ───────────────────────────────────────────────────────────
    def _header(self):
        header = QFrame()
        header.setObjectName("MaintHeader")
        layout = QHBoxLayout(header)
        layout.setContentsMargins(22, 14, 22, 14)
        brand = QVBoxLayout()
        name = QLabel("GHOSTY TOOLS")
        name.setObjectName("MaintBrand")
        by = QLabel("by Ghostshadow")
        by.setObjectName("MaintByline")
        brand.addWidget(name)
        brand.addWidget(by)
        layout.addLayout(brand)
        layout.addStretch()
        title = QVBoxLayout()
        section = QLabel("SYSTEM MAINTENANCE")
        section.setObjectName("MaintSection")
        section.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.header_status = QLabel("Optimising your system...")
        self.header_status.setObjectName("MaintSubtle")
        self.header_status.setAlignment(Qt.AlignmentFlag.AlignRight)
        title.addWidget(section)
        title.addWidget(self.header_status)
        layout.addLayout(title)
        return header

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
        intro.setObjectName("MaintSubtle")
        layout.addWidget(intro)
        self.plan_tree = QTreeWidget()
        self.plan_tree.setObjectName("MaintSteps")
        self.plan_tree.setHeaderLabels(["Step", "Recovery", "Phase"])
        self.plan_tree.setRootIsDecorated(False)
        self.plan_tree.setMinimumHeight(260)
        for step in self.plan:
            item = QTreeWidgetItem([step.title + (" (optional)" if step.optional else ""), step.capability, step.phase])
            item.setData(0, Qt.ItemDataRole.UserRole, step.id)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(0, Qt.CheckState.Checked if step.default_enabled else Qt.CheckState.Unchecked)
            if step.id == "recovery_health":
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
            if step.limitation:
                for column in range(3):
                    item.setToolTip(column, step.limitation)
            self.plan_tree.addTopLevelItem(item)
        for column in range(3):
            self.plan_tree.resizeColumnToContents(column)
        layout.addWidget(self.plan_tree, 1)
        row = QHBoxLayout()
        self.reduce_motion = QCheckBox("Reduce animations")
        self.reduce_motion.toggled.connect(lambda value: self.lore.set_reduced_motion(value))
        row.addWidget(self.reduce_motion)
        row.addStretch()
        cancel = QPushButton("Cancel")
        cancel.setObjectName("MaintSecondary")
        cancel.clicked.connect(self.close)
        self.start_button = QPushButton("Start Maintenance")
        self.start_button.setObjectName("MaintPrimary")
        self.start_button.clicked.connect(self._start_clicked)
        row.addWidget(cancel)
        row.addWidget(self.start_button)
        layout.addLayout(row)
        return page

    def _progress_page(self):
        page = QFrame()
        page.setObjectName("MaintPanel")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(8)
        heading = QLabel("The Ghosty Wizard is at work!")
        heading.setObjectName("MaintHeading")
        layout.addWidget(heading)
        self.wizard_line = QLabel("Preparing the spellbook...")
        self.wizard_line.setObjectName("MaintWizardLine")
        self.wizard_line.setWordWrap(True)
        layout.addWidget(self.wizard_line)
        row = QHBoxLayout()
        self.current_label = QLabel("Current operation: —")
        self.current_label.setObjectName("MaintCurrent")
        self.current_label.setWordWrap(True)
        row.addWidget(self.current_label, 1)
        self.percent_label = QLabel("0%")
        self.percent_label.setObjectName("MaintPercent")
        row.addWidget(self.percent_label)
        layout.addLayout(row)
        self.overall_bar = QProgressBar()
        self.overall_bar.setObjectName("MaintOverall")
        self.overall_bar.setRange(0, 100)
        self.overall_bar.setValue(0)
        self.overall_bar.setTextVisible(False)
        layout.addWidget(self.overall_bar)
        self.step_bar = QProgressBar()
        self.step_bar.setObjectName("MaintStep")
        self.step_bar.setTextVisible(False)
        self.step_bar.setRange(0, 1)
        layout.addWidget(self.step_bar)
        self.counts_label = QLabel("Completed 0 · Running 0 · Pending 0")
        self.counts_label.setObjectName("MaintSubtle")
        layout.addWidget(self.counts_label)
        self.recovery_label = QLabel("Recovery status: checking…")
        self.recovery_label.setObjectName("MaintSubtle")
        self.recovery_label.setWordWrap(True)
        layout.addWidget(self.recovery_label)
        self.steps_tree = QTreeWidget()
        self.steps_tree.setObjectName("MaintSteps")
        self.steps_tree.setHeaderLabels(["", "Operation", "Result"])
        self.steps_tree.setRootIsDecorated(False)
        self.steps_tree.setMinimumHeight(180)
        layout.addWidget(self.steps_tree, 1)
        actions = QHBoxLayout()
        actions.addStretch()
        self.stop_button = QPushButton("Stop after current step")
        self.stop_button.setObjectName("MaintSecondary")
        self.stop_button.clicked.connect(self._request_stop)
        actions.addWidget(self.stop_button)
        layout.addLayout(actions)
        return page

    def _completion_page(self):
        page = QFrame()
        page.setObjectName("MaintPanel")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 16)
        self.done_heading = QLabel("THE WIZARD HAS FINISHED HIS WORK!")
        self.done_heading.setObjectName("MaintHeading")
        layout.addWidget(self.done_heading)
        self.outcome_label = QLabel()
        self.outcome_label.setObjectName("MaintWizardLine")
        self.outcome_label.setWordWrap(True)
        layout.addWidget(self.outcome_label)
        self.summary_text = QPlainTextEdit()
        self.summary_text.setObjectName("MaintLog")
        self.summary_text.setReadOnly(True)
        self.summary_text.setMinimumHeight(240)
        layout.addWidget(self.summary_text, 1)
        row = QHBoxLayout()
        recovery = QPushButton("Open Recovery Centre")
        recovery.setObjectName("MaintSecondary")
        recovery.clicked.connect(self._open_recovery)
        row.addWidget(recovery)
        row.addStretch()
        close = QPushButton("Close")
        close.setObjectName("MaintPrimary")
        close.clicked.connect(self.close)
        row.addWidget(close)
        layout.addLayout(row)
        return page

    def _log_panel(self):
        panel = QFrame()
        panel.setObjectName("MaintPanel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(18, 10, 18, 10)
        top = QHBoxLayout()
        label = QLabel("MAINTENANCE ACTIVITY")
        label.setObjectName("MaintSection")
        top.addWidget(label)
        top.addStretch()
        self.log_toggle = QPushButton("Collapse")
        self.log_toggle.setObjectName("MaintSecondary")
        self.log_toggle.clicked.connect(self._toggle_log)
        top.addWidget(self.log_toggle)
        layout.addLayout(top)
        self.log = QPlainTextEdit()
        self.log.setObjectName("MaintLog")
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(4000)
        self.log.setMinimumHeight(130)
        layout.addWidget(self.log)
        return panel

    # ── interactions ─────────────────────────────────────────────────────
    def _toggle_log(self):
        visible = not self.log.isVisible()
        self.log.setVisible(visible)
        self.log_toggle.setText("Collapse" if visible else "Expand")

    def selected_options(self) -> dict:
        options = {}
        for index in range(self.plan_tree.topLevelItemCount()):
            item = self.plan_tree.topLevelItem(index)
            options[item.data(0, Qt.ItemDataRole.UserRole)] = item.checkState(0) == Qt.CheckState.Checked
        options["recovery_health"] = True
        return options

    def _start_clicked(self):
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

    # ── worker binding (slots run on the GUI thread) ─────────────────────
    def attach(self, worker, steps):
        self.worker = worker
        self.running = True
        self.total = len(steps)
        self.completed = 0
        self.steps_tree.clear()
        self.step_items = {}
        for step in steps:
            item = QTreeWidgetItem([STATUS_ICON["Pending"], step.title, "Pending"])
            item.setToolTip(1, f"{step.capability}. {step.limitation}".strip())
            self.steps_tree.addTopLevelItem(item)
            self.step_items[step.id] = item
        self.steps_tree.resizeColumnToContents(0)
        self.steps_tree.setColumnWidth(1, 380)
        worker.step_started.connect(self.on_step_started)
        worker.step_finished.connect(self.on_step_finished)
        worker.progress_changed.connect(self.on_progress)
        worker.activity.connect(self.add_activity)
        worker.summary_ready.connect(self.on_summary)
        self.stack.setCurrentIndex(1)
        self.header_status.setText("Optimising your system...")
        self.add_activity({"message": "Maintenance started", "level": "info"})
        self._update_counts(running=0)

    def add_activity(self, payload):
        stamp = datetime.now().strftime("%H:%M:%S")
        self.log.appendPlainText(f"[{stamp}] {payload.get('message', '')}")

    def on_step_started(self, step):
        self.current_category = step.get("category", "check")
        self.current_label.setText(f"Current operation: {step['title']}  ·  {step['phase']}")
        self.wizard_line.setText(step.get("message") or "The wizard is at work...")
        lines = [line for line in WIZARD_LINES.get(self.current_category, []) if line != step.get("message")]
        self._wizard_cycle = itertools.cycle(lines or [step.get("message", "")])
        self.wizard_timer.start(7000)
        # The step cannot report its own progress: indeterminate animation until it finishes.
        self.step_bar.setRange(0, 0)
        item = self.step_items.get(step["id"])
        if item is not None:
            item.setText(0, STATUS_ICON["Running"])
            item.setText(2, "Running…")
            self.steps_tree.scrollToItem(item)
        self._update_counts(running=1)

    def _rotate_wizard_line(self):
        line = next(self._wizard_cycle, "")
        if line:
            self.wizard_line.setText(line)

    def on_step_finished(self, result):
        self.step_bar.setRange(0, 1)
        self.step_bar.setValue(1)
        item = self.step_items.get(result["id"])
        if item is not None:
            item.setText(0, STATUS_ICON.get(result["status"], "?"))
            item.setText(2, result["status"])
            item.setToolTip(2, result.get("detail", ""))
        if result["id"] == "recovery_health" and result.get("recovery"):
            self.recovery_label.setText(f"Recovery status: {result['recovery']['status']} — {result['detail']}")
        elif result.get("recovery"):
            self.recovery_label.setText(f"Recovery: {result['title']} — {result['recovery'].get('status')} "
                                        f"({result['recovery'].get('transaction_id', '')})")

    def on_progress(self, completed, total):
        self.completed, self.total = completed, total
        percent = int(round(completed * 100 / total)) if total else 0
        self.overall_bar.setValue(percent)
        self.percent_label.setText(f"{percent}%")
        self._update_counts(running=0 if completed >= total else None)

    def _update_counts(self, running=None):
        running_count = running if running is not None else (1 if self.running and self.completed < self.total else 0)
        pending = max(0, self.total - self.completed - running_count)
        self.counts_label.setText(f"Completed {self.completed} of {self.total} · Running {running_count} · Pending {pending}")

    def on_summary(self, summary):
        self.summary = summary
        self.running = False
        self.wizard_timer.stop()
        self.step_bar.setRange(0, 1)
        counts = summary.get("counts", {})
        outcome = summary.get("outcome", "Failed")
        self.header_status.setText(f"Maintenance {outcome.lower()}")
        self.outcome_label.setText({
            "Successfully completed": "Successfully completed. Every step finished and was verified.",
            "Completed with warnings": "Completed with warnings. Some steps could not be verified or need your attention.",
            "Partially completed": "Partially completed. Some steps failed; details are below.",
            "Failed": "Maintenance failed. No step completed successfully."}.get(outcome, outcome))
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
        self.stack.setCurrentIndex(2)

    def closeEvent(self, event):  # noqa: N802 - Qt API
        if self.running:
            # Closing never terminates Windows operations mid-way; the window just hides.
            self.hide()
            self.main_window.log_signal.emit("Maintenance continues in the background. Reopen Full System Maintenance "
                                             "to view progress.", "info")
            event.ignore()
            return
        self.lore.stop()
        self.wizard_timer.stop()
        super().closeEvent(event)
