"""Recovery Engine Health Monitor, snapshot inventory and Security Operation Journal."""

from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest

from src.core.recovery.engine import SecurityRecoveryEngine
from src.core.recovery.health import functional_self_test
from src.core.recovery.journal import OperationJournal, redact
from src.core.recovery.models import (Capability, Handler, IntegrityError, Operation, RecoveryError, Risk,
                                      capability_guidance)
from src.core.recovery.store import RecoveryStore


class MemoryHandler(Handler):
    requires_admin = False

    def __init__(self, risk=Risk.MEDIUM):
        self.values = {"a": 1, "b": 2}
        self.risk = risk

    def validate(self, target, desired):
        if set(target) != {"name"} or target["name"] not in self.values:
            raise RecoveryError("bad target")

    def capture(self, target):
        return {"value": self.values[target["name"]]}

    def apply(self, target, desired):
        self.values[target["name"]] = desired["value"]

    def restore(self, target, original):
        self.values[target["name"]] = original["value"]


class RecoveryHealthTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "Recovery"
        self.store = RecoveryStore(self.root, key=b"h" * 32, identity="fixture", secure=False,
                                   minimum_free_bytes=1024)
        self.handler = MemoryHandler()
        self.engine = SecurityRecoveryEngine(self.store, {"memory.v1": self.handler}, is_admin=lambda: True,
                                             approve=lambda preview: True, boot_id=lambda: 1)

    def run_change(self, name="a", value=5):
        return self.engine.run("Change " + name, [Operation("memory.v1", {"name": name}, {"value": value}, "Change")])

    def test_self_test_exercises_snapshot_and_restore(self):
        outcome = functional_self_test()
        self.assertTrue(outcome["passed"], outcome)
        self.assertEqual(len(outcome["steps"]), 4)

    def test_healthy_report_lists_every_component(self):
        self.run_change()
        report = self.engine.health_report()
        ids = {check["id"] for check in report["checks"]}
        self.assertTrue({"storage", "integrity", "disk", "database", "journal", "activity", "snapshots",
                         "handlers", "safe_mode", "unresolved", "self_test"} <= ids)
        self.assertEqual(report["status"], "Healthy", report)
        self.assertFalse(report["block_all"])

    def test_corrupted_snapshot_is_detected_and_blocks_restoration(self):
        result = self.run_change()
        snapshot = self.engine.details(result.transaction_id)["transaction"]["snapshot"]
        (self.store.snapshots / snapshot).write_text("{damaged", encoding="utf-8")
        inventory = self.engine.snapshot_inventory()
        row = next(row for row in inventory if row["snapshot"] == snapshot)
        self.assertEqual(row["status"], "Corrupted")
        self.assertFalse(row["restorable"])
        report = self.engine.health_report(self_test=False)
        self.assertEqual(report["status"], "Fault")
        self.assertTrue(report["block_all"])
        with self.assertRaises(Exception):
            self.engine.rollback(result.transaction_id, confirmed=True)
        self.assertEqual(self.handler.values["a"], 5)

    def test_missing_snapshot_is_reported(self):
        result = self.run_change()
        snapshot = self.engine.details(result.transaction_id)["transaction"]["snapshot"]
        (self.store.snapshots / snapshot).unlink()
        row = next(row for row in self.engine.snapshot_inventory() if row["snapshot"] == snapshot)
        self.assertEqual(row["status"], "Missing")
        self.assertFalse(row["restorable"])

    def test_unregistered_handler_marks_snapshot_incomplete(self):
        self.run_change()
        other = SecurityRecoveryEngine(self.store, {"other.v1": MemoryHandler()}, is_admin=lambda: True)
        rows = other.snapshot_inventory()
        self.assertEqual(rows[0]["status"], "Incomplete")
        self.assertFalse(rows[0]["restorable"])

    def test_valid_completed_snapshot_is_restorable(self):
        self.run_change()
        rows = self.engine.snapshot_inventory()
        self.assertEqual(rows[0]["status"], "Valid")
        self.assertTrue(rows[0]["restorable"])
        self.assertEqual(rows[0]["capabilities"], [Capability.FULL.value])
        self.assertEqual(rows[0]["operation"], "Change a")

    def test_high_risk_blocked_after_failed_non_critical_component(self):
        risky = SecurityRecoveryEngine(self.store, {"memory.v1": MemoryHandler(Risk.HIGH)}, is_admin=lambda: True,
                                       approve=lambda preview: True, boot_id=lambda: 1)
        risky.last_detailed_health = {"block_high_risk": True,
                                      "checks": [{"name": "Available disk space", "status": "Failed"}]}
        with self.assertRaisesRegex(RecoveryError, "High-risk modifications are blocked"):
            risky.prepare("Risky", [Operation("memory.v1", {"name": "a"}, {"value": 3})])
        risky.last_detailed_health = None
        self.assertEqual(risky.prepare("Risky", [Operation("memory.v1", {"name": "a"}, {"value": 3})])["risk"], "High")


class OperationJournalTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.store = RecoveryStore(Path(temporary.name) / "Recovery", key=b"j" * 32, identity="fixture",
                                   secure=False, minimum_free_bytes=1024)
        self.journal = OperationJournal(self.store)

    def test_entries_are_redacted_before_storage(self):
        self.journal.record("vault", "Export vault", result="Succeeded",
                            details={"password": "hunter2", "recovery_key": "x", "nested": {"api_key": "y"},
                                     "note": "key GT1-AAAA-BBBB-CCCC-DDDD-EEEE-FFFF-GGGG-HHHH-IIII-JJJJ-KKKK-LLLL-MMMM"})
        with closing(sqlite3.connect(self.store.database)) as connection:
            raw = connection.execute("SELECT payload FROM activity").fetchone()[0]
        self.assertNotIn("hunter2", raw)
        self.assertNotIn("GT1-AAAA", raw)
        entry = self.journal.entries()[0]
        self.assertEqual(entry["details"]["password"], "[redacted]")
        self.assertEqual(entry["details"]["nested"]["api_key"], "[redacted]")

    def test_redaction_keeps_ordinary_fields(self):
        value = redact({"passes": 1, "bypass": "x", "interface": "Wi-Fi", "token_count": 3})
        self.assertEqual(value["passes"], 1)
        self.assertEqual(value["interface"], "Wi-Fi")
        self.assertEqual(value["token_count"], "[redacted]")

    def test_tampering_is_detected(self):
        self.journal.record("network", "Flush DNS", result="Succeeded")
        self.journal.record("network", "Renew DHCP", result="Failed", errors=["timeout"])
        with closing(sqlite3.connect(self.store.database)) as connection, connection:
            connection.execute("UPDATE activity SET payload=replace(payload, 'Failed', 'Succeeded') WHERE sequence=2")
        with self.assertRaises(IntegrityError):
            self.journal.entries()

    def test_deleted_entry_is_detected(self):
        self.journal.record("network", "One", result="Succeeded")
        self.journal.record("network", "Two", result="Succeeded")
        with closing(sqlite3.connect(self.store.database)) as connection, connection:
            connection.execute("DELETE FROM activity WHERE sequence=2")
        with self.assertRaises(IntegrityError):
            self.journal.entries()

    def test_invalid_category_rejected(self):
        with self.assertRaises(RecoveryError):
            self.journal.record("unknown", "x")

    def test_unified_history_projects_transactions(self):
        handler = MemoryHandler()
        engine = SecurityRecoveryEngine(self.store, {"memory.v1": handler}, is_admin=lambda: True,
                                        approve=lambda preview: True, boot_id=lambda: 1)
        result = engine.run("Change a", [Operation("memory.v1", {"name": "a"}, {"value": 7}, "Change a")])
        engine.rollback(result.transaction_id, confirmed=True)
        engine.record_activity("maintenance", "Maintenance session", result="Completed with Warnings")
        history = engine.operation_history()
        self.assertEqual(history["problems"], [])
        transaction = next(row for row in history["entries"] if row["source"] == "transaction")
        self.assertEqual(transaction["previous_state"][0]["state"], {"value": 1})
        self.assertEqual(transaction["requested_changes"][0]["desired"], {"value": 7})
        self.assertEqual(transaction["verification"], "Verified")
        self.assertTrue(transaction["rollback"][0]["verified"])
        self.assertTrue(transaction["snapshot"])
        self.assertTrue(any(row["source"] == "activity" for row in history["entries"]))


class CapabilityGuidanceTests(unittest.TestCase):
    def test_every_capability_explains_limits(self):
        for capability in Capability:
            guidance = capability_guidance(capability)
            self.assertEqual(guidance["classification"], capability.value)
            self.assertTrue(guidance["summary"] and guidance["restores"] and guidance["limitations"])

    def test_unknown_capability_is_never_presented_as_recoverable(self):
        guidance = capability_guidance("Something new")
        self.assertEqual(guidance["classification"], "Unknown")
        self.assertIn("cannot be undone", guidance["summary"])


if __name__ == "__main__":
    unittest.main()
