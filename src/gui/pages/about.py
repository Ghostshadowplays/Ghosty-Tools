"""Info page: about, system report, diagnostics, logs and app updates."""

import logging
import os
import psutil
import subprocess
import sys
import webbrowser
from src.gui.dashboard import DashboardCard, PageHeader
from PyQt6.QtWidgets import QApplication, QCheckBox, QDialog, QDialogButtonBox, QFormLayout, QGridLayout, QLineEdit, QPlainTextEdit, QHBoxLayout, QLabel, QMessageBox, QProgressBar, QPushButton, QTextEdit, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget
from PyQt6.QtGui import QColor, QFont, QIcon
from PyQt6.QtCore import QTimer, Qt
from src.core.workers import ReleaseInfoWorker, UpdateCheckWorker
from src.gui.dialogs import UpdateDialog
from src.core.update_manager import UpdateWorker
from src.core.release_notes import bundled_release_notes, notes_revision
from datetime import datetime
from src.core.speed_test import display_speed_test_result
from src.utils.helpers import get_config_dir, get_logs_dir
from src.core.update_handoff import launch_windows_update
from src.core import support_handoff
logger = logging.getLogger(__name__)


class AboutPageMixin:
    def setup_about_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 20, 28, 20)
        layout.setSpacing(16)
        
        ver = self.update_manager.current_version
        header = PageHeader(f"Ghosty Tool {ver}", "Professional System Optimization & Security Suite.")
        layout.addWidget(header)

        guide_card = DashboardCard("Help")
        guide_row = QHBoxLayout()
        description = QLabel("Learn how to use Ghosty Tools and what to review before making changes.")
        description.setObjectName("MutedText")
        description.setWordWrap(True)
        guide_row.addWidget(description, 1)
        tour_btn = QPushButton("Take the tour")
        tour_btn.clicked.connect(lambda: self.show_welcome_tour())
        guide_row.addWidget(tour_btn)
        guide_btn = QPushButton("Open User Guide")
        guide_btn.setObjectName("PrimaryBtn")
        guide_btn.clicked.connect(self.show_user_guide)
        guide_row.addWidget(guide_btn)
        guide_card.layout.addLayout(guide_row)
        layout.addWidget(guide_card)

        # Main Info Card
        info_card = DashboardCard("")
        info_card_layout = info_card.layout
        
        logo_label = QLabel()
        icon_path = os.path.join(self.project_root, "images", "ghosty icon.ico")
        brand_logo = os.path.join(self.project_root, "images", "logo.png")
        if os.path.isfile(brand_logo):
            icon_path = brand_logo
        if os.path.exists(icon_path):
            logo_label.setPixmap(QIcon(icon_path).pixmap(96, 96))
            logo_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            logo_label.setContentsMargins(0, 10, 0, 10)
            info_card_layout.addWidget(logo_label)
        
        site_label = QLabel('Official Website: <a href="https://ghostyware.com">ghostyware.com</a>')
        site_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        site_label.setOpenExternalLinks(True)
        self._about_site_label = site_label
        info_card_layout.addWidget(site_label)
        layout.addWidget(info_card)

        # Features Card
        features_card = DashboardCard(f"WHAT'S NEW IN {ver}")
        features_text = QTextEdit()
        features_text.setReadOnly(True)
        features_text.setMinimumHeight(260)
        features_text.setMarkdown(
            bundled_release_notes(ver).partition("\n")[2] or "See the release notes on GitHub for this version."
        )
        features_card.layout.addWidget(features_text)
        layout.addWidget(features_card)

        thanks_label = QLabel(
            'Built by GhostShadow_Plays. Special thanks to '
            '<a href="https://github.com/haywardgg">haywardgg</a>'
            ' — systems admin, vibe coder from Manchester, and founder of a chill coding community '
            'where devs share projects, help each other out, and keep it low-pressure.'
        )
        thanks_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        thanks_label.setOpenExternalLinks(True)
        self._about_thanks_label = thanks_label
        thanks_label.setWordWrap(True)
        thanks_label.setObjectName("MutedText")
        layout.addWidget(thanks_label)

        links_layout = QGridLayout()
        links_layout.setSpacing(8)
        for column in range(2):
            links_layout.setColumnStretch(column, 1)

        github_btn = QPushButton("GitHub")
        github_btn.setFixedHeight(35)
        github_btn.setIcon(QIcon(os.path.join(self.project_root, "images", "GithubLogo.png")))
        github_btn.clicked.connect(lambda _: webbrowser.open("https://github.com/Ghostshadowplays/Ghosty-Tools"))

        twitch_btn = QPushButton("Twitch")
        twitch_btn.setFixedHeight(35)
        twitch_btn.setIcon(QIcon(os.path.join(self.project_root, "images", "twitchlogo.png")))
        twitch_btn.clicked.connect(lambda _: webbrowser.open("https://www.twitch.tv/ghostshadow_plays"))

        ghostyware_discord_btn = QPushButton("GhostyWare Discord")
        ghostyware_discord_btn.setFixedHeight(35)
        ghostyware_discord_btn.setToolTip("Join the official GhostyWare Discord community")
        ghostyware_discord_btn.clicked.connect(lambda _: webbrowser.open("https://discord.gg/YKsAJYx"))

        hayward_discord_btn = QPushButton("haywardgg's Server")
        hayward_discord_btn.setFixedHeight(35)
        hayward_discord_btn.setToolTip("Chill coding community — devs helping devs, no pressure")
        hayward_discord_btn.clicked.connect(lambda _: webbrowser.open("https://discord.gg/UUuafBYMdG"))

        update_btn = QPushButton("Check for Updates")
        update_btn.setFixedHeight(35)
        update_btn.clicked.connect(lambda _: self.check_for_updates(True))

        community_card = DashboardCard("Links and updates")
        links_layout.addWidget(github_btn, 0, 0)
        links_layout.addWidget(twitch_btn, 0, 1)
        links_layout.addWidget(ghostyware_discord_btn, 1, 0)
        links_layout.addWidget(hayward_discord_btn, 1, 1)
        update_btn.setObjectName("PrimaryBtn")
        links_layout.addWidget(update_btn, 2, 0, 1, 2)
        community_card.layout.addLayout(links_layout)
        layout.addWidget(community_card)

        # Secondary actions row
        secondary_layout = QHBoxLayout()
        export_btn = QPushButton("Export System Report")
        export_btn.setFixedHeight(35)
        export_btn.setToolTip("Save a full system snapshot to your Desktop")
        export_btn.clicked.connect(self.export_system_report)

        log_btn = QPushButton("View Logs")
        log_btn.setFixedHeight(35)
        log_btn.setToolTip("Open the in-app log viewer")
        log_btn.clicked.connect(self.show_log_viewer)

        diag_btn = QPushButton("Run Diagnostics")
        diag_btn.setFixedHeight(35)
        diag_btn.clicked.connect(self.run_diagnostics)

        secondary_layout.addWidget(export_btn)
        secondary_layout.addWidget(log_btn)
        secondary_layout.addWidget(diag_btn)
        support_card = DashboardCard("Support tools")
        support_card.layout.addLayout(secondary_layout)
        layout.addWidget(support_card)

        layout.addStretch()
        self.content_stack.addWidget(page)

    def _build_system_report(self):
        """Build and return the full system report as a string."""
        import platform as pf
        import socket as _socket
        W = 62
        SEP = "=" * W
        sub = "-" * W

        def chk(done): return "[YES]" if done else "[ NO]"

        lines = []
        lines.append(SEP)
        lines.append(f"  GhostyTools {self.update_manager.current_version} — Full System Report")
        lines.append(f"  Generated : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        lines.append(SEP)
        support_at = len(lines)          # the [SUPPORT REQUEST] summary goes here once everything is measured
        disk_usage, diag_results, mem_percent = [], [], None

        # ── Session Activity ────────────────────────────────────────────────
        lines.append("")
        lines.append("[SESSION ACTIVITY]")
        lines.append(sub)
        lines.append(f"  {chk(self._session_maintenance_done)} Full System Maintenance (DISM / SFC / GPUpdate)")
        lines.append(f"  {chk(self._session_dns_flushed)}  DNS Cache Flush")
        lines.append(f"  {chk(self._session_deep_clean_done)} Deep Disk Cleanup")
        scan_done = bool(self._session_last_security_results)
        lines.append(f"  {chk(scan_done)} Security Scan")

        if self._session_security_actions:
            lines.append("")
            lines.append("  Security Actions Applied This Session:")
            for a in self._session_security_actions:
                ok = "OK" if a.get("success") else "FAIL"
                lines.append(f"    [{ok}] {a['time']}  {a['label']}")

        # ── Security Scan Results ───────────────────────────────────────────
        if self._session_last_security_results:
            lines.append("")
            lines.append("[SECURITY SCAN RESULTS]")
            lines.append(sub)
            for entry in self._session_last_security_results:
                msg, sev = entry[0], entry[1]
                lines.append(f"  [{sev:<8}] {msg}")
            highs = sum(1 for e in self._session_last_security_results if e[1] in ("Critical", "High"))
            lines.append("")
            lines.append(f"  Total items: {len(self._session_last_security_results)}  |  High/Critical: {highs}")
        else:
            lines.append("")
            lines.append("[SECURITY SCAN RESULTS]")
            lines.append(sub)
            lines.append("  No security scan was performed this session.")

        # ── OS Info ─────────────────────────────────────────────────────────
        lines.append("")
        lines.append("[OS INFO]")
        lines.append(sub)
        lines.append(f"  Platform : {pf.system()} {pf.release()}")
        lines.append(f"  Version  : {pf.version()}")
        lines.append(f"  Machine  : {pf.machine()}")
        lines.append(f"  Node     : {pf.node()}")

        # ── CPU / Memory ────────────────────────────────────────────────────
        lines.append("")
        lines.append("[CPU / MEMORY]")
        lines.append(sub)
        try:
            lines.append(f"  CPU Cores : {psutil.cpu_count(logical=False)} physical, {psutil.cpu_count()} logical")
            lines.append(f"  CPU Usage : {psutil.cpu_percent(interval=0.5):.1f}%")
            mem = psutil.virtual_memory()
            mem_percent = mem.percent
            lines.append(f"  RAM Total : {mem.total // (1024**3)} GB")
            lines.append(f"  RAM Used  : {mem.used // (1024**3)} GB ({mem.percent:.1f}%)")
        except Exception as e:
            lines.append(f"  (Error reading CPU/RAM: {e})")

        # ── Disk Usage ──────────────────────────────────────────────────────
        lines.append("")
        lines.append("[DISK USAGE]")
        lines.append(sub)
        for part in psutil.disk_partitions():
            try:
                usage = psutil.disk_usage(part.mountpoint)
                disk_usage.append((part.mountpoint, usage.percent))
                lines.append(f"  {part.mountpoint:<20}  {usage.used // (1024**3)} / {usage.total // (1024**3)} GB  ({usage.percent:.1f}%)")
            except Exception:
                pass

        # ── Network ─────────────────────────────────────────────────────────
        lines.append("")
        lines.append("[NETWORK]")
        lines.append(sub)
        try:
            lines.append(f"  Hostname : {_socket.gethostname()}")
            lines.append(f"  Local IP : {_socket.gethostbyname(_socket.gethostname())}")
        except Exception:
            pass

        # ── Speed Test History ───────────────────────────────────────────────
        if getattr(self, '_speedtest_history', None):
            lines.append("")
            lines.append("[SPEED TEST HISTORY (last 3)]")
            lines.append(sub)
            for e in self._speedtest_history[:3]:
                display = display_speed_test_result(e['result']).replace("\n", "  ")
                lines.append(f"  {e['time']}  {display}")

        # ── Self-Diagnostics ─────────────────────────────────────────────────
        lines.append("")
        lines.append("[SELF-DIAGNOSTICS]")
        lines.append(sub)
        try:
            diag_results = self.diagnostics.run_all()
            for r in diag_results:
                lines.append(f"  [{r['status']:<7}] {r['name']}: {r['message']}")
        except Exception as e:
            lines.append(f"  (Could not run diagnostics: {e})")

        # ── Recent Activity Log ──────────────────────────────────────────────
        if getattr(self, '_activity_log', None):
            lines.append("")
            lines.append("[RECENT ACTIVITY LOG]")
            lines.append(sub)
            for e in self._activity_log[:15]:
                lines.append(f"  {e['time']}  {e['text']}")

        # ── Footer ───────────────────────────────────────────────────────────
        lines.append("")
        lines.append(SEP)
        lines.append("  Need help? Submit this report to GhostyWare Support:")
        lines.append(f"  {support_handoff.INTAKE_URL}")
        lines.append(SEP)

        # ── Support summary (top of the report; the intake form reads it) ────
        if getattr(self, "_device_model", None) is None:
            self._device_model = support_handoff.device_model()
        specs = f"{pf.system()} {pf.release()} ({pf.machine()})"
        try:
            specs += f", {psutil.cpu_count()} CPU threads, {psutil.virtual_memory().total // (1024**3)} GB RAM"
        except Exception:
            pass
        issues = support_handoff.detect_issues(self._session_last_security_results, disk_usage,
                                               diag_results, mem_percent)
        self._report_facts = {"device": self._device_model, "specs": specs, "issues": issues}
        lines[support_at:support_at] = [""] + support_handoff.support_block(self._device_model, specs, issues)

        return "\n".join(lines)

    def export_system_report(self):
        """Generate, preview, and save a full system report."""
        try:
            report = self._build_system_report()

            # Save to Desktop
            desktop = os.path.join(os.path.expanduser("~"), "Desktop")
            filename = f"GhostyTools_Report_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
            out_path = os.path.join(desktop, filename)
            with open(out_path, 'w', encoding='utf-8') as f:
                f.write(report)

            self.log_signal.emit(f"System report saved: {out_path}", "success")
            self.log_activity("Exported system report")
            self.notify_tray("Report Exported", f"Saved to Desktop: {filename}")

            # Show preview dialog
            self._show_report_dialog(report, out_path)

        except Exception as e:
            self.log_signal.emit(f"Failed to export report: {e}", "error")

    def _show_report_dialog(self, report_text, saved_path):
        """Show the system report in a preview dialog with copy / submit options."""
        dlg = QDialog(self)
        dlg.setWindowTitle("GhostyTools — Full System Report")
        dlg.setMinimumSize(700, 540)
        dlg.setStyleSheet("background-color: #16161a; color: #d4d4d4;")
        vbox = QVBoxLayout(dlg)
        vbox.setSpacing(10)

        title = QLabel("Full System Report")
        title.setFont(QFont("Segoe UI", 13, QFont.Weight.Bold))
        title.setStyleSheet("color: #4158D0;")
        vbox.addWidget(title)

        saved_lbl = QLabel(f"Saved to: {saved_path}")
        saved_lbl.setStyleSheet("color: #6a9955; font-size: 11px;")
        vbox.addWidget(saved_lbl)

        text_box = QTextEdit()
        text_box.setReadOnly(True)
        text_box.setPlainText(report_text)
        text_box.setStyleSheet(
            "QTextEdit { background-color: #0d0d0f; color: #c8c8c8; border: 1px solid #2a2a30; "
            "border-radius: 6px; font-family: Consolas, monospace; font-size: 11px; padding: 6px; }"
        )
        vbox.addWidget(text_box)

        btn_row = QHBoxLayout()

        copy_btn = QPushButton("Copy to Clipboard")
        copy_btn.setFixedHeight(34)
        copy_btn.setStyleSheet(
            "QPushButton { background-color: #1e1e28; border: 1px solid #333; border-radius: 6px; "
            "color: #d4d4d4; padding: 0 14px; } QPushButton:hover { background-color: #28283a; }"
        )
        copy_btn.clicked.connect(lambda: (
            QApplication.clipboard().setText(report_text),
            copy_btn.setText("Copied!")
        ))

        submit_btn = QPushButton("Submit to GhostyWare Support")
        submit_btn.setFixedHeight(34)
        submit_btn.setStyleSheet(
            "QPushButton { background-color: #4158D0; border: none; border-radius: 6px; "
            "color: white; font-weight: bold; padding: 0 14px; } QPushButton:hover { background-color: #4b6de3; }"
        )
        def _submit_to_support():
            if self.submit_to_support(report_text, dlg):
                submit_btn.setText("Form opened - check it, then sign")
                QTimer.singleShot(5000, lambda: submit_btn.setText("Submit to GhostyWare Support"))
        submit_btn.clicked.connect(_submit_to_support)

        close_btn = QPushButton("Close")
        close_btn.setFixedHeight(34)
        close_btn.setStyleSheet(
            "QPushButton { background-color: #1e1e28; border: 1px solid #333; border-radius: 6px; "
            "color: #d4d4d4; padding: 0 14px; } QPushButton:hover { background-color: #28283a; }"
        )
        close_btn.clicked.connect(dlg.accept)

        btn_row.addWidget(copy_btn)
        btn_row.addWidget(submit_btn)
        btn_row.addStretch()
        btn_row.addWidget(close_btn)
        vbox.addLayout(btn_row)

        dlg.exec()

    def submit_to_support(self, report_text, parent=None):
        """Ask for contact details, then open the GhostyWare intake form already filled in.
        The full report goes on the clipboard; the form attaches it when the user pastes."""
        saved = self._app_settings.get("support_contact") or {}
        ask = QDialog(parent or self)
        ask.setWindowTitle("Submit to GhostyWare Support")
        ask.setMinimumWidth(460)
        form = QFormLayout(ask)
        intro = QLabel("These details fill in the GhostyWare repair form. You'll still review "
                       "everything and sign the form yourself before it's sent.")
        intro.setWordWrap(True)
        form.addRow(intro)
        name_edit = QLineEdit(saved.get("name", ""))
        phone_edit = QLineEdit(saved.get("phone", ""))
        email_edit = QLineEdit(saved.get("email", ""))
        problem_edit = QPlainTextEdit()
        problem_edit.setPlaceholderText("What's going wrong? e.g. \"Laptop is slow and keeps freezing since an update\"")
        problem_edit.setFixedHeight(90)
        remember = QCheckBox("Remember my contact details on this PC")
        remember.setChecked(bool(saved))
        form.addRow("Your name", name_edit)
        form.addRow("Phone", phone_edit)
        form.addRow("Email", email_edit)
        form.addRow("Problem", problem_edit)
        form.addRow(remember)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Open Repair Form")
        buttons.accepted.connect(ask.accept)
        buttons.rejected.connect(ask.reject)
        form.addRow(buttons)
        if ask.exec() != QDialog.DialogCode.Accepted:
            return False

        contact = {"name": name_edit.text().strip(), "phone": phone_edit.text().strip(),
                   "email": email_edit.text().strip()}
        if remember.isChecked():
            self._app_settings["support_contact"] = contact
        else:
            self._app_settings.pop("support_contact", None)
        self._save_json(self.settings_path, self._app_settings)

        facts = getattr(self, "_report_facts", None) or {}
        payload = support_handoff.build_payload(
            problem=problem_edit.toPlainText(), device=facts.get("device", ""),
            specs=facts.get("specs", ""), issues=facts.get("issues", []),
            tool_version=getattr(self.update_manager, "current_version", ""), **contact)
        QApplication.clipboard().setText(report_text)
        webbrowser.open(support_handoff.handoff_url(payload))
        self.log_activity("Opened GhostyWare repair form")
        return True

    def show_welcome_tour(self, first_launch=False):
        from src.gui.welcome import WelcomeTour
        tour = WelcomeTour(self, offer_shortcut=first_launch)
        self.colour_links(tour)
        tour.exec()
        self._app_settings["welcome_seen"] = True
        if first_launch:
            self._app_settings["shortcut_prompted"] = True
        self._save_json(self.settings_path, self._app_settings)
        if tour.wants_shortcut:
            self._create_desktop_shortcut()
        if tour.choice == "checkup":
            self.switch_page(0)
            self.run_checkup()

    def show_user_guide(self):
        from src.gui.user_guide import UserGuide

        if not hasattr(self, "_user_guide"):
            self._user_guide = UserGuide(self)
        self._user_guide.show()
        self._user_guide.raise_()
        self._user_guide.activateWindow()
        self._user_guide.focus_search()

    def show_log_viewer(self):
        from src.gui.log_viewer import LogViewer
        if not hasattr(self, "_log_viewer"):
            self._log_viewer = LogViewer(self, get_logs_dir())
        self._log_viewer.show()
        self._log_viewer.raise_()
        self._log_viewer.activateWindow()
        self._log_viewer.refresh()

    def run_diagnostics(self):
        """Runs self-diagnostics and shows results."""
        self.log_signal.emit("Running self-diagnostics...", "info")
        results = self.diagnostics.run_all()
        
        dlg = QDialog(self)
        dlg.setWindowTitle("Ghosty Tools - Self-Diagnostics")
        dlg.setMinimumSize(600, 450)
        vbox = QVBoxLayout(dlg)
        
        title = QLabel("Diagnostics Results")
        title.setFont(QFont("Segoe UI", 14, QFont.Weight.Bold))
        vbox.addWidget(title)
        
        table = QTreeWidget()
        table.setHeaderLabels(["Check", "Status", "Message"])
        table.setColumnWidth(0, 150)
        table.setColumnWidth(1, 80)
        
        for res in results:
            item = QTreeWidgetItem([res["name"], res["status"], res["message"]])
            if res["status"] == "PASS":
                item.setForeground(1, QColor("#2ecc71"))
            elif res["status"] == "FAIL":
                item.setForeground(1, QColor("#e74c3c"))
            elif res["status"] == "WARNING":
                item.setForeground(1, QColor("#f39c12"))
            table.addTopLevelItem(item)
            
        vbox.addWidget(table)
        
        btn_layout = QHBoxLayout()
        open_log_btn = QPushButton("Open Detailed Log")
        open_log_btn.clicked.connect(lambda: self.open_logs_folder())
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(dlg.accept)
        btn_layout.addWidget(open_log_btn)
        btn_layout.addStretch()
        btn_layout.addWidget(close_btn)
        vbox.addLayout(btn_layout)
        
        self.log_signal.emit("Diagnostics complete. Detailed log saved to logs folder.", "success")
        dlg.exec()

    def open_logs_folder(self):
        """Opens the platform-specific logs folder."""
        logs_dir = get_logs_dir()
        if sys.platform == 'win32':
            os.startfile(logs_dir)
        elif sys.platform == 'darwin':
            subprocess.Popen(["open", logs_dir])
        else:
            subprocess.Popen(["xdg-open", logs_dir])

    def show_system_report(self):
        from src.core.automation import Automation
        self.report_display.show()
        self.automation_status.setText("Status: Generating Report...")
        
        # In a real app we might want to use a worker, but let's stick to the current logic for now
        report = Automation.generate_system_report()
        self.report_display.setText(report)
        
        self.automation_status.setText("Status: Report Generated")

    def check_for_whats_new(self):
        """Shows a one-time 'What's New' popup after an update."""
        version = self.update_manager.current_version
        local_notes = bundled_release_notes(version)
        if local_notes:
            if self.update_manager.get_last_seen_notes_revision() != notes_revision(version):
                self._on_release_info_ready({"body": local_notes})
            return
        last_version = self.update_manager.get_last_seen_version()
        
        # If we have a stored version and it's different from current, we just updated
        if last_version and last_version != self.update_manager.current_version:
            self.release_info_worker = ReleaseInfoWorker(self.update_manager)
            self.release_info_worker.finished.connect(self._on_release_info_ready)
            self.release_info_worker.start()
            
        if not last_version:
            self.update_manager.acknowledge_current_version()

    def _on_release_info_ready(self, release_info):
        notes = bundled_release_notes(self.update_manager.current_version)
        if not notes:
            notes = release_info.get("body", "No release notes available.") if release_info else "Check GitHub for full release notes."
        
        # Custom dialog for better formatting of release notes
        dlg = QDialog(self)
        dlg.setWindowTitle(f"What's New in {self.update_manager.current_version}")
        dlg.resize(660, 580)
        dlg.setMinimumSize(500, 400)
        vbox = QVBoxLayout(dlg)
        
        title = QLabel(f"What's New in {self.update_manager.current_version}")
        title.setObjectName("PageTitle")
        vbox.addWidget(title)
        
        caption = QLabel("A new Ghosty workspace, your system in one place, and smoother updates.")
        caption.setObjectName("MutedText")
        caption.setWordWrap(True)
        vbox.addWidget(caption)
        
        notes_area = QTextEdit()
        notes_area.setReadOnly(True)
        notes_area.setMarkdown(notes.partition("\n")[2] if notes.startswith("# ") else notes)
        vbox.addWidget(notes_area)
        
        btn = QPushButton("Got it!")
        btn.setMinimumHeight(40)
        btn.setObjectName("PrimaryBtn")
        btn.clicked.connect(dlg.accept)
        vbox.addWidget(btn)
        self.colour_links(dlg)
        
        dlg.exec()
        self.update_manager.acknowledge_current_version()

    def check_for_updates(self, manual=False):
        self.update_check_worker = UpdateCheckWorker(self.update_manager)
        self.update_check_worker.finished.connect(lambda info: self._on_update_check_finished(info, manual))
        self.update_check_worker.start()

    def _on_update_check_finished(self, update_info, manual):
        if not update_info:
            if manual: self.log_signal.emit("Update check failed.", "warning")
            return
            
        self._latest_update_info = update_info
        self.refresh_system_alerts()
        if update_info.get("available"):
            # Update available: show Banner
            latest_v = update_info.get('latest_version', 'v8.0.0')
            date_str = datetime.now().strftime("%d %b %Y")
            msg = f"Update available · {latest_v} · {date_str}"
            self.update_banner.msg_label.setText(msg)
            self.update_banner.show()
            
            # Also update legacy button if it exists
            if hasattr(self, "update_status_btn"):
                self.update_status_btn.setText("Update available")
                self.update_status_btn.setEnabled(True)
                self.update_status_btn.setStyleSheet("color: #e74c3c; font-size: 11px;")
            
            if manual:
                self.log_signal.emit(f"Update {latest_v} available.", "info")
                self.show_update_details()
        else:
            self.update_banner.hide()
            # Fully updated: show green text and disable click
            if hasattr(self, "update_status_btn"):
                self.update_status_btn.setText("Fully updated")
                self.update_status_btn.setEnabled(False)
                self.update_status_btn.setStyleSheet("color: #2ecc71; font-size: 11px;")
            if manual:
                self.log_signal.emit("You are already using the latest version.", "success")

    def show_update_details(self):
        if not self._latest_update_info:
            return
            
        dialog = UpdateDialog(self._latest_update_info, self)
        dialog.update_btn.clicked.connect(lambda: self.start_update_download(self._latest_update_info, dialog))
        dialog.exec()

    def on_update_status_clicked(self):
        if self._latest_update_info and self._latest_update_info.get("available"):
            # Safety check for source installations
            if not getattr(sys, 'frozen', False):
                msg = ("You are running from source code. Automatic updates are optimized for the packaged (.exe) version.\n\n"
                       "Do you want to open the GitHub releases page to download the latest version manually?")
                res = QMessageBox.question(self, "Update Source Code?", msg,
                                         QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No | QMessageBox.StandardButton.Cancel)
                
                if res == QMessageBox.StandardButton.Yes:
                    webbrowser.open(self._latest_update_info.get("download_url", "https://github.com/Ghostshadowplays/Ghosty-Tools/releases"))
                    return
                elif res == QMessageBox.StandardButton.Cancel:
                    return
                # If No, we proceed to download but apply_update will handle it safely
            
            self.start_update_download(self._latest_update_info)
        else:
            # If clicked when no update, trigger a quick re-check
            self.check_for_updates(True)

    def start_update_download(self, update_info, existing_dialog=None):
        # Find the EXE asset if available
        download_url = None
        for asset in update_info.get("assets", []):
            if asset["name"].lower().endswith(".exe") and "updater" not in asset["name"].lower():
                download_url = asset["browser_download_url"]
                break
        
        if not download_url:
            self.log_signal.emit("No executable asset found in the latest release. Opening GitHub releases page...", "warning")
            webbrowser.open(update_info.get("html_url", "https://github.com/Ghostshadowplays/Ghosty-Tools/releases"))
            if existing_dialog: existing_dialog.reject()
            return
        
        # Use %LOCALAPPDATA%\GhostyTools\update\GhostyTools_new.exe as requested
        local_app_data = os.environ.get('LOCALAPPDATA', os.environ.get('APPDATA', get_config_dir()))
        update_dir = os.path.join(local_app_data, "GhostyTools", "update")
        os.makedirs(update_dir, exist_ok=True)
        target_path = os.path.join(update_dir, "GhostyTools_new.exe")
        
        if existing_dialog:
            self.update_dialog = existing_dialog
            self.update_dialog.set_status("Initializing update...")
        else:
            self.update_dialog = QDialog(self)
            self.update_dialog.setWindowTitle("Ghosty Tools Update")
            self.update_dialog.setFixedSize(400, 150)
            vbox = QVBoxLayout(self.update_dialog)
            
            self.update_status_label = QLabel("Initializing update...")
            self.update_status_label.setWordWrap(True)
            vbox.addWidget(self.update_status_label)
            
            self.update_progress = QProgressBar()
            vbox.addWidget(self.update_progress)
        
        # Determine if we should look for delta
        delta_url = None
        # Logic to find delta asset if available...
        
        self.update_worker = UpdateWorker(download_url, target_path, delta_url)
        
        if hasattr(self.update_dialog, "set_status"):
            self.update_worker.status.connect(self.update_dialog.set_status)
        else:
            self.update_worker.status.connect(self.update_status_label.setText)
            
        if hasattr(self.update_dialog, "set_progress"):
            self.update_worker.progress.connect(self.update_dialog.set_progress)
        else:
            self.update_worker.progress.connect(self.update_progress.setValue)
            
        self.update_worker.finished.connect(self._on_update_download_finished)
        
        self.log_signal.emit(f"Starting update process...", "info")
        self.update_worker.start()
        
        if not existing_dialog:
            self.update_dialog.exec()

    def _on_update_download_finished(self, success, result):
        self.update_dialog.close()
        if success:
            self.log_signal.emit(f"Update prepared: {result}", "success")
            
            res = QMessageBox.question(self, "Restart Required", 
                                     "The update has been downloaded and is ready to be applied.\n\n"
                                     "Do you want to restart now to apply the update?",
                                     QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            
            if res == QMessageBox.StandardButton.Yes:
                # Backup before applying
                self.update_manager.backup_current_binary()
                self.apply_update(result)
        else:
            self.log_signal.emit(f"Update failed: {result}", "error")
            QMessageBox.critical(self, "Update Error", f"Failed to complete update: {result}")

    def apply_update(self, new_file):
        is_frozen = getattr(sys, 'frozen', False)
        current_file = sys.executable if is_frozen else os.path.abspath(sys.argv[0])
        
        # Critical Safety: Don't overwrite .py files with downloaded updates (usually .exe)
        if not is_frozen and current_file.lower().endswith(".py"):
            self.log_signal.emit(f"Update downloaded to {new_file}. Manual update required for source installations.", "warning")
            QMessageBox.information(self, "Update Downloaded", 
                                   f"The update has been downloaded to:\n{new_file}\n\n"
                                   "Since you are running from source, please replace your files manually or run the new version directly.\n"
                                   "The source files will not be automatically overwritten to prevent data loss.")
            # Open the folder containing the new file
            try:
                subprocess.Popen(["explorer", "/select,", os.path.normpath(new_file)])
            except Exception:
                pass
            return

        # Automatic update for Windows EXE
        if is_frozen and sys.platform == 'win32':
            if not new_file.lower().endswith(".exe"):
                QMessageBox.warning(self, "Update Error", "The downloaded update is not an executable file. Please update manually.")
                return

            try:
                handoff = launch_windows_update(new_file, current_file)
                self._update_process = handoff.process
                self.log_signal.emit(f"Updater prepared. Update log: {handoff.log_path}", "info")
                QApplication.quit()
                os._exit(0)
            except Exception as e:
                logger.error(f"Failed to launch update helper: {e}")
                QMessageBox.warning(
                    self, "Update Error",
                    f"Could not start the update: {e}\n\nThe current version is still installed.",
                )
        
        elif is_frozen and (sys.platform == 'linux' or sys.platform == 'darwin'):
            # Basic support for Linux/macOS binary replacement
            script_path = os.path.join(os.path.dirname(new_file), "apply_update.sh")
            current_pid = os.getpid()
            
            sh_content = f"""#!/bin/bash
echo "Waiting for Ghosty Tools (PID {current_pid}) to close..."
while kill -0 {current_pid} 2>/dev/null; do
    sleep 1
done

echo "Applying update..."
cp -f "{new_file}" "{current_file}"
if [ $? -eq 0 ]; then
    echo "Update successful. Restarting..."
    chmod +x "{current_file}"
    "{current_file}" &
else
    echo "Update failed. Please check permissions."
    read -p "Press enter to exit"
fi
rm -- "$0"
"""
            try:
                with open(script_path, "w") as f:
                    f.write(sh_content)
                os.chmod(script_path, 0o755)
                
                subprocess.Popen(["/bin/bash", script_path], close_fds=True)
                QApplication.quit()
                os._exit(0)
            except Exception as e:
                logger.error(f"Failed to launch update script: {e}")
                QMessageBox.warning(self, "Update Error", f"Failed to start automatic update: {e}\n\nPlease update manually.")
        else:
            QMessageBox.information(self, "Update Downloaded", 
                                   f"The update has been downloaded to:\n{new_file}\n\n"
                                   "Please replace the existing file manually to complete the update.")
