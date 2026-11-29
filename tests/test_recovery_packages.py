"""Package changes are simulated; no application is installed or removed."""

from copy import deepcopy
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from src.core.recovery.engine import SecurityRecoveryEngine
from src.core.recovery.models import Capability, RecoveryError, _mutation_scope
from src.core.recovery.packages import PackageHandler, WingetBackend, package_operations
from src.core.recovery.store import RecoveryStore


class PackageFixture:
    def __init__(self):
        self.packages = {"vendor.installed": "1.0"}
        self.calls = []
        self.ignore_change = False
        self.pending = False

    def read(self, identifier):
        key = identifier.casefold()
        return {"installed": key in self.packages, "version": self.packages.get(key), "pending_reboot": self.pending}

    def change(self, identifier, action):
        self.calls.append((identifier, action))
        if self.ignore_change:
            return
        if action == "uninstall":
            self.packages.pop(identifier.casefold(), None)
        else:
            self.packages[identifier.casefold()] = "2.0"


class PackageRecoveryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.backend = PackageFixture()
        self.handler = PackageHandler(self.backend, ["Protected.Component"])
        self.engine = SecurityRecoveryEngine(RecoveryStore(Path(temporary.name), key=b"p" * 32, identity="fixture", secure=False),
            {"package.winget.v1": self.handler}, is_admin=lambda: True, approve=lambda _: True)

    def test_exact_package_install_is_previewed_and_independently_verified(self):
        preview = self.engine.prepare("Install", package_operations(["Vendor.New"], "install"))
        self.assertEqual(preview["operations"][0]["capability"], Capability.NONE.value)
        self.assertEqual(self.backend.calls, [])
        result = self.engine.execute(preview["transaction_id"], preview["plan_digest"], confirmed=True)
        self.assertTrue(result.success)
        self.assertEqual(self.backend.calls, [("Vendor.New", "install")])
        rollback = self.engine.rollback(result.transaction_id, confirmed=True)
        self.assertEqual(rollback.status, "Partial Recovery")
        self.assertTrue(self.backend.read("Vendor.New")["installed"])

    def test_uninstall_cannot_claim_success_while_inventory_still_contains_package(self):
        self.backend.ignore_change = True
        result = self.engine.run("Uninstall", package_operations(["Vendor.Installed"], "uninstall"))
        self.assertFalse(result.success)
        self.assertEqual(result.status, "Partial Recovery")

    def test_unknown_commands_injection_and_protected_removal_are_rejected(self):
        for identifier in ('Vendor.App;whoami', '-Force', 'A B', 'A";whoami', 'A`nB'):
            with self.assertRaises(RecoveryError):
                package_operations([identifier], "install")
        with self.assertRaises(RecoveryError):
            self.engine.prepare("Protected", package_operations(["protected.component"], "uninstall"))
        with self.assertRaises(RecoveryError):
            package_operations(["Vendor.App"], "arbitrary-script")
        self.assertEqual(self.backend.calls, [])

    def test_version_change_after_preview_cancels_the_approved_operation(self):
        preview = self.engine.prepare("Remove", package_operations(["Vendor.Installed"], "uninstall"))
        self.backend.packages["vendor.installed"] = "external version"
        with self.assertRaises(RecoveryError):
            self.engine.execute(preview["transaction_id"], preview["plan_digest"], confirmed=True)
        self.assertEqual(self.backend.calls, [])

    def test_pending_reboot_is_retained_without_claiming_completed_installation(self):
        self.backend.pending = True
        result = self.engine.run("Install", package_operations(["Vendor.New"], "install"))
        self.assertEqual(result.status, "Pending Reboot")
        self.assertFalse(result.success)

    def test_native_commands_use_argument_arrays_and_mutations_require_engine_scope(self):
        backend = WingetBackend()
        with self.assertRaises(RecoveryError):
            backend.change("Vendor.App", "install")
        with patch("src.core.recovery.packages.run_command", return_value=subprocess.CompletedProcess([], 0)) as run:
            with _mutation_scope():
                backend.change("Vendor.App", "install")
            command = run.call_args.args[0]
            self.assertEqual(command[:5], ["winget.exe", "install", "--id", "Vendor.App", "--exact"])
            self.assertNotIn("powershell", command)
            self.assertNotIn("--force", command)

    def test_inventory_uses_structured_json_and_preserves_package_versions(self):
        data = {"Sources": [{"SourceDetails": {"Name": "winget"},
            "Packages": [{"PackageIdentifier": "Vendor.App", "Version": "1.2.3"}]}]}

        def export(command, **_):
            Path(command[command.index("--output") + 1]).write_text(json.dumps(data), encoding="utf-8-sig")
            return subprocess.CompletedProcess(command, 0)

        with patch("src.core.recovery.packages.run_command", side_effect=export):
            self.assertEqual(WingetBackend().inventory(), {"vendor.app": {"id": "Vendor.App", "version": "1.2.3", "source": "winget"}})
            data["Sources"][0]["Packages"].append({"PackageIdentifier": "Vendor.App", "Version": "2.0"})
            with self.assertRaises(RecoveryError):
                WingetBackend().inventory()

    def test_bulk_failure_stops_remaining_packages_and_keeps_manual_recovery_evidence(self):
        original = self.backend.change

        def fail_second(identifier, action):
            if identifier == "Vendor.Failure":
                raise RecoveryError("Fixture installer failure")
            original(identifier, action)

        self.backend.change = fail_second
        before = deepcopy(self.backend.packages)
        result = self.engine.run("Install selection", package_operations(["Vendor.First", "Vendor.Failure", "Vendor.Last"], "install"))
        self.assertFalse(result.success)
        self.assertNotIn("vendor.last", self.backend.packages)
        self.assertNotEqual(self.backend.packages, before)
        self.assertEqual(result.status, "Partial Recovery")
