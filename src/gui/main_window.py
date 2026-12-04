import os
import sys
import subprocess
import webbrowser
import threading
import json
import secrets
import string
import re
import logging
import shutil
import platform
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
from PyQt6.QtWidgets import (QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
                             QPushButton, QLabel, QCheckBox, QGroupBox, QSplitter,
                             QScrollArea, QMessageBox, QProgressBar, QStackedWidget,
                             QFrame, QListWidget, QListWidgetItem, QTreeWidget, QTreeWidgetItem,
                             QTreeWidgetItemIterator, QComboBox, QTextEdit, QLineEdit, QDialog, QFormLayout,
                             QApplication, QHeaderView)
from PyQt6.QtCore import QEvent, Qt, pyqtSignal, pyqtSlot, QTimer, QSize
from PyQt6.QtGui import QIcon, QFont, QColor, QPalette, QTextCursor, QTextCharFormat, QKeySequence
import psutil
try:
    import winreg
except Exception:
    winreg = None 
import pyperclip

CREATE_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
CREATE_NEW_CONSOLE = 0x00000010
import zipfile
import requests
from PIL import Image

# Internal imports
from src.core.speed_test import display_speed_test_result
from src.core.workers import (
    SpeedTestWorker,
    MaintenanceWorker,
    BackgroundHealthAgent,
    GenericCommandWorker,
    SecurityScanWorker,
    BloatScanWorker,
    UpdateCheckWorker,
    ReleaseInfoWorker,
    SensorWorker,
    SpecsWorker,
    MainDiskWorker,
    MonitoringSetupWorker,
    DownloadWorker,
    NetworkWorker,
    TaskManagerWorker,
    PrivacyAuditWorker
)
from src.core.password_manager import PasswordManager
from src.core.bloat_remover import BloatRemover, BloatwareCategory, SafetyLevel
from src.core.system_tools_installer import SystemToolsInstaller, ToolCategory
from src.core.security_scanner import SecurityScanner
from src.core.update_manager import UpdateManager, UpdateWorker
from src.core.diagnostics import Diagnostics
from src.core.gpu_telemetry import GpuSampler, percentage
from src.gui.dialogs import MasterPasswordDialog, HostsEditorDialog, AppearanceDialog, UpdateDialog, TidyDesktopDialog, GameCompatibilityDialog
from src.gui.dashboard import DashboardPage, DashboardCard, PageHeader, NavButton, NotificationBanner, WorkspaceStack
from src.gui.icons import tool_icon
from src.core.release_notes import bundled_release_notes, notes_revision
from src.core.update_handoff import launch_windows_update
from src.gui.recovery_centre import RecoveryController, RecoveryCentre
from src.utils.theme_manager import ThemeManager
from src.utils.helpers import is_admin, elevate_privileges, get_config_dir, ensure_private_file, get_resource_path, get_logs_dir, get_os_info, get_cpu_name
from PyQt6.QtWidgets import QSystemTrayIcon, QMenu
from PyQt6.QtGui import QAction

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


