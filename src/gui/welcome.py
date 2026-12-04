"""First-launch welcome tour: four short steps that show a new user where to start."""

from __future__ import annotations

import sys

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QCheckBox, QDialog, QHBoxLayout, QLabel, QPushButton, QStackedWidget, QVBoxLayout,
                             QWidget)

from src.gui.dashboard import GhostyMascot

STEPS = [
    ("Welcome to Ghosty Tools",
     "Everything you need to look after your PC, in one place: a health check-up, cleanup, security, "
     "game performance reports, app installs and much more.<br><br>"
     "You're always in charge. Ghosty explains what it's about to do and asks before it changes anything."),
    ("Start with a check-up",
     "Not sure where to begin? <b>Check my PC</b> on the Dashboard looks at security, free space, junk files, "
     "updates, drive health and memory in about 15 seconds.<br><br>"
     "It changes nothing. You get a short list in plain English, and each problem has one button that takes you "
     "straight to the fix."),
    ("Finding your tools",
     "Tools are grouped in the sidebar: <b>Your machine</b>, <b>Care &amp; protection</b> and <b>Workshop</b>."
     "<br><br>Press <b>Ctrl+K</b> and type what you want (\"cleanup\", \"games\", \"passwords\"…) to jump straight "
     "to it. The <b>Activity log</b> at the bottom shows everything Ghosty has done."),
    ("Your changes are kept safe",
     "Before Ghosty changes a setting it saves a backup, so most changes can be undone from the "
     "<b>Recovery Centre</b>.<br><br>"
     "Some tools need administrator access. Use <b>Elevate to administrator</b> at the top when a page asks. "
     "Stuck? The optional <b>AI Assistant</b> can explain any result, and it never runs anything you haven't "
     "approved."),
]


class WelcomeTour(QDialog):
    """``exec()`` then read ``choice`` ("checkup" or None) and ``wants_shortcut``."""

    def __init__(self, parent=None, offer_shortcut: bool = False):
        super().__init__(parent)
        self.setWindowTitle("Welcome to Ghosty Tools")
        self.setMinimumSize(620, 440)
        self.choice: str | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 22)
        layout.setSpacing(16)
        self.pages = QStackedWidget()
        for index, (title, body) in enumerate(STEPS):
            page = QWidget()
            row = QHBoxLayout(page)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(24)
            if index == 0:
                row.addWidget(GhostyMascot(150), 0, Qt.AlignmentFlag.AlignTop)
            column = QVBoxLayout()
            column.setSpacing(12)
            step = QLabel(f"STEP {index + 1} OF {len(STEPS)}")
            step.setObjectName("HeroEyebrow")
            column.addWidget(step)
            heading = QLabel(title)
            heading.setObjectName("PageTitle")
            heading.setWordWrap(True)
            column.addWidget(heading)
            text = QLabel(body)
            text.setWordWrap(True)
            text.setTextFormat(Qt.TextFormat.RichText)
            text.setStyleSheet("font-size:14px; line-height:140%;")
            column.addWidget(text)
            column.addStretch()
            row.addLayout(column, 1)
            self.pages.addWidget(page)
        layout.addWidget(self.pages, 1)

        self.shortcut = QCheckBox("Put a Ghosty Tools shortcut on my desktop")
        self.shortcut.setChecked(True)
        self.shortcut.setVisible(False)
        self._offer_shortcut = offer_shortcut and sys.platform == "win32"
        layout.addWidget(self.shortcut)

        buttons = QHBoxLayout()
        self.dots = QLabel()
        self.dots.setObjectName("MutedText")
        buttons.addWidget(self.dots)
        buttons.addStretch()
        self.skip = QPushButton("Skip tour")
        self.skip.clicked.connect(self.reject)
        self.back = QPushButton("Back")
        self.back.clicked.connect(lambda: self._go(-1))
        self.explore = QPushButton("Explore on my own")
        self.explore.clicked.connect(self.accept)
        self.next = QPushButton("Next")
        self.next.setObjectName("PrimaryBtn")
        self.next.setDefault(True)
        self.next.clicked.connect(self._next)
        for button in (self.skip, self.back, self.explore, self.next):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            buttons.addWidget(button)
        layout.addLayout(buttons)
        self._go(0)

    @property
    def wants_shortcut(self) -> bool:
        return self._offer_shortcut and self.shortcut.isChecked()

    def _go(self, step: int):
        index = max(0, min(len(STEPS) - 1, self.pages.currentIndex() + step))
        self.pages.setCurrentIndex(index)
        last = index == len(STEPS) - 1
        self.back.setVisible(index > 0)
        self.skip.setVisible(not last)
        self.explore.setVisible(last)
        self.shortcut.setVisible(last and self._offer_shortcut)
        self.next.setText("Check my PC now" if last else "Next")
        self.dots.setText("  ".join("●" if i == index else "○" for i in range(len(STEPS))))

    def _next(self):
        if self.pages.currentIndex() == len(STEPS) - 1:
            self.choice = "checkup"
            self.accept()
        else:
            self._go(1)
