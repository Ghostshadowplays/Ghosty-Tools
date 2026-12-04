"""Privacy page: audit and browser data."""

from src.gui.dashboard import DashboardCard, PageHeader, hint_label, show_when_filled
from src.core.workers import PrivacyAuditWorker
from PyQt6.QtWidgets import QListWidget, QListWidgetItem, QMessageBox, QPushButton, QSizePolicy, QVBoxLayout, QWidget
from PyQt6.QtCore import Qt


class PrivacyPageMixin:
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
        self.audit_results.setMinimumHeight(220)
        audit_card.layout.addWidget(show_when_filled(self.audit_results, hint_label(
            "Checks Windows privacy settings such as telemetry, the advertising ID, activity history and "
            "location. Nothing is changed.")))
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
        self.browser_list.model().rowsInserted.connect(self._fit_browser_list)
        self.browser_list.model().modelReset.connect(self._fit_browser_list)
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

    def _fit_browser_list(self, *_):
        """Size the browser list to its rows instead of leaving a tall empty box."""
        rows = self.browser_list.count()
        self.browser_list.setFixedHeight(max(1, rows) * 38 + 6)
        self.browser_list.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.browser_list.setVisible(rows > 0)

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
