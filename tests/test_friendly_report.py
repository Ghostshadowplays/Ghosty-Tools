"""Plain-English maintenance and recovery wording."""

import unittest
from datetime import datetime

from src.core.friendly_report import (can_undo, change_state, friendly_summary, friendly_text, health_plain,
                                      undo_check_text, undo_result_text, when_text)
from src.core.maintenance import build_plan, plan_requires_admin


def row(step_id, status, detail="", title=None, recovery=None):
    return {"id": step_id, "title": title or step_id, "status": status, "detail": detail, "recovery": recovery}


class FriendlySummaryTests(unittest.TestCase):
    def test_success_reads_like_plain_english_and_totals_freed_space(self):
        summary = {"outcome": "Successfully completed", "restart_recommended": True, "results": [
            row("recovery_health", "Succeeded"),
            row("cleanup_temp", "Succeeded", "Clear temp: exit 0; Freed 1024.0 MB (2.0 MB remains in use or locked)"),
            row("cleanup_shader", "Succeeded", "Freed 512.0 MB (0.0 MB remains)"),
            row("sfc", "Succeeded"),
            row("tuning", "Succeeded", recovery={"status": "Completed"})]}
        view = friendly_summary(summary)
        self.assertEqual(view["tone"], "good")
        self.assertTrue(view["done"][0].startswith("Freed up 1.5 GB"))
        self.assertIn("Deleted temporary files", view["done"])
        self.assertTrue(any("Restart your PC" in step for step in view["next_steps"]))
        self.assertTrue(any("Undo a recent change" in step for step in view["next_steps"]))
        text = friendly_text(summary)
        self.assertNotIn("Succeeded", text)
        self.assertNotIn("exit 0", text)

    def test_failures_and_safety_skips_get_advice_not_jargon(self):
        summary = {"outcome": "Partially completed", "results": [
            row("recovery_health", "Warning"),
            row("services", "Failed", "Verify/restore: wuauserv: exit 1 · failed"),
            row("tuning", "Skipped", "Skipped: recovery protection is unavailable (Fault: x)"),
            row("windows_old", "Skipped", "Nothing to do on this system"),
            row("dism", "Unverified")]}
        view = friendly_summary(summary)
        self.assertEqual(view["tone"], "warning")
        self.assertTrue(any("wouldn't start" in line for line in view["problems"]))
        self.assertTrue(any("keep your PC safe" in line for line in view["notes"]))
        self.assertFalse(any("Old Windows copy" in line for line in view["notes"]))
        self.assertTrue(any("couldn't double-check" in line for line in view["done"]))
        self.assertNotIn("wuauserv", friendly_text(summary))


class AdminRequirementTests(unittest.TestCase):
    def test_windows_plan_requires_administrator(self):
        self.assertTrue(plan_requires_admin(build_plan("win32"), "win32"))

    def test_macos_plan_does_not(self):
        self.assertFalse(plan_requires_admin(build_plan("darwin"), "darwin"))


class RecoveryWordingTests(unittest.TestCase):
    def test_dates_and_states(self):
        now = datetime(2026, 12, 4, 12, 0).astimezone()
        self.assertTrue(when_text(datetime(2026, 12, 4, 9, 5).astimezone().isoformat(), now).startswith("Today at 09:05"))
        self.assertTrue(when_text(datetime(2026, 12, 3, 9, 5).astimezone().isoformat(), now).startswith("Yesterday"))
        self.assertEqual(change_state({"status": "Completed"}, "Fully Recoverable"), "Can be undone")
        self.assertEqual(change_state({"status": "Running"}), "Interrupted — needs checking")
        self.assertTrue(can_undo({"status": "Completed"}))
        self.assertFalse(can_undo({"status": "Recovered"}))
        self.assertFalse(can_undo({"status": "Cancelled"}))

    def test_undo_check_refuses_conflicts_and_asks_for_admin(self):
        ok, admin, text = undo_check_text({"operations": [{"capability": "Fully Recoverable", "permissions": True}]})
        self.assertTrue(ok)
        self.assertIn("exactly as they were", text)
        ok, admin, _ = undo_check_text({"operations": [{"permissions": False}]})
        self.assertFalse(ok)
        self.assertTrue(admin)
        ok, admin, text = undo_check_text({"operations": [{"permissions": True, "conflict": True}]})
        self.assertFalse(ok)
        self.assertIn("Advanced tools", text)
        ok, _, text = undo_check_text({"operations": [{"already_restored": True}]})
        self.assertFalse(ok)
        self.assertIn("already been undone", text)

    def test_results_and_health(self):
        self.assertTrue(undo_result_text("Recovered")[0])
        self.assertFalse(undo_result_text("Partial Recovery")[0])
        self.assertEqual(health_plain({"status": "Healthy"})[0], "good")
        self.assertEqual(health_plain({"status": "Fault", "block_all": True})[0], "problem")


if __name__ == "__main__":
    unittest.main()
