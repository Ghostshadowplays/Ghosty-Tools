"""Authenticator UI backed by the existing encrypted master-password vault."""

import time
from typing import Any

from PyQt6.QtCore import QTimer, Qt
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout,
                            QLabel, QLineEdit, QMessageBox, QProgressBar, QPushButton,
                            QStackedWidget, QTextEdit, QTreeWidget, QTreeWidgetItem,
                            QVBoxLayout, QWidget)

from src.core.authenticator import AuthenticatorError, import_qr_image, seconds_remaining
from src.core.password_manager import PasswordManager


class AuthenticatorPage(QWidget):
    manager: PasswordManager

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.manager = window.password_manager
        self.editor = None
        self.editor_fields = []
        self.rows = {}
        self.counter = None
        self.was_unlocked = False
        layout = QVBoxLayout(self)
        title = QLabel("Authenticator")
        title.setObjectName("PageTitle")
        layout.addWidget(title)
        notice = QLabel("Local TOTP codes · 6 digits · 30 seconds. Codes follow your device clock. "
                        "Keep a separate encrypted vault backup and service recovery codes.")
        notice.setWordWrap(True)
        layout.addWidget(notice)
        self.stack = QStackedWidget()
        locked = QWidget()
        locked_layout = QVBoxLayout(locked)
        locked_layout.addWidget(QLabel("Unlock with your existing vault master password to view authenticator entries."))
        unlock = QPushButton("Unlock Authenticator")
        unlock.clicked.connect(window.unlock_vault)
        locked_layout.addWidget(unlock)
        locked_layout.addStretch()
        self.stack.addWidget(locked)
        self.content = QWidget()
        content = QVBoxLayout(self.content)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search service, account or notes")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.refresh)
        content.addWidget(self.search)
        row = QHBoxLayout()
        for label, callback in (("Add Manual Entry", self.add), ("Import QR Image", self.import_qr),
                                ("Edit Entry", self.edit), ("Delete Entry", self.delete),
                                ("Lock Vault", window.lock_vault)):
            button = QPushButton(label)
            button.clicked.connect(callback)
            row.addWidget(button)
        content.addLayout(row)
        self.countdown = QLabel()
        content.addWidget(self.countdown)
        self.progress = QProgressBar()
        self.progress.setRange(0, 30)
        self.progress.setTextVisible(False)
        content.addWidget(self.progress)
        self.entries = QTreeWidget()
        self.entries.setHeaderLabels(["Service", "Account / Email", "Code", "Copy"])
        self.entries.setColumnWidth(0, 160)
        self.entries.setColumnWidth(1, 200)
        self.entries.setColumnWidth(2, 100)
        self.entries.setMinimumHeight(200)
        self.entries.setMaximumHeight(260)
        self.entries.currentItemChanged.connect(self.show_notes)
        content.addWidget(self.entries, 1)
        self.notes = QTextEdit()
        self.notes.setReadOnly(True)
        self.notes.setPlaceholderText("Notes for the selected entry")
        self.notes.setMaximumHeight(100)
        content.addWidget(self.notes)
        content.addStretch()
        self.stack.addWidget(self.content)
        layout.addWidget(self.stack)
        self.timer = QTimer(self)
        self.timer.setInterval(250)
        self.timer.timeout.connect(self.tick)
        self.timer.start()
        self.refresh()

    def clear_sensitive(self):
        if self.editor is not None:
            for field in self.editor_fields:
                field.clear()
            self.editor.reject()
        self.entries.clear()
        self.rows.clear()
        self.notes.clear()
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self.countdown.clear()
        self.progress.setValue(0)
        self.counter = None
        self.was_unlocked = False
        self.stack.setCurrentIndex(0)

    def refresh(self, *_):
        if self.manager.cipher is None:
            self.clear_sensitive()
            return
        previous = self.entries.currentItem()
        selected = previous.data(0, Qt.ItemDataRole.UserRole) if previous else None
        self.was_unlocked = True
        self.stack.setCurrentIndex(1)
        self.entries.clear()
        self.notes.clear()
        self.rows.clear()
        query = self.search.text().strip().casefold()
        for identity, entry in sorted(self.manager.authenticators.items(), key=lambda item: (item[1]["service"].casefold(), item[1]["account"].casefold())):
            if query not in " ".join(entry[field] for field in ("service", "account", "notes")).casefold():
                continue
            item = QTreeWidgetItem([entry["service"], entry["account"], "", ""])
            item.setFont(2, QFont("Consolas", 16))
            item.setData(0, Qt.ItemDataRole.UserRole, identity)
            self.entries.addTopLevelItem(item)
            copy = QPushButton("Copy Code")
            copy.clicked.connect(lambda _, key=identity: self.copy_code(key))
            self.entries.setItemWidget(item, 3, copy)
            self.rows[identity] = item
            if identity == selected:
                self.entries.setCurrentItem(item)
        self.counter = None
        self.tick()

    def tick(self):
        if self.manager.cipher is None:
            if self.was_unlocked:
                self.clear_sensitive()
            return
        if not self.was_unlocked:
            self.refresh()
            return
        now = time.time()
        remaining = seconds_remaining(now)
        self.countdown.setText(f"Codes refresh in {remaining} seconds")
        self.progress.setValue(remaining)
        counter = int(now) // 30
        if counter != self.counter:
            self.counter = counter
            try:
                for identity, item in self.rows.items():
                    item.setText(2, self.manager.authenticator_code(identity, now))
            except AuthenticatorError:
                self.clear_sensitive()

    def show_notes(self, *_):
        item = self.entries.currentItem()
        if item is not None and self.manager.cipher is not None:
            entry = self.manager.authenticators.get(item.data(0, Qt.ItemDataRole.UserRole))
            self.notes.setPlainText(entry["notes"] if entry else "")
        else:
            self.notes.clear()

    def copy_code(self, identity):
        try:
            now = time.time()
            code = self.manager.authenticator_code(identity, now)
            self.window.copy_to_clipboard(code, timeout=seconds_remaining(now))
        except AuthenticatorError:
            self.clear_sensitive()

    def selected_id(self):
        item = self.entries.currentItem()
        if item is None:
            QMessageBox.information(self, "Authenticator", "Select an entry first.")
            return None
        return item.data(0, Qt.ItemDataRole.UserRole)

    def add(self):
        self.edit_entry()

    def edit(self):
        identity = self.selected_id()
        if identity:
            self.edit_entry(identity)

    def import_qr(self):
        if self.manager.cipher is None:
            return
        path, _ = QFileDialog.getOpenFileName(self, "Import authenticator QR image", "", "QR images (*.png *.jpg *.jpeg *.bmp *.webp *.gif);;All files (*)")
        if not path:
            return
        try:
            self.edit_entry(provisioned=import_qr_image(path))
        except AuthenticatorError as error:
            QMessageBox.warning(self, "Authenticator", str(error))
        except Exception:
            QMessageBox.warning(self, "Authenticator", "QR import is unavailable. Check the image or enter the secret manually.")

    def edit_entry(self, identity=None, provisioned=None):
        if self.manager.cipher is None:
            return
        entry: dict[str, Any] = dict(provisioned or self.manager.authenticators.get(identity, {}))
        dialog = QDialog(self)
        self.editor = dialog
        dialog.setWindowTitle("Edit Authenticator" if identity else "Add Authenticator")
        dialog.resize(540, 420)
        layout = QVBoxLayout(dialog)
        form = QFormLayout()
        fields = {}
        for field, label in (("service", "Service Name"), ("account", "Account / Email"), ("secret", "Secret Key")):
            editor = QLineEdit(entry.get(field, ""))
            if field == "secret":
                editor.setEchoMode(QLineEdit.EchoMode.Password)
            fields[field] = editor
            form.addRow(label, editor)
        algorithm = QComboBox()
        algorithm.addItems(["SHA1", "SHA256", "SHA512"])
        algorithm.setCurrentText(entry.get("algorithm", "SHA1"))
        form.addRow("Algorithm", algorithm)
        notes = QTextEdit()
        notes.setPlainText(entry.get("notes", ""))
        form.addRow("Notes (optional)", notes)
        layout.addLayout(form)
        layout.addWidget(QLabel("Standard TOTP · 6 digits · 30 seconds · all fields encrypted"))
        self.editor_fields = [*fields.values(), notes]
        error = QLabel()
        error.setWordWrap(True)
        layout.addWidget(error)
        def save():
            value = {field: editor.text() for field, editor in fields.items()}
            value.update(notes=notes.toPlainText(), algorithm=algorithm.currentText(), digits=6, period=30)
            try:
                self.manager.save_authenticator(value, identity)
            except AuthenticatorError as failure:
                error.setText(str(failure))
                return
            except Exception:
                error.setText("The encrypted entry could not be saved. Check vault storage and try again.")
                return
            dialog.accept()
        buttons = QHBoxLayout()
        accept, cancel = QPushButton("Save Encrypted Entry"), QPushButton("Cancel")
        accept.clicked.connect(save)
        cancel.clicked.connect(dialog.reject)
        buttons.addWidget(accept)
        buttons.addWidget(cancel)
        layout.addLayout(buttons)
        dialog.exec()
        for editor in self.editor_fields:
            editor.clear()
        self.editor_fields = []
        self.editor = None
        entry.clear()
        dialog.deleteLater()
        self.refresh()

    def delete(self):
        identity = self.selected_id()
        if identity is None or self.manager.cipher is None:
            return
        if QMessageBox.question(self, "Delete Authenticator", "Delete the selected encrypted authenticator entry? "
                "Keep a separate backup or service recovery codes so you do not lose access.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            try:
                self.manager.delete_authenticator(identity)
                self.refresh()
            except Exception:
                QMessageBox.warning(self, "Authenticator", "The entry could not be deleted. Check vault access and try again.")
