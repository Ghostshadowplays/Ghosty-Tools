"""Full System Maintenance plan and runner (simulated commands, no system changes)."""

import os
import tempfile
import unittest
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from src.core.maintenance import (Command, FULL, MaintenanceRunner, NONE, READ_ONLY, Step, build_plan, linux_plan,
                                  select_steps, windows_plan)


def healthy_engine(status="Healthy", block=False):
    engine = MagicMock()
    engine.health_report.return_value = {"status": status, "summary": "s", "checks": [], "block_all": block,
                                         "block_high_risk": block}
    return engine


def fake_runner(outputs):
    """outputs: label -> (code, text)."""
    def run(argv, on_line):
        key = " ".join(argv)
        code, text = outputs.get(key, (0, ""))
        for line in text.splitlines():
            on_line(line)
        return code, text
    return run


def health_step():
    return Step("recovery_health", "Preparation", "Recovery check", "msg", READ_ONLY, "recovery", kind="health")


class PlanTests(unittest.TestCase):
    def test_windows_plan_covers_existing_phases_and_classifies_every_step(self):
        steps = windows_plan("C")
        phases = {step.phase for step in steps}
        for phase in ("System Repair", "Deep Cleanup", "Registry & Task Repair", "Service Health", "Network Maintenance",
                      "Disk & Storage", "Performance Tuning", "Final Verification"):
            self.assertIn(phase, phases)
        for step in steps:
            self.assertIn(step.capability, {"Fully Recoverable", "Partially Recoverable", "Manual Recovery Required",
                                            "Non-Recoverable", READ_ONLY})
            self.assertTrue(step.message)
        self.assertEqual(steps[0].id, "recovery_health")

    def test_irreversible_broad_operations_are_opt_in(self):
        steps = {step.id: step for step in windows_plan("C")}
        for step_id in ("network_reset", "stale_uninstall", "broken_tasks", "hibernation", "dism_cleanup"):
            self.assertTrue(steps[step_id].optional, step_id)
            self.assertTrue(steps[step_id].limitation, step_id)
        selected = {step.id for step in select_steps(windows_plan("C"))}
        self.assertNotIn("network_reset", selected)
        self.assertNotIn("stale_uninstall", selected)
        self.assertIn("tuning", selected)
        self.assertIn("network_reset", {s.id for s in select_steps(windows_plan("C"), {"network_reset": True})})
        self.assertIn("recovery_health", {s.id for s in select_steps(windows_plan("C"), {"recovery_health": False})})

    def test_configuration_changes_use_recovery_engine(self):
        tuning = next(step for step in windows_plan("C") if step.id == "tuning")
        self.assertEqual(tuning.kind, "engine")
        self.assertTrue(tuning.requires_recovery)
        handlers = {operation.handler for operation in tuning.operations()}
        self.assertEqual(handlers, {"registry.value.v1", "power.active.v1"})

    def test_drive_letter_is_sanitised(self):
        titles = " ".join(step.title for step in windows_plan("C; rm"))
        self.assertIn("C:", titles)

    def test_linux_plan_without_package_manager_does_nothing(self):
        steps = build_plan("linux")
        self.assertEqual(steps[0].id, "recovery_health")
        self.assertTrue(linux_plan())


