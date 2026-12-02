"""Recovery Engine Health Monitor.

Component checks that explain *why* recovery protection is healthy, degraded
or unavailable.  The checks only read the protected recovery store, except the
functional self-test, which runs the real engine code paths against an
isolated temporary store and an in-memory handler.  The self-test never touches
system configuration.
"""

from __future__ import annotations

from copy import deepcopy
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import tempfile
import uuid

from .models import Capability, Handler, Operation, RecoveryError, Risk, unresolved
from .store import RecoveryStore, timestamp

OK, WARNING, FAILED = "Healthy", "Warning", "Failed"
# A failure in any of these makes recovery protection unavailable.
CRITICAL = {"storage", "journal", "database", "snapshots", "self_test", "integrity"}
CORE_HANDLERS = ("registry.value.v1", "service.config.v1", "network.dns.v1", "file.remove.v1")
DISK_WARNING_FACTOR = 4


def _check(identifier: str, name: str, status: str, detail: str, **extra) -> dict:
    return {"id": identifier, "name": name, "status": status, "detail": detail,
            "critical": identifier in CRITICAL, **extra}


class _SelfTestHandler(Handler):
    """In-memory handler used to prove snapshot creation and restoration work."""
    requires_admin = False
    risk = Risk.LOW
    capability = Capability.FULL

    def __init__(self):
        self.value = {"value": "original"}

    def validate(self, target, desired):
        if target != {"name": "self-test"} or set(desired) != {"value"}:
            raise RecoveryError("Invalid self-test request")

    def capture(self, target):
        return dict(self.value)

    def apply(self, target, desired):
        self.value = dict(desired)

    def restore(self, target, original):
        self.value = dict(original)


def functional_self_test(work_root: Path | None = None) -> dict:
    """Prepare → execute → verify → roll back → verify, using an isolated store."""
    from .engine import SecurityRecoveryEngine
    parent = Path(work_root) if work_root else None
    with tempfile.TemporaryDirectory(prefix="ghosty-recovery-selftest-", dir=parent) as directory:
        store = RecoveryStore(Path(directory) / "store", key=secrets.token_bytes(32), identity="self-test",
                              secure=False, minimum_free_bytes=1024 * 1024)
        handler = _SelfTestHandler()
        engine = SecurityRecoveryEngine(store, {"selftest.v1": handler}, app_version="self-test",
                                        is_admin=lambda: False, approve=lambda _preview: True, boot_id=lambda: 1)
        steps = []
        result = engine.run("Recovery self-test", [Operation("selftest.v1", {"name": "self-test"},
                                                             {"value": "changed"}, "Self-test change")])
        steps.append(("Snapshot creation and execution", result.status == "Completed" and handler.value == {"value": "changed"}))
        details = engine.details(result.transaction_id)
        steps.append(("Snapshot validation", details["snapshot"]["operations"][0]["original"] == {"value": "original"}))
        rollback = engine.rollback(result.transaction_id, confirmed=True)
        steps.append(("Restoration and verification", rollback.status == "Recovered" and handler.value == {"value": "original"}))
        steps.append(("Journal integrity after restoration", engine.transactions()[0]["status"] == "Recovered"))
    failed = [name for name, passed in steps if not passed]
    return {"passed": not failed, "steps": [{"step": name, "passed": passed} for name, passed in steps],
            "failed": failed}


