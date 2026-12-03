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

    def test_do_not_interrupt_warning_follows_state(self):
        from src.gui.maintenance_window import WARNING_BEFORE, WARNING_DONE_RESTART, WARNING_RUNNING
        self.assertEqual(self.window.warning_label.text(), WARNING_BEFORE)
        self.assertEqual(self.window.warning_banner.property("state"), "ready")
        steps = [Step("recovery_health", "Preparation", "Recovery check", "runes", READ_ONLY, "recovery", kind="health")]
        from src.core.workers import MaintenanceWorker
        worker = MaintenanceWorker("C", plan=steps, engine_provider=engine, command_runner=lambda argv, cb: (0, "ok"))
        self.window.attach(worker, steps)
        self.assertEqual(self.window.warning_banner.property("state"), "running")
        self.assertIn("Do not turn off", self.window.warning_label.text())
        self.assertEqual(self.window.warning_label.text(), WARNING_RUNNING)
        self.assertIn("is at work", self.window.hero_title.text())
        self.window.on_summary({"outcome": "Successfully completed", "counts": {}, "results": [],
                                "restart_recommended": True})
        self.assertEqual(self.window.warning_banner.property("state"), "done")
        self.assertEqual(self.window.warning_label.text(), WARNING_DONE_RESTART)

    def test_escape_is_ignored_while_running(self):
        from PyQt6.QtCore import QEvent
        from PyQt6.QtGui import QKeyEvent
        from PyQt6.QtCore import Qt as QtNS
        self.window.show()
        self.window.running = True
        self.window.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, QtNS.Key.Key_Escape, QtNS.KeyboardModifier.NoModifier))
        self.assertTrue(self.window.isVisible())
        self.window.running = False
        self.window.close()

    def test_count_grid_and_mascot(self):
        steps = [Step("a", "Phase", "Check A", "peering", READ_ONLY, "check", [Command("a", ["a"])], kind="check"),
                 Step("b", "Phase", "Check B", "peering", READ_ONLY, "check", [Command("b", ["b"])], kind="check")]
        worker = MagicMock()
        self.window.attach(worker, steps)
        self.window.on_step_started({"id": "a", "title": "Check A", "phase": "Phase", "category": "check"})
        self.assertEqual(self.window.count_values["current"].text(), "Check A")
        self.window.on_progress(1, 2)
        self.assertEqual(self.window.count_values["done"].text(), "1 / 2")
        self.assertEqual(self.window.count_values["pending"].text(), "0")
        self.assertFalse(self.window.mascot.pixmap().isNull())
        self.window.running = False

    def test_spinner_and_log_highlight_follow_the_running_step(self):
        steps = [Step("a", "Phase", "Check A", "peering", READ_ONLY, "check", [Command("a", ["a"])], kind="check")]
        self.window.attach(MagicMock(), steps)
        self.assertFalse(self.window.spinner.is_spinning())
        self.window.on_step_started({"id": "a", "title": "Check A", "phase": "Phase", "category": "check"})
        self.assertTrue(self.window.spinner.is_spinning())
        selections = self.window.log.extraSelections()
        self.assertEqual(len(selections), 1)
        self.assertIn("Check A...", selections[0].cursor.selectedText())
        self.window.on_step_finished({"id": "a", "title": "Check A", "status": "Succeeded", "detail": "ok"})
        self.assertFalse(self.window.spinner.is_spinning())
        self.assertEqual(self.window.log.extraSelections(), [])
        self.assertIn("Check A: Succeeded", self.window.log.toPlainText())
        self.window.running = False

    def test_frameless_full_screen_window_with_working_controls(self):
        from PyQt6.QtCore import Qt as QtNS
        from PyQt6.QtWidgets import QLabel
        self.assertTrue(self.window.windowFlags() & QtNS.WindowType.FramelessWindowHint)
        self.assertTrue(self.window.windowState() & QtNS.WindowState.WindowFullScreen)
        # The mascot artwork appears exactly once (the large one on the left).
        big = [label for label in self.window.findChildren(QLabel)
               if label.pixmap() is not None and not label.pixmap().isNull() and label.pixmap().height() > 150]
        self.assertEqual(big, [self.window.mascot])
        self.window.show()
        self.window.fullscreen_button.click()
        self.assertFalse(self.window.isFullScreen())
        self.window.fullscreen_button.click()
        self.assertTrue(self.window.isFullScreen())
        self.window.close_button.click()
        self.assertFalse(self.window.isVisible())

    def test_neon_wave_backdrop_is_cached_per_size(self):
        from src.gui.maintenance_window import paint_neon_waves
        pixmap = paint_neon_waves(320, 200)
        self.assertEqual((pixmap.width(), pixmap.height()), (320, 200))
        from PyQt6.QtCore import Qt as QtNS
        self.window.setWindowState(QtNS.WindowState.WindowNoState)
        self.window.resize(1000, 700)
        self.window.show()
        self.app.processEvents()
        self.window.grab()
        self.assertEqual(self.window._backdrop_size, (self.window.width(), self.window.height()))
        self.window.close()

    def test_layout_scales_with_the_reference_proportions(self):
        from PyQt6.QtCore import Qt as QtNS
        self.window.setWindowState(QtNS.WindowState.WindowNoState)
        self.window.show()
        self.window.resize(1361, 771)
        self.app.processEvents()
        self.assertEqual(self.window._header_frame.height(), 82)
        self.assertEqual(self.window.lore.height(), 192)
        self.window.resize(1361 * 2, 771 * 2)
        self.app.processEvents()
        self.assertEqual(self.window._header_frame.height(), 164)
        self.assertEqual(self.window.lore.height(), 384)
        self.window.close()

    def test_steps_view_swaps_with_the_log(self):
        self.window.show()
        self.window.steps_toggle.setChecked(True)
        self.assertTrue(self.window.steps_tree.isVisible())
        self.assertFalse(self.window.log.isVisible())
        self.window.steps_toggle.setChecked(False)
        self.assertFalse(self.window.steps_tree.isVisible())
        self.assertTrue(self.window.log.isVisible())
        self.window.close()

    def test_lore_tag_shows_story_heading(self):
        self.assertEqual(self.window.lore.tag.text(), "THE STORY BEHIND GHOSTYWARE")

    def test_keep_awake_is_a_no_op_off_windows(self):
        import sys
        if sys.platform == "win32":
            self.skipTest("Calls SetThreadExecutionState on Windows")
        self.window._keep_awake(True)
        self.assertFalse(self.window._awake_requested)
        self.window._keep_awake(False)
        self.assertFalse(self.window._awake_requested)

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