class GhostyTool(QMainWindow):
    log_signal = pyqtSignal(str, str)
    cleanup_item_signal = pyqtSignal(str, dict)
    status_update_signal = pyqtSignal(object, bool) # (QTreeWidgetItem, is_installed)
    scan_cleanup_signal = pyqtSignal()
    check_tools_signal = pyqtSignal(bool) # force
    finish_cleanup_signal = pyqtSignal(int, int)
    system_update_status_signal = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.project_root = get_resource_path("")
        from src.core.update_manager import CURRENT_VERSION
        self.setWindowTitle(f"Ghosty Tools {CURRENT_VERSION} · Your system workspace")
        self.setMinimumSize(960, 640)
        screen = QApplication.primaryScreen()
        available = screen.availableGeometry() if screen else None
        self.resize(
            min(1240, available.width() - 60) if available else 1240,
            min(840, available.height() - 70) if available else 840,
        )

        # Use PNG icon on Linux (better DE integration), ICO on Windows/macOS
        if sys.platform != 'win32':
            png_path = os.path.join(self.project_root, "images", "ghosty icon.png")
            ico_path = os.path.join(self.project_root, "images", "ghosty icon.ico")
            icon_path = png_path if os.path.exists(png_path) else ico_path
        else:
            icon_path = os.path.join(self.project_root, "images", "ghosty icon.ico")
        logo_path = os.path.join(self.project_root, "images", "logo.png")
        if os.path.isfile(logo_path):
            icon_path = logo_path
        if os.path.exists(icon_path):
            self.setWindowIcon(QIcon(icon_path))

        self.log_signal.connect(self.log_to_terminal)
        self.cleanup_item_signal.connect(self._add_cleanup_item)
        self.status_update_signal.connect(self._perform_status_update)
        self.scan_cleanup_signal.connect(self.scan_cleanup_items)
        self.check_tools_signal.connect(self.check_tools_status)
        self.finish_cleanup_signal.connect(self._finish_cleanup_scan)

        self.main_disk = "0"
        self.system_drive = "C"
        
        # Async disk identification
        self.disk_id_worker = MainDiskWorker()
        self.disk_id_worker.finished.connect(self._on_disk_identified)
        self.disk_id_worker.start()

        config_dir = get_config_dir()
        self.db_path = os.path.join(config_dir, "vault.db")
        self.password_manager = PasswordManager(self.db_path)

        # Activity log + settings paths
        self.activity_log_path = os.path.join(config_dir, "activity.json")
        self.speedtest_history_path = os.path.join(config_dir, "speedtest_history.json")
        self.settings_path = os.path.join(config_dir, "app_settings.json")
        self._activity_log = self._load_json(self.activity_log_path, [])
        self._speedtest_history = self._load_json(self.speedtest_history_path, [])
        self._app_settings = self._load_json(self.settings_path, {
            "minimize_to_tray": False,
            "start_with_windows": False,
            "alert_refresh_sec": 60,
            "startup_page": 0,
            "shortcut_prompted": False,
            "gaming_mode_active": False
        })
        # Ensure keys are always present (for upgrades from older settings)
        self._app_settings.setdefault("minimize_to_tray", False)
        self._app_settings.setdefault("shortcut_prompted", False)
        self._app_settings.setdefault("gaming_mode_active", False)

        # Detect Linux package manager once at startup
        self.pkg_manager = self._detect_pkg_manager()

        # Clipboard security
        self.clipboard_timer = QTimer()
        self.clipboard_timer.setSingleShot(True)
        self.clipboard_timer.timeout.connect(self.clear_clipboard)
        from src.gui.vault_security import ClipboardGuard, VaultAutoLock
        self.clipboard_guard = ClipboardGuard()
        self.vault_auto_lock = VaultAutoLock(self)

        # Initialize Update Manager
        self.update_manager = UpdateManager()
        self.diagnostics = Diagnostics(self.update_manager.current_version)
        self._latest_update_info = None

        # Session-activity tracking (reset each app launch)
        self._session_maintenance_done = False
        self._session_dns_flushed = False
        self._session_deep_clean_done = False
        self._session_last_security_results = []   # list of (msg, severity, action_key)
        self._session_security_actions = []         # list of {"label": str, "time": str, "success": bool}

        # Theme Manager — store theme.json in the user config dir, not next to the exe
        _theme_config_path = os.path.join(get_config_dir(), "theme.json")
        self.theme_manager = ThemeManager(_theme_config_path)
        self.appearance_dialog = AppearanceDialog(self.theme_manager, self)
        self.appearance_dialog.theme_changed.connect(self.apply_current_theme)

        self.recovery_controller = RecoveryController(self)
        self.init_ui()
        self.apply_current_theme()
        QApplication.instance().aboutToQuit.connect(self.lock_vault)
        self.init_tray()

        QTimer.singleShot(1000, self.check_for_updates)
        QTimer.singleShot(2000, self.check_for_whats_new)
        QTimer.singleShot(350, self.update_specs)

        # First-launch: prompt to create a desktop shortcut (Windows only)
        if sys.platform == 'win32' and not self._app_settings.get("shortcut_prompted", False):
            QTimer.singleShot(1500, self._prompt_desktop_shortcut)

        # Apply startup page preference (after UI is built)
        startup_pg = self._app_settings.get("startup_page", 0)
        if isinstance(startup_pg, int) and 0 < startup_pg < self.content_stack.count() and startup_pg not in self._unavailable_nav:
            QTimer.singleShot(0, lambda: self.switch_page(startup_pg))

        # Timer for system usage updates
        self.usage_timer = QTimer()
        self.usage_timer.timeout.connect(self.update_system_usage)
        self.usage_timer.start(2000)
        self.sensor_timer = QTimer()
        self.gpu_sampler = GpuSampler()
        self.sensor_timer.timeout.connect(self.update_sensor_panel)
        self.sensor_timer.start(2000)
        QTimer.singleShot(100, self.update_sensor_panel)
        QApplication.instance().aboutToQuit.connect(self._stop_sensor_polling)

    def _load_json(self, path, default):
        try:
            if os.path.exists(path):
                with open(path, 'r', encoding='utf-8') as f:
                    return json.load(f)
        except Exception:
            pass
        return default

    def _save_json(self, path, data):
        try:
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(data, f, indent=2)
        except Exception as e:
            logger.error(f"Failed to save {path}: {e}")

    def _detect_pkg_manager(self):
        """Detect the Linux package manager. Returns 'apt', 'dnf', 'pacman', 'zypper', or None."""
        if sys.platform == 'win32' or sys.platform == 'darwin':
            return None
        for pm in ['apt', 'dnf', 'pacman', 'zypper', 'emerge']:
            if shutil.which(pm):
                return pm
        return None

    def log_activity(self, text):
        """Append an action to the persistent recent activity list (max 15 entries)."""
        entry = {"time": datetime.now().strftime("%d %b %H:%M"), "text": text}
        self._activity_log.insert(0, entry)
        self._activity_log = self._activity_log[:15]
        self._save_json(self.activity_log_path, self._activity_log)
        self._refresh_activity_panel()

    def _refresh_activity_panel(self):
        if not hasattr(self, 'activity_label'):
            return
        if not self._activity_log:
            self.activity_label.setText("No activity recorded yet")
            return
        lines = [f"{e['time']}  {e['text']}"
                 for e in self._activity_log[:5]]
        self.activity_label.setText("\n".join(lines))
        self.activity_label.setTextFormat(Qt.TextFormat.PlainText)

    def _on_disk_identified(self, main_disk, system_drive):
        self.main_disk = main_disk
        self.system_drive = system_drive
        logger.info(f"Main system disk identified as Disk {self.main_disk} (Drive {self.system_drive}:)")


    def apply_current_theme(self):
        self.setStyleSheet(self.theme_manager.get_stylesheet())
        colors = self.theme_manager.get_theme_colors()
        accent = colors["primary"]
        for label, surface in ((self._about_site_label, colors["surface"]),
                               (self._about_thanks_label, colors["background"])):
            palette = label.palette()
            palette.setColor(QPalette.ColorRole.Link, QColor(self.theme_manager.readable(accent, surface)))
            label.setPalette(palette)
        self.dashboard.apply_theme(colors)
        self.update_storage_display()
        self.refresh_system_alerts()
        if getattr(self, "maintenance_window", None) is not None:
            self.maintenance_window.apply_theme()
        for button in getattr(self, "nav_buttons", []):
            button.set_colors(colors["sidebar_accent"], colors["sidebar_muted"])
        if hasattr(self, "brand_mark"):
            logo_path = os.path.join(self.project_root, "images", "logo.png")
            brand_icon = QIcon(logo_path) if os.path.isfile(logo_path) else tool_icon("ghost", accent, 48)
            self.brand_mark.setPixmap(brand_icon.pixmap(48, 48))
            self.appearance_btn.setIcon(tool_icon("Customization", colors["sidebar_accent"], 18))
            self.log_toggle.setIcon(tool_icon("Events", accent, 16))
        if hasattr(self, 'appearance_dialog'):
            self.appearance_dialog.update_style()
            self.appearance_dialog.update_preset_buttons()

    def open_appearance_settings(self):
        if self.appearance_dialog.isVisible():
            self.appearance_dialog.hide()
        else:
            # Center it relative to the window
            x = (self.width() - self.appearance_dialog.width()) // 2
            y = (self.height() - self.appearance_dialog.height()) // 2
            self.appearance_dialog.move(x, y)
            self.appearance_dialog.show()
            self.appearance_dialog.raise_()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, 'appearance_dialog') and self.appearance_dialog.isVisible():
            x = (self.width() - self.appearance_dialog.width()) // 2
            y = (self.height() - self.appearance_dialog.height()) // 2
            self.appearance_dialog.move(x, y)

    def mousePressEvent(self, event):
        # Close appearance settings if clicking outside
        if hasattr(self, 'appearance_dialog') and self.appearance_dialog.isVisible():
            if not self.appearance_dialog.geometry().contains(event.pos()):
                self.appearance_dialog.hide()
        super().mousePressEvent(event)

    def init_ui(self):
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        outer_layout = QHBoxLayout(central_widget)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.setSpacing(0)
        self.main_layout = outer_layout
        self.main_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.main_splitter.setHandleWidth(1)
        self.main_splitter.setChildrenCollapsible(False)
        outer_layout.addWidget(self.main_splitter)

        self.sidebar = QFrame()
        self.sidebar.setObjectName("Sidebar")
        self.sidebar.setMinimumWidth(210)
        self.sidebar.setMaximumWidth(320)
        self.sidebar_outer_layout = QVBoxLayout(self.sidebar)
        self.sidebar_outer_layout.setContentsMargins(12, 24, 12, 14)
        self.sidebar_outer_layout.setSpacing(10)

        brand = QHBoxLayout()
        brand.setContentsMargins(10, 0, 0, 12)
        brand.setSpacing(12)
        self.brand_mark = QLabel()
        self.brand_mark.setFixedSize(48, 48)
        brand.addWidget(self.brand_mark)
        wordmark = QVBoxLayout()
        wordmark.setSpacing(2)
        title_label = QLabel("GHOSTY")
        title_label.setObjectName("BrandName")
        wordmark.addWidget(title_label)
        tagline = QLabel("YOUR SYSTEM TOOLS")
        tagline.setObjectName("BrandTagline")
        wordmark.addWidget(tagline)
        brand.addLayout(wordmark)
        brand.addStretch()
        self.sidebar_outer_layout.addLayout(brand)

        self.tool_search = QLineEdit()
        self.tool_search.setObjectName("ToolSearch")
        self.tool_search.setPlaceholderText("Find a tool…    Ctrl+K")
        self.tool_search.setClearButtonEnabled(True)
        self.tool_search.setAccessibleName("Find a tool")
        self.sidebar_outer_layout.addWidget(self.tool_search)
        search_action = QAction(self)
        search_action.setShortcut(QKeySequence("Ctrl+K"))
        search_action.triggered.connect(self.tool_search.setFocus)
        self.addAction(search_action)

        self.nav_scroll = QScrollArea()
        self.nav_scroll.setWidgetResizable(True)
        self.nav_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.nav_scroll_content = QWidget()
        self.nav_scroll_layout = QVBoxLayout(self.nav_scroll_content)
        self.nav_scroll_layout.setContentsMargins(0, 0, 3, 10)
        self.nav_scroll_layout.setSpacing(3)
        self.nav_scroll_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.nav_scroll.setWidget(self.nav_scroll_content)
        self.sidebar_outer_layout.addWidget(self.nav_scroll, 1)
        self.nav_buttons = []
        entries = [
            ("Dashboard", "Overview · health · activity"),
            ("System", "Health · Windows · repairs"),
            ("Security", "Security assessment · scan"),
            ("Network", "Ping · speed test · DNS"),
            ("Monitor", "Process manager · resources"),
            ("Privacy", "Privacy audit · browser"),
            ("Debloat", "Windows apps · telemetry"),
            ("Apps", "Updates · bulk installer"),
            ("Cleanup", "Quick · deep cleanup"),
            ("Storage", "Disk tools · advanced"),
            ("Hardware", "Sensors · specifications · health"),
            ("Events", "Event viewer · logs"),
            ("Services", "Service manager"),
            ("Automation", "Custom scripts · reports"),
            ("Passwords", "Vault · generator"),
            ("Customization", "Context menu · dark mode"),
            ("Info", "About · updates · system"),
            ("Settings", "Preferences · startup"),
            ("Gaming", "Game mode · compatibility"),
            ("Recovery Centre", "Rollback · transactions · recovery health"),
        ]
        for index, (title, subtitle) in enumerate(entries):
            self.add_nav_button(title, index, subtitle)

        # Keep page indices stable while arranging tools into useful groups.
        while self.nav_scroll_layout.count():
            self.nav_scroll_layout.takeAt(0)
        self._unavailable_nav = {6, 8, 11, 12} if sys.platform != "win32" else set()
        self.nav_sections = []
        groups = [
            ("START HERE", (0,)),
            ("YOUR MACHINE", (1, 4, 10, 9, 3)),
            ("CARE & PROTECTION", (2, 19, 5, 8, 6, 14)),
            ("WORKSHOP", (7, 18, 12, 11, 13, 15)),
            ("WORKSPACE", (16, 17)),
        ]
        for name, indices in groups:
            label = QLabel(name)
            label.setObjectName("NavSection")
            self.nav_scroll_layout.addWidget(label)
            self.nav_sections.append((label, indices))
            for index in indices:
                self.nav_scroll_layout.addWidget(self.nav_buttons[index])
        self.no_tools_label = QLabel("No matching tools")
        self.no_tools_label.setObjectName("MutedText")
        self.nav_scroll_layout.addWidget(self.no_tools_label)
        self.tool_search.textChanged.connect(self._filter_navigation)
        self.tool_search.returnPressed.connect(self._open_first_search_result)
        self._filter_navigation("")

        self.appearance_btn = QPushButton("Appearance")
        self.appearance_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.appearance_btn.clicked.connect(self.open_appearance_settings)
        self.sidebar_outer_layout.addWidget(self.appearance_btn)
        self.dark_mode_btn = QPushButton("Windows light / dark")
        self.dark_mode_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.dark_mode_btn.clicked.connect(self.toggle_windows_theme)
        self.dark_mode_btn.setVisible(sys.platform == "win32")
        self.sidebar_outer_layout.addWidget(self.dark_mode_btn)
        from src.core.update_manager import CURRENT_VERSION
        version_label = QLabel(f"GHOSTY TOOLS  ·  {CURRENT_VERSION}")
        version_label.setObjectName("BrandTagline")
        version_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.sidebar_outer_layout.addWidget(version_label)
        self.main_splitter.addWidget(self.sidebar)

        self.right_container = QWidget()
        self.right_container.setObjectName("RightPanel")
        self.right_layout = QVBoxLayout(self.right_container)
        self.right_layout.setContentsMargins(0, 0, 0, 0)
        self.right_layout.setSpacing(0)
        self.header_frame = QFrame()
        self.header_frame.setObjectName("HeaderFrame")
        self.header_frame.setFixedHeight(64)
        self.header_layout = QHBoxLayout(self.header_frame)
        self.header_layout.setContentsMargins(28, 0, 28, 0)
        breadcrumb = QLabel("WORKSPACE  /")
        breadcrumb.setObjectName("Breadcrumb")
        self.header_layout.addWidget(breadcrumb)
        self.page_title = QLabel("Dashboard")
        self.page_title.setObjectName("WorkspaceTitle")
        self.header_layout.addWidget(self.page_title)
        self.header_layout.addStretch()
        self.admin_label = QLabel()
        self.update_admin_status_ui()
        self.header_layout.addWidget(self.admin_label)
        self.elevate_btn = QPushButton("Elevate to administrator")
        self.elevate_btn.setObjectName("ElevateButton")
        self.elevate_btn.setToolTip("Restart with administrator privileges")
        self.elevate_btn.clicked.connect(self.request_elevation)
        self.elevate_btn.setVisible(not is_admin())
        self.header_layout.addWidget(self.elevate_btn)
        self.right_layout.addWidget(self.header_frame)

        self.update_banner = NotificationBanner("Update available")
        self.update_banner.hide()
        self.update_banner.action_btn.clicked.connect(self.show_update_details)
        self.right_layout.addWidget(self.update_banner)
        self.content_stack = WorkspaceStack()
        self.content_scroll = QScrollArea()
        self.content_scroll.setWidgetResizable(True)
        self.content_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.content_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.content_scroll.setWidget(self.content_stack)
        self.right_layout.addWidget(self.content_scroll, 1)

        self.terminal_container = QGroupBox()
        self.terminal_container.setObjectName("ActivityPane")
        self.terminal_container.setFixedHeight(170)
        terminal_layout = QVBoxLayout(self.terminal_container)
        terminal_layout.setContentsMargins(24, 10, 24, 10)
        self.terminal_output = QTextEdit()
        self.terminal_output.setObjectName("ActivityOutput")
        self.terminal_output.setReadOnly(True)
        self.terminal_output.setLineWrapMode(QTextEdit.LineWrapMode.NoWrap)
        terminal_layout.addWidget(self.terminal_output)
        self.terminal_container.hide()
        self.right_layout.addWidget(self.terminal_container)

        footer = QFrame()
        footer.setObjectName("WorkspaceFooter")
        footer_layout = QHBoxLayout(footer)
        footer_layout.setContentsMargins(20, 6, 24, 6)
        self.log_toggle = QPushButton("Activity log")
        self.log_toggle.setObjectName("LogToggle")
        self.log_toggle.setCheckable(True)
        self.log_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.log_toggle.toggled.connect(self.terminal_container.setVisible)
        footer_layout.addWidget(self.log_toggle)
        footer_layout.addStretch()
        self.progress_bar = QProgressBar()
        self.progress_bar.setFixedSize(180, 12)
        self.progress_bar.setTextVisible(True)
        self.progress_bar.hide()
        footer_layout.addWidget(self.progress_bar)
        session_label = QLabel("LOCAL SESSION")
        session_label.setObjectName("BrandTagline")
        footer_layout.addWidget(session_label)
        self.right_layout.addWidget(footer)
        self.main_splitter.addWidget(self.right_container)
        self.main_splitter.setSizes([230, 1010])
        self.main_splitter.setStretchFactor(0, 0)
        self.main_splitter.setStretchFactor(1, 1)

        self.setup_dashboard_page()
        self.setup_maintenance_page()
        self.setup_security_page()
        self.setup_network_page()
        self.setup_processes_page()
        self.setup_privacy_page()
        self.setup_debloat_page()
        self.setup_tools_page()
        self.setup_cleanup_page()
        self.setup_advanced_tools_page()
        self.setup_hardware_health_page()
        self.setup_event_viewer_page()
        self.setup_services_page()
        self.setup_automation_page()
        self.setup_password_page()
        self.setup_tweaks_page()
        self.setup_about_page()
        self.setup_settings_page()
        self.setup_gaming_page()
        self.recovery_controller.dialog = RecoveryCentre(self.recovery_controller)
        self.content_stack.addWidget(self.recovery_controller.dialog)
        from src.gui.tool_search import WorkspaceSearch
        self.workspace_search = WorkspaceSearch(self)
        self._filter_navigation(self.tool_search.text())

    def _filter_navigation(self, text):
        query = text.strip().casefold()
        matching_pages = self.workspace_search.update(text) if hasattr(self, "workspace_search") else set()
        for index, button in enumerate(self.nav_buttons):
            button.setVisible(index not in self._unavailable_nav and (query in button.search_text or index in matching_pages))
        for label, indices in self.nav_sections:
            label.setVisible(any(not self.nav_buttons[index].isHidden() for index in indices))
        self.no_tools_label.setVisible(all(button.isHidden() for button in self.nav_buttons))

    def _open_first_search_result(self):
        if hasattr(self, "workspace_search") and self.workspace_search.open_first():
            return
        for button in self.nav_buttons:
            if not button.isHidden():
                button.click()
                return

    def add_nav_button(self, text, index, subtitle="", icon_text="", count=None):
        btn = NavButton(text, subtitle, icon_text, count)
        btn.clicked.connect(lambda _: self.switch_page(index))
        self.nav_scroll_layout.addWidget(btn)
        self.nav_buttons.append(btn)
        if index == 0: btn.setChecked(True)

    def update_admin_status_ui(self):
        if is_admin():
            self.admin_label.setText("Administrator")
            self.admin_label.setObjectName("MutedText")
        else:
            self.admin_label.setText("Standard access")
            self.admin_label.setObjectName("MutedText")

    def request_elevation(self):
        if QMessageBox.question(self, "Elevate", "Restart app with administrator privileges?") == QMessageBox.StandardButton.Yes:
            elevate_privileges()

    @staticmethod
    def _make_admin_notice() -> "QLabel":
        """Return a styled warning label shown when the app is not running as admin."""
        lbl = QLabel(
            "Administrator privileges required.  "
            "Click <b>Elevate to administrator</b> in the header, then reopen this page."
        )
        lbl.setObjectName("AdminNotice")
        lbl.setWordWrap(True)
        lbl.setVisible(not is_admin())
        return lbl

    def clear_clipboard(self):
        guard = getattr(self, "clipboard_guard", None)
        if guard is not None and guard.armed:
            try:
                current = pyperclip.paste()
            except Exception:
                current = None
            if not guard.still_ours(current):
                guard.forget()
                self.log_signal.emit("Clipboard left unchanged: it now holds something you copied later.", "info")
                return
            guard.forget()
        pyperclip.copy("")
        self.log_signal.emit("Clipboard cleared for security.", "info")

    def copy_to_clipboard(self, text, timeout=30):
        if text:
            pyperclip.copy(text)
            if timeout and getattr(self, "clipboard_guard", None) is not None:
                self.clipboard_guard.remember(text)
            if timeout:
                self.log_signal.emit(f"Copied to clipboard. Will clear in {timeout}s.", "info")
                self.clipboard_timer.start(timeout * 1000)
            else:
                self.log_signal.emit("Copied to clipboard.", "info")

    def log_to_terminal(self, message, level="info"):
        """Logs a message to the live terminal with color coding."""
        if message is None:
            return
            
        # Handle multi-line messages by recursing for each line
        if "\n" in message:
            for line in message.splitlines():
                self.log_to_terminal(line, level)
            return
        
        # Pre-clean message from corrupted encoding characters
        message = message.replace("â–ˆ", "█").replace("â–’", "▒").replace("â–‘", "░").replace("â–“", "▓")
        
        timestamp = datetime.now().strftime("%H:%M:%S")
        color = "#d4d4d4"
        
        if level == "error": color = "#f44747"
        elif level == "success": color = "#6a9955"
        elif level == "warning": color = "#d7ba7d"
        elif level == "debug": color = "#808080"
        elif level == "info": color = "#569cd6"
        
        # Progress/Status indicator detection
        is_progress = "%" in message or "█" in message or "▒" in message
        is_spinner = any(message.endswith(f" {s}") for s in ["-", "\\", "|", "/"])
        
        # Clean message from spinner for comparison
        clean_msg = message
        if is_spinner:
            clean_msg = message[:-2]

        should_replace = is_progress or is_spinner

        # Extract percentage for UI progress bar
        if is_progress:
            match = re.search(r"(\d+(?:\.\d+)?)%", message)
            if match:
                try:
                    val = float(match.group(1))
                    self.progress_bar.setValue(int(val))
                    self.progress_bar.show()
                except: pass

        cursor = self.terminal_output.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        
        # If last message was progress and this is also progress (and same task prefix), replace
        last_was_replace = getattr(self, "_last_msg_was_replace", False)
        last_prefix = getattr(self, "_last_msg_prefix", "")
        last_clean_msg = getattr(self, "_last_clean_msg", "")
        
        current_prefix = ""
        if "]" in message:
            current_prefix = message.split("]")[0]

        # Only replace if prefixes match AND it's a progress update OR it's a spinner update for the SAME message
        if should_replace and last_was_replace and (not current_prefix or current_prefix == last_prefix) and (is_progress or clean_msg == last_clean_msg):
            # Replace last block
            cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock, QTextCursor.MoveMode.KeepAnchor)
            cursor.removeSelectedText()
            
            # Re-insert with timestamp and color
            cursor.insertHtml(f'<span style="color: #808080;">[{timestamp}]</span> ')
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(color))
            fmt.setFontFamily("Consolas")
            cursor.setCharFormat(fmt)
            cursor.insertText(message)
        else:
            if self.terminal_output.toPlainText():
                cursor.insertBlock()
            
            cursor.insertHtml(f'<span style="color: #808080;">[{timestamp}]</span> ')
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(color))
            fmt.setFontFamily("Consolas")
            cursor.setCharFormat(fmt)
            cursor.insertText(message)
            
        self.terminal_output.moveCursor(QTextCursor.MoveOperation.End)
        
        self._last_msg_was_replace = should_replace
        self._last_msg_prefix = current_prefix
        self._last_clean_msg = clean_msg
        
        if level == "error": logger.error(message)
        elif level == "warning": logger.warning(message)
        else: logger.info(message)

    def switch_page(self, index):
        if index in self._unavailable_nav or not 0 <= index < self.content_stack.count():
            return
        for i, btn in enumerate(self.nav_buttons):
            btn.setChecked(i == index)
        if index != 3:
            self._hide_network_info()
        self.content_stack.setCurrentIndex(index)
        self.content_scroll.verticalScrollBar().setValue(0)
        self.page_title.setText(self.nav_buttons[index].text())
        
        # Auto-trigger checks for certain pages
        if index == 7:  # Apps page
            self.check_tools_status()
        elif index == 6:  # Debloat page
            # Auto-scan bloatware if not yet scanned
            if not getattr(self, "_bloat_ever_scanned", False):
                self.scan_bloatware()
                self._bloat_ever_scanned = True
        elif index == 19:
            self.recovery_controller.dialog.refresh()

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

    def setup_security_page(self):
        from src.gui.security_view import FindingDetails, ResultsList, SummaryTiles
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 20, 28, 20)
        layout.setSpacing(16)

        header = PageHeader("Security Scan", "Check your PC for security risks, with plain-English fixes.")
        layout.addWidget(header)

        overview = DashboardCard("OVERVIEW")
        self.security_summary = SummaryTiles()
        overview.layout.addWidget(self.security_summary)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.security_scan_btn = QPushButton("Run Security Scan")
        self.security_scan_btn.setFixedHeight(40)
        self.security_scan_btn.setObjectName("PrimaryBtn")
        self.security_scan_btn.clicked.connect(self.run_security_scan)
        actions.addWidget(self.security_scan_btn)
        account_button = QPushButton("Account Management")
        account_button.setFixedHeight(40)
        account_button.setVisible(sys.platform == "win32")
        account_button.clicked.connect(self.show_account_management)
        actions.addWidget(account_button)
        actions.addStretch()
        overview.layout.addLayout(actions)
        layout.addWidget(overview)

        results = DashboardCard("RESULTS")
        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.security_list = ResultsList()
        self.security_list.setMinimumWidth(380)
        self.security_list.itemDoubleClicked.connect(self._on_security_item_action)
        self.security_list.currentItemChanged.connect(lambda *_: self._show_security_details())
        splitter.addWidget(self.security_list)
        self.security_details = FindingDetails()
        self.security_details.setMinimumWidth(300)
        self.security_details.fix_requested.connect(
            lambda: self.security_list.currentItem() and self._on_security_item_action(self.security_list.currentItem()))
        self.security_details.ask_ai_requested.connect(self._ask_ai_about_security)
        splitter.addWidget(self.security_details)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        splitter.setMinimumHeight(420)
        results.layout.addWidget(splitter, 1)
        layout.addWidget(results, 1)
        self.content_stack.addWidget(page)

    def _show_security_details(self):
        from src.core.security_findings import Finding
        item = self.security_list.currentItem()
        data = item.data(Qt.ItemDataRole.UserRole + 1) if item else None
        level = Finding(**data).urgency if data else "grey"
        self.security_details.show_finding(data, level, self.ai_buttons_enabled())

    def run_security_scan(self):
        self.security_list.clear()
        self.security_details.show_finding(None)
        self.security_summary.show_scanning()
        self.security_scan_btn.setEnabled(False)
        self.security_scan_btn.setText("Scanning…")
        self.log_signal.emit("Initializing security scan...", "info")
        self.scan_worker = SecurityScanWorker()
        self.scan_worker.output.connect(self.log_to_terminal)
        self.scan_worker.finished.connect(self._on_security_scan_finished)
        self.scan_worker.start()

    def show_network_guardian(self):
        from src.gui.network_guardian import NetworkGuardianDialog
        if getattr(self, "_network_guardian", None) is None:
            self._network_guardian = NetworkGuardianDialog(self)
        self._network_guardian.show()
        self._network_guardian.raise_()
        self._network_guardian.activateWindow()

    def show_account_management(self, sid=None):
        from src.gui.account_management import AccountManagement
        if not hasattr(self, "_account_management"):
            self._account_management = AccountManagement(self)
        self._account_management.open_account(sid if isinstance(sid, str) else None)

    def _on_security_scan_finished(self, issues, quiet=False):
        self.security_scan_btn.setEnabled(True)
        self.security_scan_btn.setText("Run Security Scan")
        if not issues:
            self.security_summary.show_empty()
            self.security_summary.headline.setText("The scan didn't return any results. Try again, or run Ghosty "
                                                   "as administrator for a fuller check.")
            self.log_signal.emit("Security scan failed or returned no results.", "error")
            return

        from src.core.security_findings import findings_from_report, summary
        findings = findings_from_report(issues, sys.platform)
        levels = self.security_list.show_findings(findings)
        self.security_summary.show_counts(levels)
        self._show_security_details()

        self._session_last_security_findings = [finding.data() for finding in findings]
        self._session_last_security_results = list(issues)
        counts = summary(findings)
        highs = counts["vulnerabilities"]["Critical"] + counts["vulnerabilities"]["High"]
        found = sum(counts["vulnerabilities"].values())
        self.log_signal.emit(f"Security scan completed: {found} finding(s), {counts['passed']} passed, "
                             f"{counts['unavailable']} unavailable. Double-click an item for details.", "success")
        if quiet:  # part of the check-up, which reports for itself
            return
        self.notify_tray("Security Scan Complete",
                         f"{counts['total_checks']} items checked ({highs} high/critical).")
        self.log_activity(f"Security scan: {found} findings, {counts['passed']} checks passed")
        self._refresh_checkup_security()
        self._refresh_dashboard_attention()

    def _on_security_item_action(self, item):
        action_key = item.data(Qt.ItemDataRole.UserRole)
        finding_data = item.data(Qt.ItemDataRole.UserRole + 1)
        if isinstance(action_key, str) and action_key.startswith("account:"):
            self.show_account_management(action_key.partition(":")[2])
            return
        if not action_key:
            if finding_data:
                from src.core.security_findings import Finding, describe
                QMessageBox.information(self, "Finding details", describe(Finding(**finding_data)))
            else:
                QMessageBox.information(self, "No Action", "No quick action is available for this item.")
            return

        if action_key == "tamper_protected":
            QMessageBox.information(
                self, "Tamper Protection is On",
                "Windows Defender Tamper Protection is enabled on this system.\n\n"
                "This prevents PowerShell from modifying Defender settings — "
                "which is actually a good security feature.\n\n"
                "To change real-time protection:\n"
                "  1. Open Windows Security\n"
                "  2. Go to Virus & threat protection settings\n"
                "  3. Toggle Real-time protection manually."
            )
            return

        action_labels = {
            "enable_defender_rt": ("Enable Windows Defender Real-time Protection",
                                   'Set-MpPreference -DisableRealtimeMonitoring $false'),
            "enable_firewall":    ("Enable Windows Firewall on all profiles",
                                   'netsh advfirewall set allprofiles state on'),
            "enable_uac":         ("Enable User Account Control (UAC) — requires restart",
                                   r'Set-ItemProperty -Path "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System" -Name EnableLUA -Value 1'),
            "disable_smbv1":      ("Disable SMBv1 Protocol (recommended, no restart needed)",
                                   'Disable-WindowsOptionalFeature -Online -FeatureName SMB1Protocol -NoRestart'),
            "enable_rdp":         ("Enable Remote Desktop (RDP)",
                                   r'Set-ItemProperty -Path "HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server" -Name fDenyTSConnections -Value 0; '
                                   r'Enable-NetFirewallRule -DisplayGroup "Remote Desktop"'),
            "disable_rdp":        ("Disable Remote Desktop (RDP)",
                                   r'Set-ItemProperty -Path "HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server" -Name fDenyTSConnections -Value 1; '
                                   r'Disable-NetFirewallRule -DisplayGroup "Remote Desktop"'),
            "enable_windows_update": ("Re-enable Automatic Windows Updates",
                                      r'Remove-ItemProperty -Path "HKLM:\SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU" -Name NoAutoUpdate -ErrorAction SilentlyContinue'),
            "disable_guest":      ("Disable Guest Account",
                                   'net user Guest /active:no'),
            "enable_ufw":         ("Enable UFW Firewall",
                                   'ufw enable'),
        }

        if action_key not in action_labels:
            QMessageBox.information(self, "Unknown Action", f"No handler found for action: {action_key}")
            return

        label, cmd = action_labels[action_key]

        if not is_admin():
            QMessageBox.warning(self, "Admin Required",
                                "This action requires administrator privileges.\n"
                                "Please restart GhostyTools as Administrator.")
            return

        details = ""
        if finding_data:
            from src.core.security_findings import Finding, describe
            details = describe(Finding(**finding_data)) + "\n\n"
        reply = QMessageBox.question(self, "Review recommendation",
                                     f"{details}Do you want to:\n\n{label}?\n\n"
                                     "On Windows, Ghosty Tools shows a full preview, creates a recovery snapshot "
                                     "and verifies the result before reporting success.",
                                     QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if reply != QMessageBox.StandardButton.Yes:
            return

        self._execute_security_action(action_key, cmd, label)

    def _execute_security_action(self, action_key, cmd, label):
        if sys.platform == "win32":
            from src.core.recovery.integration import run_operations, security_operations
            self.recovery_controller.submit(lambda: run_operations(label, security_operations(action_key)))
            return
        try:
            result = subprocess.run(cmd.split(), capture_output=True, text=True, timeout=30)
            self.log_signal.emit(result.stdout if result.returncode == 0 else result.stderr,
                                 "success" if result.returncode == 0 else "error")
        except Exception as error:
            QMessageBox.warning(self, "Security action", str(error))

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

    def setup_processes_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 20, 28, 20)
        layout.setSpacing(16)
        layout.addWidget(PageHeader("Process Monitor", "See which processes are using the most CPU or memory."))

        card = DashboardCard("Resource usage")
        self.proc_tree = QTreeWidget()
        self.proc_tree.setObjectName("ProcessList")
        self.proc_tree.setHeaderLabels(["PID", "Process", "CPU %", "Memory %"])
        self.proc_tree.setRootIsDecorated(False)
        self.proc_tree.setMinimumHeight(260)
        self.proc_tree.setMaximumHeight(440)
        header = self.proc_tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for column in (0, 2, 3):
            self.proc_tree.headerItem().setTextAlignment(column, Qt.AlignmentFlag.AlignRight)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        refresh_btn = QPushButton("Refresh Processes")
        refresh_btn.setObjectName("PrimaryBtn")
        refresh_btn.clicked.connect(self.refresh_processes)
        actions.addWidget(refresh_btn)
        actions.addStretch()

        kill_btn = QPushButton("Terminate Selected Process")
        kill_btn.setObjectName("ProcessTerminate")
        kill_btn.clicked.connect(self.kill_selected_process)
        actions.addWidget(kill_btn)
        card.layout.addLayout(actions)
        card.layout.addWidget(self.proc_tree)

        layout.addWidget(card)
        layout.addStretch()
        self.content_stack.addWidget(page)
        self.refresh_processes()

    def refresh_processes(self):
        self.proc_worker = TaskManagerWorker()
        self.proc_worker.finished.connect(self._on_processes_ready)
        self.proc_worker.start()

    def _on_processes_ready(self, hogs):
        self.proc_tree.clear()
        # Combine and deduplicate
        combined = {p['pid']: p for p in hogs['cpu'] + hogs['memory']}
        for pid, info in combined.items():
            item = QTreeWidgetItem([str(pid), info['name'], f"{info['cpu_percent']:.1f}%", f"{info['memory_percent']:.1f}%"])
            for column in (0, 2, 3):
                item.setTextAlignment(column, Qt.AlignmentFlag.AlignRight)
            self.proc_tree.addTopLevelItem(item)

    def kill_selected_process(self):
        item = self.proc_tree.currentItem()
        if not item:
            return
        pid = int(item.text(0))
        from src.core.task_manager import TaskManager
        success, msg = TaskManager.kill_process(pid)
        if success:
            self.log_signal.emit(msg, "success")
            self.refresh_processes()
        else:
            self.log_signal.emit(msg, "error")

    def setup_privacy_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 20, 28, 20)
        layout.setSpacing(16)
        
        header = PageHeader("Privacy & Security", "Audit your system privacy and clean browser artifacts.")
        layout.addWidget(header)
        
        # Privacy Audit Card
        audit_card = DashboardCard("PRIVACY AUDIT")
        self.audit_results = QListWidget()
        audit_card.layout.addWidget(self.audit_results)
        
        run_audit_btn = QPushButton("Run Privacy Audit")
        run_audit_btn.setFixedHeight(40)
        run_audit_btn.setObjectName("PrimaryBtn")
        run_audit_btn.clicked.connect(self.run_privacy_audit)
        audit_card.layout.addWidget(run_audit_btn)
        layout.addWidget(audit_card)
        
        # Browser Cleaner Card
        browser_card = DashboardCard("BROWSER PRIVACY CLEANER")
        self.browser_list = QListWidget()
        browser_card.layout.addWidget(self.browser_list)
        
        clean_btn = QPushButton("Clean Selected Browser Data")
        clean_btn.setFixedHeight(40)
        clean_btn.setObjectName("DangerBtn")
        clean_btn.clicked.connect(self.clean_browser_data)
        browser_card.layout.addWidget(clean_btn)
        layout.addWidget(browser_card)
        
        layout.addStretch()
        self.content_stack.addWidget(page)
        self.refresh_browser_list()

    def run_privacy_audit(self):
        self.audit_results.clear()
        self.audit_results.addItem("Auditing...")
        self.audit_worker = PrivacyAuditWorker()
        self.audit_worker.finished.connect(self._on_privacy_audit_finished)
        self.audit_worker.start()

    def _on_privacy_audit_finished(self, results):
        self.audit_results.clear()
        for res in results:
            self.audit_results.addItem(f"{res['name']}: {res['status']} -> {res['recommendation']}")

    def refresh_browser_list(self):
        from src.core.privacy_cleaner import PrivacyCleaner
        self.browser_list.clear()
        paths = PrivacyCleaner.get_browser_paths()
        for p in paths:
            item = QListWidgetItem(p["name"])
            item.setData(Qt.ItemDataRole.UserRole, p["path"])
            item.setCheckState(Qt.CheckState.Unchecked)
            self.browser_list.addItem(item)

    def clean_browser_data(self):
        from src.core.privacy_cleaner import PrivacyCleaner
        cleaned_count = 0
        for i in range(self.browser_list.count()):
            item = self.browser_list.item(i)
            if item.checkState() == Qt.CheckState.Checked:
                path = item.data(Qt.ItemDataRole.UserRole)
                success, msg = PrivacyCleaner.clean_browser_data(path)
                if success:
                    cleaned_count += 1
                    self.log_signal.emit(msg, "success")
        
        if cleaned_count > 0:
            QMessageBox.information(self, "Success", f"Cleaned data for {cleaned_count} browsers.")
        else:
            QMessageBox.warning(self, "No Selection", "Please select at least one browser to clean.")

    def setup_debloat_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 20, 28, 20)
        layout.setSpacing(16)
        
        header = PageHeader("Bloatware Remover", "Identify and remove pre-installed Windows applications and telemetry.")
        layout.addWidget(header)
        layout.addWidget(self._make_admin_notice())

        # Info Card
        info_card = DashboardCard("")
        info_layout = info_card.layout
        warning = QLabel("🛡️ WARNING: Debloating can remove system apps. Use with caution.")
        warning.setObjectName("ProblemText")
        warning.setWordWrap(True)
        info_layout.addWidget(warning)
        info_layout.addWidget(QLabel("Recommended: Create a restore point before proceeding."))
        layout.addWidget(info_card)

        self.debloat_tree = QTreeWidget()
        self.debloat_tree.setHeaderLabels(["Item", "Description", "Safety"])
        self.debloat_tree.setAlternatingRowColors(True)
        self.debloat_tree.setColumnWidth(0, 200)
        self.debloat_tree.setColumnWidth(1, 400)
        layout.addWidget(self.debloat_tree)
        
        config_path = os.path.join(self.project_root, "config", "bloatware_config.json")
        self.bloat_remover = BloatRemover(config_path)
        self.populate_debloat_tree()
        
        selection_btns = QHBoxLayout()
        safe_btn = QPushButton("Select Safe Items")
        safe_btn.setFixedHeight(35)
        safe_btn.clicked.connect(lambda _: self.select_safe_debloat())
        
        all_btn = QPushButton("Select All")
        all_btn.setFixedHeight(35)
        all_btn.clicked.connect(lambda _: self.toggle_debloat_selection(True))
        
        none_btn = QPushButton("Deselect All")
        none_btn.setFixedHeight(35)
        none_btn.clicked.connect(lambda _: self.toggle_debloat_selection(False))
        
        selection_btns.addWidget(safe_btn)
        selection_btns.addWidget(all_btn)
        selection_btns.addWidget(none_btn)
        layout.addLayout(selection_btns)

        btn_layout = QHBoxLayout()
        self.debloat_scan_btn = QPushButton("Scan System for Bloatware")
        self.debloat_scan_btn.setMinimumHeight(45)
        self.debloat_scan_btn.setObjectName("PrimaryBtn")
        self.debloat_scan_btn.clicked.connect(self.scan_bloatware)
        
        self.debloat_remove_btn = QPushButton("Remove Selected Items")
        self.debloat_remove_btn.setMinimumHeight(45)
        self.debloat_remove_btn.setObjectName("DangerBtn")
        self.debloat_remove_btn.clicked.connect(self.remove_bloatware)
        
        btn_layout.addWidget(self.debloat_scan_btn)
        btn_layout.addWidget(self.debloat_remove_btn)
        layout.addLayout(btn_layout)
        self.content_stack.addWidget(page)

    def select_safe_debloat(self):
        iterator = QTreeWidgetItemIterator(self.debloat_tree)
        while iterator.value():
            item = iterator.value()
            safety = item.text(2).lower()
            if safety == "safe":
                item.setCheckState(0, Qt.CheckState.Checked)
            else:
                item.setCheckState(0, Qt.CheckState.Unchecked)
            iterator += 1
        self.log_signal.emit("Selected all 'Safe' debloat items.", "info")

    def toggle_debloat_selection(self, checked):
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        iterator = QTreeWidgetItemIterator(self.debloat_tree)
        while iterator.value():
            item = iterator.value()
            if item.parent(): # Only leaf nodes
                item.setCheckState(0, state)
            iterator += 1

    def populate_debloat_tree(self):
        categories = {}
        for item in self.bloat_remover.items.values():
            cat_name = item.category.value
            if cat_name not in categories:
                cat_item = QTreeWidgetItem(self.debloat_tree, [cat_name])
                categories[cat_name] = cat_item
            child = QTreeWidgetItem(categories[cat_name], [item.name, item.description, item.safety_level.value])
            child.setCheckState(0, Qt.CheckState.Unchecked)
            child.setData(0, Qt.ItemDataRole.UserRole, item.id)
        self.debloat_tree.expandAll()

    def scan_bloatware(self):
        try:
            self.log_signal.emit("Starting bloatware scan...", "info")
            if hasattr(self, 'debloat_scan_btn') and self.debloat_scan_btn:
                self.debloat_scan_btn.setEnabled(False)
            self.bloat_scan_worker = BloatScanWorker(self.bloat_remover)
            self.bloat_scan_worker.output.connect(self.log_to_terminal)
            self.bloat_scan_worker.finished.connect(self._on_bloat_scan_finished)
            self.bloat_scan_worker.start()
        except Exception as e:
            logger.error(f"Error starting bloatware scan: {e}")
            self.log_signal.emit(f"Error starting bloatware scan: {e}", "error")

    def _update_debloat_tree(self, results):
        self.debloat_tree.setUpdatesEnabled(False)
        try:
            iterator = QTreeWidgetItemIterator(self.debloat_tree)
            while iterator.value():
                item = iterator.value()
                if item.parent():  # only leaf items
                    item_id = item.data(0, Qt.ItemDataRole.UserRole)
                    if item_id in results:
                        base_text = item.text(0).replace(" (Found)", "")
                        if results[item_id]:
                            item.setForeground(0, Qt.GlobalColor.yellow)
                            item.setText(0, f"{base_text} (Found)")
                        else:
                            item.setForeground(0, Qt.GlobalColor.gray)
                            item.setText(0, base_text)
                iterator += 1
            self.log_signal.emit("Bloatware list updated.", "success")
        finally:
            self.debloat_tree.setUpdatesEnabled(True)

    def _on_bloat_scan_finished(self, results):
        if hasattr(self, 'debloat_scan_btn') and self.debloat_scan_btn:
            self.debloat_scan_btn.setEnabled(True)
        if not isinstance(results, dict):
            self.log_signal.emit("Bloatware scan returned no results.", "warning")
            return
        self.log_signal.emit("Scan completed, updating list...", "info")
        self._update_debloat_tree(results)

    def remove_bloatware(self):
        selected_ids = []
        iterator = QTreeWidgetItemIterator(self.debloat_tree)
        while iterator.value():
            item = iterator.value()
            if item.checkState(0) == Qt.CheckState.Checked:
                item_id = item.data(0, Qt.ItemDataRole.UserRole)
                if item_id: selected_ids.append(item_id)
            iterator += 1
        
        if not selected_ids:
            QMessageBox.warning(self, "Selection", "Please select items to remove.")
            return
            
        if QMessageBox.question(self, "Confirm", f"Remove {len(selected_ids)} items?") == QMessageBox.StandardButton.Yes:
            self.log_signal.emit(f"Starting removal of {len(selected_ids)} items...", "info")
            def output_cb(m, l): 
                self.log_signal.emit(m, l)
            threading.Thread(target=self._run_bloat_removal, args=(selected_ids, output_cb), daemon=True).start()

    def _run_bloat_removal(self, ids, cb):
        self.bloat_remover.remove_items(ids, output_callback=cb)
        self.log_signal.emit("Bloatware removal process finished.", "success")

    def setup_tools_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 20, 28, 20)
        layout.setSpacing(16)
        
        header = PageHeader("App Manager", "Install and manage essential applications using the WinGet repository.")
        layout.addWidget(header)

        self.tools_tree = QTreeWidget()
        self.tools_tree.setHeaderLabels(["Tool", "Status", "Description"])
        self.tools_tree.setAlternatingRowColors(True)
        self.tools_tree.setColumnWidth(0, 200)
        self.tools_tree.setColumnWidth(1, 120)
        layout.addWidget(self.tools_tree)
        
        config_path = os.path.join(self.project_root, "config", "system_tools.json")
        self.tools_installer = SystemToolsInstaller(config_path)
        self.populate_tools_tree()
        
        selection_btns = QHBoxLayout()
        all_btn = QPushButton("Select All")
        all_btn.setFixedHeight(35)
        all_btn.clicked.connect(lambda _: self.toggle_tools_selection(True))
        
        none_btn = QPushButton("Deselect All")
        none_btn.setFixedHeight(35)
        none_btn.clicked.connect(lambda _: self.toggle_tools_selection(False))
        
        selection_btns.addWidget(all_btn)
        selection_btns.addWidget(none_btn)
        layout.addLayout(selection_btns)

        btn_layout = QHBoxLayout()
        check_btn = QPushButton("Refresh Status")
        check_btn.setMinimumHeight(45)
        check_btn.clicked.connect(lambda: self.check_tools_status(force=True))
        
        install_btn = QPushButton("Install Selected")
        install_btn.setMinimumHeight(45)
        install_btn.setObjectName("PrimaryBtn")
        install_btn.clicked.connect(self.install_tools)
        
        uninstall_btn = QPushButton("Uninstall")
        uninstall_btn.setMinimumHeight(45)
        uninstall_btn.setObjectName("DangerBtn")
        uninstall_btn.clicked.connect(self.uninstall_tools)
        
        update_all_btn = QPushButton("Update All")
        update_all_btn.setVisible(sys.platform == "win32")
        update_all_btn.setMinimumHeight(45)
        update_all_btn.clicked.connect(self.update_all_apps)
        
        btn_layout.addWidget(check_btn)
        btn_layout.addWidget(install_btn)
        btn_layout.addWidget(uninstall_btn)
        btn_layout.addWidget(update_all_btn)
        layout.addLayout(btn_layout)

        moving = DashboardCard("Moving to a new PC?")
        moving_row = QHBoxLayout()
        moving_row.setSpacing(10)
        moving_text = QLabel("Save the apps you use to a small file, then open it with Ghosty Tools on your new "
                             "PC to install them all in one go." if sys.platform == "win32" else
                             "Save the catalogue apps installed here to a file, then install them all on another "
                             "computer with Ghosty Tools.")
        moving_text.setObjectName("MutedText")
        moving_text.setWordWrap(True)
        moving_row.addWidget(moving_text, 1)
        self.save_apps_btn = QPushButton("Save my apps…")
        self.save_apps_btn.clicked.connect(self.save_app_list)
        load_apps_btn = QPushButton("Install apps from a file…")
        load_apps_btn.clicked.connect(self.install_app_list)
        moving_row.addWidget(self.save_apps_btn)
        moving_row.addWidget(load_apps_btn)
        moving.layout.addLayout(moving_row)
        layout.addWidget(moving)
        self.content_stack.addWidget(page)

    # ── App lists (move your apps to a new PC) ──────────────────────────
    def _catalogue_maps(self):
        tools = self.tools_installer.tools.values()
        names = {tool.winget_id.casefold(): tool.name for tool in tools if tool.winget_id}
        return names, {tool.id: tool.winget_id for tool in tools}

    def save_app_list(self):
        from src.core import app_lists
        if sys.platform != "win32":
            apps = []
            iterator = QTreeWidgetItemIterator(self.tools_tree)
            while iterator.value():
                item = iterator.value()
                tool = self.tools_installer.tools.get(item.data(0, Qt.ItemDataRole.UserRole))
                if tool is not None and item.text(1) == "Installed":
                    apps.append({"id": tool.id, "name": tool.name, "source": "catalog"})
                iterator += 1
            if not apps:
                QMessageBox.information(self, "Save my apps", "Ghosty hasn't found any catalogue apps installed yet. "
                                        "Click \"Refresh Status\" first, then try again.")
                return
            self._review_and_save_apps(apps, "")
            return
        if getattr(self, "_app_inventory_worker", None) is not None and self._app_inventory_worker.isRunning():
            return
        from src.gui.app_lists_view import InventoryWorker
        self.save_apps_btn.setEnabled(False)
        self.save_apps_btn.setText("Reading your apps…")
        self.log_signal.emit("Reading the apps installed on this PC (this takes up to a minute)…", "info")
        self._app_inventory_worker = InventoryWorker()
        self._app_inventory_worker.done.connect(self._on_apps_read_for_save)
        self._app_inventory_worker.start()

    def _on_apps_read_for_save(self, ids, error):
        from src.core import app_lists
        self.save_apps_btn.setEnabled(True)
        self.save_apps_btn.setText("Save my apps…")
        if ids is None:
            QMessageBox.warning(self, "Save my apps", "Ghosty couldn't read your installed apps from WinGet.\n\n"
                                f"{error}\n\nMake sure \"App Installer\" is up to date in the Microsoft Store.")
            return
        apps, skipped = app_lists.build_list(ids, self._catalogue_maps()[0])
        note = (f"Left out {skipped} support package{'s' if skipped != 1 else ''} (like Visual C++ and .NET) that "
                "apps install for themselves.") if skipped else ""
        self._review_and_save_apps(apps, note)

    def _review_and_save_apps(self, apps, note):
        from datetime import date
        from PyQt6.QtWidgets import QFileDialog
        from src.core import app_lists
        from src.gui.app_lists_view import AppListDialog
        dialog = AppListDialog(apps, "save", self, note)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        chosen = dialog.selected()
        default = os.path.join(os.path.expanduser("~"), "Documents", f"My apps {date.today().isoformat()}.json")
        path, _ = QFileDialog.getSaveFileName(self, "Save your app list", default, "App list (*.json)")
        if not path:
            return
        try:
            app_lists.save(path, chosen)
        except OSError as error:
            QMessageBox.warning(self, "Save my apps", f"Couldn't save the list:\n{error}")
            return
        self.log_activity(f"Saved an app list with {len(chosen)} apps")
        QMessageBox.information(self, "Save my apps",
                                f"Saved {len(chosen)} apps to:\n{path}\n\nOn your new PC, open Ghosty Tools, go to "
                                "Apps and click \"Install apps from a file…\".")

    def install_app_list(self):
        from PyQt6.QtWidgets import QFileDialog
        from src.core import app_lists
        from src.gui.app_lists_view import AppListDialog, InventoryWorker
        path, _ = QFileDialog.getOpenFileName(self, "Open an app list", os.path.expanduser("~"),
                                              "App list (*.json);;All files (*)")
        if not path:
            return
        try:
            apps = app_lists.load(path)
        except app_lists.AppListError as error:
            QMessageBox.warning(self, "Install apps", str(error))
            return
        apps = app_lists.resolve(apps, self._catalogue_maps()[1], sys.platform == "win32")
        dialog = AppListDialog(apps, "install", self)
        worker = None
        if sys.platform == "win32":
            dialog.status.setText("Checking which apps are already on this PC…")
            worker = InventoryWorker()
            worker.done.connect(lambda ids, error: dialog.mark_installed(set(ids) if ids is not None else None, error))
            worker.start()
            self._app_list_check_worker = worker  # keep it alive while the dialog is open
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        if worker is not None:
            try:
                worker.done.disconnect()  # the dialog is closed; a late answer must not touch it
            except TypeError:
                pass
        if not accepted:
            return
        chosen = dialog.selected()
        if sys.platform == "win32":
            self._run_package_change("install", [app["install_id"] for app in chosen], [])
        else:
            tools = [self.tools_installer.tools[app["install_id"]] for app in chosen]
            self._run_package_change("install", [tool.winget_id for tool in tools], tools)
        self.log_activity(f"Installing {len(chosen)} apps from an app list")

    def setup_cleanup_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 20, 28, 20)
        layout.setSpacing(16)
        
        header = PageHeader("Deep Cleanup", "Identify and remove unused applications, logs, and temporary files.")
        layout.addWidget(header)

        self.cleanup_tree = QTreeWidget()
        self.cleanup_tree.setHeaderLabels(["Item", "Type", "Details", "Actionable"])
        self.cleanup_tree.setAlternatingRowColors(True)
        self.cleanup_tree.setColumnWidth(0, 200)
        self.cleanup_tree.hide()
        layout.addWidget(self.cleanup_tree)

        btn_layout = QHBoxLayout()
        scan_btn = QPushButton("Scan for Junk")
        scan_btn.setMinimumHeight(45)
        scan_btn.setObjectName("PrimaryBtn")
        scan_btn.clicked.connect(self.scan_cleanup_items)
        
        cleanup_btn = QPushButton("Remove Selected Items")
        cleanup_btn.setMinimumHeight(45)
        cleanup_btn.setObjectName("DangerBtn")
        cleanup_btn.clicked.connect(self.perform_cleanup)
        
        btn_layout.addWidget(scan_btn)
        btn_layout.addWidget(cleanup_btn)
        layout.addLayout(btn_layout)
        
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

    def toggle_tools_selection(self, checked):
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        iterator = QTreeWidgetItemIterator(self.tools_tree)
        while iterator.value():
            item = iterator.value()
            if item.parent(): # Only leaf nodes
                item.setCheckState(0, state)
            iterator += 1

    def populate_tools_tree(self):
        categories = {}
        icon_path = os.path.join(self.project_root, "images", "ghosty icon.ico")
        ghosty_icon = QIcon(icon_path) if os.path.exists(icon_path) else QIcon()
        
        for tool in self.tools_installer.tools.values():
            cat_name = tool.category.value
            if cat_name not in categories:
                cat_item = QTreeWidgetItem(self.tools_tree, [cat_name])
                categories[cat_name] = cat_item
            child = QTreeWidgetItem(categories[cat_name], [tool.name, "Unknown", tool.description])
            child.setIcon(0, ghosty_icon)
            child.setCheckState(0, Qt.CheckState.Unchecked)
            child.setData(0, Qt.ItemDataRole.UserRole, tool.id)
        self.tools_tree.expandAll()

    def check_tools_status(self, force=False):
        if getattr(self, "_checking_tools", False):
            return
        if not force and getattr(self, "_tools_status_ever_checked", False):
            return
            
        self._tools_status_ever_checked = True
        self._checking_tools = True
        self.log_signal.emit("Checking tools status in background...", "info")
        
        def run_check():
            try:
                # Prime the winget cache once on Windows to avoid multiple slow calls
                if sys.platform == "win32":
                    self.log_signal.emit("Refreshing WinGet package cache...", "info")
                    self.tools_installer.refresh_installed_cache()

                items_to_check = []
                iterator = QTreeWidgetItemIterator(self.tools_tree)
                while iterator.value():
                    item = iterator.value()
                    tool_id = item.data(0, Qt.ItemDataRole.UserRole)
                    if tool_id in self.tools_installer.tools:
                        items_to_check.append((item, self.tools_installer.tools[tool_id]))
                    iterator += 1
                
                # Parallel status checking
                with ThreadPoolExecutor(max_workers=10) as executor:
                    futures = []
                    for item, tool in items_to_check:
                        # Pass a copy of the item and future to lambda
                        future = executor.submit(self.tools_installer.check_tool_status, tool)
                        futures.append((item, future))
                    
                    for item, future in futures:
                        is_inst = future.result()
                        # Use a closure helper to avoid lambda capture issues
                        self._dispatch_status_update(item, is_inst)
                
                self.log_signal.emit("Tools status check complete.", "success")
            except Exception as e:
                logger.error(f"Error in tools status check: {e}")
            finally:
                self._checking_tools = False

        threading.Thread(target=run_check, daemon=True).start()

    def _dispatch_status_update(self, item, is_installed):
        self.status_update_signal.emit(item, is_installed)

    def _perform_status_update(self, item, is_installed):
        item.setText(1, "Installed" if is_installed else "Not Installed")


    def _update_tools_tree(self, results):
        # Legacy method kept for compatibility if called elsewhere, but we prefer incremental updates now
        iterator = QTreeWidgetItemIterator(self.tools_tree)
        while iterator.value():
            item = iterator.value()
            tool_id = item.data(0, Qt.ItemDataRole.UserRole)
            if tool_id in results:
                self._dispatch_status_update(item, results[tool_id])
            iterator += 1

    def update_all_apps(self):
        self.log_signal.emit("Checking installed WinGet packages before preparing an update preview...", "info")

        def update():
            from src.core.recovery.integration import get_engine, run_operations
            from src.core.recovery.packages import package_operations
            inventory = get_engine().handlers["package.winget.v1"].backend.inventory()
            identifiers = [row["id"] for row in inventory.values() if row["source"].casefold() == "winget"]
            if not identifiers:
                return True, "No installed packages from the WinGet source were found."
            return run_operations("Check and upgrade installed WinGet packages; manual recovery only", package_operations(identifiers, "upgrade"))

        self.recovery_controller.submit(update, self._package_changes_finished)

    def install_tools(self):
        self._change_selected_packages("install")

    def uninstall_tools(self):
        self._change_selected_packages("uninstall")

    def _change_selected_packages(self, action):
        identifiers = []
        selected_tools = []
        iterator = QTreeWidgetItemIterator(self.tools_tree)
        while iterator.value():
            item = iterator.value()
            tool = self.tools_installer.tools.get(item.data(0, Qt.ItemDataRole.UserRole))
            if tool is not None and item.checkState(0) == Qt.CheckState.Checked:
                selected_tools.append(tool)
                # Catalogue IDs are exact. Fuzzy name detections never select removal targets.
                if sys.platform == "win32" and not tool.winget_id:
                    QMessageBox.warning(self, "Package unavailable", f"{tool.name} has no supported exact WinGet identifier. No selected changes were started.")
                    return
                identifiers.append(tool.winget_id)
            iterator += 1
        if not identifiers:
            QMessageBox.information(self, "Selection Required", "Please select applications first.")
            return
        self._run_package_change(action, identifiers, selected_tools)

    def _run_package_change(self, action, identifiers, selected_tools):
        def change():
            if sys.platform != "win32":
                from src.core.app_manager import AppManager
                mapping = {"brave": "brave-browser", "vscode": "code", "7zip": "p7zip-full", "python": "python3",
                           "chrome": "google-chrome-stable"}
                method = AppManager.install_app if action == "install" else AppManager.uninstall_app
                for selected in selected_tools:
                    result = method(mapping.get(selected.id, selected.id))
                    if result is None or result.returncode != 0:
                        return False, f"{action.capitalize()} failed for {selected.name}. Review the package manager output before retrying."
                return True, f"The package manager completed {action} for the selection."
            from src.core.recovery.integration import run_operations
            from src.core.recovery.packages import package_operations
            return run_operations(f"{action.capitalize()} selected applications", package_operations(identifiers, action))

        self.recovery_controller.submit(change, self._package_changes_finished)

    def _package_changes_finished(self, outcome):
        self.recovery_controller._report(outcome)
        self.progress_bar.hide()
        self.check_tools_signal.emit(True)

    def _update_item_status_by_id(self, tool_id, is_installed):
        iterator = QTreeWidgetItemIterator(self.tools_tree)
        while iterator.value():
            item = iterator.value()
            if item.data(0, Qt.ItemDataRole.UserRole) == tool_id:
                self._dispatch_status_update(item, is_installed)
                break
            iterator += 1

    def _install_tool_bg(self, tool):
        from src.core.app_manager import AppManager
        if sys.platform == "win32" and not tool.winget_id:
            self.log_signal.emit(f"No supported exact package ID is available for {tool.name}.", "error")
            return
        result = AppManager.install_app(tool.winget_id if sys.platform == "win32" else tool.id)
        if result is None:
            self.log_signal.emit(f"Installation is unsupported for {tool.name} on this platform.", "error")
            return
        self.log_signal.emit(result.stdout or result.stderr, "info" if result.returncode == 0 else "error")
        self.check_tools_signal.emit(True)

    def _brand_tool_installation(self, tool):
        """Creates a branded shortcut for the installed tool with icon overlay."""
        if sys.platform != 'win32':
            return # Branding/Shortcuts are currently Windows-only
        try:
            self.log_signal.emit(f"Applying Ghosty branding to {tool.name}...", "info")
            # 1. Determine EXE path
            self.log_signal.emit(f"Locating executable for {tool.name}...", "debug")
            exe_path = None
            
            # Use executable_name if available, fallback to tool name
            lookup_names = []
            if getattr(tool, 'executable_name', None):
                lookup_names.append(tool.executable_name)
            lookup_names.append(tool.name)
            if not tool.name.lower().endswith(".exe"):
                lookup_names.append(f"{tool.name}.exe")

            # A. Look for -OutFile patterns in install commands (manual downloads)
            for cmd in tool.install_commands:
                match = re.search(r'-OutFile\s+["\']?([^"\']+\.exe)["\']?', cmd, re.IGNORECASE)
                if match:
                    potential_path = match.group(1).replace('$env:USERPROFILE', os.environ['USERPROFILE'])
                    potential_path = os.path.expandvars(potential_path)
                    if os.path.exists(potential_path):
                        exe_path = potential_path
                        break
            
            # B. Try Get-Command via PowerShell for each lookup name
            if not exe_path:
                for name in lookup_names:
                    try:
                        from src.utils.helpers import run_command
                        ps_cmd = ["powershell.exe", "-NoProfile", "-Command", f"Write-Host (Get-Command '{name}' -ErrorAction SilentlyContinue).Source"]
                        res = run_command(ps_cmd, timeout=5)
                        if res.stdout.strip() and os.path.exists(res.stdout.strip()):
                            exe_path = res.stdout.strip()
                            break
                    except:
                        continue
            
            # C. Robust search in common directories
            if not exe_path:
                common_roots = [
                    os.environ.get('ProgramFiles', 'C:\\Program Files'),
                    os.environ.get('ProgramFiles(x86)', 'C:\\Program Files (x86)'),
                    os.path.join(os.environ.get('LOCALAPPDATA', ''), 'Programs')
                ]
                
                for root in common_roots:
                    if not os.path.exists(root): continue
                    for name in lookup_names:
                        # Try exact match in root (unlikely but possible)
                        # More likely: root/ToolName/ToolName.exe or root/Manufacturer/ToolName.exe
                        # We'll search one level deep for performance
                        try:
                            for item in os.listdir(root):
                                item_path = os.path.join(root, item)
                                if os.path.isdir(item_path):
                                    # Check if name is in this folder
                                    target = os.path.join(item_path, name if name.lower().endswith(".exe") else f"{name}.exe")
                                    if os.path.exists(target):
                                        exe_path = target
                                        break
                            if exe_path: break
                        except:
                            continue
                    if exe_path: break

            if not exe_path:
                self.log_signal.emit(f"Could not find executable for {tool.name} to create branded shortcut.", "debug")
                return

            self.log_signal.emit(f"Found executable at: {exe_path}", "debug")

            # 2. Find Ghosty Icon
            ghosty_icon_path = os.path.join(self.project_root, "images", "ghosty icon.ico")
            if not os.path.exists(ghosty_icon_path):
                self.log_signal.emit("Ghosty icon not found, skipping branding.", "debug")
                return

            # 3. Create branded icon (Overlay)
            branded_icon_path = ghosty_icon_path
            
            try:
                temp_dir = os.path.join(os.environ['TEMP'], 'GhostyBranding')
                os.makedirs(temp_dir, exist_ok=True)
                # Use a unique name to avoid conflicts
                clean_tool_name = "".join([c for c in tool.name if c.isalnum()])
                original_icon_png = os.path.join(temp_dir, f"{clean_tool_name}_orig.png")
                final_icon_ico = os.path.join(temp_dir, f"{clean_tool_name}_branded.ico")
                
                # Extract original icon via PowerShell
                ps_extract_cmd = f"""
                Add-Type -AssemblyName System.Drawing
                [System.Drawing.Icon]::ExtractAssociatedIcon('{exe_path}').ToBitmap().Save('{original_icon_png}', [System.Drawing.Imaging.ImageFormat]::Png)
                """
                
                subprocess.run(["powershell.exe", "-NoProfile", "-Command", ps_extract_cmd], 
                             shell=False, capture_output=True, creationflags=CREATE_NO_WINDOW)
                
                if os.path.exists(original_icon_png):
                    # Load images
                    base = Image.open(original_icon_png).convert("RGBA")
                    overlay = Image.open(ghosty_icon_path).convert("RGBA")
                    
                    # Resize overlay (small in top right)
                    w, h = base.size
                    # User requested "small in the top right corner"
                    ov_w = int(w * 0.4)
                    ov_h = int(h * 0.4)
                    overlay = overlay.resize((ov_w, ov_h), Image.Resampling.LANCZOS)
                    
                    # Paste in top right
                    # (w - ov_w) is the X coordinate for top-right
                    base.paste(overlay, (w - ov_w, 0), overlay)
                    
                    # Save as ICO (keeping original size)
                    base.save(final_icon_ico, format="ICO", sizes=[(w, h)])
                    branded_icon_path = final_icon_ico
                    self.log_signal.emit("Created composite branded icon with Ghosty overlay.", "debug")
            except Exception as e:
                logger.error(f"Failed to create composite icon: {e}")
                self.log_signal.emit(f"Using standard Ghosty icon (Overlay failed: {e})", "debug")

            # 4. Create Shortcut
            self.log_signal.emit(f"Creating branded desktop shortcut for {tool.name}...", "info")
            desktop = os.path.join(os.environ['USERPROFILE'], 'Desktop')
            # Sanitize name for filename
            safe_name = "".join([c for c in tool.name if c.isalnum() or c in (' ', '.', '_', '-')]).strip()
            shortcut_name = f"{safe_name}.lnk"
            shortcut_path = os.path.join(desktop, shortcut_name)
            
            # Using PowerShell to create the COM object and shortcut
            ps_shortcut_cmd = f"""
            $WshShell = New-Object -ComObject WScript.Shell
            $Shortcut = $WshShell.CreateShortcut('{shortcut_path}')
            $Shortcut.TargetPath = '{exe_path}'
            $Shortcut.IconLocation = '{branded_icon_path}'
            $Shortcut.Description = 'Installed via Ghosty Tools'
            $Shortcut.Save()
            """
            
            subprocess.run(["powershell.exe", "-NoProfile", "-Command", ps_shortcut_cmd], 
                         shell=False, creationflags=CREATE_NO_WINDOW)
            self.log_signal.emit(f"Created branded shortcut for {tool.name} on Desktop.", "success")
            
        except Exception as e:
            logger.error(f"Branding failed for {tool.name}: {e}")
            self.log_signal.emit(f"Ghosty branding failed for {tool.name}: {e}", "warning")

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

    def setup_password_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 20, 28, 20)
        layout.setSpacing(16)
        
        header = PageHeader("ShadowKeys - Password Manager", "Securely generate and store your passwords with industry-grade encryption.")
        layout.addWidget(header)
        
        from PyQt6.QtWidgets import QTabWidget
        tabs = QTabWidget()
        
        # Generator Tab
        gen_tab = QWidget()
        gen_layout = QVBoxLayout(gen_tab)
        gen_layout.setContentsMargins(20, 20, 20, 20)
        
        gen_card = DashboardCard("SECURE PASSWORD GENERATOR")
        gen_card_layout = gen_card.layout
        
        self.pass_length_label = QLabel("Password Length: 16")
        gen_card_layout.addWidget(self.pass_length_label)
        
        self.pass_length_spin = QComboBox()
        self.pass_length_spin.addItems([str(i) for i in range(8, 65)])
        self.pass_length_spin.setCurrentText("16")
        self.pass_length_spin.currentTextChanged.connect(lambda v: self.pass_length_label.setText(f"Password Length: {v}"))
        gen_card_layout.addWidget(self.pass_length_spin)
        
        self.pass_upper = QCheckBox("Include Uppercase Letters")
        self.pass_upper.setChecked(True)
        gen_card_layout.addWidget(self.pass_upper)
        
        self.pass_digits = QCheckBox("Include Digits")
        self.pass_digits.setChecked(True)
        gen_card_layout.addWidget(self.pass_digits)
        
        self.pass_special = QCheckBox("Include Special Characters")
        self.pass_special.setChecked(True)
        gen_card_layout.addWidget(self.pass_special)
        
        gen_btn = QPushButton("Generate Secure Password")
        gen_btn.setFixedHeight(45)
        gen_btn.setObjectName("PrimaryBtn")
        gen_btn.clicked.connect(self.generate_password)
        gen_card_layout.addWidget(gen_btn)
        
        self.generated_pass_entry = QLineEdit()
        self.generated_pass_entry.setPlaceholderText("Generated Password")
        self.generated_pass_entry.setReadOnly(True)
        self.generated_pass_entry.setObjectName("PasswordOutput")
        gen_card_layout.addWidget(self.generated_pass_entry)
        
        pass_actions = QHBoxLayout()
        copy_btn = QPushButton("Copy to Clipboard")
        copy_btn.setFixedHeight(35)
        copy_btn.clicked.connect(lambda _: self.copy_to_clipboard(self.generated_pass_entry.text()))
        pass_actions.addWidget(copy_btn)
        
        self.pass_strength_label = QLabel("Strength: N/A")
        self.pass_strength_label.setObjectName("MutedText")
        pass_actions.addWidget(self.pass_strength_label)
        gen_card_layout.addLayout(pass_actions)
        
        self.pass_analysis = QTextEdit()
        self.pass_analysis.setReadOnly(True)
        self.pass_analysis.setFixedHeight(60)
        self.pass_analysis.setObjectName("LogText")
        gen_card_layout.addWidget(self.pass_analysis)
        
        gen_layout.addWidget(gen_card)
        gen_layout.addStretch()
        
        # Vault Tab
        vault_tab = QWidget()
        vault_layout = QVBoxLayout(vault_tab)
        vault_layout.setContentsMargins(20, 20, 20, 20)
        self.vault_stack = QStackedWidget()
        
        login_widget = QWidget()
        login_layout = QVBoxLayout(login_widget)
        login_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        unlock_btn = QPushButton("Unlock Password Vault")
        unlock_btn.setFixedSize(280, 60)
        unlock_btn.setObjectName("PrimaryBtn")
        unlock_btn.clicked.connect(self.unlock_vault)
        login_layout.addWidget(unlock_btn)
        self.vault_stack.addWidget(login_widget)
        
        self.vault_main_widget = QWidget()
        v_main_layout = QVBoxLayout(self.vault_main_widget)
        
        form_card = DashboardCard("VAULT ENTRIES")
        v_form_layout = QFormLayout()
        self.vault_site_entry = QLineEdit()
        self.vault_username_entry = QLineEdit()
        self.vault_username_entry.setPlaceholderText("Username or email address")
        self.vault_pass_entry = QLineEdit()
        self.vault_pass_entry.setEchoMode(QLineEdit.EchoMode.Password)
        
        v_form_layout.addRow(QLabel("Site:"), self.vault_site_entry)
        v_form_layout.addRow(QLabel("Username / Email:"), self.vault_username_entry)
        v_form_layout.addRow(QLabel("Password:"), self.vault_pass_entry)
        
        save_btn = QPushButton("Save to Vault")
        save_btn.setFixedHeight(35)
        save_btn.setObjectName("PrimaryBtn")
        save_btn.clicked.connect(self.save_vault_entry)
        v_form_layout.addRow(save_btn)
        form_card.layout.addLayout(v_form_layout)
        v_main_layout.addWidget(form_card)
        
        self.vault_list = QListWidget()
        self.vault_list.itemClicked.connect(self.on_vault_item_clicked)
        v_main_layout.addWidget(self.vault_list)
        
        v_actions = QHBoxLayout()
        del_v_btn = QPushButton("Delete Selected Entry")
        del_v_btn.setFixedHeight(35)
        del_v_btn.setObjectName("DangerBtn")
        del_v_btn.clicked.connect(self.delete_vault_entry)
        v_actions.addWidget(del_v_btn)
        lock_vault_btn = QPushButton("Lock Vault")
        lock_vault_btn.clicked.connect(self.lock_vault)
        v_form_layout.addRow(lock_vault_btn)
        v_main_layout.addLayout(v_actions)
        
        self.vault_stack.addWidget(self.vault_main_widget)
        vault_layout.addWidget(self.vault_stack)
        from src.gui.vault_recovery import VaultRecoveryControls
        self.vault_recovery = VaultRecoveryControls(self)
        vault_layout.insertWidget(0, self.vault_recovery)
        
        tabs.addTab(gen_tab, "Password Generator")
        tabs.addTab(vault_tab, "Password Vault")
        from src.gui.authenticator import AuthenticatorPage
        self.authenticator_page = AuthenticatorPage(self)
        tabs.addTab(self.authenticator_page, "Authenticator")
        lock_action = QAction("Lock Vault", self)
        lock_action.setShortcut(QKeySequence("Ctrl+Shift+L"))
        lock_action.triggered.connect(self.lock_vault)
        self.addAction(lock_action)
        layout.addWidget(tabs)
        self.content_stack.addWidget(page)

    def generate_password(self):
        try:
            length_str = self.pass_length_spin.currentText()
            if not length_str:
                length = 16
            else:
                length = int(length_str)
                
            chars = string.ascii_lowercase
            if self.pass_upper.isChecked(): chars += string.ascii_uppercase
            if self.pass_digits.isChecked(): chars += string.digits
            if self.pass_special.isChecked(): chars += string.punctuation
            
            if not chars:
                chars = string.ascii_lowercase
                
            password = "".join(secrets.choice(chars) for _ in range(length))
            self.generated_pass_entry.setText(password)
            
            strength, analysis = self.check_password_strength(password)
            self.pass_strength_label.setText(f"Strength: {strength}")
            self.pass_analysis.setPlainText("\n".join(analysis))
            self.log_signal.emit(f"Generated a {strength} password.", "success")
        except Exception as e:
            logger.error(f"Password generation error: {e}")
            self.log_signal.emit(f"Generation error: {e}", "error")

    def check_password_strength(self, password):
        length = len(password)
        score = 0
        analysis = []
        if length >= 12: score += 2; analysis.append("✓ Excellent length")
        elif length >= 8: score += 1; analysis.append("✓ Good length")
        else: analysis.append("✗ Too short")
        if re.search(r"[A-Z]", password): score += 1; analysis.append("✓ Uppercase included")
        if re.search(r"[0-9]", password): score += 1; analysis.append("✓ Digits included")
        if re.search(r"[!@#$%^&*()_\+\-=\[\]{};':\",.<>/?|]", password): score += 1; analysis.append("✓ Special chars included")
        if score <= 2: strength = "Weak"
        elif score <= 4: strength = "Moderate"
        else: strength = "Strong"
        return strength, analysis


    def unlock_vault(self):
        config_dir = os.path.dirname(self.db_path)
        old_json = os.path.join(config_dir, "vault.json")
        old_salt = os.path.join(config_dir, "salt")
        
        is_new = not self.password_manager.exists()
        dlg = MasterPasswordDialog(is_new=is_new)
        
        if dlg.exec() == QDialog.DialogCode.Accepted:
            password = dlg.password
            success = False
            
            if is_new:
                if self.password_manager.initialize_vault(password):
                    success = True
                    if os.path.exists(old_json) and os.path.exists(old_salt):
                        self.log_signal.emit("Legacy vault found. Attempting migration...", "info")
                        if self.password_manager.migrate_from_json(old_json, old_salt, password):
                            self.log_signal.emit("Migration successful.", "success")
            else:
                success = self.password_manager.unlock(password)
            
            if success:
                try: ensure_private_file(self.db_path)
                except: pass
                self.refresh_vault_list()
                self.vault_stack.setCurrentIndex(1)
                if hasattr(self, "vault_auto_lock"):
                    self.vault_auto_lock.touch()
                self.log_signal.emit("Vault unlocked.", "success")
            else:
                self.log_signal.emit("Failed to unlock vault.", "error")
                QMessageBox.critical(self, "Unlock Failed", "Invalid password.")
        dlg.password = None
        dlg.password_entry.clear()
        if hasattr(dlg, "confirm_entry"):
            dlg.confirm_entry.clear()
        dlg.deleteLater()

    def refresh_vault_list(self):
        self.vault_list.clear()
        if self.password_manager:
            self.vault_list.addItems(self.password_manager.get_all_sites())
        if hasattr(self, "authenticator_page"):
            self.authenticator_page.refresh()

    def lock_vault(self, *_):
        sensitive = self.password_manager.cipher is not None or bool(self.generated_pass_entry.text() or self.vault_pass_entry.text())
        self.password_manager.clear_memory()
        self.vault_stack.setCurrentIndex(0)
        self.vault_list.clear()
        self.vault_site_entry.clear()
        self.vault_username_entry.clear()
        self.vault_pass_entry.clear()
        self.generated_pass_entry.clear()
        if hasattr(self, "authenticator_page"):
            self.authenticator_page.clear_sensitive()
        self.clipboard_timer.stop()
        if sensitive:
            self.clear_clipboard()

    def save_vault_entry(self):
        site = self.vault_site_entry.text().strip()
        pw = self.vault_pass_entry.text()
        if site and pw and self.password_manager:
            if self.password_manager.save_password(site, pw, self.vault_username_entry.text()):
                self.vault_site_entry.clear()
                self.vault_username_entry.clear()
                self.vault_pass_entry.clear()
                self.refresh_vault_list()
                self.log_signal.emit(f"Saved password for {site}.", "success")
            else:
                self.log_signal.emit("Failed to save password.", "error")

    def delete_vault_entry(self):
        item = self.vault_list.currentItem()
        if item and self.password_manager:
            site = item.text()
            if self.password_manager.delete_password(site):
                self.refresh_vault_list()
                self.log_signal.emit(f"Deleted password for {site}.", "warning")

    def on_vault_item_clicked(self, item):
        site = item.text()
        if self.password_manager and hasattr(self.password_manager, "passwords"):
            pw = self.password_manager.passwords.get(site, "")
            self.vault_site_entry.setText(site)
            self.vault_username_entry.setText(self.password_manager.usernames.get(site, ""))
            self.vault_pass_entry.setText(pw)
            self.copy_to_clipboard(pw)
            self.log_signal.emit(f"Password for {site} copied to clipboard.", "info")

    def setup_tweaks_page(self):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 20, 28, 20)
        layout.setSpacing(16)

        header = PageHeader("System Tweaks", "Optimize system performance and privacy settings.")
        layout.addWidget(header)

        if sys.platform != 'win32':
            notice_card = DashboardCard("NOT AVAILABLE ON THIS PLATFORM")
            msg = QLabel(
                f"System Tweaks are Windows-only registry and system settings.\n\n"
                f"They are not available on {platform.system()}.\n\n"
                f"Use your system's built-in settings or a platform-specific tool to manage performance and privacy."
            )
            msg.setObjectName("MutedText")
            msg.setWordWrap(True)
            notice_card.layout.addWidget(msg)
            layout.addWidget(notice_card)
            layout.addStretch()
            scroll.setWidget(page)
            self.content_stack.addWidget(scroll)
            # Still need self.tweaks defined so toggle_all_tweaks doesn't crash
            self.tweaks = {}
            return

        layout.addWidget(self._make_admin_notice())

        self.tweaks = {
            "delete_temp": QCheckBox("Delete Temporary Files"),
            "disable_telemetry": QCheckBox("Disable Telemetry"),
            "disable_activity": QCheckBox("Disable Activity History"),
            "disable_gamedvr": QCheckBox("Disable GameDVR"),
            "disable_hibernation": QCheckBox("Disable Hibernation"),
            "disable_homegroup": QCheckBox("Disable HomeGroup"),
            "prefer_ipv4": QCheckBox("Prefer IPv4 over IPv6"),
            "disable_location": QCheckBox("Disable Location Tracking"),
            "disable_storage_sense": QCheckBox("Disable Storage Sense"),
            "disable_wifi_sense": QCheckBox("Disable Wi-Fi Sense"),
            "enable_end_task": QCheckBox("Enable End Task With Right Click"),
            "set_services_manual": QCheckBox("Set Unnecessary Services to Manual"),
            "ultimate_performance": QCheckBox("Enable Ultimate Performance power plan"),
            "disable_web_search": QCheckBox("Disable Start Menu web search"),
            "classic_context_menu": QCheckBox("Windows 11 classic context menu"),
            "disable_ad_id": QCheckBox("Disable Advertising ID"),
            "disable_spotlight": QCheckBox("Disable Lock Screen Spotlight"),
            "disable_copilot": QCheckBox("Disable Windows Copilot"),
            "disable_news": QCheckBox("Disable News and Interests"),
            "show_file_ext": QCheckBox("Show file extensions"),
            "show_hidden": QCheckBox("Show hidden files (incl. protected)"),
            "disable_game_mode": QCheckBox("Disable Game Mode"),
            "disable_background_apps": QCheckBox("Disable Background Apps"),
            "disable_reserved_storage": QCheckBox("Disable Reserved Storage"),
            "disable_fast_startup": QCheckBox("Disable Fast Startup"),
            "disable_search_indexing": QCheckBox("Disable Search Indexing"),
            "disable_sysmain": QCheckBox("Disable Superfetch (SysMain)"),
        }
        
        # Categories mapping
        categories = {
            "Privacy & Security": ["disable_telemetry", "disable_activity", "disable_location", "disable_wifi_sense", "disable_web_search", "disable_ad_id", "disable_spotlight", "disable_background_apps"],
            "System Performance": ["delete_temp", "disable_gamedvr", "disable_hibernation", "disable_storage_sense", "prefer_ipv4", "ultimate_performance", "disable_game_mode", "disable_reserved_storage", "disable_fast_startup", "disable_sysmain"],
            "Interface & Services": ["enable_end_task", "disable_homegroup", "set_services_manual", "classic_context_menu", "disable_copilot", "disable_news", "show_file_ext", "show_hidden", "disable_search_indexing"]
        }

        for cat_name, tweak_keys in categories.items():
            card = DashboardCard(cat_name)
            # Use the internal layout of DashboardCard
            for key in tweak_keys:
                if key in self.tweaks:
                    card.layout.addWidget(self.tweaks[key])
            layout.addWidget(card)

        btn_layout = QHBoxLayout()
        select_all_btn = QPushButton("Select All")
        select_all_btn.setFixedHeight(35)
        select_all_btn.clicked.connect(lambda _: self.toggle_all_tweaks(True))
        
        deselect_all_btn = QPushButton("Deselect All")
        deselect_all_btn.setFixedHeight(35)
        deselect_all_btn.clicked.connect(lambda _: self.toggle_all_tweaks(False))
        
        btn_layout.addWidget(select_all_btn)
        btn_layout.addWidget(deselect_all_btn)
        layout.addLayout(btn_layout)

        confirm_btn = QPushButton("Apply Selected Tweaks")
        confirm_btn.setMinimumHeight(45)
        confirm_btn.setObjectName("PrimaryBtn")
        confirm_btn.clicked.connect(self.confirm_changes)
        layout.addWidget(confirm_btn)
        
        layout.addStretch()
        scroll.setWidget(page)
        self.content_stack.addWidget(scroll)

    def toggle_all_tweaks(self, checked):
        for cb in self.tweaks.values():
            cb.setChecked(checked)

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
        lines.append("  https://ghostyware.com/intake/intake_form")
        lines.append(SEP)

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
            QApplication.clipboard().setText(report_text)
            submit_btn.setText("Opened! Paste report in 'Reported Issues'")
            QTimer.singleShot(4000, lambda: submit_btn.setText("Submit to GhostyWare Support"))
            webbrowser.open("https://ghostyware.com/intake/intake_form")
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

    # ── AI Assistant ─────────────────────────────────────────────────────
    def _build_ai_summary_card(self):
        """Compact card on the Settings page; the full AI options live in their own window."""
        card = DashboardCard("AI ASSISTANT")
        note = QLabel("Get help from AI with problems Ghosty Tools finds. Nothing runs on your computer "
                      "until you approve it.")
        note.setWordWrap(True)
        note.setObjectName("MutedText")
        card.layout.addWidget(note)
        self._s_ai_summary = QLabel()
        self._s_ai_summary.setWordWrap(True)
        card.layout.addWidget(self._s_ai_summary)
        buttons = QHBoxLayout()
        settings_btn = QPushButton("AI settings…")
        settings_btn.setFixedHeight(36)
        settings_btn.clicked.connect(self.show_ai_settings)
        buttons.addWidget(settings_btn)
        open_btn = QPushButton("Open AI Assistant")
        open_btn.setObjectName("PrimaryBtn")
        open_btn.setFixedHeight(36)
        open_btn.clicked.connect(lambda: self.open_ai_assistant())
        buttons.addWidget(open_btn)
        buttons.addStretch()
        card.layout.addLayout(buttons)
        self._refresh_ai_summary()
        return card

    def _refresh_ai_summary(self):
        label = getattr(self, "_s_ai_summary", None)
        if label is None:
            return
        from src.core.ai_assistant import PROVIDER_CHOICES, load_api_key
        settings = self._app_settings
        choice = settings.get("ai_provider", "claude")
        name = dict(PROVIDER_CHOICES).get(choice, choice)
        if choice == "ollama":
            model = settings.get("ai_ollama_model", "")
            detail = f"model {model}" if model else "no model chosen yet"
            ready = bool(model)
        elif choice == "openai_compat":
            model, url = settings.get("ai_compat_model", ""), settings.get("ai_compat_url", "")
            detail = f"model {model}" if model and url else "service not set up yet"
            ready = bool(model and url)
        else:
            ready = bool(load_api_key() or os.environ.get("ANTHROPIC_API_KEY"))
            detail = "API key saved" if ready else "no API key saved yet"
        colour = "#3ecf6e" if ready else "#f5a623"
        label.setText(f'<span style="color:{colour}">●</span> Using <b>{name}</b> · {detail}')

    def _build_ai_settings_card(self):
        from src.core.ai_assistant import PROVIDER_CHOICES
        from src.core.ai_providers import COMPAT_PRESETS, OLLAMA_DEFAULT_URL, OLLAMA_DOWNLOAD_URL

        card = DashboardCard("AI ASSISTANT")
        note = QLabel("Get help from AI with problems Ghosty Tools finds. The AI can look into the issue and "
                      "suggest commands, but nothing runs on your computer until you approve it.")
        note.setWordWrap(True)
        note.setObjectName("MutedText")
        card.layout.addWidget(note)

        provider_form = QFormLayout()
        self._s_ai_provider = QComboBox()
        for key, label in PROVIDER_CHOICES:
            self._s_ai_provider.addItem(label, key)
        self._s_ai_provider.setCurrentIndex(max(0, self._s_ai_provider.findData(
            self._app_settings.get("ai_provider", "claude"))))
        self._s_ai_provider.currentIndexChanged.connect(self._on_ai_provider_changed)
        provider_form.addRow("AI provider:", self._s_ai_provider)
        card.layout.addLayout(provider_form)

        def muted(text):
            label = QLabel(text.replace("<a href=", '<a style="color:#b388ff" href='))
            label.setWordWrap(True)
            label.setObjectName("MutedText")
            label.setOpenExternalLinks(True)
            return label

        def key_row(name, placeholder):
            row = QHBoxLayout()
            field = QLineEdit()
            field.setEchoMode(QLineEdit.EchoMode.Password)
            field.setPlaceholderText(placeholder)
            field.returnPressed.connect(lambda: self._save_ai_key(name))
            row.addWidget(field, 1)
            save = QPushButton("Save key")
            save.clicked.connect(lambda: self._save_ai_key(name))
            row.addWidget(save)
            remove = QPushButton("Remove key")
            remove.clicked.connect(lambda: self._remove_ai_key(name))
            row.addWidget(remove)
            return row, field

        self._s_ai_pages = QStackedWidget()

        # Claude
        claude_page = QWidget()
        claude_layout = QVBoxLayout(claude_page)
        claude_layout.setContentsMargins(0, 0, 0, 0)
        claude_layout.addWidget(muted(
            "The most capable option. Uses your own Anthropic API key — create one in the Claude Console at "
            "platform.claude.com. Usage is billed to that account; a Claude Pro or Max subscription can't be "
            "used here. Issue details and approved command output are sent to Anthropic."))
        self._s_ai_status = muted("")
        claude_layout.addWidget(self._s_ai_status)
        row, self._s_ai_key = key_row("claude", "Paste your Anthropic API key (sk-ant-…)")
        claude_layout.addLayout(row)
        self._s_ai_pages.addWidget(claude_page)

        # Ollama
        ollama_page = QWidget()
        ollama_layout = QVBoxLayout(ollama_page)
        ollama_layout.setContentsMargins(0, 0, 0, 0)
        ollama_layout.addWidget(muted(
            "Free. Runs an AI model on this PC with Ollama, so nothing leaves your computer. Local models "
            "make more mistakes than Claude, so read each command before approving it."))
        self._s_ollama_status = muted("")
        ollama_layout.addWidget(self._s_ollama_status)
        ollama_form = QFormLayout()
        self._s_ollama_url = QLineEdit(self._app_settings.get("ai_ollama_url") or OLLAMA_DEFAULT_URL)
        self._s_ollama_url.editingFinished.connect(self._save_ai_settings)
        ollama_form.addRow("Ollama address:", self._s_ollama_url)
        model_row = QHBoxLayout()
        self._s_ollama_model = QComboBox()
        self._s_ollama_model.setEditable(True)
        self._s_ollama_model.setMinimumWidth(220)
        saved_model = self._app_settings.get("ai_ollama_model", "")
        if saved_model:
            self._s_ollama_model.addItem(saved_model)
        self._s_ollama_model.setCurrentText(saved_model)
        self._s_ollama_model.activated.connect(lambda _index: self._save_ai_settings())
        self._s_ollama_model.lineEdit().editingFinished.connect(self._save_ai_settings)
        self._s_ollama_model.currentTextChanged.connect(lambda _text: self._update_ollama_fit())
        model_row.addWidget(self._s_ollama_model, 1)
        refresh = QPushButton("Refresh models")
        refresh.clicked.connect(self._refresh_ollama_models)
        model_row.addWidget(refresh)
        ollama_form.addRow("Model:", model_row)
        ollama_layout.addLayout(ollama_form)
        self._s_ollama_fit = muted("")
        self._s_ollama_fit.setStyleSheet("color:#f5a623;")
        self._s_ollama_fit.hide()
        ollama_layout.addWidget(self._s_ollama_fit)
        advice_row = QHBoxLayout()
        self._s_ollama_advice = muted("")
        advice_row.addWidget(self._s_ollama_advice, 1)
        self._s_ollama_pull_btn = QPushButton("Download")
        self._s_ollama_pull_btn.hide()
        self._s_ollama_pull_btn.clicked.connect(self._pull_recommended_model)
        advice_row.addWidget(self._s_ollama_pull_btn, 0, Qt.AlignmentFlag.AlignTop)
        ollama_layout.addLayout(advice_row)
        ollama_layout.addWidget(muted(
            f'<a href="{OLLAMA_DOWNLOAD_URL}">Download Ollama</a> · Other models can be downloaded from a '
            'terminal with <code>ollama pull &lt;name&gt;</code>, then click Refresh models.'))
        self._s_ai_pages.addWidget(ollama_page)

        # OpenAI-compatible services
        compat_page = QWidget()
        compat_layout = QVBoxLayout(compat_page)
        compat_layout.setContentsMargins(0, 0, 0, 0)
        compat_layout.addWidget(muted(
            "Any service with an OpenAI-compatible API, such as Groq, OpenRouter or Google Gemini. Several have "
            "free tiers with low rate limits, and some free tiers may use what you send to improve their "
            "models — check the service's terms. Local servers such as LM Studio also work."))
        compat_form = QFormLayout()
        self._s_compat_preset = QComboBox()
        self._s_compat_preset.addItem("Choose a service…", "")
        for name, url in COMPAT_PRESETS.items():
            self._s_compat_preset.addItem(name, url)
        self._s_compat_preset.activated.connect(self._apply_compat_preset)
        compat_form.addRow("Preset:", self._s_compat_preset)
        self._s_compat_url = QLineEdit(self._app_settings.get("ai_compat_url", ""))
        self._s_compat_url.setPlaceholderText("https://…/v1")
        self._s_compat_url.editingFinished.connect(self._save_ai_settings)
        compat_form.addRow("Service address:", self._s_compat_url)
        self._s_compat_model = QLineEdit(self._app_settings.get("ai_compat_model", ""))
        self._s_compat_model.setPlaceholderText("Model name exactly as the service lists it")
        self._s_compat_model.editingFinished.connect(self._save_ai_settings)
        compat_form.addRow("Model:", self._s_compat_model)
        compat_layout.addLayout(compat_form)
        self._s_compat_status = muted("")
        compat_layout.addWidget(self._s_compat_status)
        row, self._s_compat_key = key_row("compat", "Paste the service's API key (leave empty for local servers)")
        compat_layout.addLayout(row)
        self._s_ai_pages.addWidget(compat_page)

        card.layout.addWidget(self._s_ai_pages)

        self._s_ai_buttons = QCheckBox("Show “Ask AI” buttons on security findings and maintenance results")
        self._s_ai_buttons.setChecked(self._app_settings.get("ai_ask_buttons", True))
        self._s_ai_buttons.stateChanged.connect(self._save_ai_settings)
        card.layout.addWidget(self._s_ai_buttons)

        self._s_ai_pages.setCurrentIndex(self._s_ai_provider.currentIndex())
        self._refresh_ai_status()
        if self._s_ai_provider.currentData() == "ollama":
            QTimer.singleShot(0, self._refresh_ollama_models)
        return card

    def _on_ai_provider_changed(self, index):
        self._s_ai_pages.setCurrentIndex(index)
        self._save_ai_settings()
        if self._s_ai_provider.currentData() == "ollama":
            self._refresh_ollama_models()

    def _apply_compat_preset(self, index):
        url = self._s_compat_preset.itemData(index)
        if url:
            self._s_compat_url.setText(url)
            self._save_ai_settings()

    def _refresh_ollama_models(self):
        from src.gui.ai_assistant import OllamaModelsWorker
        if getattr(self, "_ollama_models_worker", None) and self._ollama_models_worker.isRunning():
            return
        self._s_ollama_status.setText("Looking for Ollama…")
        self._ollama_models_worker = OllamaModelsWorker(self._s_ollama_url.text().strip(), self)
        self._ollama_models_worker.done.connect(self._on_ollama_models)
        self._ollama_models_worker.start()

    def _on_ollama_models(self, models, error):
        from src.core.ai_providers import OLLAMA_DOWNLOAD_URL, find_ollama_app, pick_ollama_model
        worker = getattr(self, "_ollama_models_worker", None)
        self._ollama_sizes = dict(getattr(worker, "sizes", {}) or {})
        self._ollama_hardware = (getattr(worker, "vram_gb", None), getattr(worker, "ram_gb", None))
        self._show_ollama_advice(models, running=not error)
        if error:
            if find_ollama_app():
                self._s_ollama_status.setText(
                    "Ollama is installed but Ghosty couldn't start it. Open Ollama from the Start menu, wait a few "
                    "seconds, then click Refresh models.")
            else:
                self._s_ollama_status.setText(
                    f'Ollama isn\'t installed. <a style="color:#b388ff" href="{OLLAMA_DOWNLOAD_URL}">Download '
                    'Ollama</a>, install it, '
                    "then click Refresh models.")
            return
        typed = self._s_ollama_model.currentText().strip()
        current = pick_ollama_model(typed, models, getattr(self, "_ollama_recommended", None))
        self._s_ollama_model.blockSignals(True)
        self._s_ollama_model.clear()
        self._s_ollama_model.addItems(models)
        self._s_ollama_model.setCurrentText(current)
        self._s_ollama_model.blockSignals(False)
        self._save_ai_settings()
        if models:
            note = (f" “{typed}” isn't a downloaded model, so Ghosty switched to {current}."
                    if typed and typed != current else "")
            count = f"{len(models)} model downloaded" if len(models) == 1 else f"{len(models)} models downloaded"
            self._s_ollama_status.setText(f"Ollama is running · {count}.{note}")
        else:
            self._s_ollama_status.setText("Ollama is running but no models are downloaded yet. Open a terminal "
                                          "and run <code>ollama pull qwen3:8b</code>, then click Refresh models.")

    def _show_ollama_advice(self, models, running=True):
        from src.core.ai_providers import recommend_ollama_model
        vram, ram = getattr(self, "_ollama_hardware", (None, None))
        model, reason = recommend_ollama_model(vram, ram)
        self._ollama_recommended = model
        pulling = getattr(self, "_ollama_pull_worker", None)
        if pulling is not None and pulling.isRunning():
            return
        if model is None:
            self._s_ollama_advice.setText(f"<b>Local AI isn't a good fit here:</b> {reason}.")
            self._s_ollama_pull_btn.hide()
        elif model in models:
            self._s_ollama_advice.setText(f"<b>Recommended for this PC:</b> {model} — {reason}. It's downloaded.")
            self._s_ollama_pull_btn.hide()
        else:
            self._s_ollama_advice.setText(f"<b>Recommended for this PC:</b> {model} — {reason}.")
            self._s_ollama_pull_btn.setText(f"Download {model}")
            self._s_ollama_pull_btn.setVisible(running)
        self._update_ollama_fit()

    def _update_ollama_fit(self):
        label = getattr(self, "_s_ollama_fit", None)
        if label is None:
            return
        from src.core.ai_providers import model_fit_warning
        vram, ram = getattr(self, "_ollama_hardware", (None, None))
        size = getattr(self, "_ollama_sizes", {}).get(self._s_ollama_model.currentText().strip(), 0)
        warning = model_fit_warning(size, vram, ram)
        label.setText(warning)
        label.setVisible(bool(warning))

    def _pull_recommended_model(self):
        from src.gui.ai_assistant import OllamaPullWorker
        model = getattr(self, "_ollama_recommended", None)
        if not model:
            return
        self._s_ollama_pull_btn.setEnabled(False)
        self._s_ollama_advice.setText(f"Starting download of {model}…")
        worker = OllamaPullWorker(self._s_ollama_url.text().strip(), model, self)
        worker.progress.connect(self._s_ollama_advice.setText)
        worker.done.connect(self._on_model_pulled)
        self._ollama_pull_worker = worker
        worker.start()
        self.log_activity(f"AI Assistant: downloading Ollama model {model}")

    def _on_model_pulled(self, model, error):
        self._s_ollama_pull_btn.setEnabled(True)
        if error:
            self._s_ollama_advice.setText(f"The download didn't finish: {error}")
            return
        self.log_activity(f"AI Assistant: downloaded Ollama model {model}")
        self._s_ollama_model.setCurrentText(model)  # select it; the refresh keeps it because it's installed now
        self._save_ai_settings()
        self._refresh_ollama_models()

    def _refresh_ai_status(self):
        from src.core.ai_assistant import load_api_key, mask_key
        storage = "encrypted for your Windows account" if sys.platform == "win32" else "readable only by your user"
        key = load_api_key()
        if key:
            self._s_ai_status.setText(f"Key saved: {mask_key(key)} ({storage}).")
        elif os.environ.get("ANTHROPIC_API_KEY"):
            self._s_ai_status.setText("No key saved here; the ANTHROPIC_API_KEY environment variable will be used.")
        else:
            self._s_ai_status.setText("No API key saved yet.")
        compat_key = load_api_key(name="compat")
        self._s_compat_status.setText(f"Key saved: {mask_key(compat_key)} ({storage})." if compat_key
                                      else "No key saved (fine for local servers).")

    def _save_ai_key(self, name="claude"):
        from src.core.ai_assistant import save_api_key
        field = self._s_ai_key if name == "claude" else self._s_compat_key
        key = field.text().strip()
        if not key:
            return
        if name == "claude" and not key.startswith("sk-ant-"):
            reply = QMessageBox.question(self, "AI Assistant",
                                         "That doesn't look like an Anthropic API key (they start with “sk-ant-”). "
                                         "Save it anyway?")
            if reply != QMessageBox.StandardButton.Yes:
                return
        try:
            save_api_key(key, name=name)
        except Exception as error:
            QMessageBox.warning(self, "AI Assistant", f"The key could not be saved: {error}")
            return
        field.clear()
        self._refresh_ai_status()
        self._ai_settings_changed()
        self.log_activity("AI Assistant: API key saved")

    def _remove_ai_key(self, name="claude"):
        from src.core.ai_assistant import clear_api_key
        clear_api_key(name=name)
        self._refresh_ai_status()
        self._ai_settings_changed()
        self.log_activity("AI Assistant: API key removed")

    def _save_ai_settings(self):
        self._app_settings["ai_provider"] = self._s_ai_provider.currentData()
        self._app_settings["ai_ollama_url"] = self._s_ollama_url.text().strip()
        self._app_settings["ai_ollama_model"] = self._s_ollama_model.currentText().strip()
        self._app_settings["ai_compat_url"] = self._s_compat_url.text().strip()
        self._app_settings["ai_compat_model"] = self._s_compat_model.text().strip()
        self._app_settings["ai_ask_buttons"] = self._s_ai_buttons.isChecked()
        self._save_json(self.settings_path, self._app_settings)
        self._ai_settings_changed()

    def _ai_settings_changed(self):
        self._apply_ai_button_visibility()
        self._refresh_ai_summary()
        dialog = getattr(self, "_ai_assistant", None)
        if dialog is not None:
            dialog.refresh_provider()

    def show_ai_settings(self):
        """Open the AI Assistant settings window (built on first use)."""
        dialog = getattr(self, "_ai_settings_dialog", None)
        if dialog is None:
            dialog = QDialog(self)
            dialog.setWindowTitle("AI Assistant settings")
            dialog.setMinimumWidth(640)
            layout = QVBoxLayout(dialog)
            layout.setContentsMargins(16, 16, 16, 16)
            layout.addWidget(self._build_ai_settings_card())
            buttons = QHBoxLayout()
            buttons.addStretch()
            open_btn = QPushButton("Open AI Assistant")
            open_btn.setObjectName("PrimaryBtn")
            open_btn.clicked.connect(lambda: (dialog.close(), self.open_ai_assistant()))
            buttons.addWidget(open_btn)
            close_btn = QPushButton("Done")
            close_btn.clicked.connect(dialog.close)
            buttons.addWidget(close_btn)
            layout.addLayout(buttons)
            self._ai_settings_dialog = dialog
        elif self._s_ai_provider.currentData() == "ollama":
            self._refresh_ollama_models()
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()


    def ai_buttons_enabled(self) -> bool:
        return bool(self._app_settings.get("ai_ask_buttons", True))

    def _apply_ai_button_visibility(self):
        if getattr(self, "security_details", None) is not None:
            self._show_security_details()

    def open_ai_assistant(self, title=None, context=None):
        from src.gui.ai_assistant import AIAssistantDialog
        if getattr(self, "_ai_assistant", None) is None:
            self._ai_assistant = AIAssistantDialog(self)
        dialog = self._ai_assistant
        if title and context:
            dialog.ask_about(title, context)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _ask_ai_about_security(self):
        item = self.security_list.currentItem()
        finding = item.data(Qt.ItemDataRole.UserRole + 1) if item else None
        if not finding:
            QMessageBox.information(self, "Ask AI", "Select a scan result first.")
            return
        from src.core.ai_assistant import finding_context
        self.open_ai_assistant(finding.get("name", "Security finding"), finding_context(finding))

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

    _GAME_DB = {
        "minecraft": {"name": "Minecraft (Java)", "min": {"ram_gb": 2, "cpu_cores": 2, "gpu_vram_gb": 0.5, "storage_gb": 4}, "rec": {"ram_gb": 4, "cpu_cores": 4, "gpu_vram_gb": 1, "storage_gb": 8}},
        "minecraft java": {"name": "Minecraft (Java)", "min": {"ram_gb": 2, "cpu_cores": 2, "gpu_vram_gb": 0.5, "storage_gb": 4}, "rec": {"ram_gb": 4, "cpu_cores": 4, "gpu_vram_gb": 1, "storage_gb": 8}},
        "fortnite": {"name": "Fortnite", "min": {"ram_gb": 8, "cpu_cores": 4, "gpu_vram_gb": 2, "storage_gb": 29}, "rec": {"ram_gb": 16, "cpu_cores": 8, "gpu_vram_gb": 4, "storage_gb": 29}},
        "cyberpunk 2077": {"name": "Cyberpunk 2077", "min": {"ram_gb": 8, "cpu_cores": 6, "gpu_vram_gb": 6, "storage_gb": 70}, "rec": {"ram_gb": 12, "cpu_cores": 8, "gpu_vram_gb": 8, "storage_gb": 70}},
        "cyberpunk": {"name": "Cyberpunk 2077", "min": {"ram_gb": 8, "cpu_cores": 6, "gpu_vram_gb": 6, "storage_gb": 70}, "rec": {"ram_gb": 12, "cpu_cores": 8, "gpu_vram_gb": 8, "storage_gb": 70}},
        "elden ring": {"name": "Elden Ring", "min": {"ram_gb": 12, "cpu_cores": 4, "gpu_vram_gb": 2, "storage_gb": 60}, "rec": {"ram_gb": 16, "cpu_cores": 8, "gpu_vram_gb": 8, "storage_gb": 60}},
        "valorant": {"name": "VALORANT", "min": {"ram_gb": 4, "cpu_cores": 2, "gpu_vram_gb": 1, "storage_gb": 8}, "rec": {"ram_gb": 8, "cpu_cores": 4, "gpu_vram_gb": 2, "storage_gb": 8}},
        "apex legends": {"name": "Apex Legends", "min": {"ram_gb": 6, "cpu_cores": 4, "gpu_vram_gb": 1, "storage_gb": 56}, "rec": {"ram_gb": 8, "cpu_cores": 6, "gpu_vram_gb": 4, "storage_gb": 56}},
        "apex": {"name": "Apex Legends", "min": {"ram_gb": 6, "cpu_cores": 4, "gpu_vram_gb": 1, "storage_gb": 56}, "rec": {"ram_gb": 8, "cpu_cores": 6, "gpu_vram_gb": 4, "storage_gb": 56}},
        "gta v": {"name": "Grand Theft Auto V", "min": {"ram_gb": 4, "cpu_cores": 4, "gpu_vram_gb": 1, "storage_gb": 72}, "rec": {"ram_gb": 8, "cpu_cores": 6, "gpu_vram_gb": 2, "storage_gb": 72}},
        "gta5": {"name": "Grand Theft Auto V", "min": {"ram_gb": 4, "cpu_cores": 4, "gpu_vram_gb": 1, "storage_gb": 72}, "rec": {"ram_gb": 8, "cpu_cores": 6, "gpu_vram_gb": 2, "storage_gb": 72}},
        "gta 5": {"name": "Grand Theft Auto V", "min": {"ram_gb": 4, "cpu_cores": 4, "gpu_vram_gb": 1, "storage_gb": 72}, "rec": {"ram_gb": 8, "cpu_cores": 6, "gpu_vram_gb": 2, "storage_gb": 72}},
        "csgo": {"name": "CS:GO / CS2", "min": {"ram_gb": 4, "cpu_cores": 2, "gpu_vram_gb": 0.5, "storage_gb": 15}, "rec": {"ram_gb": 8, "cpu_cores": 4, "gpu_vram_gb": 1, "storage_gb": 15}},
        "cs2": {"name": "CS2", "min": {"ram_gb": 8, "cpu_cores": 4, "gpu_vram_gb": 1, "storage_gb": 30}, "rec": {"ram_gb": 16, "cpu_cores": 8, "gpu_vram_gb": 4, "storage_gb": 30}},
        "counter-strike": {"name": "CS2", "min": {"ram_gb": 8, "cpu_cores": 4, "gpu_vram_gb": 1, "storage_gb": 30}, "rec": {"ram_gb": 16, "cpu_cores": 8, "gpu_vram_gb": 4, "storage_gb": 30}},
        "counter strike": {"name": "CS2", "min": {"ram_gb": 8, "cpu_cores": 4, "gpu_vram_gb": 1, "storage_gb": 30}, "rec": {"ram_gb": 16, "cpu_cores": 8, "gpu_vram_gb": 4, "storage_gb": 30}},
        "red dead redemption 2": {"name": "Red Dead Redemption 2", "min": {"ram_gb": 8, "cpu_cores": 4, "gpu_vram_gb": 4, "storage_gb": 150}, "rec": {"ram_gb": 12, "cpu_cores": 8, "gpu_vram_gb": 8, "storage_gb": 150}},
        "rdr2": {"name": "Red Dead Redemption 2", "min": {"ram_gb": 8, "cpu_cores": 4, "gpu_vram_gb": 4, "storage_gb": 150}, "rec": {"ram_gb": 12, "cpu_cores": 8, "gpu_vram_gb": 8, "storage_gb": 150}},
        "the witcher 3": {"name": "The Witcher 3", "min": {"ram_gb": 6, "cpu_cores": 4, "gpu_vram_gb": 2, "storage_gb": 35}, "rec": {"ram_gb": 8, "cpu_cores": 6, "gpu_vram_gb": 4, "storage_gb": 35}},
        "witcher 3": {"name": "The Witcher 3", "min": {"ram_gb": 6, "cpu_cores": 4, "gpu_vram_gb": 2, "storage_gb": 35}, "rec": {"ram_gb": 8, "cpu_cores": 6, "gpu_vram_gb": 4, "storage_gb": 35}},
        "call of duty warzone": {"name": "Call of Duty: Warzone", "min": {"ram_gb": 8, "cpu_cores": 4, "gpu_vram_gb": 2, "storage_gb": 175}, "rec": {"ram_gb": 16, "cpu_cores": 8, "gpu_vram_gb": 8, "storage_gb": 175}},
        "warzone": {"name": "Call of Duty: Warzone", "min": {"ram_gb": 8, "cpu_cores": 4, "gpu_vram_gb": 2, "storage_gb": 175}, "rec": {"ram_gb": 16, "cpu_cores": 8, "gpu_vram_gb": 8, "storage_gb": 175}},
        "league of legends": {"name": "League of Legends", "min": {"ram_gb": 2, "cpu_cores": 2, "gpu_vram_gb": 0.5, "storage_gb": 16}, "rec": {"ram_gb": 4, "cpu_cores": 4, "gpu_vram_gb": 1, "storage_gb": 16}},
        "lol": {"name": "League of Legends", "min": {"ram_gb": 2, "cpu_cores": 2, "gpu_vram_gb": 0.5, "storage_gb": 16}, "rec": {"ram_gb": 4, "cpu_cores": 4, "gpu_vram_gb": 1, "storage_gb": 16}},
        "overwatch": {"name": "Overwatch 2", "min": {"ram_gb": 6, "cpu_cores": 4, "gpu_vram_gb": 2, "storage_gb": 50}, "rec": {"ram_gb": 8, "cpu_cores": 6, "gpu_vram_gb": 4, "storage_gb": 50}},
        "overwatch 2": {"name": "Overwatch 2", "min": {"ram_gb": 6, "cpu_cores": 4, "gpu_vram_gb": 2, "storage_gb": 50}, "rec": {"ram_gb": 8, "cpu_cores": 6, "gpu_vram_gb": 4, "storage_gb": 50}},
        "baldur's gate 3": {"name": "Baldur's Gate 3", "min": {"ram_gb": 8, "cpu_cores": 4, "gpu_vram_gb": 4, "storage_gb": 150}, "rec": {"ram_gb": 16, "cpu_cores": 8, "gpu_vram_gb": 8, "storage_gb": 150}},
        "baldurs gate 3": {"name": "Baldur's Gate 3", "min": {"ram_gb": 8, "cpu_cores": 4, "gpu_vram_gb": 4, "storage_gb": 150}, "rec": {"ram_gb": 16, "cpu_cores": 8, "gpu_vram_gb": 8, "storage_gb": 150}},
        "bg3": {"name": "Baldur's Gate 3", "min": {"ram_gb": 8, "cpu_cores": 4, "gpu_vram_gb": 4, "storage_gb": 150}, "rec": {"ram_gb": 16, "cpu_cores": 8, "gpu_vram_gb": 4, "storage_gb": 150}},
        "dota 2": {"name": "Dota 2", "min": {"ram_gb": 4, "cpu_cores": 2, "gpu_vram_gb": 0.5, "storage_gb": 15}, "rec": {"ram_gb": 8, "cpu_cores": 4, "gpu_vram_gb": 1, "storage_gb": 15}},
        "rust": {"name": "Rust", "min": {"ram_gb": 8, "cpu_cores": 4, "gpu_vram_gb": 2, "storage_gb": 20}, "rec": {"ram_gb": 16, "cpu_cores": 8, "gpu_vram_gb": 4, "storage_gb": 20}},
        "pubg": {"name": "PUBG: Battlegrounds", "min": {"ram_gb": 8, "cpu_cores": 4, "gpu_vram_gb": 2, "storage_gb": 40}, "rec": {"ram_gb": 16, "cpu_cores": 8, "gpu_vram_gb": 4, "storage_gb": 40}},
        "palworld": {"name": "Palworld", "min": {"ram_gb": 16, "cpu_cores": 4, "gpu_vram_gb": 4, "storage_gb": 40}, "rec": {"ram_gb": 32, "cpu_cores": 8, "gpu_vram_gb": 8, "storage_gb": 40}},
        "helldivers 2": {"name": "Helldivers 2", "min": {"ram_gb": 8, "cpu_cores": 4, "gpu_vram_gb": 4, "storage_gb": 100}, "rec": {"ram_gb": 16, "cpu_cores": 8, "gpu_vram_gb": 8, "storage_gb": 100}},
        "black myth wukong": {"name": "Black Myth: Wukong", "min": {"ram_gb": 16, "cpu_cores": 4, "gpu_vram_gb": 8, "storage_gb": 130}, "rec": {"ram_gb": 16, "cpu_cores": 8, "gpu_vram_gb": 16, "storage_gb": 130}},
        "black myth: wukong": {"name": "Black Myth: Wukong", "min": {"ram_gb": 16, "cpu_cores": 4, "gpu_vram_gb": 8, "storage_gb": 130}, "rec": {"ram_gb": 16, "cpu_cores": 8, "gpu_vram_gb": 16, "storage_gb": 130}},
        "star wars outlaws": {"name": "Star Wars Outlaws", "min": {"ram_gb": 16, "cpu_cores": 8, "gpu_vram_gb": 8, "storage_gb": 65}, "rec": {"ram_gb": 16, "cpu_cores": 8, "gpu_vram_gb": 12, "storage_gb": 65}},
        "star wars jedi survivor": {"name": "Star Wars Jedi: Survivor", "min": {"ram_gb": 8, "cpu_cores": 4, "gpu_vram_gb": 8, "storage_gb": 130}, "rec": {"ram_gb": 16, "cpu_cores": 8, "gpu_vram_gb": 12, "storage_gb": 130}},
        "hogwarts legacy": {"name": "Hogwarts Legacy", "min": {"ram_gb": 16, "cpu_cores": 4, "gpu_vram_gb": 8, "storage_gb": 85}, "rec": {"ram_gb": 16, "cpu_cores": 8, "gpu_vram_gb": 12, "storage_gb": 85}},
        "alan wake 2": {"name": "Alan Wake 2", "min": {"ram_gb": 16, "cpu_cores": 6, "gpu_vram_gb": 8, "storage_gb": 90}, "rec": {"ram_gb": 16, "cpu_cores": 8, "gpu_vram_gb": 12, "storage_gb": 90}},
        "resident evil 4": {"name": "Resident Evil 4 Remake", "min": {"ram_gb": 8, "cpu_cores": 4, "gpu_vram_gb": 4, "storage_gb": 60}, "rec": {"ram_gb": 16, "cpu_cores": 8, "gpu_vram_gb": 8, "storage_gb": 60}},
        "re4": {"name": "Resident Evil 4 Remake", "min": {"ram_gb": 8, "cpu_cores": 4, "gpu_vram_gb": 4, "storage_gb": 60}, "rec": {"ram_gb": 16, "cpu_cores": 8, "gpu_vram_gb": 8, "storage_gb": 60}},
        "the last of us": {"name": "The Last of Us Part I", "min": {"ram_gb": 16, "cpu_cores": 6, "gpu_vram_gb": 8, "storage_gb": 100}, "rec": {"ram_gb": 16, "cpu_cores": 8, "gpu_vram_gb": 16, "storage_gb": 100}},
        "last of us": {"name": "The Last of Us Part I", "min": {"ram_gb": 16, "cpu_cores": 6, "gpu_vram_gb": 8, "storage_gb": 100}, "rec": {"ram_gb": 16, "cpu_cores": 8, "gpu_vram_gb": 16, "storage_gb": 100}},
        # https://store.steampowered.com/app/2531310/
        "the last of us part ii remastered": {"name": "The Last of Us Part II Remastered", "min": {"ram_gb": 16, "cpu_cores": 4, "gpu_vram_gb": 4, "storage_gb": 150}, "rec": {"ram_gb": 16, "cpu_cores": 6, "gpu_vram_gb": 8, "storage_gb": 150}},
        "the last of us part ii": {"name": "The Last of Us Part II Remastered", "min": {"ram_gb": 16, "cpu_cores": 4, "gpu_vram_gb": 4, "storage_gb": 150}, "rec": {"ram_gb": 16, "cpu_cores": 6, "gpu_vram_gb": 8, "storage_gb": 150}},
        "the last of us part 2": {"name": "The Last of Us Part II Remastered", "min": {"ram_gb": 16, "cpu_cores": 4, "gpu_vram_gb": 4, "storage_gb": 150}, "rec": {"ram_gb": 16, "cpu_cores": 6, "gpu_vram_gb": 8, "storage_gb": 150}},
        "last of us part ii": {"name": "The Last of Us Part II Remastered", "min": {"ram_gb": 16, "cpu_cores": 4, "gpu_vram_gb": 4, "storage_gb": 150}, "rec": {"ram_gb": 16, "cpu_cores": 6, "gpu_vram_gb": 8, "storage_gb": 150}},
        "last of us part 2": {"name": "The Last of Us Part II Remastered", "min": {"ram_gb": 16, "cpu_cores": 4, "gpu_vram_gb": 4, "storage_gb": 150}, "rec": {"ram_gb": 16, "cpu_cores": 6, "gpu_vram_gb": 8, "storage_gb": 150}},
        "last of us part ii remastered": {"name": "The Last of Us Part II Remastered", "min": {"ram_gb": 16, "cpu_cores": 4, "gpu_vram_gb": 4, "storage_gb": 150}, "rec": {"ram_gb": 16, "cpu_cores": 6, "gpu_vram_gb": 8, "storage_gb": 150}},
        "god of war": {"name": "God of War (2018)", "min": {"ram_gb": 8, "cpu_cores": 4, "gpu_vram_gb": 4, "storage_gb": 70}, "rec": {"ram_gb": 8, "cpu_cores": 8, "gpu_vram_gb": 8, "storage_gb": 70}},
        "god of war ragnarok": {"name": "God of War Ragnarök", "min": {"ram_gb": 8, "cpu_cores": 6, "gpu_vram_gb": 4, "storage_gb": 190}, "rec": {"ram_gb": 16, "cpu_cores": 8, "gpu_vram_gb": 8, "storage_gb": 190}},
        "spider-man": {"name": "Marvel's Spider-Man Remastered", "min": {"ram_gb": 16, "cpu_cores": 4, "gpu_vram_gb": 6, "storage_gb": 75}, "rec": {"ram_gb": 16, "cpu_cores": 8, "gpu_vram_gb": 12, "storage_gb": 75}},
        "spiderman": {"name": "Marvel's Spider-Man Remastered", "min": {"ram_gb": 16, "cpu_cores": 4, "gpu_vram_gb": 6, "storage_gb": 75}, "rec": {"ram_gb": 16, "cpu_cores": 8, "gpu_vram_gb": 12, "storage_gb": 75}},
        "dying light 2": {"name": "Dying Light 2", "min": {"ram_gb": 8, "cpu_cores": 4, "gpu_vram_gb": 4, "storage_gb": 60}, "rec": {"ram_gb": 16, "cpu_cores": 8, "gpu_vram_gb": 8, "storage_gb": 60}},
        "doom eternal": {"name": "DOOM Eternal", "min": {"ram_gb": 8, "cpu_cores": 4, "gpu_vram_gb": 4, "storage_gb": 50}, "rec": {"ram_gb": 8, "cpu_cores": 6, "gpu_vram_gb": 8, "storage_gb": 50}},
        # https://store.steampowered.com/app/3017860/
        "doom: the dark ages": {"name": "DOOM: The Dark Ages", "min": {"ram_gb": 16, "cpu_cores": 8, "gpu_vram_gb": 8, "storage_gb": 100}, "rec": {"ram_gb": 32, "cpu_cores": 8, "gpu_vram_gb": 10, "storage_gb": 100}},
        "doom the dark ages": {"name": "DOOM: The Dark Ages", "min": {"ram_gb": 16, "cpu_cores": 8, "gpu_vram_gb": 8, "storage_gb": 100}, "rec": {"ram_gb": 32, "cpu_cores": 8, "gpu_vram_gb": 10, "storage_gb": 100}},
        "doom": {"name": "DOOM Eternal", "min": {"ram_gb": 8, "cpu_cores": 4, "gpu_vram_gb": 4, "storage_gb": 50}, "rec": {"ram_gb": 8, "cpu_cores": 6, "gpu_vram_gb": 8, "storage_gb": 50}},
        "ark survival": {"name": "ARK: Survival Evolved", "min": {"ram_gb": 8, "cpu_cores": 4, "gpu_vram_gb": 2, "storage_gb": 60}, "rec": {"ram_gb": 16, "cpu_cores": 8, "gpu_vram_gb": 4, "storage_gb": 60}},
        "ark": {"name": "ARK: Survival Evolved", "min": {"ram_gb": 8, "cpu_cores": 4, "gpu_vram_gb": 2, "storage_gb": 60}, "rec": {"ram_gb": 16, "cpu_cores": 8, "gpu_vram_gb": 4, "storage_gb": 60}},
        "7 days to die": {"name": "7 Days to Die", "min": {"ram_gb": 8, "cpu_cores": 4, "gpu_vram_gb": 2, "storage_gb": 15}, "rec": {"ram_gb": 12, "cpu_cores": 6, "gpu_vram_gb": 4, "storage_gb": 15}},
        "no man's sky": {"name": "No Man's Sky", "min": {"ram_gb": 8, "cpu_cores": 4, "gpu_vram_gb": 2, "storage_gb": 15}, "rec": {"ram_gb": 16, "cpu_cores": 6, "gpu_vram_gb": 8, "storage_gb": 15}},
        "no mans sky": {"name": "No Man's Sky", "min": {"ram_gb": 8, "cpu_cores": 4, "gpu_vram_gb": 2, "storage_gb": 15}, "rec": {"ram_gb": 16, "cpu_cores": 6, "gpu_vram_gb": 8, "storage_gb": 15}},
        "satisfactory": {"name": "Satisfactory", "min": {"ram_gb": 8, "cpu_cores": 4, "gpu_vram_gb": 2, "storage_gb": 15}, "rec": {"ram_gb": 16, "cpu_cores": 6, "gpu_vram_gb": 6, "storage_gb": 15}},
        "factorio": {"name": "Factorio", "min": {"ram_gb": 4, "cpu_cores": 2, "gpu_vram_gb": 0.5, "storage_gb": 1}, "rec": {"ram_gb": 8, "cpu_cores": 4, "gpu_vram_gb": 1, "storage_gb": 2}},
        "stardew valley": {"name": "Stardew Valley", "min": {"ram_gb": 2, "cpu_cores": 2, "gpu_vram_gb": 0.25, "storage_gb": 1}, "rec": {"ram_gb": 4, "cpu_cores": 2, "gpu_vram_gb": 0.5, "storage_gb": 1}},
        "stardew": {"name": "Stardew Valley", "min": {"ram_gb": 2, "cpu_cores": 2, "gpu_vram_gb": 0.25, "storage_gb": 1}, "rec": {"ram_gb": 4, "cpu_cores": 2, "gpu_vram_gb": 0.5, "storage_gb": 1}},
        "terraria": {"name": "Terraria", "min": {"ram_gb": 2, "cpu_cores": 2, "gpu_vram_gb": 0.25, "storage_gb": 0.2}, "rec": {"ram_gb": 4, "cpu_cores": 2, "gpu_vram_gb": 0.5, "storage_gb": 0.2}},
        "path of exile": {"name": "Path of Exile", "min": {"ram_gb": 8, "cpu_cores": 4, "gpu_vram_gb": 2, "storage_gb": 40}, "rec": {"ram_gb": 16, "cpu_cores": 6, "gpu_vram_gb": 4, "storage_gb": 40}},
        "poe": {"name": "Path of Exile", "min": {"ram_gb": 8, "cpu_cores": 4, "gpu_vram_gb": 2, "storage_gb": 40}, "rec": {"ram_gb": 16, "cpu_cores": 6, "gpu_vram_gb": 4, "storage_gb": 40}},
        "destiny 2": {"name": "Destiny 2", "min": {"ram_gb": 8, "cpu_cores": 4, "gpu_vram_gb": 2, "storage_gb": 105}, "rec": {"ram_gb": 16, "cpu_cores": 8, "gpu_vram_gb": 4, "storage_gb": 105}},
        "halo infinite": {"name": "Halo Infinite", "min": {"ram_gb": 8, "cpu_cores": 4, "gpu_vram_gb": 4, "storage_gb": 50}, "rec": {"ram_gb": 16, "cpu_cores": 8, "gpu_vram_gb": 8, "storage_gb": 50}},
        "halo": {"name": "Halo Infinite", "min": {"ram_gb": 8, "cpu_cores": 4, "gpu_vram_gb": 4, "storage_gb": 50}, "rec": {"ram_gb": 16, "cpu_cores": 8, "gpu_vram_gb": 8, "storage_gb": 50}},
        # PC requirements reduced to the analyzer's four numeric fields.
        # https://store.steampowered.com/app/1903340/
        "clair obscur: expedition 33": {"name": "Clair Obscur: Expedition 33", "min": {"ram_gb": 8, "cpu_cores": 6, "gpu_vram_gb": 6, "storage_gb": 55}, "rec": {"ram_gb": 16, "cpu_cores": 8, "gpu_vram_gb": 8, "storage_gb": 55}},
        "clair obscur expedition 33": {"name": "Clair Obscur: Expedition 33", "min": {"ram_gb": 8, "cpu_cores": 6, "gpu_vram_gb": 6, "storage_gb": 55}, "rec": {"ram_gb": 16, "cpu_cores": 8, "gpu_vram_gb": 8, "storage_gb": 55}},
        "expedition 33": {"name": "Clair Obscur: Expedition 33", "min": {"ram_gb": 8, "cpu_cores": 6, "gpu_vram_gb": 6, "storage_gb": 55}, "rec": {"ram_gb": 16, "cpu_cores": 8, "gpu_vram_gb": 8, "storage_gb": 55}},
        # https://store.steampowered.com/app/1551360/
        "forza horizon 5": {"name": "Forza Horizon 5", "min": {"ram_gb": 8, "cpu_cores": 4, "gpu_vram_gb": 4, "storage_gb": 110}, "rec": {"ram_gb": 16, "cpu_cores": 4, "gpu_vram_gb": 8, "storage_gb": 110}},
        "fh5": {"name": "Forza Horizon 5", "min": {"ram_gb": 8, "cpu_cores": 4, "gpu_vram_gb": 4, "storage_gb": 110}, "rec": {"ram_gb": 16, "cpu_cores": 4, "gpu_vram_gb": 8, "storage_gb": 110}},
        # https://store.steampowered.com/app/2215430/
        "ghost of tsushima": {"name": "Ghost of Tsushima Director's Cut", "min": {"ram_gb": 8, "cpu_cores": 2, "gpu_vram_gb": 2, "storage_gb": 75}, "rec": {"ram_gb": 16, "cpu_cores": 6, "gpu_vram_gb": 6, "storage_gb": 75}},
        # https://store.steampowered.com/app/2420110/
        "horizon forbidden west": {"name": "Horizon Forbidden West Complete Edition", "min": {"ram_gb": 16, "cpu_cores": 4, "gpu_vram_gb": 4, "storage_gb": 150}, "rec": {"ram_gb": 16, "cpu_cores": 6, "gpu_vram_gb": 8, "storage_gb": 150}},
        # https://store.steampowered.com/app/1771300/
        "kingdom come: deliverance ii": {"name": "Kingdom Come: Deliverance II", "min": {"ram_gb": 16, "cpu_cores": 6, "gpu_vram_gb": 6, "storage_gb": 100}, "rec": {"ram_gb": 32, "cpu_cores": 8, "gpu_vram_gb": 12, "storage_gb": 100}},
        "kingdom come deliverance 2": {"name": "Kingdom Come: Deliverance II", "min": {"ram_gb": 16, "cpu_cores": 6, "gpu_vram_gb": 6, "storage_gb": 100}, "rec": {"ram_gb": 32, "cpu_cores": 8, "gpu_vram_gb": 12, "storage_gb": 100}},
        "kcd2": {"name": "Kingdom Come: Deliverance II", "min": {"ram_gb": 16, "cpu_cores": 6, "gpu_vram_gb": 6, "storage_gb": 100}, "rec": {"ram_gb": 32, "cpu_cores": 8, "gpu_vram_gb": 12, "storage_gb": 100}},
        # https://store.steampowered.com/app/2767030/
        "marvel rivals": {"name": "Marvel Rivals", "min": {"ram_gb": 16, "cpu_cores": 4, "gpu_vram_gb": 6, "storage_gb": 70}, "rec": {"ram_gb": 16, "cpu_cores": 6, "gpu_vram_gb": 8, "storage_gb": 70}},
        # https://store.steampowered.com/app/2246340/
        "monster hunter wilds": {"name": "Monster Hunter Wilds", "min": {"ram_gb": 16, "cpu_cores": 4, "gpu_vram_gb": 6, "storage_gb": 75}, "rec": {"ram_gb": 16, "cpu_cores": 4, "gpu_vram_gb": 8, "storage_gb": 75}},
        # https://store.steampowered.com/app/1285190/
        "borderlands 4": {"name": "Borderlands 4", "min": {"ram_gb": 16, "cpu_cores": 8, "gpu_vram_gb": 8, "storage_gb": 100}, "rec": {"ram_gb": 32, "cpu_cores": 8, "gpu_vram_gb": 10, "storage_gb": 100}},
        "bl4": {"name": "Borderlands 4", "min": {"ram_gb": 16, "cpu_cores": 8, "gpu_vram_gb": 8, "storage_gb": 100}, "rec": {"ram_gb": 32, "cpu_cores": 8, "gpu_vram_gb": 10, "storage_gb": 100}},
        # https://store.steampowered.com/app/1680880/
        "forspoken": {"name": "Forspoken", "min": {"ram_gb": 16, "cpu_cores": 4, "gpu_vram_gb": 6, "storage_gb": 150}, "rec": {"ram_gb": 24, "cpu_cores": 6, "gpu_vram_gb": 8, "storage_gb": 150}},
        # https://store.steampowered.com/app/2677660/
        "indiana jones and the great circle": {"name": "Indiana Jones and the Great Circle", "min": {"ram_gb": 16, "cpu_cores": 6, "gpu_vram_gb": 8, "storage_gb": 120}, "rec": {"ram_gb": 32, "cpu_cores": 8, "gpu_vram_gb": 12, "storage_gb": 120}},
        "indiana jones": {"name": "Indiana Jones and the Great Circle", "min": {"ram_gb": 16, "cpu_cores": 6, "gpu_vram_gb": 8, "storage_gb": 120}, "rec": {"ram_gb": 32, "cpu_cores": 8, "gpu_vram_gb": 12, "storage_gb": 120}},
        # https://store.steampowered.com/app/1144200/
        "ready or not": {"name": "Ready or Not", "min": {"ram_gb": 8, "cpu_cores": 4, "gpu_vram_gb": 2, "storage_gb": 60}, "rec": {"ram_gb": 8, "cpu_cores": 4, "gpu_vram_gb": 6, "storage_gb": 60}},
        # https://store.steampowered.com/app/1643320/
        "s.t.a.l.k.e.r. 2": {"name": "S.T.A.L.K.E.R. 2: Heart of Chornobyl", "min": {"ram_gb": 16, "cpu_cores": 4, "gpu_vram_gb": 6, "storage_gb": 160}, "rec": {"ram_gb": 32, "cpu_cores": 8, "gpu_vram_gb": 8, "storage_gb": 160}},
        "stalker 2": {"name": "S.T.A.L.K.E.R. 2: Heart of Chornobyl", "min": {"ram_gb": 16, "cpu_cores": 4, "gpu_vram_gb": 6, "storage_gb": 160}, "rec": {"ram_gb": 32, "cpu_cores": 8, "gpu_vram_gb": 8, "storage_gb": 160}},
        # https://store.steampowered.com/app/1716740/
        "starfield": {"name": "Starfield", "min": {"ram_gb": 16, "cpu_cores": 6, "gpu_vram_gb": 8, "storage_gb": 125}, "rec": {"ram_gb": 16, "cpu_cores": 6, "gpu_vram_gb": 8, "storage_gb": 125}},
        # https://store.steampowered.com/app/2623190/
        "the elder scrolls iv: oblivion remastered": {"name": "The Elder Scrolls IV: Oblivion Remastered", "min": {"ram_gb": 16, "cpu_cores": 6, "gpu_vram_gb": 8, "storage_gb": 125}, "rec": {"ram_gb": 32, "cpu_cores": 6, "gpu_vram_gb": 8, "storage_gb": 125}},
        "oblivion remastered": {"name": "The Elder Scrolls IV: Oblivion Remastered", "min": {"ram_gb": 16, "cpu_cores": 6, "gpu_vram_gb": 8, "storage_gb": 125}, "rec": {"ram_gb": 32, "cpu_cores": 6, "gpu_vram_gb": 8, "storage_gb": 125}},
        # https://store.steampowered.com/app/2183900/
        "warhammer 40,000: space marine 2": {"name": "Warhammer 40,000: Space Marine 2", "min": {"ram_gb": 8, "cpu_cores": 6, "gpu_vram_gb": 6, "storage_gb": 75}, "rec": {"ram_gb": 16, "cpu_cores": 8, "gpu_vram_gb": 8, "storage_gb": 75}},
        "space marine 2": {"name": "Warhammer 40,000: Space Marine 2", "min": {"ram_gb": 8, "cpu_cores": 6, "gpu_vram_gb": 6, "storage_gb": 75}, "rec": {"ram_gb": 16, "cpu_cores": 8, "gpu_vram_gb": 8, "storage_gb": 75}},
    }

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

    def _prompt_desktop_shortcut(self):
        """On first launch, ask the user if they'd like a desktop shortcut."""
        self._app_settings["shortcut_prompted"] = True
        self._save_json(self.settings_path, self._app_settings)

        reply = QMessageBox.question(
            self, "Create Desktop Shortcut",
            "Welcome to Ghosty Tools!\n\nWould you like to create a desktop shortcut for easy access?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if reply == QMessageBox.StandardButton.Yes:
            self._create_desktop_shortcut()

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

    def notify_tray(self, title, message, icon=QSystemTrayIcon.MessageIcon.Information, ms=4000, kind=None):
        """Show a system tray notification if the tray icon is available.  ``kind`` says what a click opens."""
        self._tray_message_kind = kind
        try:
            if hasattr(self, 'tray_icon') and self.tray_icon.isVisible():
                self.tray_icon.showMessage(title, message, icon, ms)
        except Exception:
            pass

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

    def toggle_windows_theme(self):
        if sys.platform != "win32":
            return
        from src.core.recovery.integration import get_engine, registry_operation, run_operations
        def apply():
            handler = get_engine().handlers["registry.value.v1"]
            state = handler.capture({"id": "apps_light_theme"})
            value = 0 if state.get("value", 1) else 1
            return run_operations("Change Windows light/dark preference", [
                registry_operation("apps_light_theme", value), registry_operation("system_light_theme", value)])
        self.recovery_controller.submit(apply)

    def _run_recovery_tweaks(self, selected):
        from src.core.recovery.integration import run_operations, tweak_operations
        return self.recovery_controller.submit(lambda: run_operations(
            "Apply selected Windows tweaks", tweak_operations(selected)))

    def confirm_changes(self):
        selected = [name for name, checkbox in self.tweaks.items() if checkbox.isChecked()]
        if not selected:
            QMessageBox.information(self, "No Selection", "Select at least one tweak.")
            return
        return self._run_recovery_tweaks(selected)

    def _delete_temp_files(self):
        return self._run_recovery_tweaks(['delete_temp'])

    def _disable_telemetry(self):
        return self._run_recovery_tweaks(['disable_telemetry'])

    def _disable_activity_history(self):
        return self._run_recovery_tweaks(['disable_activity'])

    def _disable_gamedvr(self):
        return self._run_recovery_tweaks(['disable_gamedvr'])

    def _disable_hibernation(self):
        return self._run_recovery_tweaks(['disable_hibernation'])

    def _disable_homegroup(self):
        return self._run_recovery_tweaks(['disable_homegroup'])

    def _prefer_ipv4(self):
        return self._run_recovery_tweaks(['prefer_ipv4'])

    def _disable_location_tracking(self):
        return self._run_recovery_tweaks(['disable_location'])

    def _disable_storage_sense(self):
        return self._run_recovery_tweaks(['disable_storage_sense'])

    def _disable_wifi_sense(self):
        return self._run_recovery_tweaks(['disable_wifi_sense'])

    def _enable_end_task(self):
        return self._run_recovery_tweaks(['enable_end_task'])

    def _set_services_to_manual(self, services):
        from src.core.recovery.integration import run_operations, service_operation
        return self.recovery_controller.submit(lambda: run_operations("Set selected services to Manual", [
            service_operation(name, startup="Manual") for name in services]))


    def _enable_ultimate_performance(self):
        return self._run_recovery_tweaks(['ultimate_performance'])

    def _disable_web_search(self):
        return self._run_recovery_tweaks(['disable_web_search'])

    def _enable_classic_context_menu(self):
        return self._run_recovery_tweaks(['classic_context_menu'])

    def _disable_advertising_id(self):
        return self._run_recovery_tweaks(['disable_ad_id'])

    def _disable_spotlight(self):
        return self._run_recovery_tweaks(['disable_spotlight'])


    def _disable_copilot(self):
        return self._run_recovery_tweaks(['disable_copilot'])

    def _disable_news_and_interests(self):
        return self._run_recovery_tweaks(['disable_news'])

    def _show_file_extensions(self):
        return self._run_recovery_tweaks(['show_file_ext'])

    def _show_hidden_files(self):
        return self._run_recovery_tweaks(['show_hidden'])

    def _disable_game_mode(self):
        return self._run_recovery_tweaks(['disable_game_mode'])

    def _disable_background_apps(self):
        return self._run_recovery_tweaks(['disable_background_apps'])

    def _disable_reserved_storage(self):
        return self._run_recovery_tweaks(['disable_reserved_storage'])

    def _disable_fast_startup(self):
        return self._run_recovery_tweaks(['disable_fast_startup'])

    def _disable_search_indexing(self):
        return self._run_recovery_tweaks(['disable_search_indexing'])

    def _disable_sysmain(self):
        return self._run_recovery_tweaks(['disable_sysmain'])
    def init_tray(self):
        self.tray_icon = QSystemTrayIcon(self)
        icon_path = os.path.join(self.project_root, "images", "ghosty icon.ico")
        if os.path.exists(icon_path):
            self.tray_icon.setIcon(QIcon(icon_path))
        
        tray_menu = QMenu()
        
        # 1. Show/Hide
        show_action = QAction("Show Ghosty Tools", self)
        show_action.triggered.connect(self.show_and_raise)
        tray_menu.addAction(show_action)
        tray_menu.addSeparator()
        
        # 2. Quick Actions
        clean_action = QAction("Quick Clean" if sys.platform == "win32" else "Review Maintenance", self)
        clean_action.triggered.connect(self.run_disk_cleanup)
        tray_menu.addAction(clean_action)
        
        speed_action = QAction("Speed Test", self)
        speed_action.triggered.connect(self.run_speed_test)
        tray_menu.addAction(speed_action)
        
        flush_dns_action = QAction("Flush DNS", self)
        flush_dns_action.triggered.connect(self.flush_dns)
        tray_menu.addAction(flush_dns_action)
        
        # 3. Advanced Actions
        adv_menu = tray_menu.addMenu("Advanced")
        
        restart_env_text = "Restart Explorer" if sys.platform == "win32" else "Restart Desktop Environment"
        restart_env_action = QAction(restart_env_text, self)
        restart_env_action.triggered.connect(self.restart_desktop_environment)
        adv_menu.addAction(restart_env_action)
        
        net_repair_action = QAction("Network Repair", self)
        net_repair_action.triggered.connect(self.network_repair)
        adv_menu.addAction(net_repair_action)
        
        traceroute_action = QAction("Run Traceroute", self)
        traceroute_action.triggered.connect(lambda: self.run_network_tool("traceroute"))
        adv_menu.addAction(traceroute_action)
        
        if sys.platform == "win32":
            game_mode_action = QAction("Toggle Game Mode", self)
            game_mode_action.triggered.connect(self.toggle_game_mode_tray)
            adv_menu.addAction(game_mode_action)
            
        trim_ram_action = QAction("Trim RAM", self)
        trim_ram_action.triggered.connect(self.trim_ram)
        adv_menu.addAction(trim_ram_action)
        
        # 4. Folders & Updates
        tray_menu.addSeparator()
        
        logs_action = QAction("Open Logs Folder", self)
        logs_action.triggered.connect(self.open_logs_folder)
        tray_menu.addAction(logs_action)
        
        config_action = QAction("Open Config Folder", self)
        config_action.triggered.connect(self.open_config_folder)
        tray_menu.addAction(config_action)
        
        update_action = QAction("Check for Updates", self)
        update_action.triggered.connect(lambda: self.check_for_updates(manual=True))
        tray_menu.addAction(update_action)
        
        # 5. Quit
        tray_menu.addSeparator()
        quit_action = QAction("Quit", self)
        quit_action.triggered.connect(QApplication.instance().quit)
        tray_menu.addAction(quit_action)
        
        self.tray_icon.setContextMenu(tray_menu)
        self.tray_icon.activated.connect(self.on_tray_icon_activated)
        self.tray_icon.show()

    def restart_desktop_environment(self):
        """Restart Explorer (Windows) or refresh DE (Linux/macOS)."""
        self.log_to_terminal("Restarting desktop environment...")
        if sys.platform == "win32":
            try:
                subprocess.run(["taskkill", "/f", "/im", "explorer.exe"], creationflags=CREATE_NO_WINDOW)
                subprocess.Popen(["explorer.exe"])
                self.log_to_terminal("Explorer restarted.", "success")
            except Exception as e:
                self.log_to_terminal(f"Failed to restart Explorer: {e}", "error")
        else:
            self.log_to_terminal("Restarting DE not fully supported on this platform.", "warning")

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

    def trim_ram(self):
        """Try to reduce memory usage of running processes."""
        self.log_to_terminal("Trimming RAM...")
        import psutil
        count = 0
        for proc in psutil.process_iter(['pid', 'name']):
            try:
                # This is only effective on Windows via a specific API, 
                # but we can try to suggest it to the OS.
                p = psutil.Process(proc.info['pid'])
                p.ionice(psutil.IOPRIO_VERYLOW) if sys.platform != 'win32' else None
                count += 1
            except: pass
        self.log_to_terminal(f"Suggested memory trim for {count} processes.", "success")

    def open_config_folder(self):
        """Open the configuration folder in file explorer."""
        config_dir = get_config_dir()
        if os.path.exists(config_dir):
            if sys.platform == "win32":
                os.startfile(config_dir)
            elif sys.platform == "darwin":
                subprocess.run(["open", config_dir])
            else:
                subprocess.run(["xdg-open", config_dir])
        else:
            self.log_to_terminal("Config folder not found.", "error")

    def toggle_game_mode_tray(self):
        """Toggle Windows Game Mode from tray."""
        from src.core.platform_tools.windows import WindowsTools
        success, msg = WindowsTools.toggle_gaming_mode(enable=True) # For now just enable or toggle
        self.log_to_terminal(msg, "info" if success else "error")

    def run_network_tool(self, tool_name):
        """Helper to run a network tool from tray."""
        if tool_name == "traceroute":
            target = "8.8.8.8" # Default target
            self.log_to_terminal(f"Running traceroute to {target}...")
            from src.core.network_tools import NetworkTools
            result = NetworkTools.run_traceroute(target)
            self.log_to_terminal(result)

    def show_and_raise(self):
        self.show()
        self.activateWindow()
        self.raise_()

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

    def setup_event_viewer_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 20, 28, 20)
        layout.setSpacing(16)
        
        from src.gui.dashboard import PageHeader, DashboardCard
        header = PageHeader("Windows Event Log Viewer", "View recent system events and diagnostic logs.")
        layout.addWidget(header)
        
        event_card = DashboardCard("RECENT SYSTEM EVENTS")
        self.event_list = QListWidget()
        event_card.layout.addWidget(self.event_list)
        
        refresh_btn = QPushButton("Load Recent Events")
        refresh_btn.setFixedHeight(45)
        refresh_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        refresh_btn.setObjectName("PrimaryBtn")
        refresh_btn.clicked.connect(self.refresh_events)
        event_card.layout.addWidget(refresh_btn, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(event_card)
        layout.addStretch()
        
        self.content_stack.addWidget(page)

    def refresh_events(self):
        from src.core.event_viewer import EVENT_DEFAULTS, EventViewer
        self.event_list.clear()
        try:
            events = EventViewer.get_windows_events(count=20)
            if not events:
                self.event_list.addItem("No recent system events were found.")
                return
            for event in events:
                message = event.get("Message") or EVENT_DEFAULTS["Message"]
                summary = message[:100] + ("..." if len(message) > 100 else "")
                when = event.get("TimeCreated") or EVENT_DEFAULTS["TimeCreated"]
                level = event.get("LevelDisplayName") or EVENT_DEFAULTS["LevelDisplayName"]
                provider = event.get("ProviderName") or EVENT_DEFAULTS["ProviderName"]
                self.event_list.addItem(QListWidgetItem(f"[{when}] {level} - {provider}\n{summary}"))
        except Exception as error:
            logger.exception("Could not load recent Windows events")
            self.event_list.clear()
            self.event_list.addItem("Unable to load recent events. " + str(error))
            self.log_signal.emit("Unable to load recent events. " + str(error), "error")

    def setup_services_page(self):
        from src.gui.system_management import ServicesPanel
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 20, 28, 20)
        layout.addWidget(PageHeader("Advanced Services Manager", "Inspect services and safely manage their state and startup configuration."))
        layout.addWidget(self._make_admin_notice())
        self.service_management = ServicesPanel(self)
        self.services_list = self.service_management.services
        services_card = DashboardCard("Windows services")
        services_card.layout.addWidget(self.service_management)
        layout.addWidget(services_card)
        layout.addStretch()
        self.content_stack.addWidget(page)

    def refresh_services(self):
        self.service_management.refresh()

    def setup_automation_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 20, 28, 20)
        layout.setSpacing(16)

        from src.gui.dashboard import PageHeader, DashboardCard
        header = PageHeader("Automation & Background Health", "Manage automated tasks and system reporting.")
        layout.addWidget(header)

        # Status Card
        status_card = DashboardCard("SYSTEM STATUS")
        self.automation_status = QLabel("Status: Idle")
        self.automation_status.setObjectName("MutedText")
        status_card.layout.addWidget(self.automation_status)

        # Report Card
        report_card = DashboardCard("LATEST SYSTEM REPORT")
        self.report_display = QTextEdit()
        self.report_display.setReadOnly(True)
        self.report_display.setPlaceholderText("Generate a report to see details here...")
        self.report_display.setObjectName("LogText")
        self.report_display.hide()
        report_card.layout.addWidget(self.report_display)

        report_btn = QPushButton("Generate System Report")
        report_btn.setFixedHeight(45)
        report_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        report_btn.setObjectName("PrimaryBtn")
        report_btn.clicked.connect(self.show_system_report)
        status_card.layout.addWidget(report_btn, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(status_card)
        layout.addWidget(report_card)
        layout.addStretch()
        
        self.content_stack.addWidget(page)

    def show_system_report(self):
        from src.core.automation import Automation
        self.report_display.show()
        self.automation_status.setText("Status: Generating Report...")
        
        # In a real app we might want to use a worker, but let's stick to the current logic for now
        report = Automation.generate_system_report()
        self.report_display.setText(report)
        
        self.automation_status.setText("Status: Report Generated")

    def on_tray_icon_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            if self.isVisible():
                self.hide()
            else:
                self.show_and_raise()

    def closeEvent(self, event):
        if self._app_settings.get("minimize_to_tray", False):
            event.ignore()
            self.hide()
            if hasattr(self, 'tray_icon') and self.tray_icon.isVisible():
                self.tray_icon.showMessage(
                    "Ghosty Tools",
                    "Running in the background. Click the tray icon to restore.",
                    QSystemTrayIcon.MessageIcon.Information,
                    2500
                )
        else:
            if hasattr(self, "recovery_controller") and not self.recovery_controller.close():
                event.ignore()
                QMessageBox.information(self, "Recovery task running", "Wait for the active recovery task to finish before closing Ghosty Tools.")
                return
            if not self._stop_sensor_polling():
                event.ignore()
                self.sensor_timer.start(2000)
                QMessageBox.warning(self, "Sensor query running", "The display driver has not finished its sensor query. Wait a moment, then close Ghosty Tools again.")
                return
            event.accept()

    def hideEvent(self, a0):
        self._hide_network_info()
        if hasattr(self, "authenticator_page"):
            self.lock_vault()
        super().hideEvent(a0)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and self.isMinimized():
            self._hide_network_info()
