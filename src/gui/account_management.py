"""Local Windows account management, routed through the shared recovery engine."""

import json
import sys
from typing import Any

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QCheckBox, QDialog, QFormLayout, QGridLayout, QInputDialog, QLabel,
                            QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton,
                            QTextEdit, QTreeWidget, QTreeWidgetItem, QVBoxLayout)

from src.core.recovery.accounts import ADMINISTRATORS, password_input
from src.core.recovery.models import Operation
from src.utils.helpers import is_admin


class AccountManagement(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.inventory: dict[str, list[dict[str, Any]]] = {"accounts": [], "groups": []}
        self.pending_sid = None
        self.setWindowTitle("Security · Account Management")
        self.resize(880, 720)
        layout = QVBoxLayout(self)
        title = QLabel("Local Windows accounts")
        title.setObjectName("PageTitle")
        layout.addWidget(title)
        notice = QLabel("All modifications require Administrator access and an approved recovery transaction. "
                        "Passwords cannot be recovered. Deleted accounts cannot regain their original SID, password or permissions.")
        notice.setWordWrap(True)
        layout.addWidget(notice)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.accounts = QTreeWidget()
        self.accounts.setHeaderLabels(["Username", "Full Name", "Type", "Enabled", "Administrator"])
        self.accounts.currentItemChanged.connect(self.details)
        layout.addWidget(self.accounts)
        self.information = QTextEdit()
        self.information.setReadOnly(True)
        layout.addWidget(self.information)
        row = QGridLayout()
        actions = (("Refresh", self.refresh), ("Enable Account", lambda: self.change({"enabled": True}, "Enable account")),
                   ("Disable Account", lambda: self.change({"enabled": False}, "Disable account")),
                   ("Change Password", self.password), ("Rename Account", self.rename),
                   ("Promote to Administrator", lambda: self.admin(True)), ("Demote to Standard User", lambda: self.admin(False)),
                   ("Change Group Membership", self.groups), ("Unlock Account", lambda: self.change({"locked": False}, "Unlock account")),
                   ("Delete Account", self.delete), ("View Security Information", self.details),
                   ("View Recovery Information", self.recovery))
        self.action_buttons = []
        for index, (text, callback) in enumerate(actions):
            button = QPushButton(text)
            button.clicked.connect(callback)
            row.addWidget(button, index // 3, index % 3)
            self.action_buttons.append(button)
        layout.addLayout(row)

    def refresh(self):
        if sys.platform != "win32":
            self.status.setText("Local Windows account management is available on Windows.")
            return
        self.status.setText("Reading local accounts and group memberships…")
        self.window.recovery_controller.submit(lambda: self.window.recovery_controller.provider().handlers[
            "account.local.v1"].backend.inventory(), self._loaded)

    def _loaded(self, outcome):
        if "error" in outcome:
            self.status.setText("Account information unavailable: " + outcome["error"])
            return
        previous = self.selected()
        sid = self.pending_sid or (previous["sid"] if previous else None)
        self.pending_sid = None
        self.inventory = outcome["value"]
        self.accounts.clear()
        for account in self.inventory["accounts"]:
            item = QTreeWidgetItem([account["name"], account["full_name"] or "", account["source"] or "Unknown",
                                   "Yes" if account["enabled"] else "No", "Yes" if account["administrator"] else "No"])
            item.setData(0, Qt.ItemDataRole.UserRole, account["sid"])
            self.accounts.addTopLevelItem(item)
            if account["sid"] == sid:
                self.accounts.setCurrentItem(item)
        self.status.setText(f"{len(self.inventory['accounts'])} accounts · " + ("Administrator access" if is_admin() else "Elevate to modify accounts"))
        for column in range(5):
            self.accounts.resizeColumnToContents(column)

    def selected(self) -> dict[str, Any] | None:
        item = self.accounts.currentItem()
        if item:
            return next((row for row in self.inventory["accounts"] if row["sid"] == item.data(0, Qt.ItemDataRole.UserRole)), None)
        return None

    def details(self, *_):
        account = self.selected()
        if account is None:
            self.information.clear()
            return
        groups = {row["sid"]: row["name"] for row in self.inventory["groups"]}
        info: dict[str, Any] = dict(account)
        info["groups"] = [groups.get(sid, sid) + " (" + sid + ")" for sid in info["groups"]]
        info["creation_date"] = "Unavailable from the supported Windows account API"
        info["blank_password"] = "Unknown; passwords are never inspected or stored"
        self.information.setPlainText(json.dumps(info, indent=2, ensure_ascii=False))

    def change(self, desired, label, *, password=None):
        account = self.selected()
        if not account:
            QMessageBox.information(self, "Account Management", "Select an account first.")
            return
        if not is_admin():
            QMessageBox.warning(self, "Administrator Required", "Use Elevate before modifying local accounts.")
            return
        sid = account["sid"]
        operation = Operation("account.password.v1" if password is not None else "account.local.v1",
                              {"sid": sid}, desired, label + ": " + account["name"])
        for button in self.action_buttons:
            button.setEnabled(False)
        def execute():
            engine = self.window.recovery_controller.provider()
            if password is not None:
                with password_input(sid, password):
                    return engine.run(label, [operation])
            return engine.run(label, [operation])
        def finished(outcome):
            for button in self.action_buttons:
                button.setEnabled(True)
            self.window.recovery_controller._report(outcome)
            self.pending_sid = sid
            self.refresh()
        self.window.recovery_controller.submit(execute, finished)

    def rename(self):
        account = self.selected()
        if account:
            name, ok = QInputDialog.getText(self, "Rename account", "New account name (profile folder stays unchanged):", text=account["name"])
            if ok:
                self.change({"name": name}, "Rename account")

    def admin(self, promote):
        account = self.selected()
        if account:
            groups = set(account["groups"])
            if promote:
                groups.add(ADMINISTRATORS)
            else:
                groups.discard(ADMINISTRATORS)
            self.change({"groups": sorted(groups)}, "Promote to Administrator" if promote else "Demote to Standard User")

    def groups(self):
        account = self.selected()
        if not account:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Change local group memberships")
        dialog.resize(520, 450)
        layout = QVBoxLayout(dialog)
        choices = QListWidget()
        for group in self.inventory["groups"]:
            item = QListWidgetItem(group["name"])
            item.setData(Qt.ItemDataRole.UserRole, group["sid"])
            item.setCheckState(Qt.CheckState.Checked if group["sid"] in account["groups"] else Qt.CheckState.Unchecked)
            choices.addItem(item)
        layout.addWidget(choices)
        preview = QPushButton("Review Changes")
        preview.clicked.connect(dialog.accept)
        layout.addWidget(preview)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(dialog.reject)
        layout.addWidget(cancel)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.change({"groups": sorted(choices.item(i).data(Qt.ItemDataRole.UserRole) for i in range(choices.count())
                                         if choices.item(i).checkState() == Qt.CheckState.Checked)}, "Change local groups")

    def delete(self):
        account = self.selected()
        if not account:
            return
        name, ok = QInputDialog.getText(self, "Delete account — manual recovery required",
            f"User: {account['name']}\nType: {account['source']}\nLast logon: {account['last_logon'] or 'Unknown'}\n"
            f"Administrator: {account['administrator']}\n\nDeleting an account permanently removes its SID and may remove access to files. "
            "A snapshot cannot recover its password, original permissions or encrypted profile data. "
            "Profile data restoration requires manual recovery.\n\nType the username to prepare a snapshot and review deletion:")
        if ok and name == account["name"]:
            self.change({"exists": False}, "Delete account; original SID and credentials cannot be recovered")

    def password(self):
        if not self.selected():
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Reset local account password — not recoverable")
        layout = QVBoxLayout(dialog)
        notice = QLabel("An administrator password reset cannot be undone and may make EFS files or stored credentials inaccessible. "
                        "No password or hash is included in recovery records. Windows enforces its password policy.")
        notice.setWordWrap(True)
        layout.addWidget(notice)
        form = QFormLayout()
        password, confirm = QLineEdit(), QLineEdit()
        for field in (password, confirm):
            field.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("New Password (12+ characters)", password)
        form.addRow("Confirm Password", confirm)
        layout.addLayout(form)
        change = QCheckBox("Require password change at next login")
        never = QCheckBox("Password never expires")
        layout.addWidget(change)
        layout.addWidget(never)
        error = QLabel()
        error.setWordWrap(True)
        layout.addWidget(error)
        def validate():
            if password.text() != confirm.text() or len(password.text()) < 12:
                error.setText("Passwords must match and contain at least 12 characters.")
            elif change.isChecked() and never.isChecked():
                error.setText("Next-login password change and never-expiring password cannot be combined.")
            else:
                dialog.accept()
        submit, cancel = QPushButton("Review Password Reset"), QPushButton("Cancel")
        submit.clicked.connect(validate)
        cancel.clicked.connect(dialog.reject)
        layout.addWidget(submit)
        layout.addWidget(cancel)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.change({"password_reset": True, "password_expired": change.isChecked(),
                         "password_never_expires": never.isChecked()}, "Reset password; password restoration unsupported", password=password.text())
        password.clear()
        confirm.clear()
        dialog.deleteLater()

    def recovery(self):
        account = self.selected()
        self.window.recovery_controller.show()
        if account:
            self.window.log_signal.emit("Account recovery records use SID " + account["sid"] + ". Password restoration is unsupported.", "info")
        self.hide()

    def open_account(self, sid=None):
        self.pending_sid = sid
        self.show()
        self.raise_()
        self.refresh()
