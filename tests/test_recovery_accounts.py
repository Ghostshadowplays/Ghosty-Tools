"""Account safety and recovery with a simulated Windows account database."""

from copy import deepcopy
import os
from pathlib import Path
import tempfile
import unittest
from typing import Any
from unittest.mock import patch

from src.core.recovery.accounts import (ADMINISTRATORS, AccountHandler, AccountPasswordHandler,
                                        account_findings, password_input)
from src.core.recovery.engine import SecurityRecoveryEngine
from src.core.recovery.models import Capability, Operation, RecoveryError
from src.core.recovery.store import RecoveryStore


SID = "S-1-5-21-10-20-30-1001"
OTHER = "S-1-5-21-10-20-30-1002"
USERS = "S-1-5-32-545"


class AccountsFixture:
    def __init__(self):
        account = {"sid": SID, "name": "Player", "enabled": True, "groups": [USERS],
                   "administrator": False, "source": "Local", "full_name": "Test Player",
                   "password_required": True, "password_never_expires": False,
                   "password_last_set": "2026-01-01T10:00:00+00:00", "password_expired": False,
                   "locked": False, "current": False, "last_logon": None, "account_expires": None}
        self.accounts: list[dict[str, Any]] = [account, {**account, "sid": OTHER, "name": "Keeper", "groups": [ADMINISTRATORS, USERS],
                                    "administrator": True, "current": True}]
        self.fail_groups = False
        self.received_secret = None

    def inventory(self):
        return {"accounts": deepcopy(self.accounts), "groups": [{"sid": ADMINISTRATORS, "name": "Localized administrators"},
                                                                {"sid": USERS, "name": "Localized users"}]}

    def write(self, sid, desired):
        account = next(row for row in self.accounts if row["sid"] == sid)
        if desired.get("exists") is False:
            self.accounts.remove(account)
            return
        account.update(deepcopy(desired))
        account["administrator"] = ADMINISTRATORS in account["groups"]
        if self.fail_groups:
            self.fail_groups = False
            raise RuntimeError("Injected membership failure after a partial change")

    def reset_password(self, name, secret):
        self.received_secret = secret
        next(row for row in self.accounts if row["name"] == name)["password_last_set"] = "2026-11-28T15:00:00+00:00"

    def password_policy(self, name, never_expires, force_change):
        row = next(row for row in self.accounts if row["name"] == name)
        row.update(password_never_expires=never_expires, password_expired=force_change)
        if force_change:
            row["password_last_set"] = None


class AccountRecoveryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "recovery"
        self.backend = AccountsFixture()
        self.handler = AccountHandler(self.backend)
        self.password_handler = AccountPasswordHandler(self.backend)
        self.engine = SecurityRecoveryEngine(RecoveryStore(self.root, key=b"a" * 32, identity="fixture", secure=False),
            {"account.local.v1": self.handler, "account.password.v1": self.password_handler},
            is_admin=lambda: True, approve=lambda _: True)

    def operation(self, desired, sid=SID, handler="account.local.v1"):
        return Operation(handler, {"sid": sid}, desired, "Fixture account change")

    def test_enable_disable_and_rename_restore_sid_and_exact_original_state(self):
        for desired in ({"enabled": False}, {"name": "RenamedPlayer"}):
            before = self.backend.inventory()
            result = self.engine.run("Fixture change", [self.operation(desired)])
            self.assertTrue(result.success)
            self.assertTrue(self.engine.rollback(result.transaction_id, confirmed=True).success)
            self.assertEqual(self.backend.inventory(), before)

    def test_group_promotion_and_demotion_preserve_all_original_memberships(self):
        before = self.backend.inventory()
        result = self.engine.run("Promote", [self.operation({"groups": sorted([ADMINISTRATORS, USERS])})])
        self.assertTrue(result.success)
        self.assertTrue(self.backend.accounts[0]["administrator"])
        self.assertTrue(self.engine.rollback(result.transaction_id, confirmed=True).success)
        self.assertEqual(self.backend.inventory(), before)

    def test_current_user_and_last_admin_removal_are_blocked(self):
        for desired in ({"enabled": False}, {"exists": False}, {"groups": [USERS]}):
            with self.assertRaises(RecoveryError):
                self.engine.run("Protected current user", [self.operation(desired, OTHER)])
            self.assertTrue(self.backend.accounts[1]["administrator"])
            self.assertTrue(self.backend.accounts[1]["enabled"])
        self.backend.accounts[1]["current"] = False
        with self.assertRaisesRegex(RecoveryError, "At least one administrator"):
            self.engine.run("Last admin", [self.operation({"groups": [USERS]}, OTHER)])

    def test_protected_recovery_and_builtin_accounts_cannot_be_deleted(self):
        for sid in (SID, "S-1-5-21-10-20-30-500"):
            self.backend.accounts[0]["sid"] = sid
            self.handler.protected_sids = (SID,)
            with self.assertRaises(RecoveryError):
                self.engine.run("Protected deletion", [self.operation({"exists": False}, sid)])
            self.assertEqual(len(self.backend.accounts), 2)

    def test_deleted_account_not_claimed_restored_or_recreated_with_different_sid(self):
        result = self.engine.run("Delete", [self.operation({"exists": False})])
        self.assertTrue(result.success)
        snapshot = self.engine.details(result.transaction_id)["snapshot"]
        self.assertEqual(snapshot["operations"][0]["capability"], Capability.PARTIAL.value)
        restored = self.engine.rollback(result.transaction_id, confirmed=True)
        self.assertFalse(restored.success)
        self.assertIn("manual recovery", restored.details[0]["error"])

    def test_external_membership_changes_require_explicit_conflict_review(self):
        result = self.engine.run("Disable", [self.operation({"enabled": False})])
        self.backend.accounts[0]["groups"] = sorted([ADMINISTRATORS, USERS])
        restored = self.engine.rollback(result.transaction_id, confirmed=True)
        self.assertFalse(restored.success)
        self.assertFalse(self.backend.accounts[0]["enabled"])

    def test_partial_group_failure_triggers_coordinated_recovery(self):
        before = self.backend.inventory()
        self.backend.fail_groups = True
        result = self.engine.run("Promote", [self.operation({"groups": sorted([ADMINISTRATORS, USERS])})])
        self.assertFalse(result.success)
        self.assertEqual(result.status, "Recovered")
        self.assertEqual(self.backend.inventory(), before)

    def test_password_secret_never_persisted_and_restore_is_never_claimed(self):
        secret = "Very-Strong!Password892"
        operation = self.operation({"password_reset": True, "password_never_expires": False, "password_expired": True},
                                   handler="account.password.v1")
        with patch("time.sleep"), password_input(SID, secret):
            result = self.engine.run("Reset password", [operation])
        self.assertTrue(result.success, result.message)
        self.assertEqual(self.backend.received_secret, secret)
        for path in self.root.rglob("*"):
            if path.is_file():
                self.assertNotIn(secret.encode(), path.read_bytes())
        restored = self.engine.rollback(result.transaction_id, confirmed=True)
        self.assertFalse(restored.success)
        self.assertIn("non-recoverable", restored.details[0]["error"])

    def test_password_input_is_one_use_and_microsoft_accounts_rejected(self):
        operation = self.operation({"password_reset": True, "password_never_expires": False, "password_expired": False},
                                   handler="account.password.v1")
        self.backend.accounts[0]["source"] = "MicrosoftAccount"
        result = self.engine.run("Reset Microsoft password", [operation])
        self.assertFalse(result.success)
        self.assertIsNone(self.backend.received_secret)

    def test_password_reset_cannot_be_marked_recovered_from_matching_policy_only(self):
        self.backend.accounts[0].update(password_last_set=None, password_expired=True)
        operation = self.operation({"password_reset": True, "password_never_expires": False, "password_expired": True},
                                   handler="account.password.v1")
        with patch("time.sleep"), password_input(SID, "Strong-Fixture!987"):
            result = self.engine.run("Reset expired password", [operation])
        self.assertTrue(result.success)
        assessment = self.engine.verify_current(result.transaction_id)
        self.assertTrue(assessment["operations"][0]["configuration_matches_original"])
        self.assertFalse(assessment["operations"][0]["already_restored"])
        self.assertEqual(self.engine.details(result.transaction_id)["transaction"]["status"], "Completed")

    def test_admin_permissions_are_required_before_modification(self):
        self.engine.is_admin = lambda: False
        with self.assertRaises(RecoveryError):
            self.engine.run("Disable", [self.operation({"enabled": False})])
        self.assertTrue(self.backend.accounts[0]["enabled"])

    def test_scan_reports_evidence_without_claiming_blank_passwords(self):
        self.backend.accounts[0]["password_required"] = False
        findings = account_findings(self.backend.inventory())
        self.assertTrue(any("blank password status is unknown" in row[0] for row in findings))
        self.assertTrue(all(row[2].startswith("account:") for row in findings))

    def test_disabled_and_ordinary_accounts_are_not_reported_as_problems(self):
        disabled = dict(self.backend.accounts[0], sid=OTHER, name="Guest", enabled=False,
                        password_required=False, last_logon=None, password_last_set=None)
        ordinary = dict(self.backend.accounts[0], last_logon=None, password_last_set=None)
        findings = account_findings({"accounts": [disabled, ordinary], "groups": []})
        self.assertEqual(findings, [])  # built-in disabled accounts and missing timestamps aren't risks
        admin = dict(ordinary, administrator=True)
        with patch.dict(os.environ, {"USERNAME": "someone-else", "USER": "someone-else"}):
            findings = account_findings({"accounts": [admin], "groups": []})
        self.assertEqual([row[1] for row in findings], ["Low"])
        with patch.dict(os.environ, {"USERNAME": admin["name"], "USER": admin["name"]}):
            self.assertEqual(account_findings({"accounts": [admin], "groups": []}), [])  # signed in now

    def test_reserved_names_and_invalid_groups_rejected(self):
        for name in ("Administrator", "bad/name", "bad\\name", "12345", " name", "name."):
            with self.assertRaises(RecoveryError):
                self.handler.validate({"sid": SID}, {"name": name})
        with self.assertRaises(RecoveryError):
            self.handler.validate({"sid": SID}, {"groups": ["not-a-sid"]})
