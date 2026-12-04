"""Network page: info, DNS benchmark, port tools, speed test, repairs."""

import subprocess
import sys
from src.gui.dashboard import DashboardCard, PageHeader, hint_label, show_when_filled
from src.core.workers import NetworkWorker, SpeedTestWorker
from PyQt6.QtWidgets import QFormLayout, QHBoxLayout, QLabel, QListWidget, QMessageBox, QPushButton, QTextEdit, QVBoxLayout, QWidget
from PyQt6.QtCore import Qt
from datetime import datetime
from src.core.speed_test import display_speed_test_result
CREATE_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


class NetworkPageMixin:
    def setup_network_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 20, 28, 20)
        layout.setSpacing(16)
        
        header = PageHeader("Network Intelligence", "Monitor network status, benchmark DNS, and run speed tests.")
        layout.addWidget(header)

        guardian_card = DashboardCard("NETWORK GUARDIAN")
        guardian_text = QLabel("Diagnose IPv4, IPv6, DHCP, DNS, routing, VPN and proxy problems and apply verified, "
                               "recoverable repairs.")
        guardian_text.setWordWrap(True)
        guardian_text.setObjectName("MutedText")
        guardian_card.layout.addWidget(guardian_text)
        guardian_btn = QPushButton("Open Network Guardian")
        guardian_btn.setFixedHeight(38)
        guardian_btn.clicked.connect(self.show_network_guardian)
        self.network_guardian_btn = guardian_btn
        guardian_card.layout.addWidget(guardian_btn)
        layout.addWidget(guardian_card)
        
        # IP Info Card
        ip_card = DashboardCard("NETWORK INFO")
        info_actions = QHBoxLayout()
        self.network_privacy_label = QLabel("IP addresses, ISP, and location are hidden.")
        self.network_privacy_label.setObjectName("MutedText")
        self.network_privacy_label.setWordWrap(True)
        info_actions.addWidget(self.network_privacy_label, 1)
        self.show_network_info_btn = QPushButton("Show network info")
        self.show_network_info_btn.setCheckable(True)
        self.show_network_info_btn.toggled.connect(self._set_network_info_visible)
        info_actions.addWidget(self.show_network_info_btn)
        ip_card.layout.addLayout(info_actions)

        self.network_info_details = QWidget()
        self.network_info_details.hide()
        ip_layout = QFormLayout(self.network_info_details)
        ip_layout.setContentsMargins(0, 0, 0, 0)
        self.local_ip_label = QLabel("Loading...")
        self.public_ip_label = QLabel("Loading...")
        self.isp_label = QLabel("Loading...")
        self.location_label = QLabel("Loading...")
        for label in (self.local_ip_label, self.public_ip_label, self.isp_label, self.location_label):
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
        
        
        ip_layout.addRow(QLabel("Local IP:"), self.local_ip_label)
        ip_layout.addRow(QLabel("Public IP:"), self.public_ip_label)
        ip_layout.addRow(QLabel("ISP:"), self.isp_label)
        ip_layout.addRow(QLabel("Location:"), self.location_label)
        
        refresh_ip_btn = QPushButton("Refresh Network Info")
        self.refresh_ip_btn = refresh_ip_btn
        refresh_ip_btn.setFixedHeight(35)
        refresh_ip_btn.clicked.connect(self.refresh_network_info)
        ip_layout.addRow(refresh_ip_btn)
        self.network_info_status = QLabel("Looking up public IP and network details…")
        self.network_info_status.setObjectName("MutedText")
        self.network_info_status.setTextFormat(Qt.TextFormat.PlainText)
        self.network_info_status.setWordWrap(True)
        ip_layout.addRow(self.network_info_status)
        
        ip_card.layout.addWidget(self.network_info_details)
        self.network_worker = None
        layout.addWidget(ip_card)
        
        # DNS & Speed Row
        row_layout = QHBoxLayout()
        
        # DNS Benchmark Card
        dns_card = DashboardCard("DNS BENCHMARK")
        self.dns_results_list = QListWidget()
        self.dns_results_list.setMinimumHeight(180)
        dns_card.layout.addWidget(hint_label("Tests how quickly popular DNS providers (Cloudflare, Google, Quad9…) "
                                             "answer from your connection. A faster one makes websites start "
                                             "loading sooner."))
        show_when_filled(self.dns_results_list)
        dns_card.layout.addWidget(self.dns_results_list)
        run_dns_btn = QPushButton("Benchmark DNS")
        run_dns_btn.setFixedHeight(35)
        run_dns_btn.clicked.connect(self.run_dns_benchmark)
        dns_card.layout.addWidget(run_dns_btn)
        row_layout.addWidget(dns_card)
        
        # Speed Test Card
        speed_card = DashboardCard("SPEED TEST")
        self.speed_label = QLabel("Result: Not started")
        self.speed_label.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.speed_label.setWordWrap(True)
        self.speed_label.setTextFormat(Qt.TextFormat.PlainText)
        self.speed_label.setObjectName("SpeedTestResult")
        speed_card.layout.addWidget(self.speed_label)
        self.run_speed_btn = QPushButton("Run Speed Test")
        self.run_speed_btn.setFixedHeight(35)
        self.run_speed_btn.setObjectName("PrimaryBtn")
        self.run_speed_btn.clicked.connect(self.run_speed_test)
        speed_card.layout.addWidget(self.run_speed_btn)
        # History label
        self.speed_history_label = QLabel("")
        self.speed_history_label.setObjectName("MutedText")
        self.speed_history_label.setWordWrap(True)
        self.speed_history_label.setTextFormat(Qt.TextFormat.PlainText)
        speed_card.layout.addWidget(self.speed_history_label)
        self._refresh_speed_history()
        row_layout.addWidget(speed_card)
        
        layout.addLayout(row_layout)
        
        # Port Scanner Card
        port_card = DashboardCard("PORT SCANNER")
        self.port_results_text = QTextEdit()
        self.port_results_text.setReadOnly(True)
        self.port_results_text.setMaximumHeight(80)
        self.port_results_text.setObjectName("LogText")
        port_card.layout.addWidget(show_when_filled(self.port_results_text, hint_label(
            "Lists the programs on this PC that are waiting for network connections, so you can spot anything "
            "unexpected.")))
        port_card.layout.addWidget(self.port_results_text)
        run_port_btn = QPushButton("Scan Local Ports")
        run_port_btn.setFixedHeight(35)
        run_port_btn.clicked.connect(self.run_port_scan)
        port_card.layout.addWidget(run_port_btn)
        manage_ports_btn = QPushButton("Port Management")
        manage_ports_btn.setVisible(sys.platform == "win32")
        manage_ports_btn.clicked.connect(self.show_port_management)
        port_card.layout.addWidget(manage_ports_btn)
        layout.addWidget(port_card)
        
        layout.addStretch()
        self.content_stack.addWidget(page)

    def _set_network_info_visible(self, visible):
        self.network_info_details.setVisible(visible)
        self.network_privacy_label.setVisible(not visible)
        self.show_network_info_btn.setText("Hide network info" if visible else "Show network info")
        if visible and self.network_worker is None:
            self.refresh_network_info()

    def _hide_network_info(self):
        if hasattr(self, "show_network_info_btn"):
            self.show_network_info_btn.setChecked(False)

    def refresh_network_info(self):
        if self.network_worker is not None and self.network_worker.isRunning():
            return
        self.refresh_ip_btn.setEnabled(False)
        self.network_info_status.setText("Refreshing network information…")
        self.network_info_status.setToolTip("")
        self._network_info_generation = getattr(self, "_network_info_generation", 0) + 1
        generation = self._network_info_generation
        self.network_worker = NetworkWorker(task="ip")
        self.network_worker.finished.connect(lambda result: self._on_network_task_finished(result)
            if generation == self._network_info_generation else None)
        self.network_worker.start()

    def run_dns_benchmark(self):
        self.dns_results_list.clear()
        self.dns_results_list.addItem("Benchmarking... please wait.")
        self.dns_worker = NetworkWorker(task="dns")
        self.dns_worker.finished.connect(self._on_network_task_finished)
        self.dns_worker.start()

    def run_port_scan(self):
        self.port_results_text.setText("Scanning common ports on localhost...")
        self.port_worker = NetworkWorker(task="port")
        self.port_worker.finished.connect(self._on_network_task_finished)
        self.port_worker.start()

    def show_port_management(self):
        from src.gui.system_management import PortManagement
        if not hasattr(self, "port_management"):
            self.port_management = PortManagement(self)
        self.port_management.show()
        self.port_management.raise_()
        self.port_management.refresh()

    def _on_network_task_finished(self, result):
        if not isinstance(result, dict):
            self.log_signal.emit("The network diagnostic returned an invalid response.", "error")
            return
        task = result.get("task")
        data = result.get("data")
        if task == "ip":
            self.refresh_ip_btn.setEnabled(True)
        if result.get("error"):
            message = "Network diagnostic failed: " + str(result["error"])
            self.log_signal.emit("Network information lookup failed." if task == "ip" else message, "error")
            if task == "ip":
                for label in (self.local_ip_label, self.public_ip_label, self.isp_label, self.location_label):
                    label.setText("Unavailable")
                self.network_info_status.setText(message)
            elif task == "dns":
                self.dns_results_list.clear()
                self.dns_results_list.addItem(message)
            elif task == "port":
                self.port_results_text.setPlainText(message)
            return
        if task == "ip":
            if not isinstance(data, dict):
                for label in (self.local_ip_label, self.public_ip_label, self.isp_label, self.location_label):
                    label.setText("Unavailable")
                self.network_info_status.setText("Network lookup returned no usable information. Try refreshing again.")
                return
            self.local_ip_label.setText(str(data.get("local_ip") or "Unavailable"))
            self.public_ip_label.setText(str(data.get("public_ip") or "Unavailable"))
            self.isp_label.setText(str(data.get("isp") or "Unavailable"))
            self.location_label.setText(str(data.get("location") or "Unavailable"))
            status = str(data.get("message") or "Network information updated.")
            self.network_info_status.setText(status)
            notes = [status]
            if data.get("metadata_checked_at"):
                notes.append("ISP/location lookup: " + str(data["metadata_checked_at"]))
            errors = data.get("errors")
            if isinstance(errors, (list, tuple)):
                notes.extend(error for error in errors if isinstance(error, str))
            self.network_info_status.setToolTip("\n".join(notes))
            if data.get("status") in {"partial", "unavailable"}:
                self.log_signal.emit("Some network information was unavailable.", "warning")
        elif task == "dns":
            self.dns_results_list.clear()
            for res in data if isinstance(data, list) else []:
                if not isinstance(res, dict):
                    continue
                value = res.get("latency")
                latency = f"{value:.2f} ms" if isinstance(value, (int, float)) and value > 0 else "Failed"
                self.dns_results_list.addItem(f"{res.get('name') or 'Unknown resolver'}: {latency}")
        elif task == "port":
            if data:
                self.port_results_text.setText(f"Open Ports: {', '.join(map(str, data))}")
            else:
                self.port_results_text.setText("No common open ports found.")

    def run_speed_test(self):
        if not self.run_speed_btn.isEnabled():
            return
        self.run_speed_btn.setEnabled(False)
        self.log_signal.emit("Starting network speed test. Please wait...", "info")
        self.speed_label.setText("Testing...")
        self.speed_thread = SpeedTestWorker()
        self.speed_thread.result_ready.connect(self._on_speed_test_result)
        self.speed_thread.error_occurred.connect(self._on_speed_test_error)
        self.speed_thread.finished.connect(self._on_speed_test_finished)
        self.speed_thread.start()

    def _on_speed_test_finished(self):
        self.run_speed_btn.setEnabled(True)

    def _on_speed_test_result(self, res):
        self.speed_label.setText(res)
        self.log_signal.emit(f"Speed test completed:\n{res}", "success")
        self.notify_tray("Speed Test Complete", res.replace('\n', '  |  '))
        self.log_activity("Speed test completed")
        # Save to history
        entry = {"time": datetime.now().strftime("%Y-%m-%d %H:%M"), "result": res}
        self._speedtest_history.insert(0, entry)
        self._speedtest_history = self._speedtest_history[:20]
        self._save_json(self.speedtest_history_path, self._speedtest_history)
        self._refresh_speed_history()

    def _on_speed_test_error(self, err):
        self.speed_label.setText(f"Error: {err}")
        self.log_signal.emit(f"Speed test failed: {err}", "error")

    def _refresh_speed_history(self):
        if not hasattr(self, 'speed_history_label'):
            return
        if not self._speedtest_history:
            self.speed_history_label.setText("")
            return
        lines = []
        for entry in self._speedtest_history[:3]:
            display = display_speed_test_result(entry["result"])
            summary = " · ".join(display.replace("Download:", "↓").replace("Upload:", "↑").splitlines())
            lines.append(f"{entry['time']}\n{summary}")
        self.speed_history_label.setText("\n\n".join(lines))

    def flush_dns(self):
        self.log_signal.emit("Flushing DNS cache...", "info")
        from src.core.dns_manager import DNSManager
        success, msg = DNSManager.flush_dns()
        if success:
            self._session_dns_flushed = True
            self.log_signal.emit(msg, "success")
            QMessageBox.information(self, "DNS Flush", msg)
        else:
            self.log_signal.emit(f"Failed to flush DNS: {msg}", "error")
            QMessageBox.warning(self, "DNS Flush", f"Failed to flush DNS: {msg}")

    def network_repair(self):
        """Perform a series of network repair commands."""
        self.log_to_terminal("Starting Network Repair...")
        if sys.platform == "win32":
            commands = [
                ["netsh", "winsock", "reset"],
                ["netsh", "int", "ip", "reset"],
                ["ipconfig", "/release"],
                ["ipconfig", "/renew"],
                ["ipconfig", "/flushdns"]
            ]
            for cmd in commands:
                try:
                    subprocess.run(cmd, creationflags=CREATE_NO_WINDOW)
                    self.log_to_terminal(f"Executed: {' '.join(cmd)}")
                except: pass
            self.log_to_terminal("Network repair completed.", "success")
        else:
            self.flush_dns()

    def run_network_tool(self, tool_name):
        """Helper to run a network tool from tray."""
        if tool_name == "traceroute":
            target = "8.8.8.8" # Default target
            self.log_to_terminal(f"Running traceroute to {target}...")
            from src.core.network_tools import NetworkTools
            result = NetworkTools.run_traceroute(target)
            self.log_to_terminal(result)
