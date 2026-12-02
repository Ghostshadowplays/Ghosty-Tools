# Recovery Centre Guide

Recovery Centre is the central place to review, verify and undo system changes made by Ghosty Tools.

## History

Each row is one transaction: date and time, the operation that created it, targets, risk, status, recovery
classification and whether rollback is available. Select a row and choose:

* **View Details:** the full snapshot (previous state, requested change), verification results and every
  restoration attempt with its outcome.
* **Compare / Dry Run:** compares the current system with the snapshot without changing anything.
* **Verify Current State:** re-reads the system and updates the record, for example after a restart.
* **Roll Back:** restores the captured configuration and verifies the result. If someone or something else changed the
  setting since, Ghosty Tools stops and shows the differences instead of overwriting them.
* **Acknowledge Manual Recovery:** for operations that need manual recovery, after you have restored them yourself.

## Snapshot Inventory

Lists every snapshot on disk and every snapshot the journal references:

| Status | Meaning |
|---|---|
| Valid | Signature and contents verified. |
| Corrupted | Damaged or altered. Restoration is blocked. |
| Missing | The journal references it, but the file is gone. Restoration is blocked. |
| Orphaned | The file exists, but no journal record references it. |
| Incomplete | A recovery handler is unavailable, or captured state is missing. Restoration is blocked. |

**Restorable now** is only "Yes" for valid, fully recoverable snapshots of executed changes.

## Run Health Check (Recovery Engine Health Monitor)

Checks storage access, the integrity key and storage permissions, free disk space, database availability, the
transaction journal and Operation Journal signature chains, snapshot integrity, recovery handler registration,
Safe Mode and unfinished transactions. It also runs a **self-test**: a complete prepare, execute, verify and roll
back cycle in an isolated temporary store with an in-memory setting. It never touches your system.

* **Healthy:** all checks passed.
* **Degraded:** a non-critical check failed or has warnings. **High-risk changes are blocked** while a check has failed.
* **Fault:** a critical component (storage, integrity, journal, database, snapshots or the self-test) failed.
  **All system changes are blocked.** Ghosty Tools never continues without recovery protection.

## Operation Journal

A combined, newest-first history of recovery transactions and other recorded operations, such as Network Guardian
scans and repairs and maintenance sessions. Each entry shows the previous state, the requested changes, execution,
verification, snapshot reference, rollback attempts, errors and warnings.

The journal is protected against accidental modification. Entries are chained with HMAC-SHA256 using the
recovery integrity key, and a signed head record detects removed entries. If anything was edited or deleted, the
journal reports an integrity problem instead of showing altered data. Values named like passwords, keys, tokens
or secrets, and anything that looks like a ShadowKeys recovery key, are redacted **before** they are written.

## Recovery classifications

| Classification | What it means |
|---|---|
| **Fully Recoverable** | Every changed property was captured and can be restored and verified automatically. |
| **Partially Recoverable** | Captured settings are restored, but side effects (deleted caches, regenerated files, a new DHCP lease) cannot be. |
| **Manual Recovery Required** | The previous state is recorded, but you must restore it yourself. |
| **Non-Recoverable** | Cannot be undone, for example deleted temporary files or a password reset. |

Operation previews include this explanation for every operation. Unknown classifications are always treated as
Non-Recoverable.
