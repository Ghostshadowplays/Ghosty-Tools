"""Service/port plans and native-handler recovery with isolated fixtures."""

from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from src.core.port_manager import PortManager
from src.core.services_manager import ServicesManager
from src.core.recovery.engine import SecurityRecoveryEngine
from src.core.recovery.models import Capability, Operation, RecoveryError
from src.core.recovery.store import RecoveryStore
from src.core.recovery.windows import PortFirewallHandler, ServiceHandler


class FirewallFixture:
    def __init__(self):
        self.rules = {}

    def firewall_rule_read(self, name):
        return deepcopy(self.rules.get(name, {"exists": False}))

    def firewall_rule_write(self, name, desired):
        if desired["exists"]:
            self.rules[name] = {"exists": True, "rule": deepcopy(desired["rule"])}
        else:
            self.rules.pop(name, None)


class WatchdogFixture:
    def __init__(self):
        self.armed = []

    def arm(self, identity, seconds):
        self.armed.append(identity)

    def applied(self, identity):
        pass

    def expired(self, identity):
        return False

    def disarm(self, identity):
        pass


class SystemManagementTests(unittest.TestCase):
    def test_port_validation_and_unique_rule_names(self):
        self.assertEqual(PortManager.parse_ports("22, 21, 22,6379"), [21, 22, 6379])
        for value in ("", "0", "65536", "22; whoami", "1-100", [True], "2" * 10000):
            with self.subTest(value=str(value)[:30]), self.assertRaises(RecoveryError):
                PortManager.parse_ports(value)
        first = PortManager.firewall_operations("21,22", "TCP", "Inbound", "Block")
        second = PortManager.firewall_operations("21", "TCP", "Inbound", "Block")
        self.assertEqual(len({op.target["name"] for op in first + second}), 3)

    def test_bulk_port_rule_changes_roll_back_without_touching_other_rules(self):
        with tempfile.TemporaryDirectory() as directory:
            backend = FirewallFixture()
            backend.rules["Unrelated"] = {"exists": True, "rule": {"Description": "Keep me"}}
            engine = SecurityRecoveryEngine(RecoveryStore(Path(directory), key=b"p" * 32, identity="fixture", secure=False),
                {"port.firewall.v1": PortFirewallHandler(backend)}, is_admin=lambda: True, approve=lambda _: True, watchdog=WatchdogFixture())
            before = deepcopy(backend.rules)
            with patch.object(PortManager, "listeners", return_value=[]):
                result = engine.run("Block ports", PortManager.firewall_operations("21,22,3306"))
                self.assertTrue(result.success, result.message)
                self.assertEqual(len(backend.rules), 4)
                self.assertTrue(engine.rollback(result.transaction_id, confirmed=True).success)
            self.assertEqual(backend.rules, before)

    def test_port_plan_cannot_change_unapproved_ports_or_remove_third_party_rules(self):
        op = PortManager.firewall_operations("22")[0]
        changed = deepcopy(op.desired)
        changed["rule"]["LocalPort"] = ["3389"]
        with self.assertRaises(RecoveryError):
            PortFirewallHandler(FirewallFixture()).validate(op.target, changed)
        with self.assertRaises(RecoveryError):
            PortManager.removal_operations([{"name": "Windows Rule", "display": "Do not remove"}])

    def test_standalone_process_termination_is_bound_to_pid_start_time(self):
        rows = [{"pid": 1234, "started": 15.5, "port": 6379, "process": "Fixture"}]
        plan = PortManager.process_operations(rows)
        self.assertEqual(plan[0].target, {"pid": 1234, "started": 15.5})
        self.assertIn("unsaved data", plan[0].description)
        with self.assertRaises(RecoveryError):
            PortManager.process_operations([{**rows[0], "started": None}])

    def test_service_plans_support_all_startup_types_and_restart(self):
        for action, expected in (("automatic", {"startup": "Auto", "delayed": False}),
                                 ("delayed", {"startup": "Auto", "delayed": True}),
                                 ("manual", {"startup": "Manual"}), ("disabled", {"startup": "Disabled"}),
                                 ("restart", {"running": True, "restart": True})):
            self.assertEqual(ServicesManager.operations(["Fixture"], action)[0].desired, expected)
        with self.assertRaises(RecoveryError):
            ServicesManager.operations(["same", "SAME"], "stop")

    def test_remote_access_service_changes_require_a_watchdog_and_disclose_session_loss(self):
        handler = ServiceHandler(None)
        self.assertTrue(handler.protects_connectivity({"name": "sshd"}, {"running": False}))
        risk, capability, admin = handler.classify({"name": "sshd"}, {"running": False})
        self.assertEqual(risk.value, "High")
        self.assertEqual(capability, Capability.PARTIAL)
        self.assertTrue(admin)
        with self.assertRaises(RecoveryError):
            handler.classify({"name": "RpcSs"}, {"running": True, "restart": True})

    def test_restart_verification_checks_resulting_state(self):
        handler = ServiceHandler(None)
        self.assertTrue(handler.verify({"running": True}, {"running": True, "restart": True}))
        self.assertFalse(handler.verify({"running": False}, {"running": True, "restart": True}))
