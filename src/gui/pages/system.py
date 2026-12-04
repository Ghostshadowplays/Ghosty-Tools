"""System page: maintenance, Windows/macOS/Linux updates, restore points."""

import logging
import subprocess
import sys
import threading
from src.core.workers import BackgroundHealthAgent, MaintenanceWorker
from src.gui.dashboard import DashboardCard, PageHeader
from PyQt6.QtWidgets import QComboBox, QGridLayout, QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout, QWidget
from PyQt6.QtCore import QTimer
from src.utils.helpers import is_admin
CREATE_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
logger = logging.getLogger(__name__)


class SystemPageMixin:
    def setup_maintenance_page(self):
        page = QWidget()
        page.setObjectName("SystemPage")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 20, 28, 20)
        layout.setSpacing(16)

        header = PageHeader("Maintenance & Repairs", "Keep your system running smoothly with repair and optimization tools.")
        layout.addWidget(header)
        if sys.platform == "win32":
            layout.addWidget(self._make_admin_notice())

        # Core Maintenance Card
        maint_card = DashboardCard("CORE MAINTENANCE")
        maint_grid = QGridLayout()
        maint_grid.setSpacing(8)
        maint_grid.setColumnStretch(0, 1)
        maint_grid.setColumnStretch(1, 1)

        maint_btn = QPushButton("Full System Maintenance")
        maint_btn.setObjectName("PrimaryBtn")
        maint_btn.setMinimumHeight(38)
        maint_btn.clicked.connect(self.run_system_maintenance)
        maint_grid.addWidget(maint_btn, 0, 0)

        dns_btn = QPushButton("Flush DNS Cache")
        dns_btn.setMinimumHeight(38)
        dns_btn.clicked.connect(self.flush_dns)
        maint_grid.addWidget(dns_btn, 0, 1)

        if sys.platform == "win32":
            cleanup_btn = QPushButton("Run Quick Cleanup")
            cleanup_btn.setMinimumHeight(38)
            cleanup_btn.clicked.connect(self.run_disk_cleanup)
            maint_grid.addWidget(cleanup_btn, 1, 0)

            restore_btn = QPushButton("Create Restore Point")
            restore_btn.setMinimumHeight(38)
            restore_btn.clicked.connect(self.create_restore_point)
            maint_grid.addWidget(restore_btn, 1, 1)

        maint_card.layout.addLayout(maint_grid)
        layout.addWidget(maint_card)

        # Updates Card
        update_card = DashboardCard("SYSTEM UPDATES")
        update_actions = QHBoxLayout()
        update_actions.setSpacing(8)
        self.update_status = QLabel("Status: Idle")
        self.update_status.setObjectName("MutedText")
        self.update_status.setWordWrap(True)
        update_card.layout.addWidget(self.update_status)

        self.system_update_status_signal.connect(self.update_status.setText)
        if sys.platform in ("win32", "darwin") or self.pkg_manager == "apt":
            check_update_btn = QPushButton("Check for Updates")
            check_update_btn.setMinimumHeight(38)
            check_update_btn.clicked.connect(self.check_system_updates)
            update_actions.addWidget(check_update_btn, 1)
        else:
            self.update_status.setText("Use your distribution’s package manager to check for system updates.")

        if sys.platform == "win32":
            install_update_btn = QPushButton("Install Updates")
            install_update_btn.setMinimumHeight(38)
            install_update_btn.clicked.connect(self.install_windows_updates)
            update_actions.addWidget(install_update_btn, 1)
        elif sys.platform == "darwin":
            note = QLabel("Install macOS updates in System Settings → General → Software Update.")
            note.setObjectName("MutedText")
            note.setWordWrap(True)
            update_card.layout.addWidget(note)
        elif self.pkg_manager == "apt":
            review_update_btn = QPushButton("Review APT Maintenance")
            review_update_btn.setMinimumHeight(38)
            review_update_btn.clicked.connect(self.run_system_maintenance)
            update_actions.addWidget(review_update_btn, 1)

        update_card.layout.addLayout(update_actions)
        layout.addWidget(update_card)

        if sys.platform == 'win32':
            # Advanced Disk Tools Card
            disk_card = DashboardCard("ADVANCED DISK TOOLS")

            disk_selection_layout = QHBoxLayout()
            disk_selection_layout.setSpacing(8)
            disk_selection_layout.addWidget(QLabel("Select Disk:"))
            self.disk_combo = QComboBox()
            self.disk_combo.setMinimumHeight(38)
            disk_selection_layout.addWidget(self.disk_combo, 1)
            refresh_disks_btn = QPushButton("Refresh List")
            refresh_disks_btn.setMinimumHeight(38)
            refresh_disks_btn.clicked.connect(self.refresh_disk_list)
            disk_selection_layout.addWidget(refresh_disks_btn)
            disk_card.layout.addLayout(disk_selection_layout)

            mbr2gpt_btn_layout = QHBoxLayout()
            mbr2gpt_btn_layout.setSpacing(8)
            validate_mbr2gpt_btn = QPushButton("1. Validate for GPT")
            validate_mbr2gpt_btn.setMinimumHeight(38)
            validate_mbr2gpt_btn.clicked.connect(self.validate_mbr2gpt)
            convert_mbr2gpt_btn = QPushButton("2. Convert to GPT")
            convert_mbr2gpt_btn.setObjectName("SystemDiskConversion")
            convert_mbr2gpt_btn.setMinimumHeight(38)
            convert_mbr2gpt_btn.clicked.connect(self.convert_mbr2gpt)
            mbr2gpt_btn_layout.addWidget(validate_mbr2gpt_btn, 1)
            mbr2gpt_btn_layout.addWidget(convert_mbr2gpt_btn, 1)
            disk_card.layout.addLayout(mbr2gpt_btn_layout)

            layout.addWidget(disk_card)

        layout.addStretch()
        self.content_stack.addWidget(page)
        self.refresh_disk_list()

    def run_system_maintenance(self):
        """Open the Full System Maintenance window (one session at a time)."""
        from src.core.maintenance import build_plan
        from src.gui.maintenance_window import MaintenanceWindow
        existing = getattr(self, "maintenance_window", None)
        if existing is not None and (existing.running or existing.isVisible()):
            existing.show()
            existing.raise_()
            existing.activateWindow()
            return
        reduced = bool(getattr(self, "_app_settings", {}).get("reduce_animations", False))
        self.maintenance_window = MaintenanceWindow(self, build_plan(sys.platform, self.system_drive), reduced)
        self.maintenance_window.reduce_motion.setChecked(reduced)
        self.maintenance_window.start_requested.connect(self._start_system_maintenance)
        self.maintenance_window.show()

    def _start_system_maintenance(self, options):
        from src.core.maintenance import build_plan, plan_requires_admin, select_steps
        if getattr(self, "maint_thread", None) is not None and self.maint_thread.isRunning():
            QMessageBox.information(self, "Maintenance", "Maintenance is already running.")
            return
        steps = select_steps(build_plan(sys.platform, self.system_drive), options)
        if plan_requires_admin(steps) and not is_admin():
            # Without elevation Windows refuses nearly every step; never start a run that can only fail.
            window = getattr(self, "maintenance_window", None)
            if window is not None:
                window._ask_to_elevate()
            return
        self.log_signal.emit(f"Starting Full System Maintenance ({len(steps)} steps)...", "info")
        self.maint_thread = MaintenanceWorker(self.system_drive, False, plan=steps)
        self.maint_thread.output.connect(self.log_to_terminal)
        self.maint_thread.finished.connect(self._on_maintenance_finished)
        self.maint_thread.phase_changed.connect(
            lambda title: self.log_signal.emit(f"[Maintenance] {title}", "info"))
        self.maintenance_window.attach(self.maint_thread, steps)
        self.maint_thread.start()

        # Start background health monitor alongside maintenance
        self._health_agent = BackgroundHealthAgent(interval_sec=30)
        self._health_agent.alert.connect(self.log_to_terminal)
        self._health_agent.start()

    def _on_maintenance_finished(self, res):
        summary = getattr(getattr(self, "maint_thread", None), "summary", None) or {}
        self._session_maintenance_done = summary.get("outcome") in {"Successfully completed", "Completed with warnings"}
        # Stop health monitor
        if hasattr(self, '_health_agent') and self._health_agent is not None:
            self._health_agent.stop()
            self._health_agent = None
        self._last_maintenance_results = getattr(self, "maintenance_window", None)
        self._refresh_dashboard_attention()
        success = summary.get("outcome") == "Successfully completed"
        self.log_signal.emit(res, "success" if success else "warning")
        QTimer.singleShot(2000, self.progress_bar.hide)
        self.notify_tray("Maintenance " + summary.get("outcome", "finished"), res[:120])
        self.log_activity("Full system maintenance: " + summary.get("outcome", "finished"))
        window = getattr(self, "maintenance_window", None)
        if window is None or not window.isVisible():
            QMessageBox.information(self, "Maintenance", res)

    def check_system_updates(self):
        if sys.platform == "win32":
            target = self._update_check_thread
        elif sys.platform == "darwin":
            target = self._macos_update_check_thread
        elif self.pkg_manager == "apt":
            target = self._linux_update_check_thread
        else:
            self.log_signal.emit("Use your distribution’s package manager to check for updates.", "info")
            return
        self.update_status.setText("Status: Checking…")
        threading.Thread(target=target, daemon=True).start()

    def _update_check_thread(self):
        try:
            import win32com.client
            # Initialize COM in this thread
            import pythoncom
            pythoncom.CoInitialize()
            
            update_session = win32com.client.Dispatch("Microsoft.Update.Session")
            update_searcher = update_session.CreateUpdateSearcher()
            
            # Search for uninstalled software updates
            search_result = update_searcher.Search("IsInstalled=0 and Type='Software'")
            count = search_result.Updates.Count
            
            self.system_update_status_signal.emit(f"Status: {count} updates available")
            if count > 0:
                self.log_signal.emit(f"Windows Update check finished: {count} updates available.", "info")
            else:
                self.log_signal.emit("Windows is up to date.", "success")
        except Exception as e:
            logger.error(f"Error checking Windows Updates: {e}")
            # Fallback to a simpler method if win32com fails or is not installed
            try:
                cmd = "(New-Object -ComObject Microsoft.Update.Session).CreateUpdateSearcher().Search('IsInstalled=0 and Type=''Software''').Updates.Count"
                res = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000))
                if res.returncode == 0:
                    count = int(res.stdout.strip() or 0)
                    self.system_update_status_signal.emit(f"Status: {count} updates available")
                    self.log_signal.emit(f"Windows Update check finished: {count} updates available.", "info")
                else:
                    raise Exception(res.stderr)
            except Exception as e2:
                logger.error(f"Fallback update check failed: {e2}")
                self.system_update_status_signal.emit("Status: Check failed")
                self.log_signal.emit(f"Windows Update check failed: {e}", "error")
        finally:
            try:
                pythoncom.CoUninitialize()
            except:
                pass

    def _linux_update_check_thread(self):
        from src.utils.helpers import run_command

        result = run_command(["apt", "list", "--upgradable"])
        if result.returncode != 0:
            self.system_update_status_signal.emit("Status: Check failed")
            self.log_signal.emit(result.stderr.strip() or "APT update check failed.", "error")
            return
        count = sum("/" in line for line in result.stdout.splitlines())
        self.system_update_status_signal.emit(f"Status: {count} updates found")
        self.log_signal.emit(f"APT lists {count} available updates from its local package index.", "info")

    def _macos_update_check_thread(self):
        from src.utils.helpers import run_command

        result = run_command(["/usr/sbin/softwareupdate", "--list"], timeout=120)
        if result.returncode != 0:
            self.system_update_status_signal.emit("Status: Check failed")
            self.log_signal.emit(result.stderr.strip() or "macOS Software Update check failed.", "error")
            return
        self.system_update_status_signal.emit("Status: Check complete · see Activity log")
        output = "\n".join(part.strip() for part in (result.stdout, result.stderr) if part.strip())
        self.log_signal.emit(output or "macOS Software Update returned no details.", "info")

    def install_windows_updates(self):
        if sys.platform == "win32":
            self.log_signal.emit("Initiating Windows Update installation (GUI)...", "info")
            subprocess.run(["control", "update"], shell=False, creationflags=CREATE_NO_WINDOW)

    def create_restore_point(self):
        self.log_signal.emit("Creating System Restore Point...", "info")
        try:
            cmd = 'Checkpoint-Computer -Description "GhostyTool Restore Point" -RestorePointType "MODIFY_SETTINGS"'
            subprocess.run(["powershell", "-NoProfile", "-Command", cmd], shell=False, check=True, creationflags=CREATE_NO_WINDOW)
            self.log_signal.emit("System Restore Point created successfully.", "success")
            QMessageBox.information(self, "Restore Point", "System Restore Point created successfully.")
        except Exception as e:
            logger.error(f"Error creating restore point: {e}")
            self.log_signal.emit(f"Failed to create System Restore Point: {e}", "error")
            QMessageBox.critical(self, "Error", f"Failed to create restore point: {e}")
