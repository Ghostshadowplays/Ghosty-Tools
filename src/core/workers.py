import subprocess
import logging
import os
import sys
import re

import requests
import zipfile
try:
    import winreg
except ImportError:
    winreg = None
import platform
import psutil

# speedtest-cli tries to access sys.stdout.fileno() which can be None in noconsole EXE
# We will import it inside the worker to ensure sys.stdout is properly handled
speedtest = None

from PyQt6.QtCore import QThread, pyqtSignal
from src.core.security_scanner import SecurityScanner
from src.core.speed_test import valid_server_latency

logger = logging.getLogger(__name__)

class SpeedTestWorker(QThread):
    result_ready = pyqtSignal(str)
    error_occurred = pyqtSignal(str)

    def run(self):
        # speedtest-cli may fail when sys.stdout/stderr is None (in noconsole EXE)
        # We need to ensure both streams are valid BEFORE importing.
        original_stdout = sys.stdout
        original_stderr = sys.stderr
        null_stdout = None
        null_stderr = None
        if sys.stdout is None:
            null_stdout = open(os.devnull, 'w')
            sys.stdout = null_stdout
        if sys.stderr is None:
            null_stderr = open(os.devnull, 'w')
            sys.stderr = null_stderr

        global speedtest
        if speedtest is None:
            try:
                import speedtest as st_module
                speedtest = st_module
            except Exception as e:
                logger.error(f"Failed to import speedtest: {e}")
                self.error_occurred.emit(f"The 'speedtest-cli' module failed to load: {e}")
                sys.stdout = original_stdout
                sys.stderr = original_stderr
                if null_stdout:
                    null_stdout.close()
                if null_stderr:
                    null_stderr.close()
                return

        try:
            # Using secure=True and a custom User-Agent to avoid 403 Forbidden errors
            # speedtest-cli's default user agent is often blocked.
            # We check for both 'headers' and '_headers' to support different versions.
            st = speedtest.Speedtest(secure=True)
            user_agent = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'

            if hasattr(st, 'headers'):
                st.headers['User-Agent'] = user_agent
            elif hasattr(st, '_headers'):
                st._headers['User-Agent'] = user_agent

            st.get_best_server()
            latency = st.results.ping
            if not valid_server_latency(latency):
                self.error_occurred.emit("The test server did not return a valid latency reading. Try again.")
                return
            download_speed = st.download() / 1_000_000
            upload_speed = st.upload() / 1_000_000
            result_text = f"Download: {download_speed:.2f} Mbps\nUpload: {upload_speed:.2f} Mbps\nLatency: {latency:.2f} ms"
            self.result_ready.emit(result_text)
        except Exception as e:
            error_msg = str(e)
            if "403" in error_msg:
                error_msg = "HTTP Error 403: Forbidden. This usually means Speedtest.net is blocking the request. Try again later or check for app updates."
            self.error_occurred.emit(error_msg)
        finally:
            sys.stdout = original_stdout
            sys.stderr = original_stderr
            if null_stdout:
                null_stdout.close()
            if null_stderr:
                null_stderr.close()

