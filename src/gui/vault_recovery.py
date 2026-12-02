"""Portable backup controls in the existing Password Vault page."""

from PyQt6.QtWidgets import (QCheckBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout,
                            QLabel, QLineEdit, QMessageBox, QPushButton, QVBoxLayout, QWidget)


class VaultRecoveryControls(QWidget):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        layout = QVBoxLayout(self)
        notice = QLabel("Portable recovery needs BOTH an encrypted vault backup and its recovery key. "
                        "Keep them separately, preferably offline. Create a fresh backup after changing passwords or authenticators.")
        notice.setWordWrap(True)
        layout.addWidget(notice)
        row = QHBoxLayout()
        self.buttons = []
        for label, callback in (("Generate Recovery Key", self.generate), ("Export Encrypted Backup", self.export),
                                ("Import / Recover Existing Vault", self.recover)):
            button = QPushButton(label)
            button.clicked.connect(callback)
            self.buttons.append(button)
            row.addWidget(button)
        layout.addLayout(row)

    def _unlocked(self):
        if self.window.password_manager.cipher is not None:
            return True
        QMessageBox.information(self, "Password Vault", "Unlock the vault first.")
        return False

    def generate(self):
        if not self._unlocked():
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Save your recovery key")
        dialog.resize(640, 220)
        layout = QVBoxLayout(dialog)
        label = QLabel("This key is shown once and cannot be retrieved later. Store it safely, separately from your backup. "
                       "It works only with backups exported using this key. Generating a new key does not change older backups.\n\n"
                       "Ghosty Tools never stores this key and never sends it, or your vault, to any server. "
                       "If you lose both your vault master password and this recovery key (or the encrypted backup), "
                       "your passwords cannot be recovered by anyone, including Ghosty Tools.")
        label.setWordWrap(True)
        layout.addWidget(label)
        field = QLineEdit(self.window.password_manager.generate_recovery_key())
        field.setReadOnly(True)
        layout.addWidget(field)
        copy = QPushButton("Copy Recovery Key (clipboard clears in 30 seconds)")
        copy.clicked.connect(lambda: self.window.copy_to_clipboard(field.text()))
        layout.addWidget(copy)
        saved = QCheckBox("I have saved the key somewhere safe")
        layout.addWidget(saved)
        close = QPushButton("Done")
        close.setEnabled(False)
        saved.toggled.connect(close.setEnabled)
        close.clicked.connect(dialog.accept)
        layout.addWidget(close)
        dialog.exec()
        field.clear()
        dialog.deleteLater()

    def _credentials(self, importing=False):
        dialog = QDialog(self)
        dialog.setWindowTitle("Recover encrypted vault" if importing else "Export encrypted vault")
        layout = QVBoxLayout(dialog)
        notice = QLabel("Enter the recovery key saved with this backup." if importing else
                        "Paste your saved recovery key twice. This key is required to open this backup on any PC.")
        notice.setWordWrap(True)
        layout.addWidget(notice)
        form = QFormLayout()
        key = QLineEdit()
        confirm = QLineEdit()
        master = QLineEdit()
        master_confirm = QLineEdit()
        for field in (key, confirm, master, master_confirm):
            field.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("Recovery Key", key)
        if importing:
            form.addRow("New Local Master Password (12+ characters)", master)
            form.addRow("Confirm Master Password", master_confirm)
        else:
            form.addRow("Confirm Recovery Key", confirm)
        layout.addLayout(form)
        error = QLabel()
        error.setWordWrap(True)
        layout.addWidget(error)
        row = QHBoxLayout()
        cancel, accept = QPushButton("Cancel"), QPushButton("Recover" if importing else "Export")
        cancel.clicked.connect(dialog.reject)
        def validate():
            from src.core.portable_vault import key_bytes, VaultRecoveryError
            try:
                raw = key_bytes(key.text())
                if importing:
                    if len(master.text()) < 12 or master.text() != master_confirm.text():
                        raise VaultRecoveryError("Master passwords must match and contain at least 12 characters.")
                elif raw != key_bytes(confirm.text()):
                    raise VaultRecoveryError("Recovery keys do not match.")
            except VaultRecoveryError as exc:
                error.setText(str(exc))
                return
            dialog.accept()
        accept.clicked.connect(validate)
        row.addWidget(cancel)
        row.addWidget(accept)
        layout.addLayout(row)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        result = (key.text(), master.text()) if accepted else None
        for field in (key, confirm, master, master_confirm):
            field.clear()
        dialog.deleteLater()
        return result

    def _submit(self, function, message):
        from src.core.portable_vault import VaultRecoveryError
        for button in self.buttons:
            button.setEnabled(False)
        self.window.vault_stack.setEnabled(False)
        self.window.authenticator_page.setEnabled(False)
        def finished(outcome):
            for button in self.buttons:
                button.setEnabled(True)
            self.window.vault_stack.setEnabled(True)
            self.window.authenticator_page.setEnabled(True)
            value = outcome.get("value")
            if isinstance(value, dict) and "vault_error" in value:
                QMessageBox.warning(self, "Password Vault", value["vault_error"])
                return
            if "error" in outcome:
                # Do not echo arbitrary malformed backup data or exceptions.
                QMessageBox.warning(self, "Password Vault", "Vault operation failed. Check the recovery key, backup and file access. "
                                    "The existing vault was retained.")
                return
            self.window.refresh_vault_list()
            self.window.vault_stack.setCurrentIndex(1 if self.window.password_manager.cipher is not None else 0)
            QMessageBox.information(self, "Password Vault", message)
        def execute():
            try:
                return function()
            except VaultRecoveryError as error:
                return {"vault_error": str(error)}
        self.window.recovery_controller.submit(execute, finished)

    def export(self):
        if not self._unlocked():
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export encrypted vault backup", "vault-backup.ghostyvault", "Encrypted Vault (*.ghostyvault)")
        if not path:
            return
        credentials = self._credentials()
        if credentials:
            key, _ = credentials
            self._submit(lambda: self.window.password_manager.export_backup(path, key),
                         "Encrypted backup saved. Keep both this file and its recovery key; neither can replace the other.")

    def recover(self):
        manager = self.window.password_manager
        replacing = manager.exists()
        if replacing and not self._unlocked():
            return
        path, _ = QFileDialog.getOpenFileName(self, "Select encrypted vault backup", "", "Encrypted Vault (*.ghostyvault);;All files (*)")
        if not path:
            return
        if replacing and QMessageBox.warning(self, "Replace local vault?",
                "Recovery replaces all passwords, usernames and authenticators in this local vault after the backup is fully authenticated. "
                "Export a current backup first if you need to keep them. The selected backup and original PC are unchanged.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        credentials = self._credentials(importing=True)
        if credentials:
            key, master = credentials
            self._submit(lambda: manager.recover_backup(path, key, master, replace=replacing),
                         "Vault recovered and all entries verified. Unlock it here using your new local master password.")
