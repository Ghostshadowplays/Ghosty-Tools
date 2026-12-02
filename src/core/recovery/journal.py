"""Security Operation Journal.

The recovery journal (``RecoveryStore.events``) already records every engine
transaction.  This module adds two things on top of the same protected store:

* an authenticated, append-only *activity* chain for operations that are not
  engine transactions (diagnostics, maintenance sessions, verification runs);
* a unified, redacted history view that projects both sources into the fields
  required by the Security Operation Journal.

No separate recovery system is created: activity entries live in the same
recovery database, are signed with the same integrity key and are validated in
the same way as transaction records.  Entries are redacted before they are
written so passwords, keys and tokens never reach disk.
"""

from __future__ import annotations

from copy import deepcopy
import hmac
import json
import re
import sqlite3

from .models import IntegrityError, RecoveryError, canonical, capability_guidance
from .store import RecoveryStore, identifier, timestamp

SENSITIVE_KEY = re.compile(r"password|passphrase|passwd|^pass$|secret|token|credential|private[_-]?key|api[_-]?key|"
                           r"recovery[_-]?key|^key$|_key$|^pin$|(^|_)(otp|seed|cookie)($|_)", re.IGNORECASE)
RECOVERY_KEY_VALUE = re.compile(r"GT1-(?:[A-Z2-7]{4}-?){12}[A-Z2-7]{4}", re.IGNORECASE)
REDACTED = "[redacted]"
CATEGORIES = {"maintenance", "network", "security", "recovery", "vault", "system", "diagnostics"}
RESULTS = {"Succeeded", "Failed", "Partially Completed", "Completed with Warnings", "Skipped", "Cancelled",
           "Information", "Unverified"}
MAX_TEXT = 4000
MAX_ITEMS = 500


def redact(value, *, _depth=0):
    """Return a copy of ``value`` with secrets removed.  Never mutates input."""
    if _depth > 12:
        return "[truncated]"
    if isinstance(value, dict):
        result = {}
        for key, item in list(value.items())[:MAX_ITEMS]:
            name = str(key)
            result[name] = REDACTED if SENSITIVE_KEY.search(name) else redact(item, _depth=_depth + 1)
        return result
    if isinstance(value, (list, tuple)):
        return [redact(item, _depth=_depth + 1) for item in list(value)[:MAX_ITEMS]]
    if isinstance(value, str):
        text = RECOVERY_KEY_VALUE.sub(REDACTED, value)
        return text if len(text) <= MAX_TEXT else text[:MAX_TEXT] + "…"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return redact(str(value), _depth=_depth + 1)


class OperationJournal:
    """Authenticated activity chain stored beside the recovery transaction journal."""

    TABLE = "activity"
    HEAD = "activity-head.json"

    def __init__(self, store: RecoveryStore):
        self.store = store

    def _ensure(self, connection) -> None:
        connection.execute(f"CREATE TABLE IF NOT EXISTS {self.TABLE} (sequence INTEGER PRIMARY KEY AUTOINCREMENT, "
                           "payload TEXT NOT NULL, previous TEXT NOT NULL, signature TEXT NOT NULL)")

    def _signature(self, previous: str, payload: str) -> str:
        return self.store.sign({"activity_previous": previous, "payload": payload})

    def record(self, category: str, operation: str, *, result: str = "Information", previous_state=None,
               requested_changes=None, execution=None, verification=None, snapshot: str = "",
               transaction_id: str = "", rollback=None, errors=None, warnings=None, details=None) -> dict:
        if category not in CATEGORIES:
            raise RecoveryError("Unsupported journal category")
        if result not in RESULTS:
            raise RecoveryError("Unsupported journal result")
        if not isinstance(operation, str) or not operation.strip() or len(operation) > 300:
            raise RecoveryError("A journal entry needs a short operation name")
        entry = {"schema": 1, "id": identifier("LOG"), "time": timestamp(), "category": category,
                 "operation": operation.strip(), "result": result,
                 "previous_state": redact(previous_state), "requested_changes": redact(requested_changes),
                 "execution": redact(execution), "verification": redact(verification),
                 "snapshot": str(snapshot)[:200], "transaction_id": str(transaction_id)[:200],
                 "rollback": redact(rollback), "errors": redact(list(errors or [])),
                 "warnings": redact(list(warnings or [])), "details": redact(details)}
        payload = canonical(entry).decode("utf-8")
        with self.store.locked():
            self.store.check_space()
            with self.store.connection() as connection:
                self._ensure(connection)
                row = connection.execute(f"SELECT signature FROM {self.TABLE} ORDER BY sequence DESC LIMIT 1").fetchone()
                previous = row[0] if row else ""
                signature = self._signature(previous, payload)
                cursor = connection.execute(f"INSERT INTO {self.TABLE}(payload, previous, signature) VALUES(?,?,?)",
                                            (payload, previous, signature))
                sequence = cursor.lastrowid
            self.store.write_signed(self.HEAD, {"sequence": sequence, "signature": signature})
        return deepcopy(entry)

    def entries(self) -> list[dict]:
        """Validate the full chain and return entries, newest first."""
        with self.store.locked():
            return self._entries_locked()

    def _entries_locked(self) -> list[dict]:
        result = []
        previous = ""
        sequence = 0
        try:
            with self.store.connection() as connection:
                self._ensure(connection)
                rows = connection.execute(f"SELECT sequence, payload, previous, signature FROM {self.TABLE} "
                                          "ORDER BY sequence").fetchall()
            for sequence, payload, prior, signature in rows:
                if prior != previous or not hmac.compare_digest(signature, self._signature(prior, payload)):
                    raise IntegrityError("Security Operation Journal has been modified")
                entry = json.loads(payload)
                if not isinstance(entry, dict) or entry.get("schema") != 1:
                    raise IntegrityError("Unsupported Security Operation Journal entry")
                result.append(entry)
                previous = signature
            head = self.store.root / self.HEAD
            if sequence or head.exists():
                if self.store.read_signed(self.HEAD) != {"sequence": sequence, "signature": previous}:
                    raise IntegrityError("Security Operation Journal is incomplete or entries were removed")
        except (sqlite3.Error, ValueError, TypeError) as error:
            raise IntegrityError(f"Security Operation Journal cannot be validated: {error}") from error
        result.reverse()
        return result

    def verify(self) -> dict:
        try:
            count = len(self.entries())
            return {"ok": True, "entries": count}
        except Exception as error:
            return {"ok": False, "error": str(error)}


