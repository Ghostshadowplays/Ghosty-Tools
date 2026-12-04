"""Maintenance and Network Guardian window (offscreen, no system changes)."""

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

    def test_mascot_artwork_tracks_the_local_holiday_window(self):
        from datetime import date
        from unittest.mock import patch

        mascot = self.window.mascot
        standard = "Neon_ghost_mascot.png"
        easter = "Neon_Easter_Ghost_Mascot.png"
        halloween = "Neon_Halloween_Ghost_Mascot.png"
        santa = "Neon_Santa_Ghost Mascot.png"
        cases = (
            (date(2026, 10, 24), standard), (date(2026, 10, 25), halloween),
            (date(2026, 10, 31), halloween), (date(2026, 11, 1), standard),
            (date(2026, 12, 25), santa), (date(2026, 12, 26), standard),
            (date(2027, 3, 25), standard), (date(2027, 3, 26), easter),
            (date(2027, 3, 29), easter), (date(2027, 3, 30), standard),
            (date(2028, 4, 14), easter), (date(2028, 4, 18), standard),
        )
        with patch("src.gui.dashboard.date", wraps=date) as local_date:
            for day, expected in cases:
                with self.subTest(day=day):
                    local_date.today.return_value = day
                    mascot._season_timer.timeout.emit()
                    self.assertEqual(mascot._artwork_name, expected)
                    self.assertFalse(mascot.pixmap().isNull())

    def test_regional_mascots_follow_country_and_date(self):
        from datetime import date
        from unittest.mock import patch

        mascot = self.window.mascot
        standard = "Neon_ghost_mascot.png"
        bonfire = "Neon_Bonfire_Ghost_Mascot.png"
        thanksgiving = "Neon_Thanksgiving_Ghost_Mascot.png"
        new_year = "Neon_New_Year_Ghost_Mascot.png"
        cases = (
            (date(2026, 11, 4), "GB", standard), (date(2026, 11, 5), "GB", bonfire),
            (date(2026, 11, 6), "GB", standard), (date(2026, 11, 5), "US", standard),
            (date(2026, 11, 25), "US", standard), (date(2026, 11, 26), "US", thanksgiving),
            (date(2026, 11, 29), "US", thanksgiving), (date(2026, 11, 30), "US", standard),
            (date(2026, 11, 26), "GB", standard), (date(2026, 11, 26), "", standard),
            (date(2027, 11, 25), "US", thanksgiving),
            (date(2026, 12, 30), "GB", standard), (date(2026, 12, 31), "GB", new_year),
            (date(2027, 1, 1), "", new_year), (date(2027, 1, 2), "US", standard),
        )
        with patch("src.gui.dashboard.date", wraps=date) as local_date, \
             patch("src.gui.dashboard._mascot_region") as local_region:
            for day, region, expected in cases:
                with self.subTest(day=day, region=region):
                    local_date.today.return_value = day
                    local_region.return_value = region
                    mascot._season_timer.timeout.emit()
                    self.assertEqual(mascot._artwork_name, expected)
                    self.assertFalse(mascot.pixmap().isNull())

    def test_plan_page_defaults_and_branding(self):
        options = self.window.selected_options()
        self.assertTrue(options["recovery_health"])
        self.assertTrue(options["tuning"])
        self.assertFalse(options["network_reset"])
        self.assertFalse(options["stale_uninstall"])
        self.assertEqual(self.window.stack.currentIndex(), 0)
        self.assertIn(self.window.colors["surface"], self.window.styleSheet())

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
        self.assertIn("Maintenance results", self.window.done_heading.text())
        self.assertIn("Maintenance started", self.window.log.toPlainText())

    def test_standard_user_is_asked_to_elevate_instead_of_starting(self):
        from unittest.mock import patch
        started = []
        self.window.start_requested.connect(started.append)
        with (patch("src.gui.maintenance_window.is_admin", return_value=False),
              patch("src.gui.maintenance_window.plan_requires_admin", return_value=True),
              patch.object(self.window, "_ask_to_elevate") as ask):
            self.window._start_clicked()
        ask.assert_called_once()
        self.assertEqual(started, [])
        with (patch("src.gui.maintenance_window.is_admin", return_value=True),
              patch("src.gui.maintenance_window.plan_requires_admin", return_value=True)):
            self.window._start_clicked()
        self.assertEqual(len(started), 1)

    def test_elevation_reopens_maintenance_and_survives_a_declined_prompt(self):
        from unittest.mock import patch
        from PyQt6.QtWidgets import QMessageBox
        with (patch("src.gui.maintenance_window.elevate_privileges", return_value=False) as elevate,
              patch.object(QMessageBox, "information") as information):
            self.window._elevate()
        elevate.assert_called_once_with(extra_args=["--open-maintenance"])
        information.assert_called_once()

    def test_results_are_plain_english_with_technical_details_on_request(self):
        summary = {"outcome": "Completed with warnings", "counts": {"Succeeded": 1, "Failed": 0}, "restart_recommended": True,
                   "results": [{"id": "cleanup_temp", "title": "Clear temporary files", "status": "Succeeded",
                                "detail": "Freed 2048.0 MB (1.0 MB remains)", "verified": True, "recovery": None},
                               {"id": "services", "title": "Verify and start core services", "status": "Warning",
                                "detail": "wuauserv: exit 1", "verified": False, "recovery": None}]}
        self.window.show()
        self.window.on_summary(summary)
        self.app.processEvents()
        body = self.window.friendly_body.text()
        self.assertIn("Freed up 2.0 GB", body)
        self.assertIn("Restart your PC", body)
        self.assertNotIn("wuauserv", body)
        self.assertTrue(self.window.friendly_scroll.isVisible())
        self.assertFalse(self.window.summary_text.isVisible())
        self.assertFalse(self.window.log.isVisible())
        self.window.details_button.click()
        self.assertTrue(self.window.summary_text.isVisible())
        self.assertTrue(self.window.log.isVisible())
        self.assertIn("wuauserv", self.window.summary_text.toPlainText())
        self.window.close()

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
        self.assertEqual("Running", self.window.header_status.text())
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
        self.assertEqual(self.window.current_label.text(), "Check A")
        self.window.on_progress(1, 2)
        self.assertEqual(self.window.counts_label.text(), "1 of 2 steps")
        self.assertFalse(self.window.mascot.pixmap().isNull())
        self.window.running = False

    def test_checklist_and_log_highlight_follow_the_running_step(self):
        steps = [Step("a", "Phase", "Check A", "peering", READ_ONLY, "check", [Command("a", ["a"])], kind="check")]
        self.window.attach(MagicMock(), steps)
        self.assertIn("Pending", self.window.step_items["a"][0].text())
        self.window.on_step_started({"id": "a", "title": "Check A", "phase": "Phase", "category": "check"})
        self.assertIn("Running", self.window.step_items["a"][0].text())
        selections = self.window.log.extraSelections()
        self.assertEqual(len(selections), 1)
        self.assertIn("Check A...", selections[0].cursor.selectedText())
        self.window.on_step_finished({"id": "a", "title": "Check A", "status": "Succeeded", "detail": "ok"})
        self.assertIn("Succeeded", self.window.step_items["a"][0].text())
        self.assertEqual(self.window.log.extraSelections(), [])
        self.assertIn("Check A: Succeeded", self.window.log.toPlainText())
        self.window.running = False

    def test_frameless_full_screen_window_with_working_controls(self):
        from PyQt6.QtCore import Qt as QtNS
        self.assertTrue(self.window.windowFlags() & QtNS.WindowType.FramelessWindowHint)
        self.assertTrue(self.window.windowState() & QtNS.WindowState.WindowFullScreen)
        pixmap = self.window.mascot.pixmap()
        self.assertEqual(max(pixmap.width(), pixmap.height()), 96)
        self.window.show()
        self.window.fullscreen_button.click()
        self.assertFalse(self.window.isFullScreen())
        self.window.fullscreen_button.click()
        self.assertTrue(self.window.isFullScreen())
        self.window.close_button.click()
        self.assertFalse(self.window.isVisible())

    def test_progress_shows_wrapping_steps_alongside_activity(self):
        title = "A long maintenance operation title that needs to wrap at smaller window sizes"
        steps = [Step("a", "Phase", title, "", READ_ONLY, "check")]
        self.window.attach(MagicMock(), steps)
        self.window.show()
        self.app.processEvents()
        label, _ = self.window.step_items["a"]
        self.assertIn(title, label.text())
        self.assertTrue(label.wordWrap())
        self.assertTrue(self.window.steps_tree.isVisible())
        self.assertTrue(self.window.log.isVisible())
        self.assertTrue(self.window.stop_button.isVisible())
        self.window.running = False
        self.window.close()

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
