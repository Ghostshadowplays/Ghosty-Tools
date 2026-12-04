"""Security page: scan, colour-coded results, fixes."""

import subprocess
import sys
from src.gui.dashboard import DashboardCard, PageHeader
from PyQt6.QtWidgets import QHBoxLayout, QMessageBox, QPushButton, QSplitter, QVBoxLayout, QWidget
from PyQt6.QtCore import Qt
from src.core.workers import SecurityScanWorker
from src.utils.helpers import is_admin


class SecurityPageMixin:
    def setup_security_page(self):
        from src.gui.security_view import FindingDetails, ResultsList, SummaryTiles
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 20, 28, 20)
        layout.setSpacing(16)

        header = PageHeader("Security Scan", "Check your PC for security risks, with plain-English fixes.")
        layout.addWidget(header)

        overview = DashboardCard("OVERVIEW")
        self.security_summary = SummaryTiles()
        overview.layout.addWidget(self.security_summary)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.security_scan_btn = QPushButton("Run Security Scan")
        self.security_scan_btn.setFixedHeight(40)
        self.security_scan_btn.setObjectName("PrimaryBtn")
        self.security_scan_btn.clicked.connect(self.run_security_scan)
        actions.addWidget(self.security_scan_btn)
        account_button = QPushButton("Account Management")
        account_button.setFixedHeight(40)
        account_button.setVisible(sys.platform == "win32")
        account_button.clicked.connect(self.show_account_management)
        actions.addWidget(account_button)
        actions.addStretch()
        overview.layout.addLayout(actions)
        layout.addWidget(overview)

        results = DashboardCard("RESULTS")
        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.security_list = ResultsList()
        self.security_list.setMinimumWidth(380)
        self.security_list.itemDoubleClicked.connect(self._on_security_item_action)
        self.security_list.currentItemChanged.connect(lambda *_: self._show_security_details())
        splitter.addWidget(self.security_list)
        self.security_details = FindingDetails()
        self.security_details.setMinimumWidth(300)
        self.security_details.fix_requested.connect(
            lambda: self.security_list.currentItem() and self._on_security_item_action(self.security_list.currentItem()))
        self.security_details.ask_ai_requested.connect(self._ask_ai_about_security)
        splitter.addWidget(self.security_details)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        splitter.setMinimumHeight(420)
        results.layout.addWidget(splitter, 1)
        layout.addWidget(results, 1)
        self.content_stack.addWidget(page)

    def _show_security_details(self):
        from src.core.security_findings import Finding
        item = self.security_list.currentItem()
        data = item.data(Qt.ItemDataRole.UserRole + 1) if item else None
        level = Finding(**data).urgency if data else "grey"
        self.security_details.show_finding(data, level, self.ai_buttons_enabled())

    def run_security_scan(self):
        self.security_list.clear()
        self.security_details.show_finding(None)
        self.security_summary.show_scanning()
        self.security_scan_btn.setEnabled(False)
        self.security_scan_btn.setText("Scanning…")
        self.log_signal.emit("Initializing security scan...", "info")
        self.scan_worker = SecurityScanWorker()
        self.scan_worker.output.connect(self.log_to_terminal)
        self.scan_worker.finished.connect(self._on_security_scan_finished)
        self.scan_worker.start()

    def show_network_guardian(self):
        from src.gui.network_guardian import NetworkGuardianDialog
        if getattr(self, "_network_guardian", None) is None:
            self._network_guardian = NetworkGuardianDialog(self)
        self._network_guardian.show()
        self._network_guardian.raise_()
        self._network_guardian.activateWindow()

    def show_account_management(self, sid=None):
        from src.gui.account_management import AccountManagement
        if not hasattr(self, "_account_management"):
            self._account_management = AccountManagement(self)
        self._account_management.open_account(sid if isinstance(sid, str) else None)

    def _on_security_scan_finished(self, issues, quiet=False):
        self.security_scan_btn.setEnabled(True)
        self.security_scan_btn.setText("Run Security Scan")
        if not issues:
            self.security_summary.show_empty()
            self.security_summary.headline.setText("The scan didn't return any results. Try again, or run Ghosty "
                                                   "as administrator for a fuller check.")
            self.log_signal.emit("Security scan failed or returned no results.", "error")
            return

        from src.core.security_findings import findings_from_report, summary
        findings = findings_from_report(issues, sys.platform)
        levels = self.security_list.show_findings(findings)
        self.security_summary.show_counts(levels)
        self._show_security_details()

        self._session_last_security_findings = [finding.data() for finding in findings]
        self._session_last_security_results = list(issues)
        counts = summary(findings)
        highs = counts["vulnerabilities"]["Critical"] + counts["vulnerabilities"]["High"]
        found = sum(counts["vulnerabilities"].values())
        self.log_signal.emit(f"Security scan completed: {found} finding(s), {counts['passed']} passed, "
                             f"{counts['unavailable']} unavailable. Double-click an item for details.", "success")
        if quiet:  # part of the check-up, which reports for itself
            return
        self.notify_tray("Security Scan Complete",
                         f"{counts['total_checks']} items checked ({highs} high/critical).")
        self.log_activity(f"Security scan: {found} findings, {counts['passed']} checks passed")
        self._refresh_checkup_security()
        self._refresh_dashboard_attention()

    def _on_security_item_action(self, item):
        action_key = item.data(Qt.ItemDataRole.UserRole)
        finding_data = item.data(Qt.ItemDataRole.UserRole + 1)
        if isinstance(action_key, str) and action_key.startswith("account:"):
            self.show_account_management(action_key.partition(":")[2])
            return
        if not action_key:
            if finding_data:
                from src.core.security_findings import Finding, describe
                QMessageBox.information(self, "Finding details", describe(Finding(**finding_data)))
            else:
                QMessageBox.information(self, "No Action", "No quick action is available for this item.")
            return

        if action_key == "tamper_protected":
            QMessageBox.information(
                self, "Tamper Protection is On",
                "Windows Defender Tamper Protection is enabled on this system.\n\n"
                "This prevents PowerShell from modifying Defender settings — "
                "which is actually a good security feature.\n\n"
                "To change real-time protection:\n"
                "  1. Open Windows Security\n"
                "  2. Go to Virus & threat protection settings\n"
                "  3. Toggle Real-time protection manually."
            )
            return

        action_labels = {
            "enable_defender_rt": ("Enable Windows Defender Real-time Protection",
                                   'Set-MpPreference -DisableRealtimeMonitoring $false'),
            "enable_firewall":    ("Enable Windows Firewall on all profiles",
                                   'netsh advfirewall set allprofiles state on'),
            "enable_uac":         ("Enable User Account Control (UAC) — requires restart",
                                   r'Set-ItemProperty -Path "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System" -Name EnableLUA -Value 1'),
            "disable_smbv1":      ("Disable SMBv1 Protocol (recommended, no restart needed)",
                                   'Disable-WindowsOptionalFeature -Online -FeatureName SMB1Protocol -NoRestart'),
            "enable_rdp":         ("Enable Remote Desktop (RDP)",
                                   r'Set-ItemProperty -Path "HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server" -Name fDenyTSConnections -Value 0; '
                                   r'Enable-NetFirewallRule -DisplayGroup "Remote Desktop"'),
            "disable_rdp":        ("Disable Remote Desktop (RDP)",
                                   r'Set-ItemProperty -Path "HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server" -Name fDenyTSConnections -Value 1; '
                                   r'Disable-NetFirewallRule -DisplayGroup "Remote Desktop"'),
            "enable_windows_update": ("Re-enable Automatic Windows Updates",
                                      r'Remove-ItemProperty -Path "HKLM:\SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU" -Name NoAutoUpdate -ErrorAction SilentlyContinue'),
            "disable_guest":      ("Disable Guest Account",
                                   'net user Guest /active:no'),
            "enable_ufw":         ("Enable UFW Firewall",
                                   'ufw enable'),
        }

        if action_key not in action_labels:
            QMessageBox.information(self, "Unknown Action", f"No handler found for action: {action_key}")
            return

        label, cmd = action_labels[action_key]

        if not is_admin():
            QMessageBox.warning(self, "Admin Required",
                                "This action requires administrator privileges.\n"
                                "Please restart GhostyTools as Administrator.")
            return

        details = ""
        if finding_data:
            from src.core.security_findings import Finding, describe
            details = describe(Finding(**finding_data)) + "\n\n"
        reply = QMessageBox.question(self, "Review recommendation",
                                     f"{details}Do you want to:\n\n{label}?\n\n"
                                     "On Windows, Ghosty Tools shows a full preview, creates a recovery snapshot "
                                     "and verifies the result before reporting success.",
                                     QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if reply != QMessageBox.StandardButton.Yes:
            return

        self._execute_security_action(action_key, cmd, label)

    def _execute_security_action(self, action_key, cmd, label):
        if sys.platform == "win32":
            from src.core.recovery.integration import run_operations, security_operations
            self.recovery_controller.submit(lambda: run_operations(label, security_operations(action_key)))
            return
        try:
            result = subprocess.run(cmd.split(), capture_output=True, text=True, timeout=30)
            self.log_signal.emit(result.stdout if result.returncode == 0 else result.stderr,
                                 "success" if result.returncode == 0 else "error")
        except Exception as error:
            QMessageBox.warning(self, "Security action", str(error))
