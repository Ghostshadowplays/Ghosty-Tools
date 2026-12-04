"""Storage page: disk tools, shredder, MBR2GPT and per-OS utilities."""

import json
import logging
import os
import psutil
import sys
from src.gui.dialogs import GameCompatibilityDialog, HostsEditorDialog, TidyDesktopDialog
from src.core.workers import GenericCommandWorker
from PyQt6.QtWidgets import QGridLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout, QWidget
from datetime import datetime
from src.utils.helpers import get_cpu_name, get_os_info
logger = logging.getLogger(__name__)


class StoragePageMixin:
    def setup_advanced_tools_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 20, 28, 20)
        layout.setSpacing(16)
        
        from src.gui.dashboard import PageHeader, DashboardCard
        header = PageHeader("Advanced System Tools", "Access platform-specific utilities and secure file shredding.")
        layout.addWidget(header)
        
        # System Overview Card
        sys_card = DashboardCard("SYSTEM OVERVIEW")
        sys_grid = QGridLayout()
        
        cpu_info = get_cpu_name() or "Unknown"
        cpu_label = QLabel(f"<b>CPU:</b> {cpu_info}")
        sys_grid.addWidget(cpu_label, 0, 0)
        
        mem = psutil.virtual_memory()
        mem_label = QLabel(f"<b>Memory:</b> {mem.total // (1024**3)} GB ({mem.percent}% used)")
        sys_grid.addWidget(mem_label, 0, 1)
        
        os_info = get_os_info()
        os_label = QLabel(f"<b>OS:</b> {os_info['platform']} {os_info['release']}")
        sys_grid.addWidget(os_label, 1, 0)
        
        boot_time = datetime.fromtimestamp(psutil.boot_time()).strftime("%Y-%m-%d %H:%M:%S")
        boot_label = QLabel(f"<b>Boot Time:</b> {boot_time}")
        sys_grid.addWidget(boot_label, 1, 1)
        
        sys_card.layout.addLayout(sys_grid)
        layout.addWidget(sys_card)
        
        # Secure File Shredder Card
        shred_card = DashboardCard("SECURE FILE SHREDDER")
        shred_layout = QVBoxLayout()
        self.shred_path_label = QLabel("No file selected")
        self.shred_path_label.setObjectName("MutedText")
        self.shred_path_label.setWordWrap(True)
        shred_layout.addWidget(self.shred_path_label)
        
        select_file_btn = QPushButton("Select File to Shred")
        select_file_btn.setFixedHeight(35)
        select_file_btn.clicked.connect(self.select_file_to_shred)
        shred_layout.addWidget(select_file_btn)
        
        self.shred_btn = QPushButton("Shred File Permanently")
        self.shred_btn.setFixedHeight(40)
        self.shred_btn.setObjectName("DangerBtn")
        self.shred_btn.setEnabled(False)
        self.shred_btn.clicked.connect(self.run_file_shredder)
        shred_layout.addWidget(self.shred_btn)
        
        shred_card.layout.addLayout(shred_layout)
        layout.addWidget(shred_card)
        
        # Platform Specific Tools Card
        plat_card = DashboardCard(f"{sys.platform.upper()} UTILITIES")
        plat_grid = QGridLayout()
        
        if sys.platform == "win32":
            win_tools = [
                ("WinGet Apps", "winget"), ("Flush DNS", "dns"),
                ("Print Spooler", "spooler"), ("Verify Files", "sfc"),
                ("Hosts Editor", "hosts"), ("Tidy Desktop", "tidy_desktop"),
            ]
            for i, (name, cmd) in enumerate(win_tools):
                btn = QPushButton(name)
                btn.setProperty("searchAliases", "SFC System File Checker Windows integrity" if cmd == "sfc" else cmd)
                btn.setFixedHeight(35)
                btn.clicked.connect(lambda _, c=cmd: self.run_win_tool(c))
                plat_grid.addWidget(btn, i // 2, i % 2)
                
        elif sys.platform == "linux":
            lin_tools = [
                ("UFW Firewall", "ufw"), ("Repositories", "repos"),
                ("System Logs", "logs"), ("Disk Usage", "disk")
            ]
            for i, (name, cmd) in enumerate(lin_tools):
                btn = QPushButton(name)
                btn.setFixedHeight(35)
                btn.clicked.connect(lambda _, c=cmd: self.run_linux_tool(c))
                plat_grid.addWidget(btn, i // 2, i % 2)
                
        elif sys.platform == "darwin":
            mac_tools = [
                ("Homebrew", "brew"), ("Maintenance", "maint"),
                ("SIP Status", "sip"), ("App Residue", "residue")
            ]
            for i, (name, cmd) in enumerate(mac_tools):
                btn = QPushButton(name)
                btn.setFixedHeight(35)
                btn.clicked.connect(lambda _, c=cmd: self.run_macos_tool(c))
                plat_grid.addWidget(btn, i // 2, i % 2)
                
        plat_card.layout.addLayout(plat_grid)
        layout.addWidget(plat_card)
        
        layout.addStretch()
        self.content_stack.addWidget(page)

    def select_file_to_shred(self):
        from PyQt6.QtWidgets import QFileDialog
        file_path, _ = QFileDialog.getOpenFileName(self, "Select File to Shred")
        if file_path:
            self.shred_path_label.setText(file_path)
            self.shred_btn.setEnabled(True)

    def run_file_shredder(self):
        file_path = self.shred_path_label.text()
        if not os.path.isfile(file_path):
            return
        from src.core.file_shredder import FileShredder
        self.shred_btn.setEnabled(False)

        def finished(outcome):
            self.recovery_controller._report(outcome)
            success = "error" not in outcome and outcome.get("value", (False, ""))[0]
            if success:
                self.notify_tray("File removed", f"Overwritten and deleted: {os.path.basename(file_path)}. Physical erasure is not guaranteed.")
                self.log_activity(f"Overwritten and deleted: {os.path.basename(file_path)}")
                if self.shred_path_label.text() == file_path:
                    self.shred_path_label.setText("No file selected")
            self.shred_btn.setEnabled(os.path.isfile(self.shred_path_label.text()))

        self.recovery_controller.submit(lambda: FileShredder.shred(file_path), finished)

    def run_win_tool(self, tool):
        from src.core.platform_tools.windows import WindowsTools
        from src.utils.helpers import is_admin
        
        # Admin check for privileged tools
        if tool in ["gaming", "spooler", "sfc", "hosts"]:
            if not is_admin():
                self.log_signal.emit(f"Administrator privileges required for: {tool}.", "error")
                QMessageBox.warning(
                    self, "Admin Required",
                    f"This tool requires administrator privileges.\n\n"
                    f"Click 'Elevate' in the header bar to restart Ghosty Tools as administrator, "
                    f"then try again."
                )
                return

        if tool == "gaming":
            self.recovery_controller.submit(lambda: WindowsTools.toggle_gaming_mode(True))
        elif tool == "winget":
            self.log_signal.emit("Fetching WinGet apps list... Please wait.", "info")
            def run_winget():
                success, msg = WindowsTools.get_winget_apps()
                self.log_signal.emit(msg, "info")
            import threading
            threading.Thread(target=run_winget, daemon=True).start()
        elif tool == "dns":
            success, msg = WindowsTools.flush_dns()
            self.log_signal.emit(msg, "success" if success else "error")
        elif tool == "spooler":
            self.recovery_controller.submit(WindowsTools.clear_print_spooler)
        elif tool == "sfc":
            self.log_signal.emit("Starting System File Check (Verify Only)... This may take a few minutes.", "info")
            # Run in background to avoid freezing UI
            def run_sfc():
                success, msg = WindowsTools.check_system_files()
                self.log_signal.emit(msg, "info")
            import threading
            threading.Thread(target=run_sfc, daemon=True).start()
        elif tool == "hosts":
            dialog = HostsEditorDialog(self)
            dialog.exec()
        elif tool == "tidy_desktop":
            dialog = TidyDesktopDialog(self)
            dialog.exec()
        elif tool == "game_analyzer":
            dialog = GameCompatibilityDialog(self)
            dialog.exec()

    def run_linux_tool(self, tool):
        from src.core.platform_tools.linux import LinuxTools
        import threading
        if tool == "ufw":
            success, msg = LinuxTools.manage_ufw(True)
            self.log_signal.emit(msg, "info" if success else "error")
        elif tool == "repos":
            success, msg = LinuxTools.manage_repositories("list")
            self.log_signal.emit(msg, "info")
        elif tool == "logs":
            self.log_signal.emit("Fetching system logs...", "info")
            def run_logs():
                success, msg = LinuxTools.get_system_logs()
                self.log_signal.emit(msg, "info")
            threading.Thread(target=run_logs, daemon=True).start()
        elif tool == "disk":
            self.log_signal.emit("Checking disk usage...", "info")
            def run_disk():
                success, msg = LinuxTools.get_disk_usage()
                self.log_signal.emit(msg, "info")
            threading.Thread(target=run_disk, daemon=True).start()

    def run_macos_tool(self, tool):
        from src.core.platform_tools.macos import MacOSTools
        import threading
        if tool == "brew":
            self.log_signal.emit("Updating Homebrew... This may take a while.", "info")
            def run_brew():
                success, msg = MacOSTools.manage_homebrew("update")
                self.log_signal.emit(msg, "info")
            threading.Thread(target=run_brew, daemon=True).start()
        elif tool == "maint":
            self.log_signal.emit("Running macOS maintenance scripts...", "info")
            def run_maint():
                success, msg = MacOSTools.run_maintenance_scripts()
                self.log_signal.emit(msg, "info" if success else "error")
            threading.Thread(target=run_maint, daemon=True).start()
        elif tool == "sip":
            success, msg = MacOSTools.get_sip_status()
            self.log_signal.emit(msg, "info")
        elif tool == "residue":
            results = MacOSTools.scan_app_residue()
            if results:
                msg = "Found potential residue folders:\n" + "\n".join(results)
                self.log_signal.emit(msg, "info")
            else:
                self.log_signal.emit("No app residue folders found.", "info")

    def get_physical_disks(self):
        if sys.platform != 'win32':
            return []
        try:
            from src.utils.helpers import run_command
            ps_command = "Get-PhysicalDisk | Select-Object DeviceID, FriendlyName, Size, MediaType | ConvertTo-Json"
            result = run_command(["powershell", "-NoProfile", "-Command", ps_command])
            if not result.stdout.strip(): return []
            disks = json.loads(result.stdout)
            return disks if isinstance(disks, list) else [disks]
        except Exception as e:
            logger.error(f"Error getting physical disks: {e}")
            return []

    def refresh_disk_list(self):
        if not hasattr(self, 'disk_combo'):
            return
        self.disk_combo.clear()
        try:
            disks = self.get_physical_disks()
            for d in disks:
                if isinstance(d, dict) and 'Size' in d and 'DeviceID' in d:
                    try:
                        size_gb = int(d['Size']) // (1024**3)
                        self.disk_combo.addItem(f"Disk {d['DeviceID']}: {d.get('FriendlyName', 'Unknown')} ({size_gb}GB, {d.get('MediaType', 'Unknown')})", d['DeviceID'])
                    except (ValueError, TypeError) as e:
                        logger.error(f"Error parsing disk size: {e}")
        except Exception as e:
            logger.error(f"Error refreshing disk list: {e}")

    def validate_mbr2gpt(self):
        if not hasattr(self, 'disk_combo'):
            return
        disk_id = self.disk_combo.currentData()
        if disk_id is None: return
        self.log_signal.emit(f"Starting MBR2GPT Validation for Disk {disk_id}...", "info")
        cmd = f"mbr2gpt /validate /disk:{disk_id} /allowfullos"
        self.maint_worker = GenericCommandWorker("MBR2GPT Validate", cmd)
        self.maint_worker.output.connect(self.log_to_terminal)
        self.maint_worker.finished.connect(lambda s, m: self.log_signal.emit(m if m else "Validation finished successfully.", "success" if s else "error"))
        self.maint_worker.start()

    def convert_mbr2gpt(self):
        if not hasattr(self, 'disk_combo'):
            return
        disk_id = self.disk_combo.currentData()
        if disk_id is None: return
        reply = QMessageBox.critical(self, "WARNING", f"Are you sure you want to CONVERT Disk {disk_id} to GPT?\n\nThis is a high-risk operation. Backup your data first!", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if reply == QMessageBox.StandardButton.Yes:
            self.log_signal.emit(f"Starting MBR2GPT Conversion for Disk {disk_id}...", "warning")
            cmd = f"mbr2gpt /convert /disk:{disk_id} /allowfullos"
            self.maint_worker = GenericCommandWorker("MBR2GPT Convert", cmd)
            self.maint_worker.output.connect(self.log_to_terminal)
            self.maint_worker.finished.connect(lambda s, m: self.log_signal.emit((m if m else "Conversion process finished.") + "\nRESTART AND CHANGE BIOS TO UEFI!", "success" if s else "error"))
            self.maint_worker.start()
