# Events, search, authenticator and vault update

## Changes

- Load Recent Events handles null/missing descriptions, one-event responses, empty logs and query failures. Windows times are formatted before JSON export, and failed queries remain distinguishable from empty logs.
- Find a tool indexes page controls, sections, tabs and catalogue apps. WizTree opens the matching Apps row; Verify Files opens its Storage utility. Selecting a result changes navigation, selection, scrolling and focus only. Typed vault values, saved passwords, authenticator entries and log contents are excluded from this global index.
- Passwords → Authenticator uses PyOTP's standard RFC 6238 implementation and ZXing for offline QR image import. Six-digit codes, 30-second countdowns, copy, manual entry, editing, deletion and entry search use the shared master-password vault. All authenticator fields are encrypted.
- Password Vault adds encrypted Username / Email storage. Existing password records load with empty usernames. Version 2 encrypted portable backups contain passwords, usernames and authenticators; version 1 backups still import.
- Lock Vault, Ctrl+Shift+L and hiding the application clear shared vault caches, displayed secrets, open authenticator editor fields and sensitive clipboard contents. A lock during asynchronous recovery cancels replacement rather than unlocking the vault afterwards.

## Verification

The full suite ran 158 tests: 157 passed and one optional screenshot export was skipped. `git diff --check` passed.

Tests cover RFC 6238 vectors for SHA1/SHA256/SHA512, period boundaries, offline QR decoding, unsupported provisioning formats, encrypted storage, lock enforcement, editing/deletion, legacy database migration, portable backup compatibility, failed import transactions, changed destinations and log secrecy. GUI checks exercise both requested search examples without executing actions, private-data exclusion, authenticator codes/copy/search/locking, Username / Email round trips and null event descriptions.

A read-only native System event query loaded 20 events successfully on Windows. The query did not modify or clear any Windows logs. UI previews used temporary fixture vaults. No real user vault data was modified by tests.

The focused and full suites run in the existing isolated `.venv-recovery` environment. New dependencies are declared in `requirements.txt`: `pyotp>=2.9.0` and `zxing-cpp>=2.3.0`. Existing application theme/CSS files were unchanged. Source installations must install the updated requirements, and existing packaged EXEs need a rebuild to include the feature.

## IDE analysis

IDE analysis: **working**.

Source files: **12**, listed below. Diagnostics fixed include barcode-format and timestamp/KDF argument typing, the search event-filter signature, and authenticator manager type inference in new tests.

Final result: **incomplete / remaining diagnostics**. The large `main_window.py` analysis timed out even on a separate retry. SQL datasource warnings and pre-existing Qt `QTest` signature diagnostics remain. Some clean files are omitted by the IDE's batch response, so complete inspection coverage is not established. No inspections were disabled and no commit was created.

```text
src/core/event_viewer.py
src/core/authenticator.py
src/core/password_manager.py
src/core/portable_vault.py
src/gui/authenticator.py
src/gui/tool_search.py
src/gui/main_window.py
src/gui/vault_recovery.py
tests/test_event_viewer.py
tests/test_authenticator.py
tests/test_gui_workspace.py
tests/test_portable_vault.py
```
