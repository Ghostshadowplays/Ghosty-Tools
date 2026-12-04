"""Review window for saving an app list or installing one on a new PC."""

from __future__ import annotations

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton,
                             QVBoxLayout)

APP_ROLE = Qt.ItemDataRole.UserRole + 1


class InventoryWorker(QThread):
    """Reads every app WinGet knows is installed (``winget export``; about 30–60 seconds)."""

    done = pyqtSignal(object, str)  # list of WinGet ids (or None), error text

    def run(self):
        try:
            from src.core.recovery.packages import WingetBackend
            rows = WingetBackend().inventory()
            self.done.emit([row["id"] for row in rows.values()], "")
        except Exception as error:  # winget missing, timed out, malformed output
            self.done.emit(None, str(error) or "WinGet couldn't list your apps.")


class AppListDialog(QDialog):
    """``mode`` is "save" (tick the apps to put in the file) or "install" (tick the apps to install here)."""

    def __init__(self, apps: list[dict], mode: str, parent=None, note: str = ""):
        super().__init__(parent)
        self.mode, self.apps = mode, apps
        saving = mode == "save"
        self.setWindowTitle("Save my apps" if saving else "Install apps from a list")
        self.resize(620, 640)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)
        title = QLabel("Which apps should go in your list?" if saving else "Which apps should Ghosty install?")
        title.setStyleSheet("font-size:17px; font-weight:600;")
        layout.addWidget(title)
        intro = QLabel(
            "Untick anything you don't want on your next PC. The list is a small file you can keep on a USB "
            "stick or in the cloud." if saving else
            "Apps already on this PC are skipped. Ghosty installs the rest one by one using WinGet, and you can "
            "follow along in the Recovery Centre.")
        intro.setObjectName("MutedText")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        if note:
            extra = QLabel(note)
            extra.setObjectName("MutedText")
            extra.setWordWrap(True)
            layout.addWidget(extra)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search the list…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        layout.addWidget(self.search)
        self.list = QListWidget()
        self.list.setAlternatingRowColors(True)
        for app in apps:
            item = QListWidgetItem()
            item.setData(APP_ROLE, app)
            item.setToolTip(app["id"])
            self.list.addItem(item)
            self._set_state(item, app.get("reason"))
        self.list.itemChanged.connect(self._update_count)
        layout.addWidget(self.list, 1)
        self.status = QLabel()
        self.status.setObjectName("MutedText")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = QHBoxLayout()
        select_all = QPushButton("Select all")
        select_all.clicked.connect(lambda: self._tick_all(True))
        select_none = QPushButton("Select none")
        select_none.clicked.connect(lambda: self._tick_all(False))
        buttons.addWidget(select_all)
        buttons.addWidget(select_none)
        buttons.addStretch()
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        self.go = QPushButton()
        self.go.setObjectName("PrimaryBtn")
        self.go.clicked.connect(self.accept)
        buttons.addWidget(cancel)
        buttons.addWidget(self.go)
        layout.addLayout(buttons)
        self._update_count()

    def _set_state(self, item: QListWidgetItem, reason: str | None):
        """A row is tickable unless it has a reason not to be (already installed, Windows only…)."""
        app = item.data(APP_ROLE)
        self.list.blockSignals(True)
        if reason:
            item.setFlags(Qt.ItemFlag.ItemIsEnabled)
            item.setCheckState(Qt.CheckState.Unchecked)
            item.setText(f"{app['name']}    —  {reason}")
            item.setForeground(Qt.GlobalColor.gray)
        else:
            item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsSelectable)
            item.setCheckState(Qt.CheckState.Checked)
            item.setText(f"{app['name']}    ({app['id']})")
        self.list.blockSignals(False)

    def mark_installed(self, installed_ids: set[str] | None, error: str = ""):
        """Grey out apps already on this PC (install mode). ``None`` means it couldn't be checked."""
        if installed_ids is None:
            self.status.setText("Couldn't check which apps are already installed. WinGet will skip those "
                                f"itself. ({error})" if error else "")
            return
        installed = {identifier.casefold() for identifier in installed_ids}
        for row in range(self.list.count()):
            item = self.list.item(row)
            app = item.data(APP_ROLE)
            if not app.get("reason") and (app.get("install_id") or app["id"]).casefold() in installed:
                app["reason"] = "Already installed"
                item.setData(APP_ROLE, app)  # Qt hands back a copy, so store the change
                self._set_state(item, app["reason"])
        # Apps that will be installed go to the top; skipped ones sink to the bottom.
        items = [self.list.takeItem(0) for _ in range(self.list.count())]
        for item in sorted(items, key=lambda item: bool(item.data(APP_ROLE).get("reason"))):
            self.list.addItem(item)
        self._update_count()

    def _filter(self, text: str):
        text = text.casefold()
        for row in range(self.list.count()):
            item = self.list.item(row)
            app = item.data(APP_ROLE)
            item.setHidden(bool(text) and text not in f"{app['name']} {app['id']}".casefold())

    def _tick_all(self, ticked: bool):
        state = Qt.CheckState.Checked if ticked else Qt.CheckState.Unchecked
        self.list.blockSignals(True)
        for row in range(self.list.count()):
            item = self.list.item(row)
            if item.flags() & Qt.ItemFlag.ItemIsUserCheckable and not item.isHidden():
                item.setCheckState(state)
        self.list.blockSignals(False)
        self._update_count()

    def selected(self) -> list[dict]:
        return [self.list.item(row).data(APP_ROLE) for row in range(self.list.count())
                if self.list.item(row).checkState() == Qt.CheckState.Checked]

    def _update_count(self, *_):
        count = len(self.selected())
        noun = "app" if count == 1 else "apps"
        self.go.setText(f"Save {count} {noun}…" if self.mode == "save" else f"Install {count} {noun}")
        self.go.setEnabled(count > 0)
        if self.mode == "install":
            skipped = sum(bool(self.list.item(row).data(APP_ROLE).get("reason")) for row in range(self.list.count()))
            if skipped and not self.status.text().startswith("Couldn't"):
                self.status.setText(f"{skipped} app{'s' if skipped != 1 else ''} in the list will be skipped "
                                    "(already installed or not available here).")