class MaintenanceWorker(QThread):
    """Runs the Full System Maintenance plan off the UI thread.

    The original signals (``finished``, ``output``, ``phase_changed``) are kept
    for existing callers; the new signals carry structured step, progress,
    activity and summary data for the maintenance window.  All UI updates
    happen in slots on the GUI thread through Qt's queued signal delivery.
    """
    finished = pyqtSignal(str)
    output = pyqtSignal(str, str)
    phase_changed = pyqtSignal(str)
    step_started = pyqtSignal(dict)
    step_finished = pyqtSignal(dict)
    progress_changed = pyqtSignal(int, int)
    activity = pyqtSignal(dict)
    summary_ready = pyqtSignal(dict)

    def __init__(self, drive_letter="C", check_updates=False, options=None, plan=None, engine_provider=None,
                 command_runner=None):
        super().__init__()
        self.drive_letter = drive_letter
        self.check_updates = check_updates
        self.options = options or {}
        self.plan = plan
        self.engine_provider = engine_provider
        self.command_runner = command_runner
        self._cancel = False
        self.summary = None

    def request_cancel(self):
        """Stops before the next step; a running command is allowed to finish safely."""
        self._cancel = True

    def _emit(self, event, payload):
        if event == "output":
            self.output.emit(f"    {payload}", "debug")
        elif event == "activity":
            self.activity.emit(payload)
            self.output.emit(payload["message"], payload.get("level", "info"))
        elif event == "phase":
            self.phase_changed.emit(payload)
        elif event == "step_started":
            self.step_started.emit(payload)
        elif event == "step_finished":
            self.step_finished.emit(payload)
        elif event == "progress":
            self.progress_changed.emit(payload["completed"], payload["total"])
        elif event == "summary":
            self.summary_ready.emit(payload)

    def run(self):
        from src.core.maintenance import MaintenanceRunner, build_plan, select_steps, stream_command
        try:
            steps = self.plan if self.plan is not None else select_steps(build_plan(sys.platform, self.drive_letter), self.options)
            runner = MaintenanceRunner(steps, self._emit, engine_provider=self.engine_provider,
                                       command_runner=self.command_runner or stream_command,
                                       cancelled=lambda: self._cancel)
            self.summary = runner.run()
            counts = self.summary["counts"]
            text = (f"Full System Maintenance: {self.summary['outcome']}\n"
                    f"{counts['Succeeded']} succeeded, {counts['Warning']} with warnings, {counts['Unverified']} unverified, "
                    f"{counts['Failed']} failed, {counts['Skipped']} skipped.")
            if self.summary.get("restart_recommended"):
                text += "\nRestart your system to complete repairs."
            self.finished.emit(text)
        except Exception as e:
            logger.exception("Maintenance worker failed")
            self.output.emit(f"Maintenance error: {e}", "error")
            self.summary_ready.emit({"outcome": "Failed", "counts": {"Succeeded": 0, "Warning": 0, "Failed": 1,
                                     "Skipped": 0, "Unverified": 0}, "results": [], "recovery_actions": [],
                                     "recovery_status": "Unknown", "error": str(e), "restart_recommended": False})
            self.finished.emit(f"Error: {e}")


class BackgroundHealthAgent(QThread):
    """Monitors system health during maintenance and alerts on problems."""
    alert = pyqtSignal(str, str)   # message, level
    status = pyqtSignal(dict)      # health snapshot

    def __init__(self, interval_sec=30):
        super().__init__()
        self.interval_sec = interval_sec
        self._running = True

    def stop(self):
        self._running = False

    def run(self):
        import time
        while self._running:
            try:
                snap = {}

                # RAM usage
                mem = psutil.virtual_memory()
                snap["ram_pct"] = mem.percent
                if mem.percent > 92:
                    self.alert.emit(
                        f"Health Agent: RAM at {mem.percent:.0f}% — system under stress.", "warning")

                # Disk free space
                drives = []
                if sys.platform == 'win32':
                    for part in psutil.disk_partitions():
                        if part.fstype and part.mountpoint:
                            drives.append(part.mountpoint)
                else:
                    drives = ["/"]
                for drv in drives:
                    try:
                        usage = psutil.disk_usage(drv)
                        snap[f"disk_{drv}_pct"] = usage.percent
                        if usage.percent > 95:
                            self.alert.emit(
                                f"Health Agent: Critical disk space on {drv}: "
                                f"{usage.percent:.0f}% full ({usage.free/(1024**3):.1f} GB free).",
                                "error")
                        elif usage.percent > 87:
                            self.alert.emit(
                                f"Health Agent: Low disk space on {drv}: {usage.percent:.0f}% full.",
                                "warning")
                    except Exception:
                        pass

                # Uptime
                uptime_days = (time.time() - psutil.boot_time()) / 86400
                snap["uptime_days"] = uptime_days
                if uptime_days > 7:
                    self.alert.emit(
                        f"Health Agent: System uptime {uptime_days:.1f} days — restart after maintenance.",
                        "warning")

                # Critical service check (Windows)
                if sys.platform == 'win32':
                    for svc in ["EventLog", "RpcSs", "DcomLaunch"]:
                        try:
                            r = subprocess.run(
                                ["sc", "query", svc],
                                capture_output=True, text=True,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)
                            )
                            if r.returncode == 0 and "STOPPED" in r.stdout:
                                snap[f"svc_{svc}"] = "stopped"
                                self.alert.emit(
                                    f"Health Agent: Critical service '{svc}' is STOPPED — "
                                    "system stability at risk.", "error")
                        except Exception:
                            pass

                self.status.emit(snap)

            except Exception as e:
                logger.debug(f"BackgroundHealthAgent: {e}")

            for _ in range(self.interval_sec * 2):
                if not self._running:
                    return
                time.sleep(0.5)

