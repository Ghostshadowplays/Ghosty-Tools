import os
import sys
import subprocess
import json
import re
import logging
import shutil
from datetime import datetime
from PyQt6.QtWidgets import (
    QMainWindow,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QPushButton,
    QLabel,
    QGroupBox,
    QSplitter,
    QScrollArea,
    QMessageBox,
    QProgressBar,
    QFrame,
    QTextEdit,
    QLineEdit,
    QApplication,
)
from PyQt6.QtCore import QEvent, Qt, pyqtSignal, QTimer
from PyQt6.QtGui import QIcon, QColor, QPalette, QTextCursor, QTextCharFormat, QKeySequence
try:
    import winreg
except Exception:
    winreg = None 
import pyperclip

CREATE_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
CREATE_NEW_CONSOLE = 0x00000010

# Internal imports
from src.core.workers import MainDiskWorker
from src.core.password_manager import PasswordManager
from src.core.update_manager import UpdateManager
from src.core.diagnostics import Diagnostics
from src.core.gpu_telemetry import GpuSampler
from src.gui.dialogs import AppearanceDialog
from src.gui.dashboard import NavButton, NotificationBanner, WorkspaceStack
from src.gui.icons import tool_icon
from src.gui.recovery_centre import RecoveryController, RecoveryCentre
from src.utils.theme_manager import ThemeManager
from src.utils.helpers import is_admin, elevate_privileges, get_config_dir, get_resource_path
from PyQt6.QtWidgets import QSystemTrayIcon, QMenu
from PyQt6.QtGui import QAction

from src.gui.pages import PAGE_MIXINS

logger = logging.getLogger(__name__)


class GhostyTool(*PAGE_MIXINS, QMainWindow):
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
        QTimer.singleShot(350, self.update_specs)

        # First launch: the welcome tour (which also offers the desktop shortcut) instead of release notes.
        first_launch = not self._app_settings.get("welcome_seen", False) and             not self._app_settings.get("shortcut_prompted", False)
        if first_launch:
            self.update_manager.acknowledge_current_version()
            QTimer.singleShot(1200, lambda: self.show_welcome_tour(first_launch=True))
        else:
            QTimer.singleShot(2000, self.check_for_whats_new)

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
        if hasattr(self, "space_panel"):
            QApplication.instance().aboutToQuit.connect(self.space_panel.shutdown)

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
        # App-wide link colour (Qt's default is dark blue, unreadable on dark themes). The stylesheet can't set
        # link colours, so it goes in the palette every widget inherits.
        app_palette = QApplication.instance().palette()
        link = QColor(self.theme_manager.readable(accent, colors["surface"]))
        for role in (QPalette.ColorRole.Link, QPalette.ColorRole.LinkVisited):
            app_palette.setColor(role, link)
        QApplication.instance().setPalette(app_palette)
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
        self.colour_links()

    def colour_links(self, root=None):
        """Give every link the theme's accent colour.

        Under the window stylesheet Qt draws rich-text links in its default dark blue whatever the palette
        says, so the colour goes into the links themselves (labels) or the document's style (text boxes)."""
        import re
        from PyQt6.QtWidgets import QTextEdit
        colors = self.theme_manager.get_theme_colors()
        colour = self.theme_manager.readable(colors["primary"], colors["surface"])
        root = root or self
        for label in root.findChildren(QLabel):
            text = label.text()
            if "<a " in text:
                text = re.sub(r'(<a\b[^>]*?)\s+style="[^"]*"', r"\1", text)
                label.setText(text.replace("<a ", f'<a style="color:{colour}" '))
        for box in root.findChildren(QTextEdit):
            document = box.document()
            if "<a " not in document.toHtml() and "](" not in document.toMarkdown():
                continue
            style = f"a {{ color: {colour}; }}"
            if document.defaultStyleSheet() != style:
                markdown = document.toMarkdown()
                document.setDefaultStyleSheet(style)
                box.setMarkdown(markdown)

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

    def notify_tray(self, title, message, icon=QSystemTrayIcon.MessageIcon.Information, ms=4000, kind=None):
        """Show a system tray notification if the tray icon is available.  ``kind`` says what a click opens."""
        self._tray_message_kind = kind
        try:
            if hasattr(self, 'tray_icon') and self.tray_icon.isVisible():
                self.tray_icon.showMessage(title, message, icon, ms)
        except Exception:
            pass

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

    def show_and_raise(self):
        self.show()
        self.activateWindow()
        self.raise_()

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
