# Recovery implementation and validation status

This branch adds portable Password Vault recovery, local account management and the requested recovery/navigation, gaming, logging and sidebar fixes. The full 50-section Security Rollback & Recovery specification is **not yet complete**.

## Available in this implementation

- Passwords → Password Vault: generate a recovery key, export an encrypted portable backup, or recover an existing backup before unlocking a fresh installation. See [the vault guide](VAULT_RECOVERY.md).
- Security → Account Management: view SID-based local account details, enable/disable, rename, promote/demote, edit local groups, unlock, reset passwords and delete supported accounts. Modifications use the central engine with snapshots, approval, administrator checks, journalling and verification.
- Current-user, built-in Administrator and configured recovery-account protections; last available local administrator safeguards. Account creation dates and blank-password status are shown as unavailable/unknown rather than inferred.
- Password inputs are consumed from a temporary context, separately from serialised operations. Password resets are non-recoverable. Deleted accounts require manual recovery: recreating a username cannot restore its original SID, password, permissions or encrypted profile access.
- Recovery Centre has its own sidebar page, preserving prior route indices. History, assessments, differences, rollback, protected deletion, groups/export, manual acknowledgement, health/Safe Mode, retention, connectivity confirmation and optional background validation are exposed there.
- Eight independent sidebar colour roles in Appearance, using the existing theme system.
- Gaming handles an absent `DelayedAutoStart` value and reports readable PowerShell errors. Its default plan uses the supported registry settings shown in its preview, preserving update services and the active power plan. Revert uses captured originals.
- View Logs reuses a visible nonmodal window, shows live session activity and refreshes saved-file tails. Logging attaches its file handler even when imported modules configured logging first.
- Native recovery PowerShell uses Windows module paths, preventing a PowerShell 7 parent environment from breaking Windows PowerShell security-module loading.
- The watchdog preserves authenticated startup-failure details. Recovery inspection distinguishes matching supported configuration from restoration of irreversible effects.
- Services has searchable inventory, start/stop/restart and all supported startup types; Ports has listener context, uniquely identified firewall rules and service/process actions through the engine. Remote-access service changes use the connectivity watchdog.
- Selected-file, browser-cache, shader/launcher-cache and deep-clean actions now use encrypted, bounded file snapshots. Windows Update cache and print-queue cleanup jointly track their service and cache, preserving the original service running state. Hard links, named streams, special filesystem attributes and files without content backups are classified with recovery limits before approval. Overwriting never creates a content backup and never promises physical erasure.
- Main application install/uninstall/update and selected cleanup paths use exact WinGet IDs, central previews, inventory snapshots, journals and post-action inventory checks. Third-party installer effects are explicitly non-recoverable. Broad name-based removal and automatic Appx removal fallbacks were removed from these paths.
- WinGet release publication generates a matching version directory and three manifests, using the checksum of the actual published Windows executable. It validates and test-installs only on the hosted runner before submission. See [release instructions](../.github/RELEASING.md#automatic-winget-submission).

## Roadmap update (recovery, security, maintenance and network)

- **Recovery Engine Health Monitor** (`src/core/recovery/health.py`): per-component checks (storage access, integrity key and permissions, disk space, database, transaction and activity journals, snapshot integrity, handler registration, Safe Mode, unfinished transactions) plus an isolated prepare/execute/verify/rollback self-test. Critical failures block all changes; any other failure blocks high-risk changes (`SecurityRecoveryEngine._require_high_risk_allowed`).
- **Snapshot inventory**: detects corrupted, missing, orphaned and incomplete snapshots and reports whether each is restorable. Restoration of damaged snapshots was already refused by `_record`; this is now visible in Recovery Centre.
- **Security Operation Journal** (`src/core/recovery/journal.py`): an HMAC-chained `activity` table and signed head in the existing recovery database, with redaction of secrets before writing, plus a unified history that projects transactions onto the journal fields.
- **Capability guidance** (`models.capability_guidance`): plain-language explanations of each classification, shown in operation previews.
- **Network handlers** `network.ipv4.v1` (DHCP/static IPv4 with captured addresses and gateways) and `network.route.v1` (removal and recreation of an inspected persistent route), used by Network Guardian.
- **Full System Maintenance** settings changes (shutdown timeouts, visual effects, Game DVR/Mode, foreground priority, power plan, optional hibernation) now run through the engine as one transaction. New catalog entries: `wait_to_kill_service`, `wait_to_kill_app`, `hung_app_timeout`, `auto_end_tasks`, `visual_fx`, `priority_separation`. Commands with no recovery handler (SFC/DISM, cleanup, service starts, optional network reset and registry key deletion) are classified, verified individually, journalled and, where broad or irreversible, opt-in.

Validation: unit and offscreen GUI tests only (`tests/test_recovery_health_journal.py`, `test_network_guardian.py`, `test_maintenance.py`, `test_maintenance_window.py`, `test_vault_security.py`, `test_security_findings.py`, `test_health_score.py`). The Windows PowerShell paths of the new network handlers, the maintenance registry entries and the Windows network collector have **not** been run on a live Windows machine.

## Remaining before full framework acceptance

1. Migrate and audit every remaining Windows modification path. Full System Maintenance settings now use the engine; its remaining command steps (SFC/DISM, cleanup, service starts, optional resets) are classified and verified but have no restoration handler. Debloat, third-party monitoring setup, remaining download/shortcut integrations, broad network resets, disk conversion, some process paths and custom automation still need explicit treatment. Existing handler coverage must not be interpreted as application-wide enforcement.
2. Validate the new IPv4 and persistent-route handlers on disposable Windows VMs (DHCP/static switching, VPN route removal, watchdog rollback after connectivity loss). Complete firewall-property and scheduled-task/startup coverage where those operations are exposed.
3. Expand security profile plans. The current Home Lab profile is limited; it is not the complete port/service/network configuration profile from the specification.
4. Validate destructive changes and recovery in disposable supported Windows VMs: actual account/password policies, services, firewall, network interruption, crash windows, power loss, reboot continuation and frozen application watchdog timeout recovery. Simulated tests and successful helper startup do not establish native rollback correctness.
5. Complete IDE inspection coverage and resolve relevant remaining diagnostics before any requested commit. Python-level API guards are not a security sandbox against malicious code executing in an elevated process.

## Validation evidence

The newer cleanup/package/WinGet validation is recorded in [the release-readiness record](RELEASE_READINESS.md). The counts and inspection list below describe the earlier implementation checkpoint.

The full suite ran 125 tests: 124 passed and one optional screenshot export was skipped. After the final defensive refinements, the focused vault tests (14) and account tests (13) also passed. `git diff --check` passed.

Automated checks cover encrypted portability, wrong keys, altered metadata/ciphertext, bounded KDF parameters, failed exports, interrupted database writes, changed destinations, incomplete local vault data, protected/last-admin accounts, irreversible password handling, transaction integrity, conflicts, service/registry rollback, PowerShell syntax, GUI routing/controls and live logs.

A read-only native account query succeeded without displaying account details in the tool transcript. Native watchdog tests use only temporary recovery storage: restrictive DACLs and DPAPI key access are checked, the intermediate parent exits, the helper remains alive, and an authenticated disarm causes a clean exit. These tests do not modify any network, service, firewall or account configuration.

Tests run using `.venv-recovery`, an isolated test environment containing the cryptography version required by the repository. The shared interpreter's original cryptography/cffi versions were restored after a dependency conflict was detected. No IDE project configuration was changed.

IDE analysis: **working**, 26 source files submitted, listed below. Diagnostics fixed include logger handler typing, temporary password context typing, new dialog signatures, optional controller-page inference, and an unused test import. Final result: **incomplete / remaining diagnostics**. Large `main_window.py` analysis timed out even on retry; the IDE also omits clean files from some batch responses, so full coverage is not established. SQL datasource warnings remain, alongside pre-existing Qt signature/type, duplicate-key and unused-import diagnostics in unrelated portions of `dashboard.py`, `dialogs.py` and GUI tests. Inspections were not disabled.

```text
main.py
src/core/password_manager.py
src/core/portable_vault.py
src/core/recovery/accounts.py
src/core/recovery/engine.py
src/core/recovery/integration.py
src/core/recovery/powershell.py
src/core/recovery/store.py
src/core/recovery/watchdog.py
src/core/recovery/windows.py
src/core/security_scanner.py
src/gui/account_management.py
src/gui/dashboard.py
src/gui/dialogs.py
src/gui/icons.py
src/gui/log_viewer.py
src/gui/main_window.py
src/gui/recovery_centre.py
src/gui/vault_recovery.py
src/utils/theme_manager.py
tests/test_gui_workspace.py
tests/test_portable_vault.py
tests/test_recovery_accounts.py
tests/test_recovery_handlers.py
tests/test_recovery_watchdog.py
tests/test_logging_setup.py
```