class GenericCommandWorker(QThread):
    finished = pyqtSignal(bool, str)
    output = pyqtSignal(str, str)

    def __init__(self, name, command):
        super().__init__()
        self.name = name
        self.command = command

    def run(self):
        try:
            cmd_prefix = ["powershell", "-NoProfile", "-Command"] if sys.platform == 'win32' else ["bash", "-c"]
            process = subprocess.Popen(
                cmd_prefix + [self.command],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                shell=False,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)
            )
            
            full_output = []
            for line in process.stdout:
                try:
                    text = line.decode('utf-8', errors='replace')
                except:
                    text = line.decode('cp1252', errors='replace')

                for part in text.split('\r'):
                    clean_line = part.strip()
                    if clean_line and clean_line not in ["-", "\\", "|", "/", ".", "??"]:
                        if not re.match(r'^[\.\-\s]+$', clean_line):
                            full_output.append(clean_line)
                            self.output.emit(f"[{self.name}] {clean_line}", "debug")
            
            process.wait()
            success = (process.returncode == 0)
            result_str = "\n".join(full_output) if full_output else ""
            
            if success:
                self.finished.emit(True, result_str)
            else:
                self.finished.emit(False, result_str if result_str else f"{self.name} failed with code {process.returncode}.")
        except Exception as e:
            self.output.emit(f"{self.name} Error: {str(e)}", "error")
            self.finished.emit(False, str(e))

class SecurityScanWorker(QThread):
    finished = pyqtSignal(list)
    output = pyqtSignal(str, str)

    def run(self):
        try:
            self.output.emit("Starting background security scan...", "info")
            scanner = SecurityScanner()
            issues = scanner.get_report()
            self.finished.emit(issues)
        except Exception as e:
            logger.error(f"Security Scan Error: {e}")
            self.finished.emit([])

class BloatScanWorker(QThread):
    finished = pyqtSignal(dict)
    output = pyqtSignal(str, str)

    def __init__(self, bloat_remover):
        super().__init__()
        self.bloat_remover = bloat_remover

    def run(self):
        try:
            self.output.emit("Starting background bloatware scan...", "info")
            
            def on_progress(p, m):
                if p % 20 == 0 or p == 100:
                    self.output.emit(f"Scan {p}%: {m}", "debug")
            
            results = self.bloat_remover.scan_system(on_progress)
            self.finished.emit(results)
        except Exception as e:
            logger.error(f"Bloat Scan Error: {e}")
            self.output.emit(f"Bloat Scan Error: {str(e)}", "error")
            self.finished.emit({})

class UpdateCheckWorker(QThread):
    finished = pyqtSignal(dict)
    
    def __init__(self, update_manager):
        super().__init__()
        self.update_manager = update_manager
        
    def run(self):
        try:
            res = self.update_manager.check_for_updates()
            self.finished.emit(res)
        except Exception as e:
            logger.error(f"UpdateCheckWorker error: {e}")
            self.finished.emit({"available": False, "error": str(e)})

