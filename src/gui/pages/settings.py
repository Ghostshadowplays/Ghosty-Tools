"""Settings page: preferences, start-up and desktop shortcut."""

import os
import subprocess
import sys
from src.gui.dashboard import DashboardCard, PageHeader
from PyQt6.QtWidgets import QCheckBox, QComboBox, QFormLayout, QFrame, QLabel, QMessageBox, QScrollArea, QVBoxLayout, QWidget
try:
    import winreg
except Exception:
    winreg = None
CREATE_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


class SettingsPageMixin:
    # ------------------------------------------------------------------ #
    #  SETTINGS PAGE                                                       #
    # ------------------------------------------------------------------ #
    def setup_settings_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 20, 28, 20)
        layout.setSpacing(16)

        header = PageHeader("Settings", "App preferences and startup management")
        layout.addWidget(header)

        # ── General preferences ────────────────────────────────────────
        general_card = DashboardCard("GENERAL")

        self._s_minimize_tray = QCheckBox("Minimize to tray when window is closed")
        self._s_minimize_tray.setChecked(self._app_settings.get("minimize_to_tray", False))
        self._s_minimize_tray.stateChanged.connect(self._save_general_settings)
        general_card.layout.addWidget(self._s_minimize_tray)

        # Alert refresh interval
        preferences = QFormLayout()
        preferences.setHorizontalSpacing(16)
        preferences.setVerticalSpacing(10)
        alert_label = QLabel("Alert refresh interval:")
        self._s_alert_interval = QComboBox()
        self._s_alert_interval.addItems(["30 seconds", "60 seconds", "2 minutes", "5 minutes"])
        sec_map = {30: 0, 60: 1, 120: 2, 300: 3}
        cur_sec = self._app_settings.get("alert_refresh_sec", 60)
        self._s_alert_interval.setCurrentIndex(sec_map.get(cur_sec, 1))
        self._s_alert_interval.currentIndexChanged.connect(self._save_general_settings)
        preferences.addRow(alert_label, self._s_alert_interval)

        # Startup page selector
        startup_label = QLabel("Open on startup:")
        self._s_startup_page = QComboBox()
        for page_index, button in enumerate(self.nav_buttons):
            if page_index not in self._unavailable_nav:
                self._s_startup_page.addItem(button.text(), page_index)
        startup_row = self._s_startup_page.findData(self._app_settings.get("startup_page", 0))
        self._s_startup_page.setCurrentIndex(max(0, startup_row))
        self._s_startup_page.currentIndexChanged.connect(self._save_general_settings)
        preferences.addRow(startup_label, self._s_startup_page)
        for combo in (self._s_alert_interval, self._s_startup_page):
            combo.setMinimumWidth(220)
            combo.setMaximumWidth(320)  # short choices don't need the full page width
        preferences.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint)
        general_card.layout.addLayout(preferences)

        layout.addWidget(general_card)

        # ── Startup with Windows (Windows only) ────────────────────────
        if sys.platform == "win32":
            startup_card = DashboardCard("STARTUP MANAGER — WINDOWS")
            win_note = QLabel(
                "Control whether Ghosty Tools launches automatically when Windows starts."
            )
            win_note.setWordWrap(True)
            win_note.setObjectName("MutedText")
            startup_card.layout.addWidget(win_note)

            self._s_start_windows = QCheckBox("Launch Ghosty Tools at Windows startup")
            self._s_start_windows.setChecked(self._app_settings.get("start_with_windows", False))
            self._s_start_windows.stateChanged.connect(self._apply_windows_startup)
            startup_card.layout.addWidget(self._s_start_windows)

            win_status = QLabel()
            win_status.setObjectName("MutedText")
            startup_card.layout.addWidget(win_status)
            self._s_win_startup_status = win_status
            self._refresh_win_startup_status()

            layout.addWidget(startup_card)

        # ── Startup with Linux (autostart .desktop file) ───────────────
        elif sys.platform not in ("win32", "darwin"):
            startup_card = DashboardCard("STARTUP MANAGER — LINUX")
            linux_note = QLabel(
                "Adds or removes a .desktop autostart entry for your desktop environment."
            )
            linux_note.setWordWrap(True)
            linux_note.setObjectName("MutedText")
            startup_card.layout.addWidget(linux_note)

            self._s_start_linux = QCheckBox("Launch Ghosty Tools at login")
            self._s_start_linux.setChecked(self._linux_autostart_exists())
            self._s_start_linux.stateChanged.connect(self._apply_linux_startup)
            startup_card.layout.addWidget(self._s_start_linux)

            layout.addWidget(startup_card)

        layout.addWidget(self._build_ai_summary_card())

        layout.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(page)
        self.content_stack.addWidget(scroll)

    def _save_general_settings(self):
        """Persist general settings from the Settings page UI."""
        sec_values = [30, 60, 120, 300]
        idx = self._s_alert_interval.currentIndex()
        new_sec = sec_values[idx] if 0 <= idx < len(sec_values) else 60

        self._app_settings["minimize_to_tray"] = self._s_minimize_tray.isChecked()
        self._app_settings["alert_refresh_sec"] = new_sec
        self._app_settings["startup_page"] = self._s_startup_page.currentData()
        self._save_json(self.settings_path, self._app_settings)

        # Apply alert refresh interval live
        if hasattr(self, 'alerts_timer'):
            self.alerts_timer.setInterval(new_sec * 1000)

    # ── Windows startup helpers ─────────────────────────────────────────
    def _refresh_win_startup_status(self):
        if not hasattr(self, '_s_win_startup_status') or winreg is None:
            return
        was_blocked = self._s_start_windows.blockSignals(True)
        try:
            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"SOFTWARE\Microsoft\Windows\CurrentVersion\Run",
                0, winreg.KEY_READ
            )
            try:
                winreg.QueryValueEx(key, "GhostyTools")
                self._s_win_startup_status.setText("Status: registered in registry ✓")
                self._s_start_windows.setChecked(True)
            except FileNotFoundError:
                self._s_win_startup_status.setText("Status: not in startup registry")
                self._s_start_windows.setChecked(False)
            winreg.CloseKey(key)
        except Exception as e:
            self._s_win_startup_status.setText(f"Status: could not read registry ({e})")
        finally:
            self._s_start_windows.blockSignals(was_blocked)

    def _apply_windows_startup(self):
        if sys.platform != "win32":
            return
        from src.core.recovery.integration import registry_operation, run_operations
        enabled = self._s_start_windows.isChecked()
        executable = sys.executable
        if not getattr(sys, 'frozen', False):
            executable = f'"{sys.executable}" "{os.path.join(self.project_root, "main.py")}"'
        else:
            executable = f'"{executable}"'
        operation = registry_operation("startup", executable, exists=enabled)
        def finished(outcome):
            self.recovery_controller._report(outcome)
            self._refresh_win_startup_status()
        self.recovery_controller.submit(lambda: run_operations("Change Ghosty Tools startup", [operation]), finished)

    # ── Linux autostart helpers ─────────────────────────────────────────
    def _linux_autostart_path(self):
        autostart_dir = os.path.join(os.path.expanduser("~"), ".config", "autostart")
        return os.path.join(autostart_dir, "ghostytools.desktop")

    def _linux_autostart_exists(self):
        return os.path.exists(self._linux_autostart_path())

    def _apply_linux_startup(self):
        enabled = self._s_start_linux.isChecked()
        desktop_file = self._linux_autostart_path()
        autostart_dir = os.path.dirname(desktop_file)
        try:
            if enabled:
                os.makedirs(autostart_dir, exist_ok=True)
                exe = sys.executable
                content = (
                    "[Desktop Entry]\n"
                    "Type=Application\n"
                    "Name=Ghosty Tools\n"
                    f"Exec={exe}\n"
                    "Hidden=false\n"
                    "NoDisplay=false\n"
                    "X-GNOME-Autostart-enabled=true\n"
                    "Comment=GhostyWare system utility\n"
                )
                with open(desktop_file, 'w') as f:
                    f.write(content)
                self.log_signal.emit("Autostart entry created for Linux.", "success")
                self.log_activity("Enabled Linux autostart")
            else:
                if os.path.exists(desktop_file):
                    os.remove(desktop_file)
                    self.log_signal.emit("Autostart entry removed.", "info")
                    self.log_activity("Disabled Linux autostart")
        except Exception as e:
            self.log_signal.emit(f"Failed to update Linux autostart: {e}", "error")

    def _create_desktop_shortcut(self):
        """Create a desktop shortcut pointing to this executable."""
        try:
            if getattr(sys, 'frozen', False):
                target = sys.executable
            else:
                target = os.path.abspath(sys.argv[0])

            desktop = os.path.join(os.environ.get('USERPROFILE', os.path.expanduser('~')), 'Desktop')
            icon_path = os.path.join(self.project_root, "images", "ghosty icon.ico")
            shortcut_path = os.path.join(desktop, "Ghosty Tools.lnk")

            ps_cmd = (
                f"$ws = New-Object -ComObject WScript.Shell; "
                f"$sc = $ws.CreateShortcut('{shortcut_path}'); "
                f"$sc.TargetPath = '{target}'; "
                f"$sc.WorkingDirectory = '{os.path.dirname(target)}'; "
            )
            if os.path.exists(icon_path):
                ps_cmd += f"$sc.IconLocation = '{icon_path}'; "
            ps_cmd += "$sc.Description = 'Ghosty Tools - System Utility'; $sc.Save()"

            subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps_cmd],
                shell=False,
                creationflags=CREATE_NO_WINDOW
            )
            self.log_signal.emit("Desktop shortcut created successfully.", "success")
        except Exception as e:
            self.log_signal.emit(f"Failed to create desktop shortcut: {e}", "error")
