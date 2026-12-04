"""Cleanup page: scan, deep clean and Quick Cleanup."""

import json
import os
import subprocess
import sys
import threading
from src.gui.dashboard import DashboardCard, PageHeader
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QMessageBox, QPushButton, QTreeWidget, QTreeWidgetItem, QTreeWidgetItemIterator, QVBoxLayout, QWidget
from PyQt6.QtCore import Qt
from datetime import datetime
from src.utils.helpers import is_admin
CREATE_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


class CleanupPageMixin:
    def setup_cleanup_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 20, 28, 20)
        layout.setSpacing(16)
        
        header = PageHeader("Cleanup", "Free up space safely. Nothing is removed until you say so.")
        layout.addWidget(header)

        def card_row(card, text, *buttons):
            row = QHBoxLayout()
            row.setSpacing(10)
            label = QLabel(text)
            label.setObjectName("MutedText")
            label.setWordWrap(True)
            row.addWidget(label, 1)
            for button in buttons:
                button.setCursor(Qt.CursorShape.PointingHandCursor)
                row.addWidget(button, 0, Qt.AlignmentFlag.AlignTop)
            card.layout.addLayout(row)

        if sys.platform == "win32":
            quick = DashboardCard("Quick cleanup")
            quick_btn = QPushButton("Run Quick Cleanup")
            quick_btn.setObjectName("PrimaryBtn")
            quick_btn.clicked.connect(self.run_disk_cleanup)
            card_row(quick, "Deletes temporary files and caches that Windows and your apps rebuild by themselves. "
                            "Files in use or newer than a day are left alone.", quick_btn)
            layout.addWidget(quick)

        from src.gui.space_view import SpacePanel
        space = DashboardCard("What's using my space?")
        self.space_panel = SpacePanel()
        space.layout.addWidget(self.space_panel)
        layout.addWidget(space)

        deep = DashboardCard("Deep cleanup")
        scan_btn = QPushButton("Scan for junk")
        scan_btn.clicked.connect(self.scan_cleanup_items)
        self.cleanup_remove_btn = QPushButton("Remove selected")
        self.cleanup_remove_btn.setObjectName("DangerBtn")
        self.cleanup_remove_btn.setEnabled(False)
        self.cleanup_remove_btn.clicked.connect(self.perform_cleanup)
        card_row(deep, "Finds files in Downloads older than 3 months and apps you haven't opened for 6 months. "
                       "Tick only what you want removed.", scan_btn, self.cleanup_remove_btn)
        self.cleanup_tree = QTreeWidget()
        self.cleanup_tree.setHeaderLabels(["Item", "Type", "Details", "Actionable"])
        self.cleanup_tree.setAlternatingRowColors(True)
        self.cleanup_tree.setColumnWidth(0, 260)
        self.cleanup_tree.setMinimumHeight(320)
        self.cleanup_tree.hide()
        deep.layout.addWidget(self.cleanup_tree)
        layout.addWidget(deep)
        layout.addStretch()

        self.content_stack.addWidget(page)

    def scan_cleanup_items(self):
        self.log_signal.emit("Scanning for unused applications and old files...", "info")
        self.cleanup_tree.show()
        self.cleanup_tree.clear()
        
        # Create category nodes immediately
        self.file_cat = QTreeWidgetItem(self.cleanup_tree, ["Old Files (>3 months)"])
        self.app_cat = QTreeWidgetItem(self.cleanup_tree, ["Potentially Unused Apps (>6 months)"])
        self.cleanup_tree.expandAll()
        
        # Show progress bar in indeterminate mode to show activity
        self.progress_bar.setRange(0, 0)
        self.progress_bar.show()
        
        def run_scan():
            spinner = ["-", "\\", "|", "/"]
            spinner_idx = 0
            
            def log_step(msg):
                nonlocal spinner_idx
                s = spinner[spinner_idx % len(spinner)]
                spinner_idx += 1
                self.log_signal.emit(f"{msg} {s}", "info")

            found_files_count = 0
            found_apps_count = 0

            try:
                # 1. Scan for old files in Downloads and Temp
                paths_to_scan = [
                    os.path.join(os.environ['USERPROFILE'], 'Downloads'),
                    os.environ.get('TEMP', 'C:\\Windows\\Temp')
                ]
                
                now = datetime.now()
                for path in paths_to_scan:
                    if not os.path.exists(path): continue
                    log_step(f"Scanning directory: {path}")
                    try:
                        # Use os.scandir for better performance
                        with os.scandir(path) as entries:
                            for entry in entries:
                                try:
                                    if entry.is_file():
                                        stat = entry.stat()
                                        mtime = datetime.fromtimestamp(stat.st_mtime)
                                        days_old = (now - mtime).days
                                        if days_old > 90: # Older than 3 months
                                            size_mb = stat.st_size / (1024 * 1024)
                                            item_data = {
                                                "name": entry.name,
                                                "path": entry.path,
                                                "type": "File",
                                                "details": f"{days_old} days old, {size_mb:.1f} MB"
                                            }
                                            found_files_count += 1
                                            self.cleanup_item_signal.emit("file", item_data)
                                            if found_files_count % 10 == 0:
                                                log_step(f"Found {found_files_count} old files so far...")
                                except: pass
                    except: pass

                # 2. Scan for apps (Listing apps with install date > 6 months)
                log_step("Scanning system registry for unused applications...")
                try:
                    ps_cmd = '$paths = @("HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\*", "HKLM:\\SOFTWARE\\WOW6432Node\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\*", "HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\*"); Get-ItemProperty $paths -ErrorAction SilentlyContinue | Where-Object { $_.DisplayName -ne $null } | Select-Object DisplayName, InstallDate | ConvertTo-Json'
                    res = subprocess.run(["powershell", "-NoProfile", "-Command", ps_cmd], capture_output=True, text=True, creationflags=CREATE_NO_WINDOW)
                    if res.stdout:
                        try:
                            app_data = json.loads(res.stdout)
                            if isinstance(app_data, dict): app_data = [app_data]
                            
                            seen_names = set()
                            for app in app_data:
                                name = app.get("DisplayName")
                                if not name or name in seen_names: continue
                                seen_names.add(name)
                                
                                try:
                                    inst_date_str = str(app.get("InstallDate", ""))
                                    months_old = -1
                                    details = "Installation date unknown"
                                    
                                    if len(inst_date_str) == 8: # YYYYMMDD
                                        inst_date = datetime.strptime(inst_date_str, "%Y%m%d")
                                        months_old = (now.year - inst_date.year) * 12 + (now.month - inst_date.month)
                                        details = f"Installed {months_old} months ago"
                                    
                                    # Show if older than 6 months OR if date is unknown (better to show than hide potentially old apps)
                                    if months_old >= 6 or months_old == -1:
                                        item_data = {
                                            "name": name,
                                            "type": "Application",
                                            "details": details,
                                            "id": name
                                        }
                                        found_apps_count += 1
                                        self.cleanup_item_signal.emit("app", item_data)
                                except: pass
                        except json.JSONDecodeError: pass
                except: pass

                self.finish_cleanup_signal.emit(found_files_count, found_apps_count)
            except Exception as e:
                self.log_signal.emit(f"Error during cleanup scan: {e}", "error")
                self.finish_cleanup_signal.emit(0, 0)

        threading.Thread(target=run_scan, daemon=True).start()

    def _add_cleanup_item(self, cat_type, data):
        parent = self.file_cat if cat_type == "file" else self.app_cat
        child = QTreeWidgetItem(parent, [data["name"], data["type"], data["details"]])
        child.setCheckState(0, Qt.CheckState.Unchecked)
        # Use path for files, name for apps (as ID for uninstallation)
        child.setData(0, Qt.ItemDataRole.UserRole, data.get("path") or data.get("id"))
        self.cleanup_tree.expandAll()

    def _finish_cleanup_scan(self, file_count, app_count):
        self.progress_bar.setRange(0, 100)
        self.progress_bar.hide()
        self.log_signal.emit(f"Scan complete. Found {file_count} old files and {app_count} potentially unused apps.", "success")
        self.cleanup_remove_btn.setEnabled(bool(file_count or app_count))

    def perform_cleanup(self):
        selected_files = []
        selected_apps = []
        
        iterator = QTreeWidgetItemIterator(self.cleanup_tree)
        while iterator.value():
            item = iterator.value()
            if item.checkState(0) == Qt.CheckState.Checked:
                data = item.data(0, Qt.ItemDataRole.UserRole)
                if item.text(1) == "File":
                    selected_files.append(data)
                elif item.text(1) == "Application":
                    selected_apps.append(data)
            iterator += 1
            
        if not selected_files and not selected_apps:
            QMessageBox.information(self, "Selection Required", "Please select items to remove.")
            return
            
        msg = f"Are you sure you want to delete {len(selected_files)} files and attempt to uninstall {len(selected_apps)} applications?"
        if QMessageBox.question(self, "Confirm Cleanup", msg) != QMessageBox.StandardButton.Yes:
            return
            
        self.log_signal.emit("Starting cleanup process...", "info")
        
        def run_cleanup():
            from src.core.recovery.integration import removal_operation, run_operations
            from src.core.recovery.packages import package_operations
            operations = [removal_operation(path) for path in selected_files]
            if selected_apps:
                self.tools_installer.refresh_cache()
                identifiers = []
                for name in selected_apps:
                    identifier = self.tools_installer._winget_installed_cache.get(name.lower())
                    if not identifier:
                        raise ValueError(f"An exact installed package ID could not be established for {name}. No selected cleanup was started.")
                    identifiers.append(identifier)
                operations.extend(package_operations(identifiers, "uninstall"))
            return run_operations("Remove selected files and applications", operations)

        def finished(outcome):
            self.recovery_controller._report(outcome)
            self.scan_cleanup_signal.emit()

        self.recovery_controller.submit(run_cleanup, finished)

    def run_disk_cleanup(self):
        if sys.platform != "win32":
            self.run_system_maintenance()
            return
        admin = is_admin()
        text = ("Quick Cleanup deletes temporary files and caches that Windows and your apps rebuild "
                "automatically. Files that are in use, or newer than a day, are left alone.")
        if not admin:
            text += ("\n\nGhosty is running without administrator access, so it will only clean your own "
                     "files. Use \"Elevate to administrator\" first to clean Windows' temporary files and "
                     "update downloads too.")
        reply = QMessageBox.question(self, "Quick Cleanup", text + "\n\nStart the cleanup now?",
                                     QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if reply != QMessageBox.StandardButton.Yes:
            return

        self.log_signal.emit("Starting Quick Cleanup...", "info")
        from src.core.cleanup_engine import CleanupEngine
        engine = CleanupEngine()
        self.recovery_controller.submit(lambda: engine.quick_cleanup(admin), self._quick_cleanup_finished)

    def _quick_cleanup_finished(self, outcome):
        from src.core.friendly_report import human_size
        report = outcome.get("value") if isinstance(outcome.get("value"), dict) else None
        if "error" in outcome or report is None or report.get("error"):
            message = outcome.get("error") or (report or {}).get("error") or "Quick Cleanup did not run."
            self.log_signal.emit("Quick Cleanup: " + message, "error")
            QMessageBox.warning(self, "Quick Cleanup", "Quick Cleanup couldn't run.\n\n" + message)
            return
        freed = human_size(report["freed"]) if report["freed"] else "nothing"
        if report["deleted"]:
            headline = f"All tidy! Ghosty freed up {freed}."
        else:
            headline = "Your PC was already tidy — there was nothing safe to remove."
        lines = [headline, ""]
        for area in report["areas"]:
            if area["deleted"]:
                lines.append(f"✓ {area['name']}: {human_size(area['freed'])} removed")
        if report["skipped"]:
            lines.append(f"ℹ {report['skipped']} item(s) were left alone because an app is using them or they "
                         "were created recently. That's normal.")
        if report["needs_admin"]:
            lines += ["", "Not cleaned without administrator access: " + ", ".join(report["needs_admin"]) + ".",
                      "Click \"Elevate to administrator\" in the header, then run Quick Cleanup again to clean these too."]
        message = "\n".join(lines)
        self.log_signal.emit(f"Quick Cleanup freed {freed} ({report['deleted']} files, "
                             f"{report['skipped']} left in place)", "success")
        self._session_deep_clean_done = True
        self.notify_tray("Cleanup Complete", headline)
        self.log_activity(f"Quick Cleanup freed {freed}")
        if hasattr(self, "_refresh_dashboard_attention"):
            self._refresh_dashboard_attention()
        QMessageBox.information(self, "Quick Cleanup", message)