class ReleaseInfoWorker(QThread):
    finished = pyqtSignal(object)
    
    def __init__(self, update_manager):
        super().__init__()
        self.update_manager = update_manager
        
    def run(self):
        try:
            res = self.update_manager.get_release_info()
            self.finished.emit(res)
        except Exception as e:
            logger.error(f"ReleaseInfoWorker error: {e}")
            self.finished.emit(None)

class SensorWorker(QThread):
    finished = pyqtSignal(object)
    gpu_ready = pyqtSignal(object)

    def __init__(self, gpu_sampler=None, parent=None):
        super().__init__(parent)
        self.gpu_sampler = gpu_sampler
    
    def run(self):
        from src.core.gpu_telemetry import parse_lhm_tree
        sensors = {}
        try:
            with requests.Session() as session:
                session.trust_env = False
                response = session.get("http://127.0.0.1:8085/data.json", timeout=1, allow_redirects=False)
                response.raise_for_status()
                if len(response.content) <= 2 * 1024 * 1024:
                    sensors = parse_lhm_tree(response.json())
        except (requests.RequestException, ValueError, TypeError):
            pass
        if self.gpu_sampler is not None:
            try:
                reading = self.gpu_sampler.sample(sensors)
            except Exception:
                logger.debug("GPU telemetry could not be collected", exc_info=True)
                reading = {"utilization": None, "details": "GPU telemetry could not be read; the display driver may not expose load counters."}
            self.gpu_ready.emit(reading)
        self.finished.emit(sensors or None)

class SpecsWorker(QThread):
    finished = pyqtSignal(str)

    def run(self):
        from src.utils.helpers import run_command
        try:
            if sys.platform == 'win32':
                specs = self._gather_windows_specs(run_command)
            elif sys.platform == 'darwin':
                specs = self._gather_macos_specs(run_command)
            else:
                specs = self._gather_linux_specs(run_command)
            from src.core.system_info import common_system_details
            specs += common_system_details()
            self.finished.emit(specs)
        except Exception as e:
            logger.error(f"SpecsWorker error: {e}")
            self.finished.emit(f"Error gathering specs: {e}")

    def _gather_windows_specs(self, run_command):
        from src.core.system_info import windows_system_details
        return windows_system_details(run_command)

    def _gather_linux_specs(self, run_command):
        # CPU
        cpu_info = "Unknown CPU"
        try:
            res = run_command(["lscpu"])
            for line in res.stdout.splitlines():
                if line.startswith("Model name"):
                    cpu_info = line.split(":", 1)[1].strip()
                    break
        except Exception:
            pass

        # GPU
        gpu_info = "Unknown GPU"
        try:
            res = run_command(["lspci"])
            gpus = [l.split(":", 2)[-1].strip() for l in res.stdout.splitlines()
                    if "VGA" in l or "3D" in l or "Display" in l]
            if gpus:
                gpu_info = "<br>".join(gpus)
        except Exception:
            pass

        # Motherboard
        mobo_info = "Unknown Motherboard"
        try:
            vendor = ""
            name = ""
            for dmi_file, label in [("/sys/devices/virtual/dmi/id/board_vendor", "vendor"),
                                     ("/sys/devices/virtual/dmi/id/board_name", "name")]:
                res = run_command(["cat", dmi_file])
                if res.returncode == 0:
                    if label == "vendor":
                        vendor = res.stdout.strip()
                    else:
                        name = res.stdout.strip()
            if vendor or name:
                mobo_info = f"{vendor} {name}".strip()
        except Exception:
            pass

        # OS Info
        os_name = platform.system()
        os_version = platform.release()
        try:
            with open("/etc/os-release") as f:
                for line in f:
                    if line.startswith("PRETTY_NAME="):
                        os_name = line.split("=", 1)[1].strip().strip('"')
                        break
        except Exception:
            pass

        # Install date (approximate)
        install_date = ""
        try:
            res = run_command(["stat", "-c", "%y", "/lost+found"])
            if res.returncode == 0:
                install_date = res.stdout.strip().split(".")[0]
        except Exception:
            pass

        specs = f"<b>OS:</b> {os_name} (Kernel {os_version})<br>"
        if install_date:
            specs += f"<b>Install Date (approx):</b> {install_date}<br>"
        specs += f"<b>CPU:</b> {cpu_info}<br>"
        specs += f"<b>GPU:</b><br>{gpu_info}<br>"
        specs += f"<b>Motherboard:</b> {mobo_info}<br>"
        return specs

    def _gather_macos_specs(self, run_command):
        # Use system_profiler for hardware overview
        cpu_info = "Unknown CPU"
        gpu_info = "Unknown GPU"
        mobo_info = "Unknown Model"

        try:
            res = run_command(["system_profiler", "SPHardwareDataType"])
            for line in res.stdout.splitlines():
                line = line.strip()
                if "Chip:" in line or "Processor Name:" in line:
                    cpu_info = line.split(":", 1)[1].strip()
                elif "Model Name:" in line or "Model Identifier:" in line:
                    mobo_info = line.split(":", 1)[1].strip()
        except Exception:
            pass

        try:
            res = run_command(["system_profiler", "SPDisplaysDataType"])
            gpus = []
            for line in res.stdout.splitlines():
                line = line.strip()
                if "Chipset Model:" in line:
                    gpus.append(line.split(":", 1)[1].strip())
            if gpus:
                gpu_info = "<br>".join(gpus)
        except Exception:
            pass

        os_name = platform.mac_ver()[0] or platform.system()
        specs = f"<b>OS:</b> macOS {os_name}<br>"
        specs += f"<b>Model:</b> {mobo_info}<br>"
        specs += f"<b>CPU:</b> {cpu_info}<br>"
        specs += f"<b>GPU:</b><br>{gpu_info}<br>"
        return specs

