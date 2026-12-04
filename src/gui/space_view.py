"""Cleanup page panel: "What's using my space?" results with safe actions."""

from __future__ import annotations

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout, QWidget

from src.core import space_finder
from src.core.checkup import human_size

KIND_LABEL = {"recycle": "Recycle Bin", "downloads": "Folder", "hibernation": "Windows", "pagefile": "Windows",
              "windows_old": "Windows", "game": "Game", "file": "File", "folder": "Folder"}


class SpaceWorker(QThread):
    progress = pyqtSignal(str)
    done = pyqtSignal(list)

    def __init__(self, drive: str | None = None):
        super().__init__()
        self.drive, self._stop = drive, False

    def stop(self):
        self._stop = True

    def run(self):
        try:
            items = space_finder.scan(self.drive, self.progress.emit, lambda: self._stop)
        except Exception as error:  # never leave the page stuck on "Looking…"
            self.progress.emit(f"Couldn't finish: {error}")
            items = []
        self.done.emit(items)


class SpaceRow(QFrame):
    changed = pyqtSignal()

    def __init__(self, item: dict, parent=None):
        super().__init__(parent)
        self.item = item
        self.setObjectName("AttentionRow")
        line = QHBoxLayout(self)
        line.setContentsMargins(12, 9, 10, 9)
        line.setSpacing(14)
        size = QLabel(("≥ " if item["partial"] else "") + human_size(item["size"]))
        size.setMinimumWidth(86)
        size.setStyleSheet("font-size:15px; font-weight:700;")
        line.addWidget(size)
        copy = QVBoxLayout()
        copy.setSpacing(2)
        title = QLabel(f"{item['name']}  ·  {KIND_LABEL.get(item['kind'], '')}")
        title.setStyleSheet("font-weight:600;")
        title.setWordWrap(True)
        copy.addWidget(title)
        if item.get("note"):
            note = QLabel(item["note"])
            note.setObjectName("MutedText")
            note.setWordWrap(True)
            note.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            copy.addWidget(note)
        line.addLayout(copy, 1)
        actions = item.get("actions", [])
        if "open" in actions:
            button = QPushButton("Show in folder")
            button.clicked.connect(lambda: space_finder.show_in_folder(item["path"]))
            line.addWidget(button)
        if "recycle_file" in actions:
            button = QPushButton("Send to Recycle Bin")
            button.setObjectName("DangerBtn")
            button.clicked.connect(self._recycle)
            line.addWidget(button)
        if "empty_recycle" in actions:
            button = QPushButton("Empty Recycle Bin")
            button.clicked.connect(self._empty)
            line.addWidget(button)

    def _recycle(self):
        name, size = self.item["name"], human_size(self.item["size"])
        answer = QMessageBox.question(self, "Send to Recycle Bin",
                                      f"Move \"{name}\" ({size}) to the Recycle Bin?\n\nYou can restore it from "
                                      "the Recycle Bin. The space is freed once you empty the bin.")
        if answer != QMessageBox.StandardButton.Yes:
            return
        if space_finder.send_to_recycle_bin(self.item["path"]):
            self._done(f"Moved to the Recycle Bin. Empty the bin to free {size}.")
        else:
            QMessageBox.warning(self, "Send to Recycle Bin", "Windows couldn't move that file. It may be open "
                                                             "in another app.")

    def _empty(self):
        hwnd = int(self.window().winId()) if self.window() else None
        if space_finder.empty_recycle_bin(None, hwnd):
            self._done("Recycle Bin emptied.")

    def _done(self, text: str):
        for child in self.findChildren(QPushButton):
            child.setEnabled(False)
        done = QLabel("✓ " + text)
        done.setStyleSheet("color:#3ecf6e;")
        done.setWordWrap(True)
        self.layout().itemAt(1).layout().addWidget(done)
        self.changed.emit()


class SpacePanel(QWidget):
    """Button, progress line and results. ``start()`` is wired to the page's button."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.worker: SpaceWorker | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        top = QHBoxLayout()
        self.status = QLabel("Finds the biggest things on your main drive: games, downloads, old Windows files "
                             "and large files. Nothing is changed until you choose to.")
        self.status.setObjectName("MutedText")
        self.status.setWordWrap(True)
        top.addWidget(self.status, 1)
        self.button = QPushButton("Find what's using space")
        self.button.setObjectName("PrimaryBtn")
        self.button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.button.clicked.connect(self.start)
        top.addWidget(self.button, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(top)
        self.rows = QVBoxLayout()
        self.rows.setSpacing(8)
        layout.addLayout(self.rows)

    def start(self):
        if self.worker is not None and self.worker.isRunning():
            return
        while self.rows.count():
            widget = self.rows.takeAt(0).widget()
            if widget:
                widget.hide()
                widget.setParent(None)
        self.button.setEnabled(False)
        self.button.setText("Looking…")
        self.status.setText("Starting… (a big user folder can take a minute or two)")
        self.worker = SpaceWorker()
        self.worker.progress.connect(self.status.setText)
        self.worker.done.connect(self.show_items)
        self.worker.start()

    def show_items(self, items: list[dict]):
        self.button.setEnabled(True)
        self.button.setText("Look again")
        if not items:
            self.status.setText("Nothing big turned up on your main drive.")
            return
        total = sum(item["size"] for item in items)
        self.status.setText(f"Found {len(items)} things using {human_size(total)}. Biggest first. Files inside "
                            "app folders can only be removed from the app itself.")
        for item in items:
            self.rows.addWidget(SpaceRow(item))

    def shutdown(self):
        if self.worker is not None and self.worker.isRunning():
            self.worker.stop()
            self.worker.wait(3000)
