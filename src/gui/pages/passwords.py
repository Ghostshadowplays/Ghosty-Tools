"""Passwords page: generator and vault."""

import logging
import os
import re
import secrets
import string
from src.gui.dashboard import DashboardCard, PageHeader
from src.gui.dialogs import MasterPasswordDialog
from PyQt6.QtGui import QAction, QKeySequence
from PyQt6.QtWidgets import QCheckBox, QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QMessageBox, QPushButton, QStackedWidget, QTextEdit, QVBoxLayout, QWidget
from PyQt6.QtCore import Qt
from src.utils.helpers import ensure_private_file
logger = logging.getLogger(__name__)


class PasswordsPageMixin:
    def setup_password_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 20, 28, 20)
        layout.setSpacing(16)
        
        header = PageHeader("ShadowKeys - Password Manager", "Securely generate and store your passwords with industry-grade encryption.")
        layout.addWidget(header)
        
        from PyQt6.QtWidgets import QTabWidget
        tabs = QTabWidget()
        
        # Generator Tab
        gen_tab = QWidget()
        gen_layout = QVBoxLayout(gen_tab)
        gen_layout.setContentsMargins(20, 20, 20, 20)
        
        gen_card = DashboardCard("SECURE PASSWORD GENERATOR")
        gen_card_layout = gen_card.layout
        
        self.pass_length_label = QLabel("Password Length: 16")
        gen_card_layout.addWidget(self.pass_length_label)
        
        self.pass_length_spin = QComboBox()
        self.pass_length_spin.addItems([str(i) for i in range(8, 65)])
        self.pass_length_spin.setCurrentText("16")
        self.pass_length_spin.currentTextChanged.connect(lambda v: self.pass_length_label.setText(f"Password Length: {v}"))
        gen_card_layout.addWidget(self.pass_length_spin)
        
        self.pass_upper = QCheckBox("Include Uppercase Letters")
        self.pass_upper.setChecked(True)
        gen_card_layout.addWidget(self.pass_upper)
        
        self.pass_digits = QCheckBox("Include Digits")
        self.pass_digits.setChecked(True)
        gen_card_layout.addWidget(self.pass_digits)
        
        self.pass_special = QCheckBox("Include Special Characters")
        self.pass_special.setChecked(True)
        gen_card_layout.addWidget(self.pass_special)
        
        gen_btn = QPushButton("Generate Secure Password")
        gen_btn.setFixedHeight(45)
        gen_btn.setObjectName("PrimaryBtn")
        gen_btn.clicked.connect(self.generate_password)
        gen_card_layout.addWidget(gen_btn)
        
        self.generated_pass_entry = QLineEdit()
        self.generated_pass_entry.setPlaceholderText("Generated Password")
        self.generated_pass_entry.setReadOnly(True)
        self.generated_pass_entry.setObjectName("PasswordOutput")
        gen_card_layout.addWidget(self.generated_pass_entry)
        
        pass_actions = QHBoxLayout()
        copy_btn = QPushButton("Copy to Clipboard")
        copy_btn.setFixedHeight(35)
        copy_btn.clicked.connect(lambda _: self.copy_to_clipboard(self.generated_pass_entry.text()))
        pass_actions.addWidget(copy_btn)
        
        self.pass_strength_label = QLabel("Strength: N/A")
        self.pass_strength_label.setObjectName("MutedText")
        pass_actions.addWidget(self.pass_strength_label)
        gen_card_layout.addLayout(pass_actions)
        
        self.pass_analysis = QTextEdit()
        self.pass_analysis.setReadOnly(True)
        self.pass_analysis.setFixedHeight(60)
        self.pass_analysis.setObjectName("LogText")
        gen_card_layout.addWidget(self.pass_analysis)
        
        gen_layout.addWidget(gen_card)
        gen_layout.addStretch()
        
        # Vault Tab
        vault_tab = QWidget()
        vault_layout = QVBoxLayout(vault_tab)
        vault_layout.setContentsMargins(20, 20, 20, 20)
        self.vault_stack = QStackedWidget()
        
        login_widget = QWidget()
        login_layout = QVBoxLayout(login_widget)
        login_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        unlock_btn = QPushButton("Unlock Password Vault")
        unlock_btn.setFixedSize(280, 60)
        unlock_btn.setObjectName("PrimaryBtn")
        unlock_btn.clicked.connect(self.unlock_vault)
        login_layout.addWidget(unlock_btn)
        self.vault_stack.addWidget(login_widget)
        
        self.vault_main_widget = QWidget()
        v_main_layout = QVBoxLayout(self.vault_main_widget)
        
        form_card = DashboardCard("VAULT ENTRIES")
        v_form_layout = QFormLayout()
        self.vault_site_entry = QLineEdit()
        self.vault_username_entry = QLineEdit()
        self.vault_username_entry.setPlaceholderText("Username or email address")
        self.vault_pass_entry = QLineEdit()
        self.vault_pass_entry.setEchoMode(QLineEdit.EchoMode.Password)
        
        v_form_layout.addRow(QLabel("Site:"), self.vault_site_entry)
        v_form_layout.addRow(QLabel("Username / Email:"), self.vault_username_entry)
        v_form_layout.addRow(QLabel("Password:"), self.vault_pass_entry)
        
        save_btn = QPushButton("Save to Vault")
        save_btn.setFixedHeight(35)
        save_btn.setObjectName("PrimaryBtn")
        save_btn.clicked.connect(self.save_vault_entry)
        v_form_layout.addRow(save_btn)
        form_card.layout.addLayout(v_form_layout)
        v_main_layout.addWidget(form_card)
        
        self.vault_list = QListWidget()
        self.vault_list.itemClicked.connect(self.on_vault_item_clicked)
        v_main_layout.addWidget(self.vault_list)
        
        v_actions = QHBoxLayout()
        del_v_btn = QPushButton("Delete Selected Entry")
        del_v_btn.setFixedHeight(35)
        del_v_btn.setObjectName("DangerBtn")
        del_v_btn.clicked.connect(self.delete_vault_entry)
        v_actions.addWidget(del_v_btn)
        lock_vault_btn = QPushButton("Lock Vault")
        lock_vault_btn.clicked.connect(self.lock_vault)
        v_form_layout.addRow(lock_vault_btn)
        v_main_layout.addLayout(v_actions)
        
        self.vault_stack.addWidget(self.vault_main_widget)
        vault_layout.addWidget(self.vault_stack)
        from src.gui.vault_recovery import VaultRecoveryControls
        self.vault_recovery = VaultRecoveryControls(self)
        vault_layout.insertWidget(0, self.vault_recovery)
        
        tabs.addTab(gen_tab, "Password Generator")
        tabs.addTab(vault_tab, "Password Vault")
        from src.gui.authenticator import AuthenticatorPage
        self.authenticator_page = AuthenticatorPage(self)
        tabs.addTab(self.authenticator_page, "Authenticator")
        lock_action = QAction("Lock Vault", self)
        lock_action.setShortcut(QKeySequence("Ctrl+Shift+L"))
        lock_action.triggered.connect(self.lock_vault)
        self.addAction(lock_action)
        layout.addWidget(tabs)
        self.content_stack.addWidget(page)

    def generate_password(self):
        try:
            length_str = self.pass_length_spin.currentText()
            if not length_str:
                length = 16
            else:
                length = int(length_str)
                
            chars = string.ascii_lowercase
            if self.pass_upper.isChecked(): chars += string.ascii_uppercase
            if self.pass_digits.isChecked(): chars += string.digits
            if self.pass_special.isChecked(): chars += string.punctuation
            
            if not chars:
                chars = string.ascii_lowercase
                
            password = "".join(secrets.choice(chars) for _ in range(length))
            self.generated_pass_entry.setText(password)
            
            strength, analysis = self.check_password_strength(password)
            self.pass_strength_label.setText(f"Strength: {strength}")
            self.pass_analysis.setPlainText("\n".join(analysis))
            self.log_signal.emit(f"Generated a {strength} password.", "success")
        except Exception as e:
            logger.error(f"Password generation error: {e}")
            self.log_signal.emit(f"Generation error: {e}", "error")

    def check_password_strength(self, password):
        length = len(password)
        score = 0
        analysis = []
        if length >= 12: score += 2; analysis.append("✓ Excellent length")
        elif length >= 8: score += 1; analysis.append("✓ Good length")
        else: analysis.append("✗ Too short")
        if re.search(r"[A-Z]", password): score += 1; analysis.append("✓ Uppercase included")
        if re.search(r"[0-9]", password): score += 1; analysis.append("✓ Digits included")
        if re.search(r"[!@#$%^&*()_\+\-=\[\]{};':\",.<>/?|]", password): score += 1; analysis.append("✓ Special chars included")
        if score <= 2: strength = "Weak"
        elif score <= 4: strength = "Moderate"
        else: strength = "Strong"
        return strength, analysis


    def unlock_vault(self):
        config_dir = os.path.dirname(self.db_path)
        old_json = os.path.join(config_dir, "vault.json")
        old_salt = os.path.join(config_dir, "salt")
        
        is_new = not self.password_manager.exists()
        dlg = MasterPasswordDialog(is_new=is_new)
        
        if dlg.exec() == QDialog.DialogCode.Accepted:
            password = dlg.password
            success = False
            
            if is_new:
                if self.password_manager.initialize_vault(password):
                    success = True
                    if os.path.exists(old_json) and os.path.exists(old_salt):
                        self.log_signal.emit("Legacy vault found. Attempting migration...", "info")
                        if self.password_manager.migrate_from_json(old_json, old_salt, password):
                            self.log_signal.emit("Migration successful.", "success")
            else:
                success = self.password_manager.unlock(password)
            
            if success:
                try: ensure_private_file(self.db_path)
                except: pass
                self.refresh_vault_list()
                self.vault_stack.setCurrentIndex(1)
                if hasattr(self, "vault_auto_lock"):
                    self.vault_auto_lock.touch()
                self.log_signal.emit("Vault unlocked.", "success")
            else:
                self.log_signal.emit("Failed to unlock vault.", "error")
                QMessageBox.critical(self, "Unlock Failed", "Invalid password.")
        dlg.password = None
        dlg.password_entry.clear()
        if hasattr(dlg, "confirm_entry"):
            dlg.confirm_entry.clear()
        dlg.deleteLater()

    def refresh_vault_list(self):
        self.vault_list.clear()
        if self.password_manager:
            self.vault_list.addItems(self.password_manager.get_all_sites())
        if hasattr(self, "authenticator_page"):
            self.authenticator_page.refresh()

    def lock_vault(self, *_):
        sensitive = self.password_manager.cipher is not None or bool(self.generated_pass_entry.text() or self.vault_pass_entry.text())
        self.password_manager.clear_memory()
        self.vault_stack.setCurrentIndex(0)
        self.vault_list.clear()
        self.vault_site_entry.clear()
        self.vault_username_entry.clear()
        self.vault_pass_entry.clear()
        self.generated_pass_entry.clear()
        if hasattr(self, "authenticator_page"):
            self.authenticator_page.clear_sensitive()
        self.clipboard_timer.stop()
        if sensitive:
            self.clear_clipboard()

    def save_vault_entry(self):
        site = self.vault_site_entry.text().strip()
        pw = self.vault_pass_entry.text()
        if site and pw and self.password_manager:
            if self.password_manager.save_password(site, pw, self.vault_username_entry.text()):
                self.vault_site_entry.clear()
                self.vault_username_entry.clear()
                self.vault_pass_entry.clear()
                self.refresh_vault_list()
                self.log_signal.emit(f"Saved password for {site}.", "success")
            else:
                self.log_signal.emit("Failed to save password.", "error")

    def delete_vault_entry(self):
        item = self.vault_list.currentItem()
        if item and self.password_manager:
            site = item.text()
            if self.password_manager.delete_password(site):
                self.refresh_vault_list()
                self.log_signal.emit(f"Deleted password for {site}.", "warning")

    def on_vault_item_clicked(self, item):
        site = item.text()
        if self.password_manager and hasattr(self.password_manager, "passwords"):
            pw = self.password_manager.passwords.get(site, "")
            self.vault_site_entry.setText(site)
            self.vault_username_entry.setText(self.password_manager.usernames.get(site, ""))
            self.vault_pass_entry.setText(pw)
            self.copy_to_clipboard(pw)
            self.log_signal.emit(f"Password for {site} copied to clipboard.", "info")