class MainDiskWorker(QThread):
    finished = pyqtSignal(str, str) # main_disk, system_drive
    
    def run(self):
        if sys.platform != 'win32':
            # For non-Windows, we return dummy values or could implement lsblk/df later
            self.finished.emit("0", "/")
            return
        try:
            system_drive = os.environ.get('SystemDrive', 'C').replace(':', '')
            powershell_script = f"Get-Partition -DriveLetter {system_drive} | Get-Disk | Select-Object -ExpandProperty Number"
            result = subprocess.run(
                ["powershell", "-NoProfile", "-Command", powershell_script],
                capture_output=True,
                text=True,
                shell=False,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)
            )
            main_disk = result.stdout.strip()
            if not main_disk:
                main_disk = "0"
            self.finished.emit(main_disk, system_drive)
        except Exception as e:
            logger.error(f"Error getting main disk: {e}")
            self.finished.emit("0", "C")

class MonitoringSetupWorker(QThread):
    finished = pyqtSignal(bool, str) # success, message
    output = pyqtSignal(str, str) # message, level
    
    def run(self):
        url = "https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/releases/latest/download/LibreHardwareMonitor.zip"
        install_dir = os.path.join(os.getenv("APPDATA"), "GhostyTools", "LHM")
        zip_path = os.path.join(install_dir, "lhm.zip")

        os.makedirs(install_dir, exist_ok=True)

        # Download
        try:
            self.output.emit("Downloading LibreHardwareMonitor...", "info")
            r = requests.get(url, timeout=10)
            if r.status_code != 200:
                self.finished.emit(False, f"Download failed: HTTP {r.status_code}")
                return

            with open(zip_path, "wb") as f:
                f.write(r.content)

            self.output.emit("Download complete.", "success")

        except Exception as e:
            self.finished.emit(False, f"Download error: {e}")
            return

        # Extract
        try:
            self.output.emit("Extracting ZIP...", "info")
            with zipfile.ZipFile(zip_path, "r") as z:
                z.extractall(install_dir)
            self.output.emit("Extraction complete.", "success")

        except Exception as e:
            self.finished.emit(False, f"Extraction error: {e}")
            return

        # Config
        try:
            self.output.emit("Writing configuration...", "info")
            config_path = os.path.join(os.getenv("APPDATA"), "LibreHardwareMonitor", "LibreHardwareMonitor.config")
            os.makedirs(os.path.dirname(config_path), exist_ok=True)

            config_xml = """<?xml version="1.0" encoding="utf-8"?>
<configuration>
<RemoteWebServer Enabled="true" Port="8085" />
</configuration>
"""
            with open(config_path, "w") as f:
                f.write(config_xml)

            self.output.emit("Configuration written.", "success")

        except Exception as e:
            self.finished.emit(False, f"Config write error: {e}")
            return

        # Launch EXE
        exe_path = os.path.join(install_dir, "LibreHardwareMonitor.exe")
        if not os.path.exists(exe_path):
            self.finished.emit(False, "LibreHardwareMonitor.exe not found after extraction!")
            return

        try:
            self.output.emit("Launching LibreHardwareMonitor...", "info")
            subprocess.Popen([exe_path], creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            self.finished.emit(True, "LibreHardwareMonitor launched successfully.")
        except Exception as e:
            self.finished.emit(False, f"Launch error: {e}")
            return

class DownloadWorker(QThread):
    finished = pyqtSignal(bool, str) # success, message
    output = pyqtSignal(str, str) # message, level
    
    def __init__(self, url, dest_path, tool_name=None):
        super().__init__()
        self.url = url
        self.dest_path = dest_path
        self.tool_name = tool_name

    def run(self):
        try:
            # Ensure destination directory exists
            dest_dir = os.path.dirname(self.dest_path)
            if dest_dir:
                os.makedirs(dest_dir, exist_ok=True)

            prefix = f"[{self.tool_name}] " if self.tool_name else ""
            self.output.emit(f"{prefix}Downloading from {self.url}...", "info")
            
            # Use a realistic User-Agent to avoid blocks
            headers = {
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
            }
            
            response = requests.get(self.url, stream=True, headers=headers, timeout=30)
            response.raise_for_status()
            
            total_size = int(response.headers.get('content-length', 0))
            downloaded = 0
            
            with open(self.dest_path, 'wb') as f:
                for chunk in response.iter_content(chunk_size=8192):
                    if chunk:
                        f.write(chunk)
                        downloaded += len(chunk)
                        if total_size > 0:
                            percent = (downloaded / total_size) * 100
                            self.output.emit(f"{prefix}Download Progress: {percent:.1f}%", "debug")
            
            self.finished.emit(True, f"Download completed: {self.dest_path}")
            
        except Exception as e:
            logger.error(f"Download error: {e}")
            self.finished.emit(False, str(e))

class NetworkWorker(QThread):
    finished = pyqtSignal(dict)
    
    def __init__(self, task="ip", target="127.0.0.1"):
        super().__init__()
        self.task = task
        self.target = target
        
    def run(self):
        from src.core.network_tools import NetworkTools
        result = {"task": self.task, "data": None}
        try:
            if self.task == "ip":
                result["data"] = NetworkTools.get_ip_intelligence()
            elif self.task == "dns":
                result["data"] = NetworkTools.benchmark_dns()
            elif self.task == "port":
                result["data"] = NetworkTools.port_scan(self.target)
            else:
                result["error"] = "Unsupported network diagnostic"
        except Exception as error:
            if self.task == "ip":
                logger.error("Network information lookup failed")
            else:
                logger.exception("Network diagnostic failed")
            result["error"] = str(error)
        self.finished.emit(result)

class TaskManagerWorker(QThread):
    finished = pyqtSignal(dict)
    
    def run(self):
        from src.core.task_manager import TaskManager
        res = TaskManager.get_resource_hogs()
        self.finished.emit(res)

class PrivacyAuditWorker(QThread):
    finished = pyqtSignal(list)
    
    def run(self):
        from src.core.privacy_cleaner import PrivacyCleaner
        res = PrivacyCleaner.run_privacy_audit()
        self.finished.emit(res)
