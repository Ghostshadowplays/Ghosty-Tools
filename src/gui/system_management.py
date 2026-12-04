"""Service and local port controls using existing components and recovery jobs."""

import json
import sys

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QComboBox, QDialog, QGridLayout, QLabel, QLineEdit,
                            QListWidget, QListWidgetItem, QMessageBox, QPushButton,
                            QTextEdit, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from src.core.port_manager import PortManager
from src.core.recovery.models import RecoveryError
from src.core.services_manager import ServicesManager


class ServicesPanel(QWidget):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.records = []
        self.busy = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search service name, display name, status or startup type")
        self.search.textChanged.connect(self.filter)
        layout.addWidget(self.search)
        self.status = QLabel("Refresh to load all Windows services. Select one or more services for a coordinated transaction.")
        self.status.setObjectName("MutedText")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.services = QListWidget()
        self.services.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self.services.currentItemChanged.connect(self.details)
        self.services.setMinimumHeight(200)
        layout.addWidget(self.services)
        self.information = QTextEdit()
        self.information.setReadOnly(True)
        self.information.setObjectName("LogText")
        self.information.setMaximumHeight(160)
        layout.addWidget(self.information)
        from src.gui.dashboard import show_when_filled
        show_when_filled(self.services)      # no big empty boxes before the first refresh
        show_when_filled(self.information)
        self.startup = QComboBox()
        for label, action in (("Automatic", "automatic"), ("Automatic (Delayed Start)", "delayed"),
                              ("Manual", "manual"), ("Disabled", "disabled")):
            self.startup.addItem(label, action)
        layout.addWidget(self.startup)
        actions = QGridLayout()
        actions.setSpacing(8)
        for column in range(3):
            actions.setColumnStretch(column, 1)
        self.buttons = []
        for index, (label, callback) in enumerate((("Refresh Services", self.refresh),
                ("Start Service", lambda: self.change("start")), ("Stop Service", lambda: self.change("stop")),
                ("Restart Service", lambda: self.change("restart")),
                ("Apply Startup Type", lambda: self.change(self.startup.currentData())),
                ("View Service Details", self.details), ("View Recovery", self.window.recovery_controller.show))):
            button = QPushButton(label)
            if label == "Refresh Services":
                button.setObjectName("PrimaryBtn")
            elif label == "Stop Service":
                button.setObjectName("DangerBtn")
            button.clicked.connect(callback)
            self.buttons.append(button)
            actions.addWidget(button, index // 3, index % 3)
        layout.addLayout(actions)

    def _busy(self, value):
        self.busy = value
        for button in self.buttons:
            button.setEnabled(not value)

    def refresh(self):
        if self.busy:
            return
        if sys.platform != "win32":
            self.status.setText("Windows service management is not available on this platform.")
            return
        self._busy(True)
        self.status.setText("Reading Windows services…")
        self.window.recovery_controller.submit(ServicesManager.get_services, self._loaded)

    def _loaded(self, outcome):
        self._busy(False)
        if "error" in outcome:
            self.status.setText("Services could not be loaded: " + outcome["error"])
            return
        self.records = outcome["value"]
        self.filter()

    def filter(self, *_):
        selected = {item.data(Qt.ItemDataRole.UserRole)["Name"] for item in self.services.selectedItems()}
        self.services.clear()
        query = self.search.text().strip().casefold()
        for record in self.records:
            text = f"{record['DisplayName']} ({record['Name']}) · {record['Status']} · {record['StartType']}"
            if query not in text.casefold():
                continue
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, record)
            self.services.addItem(item)
            item.setSelected(record["Name"] in selected)
        self.status.setText(f"{self.services.count()} of {len(self.records)} services · protected services cannot be stopped or disabled")

    def details(self, *_):
        item = self.services.currentItem()
        if item is None:
            return
        name = item.data(Qt.ItemDataRole.UserRole)["Name"]
        self.window.recovery_controller.submit(
            lambda: self.window.recovery_controller.provider().handlers["service.config.v1"].capture({"name": name}),
            lambda outcome: self.information.setPlainText(outcome.get("error") or json.dumps(outcome["value"], indent=2)))

    def change(self, action):
        if self.busy:
            return
        names = [item.data(Qt.ItemDataRole.UserRole)["Name"] for item in self.services.selectedItems()]
        try:
            operations = ServicesManager.operations(names, action)
        except RecoveryError as error:
            QMessageBox.information(self, "Services", str(error))
            return
        self._busy(True)
        def finished(outcome):
            self._busy(False)
            self.window.recovery_controller._report(outcome)
            self.refresh()
        self.window.recovery_controller.submit(lambda: self.window.recovery_controller.provider().run(
            "Manage selected services", operations), finished)