def snapshot_inventory(engine) -> list[dict]:
    """Every snapshot on disk and every snapshot the journal references, with integrity status."""
    store = engine.store
    referenced = {}
    try:
        for record in store.records().values():
            referenced.setdefault(record.get("snapshot", ""), []).append(record)
    except Exception as error:
        return [{"snapshot": "", "status": "Journal unavailable", "error": str(error), "restorable": False}]
    names = set(referenced) - {""}
    try:
        names.update(path.name for path in store.snapshots.iterdir() if path.name.startswith("recovery_"))
    except OSError as error:
        return [{"snapshot": "", "status": "Storage unavailable", "error": str(error), "restorable": False}]
    rows = []
    for name in sorted(names, reverse=True):
        records = referenced.get(name, [])
        record = records[-1] if records else None
        row = {"snapshot": name, "transaction_id": record["transaction_id"] if record else "",
               "operation": record.get("label", "") if record else "", "created": record.get("created", "") if record else "",
               "transaction_status": record.get("status", "") if record else "", "deleted": bool(record and record.get("deleted")),
               "error": "", "capabilities": [], "operations": 0}
        if not (store.snapshots / name).exists():
            row.update(status="Missing", error="Snapshot file is missing; restoration is blocked", restorable=False)
        else:
            try:
                snapshot = store.load_snapshot(name)
                row["created"] = row["created"] or snapshot["created"]
                row["operations"] = len(snapshot["operations"])
                row["capabilities"] = list(dict.fromkeys(op["capability"] for op in snapshot["operations"]))
                missing = [op["handler"] for op in snapshot["operations"] if op["handler"] not in engine.handlers]
                incomplete = [op.get("description") or op["handler"] for op in snapshot["operations"]
                              if "original" not in op or "desired" not in op]
                if record is None:
                    row.update(status="Orphaned", error="No journal record references this snapshot", restorable=False)
                elif missing:
                    row.update(status="Incomplete", error="Recovery handler unavailable: " + ", ".join(sorted(set(missing))),
                               restorable=False)
                elif incomplete:
                    row.update(status="Incomplete", error="Missing captured state: " + ", ".join(incomplete), restorable=False)
                else:
                    row["status"] = "Valid"
                    row["restorable"] = (not row["deleted"] and record["status"] not in {"Prepared", "Cancelled", "Recovered"}
                                         and Capability.FULL.value in row["capabilities"])
            except Exception as error:
                row.update(status="Corrupted", error=str(error), restorable=False)
        rows.append(row)
    return rows


