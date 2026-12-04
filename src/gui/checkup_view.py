"""Dashboard "Check my PC" panel: one button, a plain-English list, one fix button per problem."""

from __future__ import annotations

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from src.core import checkup
from src.gui.security_view import URGENCY, dot, rgba


class CheckupWorker(QThread):
    progress = pyqtSignal(str)
    done = pyqtSignal(dict)

    def __init__(self, admin: bool, app_update: bool | None):
        super().__init__()
        self.admin, self.app_update = admin, app_update

    def run(self):
        self.done.emit(checkup.gather(self.admin, self.app_update, self.progress.emit))


class CheckupRow(QFrame):
    action_requested = pyqtSignal(str)

    def __init__(self, item: dict, parent=None):
        super().__init__(parent)
        colour = URGENCY[item["level"]][0]
        self.setObjectName("CheckupRow")
        self.setStyleSheet(f"QFrame#CheckupRow {{ border:1px solid {rgba(colour, 0.3)}; border-radius:10px; "
                           f"background:{rgba(colour, 0.07)}; }}")
        line = QHBoxLayout(self)
        line.setContentsMargins(12, 9, 10, 9)
        line.setSpacing(12)
        line.addWidget(dot(colour), 0, Qt.AlignmentFlag.AlignVCenter)
        copy = QVBoxLayout()
        copy.setSpacing(2)
        title = QLabel(item["title"])
        title.setStyleSheet("font-weight:600; background:transparent; border:none;")
        title.setWordWrap(True)
        copy.addWidget(title)
        if item.get("detail"):
            detail = QLabel(item["detail"])
            detail.setObjectName("MutedText")
            detail.setStyleSheet("background:transparent; border:none;")
            detail.setWordWrap(True)
            copy.addWidget(detail)
        line.addLayout(copy, 1)
        if item.get("action"):
            button = QPushButton(item["action_label"])
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda: self.action_requested.emit(item["action"]))
            line.addWidget(button, 0, Qt.AlignmentFlag.AlignVCenter)


class CheckupPanel(QWidget):
    """Lives in the Dashboard's first card. States: never run, running, results (fresh or from last time)."""

    run_requested = pyqtSignal()
    action_requested = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        top = QHBoxLayout()
        top.setSpacing(12)
        self.status_dot = dot(URGENCY["grey"][0], 12)
        top.addWidget(self.status_dot, 0, Qt.AlignmentFlag.AlignVCenter)
        self.headline = QLabel()
        self.headline.setStyleSheet("font-size:15px; font-weight:600;")
        self.headline.setWordWrap(True)
        top.addWidget(self.headline, 1)
        self.run_btn = QPushButton("Check my PC")
        self.run_btn.setObjectName("PrimaryBtn")
        self.run_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.run_btn.clicked.connect(self.run_requested)
        top.addWidget(self.run_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(top)
        self.subline = QLabel()
        self.subline.setObjectName("MutedText")
        self.subline.setWordWrap(True)
        layout.addWidget(self.subline)
        self.rows = QVBoxLayout()
        self.rows.setSpacing(8)
        layout.addLayout(self.rows)
        self.good_toggle = QPushButton()
        self.good_toggle.setObjectName("LinkButton")
        self.good_toggle.setFlat(True)
        self.good_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.good_toggle.setCheckable(True)
        self.good_toggle.toggled.connect(self._show_good)
        layout.addWidget(self.good_toggle, 0, Qt.AlignmentFlag.AlignLeft)
        self.good_rows = QWidget()
        good_layout = QVBoxLayout(self.good_rows)
        good_layout.setContentsMargins(0, 0, 0, 0)
        good_layout.setSpacing(6)
        self.good_layout = good_layout
        layout.addWidget(self.good_rows)
        self.extra_rows = QVBoxLayout()  # other dashboard notices (e.g. a maintenance run to review)
        self.extra_rows.setSpacing(8)
        layout.addLayout(self.extra_rows)
        self._good_count = 0
        self.show_never_run()

    # ── states ──
    def _set_level(self, level: str):
        self.status_dot.setStyleSheet(f"background:{URGENCY[level][0]}; border-radius:6px;")

    @staticmethod
    def _clear(layout):
        while layout.count():
            widget = layout.takeAt(0).widget()
            if widget:
                widget.hide()
                widget.setParent(None)

    def show_never_run(self):
        self._clear(self.rows)
        self._clear(self.good_layout)
        self._set_level("grey")
        self.headline.setText("Not sure where to start? Let Ghosty check your PC.")
        self.subline.setText("Checks security, free space, junk files, updates, drive health and memory in about "
                             "15 seconds. Nothing is changed. You choose what to fix.")
        self.good_toggle.hide()
        self.good_rows.hide()

    def show_running(self, text: str = "Starting…"):
        self.run_btn.setEnabled(False)
        self.run_btn.setText("Checking…")
        self._set_level("grey")
        self.headline.setText("Checking your PC…")
        self.subline.setText(text)

    def show_results(self, items: list[dict], when_text: str):
        self.run_btn.setEnabled(True)
        self.run_btn.setText("Check again")
        level, sentence = checkup.headline(items)
        self._set_level(level)
        self.headline.setText(sentence)
        self.subline.setText(f"Last check-up {when_text}. Nothing was changed.")
        self._clear(self.rows)
        self._clear(self.good_layout)
        problems = [item for item in items if item["level"] in ("red", "amber", "grey")]
        good = [item for item in items if item["level"] == "green"]
        for item in problems:
            row = CheckupRow(item)
            row.action_requested.connect(self.action_requested)
            self.rows.addWidget(row)
        for item in good:
            label = QLabel(f"✓  {item['title']}" + (f" — {item['detail']}" if item.get("detail") else ""))
            label.setStyleSheet(f"color:{URGENCY['green'][0]};")
            label.setWordWrap(True)
            self.good_layout.addWidget(label)
        self._good_count = len(good)
        self.good_toggle.setVisible(bool(good))
        self.good_toggle.setChecked(not problems)
        self._show_good(self.good_toggle.isChecked())

    def _show_good(self, shown: bool):
        noun = "thing looks" if self._good_count == 1 else "things look"
        self.good_toggle.setText(f"{'▾' if shown else '▸'} {self._good_count} {noun} good")
        self.good_rows.setVisible(shown)
