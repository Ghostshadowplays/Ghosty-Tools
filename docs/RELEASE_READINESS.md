# Release-readiness checkpoint — 29 November 2026

The requested stable-release programme is still in progress. Do not interpret
individual passing tests or package publication automation as full acceptance
of every recovery requirement.

## Changes in this checkpoint

- Bounded encrypted file recovery, exclusive Windows deletion/overwrite handles,
  file identity and content checks, original ACL/mode/time restoration, external
  conflict detection and overlapping directory locks.
- Recovery previews distinguish files without backups, named streams, hard-link
  relationships and special filesystem attributes. Overwriting has no content
  backup. Physical erasure on SSDs, snapshots and external copies is not promised.
- Service/cache cleanup captures one approved file manifest and the service
  configuration. Windows Update and Spooler cleanup preserve the original running
  state, restore that state after failures, and retain unresolved recovery records
  if restoration fails. Interrupted downloads or print jobs require manual review.
- Deep Cleanup and file overwriting execute through background recovery tasks.
  Failed operations no longer produce success notifications for these paths.
- Main app installs, removals and updates use exact package IDs, central previews,
  supported WinGet inventory snapshots and independent inventory checks. Installer
  effects cannot be undone automatically. An uninstall that leaves the package
  installed fails verification. Name-based and broad Appx removal fallbacks are
  no longer used by those controls.
- Assessments, journals and background drift reports omit encrypted file-content
  blobs; immutable authenticated snapshots retain the encrypted recovery content.
- WinGet publishing is chained after complete release publication. The version
  folder, three `PackageVersion` fields, installer/release-note URLs and installer
  hash are generated for that release. Checksums come from the published signed
  EXE and must match its `.sha256` asset. Hosted-runner validation and portable
  installation tests precede submission. Duplicate versions/PRs are checked;
  mismatched existing hashes and API/authentication failures stop submission.

## Verification

Tests use disposable files, local vault databases, simulated Windows backends
and mocked GitHub submissions. Native file tests exercise temporary Windows file
handles and ACLs. Native `winget validate` checks generated fixture manifests;
no application was installed on the developer's computer and no submission was
sent to Microsoft during development.

Final automated run: **201 tests, 200 passed and one optional screenshot test
skipped**. This includes native WinGet manifest validation, parsing every new
workflow PowerShell block without executing it, and mocked submission/retry/API
failure scenarios. `actionlint 1.7.12` validates the new workflow and its release
integration. Bandit found no high-severity issues in application code and release
scripts. Dependency auditing did not finish: the first attempt encountered an
inaccessible pip-audit cache and stalled, so it was stopped. Dependency-vulnerability
clearance is not established by this checkpoint.

IDE analysis: **working**. Twenty-five edited Python, PowerShell, workflow,
policy and manifest files were submitted across the inspection batches:

```text
.github/scripts/update-winget-manifests.py
.github/scripts/submit-winget.ps1
.github/workflows/winget-publish.yml
.github/workflows/release.yml
config/recovery_policy.json
GhostyToolWinget/manifests/g/Ghostshadowplays/GhostyTools/8.0.11/Ghostshadowplays.GhostyTools.installer.yaml
GhostyToolWinget/manifests/g/Ghostshadowplays/GhostyTools/8.0.11/Ghostshadowplays.GhostyTools.yaml
src/core/app_manager.py
src/core/cleanup_engine.py
src/core/file_shredder.py
src/core/platform_tools/windows.py
src/core/privacy_cleaner.py
src/core/recovery/files.py
src/core/recovery/cache_cleanup.py
src/core/recovery/packages.py
src/core/recovery/engine.py
src/core/recovery/models.py
src/core/recovery/windows.py
src/core/system_tools_installer.py
src/gui/main_window.py
tests/test_recovery_files.py
tests/test_recovery_cache_cleanup.py
tests/test_recovery_packages.py
tests/test_winget_release.py
tests/test_gui_workspace.py
```

Diagnostics fixed include `_MEIPASS` lookup, file-path typing, unused imports,
scalar-replacement typing, optional module/tool lookup types, new mock references
and repeated-space regex diagnostics. Final result: **incomplete / remaining
diagnostics**. `main_window.py` timed out, including an isolated retry. The IDE
omits some clean files from its results, so complete per-file coverage cannot be
claimed. Earlier path-inference warnings in shortcut/application discovery,
redundant regex escapes in the existing WinGet list formatter, and existing Qt
test-stub argument warnings remain. Inspections were not disabled. No commit was
prepared or created.