def health_report(engine, *, self_test=True) -> dict:
    """Detailed component health.  Does not hold the store lock for the self-test."""
    store = engine.store
    checks = []

    # Storage accessibility
    try:
        if not store.root.is_dir():
            raise RecoveryError("Recovery storage folder does not exist")
        probe = store.root / f".probe-{uuid.uuid4().hex}.tmp"
        with probe.open("xb") as stream:
            stream.write(b"probe")
        probe.unlink()
        checks.append(_check("storage", "Recovery storage accessibility", OK, f"Readable and writable: {store.root}"))
    except Exception as error:
        checks.append(_check("storage", "Recovery storage accessibility", FAILED, str(error)))

    # Storage permissions / integrity key
    try:
        store.verify_security()
        checks.append(_check("integrity", "Integrity key and storage permissions", OK, "Integrity key and permissions validated"))
    except Exception as error:
        checks.append(_check("integrity", "Integrity key and storage permissions", FAILED, str(error)))

    # Disk space
    try:
        free = shutil.disk_usage(store.root).free
        needed = store.minimum_free_bytes
        status = FAILED if free < needed else WARNING if free < needed * DISK_WARNING_FACTOR else OK
        checks.append(_check("disk", "Available disk space", status,
                             f"{free / 1048576:.0f} MB free; {needed / 1048576:.0f} MB required for durable records",
                             free_bytes=free, required_bytes=needed))
    except Exception as error:
        checks.append(_check("disk", "Available disk space", FAILED, str(error)))

    # Database availability
    try:
        with store.connection() as connection:
            result = connection.execute("PRAGMA quick_check").fetchone()[0]
        if result != "ok":
            raise RecoveryError(f"SQLite quick_check reported: {result}")
        checks.append(_check("database", "Recovery database availability", OK, "Database opened and passed quick_check"))
    except (sqlite3.Error, Exception) as error:
        checks.append(_check("database", "Recovery database availability", FAILED, str(error)))

    # Journal integrity
    records = {}
    try:
        with store.locked():
            records = store.records()
        checks.append(_check("journal", "Recovery journal integrity", OK,
                             f"{len(records)} transaction(s); signature chain and durable head verified"))
    except Exception as error:
        checks.append(_check("journal", "Recovery journal integrity", FAILED, str(error)))

    try:
        from .journal import OperationJournal
        verified = OperationJournal(store).verify()
        checks.append(_check("activity", "Security Operation Journal integrity",
                             OK if verified["ok"] else FAILED,
                             f"{verified['entries']} entr(y/ies) verified" if verified["ok"] else verified["error"]))
    except Exception as error:
        checks.append(_check("activity", "Security Operation Journal integrity", FAILED, str(error)))

    # Snapshot integrity
    try:
        inventory = snapshot_inventory(engine)
        bad = [row for row in inventory if row["status"] in {"Corrupted", "Missing", "Journal unavailable", "Storage unavailable"}
               and not row.get("deleted")]
        orphaned = [row for row in inventory if row["status"] in {"Orphaned", "Incomplete"}]
        if bad:
            checks.append(_check("snapshots", "Snapshot integrity", FAILED,
                                 f"{len(bad)} snapshot(s) corrupted or missing: " + "; ".join(
                                     f"{row['snapshot'] or 'storage'}: {row['error']}" for row in bad[:5]),
                                 inventory=len(inventory)))
        else:
            checks.append(_check("snapshots", "Snapshot integrity", WARNING if orphaned else OK,
                                 f"{len(inventory)} snapshot(s) checked" +
                                 (f"; {len(orphaned)} orphaned or incomplete" if orphaned else ""), inventory=len(inventory)))
    except Exception as error:
        checks.append(_check("snapshots", "Snapshot integrity", FAILED, str(error)))

    # Handler registration
    registered = sorted(engine.handlers)
    if not registered:
        checks.append(_check("handlers", "Recovery handler registration", FAILED, "No recovery handlers are registered"))
    else:
        missing = [name for name in CORE_HANDLERS if name not in engine.handlers]
        is_windows_engine = any(name in engine.handlers for name in CORE_HANDLERS)
        if missing and is_windows_engine:
            checks.append(_check("handlers", "Recovery handler registration", WARNING,
                                 "Missing core handler(s): " + ", ".join(missing), registered=registered))
        else:
            checks.append(_check("handlers", "Recovery handler registration", OK,
                                 f"{len(registered)} handler(s) registered", registered=registered))

    # Safe mode / unresolved transactions
    try:
        control = store.read_signed("control.json")
        if control.get("safe_mode"):
            checks.append(_check("safe_mode", "Recovery Safe Mode", WARNING,
                                 "Safe Mode is active: " + control.get("reason", "manual inspection required")))
        else:
            checks.append(_check("safe_mode", "Recovery Safe Mode", OK, "Not active"))
    except Exception as error:
        checks.append(_check("safe_mode", "Recovery Safe Mode", FAILED, str(error)))
    pending = [record for record in records.values() if unresolved(record) and not record.get("deleted")]
    checks.append(_check("unresolved", "Unfinished transactions", WARNING if pending else OK,
                         f"{len(pending)} transaction(s) need review in Recovery Centre" if pending else "None"))

    # Functional self-test
    if self_test:
        try:
            outcome = functional_self_test()
            checks.append(_check("self_test", "Snapshot creation and restoration self-test",
                                 OK if outcome["passed"] else FAILED,
                                 "Isolated prepare, execute, verify and rollback succeeded" if outcome["passed"]
                                 else "Failed steps: " + ", ".join(outcome["failed"]), steps=outcome["steps"]))
        except Exception as error:
            checks.append(_check("self_test", "Snapshot creation and restoration self-test", FAILED, str(error)))

    critical_failures = [check for check in checks if check["status"] == FAILED and check["critical"]]
    other_failures = [check for check in checks if check["status"] == FAILED and not check["critical"]]
    warnings = [check for check in checks if check["status"] == WARNING]
    if critical_failures:
        status = "Fault"
        summary = "Recovery protection is unavailable. System modifications are blocked until this is resolved."
    elif other_failures or warnings:
        status = "Degraded"
        summary = "Recovery protection is working with warnings. High-risk modifications are blocked while a component has failed." \
            if other_failures else "Recovery protection is working. Review the warnings below."
    else:
        status = "Healthy"
        summary = "All recovery components passed their checks."
    report = {"status": status, "summary": summary, "checked": timestamp(), "checks": checks,
              "block_all": bool(critical_failures), "block_high_risk": bool(critical_failures or other_failures),
              "platform": os.name}
    engine.last_detailed_health = deepcopy(report)
    return report