class PortManagement(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.manager = PortManager()
        self.busy = False
        self.setWindowTitle("Network · Port Management")
        self.resize(960, 720)
        layout = QVBoxLayout(self)
        notice = QLabel("Firewall changes use recovery snapshots and a connectivity confirmation watchdog. "
                        "Restoring firewall or service configuration does not restore lost connections or unsaved process data.")
        notice.setWordWrap(True)
        layout.addWidget(notice)
        self.status = QLabel("Refresh to inspect local listeners and Ghosty-created port rules.")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter local ports, addresses, processes or services")
        self.search.textChanged.connect(self.filter)
        layout.addWidget(self.search)
        self.listeners = QTreeWidget()
        self.listeners.setHeaderLabels(["Port", "Protocol", "Address", "PID", "Process", "Services"])
        self.listeners.setSelectionMode(QTreeWidget.SelectionMode.ExtendedSelection)
        layout.addWidget(self.listeners)
        self.rules = QTreeWidget()
        self.rules.setHeaderLabels(["Ghosty Port Rule", "Protocol", "Ports", "Direction", "Action", "Enabled"])
        self.rules.setSelectionMode(QTreeWidget.SelectionMode.ExtendedSelection)
        layout.addWidget(self.rules)
        settings = QGridLayout()
        self.ports = QLineEdit()
        self.ports.setPlaceholderText("Ports, for example 21, 22, 3306, 6379")
        settings.addWidget(self.ports, 0, 0, 1, 2)
        self.protocol = QComboBox()
        self.protocol.addItems(["TCP", "UDP"])
        self.direction = QComboBox()
        self.direction.addItems(["Inbound", "Outbound"])
        settings.addWidget(self.protocol, 1, 0)
        settings.addWidget(self.direction, 1, 1)
        layout.addLayout(settings)
        actions = QGridLayout()
        self.buttons = []
        for index, (label, callback) in enumerate((("Refresh Ports", self.refresh),
                ("Block Selected Ports", lambda: self.firewall("Block")), ("Allow Selected Ports", lambda: self.firewall("Allow")),
                ("Remove Selected Ghosty Rules", self.remove), ("Stop Associated Services", lambda: self.services("stop")),
                ("Start Associated Services", lambda: self.services("start")),
                ("Terminate Associated Processes", self.terminate), ("View Port Details", self.details),
                ("View Recovery", window.recovery_controller.show))):
            button = QPushButton(label)
            button.clicked.connect(callback)
            self.buttons.append(button)
            actions.addWidget(button, index // 3, index % 3)
        layout.addLayout(actions)
        self.data = {"listeners": [], "rules": []}

    def _busy(self, value):
        self.busy = value
        for button in self.buttons:
            button.setEnabled(not value)

    def refresh(self):
        if self.busy:
            return
        self._busy(True)
        self.status.setText("Reading local ports, process ownership and firewall rules…")
        self.window.recovery_controller.submit(self.manager.inventory, self._loaded)

    def _loaded(self, outcome):
        self._busy(False)
        if "error" in outcome:
            self.status.setText("Port information unavailable: " + outcome["error"])
            return
        self.data = outcome["value"]
        self.filter()

    def filter(self, *_):
        self.listeners.clear()
        query = self.search.text().strip().casefold()
        for row in self.data["listeners"]:
            values = [str(row["port"]), row["protocol"], row["address"], str(row["pid"] or "Unknown"), row["process"], ", ".join(row["services"])]
            if query not in " ".join(values).casefold():
                continue
            item = QTreeWidgetItem(values)
            item.setData(0, Qt.ItemDataRole.UserRole, row)
            self.listeners.addTopLevelItem(item)
        self.rules.clear()
        for rule in self.data["rules"]:
            item = QTreeWidgetItem([rule["display"], rule["protocol"], ", ".join(rule["ports"]), rule["direction"], rule["action"], rule["enabled"]])
            item.setData(0, Qt.ItemDataRole.UserRole, rule)
            self.rules.addTopLevelItem(item)
        self.status.setText(f"{self.listeners.topLevelItemCount()} local listeners · {len(self.data['rules'])} Ghosty-created firewall rules")

    def selected(self):
        return [item.data(0, Qt.ItemDataRole.UserRole) for item in self.listeners.selectedItems()]

    def run_plan(self, label, builder):
        if self.busy:
            return
        try:
            operations = builder()
        except RecoveryError as error:
            QMessageBox.information(self, "Port Management", str(error))
            return
        self._busy(True)
        def finished(outcome):
            self._busy(False)
            self.window.recovery_controller._report(outcome)
            self.refresh()
        self.window.recovery_controller.submit(lambda: self.window.recovery_controller.provider().run(label, operations), finished)

    def firewall(self, action):
        ports = self.ports.text().strip() or [row["port"] for row in self.selected()]
        self.run_plan(action + " network ports", lambda: self.manager.firewall_operations(
            ports, self.protocol.currentText(), self.direction.currentText(), action))

    def remove(self):
        rules = [item.data(0, Qt.ItemDataRole.UserRole) for item in self.rules.selectedItems()]
        self.run_plan("Remove Ghosty port rules", lambda: self.manager.removal_operations(rules))

    def services(self, action):
        self.run_plan(action.title() + " port services", lambda: self.manager.service_operations(self.selected(), action))

    def terminate(self):
        self.run_plan("Terminate port processes", lambda: self.manager.process_operations(self.selected()))

    def details(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Selected port ownership")
        dialog.resize(740, 520)
        layout = QVBoxLayout(dialog)
        text = QTextEdit()
        text.setReadOnly(True)
        text.setPlainText(json.dumps(self.selected(), indent=2))
        layout.addWidget(text)
        dialog.exec()