class RunnerTests(unittest.TestCase):
    def run_plan(self, steps, outputs=None, engine=None, cancelled=lambda: False):
        events = []
        runner = MaintenanceRunner(steps, lambda event, payload: events.append((event, payload)),
                                   engine_provider=lambda: engine or healthy_engine(),
                                   command_runner=fake_runner(outputs or {}), cancelled=cancelled)
        return runner.run(), events

    def test_progress_counts_completed_steps_only(self):
        steps = [health_step(), Step("a", "P", "A", "m", READ_ONLY, "check", [Command("a", ["a"])], kind="check"),
                 Step("b", "P", "B", "m", READ_ONLY, "check", [Command("b", ["b"])], kind="check")]
        summary, events = self.run_plan(steps)
        progress = [payload for event, payload in events if event == "progress"]
        self.assertEqual([p["completed"] for p in progress], [0, 1, 2, 3])
        self.assertTrue(all(p["total"] == 3 for p in progress))
        self.assertEqual(summary["outcome"], "Successfully completed")

    def test_exit_code_zero_alone_is_not_success(self):
        step = Step("x", "P", "Repair", "m", NONE, "repair", [Command("tool", ["tool"])])
        summary, _ = self.run_plan([health_step(), step])
        result = summary["results"][1]
        self.assertEqual(result["status"], "Unverified")
        self.assertIsNone(result["verified"])
        self.assertEqual(summary["outcome"], "Completed with warnings")

    def test_success_pattern_verifies_and_failure_pattern_fails(self):
        ok = Step("ok", "P", "SFC", "m", NONE, "repair", [Command("sfc", ["sfc"], "did not find any integrity violations", "unable to fix")])
        bad = Step("bad", "P", "SFC2", "m", NONE, "repair", [Command("sfc2", ["sfc2"], "did not find", "unable to fix")])
        summary, _ = self.run_plan([health_step(), ok, bad], {
            "sfc": (0, "Windows Resource Protection did not find any integrity violations."),
            "sfc2": (0, "found corrupt files but was unable to fix some of them")})
        statuses = {r["id"]: r["status"] for r in summary["results"]}
        self.assertEqual(statuses["ok"], "Succeeded")
        self.assertEqual(statuses["bad"], "Failed")
        self.assertEqual(summary["outcome"], "Partially completed")

    def test_nonzero_exit_fails(self):
        step = Step("x", "P", "X", "m", NONE, "repair", [Command("x", ["x"], exit_code_verifies=True)])
        summary, _ = self.run_plan([health_step(), step], {"x": (5, "")})
        self.assertEqual(summary["results"][1]["status"], "Failed")
        self.assertEqual(summary["outcome"], "Partially completed")

    def test_cleanup_is_verified_by_measurement(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "junk.bin")
            with open(path, "wb") as stream:
                stream.write(b"x" * 4096)

            def delete(argv, on_line):
                os.remove(path)
                return 0, ""
            step = Step("clean", "P", "Clean", "m", NONE, "cleanup", [Command("clean", ["clean"])], measure_paths=[directory])
            events = []
            runner = MaintenanceRunner([step], lambda e, p: events.append((e, p)), engine_provider=healthy_engine,
                                       command_runner=delete)
            summary = runner.run()
        result = summary["results"][0]
        self.assertEqual(result["status"], "Succeeded")
        self.assertIn("Freed 0.0 MB", result["detail"])

    def test_recovery_unavailable_skips_protected_steps(self):
        engine = healthy_engine("Fault", block=True)
        step = Step("tuning", "P", "Tune", "m", FULL, "performance", kind="engine", requires_recovery=True,
                    operations=lambda: [])
        summary, _ = self.run_plan([health_step(), step], engine=engine)
        self.assertEqual(summary["results"][1]["status"], "Skipped")
        self.assertIn("recovery protection is unavailable", summary["results"][1]["detail"])
        engine.run.assert_not_called()
        self.assertNotEqual(summary["outcome"], "Successfully completed")

    def test_engine_rollback_reported_as_failure_with_recovery_action(self):
        engine = healthy_engine()
        engine.run.return_value = MagicMock(status="Recovered", transaction_id="GT-1", message="Rollback Successful")
        engine.details.return_value = {"transaction": {"snapshot": "recovery_1.json"}}
        step = Step("tuning", "P", "Tune", "m", FULL, "performance", kind="engine", requires_recovery=True,
                    operations=lambda: ["op"])
        summary, events = self.run_plan([health_step(), step], engine=engine)
        self.assertEqual(summary["results"][1]["status"], "Failed")
        self.assertEqual(summary["recovery_actions"][0]["recovery"]["snapshot"], "recovery_1.json")
        self.assertTrue(any(e == "activity" and "Rollback" in p["message"] for e, p in events))
        self.assertEqual(summary["outcome"], "Partially completed")

    def test_cancel_skips_remaining_steps_without_interrupting_current(self):
        state = {"cancel": False}

        def run(argv, on_line):
            state["cancel"] = True
            return 0, "done"
        steps = [Step("a", "P", "A", "m", READ_ONLY, "check", [Command("a", ["a"])], kind="check"),
                 Step("b", "P", "B", "m", READ_ONLY, "check", [Command("b", ["b"])], kind="check")]
        runner = MaintenanceRunner(steps, lambda *_: None, engine_provider=healthy_engine, command_runner=run,
                                   cancelled=lambda: state["cancel"])
        summary = runner.run()
        self.assertEqual([r["status"] for r in summary["results"]], ["Succeeded", "Skipped"])

    def test_session_is_journalled(self):
        engine = healthy_engine()
        self.run_plan([health_step()], engine=engine)
        engine.record_activity.assert_called_once()
        self.assertEqual(engine.record_activity.call_args.args[:2], ("maintenance", "Full System Maintenance"))

    def test_exceptions_are_contained(self):
        step = Step("boom", "P", "Boom", "m", READ_ONLY, "check", kind="python",
                    function=lambda: (_ for _ in ()).throw(RuntimeError("kaboom")))
        summary, _ = self.run_plan([step])
        self.assertEqual(summary["results"][0]["status"], "Failed")
        self.assertEqual(summary["outcome"], "Failed")


class WorkerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_worker_keeps_legacy_signals(self):
        from src.core.workers import MaintenanceWorker
        step = Step("a", "Phase A", "A", "m", READ_ONLY, "check", [Command("a", ["a"])], kind="check")
        worker = MaintenanceWorker("C", False, plan=[step], engine_provider=healthy_engine,
                                   command_runner=fake_runner({}))
        finished, phases, summaries = [], [], []
        worker.finished.connect(finished.append)
        worker.phase_changed.connect(phases.append)
        worker.summary_ready.connect(summaries.append)
        worker.run()  # synchronous for the test
        self.assertIn("Successfully completed", finished[0])
        self.assertEqual(phases, ["Phase A"])
        self.assertEqual(summaries[0]["outcome"], "Successfully completed")


if __name__ == "__main__":
    unittest.main()
