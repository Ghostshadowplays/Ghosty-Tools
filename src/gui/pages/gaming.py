"""Gaming page: performance reports, Gaming Mode and 'Will it run?'."""

import logging
import os
import psutil
import re
import sys
import threading
from src.gui.dashboard import DashboardCard, PageHeader
from PyQt6.QtWidgets import QApplication, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QScrollArea, QTextEdit, QVBoxLayout, QWidget
from PyQt6.QtCore import QTimer, Qt, pyqtSignal, pyqtSlot
from src.utils.helpers import get_cpu_name, is_admin
logger = logging.getLogger(__name__)


class _DropZoneFrame(QFrame):
    """A drag-and-drop target that emits file_dropped(path) when an .exe is dropped."""
    file_dropped = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setMinimumHeight(48)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setObjectName("ExeDropZone")
        lbl = QLabel("…or drag a game's .exe file here", self)
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl.setObjectName("MutedText")
        lay = QVBoxLayout(self)
        lay.addWidget(lbl)

    def _set_drag_highlight(self, active):
        self.setProperty("dragActive", active)
        self.style().unpolish(self)
        self.style().polish(self)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            if any(u.toLocalFile().lower().endswith(".exe")
                   for u in event.mimeData().urls()):
                self._set_drag_highlight(True)
                event.acceptProposedAction()
                return
        event.ignore()

    def dragLeaveEvent(self, event):
        self._set_drag_highlight(False)

    def dropEvent(self, event):
        self._set_drag_highlight(False)
        for url in event.mimeData().urls():
            path = url.toLocalFile()
            if path.lower().endswith(".exe"):
                self.file_dropped.emit(path)
                break




