"""Maintenance window, lore panel and Network Guardian window (offscreen, no system changes)."""

import os
import unittest
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QWidget

from src.core.maintenance import Command, READ_ONLY, Step, windows_plan


class FakeMain(QWidget):
    def __init__(self):
        super().__init__()
        self.log_signal = MagicMock()
        self.recovery_controller = None


def engine():
    value = MagicMock()
    value.health_report.return_value = {"status": "Healthy", "summary": "ok", "checks": [], "block_all": False,
                                        "block_high_risk": False}
    return value


class MaintenanceWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from src.gui.maintenance_window import MaintenanceWindow
        self.main = FakeMain()
        self.window = MaintenanceWindow(self.main, windows_plan("C"))
        self.addCleanup(self.window.deleteLater)

    def test_plan_page_defaults_and_branding(self):
        options = self.window.selected_options()
        self.assertTrue(options["recovery_health"])
        self.assertTrue(options["tuning"])
        self.assertFalse(options["network_reset"])
        self.assertFalse(options["stale_uninstall"])
        self.assertEqual(self.window.stack.currentIndex(), 0)
        self.assertIn("#C586F0", self.window.styleSheet())
        self.assertIn("#00C8FF", self.window.styleSheet())

    def test_full_run_reports_real_progress_and_completion(self):
        from src.core.workers import MaintenanceWorker
        steps = [Step("recovery_health", "Preparation", "Recovery check", "inspecting runes", READ_ONLY, "recovery", kind="health"),
                 Step("a", "Phase", "Check A", "peering", READ_ONLY, "check", [Command("a", ["a"])], kind="check"),
                 Step("b", "Phase", "Repair B", "mending", "Non-Recoverable", "repair", [Command("b", ["b"])])]
        worker = MaintenanceWorker("C", plan=steps, engine_provider=engine, command_runner=lambda argv, cb: (0, "ok"))
        self.window.attach(worker, steps)
        self.assertEqual(self.window.stack.currentIndex(), 1)
        percents = []
        worker.progress_changed.connect(lambda c, t: percents.append(self.window.percent_label.text()))
        worker.run()  # synchronous: signals are delivered directly
        self.assertEqual(percents, ["0%", "33%", "67%", "100%"])
        self.assertEqual(self.window.stack.currentIndex(), 2)
        text = self.window.summary_text.toPlainText()
        self.assertIn("Completed with warnings", text)  # step b is unverified, so not a full success
        self.assertIn("Repair B: not verified", text)
        self.assertIn("THE WIZARD HAS FINISHED HIS WORK!", self.window.done_heading.text())
        self.assertIn("Maintenance started", self.window.log.toPlainText())

    def test_log_can_collapse_and_expand(self):
        self.window.show()
        self.window._toggle_log()
        self.assertFalse(self.window.log.isVisible())
        self.window._toggle_log()
        self.assertTrue(self.window.log.isVisible())
        self.window.close()

    def test_closing_while_running_hides_instead_of_stopping(self):
        self.window.running = True
        self.window.show()
        self.window.close()
        self.assertFalse(self.window.isVisible())
        self.assertTrue(self.window.running)
        self.main.log_signal.emit.assert_called()
        self.window.running = False


class LorePanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_entries_and_reduced_motion_navigation(self):
        from src.gui.maintenance_window import LORE, LorePanel
        self.assertEqual(len(LORE), 5)
        self.assertEqual(LORE[0][1], "A project built differently.")
        panel = LorePanel(reduced_motion=True)
        panel.navigate(1)
        self.assertEqual(panel.title.text(), "Technology should work for you.")
        panel.navigate(-2)
        self.assertEqual(panel.title.text(), "Building something that lasts.")
        panel.stop()

    def test_fade_sequence_title_and_body_change_together(self):
        from src.gui.maintenance_window import LorePanel
        panel = LorePanel()
        panel.navigate(1, automatic=True)
        self.assertEqual(panel.animation.endValue(), 0.0)
        self.assertEqual(panel.animation.duration(), 1000)
        panel.animation.stop()
        panel._animation_finished()           # fade-out finished: swap text, pause
        self.assertEqual(panel.title.text(), "Technology should work for you.")
        self.assertIn("empower", panel.body.text())
        self.assertTrue(panel.pause_timer.isActive())
        self.assertEqual(panel.pause_timer.interval(), 300)
        panel.pause_timer.stop()
        panel._fade_in()
        self.assertEqual(panel.animation.endValue(), 1.0)
        panel.animation.stop()
        panel._animation_finished()           # fade-in finished: reading time
        self.assertTrue(panel.rotate_timer.isActive())
        self.assertGreaterEqual(panel.rotate_timer.interval(), 8000)
        panel.stop()


class NetworkGuardianWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_scan_populates_and_unsupported_repairs_are_disabled(self):
        from src.gui.network_guardian import NetworkGuardianDialog
        centre = MagicMock()
        centre.scan.return_value = {
            "state": {"adapters": [{"name": "Wi-Fi", "status": "Up", "kind": "physical", "ipv4": [{"address": "169.254.1.2"}]}],
                      "errors": []},
            "tests": [{"name": "IPv4 connectivity", "passed": False, "detail": "x", "family": "ipv4"}],
            "problems": [{"id": "ipv4_apipa", "title": "APIPA", "severity": "Critical", "explanation": "e", "impact": "i",
                          "adapter": "Wi-Fi", "adapter_id": "id", "evidence": [], "repairs": ["renew_dhcp"]}],
            "repairs": [{"repair": "renew_dhcp", "title": "Renew DHCP lease", "problem": "APIPA", "adapter": "Wi-Fi",
                         "adapter_id": "id", "explanation": "e", "capability": "Non-Recoverable", "risk": "Medium",
                         "current": {}, "proposed": {}, "supported": False, "reason": "Not available"}]}
        main = FakeMain()
        dialog = NetworkGuardianDialog(main, centre_factory=lambda: centre)
        dialog.scan()
        self.assertIn("1 problem", dialog.status.text())
        self.assertEqual(dialog.tree.topLevelItemCount(), 4)
        repair_item = dialog.tree.topLevelItem(2).child(0)
        self.assertTrue(repair_item.isDisabled())
        self.assertEqual(dialog._checked_repairs(), [])
        centre.record_scan.assert_called_once()
        dialog.deleteLater()


if __name__ == "__main__":
    unittest.main()
