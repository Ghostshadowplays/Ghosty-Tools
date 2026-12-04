"""Searchable, offline help for the Ghosty Tools workspace."""

from PyQt6.QtCore import QSignalBlocker, Qt
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QDialog, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem,
    QPushButton, QTextBrowser, QVBoxLayout,
)

from src.gui.dashboard import PageHeader


TOPICS = (
    ("Getting started", """
Start on **Dashboard**. It shows CPU, memory, graphics, storage and recent activity.
Use the sidebar or press **Ctrl+K** in the main window to find a tool.

**Start with information.** Open Hardware for system details, Monitor for process
usage, or Info → View Logs to see what happened during the current session.
Some readings take a moment to populate after opening the app.

**System Pulse** summarizes the checks it has readings for. Open **How is this
scored?** for a breakdown of the score and checks that have not been assessed.
Use **Needs attention** and **System signals** to decide what to investigate.
"""),
    ("Administrator access", """
The top right of the main window shows **Standard access** or **Administrator**.

- **Standard access** is enough to browse the app and use many information views.
- Choose **Elevate to administrator** when an action requires it. On Windows,
  confirm the app's restart prompt and the Windows permission prompt.
- If the header already says **Administrator**, the Elevate button is hidden.
  Launching from an elevated terminal can open the app in administrator mode.
"""),
    ("Checks and changes", """
**Checks** collect information. For example, load recent Events, check for
available updates, or run the Security Scan to review findings. Checking for
updates is separate from **Install Updates**. Some checks contact online services,
such as update checks and speed tests.

**Changes** include installing or removing apps, cleaning browser data, changing
services and applying Windows tweaks. Read the action name and review any
selection, confirmation or preview before proceeding.

**Permanent actions** need extra care. File shredding, some cleanup operations
and partition changes can have effects the app cannot undo. Back up important
files before making changes that affect them.
"""),
    ("System maintenance", """
Open **System → Full System Maintenance** to review the plan. This opens the plan
without running its steps. Review the selected steps and the Recovery column
before choosing **Start Maintenance**.

Keep the computer powered on and plugged in while maintenance runs. Use the
activity log to follow progress. **Stop after current step** lets the current
operation finish before the remaining steps are skipped.

Review the final results for warnings, failed or skipped steps and any
recommended restart. Use **Copy** or **Save** in the activity log if you need
a record for troubleshooting.
"""),
    ("Recovery and rollback", """
Open **Recovery Centre** to inspect recorded changes. Select a transaction and
choose **View Details** to see what was captured. Use **Compare / Dry Run** to
review the differences before choosing a rollback.

- **Fully recoverable** means the captured state can be restored within the
  scope described by the operation.
- **Partially recoverable** means some changes or side effects may remain.
- **Manual recovery** means you need to restore the recorded settings yourself.
- **Non-recoverable** means the app cannot undo the operation.

Recovery records cover captured configuration. Keep separate backups of
important documents, photos and other personal files.
"""),
    ("Gaming compatibility", """
In **Gaming**, enter a game's name and choose **Analyze**. If the game is absent
from the database, enter its published minimum and recommended requirements
and choose **Compare with my specs**.

The result compares RAM, CPU core count, GPU VRAM and free disk space.
CPU and GPU models, drivers and SSD requirements can still matter. If the
detected VRAM looks too low or displays **0 GB**, verify dedicated GPU memory in
**Windows Task Manager → Performance → GPU** before relying on the score.

**Enable Gaming Mode** changes system settings. Checking game compatibility
does not enable Gaming Mode.
"""),
    ("Troubleshooting and logs", """
Open **Info → View Logs** and choose the current session or a saved log.
Look near the time the issue occurred. If you share an excerpt, remove any
personal paths, addresses or account details first.

- **Elevate button missing:** check whether the header already says Administrator.
- **A reading is missing:** wait for the first refresh, then check Hardware
  or reopen the relevant page. Hardware and operating systems report different
  sensors and details.
- **An update or repair failed:** check the log for the affected action and its
  error. Review the results and recovery details before retrying.
"""),
)


class UserGuide(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("UserGuide")
        self.setWindowTitle("Ghosty Tools — User Guide")
        self.setMinimumSize(620, 430)
        self.resize(900, 620)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(12)
        layout.addWidget(PageHeader("User Guide", "Find out what tools do before using them."))

        self.search = QLineEdit()
        self.search.setPlaceholderText("Search the guide…")
        self.search.setAccessibleName("Search the User Guide")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter_topics)
        layout.addWidget(self.search)
        self.find_shortcut = QShortcut(QKeySequence.StandardKey.Find, self)
        self.find_shortcut.activated.connect(self.focus_search)

        body = QHBoxLayout()
        body.setSpacing(12)
        self.topics = QListWidget()
        self.topics.setAccessibleName("Guide topics")
        self.topics.setFixedWidth(192)
        self.topics.currentItemChanged.connect(self._show_topic)
        body.addWidget(self.topics)

        self.article = QTextBrowser()
        self.article.setAccessibleName("Guide article")
        self.article.setOpenLinks(False)
        self.article.setOpenExternalLinks(False)
        self.article.document().setDocumentMargin(12)
        body.addWidget(self.article, 1)
        layout.addLayout(body, 1)

        close = QPushButton("Close")
        close.clicked.connect(self.close)
        layout.addWidget(close, 0, Qt.AlignmentFlag.AlignRight)
        self._filter_topics("")

    def focus_search(self):
        self.search.setFocus()
        self.search.selectAll()

    def _filter_topics(self, text):
        words = text.casefold().split()
        current = self.topics.currentItem()
        previous_index = current.data(Qt.ItemDataRole.UserRole) if current else None
        preferred_row = 0
        with QSignalBlocker(self.topics):
            self.topics.clear()
            for index, (title, article) in enumerate(TOPICS):
                searchable = f"{title} {article}".casefold()
                if all(word in searchable for word in words):
                    item = QListWidgetItem(title)
                    item.setData(Qt.ItemDataRole.UserRole, index)
                    self.topics.addItem(item)
                    if index == previous_index:
                        preferred_row = self.topics.count() - 1

        if self.topics.count():
            self.topics.setCurrentRow(preferred_row)
        else:
            self.article.setPlainText("No topics match your search. Try a shorter phrase or clear the search.")

    def _show_topic(self, item, _previous):
        if item is not None:
            title, article = TOPICS[item.data(Qt.ItemDataRole.UserRole)]
            self.article.setMarkdown(f"## {title}\n{article}")
            self.article.verticalScrollBar().setValue(0)