class GamingPageMixin:
    # ------------------------------------------------------------------ #
    def setup_gaming_page(self):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)

        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 20, 28, 20)
        layout.setSpacing(16)

        header = PageHeader("Gaming", "See how your games run, tune Windows for play, and check whether a game "
                                      "will run on this PC.")
        layout.addWidget(header)

        from PyQt6.QtWidgets import QTabWidget
        tabs = QTabWidget()
        tabs.setObjectName("GamingTabs")
        tabs.setDocumentMode(True)
        tabs.setStyleSheet("QTabWidget#GamingTabs::pane { border: none; } "
                           "QTabWidget#GamingTabs > QTabBar { border: none; }")
        tabs.tabBar().setDrawBase(False)
        self.gaming_tabs = tabs

        def tab_page():
            holder = QWidget()
            holder_layout = QVBoxLayout(holder)
            holder_layout.setContentsMargins(0, 14, 0, 0)
            holder_layout.setSpacing(14)
            return holder, holder_layout

        # ── Tab 1: performance reports ────────────────────────────────────
        from src.gui.game_monitor import GamePerformanceCard
        reports_tab, reports_layout = tab_page()
        self.game_card = GamePerformanceCard(self)
        reports_layout.addWidget(self.game_card)
        reports_layout.addStretch()
        tabs.addTab(reports_tab, "Performance reports")
        if self._app_settings.get("game_monitor_enabled", True):
            QTimer.singleShot(4000, self._start_game_watcher)  # after start-up, so launch stays quick
        else:
            self.game_card.set_status("Off — turn on “Watch for games” to get a report after each game.")

        # ── Tab 2: Gaming Mode ────────────────────────────────────────────
        mode_tab, mode_layout = tab_page()
        gm_card = DashboardCard("")
        status_row = QHBoxLayout()
        self._gaming_status_lbl = QLabel()
        self._gaming_status_lbl.setStyleSheet("font-size:15px; font-weight:600;")
        self._update_gaming_status_label()
        status_row.addWidget(self._gaming_status_lbl)
        status_row.addStretch()
        gm_card.layout.addLayout(status_row)
        summary = QLabel("Turns on Windows Game Mode, stops background game recording and gives games priority "
                         "for the graphics card and processor. One click puts everything back.")
        summary.setObjectName("MutedText")
        summary.setWordWrap(True)
        gm_card.layout.addWidget(summary)
        details_toggle = QPushButton("What exactly changes? ▸")
        details_toggle.setFlat(True)
        details_toggle.setStyleSheet("text-align:left; padding:0; border:none; color:#b388ff;")
        details_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        gm_card.layout.addWidget(details_toggle, 0, Qt.AlignmentFlag.AlignLeft)
        info_lbl = QLabel(
            "Enables Windows Game Mode, disables Game DVR capture, and applies the supported fullscreen, GPU "
            "preference and MMCSS settings shown in the operation preview. Windows Update services and your "
            "active power plan are preserved. Revert restores the configuration captured before these changes.")
        info_lbl.setObjectName("MutedText")
        info_lbl.setWordWrap(True)
        info_lbl.hide()
        gm_card.layout.addWidget(info_lbl)
        details_toggle.clicked.connect(lambda: (info_lbl.setVisible(not info_lbl.isVisible()),
                                                details_toggle.setText("What exactly changes? ▾" if info_lbl.isVisible()
                                                                       else "What exactly changes? ▸")))

        self._gaming_admin_notice = QLabel(
            "Needs administrator rights. Click <b>Elevate to administrator</b> at the top of the window, then "
            "come back to this tab.")
        self._gaming_admin_notice.setObjectName("AdminNotice")
        self._gaming_admin_notice.setWordWrap(True)
        self._gaming_admin_notice.setVisible(sys.platform == "win32" and not is_admin())
        gm_card.layout.addWidget(self._gaming_admin_notice)

        if sys.platform != "win32":
            platform_note = QLabel("Gaming Mode is a Windows feature.")
            platform_note.setObjectName("MutedText")
            gm_card.layout.addWidget(platform_note)

        _admin = sys.platform == "win32" and is_admin()
        gm_btn_row = QHBoxLayout()
        self._gaming_enable_btn = QPushButton("Enable Gaming Mode")
        self._gaming_enable_btn.setVisible(sys.platform == "win32")
        self._gaming_enable_btn.setFixedHeight(38)
        self._gaming_enable_btn.setEnabled(_admin)
        self._gaming_enable_btn.setToolTip("" if _admin else "Requires administrator rights — click Elevate at the top")
        self._gaming_enable_btn.setObjectName("PrimaryBtn")
        self._gaming_enable_btn.clicked.connect(self._toggle_gaming_mode)
        gm_btn_row.addWidget(self._gaming_enable_btn)
        self._gaming_revert_btn = QPushButton("Undo Gaming Mode")
        self._gaming_revert_btn.setVisible(sys.platform == "win32")
        self._gaming_revert_btn.setFixedHeight(38)
        self._gaming_revert_btn.setEnabled(_admin and self._app_settings.get("gaming_mode_active", False))
        self._gaming_revert_btn.setToolTip("Restores the settings captured before Gaming Mode was turned on")
        self._gaming_revert_btn.clicked.connect(self._revert_gaming_mode)
        gm_btn_row.addWidget(self._gaming_revert_btn)
        gm_btn_row.addStretch()
        gm_card.layout.addLayout(gm_btn_row)
        mode_layout.addWidget(gm_card)
        mode_layout.addStretch()
        tabs.addTab(mode_tab, "Gaming Mode")

        # ── Tab 3: will it run? ───────────────────────────────────────────
        compat_tab, compat_layout = tab_page()
        compat_card = DashboardCard("")
        compat_desc = QLabel("Check a game's requirements against this PC before you buy or download it.")
        compat_desc.setObjectName("MutedText")
        compat_desc.setWordWrap(True)
        compat_card.layout.addWidget(compat_desc)

        search_row = QHBoxLayout()
        self._game_name_input = QLineEdit()
        self._game_name_input.setPlaceholderText("Game name, e.g. Cyberpunk 2077, Elden Ring, Fortnite…")
        self._game_name_input.setMinimumHeight(36)
        self._game_name_input.returnPressed.connect(self._analyze_game_compat)
        search_row.addWidget(self._game_name_input)
        analyze_btn = QPushButton("Check")
        analyze_btn.setFixedHeight(36)
        analyze_btn.setObjectName("PrimaryBtn")
        analyze_btn.clicked.connect(self._analyze_game_compat)
        search_row.addWidget(analyze_btn)
        compat_card.layout.addLayout(search_row)

        self._game_drop_zone = _DropZoneFrame()
        self._game_drop_zone.setFixedHeight(54)
        self._game_drop_zone.file_dropped.connect(self._on_game_exe_dropped)
        compat_card.layout.addWidget(self._game_drop_zone)

        self._gaming_specs_lbl = QLabel("Reading this PC's specs…")
        self._gaming_specs_lbl.setObjectName("MutedText")
        self._gaming_specs_lbl.setWordWrap(True)
        compat_card.layout.addWidget(self._gaming_specs_lbl)

        # Manual requirements (shown when the game isn't in the built-in list)
        self._manual_req_widget = QWidget()
        self._manual_req_widget.hide()
        mreq_layout = QVBoxLayout(self._manual_req_widget)
        mreq_layout.setContentsMargins(0, 0, 0, 0)
        mreq_layout.setSpacing(6)
        mreq_lbl = QLabel("This game isn't in Ghosty's list — type its requirements from the store page:")
        mreq_lbl.setObjectName("WarningText")
        mreq_lbl.setWordWrap(True)
        mreq_layout.addWidget(mreq_lbl)
        mreq_grid = QGridLayout()
        mreq_grid.setHorizontalSpacing(10)
        mreq_grid.setVerticalSpacing(6)

        def _mf(placeholder):
            field = QLineEdit()
            field.setPlaceholderText(placeholder)
            field.setFixedHeight(30)
            field.setMaximumWidth(120)
            return field

        mreq_grid.addWidget(QLabel(""), 0, 0)
        for column, heading in ((1, "Minimum"), (2, "Recommended")):
            label = QLabel(heading)
            label.setObjectName("MutedText")
            mreq_grid.addWidget(label, 0, column)
        rows = (("RAM (GB)", "_mreq_ram_min", "8", "_mreq_ram_rec", "16"),
                ("Processor cores", "_mreq_cpu_min", "4", "_mreq_cpu_rec", "8"),
                ("Video memory (GB)", "_mreq_vram_min", "4", "_mreq_vram_rec", "8"),
                ("Storage (GB)", "_mreq_disk_min", "50", "_mreq_disk_rec", "50"))
        for row, (label, min_attr, min_hint, rec_attr, rec_hint) in enumerate(rows, start=1):
            mreq_grid.addWidget(QLabel(label), row, 0)
            setattr(self, min_attr, _mf(f"e.g. {min_hint}"))
            setattr(self, rec_attr, _mf(f"e.g. {rec_hint}"))
            mreq_grid.addWidget(getattr(self, min_attr), row, 1)
            mreq_grid.addWidget(getattr(self, rec_attr), row, 2)
        mreq_grid.setColumnStretch(3, 1)
        mreq_layout.addLayout(mreq_grid)
        compare_btn = QPushButton("Compare with this PC")
        compare_btn.setFixedHeight(34)
        compare_btn.setObjectName("PrimaryBtn")
        compare_btn.clicked.connect(self._analyze_manual_reqs)
        mreq_layout.addWidget(compare_btn, 0, Qt.AlignmentFlag.AlignLeft)
        compat_card.layout.addWidget(self._manual_req_widget)

        self._game_results_text = QTextEdit()
        self._game_results_text.setReadOnly(True)
        self._game_results_text.setMinimumHeight(200)
        self._game_results_text.hide()
        compat_card.layout.addWidget(self._game_results_text)
        compat_layout.addWidget(compat_card)
        compat_layout.addStretch()
        tabs.addTab(compat_tab, "Will it run?")

        layout.addWidget(tabs)
        layout.addStretch()
        scroll.setWidget(page)
        self.content_stack.addWidget(scroll)

        # Fetch specs in background
        self._gaming_sys_specs = {}
        threading.Thread(target=self._fetch_gaming_page_specs, daemon=True).start()

    def _update_gaming_status_label(self):
        active = self._app_settings.get("gaming_mode_active", False)
        if active:
            self._gaming_status_lbl.setText('<span style="color:#3ecf6e">●</span> Gaming Mode is on')
        else:
            self._gaming_status_lbl.setText('<span style="color:#8a8f98">●</span> Gaming Mode is off')
        self._gaming_status_lbl.setObjectName("GoodText" if active else "MutedText")
        self._gaming_status_lbl.style().unpolish(self._gaming_status_lbl)
        self._gaming_status_lbl.style().polish(self._gaming_status_lbl)

    def _toggle_gaming_mode(self):
        if sys.platform != 'win32':
            QMessageBox.information(self, "Gaming Mode", "Gaming Mode is only available on Windows.")
            return
        from src.core.platform_tools.windows import WindowsTools
        self._gaming_enable_btn.setEnabled(False)
        self._gaming_enable_btn.setText("Applying...")

        def _run():
            success, msg = WindowsTools.toggle_gaming_mode(True)
            self._gaming_last_result = (success, msg)
            if success:
                self._app_settings["gaming_mode_active"] = True
            self._save_json(self.settings_path, self._app_settings)
            self.log_signal.emit(msg, "success" if success else "error")
            # Queue the UI update on the main thread via QMetaObject
            from PyQt6.QtCore import QMetaObject, Qt as _Qt
            QMetaObject.invokeMethod(self, "_on_gaming_mode_applied", _Qt.ConnectionType.QueuedConnection)

        threading.Thread(target=_run, daemon=True).start()

    @pyqtSlot()
    def _on_gaming_mode_applied(self):
        success, message = getattr(self, "_gaming_last_result", (False, "Gaming operation did not return a result"))
        self._gaming_enable_btn.setEnabled(is_admin())
        self._gaming_enable_btn.setText("Enable Gaming Mode")
        self._gaming_revert_btn.setEnabled(is_admin() and self._app_settings.get("gaming_mode_active", False))
        self._update_gaming_status_label()
        (QMessageBox.information if success else QMessageBox.warning)(self, "Gaming Mode", message)

    def _revert_gaming_mode(self):
        if sys.platform != 'win32':
            return
        reply = QMessageBox.question(
            self, "Revert Gaming Mode",
            "Restore the configuration captured before Gaming Mode? The recovery assessment will identify external changes and unavailable resources.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        from src.core.platform_tools.windows import WindowsTools
        self._gaming_revert_btn.setEnabled(False)
        self._gaming_revert_btn.setText("Undoing…")

        def _run():
            success, msg = WindowsTools.toggle_gaming_mode(False)
            self._gaming_last_result = (success, msg)
            if success:
                self._app_settings["gaming_mode_active"] = False
            self._save_json(self.settings_path, self._app_settings)
            self.log_signal.emit(msg, "success" if success else "error")
            from PyQt6.QtCore import QMetaObject, Qt as _Qt
            QMetaObject.invokeMethod(self, "_on_gaming_mode_reverted", _Qt.ConnectionType.QueuedConnection)

        threading.Thread(target=_run, daemon=True).start()

    @pyqtSlot()
    def _on_gaming_mode_reverted(self):
        success, message = getattr(self, "_gaming_last_result", (False, "Recovery did not return a result"))
        self._gaming_revert_btn.setEnabled(is_admin() and self._app_settings.get("gaming_mode_active", False))
        self._gaming_revert_btn.setText("Undo Gaming Mode")
        self._gaming_enable_btn.setEnabled(is_admin())
        self._update_gaming_status_label()
        (QMessageBox.information if success else QMessageBox.warning)(self, "Gaming Mode Recovery", message)

    def _fetch_gaming_page_specs(self):
        """Read the hardware a game's requirements are compared against (runs in a background thread)."""
        try:
            from src.core.gpu_telemetry import primary_gpu
            ram_gb = psutil.virtual_memory().total / (1024 ** 3)
            cpu_cores = psutil.cpu_count(logical=False) or psutil.cpu_count()
            cpu_name = get_cpu_name() or "Unknown processor"
            # The dedicated card with the most video memory — not whichever adapter Windows lists last,
            # and not WMI's AdapterRAM, which can't report more than 4 GB.
            gpu_name, gpu_vram_gb = primary_gpu()
            gpu_name = gpu_name or "Integrated graphics"
            gpu_vram_gb = gpu_vram_gb or 0.0
            # Games are often installed on another drive, so use the fixed drive with the most free space.
            disk_free_gb, disk_label = 0.0, ""
            for part in psutil.disk_partitions(all=False):
                if sys.platform == "win32" and "fixed" not in part.opts:
                    continue
                try:
                    free = psutil.disk_usage(part.mountpoint).free / (1024 ** 3)
                except (OSError, PermissionError):
                    continue
                if free > disk_free_gb:
                    disk_free_gb, disk_label = free, part.mountpoint.rstrip("\\/") or part.mountpoint
            self._gaming_sys_specs = {
                "ram_gb": ram_gb, "cpu_cores": cpu_cores, "cpu_name": cpu_name, "gpu_vram_gb": gpu_vram_gb,
                "gpu_name": gpu_name, "disk_free_gb": disk_free_gb, "disk_label": disk_label,
            }
            short_cpu = re.sub(r"\(R\)|\(TM\)|CPU|@.*$|\d+-Core Processor", "", cpu_name).strip()
            spec_text = (f"<b>This PC:</b> {short_cpu} ({cpu_cores} cores) · {ram_gb:.0f} GB RAM · "
                         f"{gpu_name} ({gpu_vram_gb:g} GB) · {disk_free_gb:.0f} GB free on {disk_label or 'disk'}")
            from PyQt6.QtCore import QMetaObject, Q_ARG
            QMetaObject.invokeMethod(self._gaming_specs_lbl, "setText", Qt.ConnectionType.QueuedConnection,
                                     Q_ARG(str, spec_text))
        except Exception:
            logger.warning("Couldn't read hardware for the game compatibility check", exc_info=True)

    @staticmethod
    def _lookup_steam_game_name(exe_path: str) -> str:
        """Try to find the Steam game name for a dropped exe by reading appmanifest ACF files."""
        try:
            exe_dir = os.path.dirname(os.path.abspath(exe_path))
            # Walk up until we find a 'steamapps/common' ancestor
            steamapps_dir = None
            check = exe_dir
            for _ in range(6):
                parent = os.path.dirname(check)
                if os.path.basename(check).lower() == "common":
                    candidate = os.path.dirname(check)  # steamapps dir
                    if os.path.isdir(candidate):
                        steamapps_dir = candidate
                    break
                check = parent
                if check == parent:
                    break
            if not steamapps_dir:
                # Also check common Steam install locations directly
                common_steam_roots = [
                    r"C:\Program Files (x86)\Steam\steamapps",
                    r"C:\Program Files\Steam\steamapps",
                    os.path.expanduser("~/.steam/steam/steamapps"),
                    os.path.expanduser("~/Library/Application Support/Steam/steamapps"),
                ]
                for root in common_steam_roots:
                    common = os.path.join(root, "common")
                    if os.path.isdir(common) and exe_dir.startswith(common):
                        steamapps_dir = root
                        break
            if not steamapps_dir:
                return ""
            # The install dir is the top-level folder inside 'common' for this game
            common_path = os.path.join(steamapps_dir, "common")
            rel = os.path.relpath(exe_dir, common_path)
            install_dir = rel.split(os.sep)[0]  # first path component
            # Scan all appmanifest_*.acf files for a matching installdir
            for acf_name in os.listdir(steamapps_dir):
                if not (acf_name.startswith("appmanifest_") and acf_name.endswith(".acf")):
                    continue
                acf_path = os.path.join(steamapps_dir, acf_name)
                try:
                    with open(acf_path, "r", encoding="utf-8", errors="replace") as f:
                        acf_text = f.read()
                    # Simple key/value parse — no need for a full VDF parser
                    acf_installdir = ""
                    acf_name_val = ""
                    for line in acf_text.splitlines():
                        line = line.strip()
                        if line.startswith('"installdir"'):
                            acf_installdir = line.split('"')[3]
                        elif line.startswith('"name"'):
                            acf_name_val = line.split('"')[3]
                    if acf_installdir.lower() == install_dir.lower() and acf_name_val:
                        return acf_name_val
                except Exception:
                    continue
        except Exception:
            pass
        return ""

    def _on_game_exe_dropped(self, path):
        """Called when a .exe is dropped onto the drop zone."""
        name = os.path.splitext(os.path.basename(path))[0]
        # 1. Try Steam ACF lookup first — most reliable for Steam games
        steam_name = self._lookup_steam_game_name(path)
        if steam_name:
            name = steam_name
        elif sys.platform == "win32":
            # 2. Fall back to PE VersionInfo.ProductName
            try:
                from src.utils.helpers import run_command
                ps = f"(Get-Item '{path}').VersionInfo.ProductName"
                res = run_command(["powershell", "-NoProfile", "-Command", ps], timeout=5)
                product = res.stdout.strip()
                if product and product.lower() not in ("", "null"):
                    name = product
            except Exception:
                pass
        self._game_name_input.setText(name)
        self._analyze_game_compat()

    def _analyze_game_compat(self):
        query = self._game_name_input.text().strip()
        if not query:
            return
        self._manual_req_widget.hide()
        self._game_results_text.clear()

        entry = self._GAME_DB.get(query.lower())
        if not entry:
            for key, val in self._GAME_DB.items():
                if query.lower() in key or key in query.lower():
                    entry = val
                    break

        if not entry:
            self._manual_req_widget.show()
            self._game_results_text.setHtml(
                f"<p>&#9888; <b>{query}</b> is not in the built-in database.</p>"
                "<p>Enter the game's minimum and recommended requirements above, "
                "then click <b>Compare with my specs</b>.</p>"
            )
            self._game_results_text.show()
            return

        self._manual_req_widget.hide()
        self._render_compat_result(entry["name"], entry["min"], entry["rec"])

    def _analyze_manual_reqs(self):
        def _f(widget, default=0.0):
            try:
                return float(widget.text().strip()) if widget.text().strip() else default
            except ValueError:
                return default

        mn = {
            "ram_gb": _f(self._mreq_ram_min),
            "cpu_cores": _f(self._mreq_cpu_min),
            "gpu_vram_gb": _f(self._mreq_vram_min),
            "storage_gb": _f(self._mreq_disk_min),
        }
        rc = {
            "ram_gb": _f(self._mreq_ram_rec) or mn["ram_gb"],
            "cpu_cores": _f(self._mreq_cpu_rec) or mn["cpu_cores"],
            "gpu_vram_gb": _f(self._mreq_vram_rec) or mn["gpu_vram_gb"],
            "storage_gb": _f(self._mreq_disk_rec) or mn["storage_gb"],
        }
        if not any(mn.values()):
            QMessageBox.warning(self, "No Requirements", "Please enter at least one requirement field.")
            return
        game_name = self._game_name_input.text().strip() or "Custom Game"
        self._render_compat_result(game_name, mn, rc)

    def _render_compat_result(self, game_name, mn, rc):
        theme = self.theme_manager
        colors = theme.get_theme_colors()
        background = colors["background"]
        good, warning, problem = (theme.status_color(role, background) for role in ("good", "warning", "problem"))
        if not self._gaming_sys_specs:
            self._game_results_text.setHtml(
                "<p>Still detecting system specs — please wait a moment and try again.</p>"
            )
            self._game_results_text.show()
            return

        s = self._gaming_sys_specs

        def check(label, have, need_min, need_rec, unit="", digits=1):
            if not need_min and not need_rec:
                return ""
            ok_rec = have >= need_rec if need_rec else True
            ok_min = have >= need_min if need_min else True
            if ok_rec:
                icon, color, verdict = "&#10003;", good, "Exceeds recommended"
            elif ok_min:
                icon, color = "&#9888;", warning
                verdict = f"Meets minimum (rec: {need_rec}{unit})" if need_rec else "Meets minimum"
            else:
                icon, color = "&#10007;", problem
                verdict = f"Below minimum (need: {need_min}{unit}, rec: {need_rec}{unit})"
            return (
                f"<tr><td style='padding:3px 8px; '>{label}</td>"
                f"<td style='padding:3px 8px; '>{have:.{digits}f}{unit}</td>"
                f"<td style='padding:3px 8px; color:{color};'>{icon} {verdict}</td></tr>"
            )

        rows = (
            check("RAM", s["ram_gb"], mn["ram_gb"], rc["ram_gb"], " GB", 0) +
            check("Processor cores", float(s["cpu_cores"]), float(mn["cpu_cores"]), float(rc["cpu_cores"]), "", 0) +
            check("Video memory", s["gpu_vram_gb"], mn["gpu_vram_gb"], rc["gpu_vram_gb"], " GB") +
            check(f"Free space ({s.get('disk_label') or 'disk'})", s["disk_free_gb"], mn["storage_gb"],
                  rc["storage_gb"], " GB", 0)
        )
        checks = [
            (s["ram_gb"], mn["ram_gb"], rc["ram_gb"]),
            (float(s["cpu_cores"]), float(mn["cpu_cores"]), float(rc["cpu_cores"])),
            (s["gpu_vram_gb"], mn["gpu_vram_gb"], rc["gpu_vram_gb"]),
            (s["disk_free_gb"], mn["storage_gb"], rc["storage_gb"]),
        ]
        score = sum(25 if h >= r else (12 if h >= m else 0) for h, m, r in checks if m or r)
        if score >= 90:
            verdict_color, verdict_text = good, "Ready to Play (High Settings)"
        elif score >= 60:
            verdict_color, verdict_text = warning, "Playable (Low/Medium Settings)"
        elif score >= 30:
            verdict_color, verdict_text = warning, "Barely Playable (Minimum Settings)"
        else:
            verdict_color, verdict_text = problem, "Not Recommended"

        self._game_results_text.setHtml(
            f"<h3 style='margin:0 0 6px 0;'>{game_name}</h3>"
            f"<p style='color:{verdict_color}; font-size:14px; margin:0 0 10px 0;'>"
            f"<b>Compatibility Score: {score}/100 &mdash; {verdict_text}</b></p>"
            f"<table style='width:100%; border-collapse:collapse;'>"
            f"<tr>"
            f"<th style='text-align:left; padding:4px 8px; '>Part</th>"
            f"<th style='text-align:left; padding:4px 8px; '>This PC</th>"
            f"<th style='text-align:left; padding:4px 8px; '>Status</th></tr>"
            f"{rows}</table>"
        )
        self._game_results_text.show()


    # ── Game performance monitor ─────────────────────────────────────────
    def set_game_monitor_enabled(self, enabled):
        self._app_settings["game_monitor_enabled"] = bool(enabled)
        self._save_json(self.settings_path, self._app_settings)
        if enabled:
            self._start_game_watcher()
        else:
            self._stop_game_watcher()
            self.game_card.set_status("Off — tick the box above to get a report after each game.")

    def _start_game_watcher(self):
        from src.gui.game_monitor import GameWatcher
        if not self._app_settings.get("game_monitor_enabled", True):
            return
        watcher = getattr(self, "_game_watcher", None)
        if watcher is not None and watcher.isRunning():
            return
        screen = QApplication.primaryScreen()
        watcher = GameWatcher(screen.refreshRate() if screen else None, self)
        watcher.status.connect(self.game_card.set_status)
        watcher.session_finished.connect(self._on_game_report)
        self._game_watcher = watcher
        if not getattr(self, "_game_watcher_quit_hooked", False):
            QApplication.instance().aboutToQuit.connect(self._stop_game_watcher)
            self._game_watcher_quit_hooked = True
        watcher.start()

    def _stop_game_watcher(self):
        watcher = getattr(self, "_game_watcher", None)
        if watcher is not None and watcher.isRunning():
            watcher.stop()
            watcher.wait(8000)  # lets a game in progress save its report

    def _on_game_report(self, report):
        self._latest_game_report = report
        self.game_card.refresh_reports()
        verdict = report.get("verdict", {}).get("title", "Report ready")
        self.log_activity(f"Game report: {report.get('game')} — {verdict}")
        if hasattr(self, "tray_icon") and not getattr(self, "_game_tray_hooked", False):
            self.tray_icon.messageClicked.connect(self._open_latest_game_report)
            self._game_tray_hooked = True
        self.notify_tray(f"{report.get('game')} report ready", f"{verdict}. Click to see which settings to change.",
                         ms=8000, kind="game_report")

    def _open_latest_game_report(self):
        report = getattr(self, "_latest_game_report", None)
        if report and getattr(self, "_tray_message_kind", None) == "game_report":
            from src.gui.game_monitor import GameReportDialog
            self.show_and_raise()
            self._game_report_dialog = GameReportDialog(report, self)
            self._game_report_dialog.show()

    def toggle_game_mode_tray(self):
        """Toggle Windows Game Mode from tray."""
        from src.core.platform_tools.windows import WindowsTools
        success, msg = WindowsTools.toggle_gaming_mode(enable=True) # For now just enable or toggle
        self.log_to_terminal(msg, "info" if success else "error")