def _transaction_result(record: dict) -> str:
    status = record.get("status", "")
    if status == "Completed":
        return "Succeeded"
    if status in {"Recovered"}:
        return "Failed" if record.get("error") else "Succeeded"
    if status in {"Cancelled"}:
        return "Cancelled"
    if status in {"Partial Recovery", "Recovery Required"}:
        return "Partially Completed"
    if status in {"Pending Reboot", "Prepared", "Running", "Rolling Back"}:
        return "Unverified"
    if status == "Manual Recovery Acknowledged":
        return "Completed with Warnings"
    return "Failed"


def transaction_entry(engine, record: dict) -> dict:
    """Project one recovery transaction onto the journal fields, without secrets."""
    entry = {"id": record["transaction_id"], "time": record["created"], "updated": record.get("updated", ""),
             "category": "recovery", "operation": record.get("label", ""), "result": _transaction_result(record),
             "status": record.get("status", ""), "transaction_id": record["transaction_id"],
             "snapshot": record.get("snapshot", ""), "errors": [record["error"]] if record.get("error") else [],
             "warnings": [], "source": "transaction"}
    try:
        snapshot = engine.store.load_snapshot(record["snapshot"])
        operations = snapshot["operations"]
        previous, requested, capabilities = [], [], []
        for op in operations:
            handler = engine.handlers.get(op["handler"])
            original = handler.preview_state(op["original"]) if handler else op["original"]
            previous.append({"operation": op.get("description") or op["handler"], "target": op["target"],
                             "state": original})
            requested.append({"operation": op.get("description") or op["handler"], "target": op["target"],
                              "desired": op["desired"], "capability": op["capability"], "risk": op["risk"]})
            capabilities.append(op["capability"])
        entry["previous_state"] = redact(previous)
        entry["requested_changes"] = redact(requested)
        entry["recovery_capability"] = [capability_guidance(value) for value in dict.fromkeys(capabilities)]
        entry["snapshot_integrity"] = "Valid"
    except Exception as error:
        entry["previous_state"] = None
        entry["requested_changes"] = None
        entry["snapshot_integrity"] = f"Unavailable: {error}"
        entry["warnings"].append("Snapshot could not be validated; restoration is blocked")
    progress = record.get("operations", [])
    entry["execution"] = redact([{"state": row.get("state"), "error": row.get("error", "")} for row in progress])
    verified = [row.get("verification") for row in progress if row.get("state") != "Prepared"]
    entry["verification"] = ("Not executed" if not verified else
                             "Verified" if all(value is True for value in verified) else
                             "Not verified" if any(value is False for value in verified) else "Pending")
    attempts = record.get("attempts", [])
    entry["rollback"] = redact([{"id": attempt.get("id"), "time": attempt.get("created"),
                                 "automatic": attempt.get("automatic"),
                                 "verified": all(row.get("verified") for row in attempt.get("operations", [])),
                                 "errors": [row.get("error") for row in attempt.get("operations", []) if row.get("error")]}
                                for attempt in attempts])
    return entry


def unified_history(engine, journal: OperationJournal | None = None) -> dict:
    """Transactions and activity, newest first; integrity problems are reported, never hidden."""
    problems = []
    rows = []
    try:
        for record in engine.transactions():
            rows.append(transaction_entry(engine, record))
    except Exception as error:
        problems.append(f"Recovery transaction journal: {error}")
    if journal is not None:
        try:
            for entry in journal.entries():
                rows.append({**entry, "source": "activity"})
        except Exception as error:
            problems.append(f"Activity journal: {error}")
    rows.sort(key=lambda row: row.get("time", ""), reverse=True)
    return {"entries": rows, "problems": problems,
            "notice": "Passwords, keys and tokens are redacted before entries are written or displayed."}