## Still required

1. Finish migration of older maintenance, debloat, network reset, disk conversion,
   monitoring setup and custom automation mutation entrypoints. Audit executable
   paths throughout the app before asserting central API enforcement.
2. Expand native network recovery beyond supported DNS operations and finish
   the advanced profile plans.
3. Run native destructive/account/service/firewall/network, crash, power-loss,
   reboot and frozen-watchdog acceptance tests in disposable supported Windows
   VMs. These tests have not been run against live Windows configuration.
4. Finish dependency auditing and all relevant IDE inspection coverage, build
   and smoke-test final release candidates, and resolve outstanding findings.
5. Add the `WINGET_TOKEN` Actions secret and run the complete hosted WinGet
   workflow. Microsoft's review/merge controls public package availability.

See [the framework status](RECOVERY_IMPLEMENTATION_STATUS.md) and
[WinGet setup](../.github/RELEASING.md#automatic-winget-submission).

## WinGet credential follow-up

The submission workflow now prefers `WINGET_TOKEN` and falls back to `GH_PAT`.
Both reusable workflow contracts declare the optional fallback, and both
credential-bearing steps select the same token. Nine focused WinGet tests and
actionlint passed. Repository secrets could not be inspected locally because
GitHub CLI is not authenticated; live token availability/scopes remain unverified.

IDE analysis: **working**, four source files submitted:
`.github/workflows/winget-publish.yml`, `.github/workflows/release.yml`,
`.github/scripts/submit-winget.ps1`, and `tests/test_winget_release.py`.
Diagnostics fixed: none reported. Final result: **incomplete coverage**; the
IDE returned an empty batch without accounting for each requested file.

## WinGet checklist, interpreter and GPU follow-up

- PR checklist automation checks that the current PR contains the exact tested
  three-file manifest bundle, rechecks duplicates and links the Actions run.
  Microsoft's successful `license/cla` check for the current commit is required
  before ticking the CLA item. It does not sign agreements. Unverified items
  remain unchecked, and an already merged PR is left alone. All API writes were
  simulated in development; no PR description was edited from this workspace.
- The workflow uses `setup-python`'s absolute executable path before and after
  preparing WinGet. A regression test puts a failing WindowsApps-style Python
  alias first on PATH and confirms the selected interpreter still executes.
- Graphics telemetry now reads native Windows GPU engine counters with an
  NVIDIA CLI fallback. LibreHardwareMonitor is optional for the card, and its
  duplicate clock/temperature/load names are preserved separately. Readings
  stay in a background worker; unavailable values clear stale graphics instead
  of becoming fabricated zeroes. The existing card/theme is reused.
- A native read-only sample on this Windows machine returned valid GPU usage
  from the PDH counters. No hardware configuration, drivers or services were
  changed. Other drivers can expose different capabilities; unavailable data
  is reported explicitly.

Verification: the full suite ran **224 tests: 223 passed, one optional screenshot
test skipped**. After final defensive changes, the 9 GPU and 12 checklist tests
also passed. Workflow/actionlint, native manifest validation, PowerShell parsing,
and the syntax/undefined-name scan passed.

IDE analysis: **working**, 11 source files submitted across batches:

```text
.github/workflows/winget-publish.yml
.github/scripts/submit-winget.ps1
.github/scripts/update-winget-checklist.py
src/core/gpu_telemetry.py
src/core/workers.py
src/gui/dashboard.py
src/gui/main_window.py
tests/test_gpu_telemetry.py
tests/test_gui_workspace.py
tests/test_winget_checklist.py
tests/test_winget_release.py
```

Diagnostics fixed: checklist string/regex return typing and heterogeneous test
fixture typing. Final result: **incomplete / remaining diagnostics**. The large
`main_window.py` timed out including an isolated retry; some IDE batches report
partial results or omit clean files. Existing Qt override warnings and warnings
in unrelated worker process/speed-test/setup code remain. No inspections were
disabled and no commit was created.
