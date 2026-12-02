"""Network Guardian window: diagnostics, explained problems, approved repairs, verification."""

from __future__ import annotations

import json

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QSplitter, QTextEdit,
                             QTreeWidget, QTreeWidgetItem, QVBoxLayout)

from src.core.network_guardian import RepairCentre

MARK = {True: "PASS", False: "FAIL", None: "UNKNOWN"}
SEVERITY_COLOR = {"Critical": "#f44747", "Warning": "#FBAB7E", "Information": "#8a8a8a"}


class NetworkGuardianDialog(QDialog):
    def __init__(self, window, centre_factory=RepairCentre):
        super().__init__(window)
        self.window = window
        self.centre_factory = centre_factory
        self.scan_result = None
        self.busy = False
        self.setObjectName("NetworkGuardian")
        self.setWindowTitle("Network Guardian")
        self.resize(980, 700)
        layout = QVBoxLayout(self)
        title = QLabel("Network Guardian")
        title.setObjectName("PageTitle")
        layout.addWidget(title)
        intro = QLabel("Diagnoses IPv4, IPv6, DHCP, DNS, routing, VPN and proxy problems using real connection tests. "
                       "Repairs are only applied after you review and approve them. Configuration changes create a "
                       "recovery snapshot first and are verified afterwards.")
        intro.setWordWrap(True)
        intro.setObjectName("MutedText")
        layout.addWidget(intro)
        self.status = QLabel("Ready to scan.")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        splitter = QSplitter(Qt.Orientation.Vertical)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Item", "Status", "Details"])
        self.tree.itemSelectionChanged.connect(self._show_selected)
        self.tree.itemChanged.connect(lambda *_: self.repair_button.setEnabled(not self.busy and bool(self._checked_repairs())))
        splitter.addWidget(self.tree)
        self.details = QTextEdit()
        self.details.setReadOnly(True)
        self.details.setPlaceholderText("Select a test, problem, adapter or repair to see its details.")
        splitter.addWidget(self.details)
        splitter.setSizes([430, 200])
        layout.addWidget(splitter, 1)

        row = QHBoxLayout()
        self.scan_button = QPushButton("Scan Network")
        self.scan_button.setObjectName("PrimaryBtn")
        self.scan_button.clicked.connect(self.scan)
        self.repair_button = QPushButton("Review && Apply Selected Repairs")
        self.repair_button.setEnabled(False)
        self.repair_button.clicked.connect(self.apply_selected)
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        row.addWidget(self.scan_button)
        row.addWidget(self.repair_button)
        row.addStretch()
        row.addWidget(close)
        layout.addLayout(row)

    # ── background helpers ───────────────────────────────────────────────
    def _submit(self, function, callback):
        controller = getattr(self.window, "recovery_controller", None)
        if controller is None:
            try:
                callback({"value": function()})
            except Exception as error:
                callback({"error": str(error)})
            return
        controller.submit(function, callback)

    def _set_busy(self, busy, message):
        self.busy = busy
        self.scan_button.setEnabled(not busy)
        self.repair_button.setEnabled(not busy and bool(self._checked_repairs()))
        self.status.setText(message)

    # ── scanning ─────────────────────────────────────────────────────────
    def scan(self):
        if self.busy:
            return
        self._set_busy(True, "Scanning adapters, routes and connectivity… (this can take up to 30 seconds)")

        def work():
            centre = self.centre_factory()
            result = centre.scan()
            centre.record_scan(result)
            return result
        self._submit(work, self._scanned)

    def _scanned(self, outcome):
        if "error" in outcome:
            self._set_busy(False, "Scan failed: " + outcome["error"])
            return
        self.scan_result = outcome["value"]
        self._populate(self.scan_result)
        problems = [p for p in self.scan_result["problems"] if p["severity"] != "Information"]
        self._set_busy(False, f"Scan complete: {len(problems)} problem(s) need attention." if problems
                       else "Scan complete: no problems that need repair were found.")
        log = getattr(self.window, "log_signal", None)
        if log is not None:
            log.emit(f"Network Guardian: {len(problems)} problem(s) detected", "warning" if problems else "success")

    def _populate(self, result):
        self.tree.clear()
        tests = QTreeWidgetItem(["Connectivity tests", "", "Independent tests; ICMP ping is not used as a verdict"])
        for test in result["tests"]:
            item = QTreeWidgetItem([test["name"], MARK[test["passed"]], test["detail"][:160]])
            item.setData(0, Qt.ItemDataRole.UserRole, ("test", test))
            tests.addChild(item)
        problems = QTreeWidgetItem(["Detected problems", str(len(result["problems"])), ""])
        for problem in result["problems"]:
            item = QTreeWidgetItem([problem["title"], problem["severity"], problem["adapter"]])
            item.setForeground(1, self._color(problem["severity"]))
            item.setData(0, Qt.ItemDataRole.UserRole, ("problem", problem))
            problems.addChild(item)
        repairs = QTreeWidgetItem(["Available repairs", str(len(result["repairs"])), "Tick the repairs you want to review"])
        for index, plan in enumerate(result["repairs"]):
            item = QTreeWidgetItem([plan["title"], plan["capability"], plan["adapter"] or plan["problem"]])
            item.setData(0, Qt.ItemDataRole.UserRole, ("repair", plan))
            if plan["supported"]:
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(0, Qt.CheckState.Unchecked)
            else:
                item.setDisabled(True)
                item.setText(2, plan["reason"])
            repairs.addChild(item)
        adapters = QTreeWidgetItem(["Network adapters", str(len(result["state"]["adapters"])), ""])
        for adapter in result["state"]["adapters"]:
            addresses = ", ".join(entry["address"] for entry in adapter.get("ipv4", []))
            item = QTreeWidgetItem([adapter.get("name", ""), f"{adapter.get('status', '')} · {adapter.get('kind', '')}",
                                    addresses])
            item.setData(0, Qt.ItemDataRole.UserRole, ("adapter", adapter))
            adapters.addChild(item)
        for errors in result["state"].get("errors", []):
            adapters.addChild(QTreeWidgetItem(["Limitation", "", errors]))
        for top in (tests, problems, repairs, adapters):
            self.tree.addTopLevelItem(top)
            top.setExpanded(True)
        for column in range(2):
            self.tree.resizeColumnToContents(column)

    @staticmethod
    def _color(severity):
        from PyQt6.QtGui import QColor
        return QColor(SEVERITY_COLOR.get(severity, "#d4d4d4"))

    def _show_selected(self):
        items = self.tree.selectedItems()
        if not items:
            return
        data = items[0].data(0, Qt.ItemDataRole.UserRole)
        if not data:
            self.details.clear()
            return
        kind, value = data
        if kind == "problem":
            text = [value["title"], f"Severity: {value['severity']}", "", value["explanation"], "",
                    "Impact: " + value["impact"]]
            if value["adapter"]:
                text.append("Adapter: " + value["adapter"])
            if value["evidence"]:
                text += ["", "Evidence:"] + [f"  • {line}" for line in value["evidence"]]
            text.append("")
            text.append("Suggested repairs: " + (", ".join(value["repairs"]) if value["repairs"] else "none needed"))
            self.details.setPlainText("\n".join(text))
        elif kind == "repair":
            self.details.setPlainText(self._describe_repair(value))
        else:
            self.details.setPlainText(json.dumps(value, indent=2, ensure_ascii=False, default=str))

    @staticmethod
    def _describe_repair(plan):
        lines = [plan["title"], f"Fixes: {plan['problem']}", f"Adapter: {plan['adapter'] or 'All adapters'}",
                 f"Recovery classification: {plan['capability']}", f"Risk: {plan['risk']}", "", plan["explanation"], "",
                 "Current configuration:", json.dumps(plan["current"], indent=2, ensure_ascii=False) if plan["current"] else "  (not applicable)",
                 "", "Proposed configuration:", json.dumps(plan["proposed"], indent=2, ensure_ascii=False) if plan["proposed"] else "  (no configuration change)"]
        if plan["capability"] == "Non-Recoverable":
            lines += ["", "This action cannot be undone by Ghosty Tools."]
        return "\n".join(lines)

    # ── repairs ──────────────────────────────────────────────────────────
    def _checked_repairs(self):
        plans = []
        for index in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(index)
            for child in range(top.childCount()):
                item = top.child(child)
                data = item.data(0, Qt.ItemDataRole.UserRole)
                if data and data[0] == "repair" and item.checkState(0) == Qt.CheckState.Checked:
                    plans.append(data[1])
        return plans

    def apply_selected(self):
        plans = self._checked_repairs()
        if not plans or self.busy:
            return
        summary = "\n\n".join(self._describe_repair(plan) for plan in plans)
        box = QMessageBox(self)
        box.setWindowTitle("Approve network repairs")
        box.setIcon(QMessageBox.Icon.Warning)
        box.setText(f"Apply {len(plans)} repair(s)? Your connection may drop briefly.")
        box.setInformativeText("Configuration changes show a recovery preview and must pass verification. "
                               "Connectivity is re-tested after every repair.")
        box.setDetailedText(summary)
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        if box.exec() != QMessageBox.StandardButton.Yes:
            return
        self._set_busy(True, "Applying approved repairs and verifying connectivity…")

        def work():
            centre = self.centre_factory()
            results = []
            for plan in plans:
                try:
                    results.append(centre.execute(plan, approved=True))
                except Exception as error:
                    results.append({"title": plan["title"], "result": "Failed", "errors": [str(error)], "summary": "",
                                    "verification": []})
            return results
        self._submit(work, self._repaired)

    def _repaired(self, outcome):
        if "error" in outcome:
            self._set_busy(False, "Repairs failed: " + outcome["error"])
            return
        lines = []
        for result in outcome["value"]:
            lines.append(f"{result['title']}: {result['result']}")
            if result.get("execution"):
                lines.append("  Execution: " + result["execution"])
            if result.get("rollback"):
                lines.append("  Recovery: " + json.dumps(result["rollback"]))
            for error in result.get("errors", []):
                lines.append("  Error: " + error)
            for warning in result.get("warnings", []):
                lines.append("  Note: " + warning)
            if result.get("verification"):
                lines.append("  Verification after repair:")
                lines += [f"    {MARK[test['passed']]:7} {test['name']}" for test in result["verification"]]
            if result.get("summary"):
                lines.append("  " + result["summary"])
            lines.append("")
        self.details.setPlainText("\n".join(lines))
        failed = [r for r in outcome["value"] if r["result"] != "Succeeded"]
        self._set_busy(False, "Repairs finished. " + ("Some repairs did not fully succeed; review the results below."
                                                      if failed else "All repairs succeeded and were verified."))
