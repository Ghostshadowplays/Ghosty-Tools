"""Dashboard: system pulse, check-up, live alerts, storage and specs."""

import logging
import os
import psutil
import sys
from src.gui.dashboard import DashboardPage
from PyQt6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QMessageBox, QProgressBar, QPushButton, QVBoxLayout, QWidget
from PyQt6.QtCore import QTimer, Qt
from src.core.workers import SpecsWorker
from datetime import datetime
from src.utils.helpers import get_os_info, is_admin
logger = logging.getLogger(__name__)


class DashboardMixin:
    def setup_dashboard_page(self):
        self.dashboard = DashboardPage()
        self.content_stack.addWidget(self.dashboard)
        
        # Initial data
        os_info = get_os_info()
        os_text = f"{os_info.get('platform', 'Unknown')} {os_info.get('release', '')}"
        self._dashboard_os = os_text
        self.dashboard.os_label.setText(os_text)

        # Connect buttons
        self.dashboard.scan_btn.clicked.connect(self.run_security_scan)
        self.dashboard.tune_btn.clicked.connect(self.run_system_maintenance)
        self.dashboard.health_details_btn.clicked.connect(self.show_health_score_details)
        self.dashboard.checkup.run_requested.connect(self.run_checkup)
        self.dashboard.checkup.action_requested.connect(self._on_checkup_action)
        from src.core import checkup
        self._checkup = checkup.load()
        if self._checkup:
            self.dashboard.checkup.show_results(self._checkup["items"], checkup.when_text(self._checkup["time"]))
        self.dashboard.system_refresh_btn.clicked.connect(self.update_specs)
        self.dashboard.system_copy_btn.clicked.connect(
            lambda: QApplication.clipboard().setText(self.dashboard.system_details.toPlainText())
        )
        
        # Populate Quick Actions
        actions_layout = self.dashboard.quick_actions
        update_label = {
            "win32": "Check Windows Updates",
            "darwin": "Check macOS Updates",
        }.get(sys.platform, "Check APT Updates")
        quick_actions = [("Run Quick Cleanup", self.run_disk_cleanup)] if sys.platform == "win32" else []
        quick_actions.append(("Open Apps" if sys.platform != "win32" else "Update All Apps", lambda: self.switch_page(7)))
        if sys.platform in ("win32", "darwin") or self.pkg_manager == "apt":
            quick_actions.append((update_label, self.check_system_updates))
        quick_actions.append(("Run Speed Test", self.run_speed_test))
        for action_index, (name, callback) in enumerate(quick_actions):
            btn = QPushButton(name)
            btn.setFixedHeight(35)
            btn.setObjectName("QuickAction")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(callback)
            actions_layout.addWidget(btn, 1 + action_index // 2, action_index % 2)
        
        # System Alerts — populated dynamically via refresh_system_alerts()
        self.alerts_widget = QWidget()
        self.alerts_widget_layout = QVBoxLayout(self.alerts_widget)
        self.alerts_widget_layout.setContentsMargins(0, 0, 0, 0)
        self.alerts_widget_layout.setSpacing(3)
        self.dashboard.alerts_card.layout.addWidget(self.alerts_widget)
        QTimer.singleShot(500, self.refresh_system_alerts)

        # Refresh alerts every 60 seconds
        self.alerts_timer = QTimer()
        self.alerts_timer.timeout.connect(self.refresh_system_alerts)
        self.alerts_timer.start(60000)
        
        # Recent Activity
        self.activity_label = QLabel("No activity recorded yet")
        self.activity_label.setObjectName("MutedText")
        self.activity_label.setWordWrap(True)
        self.dashboard.activity_card.layout.addWidget(self.activity_label)
        self._refresh_activity_panel()

    def refresh_system_alerts(self):
        """Rebuild the system alerts panel with live data."""
        if not hasattr(self, 'alerts_widget_layout'):
            return
        # Clear existing labels
        while self.alerts_widget_layout.count():
            item = self.alerts_widget_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        colors = self.theme_manager.get_theme_colors()
        for text, role in self._get_live_alerts():
            lbl = QLabel(f"●  {text}")
            lbl.setWordWrap(True)
            lbl.setStyleSheet(f"color: {colors[role]};")
            self.alerts_widget_layout.addWidget(lbl)
        self._refresh_dashboard_attention()

    # ── One-click check-up ───────────────────────────────────────────────
    def run_checkup(self):
        from src.gui.checkup_view import CheckupWorker
        if getattr(self, "_checkup_worker", None) is not None and self._checkup_worker.isRunning():
            return
        info = self._latest_update_info
        app_update = bool(info.get("available")) if isinstance(info, dict) else None
        self.dashboard.checkup.show_running()
        self.log_signal.emit("Check-up started (read-only — nothing will be changed).", "info")
        self._checkup_worker = CheckupWorker(is_admin(), app_update)
        self._checkup_worker.progress.connect(self.dashboard.checkup.show_running)
        self._checkup_worker.done.connect(self._on_checkup_done)
        self._checkup_worker.start()

    def _on_checkup_done(self, facts):
        from datetime import datetime
        from src.core import checkup
        items = checkup.evaluate(facts)
        now = datetime.now()
        checkup.save(items, now)
        self._checkup = {"time": now.isoformat(timespec="minutes"), "items": items}
        self.dashboard.checkup.show_results(items, checkup.when_text(self._checkup["time"]))
        if facts.get("security_report"):
            # Fill the Security page with the same scan, so "Show me" lands on the full results.
            self._on_security_scan_finished(facts["security_report"], quiet=True)
        level, sentence = checkup.headline(items)
        self.log_signal.emit(f"Check-up finished: {sentence}", "success" if level == "green" else "warning")
        self.log_activity(f"Check-up: {sentence}")
        self._refresh_dashboard_attention()

    def _on_checkup_action(self, action):
        actions = {
            "security": lambda: self.switch_page(2),
            "cleanup": lambda: self.switch_page(8),
            "maintenance": self.run_system_maintenance,
            "quick_cleanup": self.run_disk_cleanup,
            "processes": lambda: self.switch_page(4),
            "updates": lambda: (self.switch_page(1), self.check_system_updates()),
            "hardware": lambda: self.switch_page(10),
            "app_update": lambda: self.check_for_updates(manual=True),
        }
        if action in actions:
            actions[action]()

    def _refresh_checkup_security(self):
        """A later Security-page scan replaces the check-up's security line, so the two never disagree."""
        from src.core import checkup
        if not getattr(self, "_checkup", None):
            return
        findings = [dict(f, urgency=self._finding_urgency(f)) for f in self._session_last_security_findings]
        fresh = checkup._security_item(findings)
        items = [fresh if item["key"] == "security" else item for item in self._checkup["items"]]
        items.sort(key=lambda item: checkup.LEVELS.index(item["level"]))
        self._checkup["items"] = items
        from datetime import datetime
        checkup.save(items, datetime.fromisoformat(self._checkup["time"]))
        self.dashboard.checkup.show_results(items, checkup.when_text(self._checkup["time"]))

    @staticmethod
    def _finding_urgency(data):
        from src.core.security_findings import Finding
        return Finding(**data).urgency

    def _refresh_dashboard_attention(self):
        layout = self.dashboard.attention_rows
        while layout.count():
            widget = layout.takeAt(0).widget()
            if widget:
                widget.hide()
                widget.setParent(None)
        rows = []
        results_window = getattr(self, "_last_maintenance_results", None)
        summary = (results_window.summary or {}) if results_window is not None else {}
        if summary.get("outcome") in {"Partially completed", "Completed with warnings"}:
            rows.append(("Last maintenance run needs review", summary["outcome"],
                         "See results", results_window.show_full_screen))
        checked = getattr(self, "_checkup", None)
        problems = sum(item["level"] in ("red", "amber") for item in checked["items"]) if checked else 0
        self.dashboard.set_attention_summary(problems + len(rows), None)
        for title, detail, action, callback in rows:
            row = QFrame()
            row.setObjectName("AttentionRow")
            line = QHBoxLayout(row)
            line.setContentsMargins(10, 8, 10, 8)
            copy = QVBoxLayout()
            copy.setSpacing(2)
            title_label = QLabel(title)
            title_label.setObjectName("AttentionTitle")
            title_label.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
            title_label.setWordWrap(True)
            copy.addWidget(title_label)
            if detail:
                detail_label = QLabel(detail)
                detail_label.setObjectName("MutedText")
                detail_label.setWordWrap(True)
                copy.addWidget(detail_label)
            line.addLayout(copy, 1)
            button = QPushButton(action)
            button.clicked.connect(callback)
            line.addWidget(button)
            layout.addWidget(row)

    def _get_live_alerts(self):
        """Generate live system alert tuples of (text, color)."""
        alerts = []

        # Memory
        try:
            mem = psutil.virtual_memory()
            pct = mem.percent
            if pct > 85:
                alerts.append((f"High memory usage: {pct:.0f}% used", "problem"))
            elif pct > 70:
                alerts.append((f"Memory usage elevated: {pct:.0f}% used", "warning"))
            else:
                alerts.append((f"Memory OK: {pct:.0f}% used", "good"))
        except Exception:
            pass

        # Disk space on system drive
        try:
            disk = self._dashboard_system_usage
            free_pct = 100 - int(disk.percent)
            if disk.percent > 90:
                alerts.append((f"Low disk space: {free_pct:.0f}% free", "problem"))
            elif disk.percent > 75:
                alerts.append((f"Disk space moderate: {free_pct:.0f}% free", "warning"))
            else:
                alerts.append((f"Disk space OK: {free_pct:.0f}% free", "good"))
        except Exception:
            pass

        # Pending reboot — Windows Update / CBS keys (PendingFileRenameOperations is almost always set).
        try:
            from src.core.checkup import reboot_pending as read_reboot_pending
            reboot_pending = read_reboot_pending()
            if reboot_pending is None:
                pass
            elif reboot_pending:
                alerts.append(("Reboot required — restart to apply updates", "warning"))
            else:
                alerts.append(("No pending reboots", "good"))
        except Exception:
            pass

        # App update status (uses cached result from update check)
        if self._latest_update_info and self._latest_update_info.get("available"):
            latest = self._latest_update_info.get("latest_version", "")
            alerts.append((f"App update available: {latest}", "warning"))
        else:
            alerts.append(("App is up to date", "good"))

        return alerts

    def update_specs(self):
        if hasattr(self, "specs_worker") and self.specs_worker.isRunning():
            return
        self.dashboard.system_summary.setText("Reading hardware, OS, memory, storage and network…")
        self.dashboard.system_refresh_btn.setEnabled(False)
        if hasattr(self, "specs_label"):
            self.specs_label.setText("Gathering system specifications...")
        self.specs_worker = SpecsWorker()
        self.specs_worker.finished.connect(self._on_specs_ready)
        self.specs_worker.start()

    def _on_specs_ready(self, specs):
        if hasattr(self, "specs_label"):
            self.specs_label.setText(specs)
            self.specs_label.setTextFormat(Qt.TextFormat.RichText)
        self.dashboard.system_details.setHtml(specs)
        if specs.startswith("Error gathering"):
            self.dashboard.system_summary.setText("System details could not be collected. Refresh to try again.")
        else:
            self.dashboard.system_summary.setText(
                f"Hardware, OS, memory, storage and network · refreshed {datetime.now():%H:%M}"
            )
        self.dashboard.system_refresh_btn.setEnabled(True)
        self.dashboard.system_copy_btn.setEnabled(True)
        if not specs.startswith("Error gathering"):
            self.dashboard.os_label.setText(
                f"{self._dashboard_os} · {psutil.cpu_count(logical=False) or '?'} cores · "
                f"{psutil.virtual_memory().total // (1024**3)} GB memory · refreshed {datetime.now():%H:%M}"
            )

    def update_system_usage(self):
        try:
            cpu = psutil.cpu_percent()
            ram = psutil.virtual_memory().percent
            
            self.dashboard.cpu_card.set_reading(
                cpu,
                f"{psutil.cpu_count(logical=False) or '?'} cores · {psutil.cpu_count()} threads",
            )
            
            mem = psutil.virtual_memory()
            self.dashboard.mem_card.set_reading(
                ram,
                f"{mem.used // (1024**3)} GB of {mem.total // (1024**3)} GB in use",
            )
            
            # Transparent, category-based health score (see src/core/health_score.py)
            from src.core.health_score import HealthScorer, explanation
            if not hasattr(self, "_health_scorer"):
                self._health_scorer = HealthScorer()
            self._storage_update_count = getattr(self, "_storage_update_count", 0) + 1
            if self._storage_update_count % 5 == 1:
                self.update_storage_display()
                self.refresh_system_alerts()
            disk = getattr(self, "_dashboard_system_usage", None)
            disk_percent = disk.percent if disk else None
            from src.core.checkup import reboot_pending as read_reboot_pending
            reboot_pending = read_reboot_pending()
            app_update = bool(self._latest_update_info and self._latest_update_info.get("available"))
            findings = getattr(self, "_session_last_security_findings", None)
            result = self._health_scorer.calculate(cpu=cpu, ram=ram, disk_percent=disk_percent,
                                                   reboot_pending=reboot_pending, app_update=app_update,
                                                   security_findings=findings)
            self._last_health_result = result
            score = result["score"] if result["score"] is not None else 0
            status = result["status"]
            self.dashboard.set_pulse_headline(result["score"])
            self.dashboard.health_circle.value = score
            self.dashboard.health_circle.status = status
            self.dashboard.set_pulse_status(status)
            self.dashboard.health_circle.setToolTip(explanation(result))

            if result["headline"]:
                self.dashboard.health_warning.setText(result["headline"])
            elif result["excluded"]:
                self.dashboard.health_warning.setText("Not yet assessed: " + ", ".join(result["excluded"]))
            else:
                self.dashboard.health_warning.setText("No problems found")
        except:
            pass

    def update_storage_display(self):
        # Clear existing
        for i in reversed(range(self.dashboard.storage_grid.count())): 
            self.dashboard.storage_grid.itemAt(i).widget().setParent(None)
            
        colors = self.theme_manager.get_theme_colors()
        system_root = os.environ.get("SystemDrive", f"{self.system_drive}:") + os.sep if sys.platform == "win32" else os.sep
        try:
            self._dashboard_system_usage = psutil.disk_usage(system_root)
        except OSError:
            self._dashboard_system_usage = None
        partitions = psutil.disk_partitions()
        for p in partitions:
            if p.fstype:
                try:
                    if os.path.normcase(os.path.normpath(p.mountpoint)) == os.path.normcase(os.path.normpath(system_root)):
                        usage = self._dashboard_system_usage
                    else:
                        usage = psutil.disk_usage(p.mountpoint)
                    if usage is None:
                        continue
                    container = QWidget()
                    lay = QHBoxLayout(container)
                    lay.setContentsMargins(0, 5, 0, 5)
                    
                    name = QLabel(p.mountpoint.rstrip("\\/") or p.mountpoint)
                    name.setMaximumWidth(110)
                    name.setWordWrap(True)
                    lay.addWidget(name)
                    
                    bar = QProgressBar()
                    bar.setFixedHeight(8)
                    bar.setTextVisible(False)
                    bar.setRange(0, 100)
                    bar.setValue(int(usage.percent))
                    color = colors["good" if usage.percent < 80 else "warning" if usage.percent <= 90 else "problem"]
                    bar.setStyleSheet(f"""
                        QProgressBar {{ background-color: {colors["border"]}; border: none; border-radius: 4px; }}
                        QProgressBar::chunk {{ background-color: {color}; border-radius: 4px; }}
                    """)
                    lay.addWidget(bar)
                    
                    info = QLabel(f"{usage.used // (1024**3)} / {usage.total // (1024**3)} GB ({int(usage.percent)}%)")
                    info.setObjectName("MutedText")
                    info.setAlignment(Qt.AlignmentFlag.AlignRight)
                    lay.addWidget(info)
                    
                    self.dashboard.storage_grid.addWidget(container)
                except:
                    pass

    def update_battery_health(self):
        try:
            battery = psutil.sensors_battery()
            if battery:
                self.battery_label.setText(f"Charge: {battery.percent}% | Power Plugged: {battery.power_plugged}")
                self.log_signal.emit(f"Battery status updated: {battery.percent}%", "debug")
            else:
                self.battery_label.setText("No battery detected.")
        except Exception as e:
            logger.error(f"Error checking battery: {e}")

    def show_health_score_details(self):
        from src.core.health_score import explanation
        result = getattr(self, "_last_health_result", None)
        if result is None:
            QMessageBox.information(self, "System Health Score", "The health score has not been calculated yet.")
            return
        box = QMessageBox(self)
        box.setWindowTitle("System Health Score")
        box.setText(f"Score: {result['score'] if result['score'] is not None else 'Not available'} ({result['status']})")
        box.setInformativeText("Each category starts at 100 and loses fixed points per distinct problem. "
                               "Optimisations do not raise the score; only measured system state does.")
        box.setDetailedText(explanation(result))
        box.exec()
