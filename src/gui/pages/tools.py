"""Events, Services and Automation pages."""

import logging
from src.gui.dashboard import DashboardCard, PageHeader
from PyQt6.QtWidgets import QLabel, QListWidget, QListWidgetItem, QPushButton, QTextEdit, QVBoxLayout, QWidget
from PyQt6.QtCore import Qt
logger = logging.getLogger(__name__)


class AdminToolsPageMixin:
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
        self.event_list.setMinimumHeight(360)
        from src.gui.dashboard import hint_label, show_when_filled
        event_card.layout.addWidget(show_when_filled(self.event_list, hint_label(
            "Shows the most recent warnings and errors Windows has logged. Useful when something crashed or "
            "behaved oddly.")))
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
