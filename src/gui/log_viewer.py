"""A retained, live log window with an always-available session view."""

import logging
from pathlib import Path

from PyQt6.QtCore import QTimer, QUrl
from PyQt6.QtGui import QDesktopServices, QTextCursor
from PyQt6.QtWidgets import QComboBox, QDialog, QHBoxLayout, QLabel, QPushButton, QTextEdit, QVBoxLayout


class LogViewer(QDialog):
    def __init__(self, window, logs_dir):
        super().__init__(window)
        self.window = window
        self.logs_dir = Path(logs_dir)
        self.setWindowTitle("Ghosty Tools — Log Viewer")
        self.resize(840, 560)
        layout = QVBoxLayout(self)
        self.files = QComboBox()
        self.files.addItem("Current session activity", None)
        paths = {Path(handler.baseFilename) for handler in logging.getLogger().handlers
                 if isinstance(handler, logging.FileHandler)}
        paths.update(self.logs_dir.glob("ghostytools_*.log"))
        for path in sorted(paths, key=lambda p: p.name, reverse=True):
            self.files.addItem(path.name, str(path))
        layout.addWidget(self.files)
        self.info = QLabel()
        self.info.setWordWrap(True)
        layout.addWidget(self.info)
        self.viewer = QTextEdit()
        self.viewer.setReadOnly(True)
        self.viewer.setLineWrapMode(QTextEdit.LineWrapMode.NoWrap)
        layout.addWidget(self.viewer)
        row = QHBoxLayout()
        for label, callback in (("Refresh", self.refresh), ("Open Logs Folder", self.open_folder), ("Close", self.close)):
            button = QPushButton(label)
            button.clicked.connect(callback)
            row.addWidget(button)
        layout.addLayout(row)
        self.files.currentIndexChanged.connect(self.refresh)
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.refresh)
        self.refresh()

    def open_folder(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.logs_dir)))

    def refresh(self):
        path = self.files.currentData()
        if path is None:
            text = self.window.terminal_output.toPlainText() or "No activity recorded in this session yet."
            self.info.setText("Current session · refreshes automatically")
        else:
            try:
                for handler in logging.getLogger().handlers:
                    if isinstance(handler, logging.FileHandler):
                        handler.flush()
                with open(path, "rb") as source:
                    source.seek(0, 2)
                    size = source.tell()
                    start = max(0, size - 512 * 1024)
                    source.seek(start)
                    if start:
                        source.readline()
                    text = source.read().decode("utf-8", errors="replace")
                text = "\n".join(text.splitlines()[-1000:]) or "This log file is empty. Select Current session activity for live messages."
                self.info.setText(str(path) + " · showing up to the last 1,000 lines")
            except OSError as error:
                text = f"Unable to read this log file: {error}"
        if text != self.viewer.toPlainText():
            at_end = self.viewer.verticalScrollBar().value() >= self.viewer.verticalScrollBar().maximum()
            position = self.viewer.verticalScrollBar().value()
            self.viewer.setPlainText(text)
            if at_end:
                self.viewer.moveCursor(QTextCursor.MoveOperation.End)
            else:
                self.viewer.verticalScrollBar().setValue(position)

    def showEvent(self, a0):
        super().showEvent(a0)
        self.refresh()
        self.timer.start()

    def hideEvent(self, a0):
        self.timer.stop()
        super().hideEvent(a0)
