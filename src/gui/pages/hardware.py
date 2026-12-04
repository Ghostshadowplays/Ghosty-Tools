"""Hardware page: sensors, LibreHardwareMonitor setup, disk health."""

import os
import psutil
import shutil
import subprocess
import sys
import threading
from src.gui.dashboard import DashboardCard, PageHeader
from src.core.workers import GenericCommandWorker, MonitoringSetupWorker, SensorWorker
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QMessageBox, QPushButton, QTextEdit, QVBoxLayout, QWidget
from PyQt6.QtCore import QTimer, Qt
from src.core.gpu_telemetry import percentage
CREATE_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


class HardwarePageMixin:
    def update_sensor_panel(self):
        if hasattr(self, "sensor_worker") and self.sensor_worker.isRunning():
            return
        self.sensor_worker = SensorWorker(self.gpu_sampler)
        self.sensor_worker.finished.connect(self._on_sensors_ready)
        self.sensor_worker.gpu_ready.connect(self._on_gpu_ready)
        self.sensor_worker.start()

    def _on_gpu_ready(self, reading):
        value = percentage(reading.get("utilization")) if isinstance(reading, dict) else None
        details = reading.get("details", "GPU load is unavailable") if isinstance(reading, dict) else "GPU load is unavailable"
        if value is None:
            self.dashboard.gpu_card.set_unavailable(details)
        else:
            self.dashboard.gpu_card.set_reading(value, details)

    def _stop_sensor_polling(self):
        self.sensor_timer.stop()
        worker = getattr(self, "sensor_worker", None)
        if worker is not None and worker.isRunning() and not worker.wait(5000):
            return False
        self.gpu_sampler.close()
        return True

    def _on_sensors_ready(self, sensors):
        if not hasattr(self, "sensor_label"):
            return

        lhm_visible = sys.platform == "win32" and not bool(sensors)
        if hasattr(self, 'lhm_info_label'):
            self.lhm_info_label.setVisible(lhm_visible)
        if hasattr(self, 'lhm_download_btn'):
            self.lhm_download_btn.setVisible(lhm_visible)
        if hasattr(self, 'lhm_launch_btn'):
            # Only show Launch button when LHM exe is found on disk
            self.lhm_launch_btn.setVisible(lhm_visible and bool(self._find_lhm_exe()))

        if not sensors:
            self.sensor_label.setText(
                "No sensor data received — LibreHardwareMonitor is not running."
                if sys.platform == "win32" else
                "Live hardware sensors are unavailable. Use Hardware Info below for system diagnostics."
            )
            return

        # Group sensors by their parent type label so output is organised
        groups = {}
        for name, info in sensors.items():
            grp = info.get("type", "Other")
            groups.setdefault(grp, []).append((name, info["value"]))

        # Priority group ordering — put CPU/GPU/Fans first
        priority = ["CPU", "GPU", "Temperatures", "Fans", "Voltages", "Controls", "Powers", "Clocks"]
        ordered_groups = sorted(
            groups.items(),
            key=lambda kv: next((i for i, p in enumerate(priority) if p.lower() in kv[0].lower()), 99)
        )

        lines = []
        for grp, items in ordered_groups:
            lines.append(f"<b>{grp}</b>")
            for name, val in items[:12]:          # cap each group at 12 rows
                lines.append(f"&nbsp;&nbsp;{name}: <b>{val}</b>")
            lines.append("")                       # blank line between groups

        self.sensor_label.setText("<br>".join(lines))
        self.sensor_label.setTextFormat(Qt.TextFormat.RichText)

    def _install_lhm_winget(self):
        """Install LibreHardwareMonitor silently via winget, with terminal feedback."""
        if shutil.which("winget") is None:
            QMessageBox.warning(
                self, "winget not found",
                "winget is not available on this system.\n\n"
                "You can download LibreHardwareMonitor manually from:\n"
                "https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/releases"
            )
            return

        self.lhm_download_btn.setEnabled(False)
        self.lhm_download_btn.setText("Installing…")
        self.log_signal.emit("Installing LibreHardwareMonitor via winget…", "info")

        def _do_install():
            try:
                result = subprocess.run(
                    ["winget", "install", "--id", "LibreHardwareMonitor.LibreHardwareMonitor",
                     "--silent", "--accept-source-agreements", "--accept-package-agreements"],
                    capture_output=True, text=True,
                    creationflags=CREATE_NO_WINDOW
                )
                if result.returncode == 0:
                    self.log_signal.emit(
                        "LibreHardwareMonitor installed — launching it now…",
                        "success"
                    )
                    self.notify_tray("LHM Installed", "LibreHardwareMonitor is launching with the web server pre-configured.")
                    # Auto-launch on the main thread after a short delay
                    QTimer.singleShot(1500, self._launch_lhm)
                else:
                    err = (result.stderr or result.stdout or "unknown error").strip()
                    self.log_signal.emit(f"winget install failed: {err}", "error")
            except Exception as e:
                self.log_signal.emit(f"Install error: {e}", "error")
            finally:
                # Re-enable button on the main thread
                QTimer.singleShot(0, self._reset_lhm_install_btn)

        threading.Thread(target=_do_install, daemon=True).start()

    def _reset_lhm_install_btn(self):
        if hasattr(self, 'lhm_download_btn'):
            self.lhm_download_btn.setEnabled(True)
            self.lhm_download_btn.setText("⬇  Install LibreHardwareMonitor")
            # Also check if LHM is now findable and show Launch button
            if hasattr(self, 'lhm_launch_btn'):
                self.lhm_launch_btn.setVisible(bool(self._find_lhm_exe()))

    def _find_lhm_exe(self):
        """Try to locate LibreHardwareMonitor.exe on common install paths."""
        if sys.platform != "win32":
            return None
        search_bases = [
            os.path.expandvars(r"%ProgramFiles%\LibreHardwareMonitor"),
            os.path.expandvars(r"%ProgramFiles(x86)%\LibreHardwareMonitor"),
            os.path.expandvars(r"%LOCALAPPDATA%\Programs\LibreHardwareMonitor"),
            os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Packages\LibreHardwareMonitor.LibreHardwareMonitor_Microsoft.Winget.Source_8wekyb3d8bbwe"),
            os.path.join(os.path.expanduser("~"), "Downloads", "LibreHardwareMonitor"),
            os.path.join(os.path.expanduser("~"), "Desktop", "LibreHardwareMonitor"),
        ]
        for base in search_bases:
            path = os.path.join(base, "LibreHardwareMonitor.exe")
            if os.path.exists(path):
                return path
        # Broad search inside the winget packages folder (version subfolders)
        winget_pkgs = os.path.expandvars(
            r"%LOCALAPPDATA%\Microsoft\WinGet\Packages"
        )
        if os.path.isdir(winget_pkgs):
            for entry in os.scandir(winget_pkgs):
                if "LibreHardwareMonitor" in entry.name and entry.is_dir():
                    candidate = os.path.join(entry.path, "LibreHardwareMonitor.exe")
                    if os.path.exists(candidate):
                        return candidate
        return None

    def _configure_lhm_web_server(self):
        """
        Write LibreHardwareMonitor's config file to enable the Remote Web Server
        on port 8085 so the user never has to touch LHM's menus.
        Writes to both the AppData location and next to the exe to cover all LHM versions.
        """
        import xml.etree.ElementTree as ET

        keys_to_set = {
            "httpServer": "true",
            "httpPort": "8085",
            "startMinimized": "true",
            "minimizeToTray": "true",
        }

        def _write_config(config_path):
            try:
                os.makedirs(os.path.dirname(config_path), exist_ok=True)
                if os.path.exists(config_path):
                    try:
                        tree = ET.parse(config_path)
                        root = tree.getroot()
                    except Exception:
                        root = ET.Element("settings")
                        tree = ET.ElementTree(root)
                else:
                    root = ET.Element("settings")
                    tree = ET.ElementTree(root)

                remaining = dict(keys_to_set)
                for elem in root.findall("setting"):
                    name = elem.get("name")
                    if name in remaining:
                        elem.set("value", remaining.pop(name))
                for name, value in remaining.items():
                    ET.SubElement(root, "setting", name=name, value=value)

                tree.write(config_path, encoding="utf-8", xml_declaration=True)
                return True
            except Exception as e:
                self.log_signal.emit(f"Could not write LHM config to {config_path}: {e}", "warning")
                return False

        success = False

        # 1. AppData location (works for both winget installs and manual installs)
        appdata = os.environ.get("APPDATA", "")
        if appdata:
            appdata_config = os.path.join(appdata, "LibreHardwareMonitor", "LibreHardwareMonitor.config")
            if _write_config(appdata_config):
                success = True

        # 2. Next to the exe (portable installs)
        exe = self._find_lhm_exe()
        if exe:
            exe_config = os.path.splitext(exe)[0] + ".config"
            if _write_config(exe_config):
                success = True

        return success

    def _launch_lhm(self):
        """Configure LHM's web server automatically, then launch (or restart) it."""
        exe = self._find_lhm_exe()
        if not exe:
            self.log_signal.emit("LibreHardwareMonitor not found on disk. Try installing it first.", "warning")
            return

        # Kill any running instance so the new config is picked up on restart
        for proc in psutil.process_iter(['name', 'exe']):
            try:
                if proc.info['name'] and 'LibreHardwareMonitor' in proc.info['name']:
                    proc.kill()
                    proc.wait(timeout=3)
            except Exception:
                pass

        # Write config to auto-enable the web server
        self._configure_lhm_web_server()

        try:
            # Launch minimized and without stealing focus
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 7  # SW_SHOWMINNOACTIVE — minimized, no focus steal
            subprocess.Popen([exe], startupinfo=si, creationflags=CREATE_NO_WINDOW)
            self.log_signal.emit(
                "LibreHardwareMonitor launched in the background — sensors will appear here in a few seconds.",
                "success"
            )
        except Exception as e:
            self.log_signal.emit(f"Failed to launch LibreHardwareMonitor: {e}", "error")

    def enable_full_monitoring(self):
        self.log_signal.emit("Starting Full Monitoring setup...", "info")
        self.monitoring_worker = MonitoringSetupWorker()
        self.monitoring_worker.output.connect(self.log_to_terminal)
        self.monitoring_worker.finished.connect(self._on_monitoring_setup_finished)
        self.monitoring_worker.start()

    def _on_monitoring_setup_finished(self, success, message):
        if success:
            self.log_signal.emit(message, "success")
        else:
            self.log_signal.emit(message, "error")
            QMessageBox.critical(self, "Setup Error", message)

    def setup_hardware_health_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 20, 28, 20)
        layout.setSpacing(16)
        
        header = PageHeader("Hardware Health", "Monitor real-time sensor data and S.M.A.R.T. diagnostics.")
        layout.addWidget(header)
        layout.addWidget(self.dashboard.system_card)

        # Real-time Sensors Card
        sensor_card = DashboardCard("LIVE SENSOR DATA")
        self.sensor_label = QLabel("Loading sensors...")
        self.sensor_label.setObjectName("SensorOutput")
        self.sensor_label.setWordWrap(True)
        sensor_card.layout.addWidget(self.sensor_label)

        # Shown only when LHM is not running
        self.lhm_info_label = QLabel(
            "Sensor data requires <b>LibreHardwareMonitor</b>. "
            "Click Install or Launch below — Ghosty Tools will configure it automatically."
        )
        self.lhm_info_label.setObjectName("MutedText")
        self.lhm_info_label.setWordWrap(True)
        self.lhm_info_label.hide()
        sensor_card.layout.addWidget(self.lhm_info_label)

        lhm_btn_row = QHBoxLayout()
        self.lhm_download_btn = QPushButton("⬇  Install LibreHardwareMonitor")
        self.lhm_download_btn.setFixedHeight(34)
        self.lhm_download_btn.setObjectName("PrimaryBtn")
        self.lhm_download_btn.clicked.connect(self._install_lhm_winget)
        self.lhm_download_btn.hide()

        self.lhm_launch_btn = QPushButton("Launch LibreHardwareMonitor")
        self.lhm_launch_btn.setFixedHeight(34)
        self.lhm_launch_btn.clicked.connect(self._launch_lhm)
        self.lhm_launch_btn.hide()

        lhm_btn_row.addWidget(self.lhm_download_btn)
        lhm_btn_row.addWidget(self.lhm_launch_btn)
        lhm_btn_row.addStretch()
        sensor_card.layout.addLayout(lhm_btn_row)

        layout.addWidget(sensor_card)
        
        # Diagnostics Card
        diag_card = DashboardCard("DIAGNOSTICS & SMART")
        self.hw_info_text = QTextEdit()
        self.hw_info_text.setReadOnly(True)
        self.hw_info_text.setObjectName("LogText")
        self.hw_info_text.hide()
        diag_card.layout.addWidget(self.hw_info_text)
        layout.addWidget(diag_card)
        
        refresh_btn = QPushButton("Refresh Hardware Info")
        refresh_btn.setMinimumHeight(38)
        refresh_btn.setObjectName("PrimaryBtn")
        refresh_btn.clicked.connect(self.refresh_hardware_health)
        diag_card.layout.addWidget(refresh_btn, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addStretch()
        
        self.content_stack.addWidget(page)

        # On first load: if LHM exe exists but sensors aren't active yet, pre-configure it
        # so the Remote Web Server is enabled before the user even clicks Launch
        if sys.platform == 'win32':
            QTimer.singleShot(500, self._auto_configure_lhm_if_installed)

    def _auto_configure_lhm_if_installed(self):
        """Silently write LHM config if the exe is found but sensors haven't started yet."""
        if self._find_lhm_exe():
            self._configure_lhm_web_server()

    def refresh_hardware_health(self):
        from src.core.hardware_info import HardwareInfo
        self.hw_info_text.show()
        self.log_to_terminal("Fetching hardware health...")
        info = []
        info.append("--- Disk Health ---")
        info.append(HardwareInfo.get_disk_health())
        info.append("\n--- Battery Info ---")
        info.append(HardwareInfo.get_battery_info())
        if sys.platform == "win32":
            info.append("\n--- RAM WHEA Errors ---")
            info.append(HardwareInfo.get_ram_whea_errors())
        self.hw_info_text.setText("\n".join(info))

    def check_disk_health(self):
        if sys.platform != 'win32':
            self.disk_label.setText("Disk health check only available on Windows.")
            return
        if not self.main_disk:
            self.disk_label.setText("Main disk ID not found.")
            return
        self.log_signal.emit(f"Checking health for disk {self.main_disk}...", "info")
        self.disk_label.setText("Checking...")
        
        cmd = f"Get-Disk -Number {self.main_disk} | Select-Object -ExpandProperty HealthStatus"
        self.health_worker = GenericCommandWorker("Disk Health", cmd)
        self.health_worker.finished.connect(self._on_disk_health_finished)
        self.health_worker.start()

    def _on_disk_health_finished(self, success, status):
        status = status.strip()
        if not success:
            display_status = "Error/Failed"
        else:
            display_status = status if status else "Healthy"
        
        self.disk_label.setText(f"Disk {self.main_disk} Health: {display_status}")
        self.log_signal.emit(f"Disk {self.main_disk} health status: {display_status}", "success" if "Healthy" in display_status or not status else "warning")
