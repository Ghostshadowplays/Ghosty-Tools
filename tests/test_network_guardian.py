"""Network Guardian detection, repair planning, execution and recovery handlers (simulated)."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock

from src.core.network_guardian import (ConnectivityProbe, RepairCentre, TestResult, adapter_kind, diagnose,
                                       operation_for, plan_repairs)
from src.core.recovery.engine import SecurityRecoveryEngine
from src.core.recovery.models import Capability, RecoveryError, _mutation_scope
from src.core.recovery.network import IPv4ConfigHandler, RouteHandler, validate_static
from src.core.recovery.store import RecoveryStore

WIFI = "6f1c6d0e-4d1f-4a4e-9b55-3f0f4b8f2a11"
VPN = "0a7b2f88-2f5e-4bd3-a1f0-77f3e2c9d001"


def adapter(**overrides):
    value = {"name": "Wi-Fi", "description": "Intel Wireless", "id": WIFI, "status": "Up", "up": True,
             "kind": "physical", "dhcp_ipv4": True, "metric4": 35, "ipv4": [{"address": "192.168.1.20", "prefix": 24}],
             "ipv6": [], "gateways4": ["192.168.1.1"], "dns": ["192.168.1.1"], "dns_static": False}
    value.update(overrides)
    return value


def tests(ipv4=True, ipv6=True, dns=True, https=True, gateway=True):
    return [TestResult("IPv4 connectivity", ipv4, "", "ipv4"), TestResult("IPv6 connectivity", ipv6, "", "ipv6"),
            TestResult("DNS resolution", dns, "", "dns"), TestResult("HTTPS connectivity", https, "", "https"),
            TestResult("Default gateway", gateway, "", "gateway")]


def ids(problems):
    return {problem.id for problem in problems}


class DetectionTests(unittest.TestCase):
    def test_healthy_network_has_no_problems(self):
        state = {"adapters": [adapter()], "routes": [], "proxy": {}}
        self.assertEqual([p for p in diagnose(state, tests()) if p.severity != "Information"], [])

    def test_apipa_detected_with_renew(self):
        state = {"adapters": [adapter(ipv4=[{"address": "169.254.10.4", "prefix": 16}], gateways4=[])], "routes": []}
        problems = diagnose(state, tests(ipv4=False, ipv6=False))
        apipa = next(p for p in problems if p.id == "ipv4_apipa")
        self.assertEqual(apipa.repairs, ["renew_dhcp"])
        self.assertEqual(apipa.adapter, "Wi-Fi")

    def test_invalid_static_offers_dhcp_but_valid_static_is_preserved(self):
        bad = {"adapters": [adapter(dhcp_ipv4=False, gateways4=["10.0.0.1"])], "routes": []}
        problem = next(p for p in diagnose(bad, tests(ipv4=False)) if p.id == "static_invalid")
        self.assertIn("restore_dhcp", problem.repairs)
        good = {"adapters": [adapter(dhcp_ipv4=False)], "routes": []}
        info = next(p for p in diagnose(good, tests()) if p.id == "static_config")
        self.assertEqual(info.severity, "Information")
        self.assertEqual(info.repairs, [])

    def test_missing_gateway(self):
        state = {"adapters": [adapter(gateways4=[])], "routes": []}
        self.assertIn("gateway_missing", ids(diagnose(state, tests(ipv4=False))))

    def test_stale_persistent_vpn_route(self):
        state = {"adapters": [adapter(), adapter(name="ProtonVPN", description="WireGuard", id=VPN, status="Disconnected",
                                                 up=False, kind="vpn")],
                 "routes": [{"destination": "0.0.0.0/0", "next_hop": "10.2.0.1", "interface": VPN, "metric": 0,
                             "persistent": True, "family": 4}]}
        problem = next(p for p in diagnose(state, tests()) if p.id == "stale_default_route")
        self.assertIn("VPN", problem.explanation)
        self.assertEqual(problem.repairs, ["remove_route"])

    def test_connected_vpn_default_route_is_not_flagged_as_fault(self):
        state = {"adapters": [adapter(), adapter(name="VPN", id=VPN, kind="vpn", metric4=1)],
                 "routes": [{"destination": "0.0.0.0/0", "next_hop": "10.2.0.1", "interface": VPN, "metric": 0, "persistent": False},
                            {"destination": "0.0.0.0/0", "next_hop": "192.168.1.1", "interface": WIFI, "metric": 0, "persistent": False}]}
        vpn = next(p for p in diagnose(state, tests()) if p.id == "vpn_default_route")
        self.assertEqual(vpn.severity, "Information")
        self.assertEqual(vpn.repairs, [])

    def test_ipv4_and_ipv6_failures_are_independent(self):
        state = {"adapters": [adapter()], "routes": []}
        self.assertIn("ipv4_failure", ids(diagnose(state, tests(ipv4=False, ipv6=True))))
        v6 = next(p for p in diagnose(state, tests(ipv6=False)) if p.id == "ipv6_unavailable")
        self.assertEqual(v6.severity, "Information")
        self.assertEqual(v6.repairs, [])  # IPv6 is never disabled

    def test_dns_and_https_failures(self):
        state = {"adapters": [adapter(dns_static=True, dns=["10.9.9.9"])], "routes": [], "proxy": {"enabled": True, "server": "proxy:8080"}}
        problems = diagnose(state, tests(dns=False))
        dns = next(p for p in problems if p.id == "dns_failure")
        self.assertIn("dns_automatic", dns.repairs)
        problems = diagnose(state, tests(https=False))
        self.assertIn("https_failure", ids(problems))
        proxy = next(p for p in problems if p.id == "proxy_configured")
        self.assertEqual(proxy.severity, "Warning")

    def test_full_resets_only_when_narrower_repairs_do_not_apply(self):
        state = {"adapters": [adapter()], "routes": []}
        outage = next(p for p in diagnose(state, tests(ipv4=False, ipv6=False)) if p.id == "no_connectivity")
        self.assertIn("reset_winsock", outage.repairs)
        apipa = {"adapters": [adapter(ipv4=[{"address": "169.254.1.1", "prefix": 16}], gateways4=[])], "routes": []}
        outage = next(p for p in diagnose(apipa, tests(ipv4=False, ipv6=False)) if p.id == "no_connectivity")
        self.assertNotIn("reset_winsock", outage.repairs)

    def test_adapter_kind(self):
        self.assertEqual(adapter_kind("Ethernet", "Realtek PCIe GbE"), "physical")
        self.assertEqual(adapter_kind("NordLynx", "NordLynx Tunnel"), "vpn")
        self.assertEqual(adapter_kind("vEthernet (WSL)", "Hyper-V Virtual Ethernet Adapter"), "virtual")

    def test_plans_show_current_and_proposed_configuration(self):
        state = {"platform": "win32", "adapters": [adapter(dhcp_ipv4=False, gateways4=[])], "routes": []}
        plans = plan_repairs(state, diagnose(state, tests(ipv4=False)), "win32")
        plan = next(p for p in plans if p.repair == "restore_dhcp")
        self.assertEqual(plan.current["dhcp"], False)
        self.assertEqual(plan.proposed, {"dhcp": True})
        self.assertEqual(operation_for(plan).handler, "network.ipv4.v1")
        linux = plan_repairs(state, diagnose(state, tests(ipv4=False)), "linux")
        self.assertFalse(next(p for p in linux if p.repair == "restore_dhcp").supported)


class ProbeTests(unittest.TestCase):
    def test_gateway_not_reachable_is_inconclusive_not_failure(self):
        probe = ConnectivityProbe(timeout=0.01)
        probe.tcp = MagicMock(return_value=(False, "refused"))
        result = probe.gateway({"adapters": [adapter()], "neighbors": []})
        self.assertIsNone(result.passed)
        self.assertTrue(probe.gateway({"adapters": [adapter()], "neighbors": ["192.168.1.1"]}).passed)

    def test_first_success_stops(self):
        probe = ConnectivityProbe()
        calls = []
        outcome = probe.first([lambda: (calls.append(1) or (False, "a")), lambda: (calls.append(2) or (True, "b")),
                               lambda: (calls.append(3) or (True, "c"))])
        self.assertEqual(outcome, (True, ["a", "b"]))
        self.assertEqual(calls, [1, 2])


class FakeProbe:
    def __init__(self, sequence):
        self.sequence = list(sequence)

    def run(self, state=None):
        return self.sequence.pop(0) if len(self.sequence) > 1 else self.sequence[0]


class RepairExecutionTests(unittest.TestCase):
    def setUp(self):
        self.engine = MagicMock()
        self.collector = MagicMock(return_value={"adapters": [adapter()], "routes": []})

    def plan(self, repair="flush_dns", supported=True):
        return {"repair": repair, "title": "Flush DNS cache", "problem": "DNS", "adapter": "Wi-Fi", "adapter_id": WIFI,
                "explanation": "", "capability": "Non-Recoverable", "risk": "Low", "current": {}, "proposed": {},
                "supported": supported, "reason": ""}

    def test_requires_approval(self):
        centre = RepairCentre(engine_provider=lambda: self.engine, probe=FakeProbe([tests()]), collector=self.collector,
                              runner=MagicMock(), platform="win32")
        with self.assertRaises(RuntimeError):
            centre.execute(self.plan(), approved=False)

    def test_success_requires_connectivity_verification(self):
        runner = MagicMock(return_value=MagicMock(returncode=0, stdout="", stderr=""))
        centre = RepairCentre(engine_provider=lambda: self.engine, probe=FakeProbe([tests(dns=False), tests(dns=False)]),
                              collector=self.collector, runner=runner, platform="win32")
        outcome = centre.execute(self.plan(), approved=True)
        self.assertEqual(outcome["result"], "Completed with Warnings")
        self.assertIn("DNS resolution", outcome["summary"])
        self.engine.record_activity.assert_called_once()
        fields = self.engine.record_activity.call_args.kwargs
        self.assertEqual(fields["result"], "Completed with Warnings")
        self.assertTrue(fields["verification"])

    def test_command_failure_is_not_reported_as_success(self):
        runner = MagicMock(return_value=MagicMock(returncode=1, stdout="", stderr="Access denied"))
        centre = RepairCentre(engine_provider=lambda: self.engine, probe=FakeProbe([tests()]), collector=self.collector,
                              runner=runner, platform="win32")
        self.assertEqual(centre.execute(self.plan(), approved=True)["result"], "Failed")

    def test_unsupported_repair_refused(self):
        centre = RepairCentre(engine_provider=lambda: self.engine, probe=FakeProbe([tests()]), collector=self.collector,
                              platform="linux")
        with self.assertRaises(RuntimeError):
            centre.execute(self.plan("renew_dhcp", supported=False), approved=True)

    def test_configuration_repairs_use_recovery_engine(self):
        result = MagicMock(status="Completed", transaction_id="GT-1", message="Changes applied and verified")
        self.engine.run.return_value = result
        self.engine.details.return_value = {"transaction": {"snapshot": "recovery_x.json"}}
        centre = RepairCentre(engine_provider=lambda: self.engine, probe=FakeProbe([tests()]), collector=self.collector,
                              platform="win32")
        plan = self.plan("restore_dhcp")
        outcome = centre.execute(plan, approved=True)
        operation = self.engine.run.call_args.args[1][0]
        self.assertEqual(operation.handler, "network.ipv4.v1")
        self.assertEqual(outcome["snapshot"], "recovery_x.json")
        self.assertEqual(outcome["result"], "Succeeded")

    def test_engine_rollback_is_reported_as_failure(self):
        self.engine.run.return_value = MagicMock(status="Recovered", transaction_id="GT-2", message="Rollback Successful")
        self.engine.details.return_value = {"transaction": {"snapshot": "s"}}
        centre = RepairCentre(engine_provider=lambda: self.engine, probe=FakeProbe([tests()]), collector=self.collector,
                              platform="win32")
        outcome = centre.execute(self.plan("restore_dhcp"), approved=True)
        self.assertEqual(outcome["result"], "Failed")
        self.assertEqual(outcome["rollback"]["status"], "Recovered")


class FakeNetworkBackend:
    def __init__(self):
        self.ipv4 = {"interface": WIFI, "name": "Wi-Fi", "dhcp": False,
                     "addresses": [{"address": "192.168.1.50", "prefix": 24}], "gateways": ["192.168.1.1"]}
        self.routes = {("0.0.0.0/0", "10.2.0.1"): {"exists": True, "metric": 5}}

    def ipv4_read(self, interface):
        return dict(self.ipv4)

    def ipv4_write(self, interface, state):
        from src.core.recovery.models import require_transaction
        require_transaction()
        self.ipv4 = {"interface": WIFI, "name": "Wi-Fi", "dhcp": state["dhcp"],
                     "addresses": [] if state["dhcp"] else state["addresses"],
                     "gateways": [] if state["dhcp"] else state["gateways"]}

    def route_read(self, target):
        return dict(self.routes.get((target["destination"], target["next_hop"]), {"exists": False}))

    def route_write(self, target, state):
        from src.core.recovery.models import require_transaction
        require_transaction()
        key = (target["destination"], target["next_hop"])
        if state.get("exists"):
            self.routes[key] = dict(state)
        else:
            self.routes.pop(key, None)


class NetworkHandlerTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.backend = FakeNetworkBackend()
        store = RecoveryStore(Path(temporary.name) / "r", key=b"n" * 32, identity="fixture", secure=False,
                              minimum_free_bytes=1024)
        watchdog = MagicMock()
        watchdog.expired.return_value = False
        self.engine = SecurityRecoveryEngine(store, {"network.ipv4.v1": IPv4ConfigHandler(self.backend),
                                                     "network.route.v1": RouteHandler(self.backend)},
                                             is_admin=lambda: True, approve=lambda preview: True, watchdog=watchdog,
                                             boot_id=lambda: 1)

    def test_static_to_dhcp_and_verified_rollback(self):
        from src.core.recovery.models import Operation
        result = self.engine.run("DHCP", [Operation("network.ipv4.v1", {"interface": WIFI}, {"dhcp": True})])
        self.assertEqual(result.status, "Completed")
        self.assertTrue(self.backend.ipv4["dhcp"])
        rollback = self.engine.rollback(result.transaction_id, confirmed=True)
        self.assertEqual(rollback.status, "Recovered")
        self.assertEqual(self.backend.ipv4["addresses"], [{"address": "192.168.1.50", "prefix": 24}])
        self.assertEqual(self.backend.ipv4["gateways"], ["192.168.1.1"])

    def test_route_removal_and_recreation(self):
        from src.core.recovery.models import Operation
        target = {"interface": VPN, "destination": "0.0.0.0/0", "next_hop": "10.2.0.1"}
        result = self.engine.run("Route", [Operation("network.route.v1", target, {"exists": False})])
        self.assertEqual(result.status, "Completed")
        self.assertNotIn(("0.0.0.0/0", "10.2.0.1"), self.backend.routes)
        self.assertEqual(self.engine.rollback(result.transaction_id, confirmed=True).status, "Recovered")
        self.assertEqual(self.backend.routes[("0.0.0.0/0", "10.2.0.1")], {"exists": True, "metric": 5})

    def test_route_must_exist_and_only_removal_allowed(self):
        from src.core.recovery.models import Operation
        with self.assertRaises(RecoveryError):
            self.engine.prepare("x", [Operation("network.route.v1", {"interface": VPN, "destination": "0.0.0.0/0",
                                                                     "next_hop": "10.9.9.9"}, {"exists": False})])
        with self.assertRaises(RecoveryError):
            self.engine.prepare("x", [Operation("network.route.v1", {"interface": VPN, "destination": "0.0.0.0/0",
                                                                     "next_hop": "10.2.0.1"}, {"exists": True})])

    def test_writes_refused_outside_transaction(self):
        with self.assertRaises(RecoveryError):
            self.backend.ipv4_write(WIFI, {"dhcp": True})
        with _mutation_scope():
            self.backend.ipv4_write(WIFI, {"dhcp": True})

    def test_static_validation(self):
        validate_static({"addresses": [{"address": "10.0.0.5", "prefix": 24}], "gateways": ["10.0.0.1"]})
        for bad in ({"addresses": [{"address": "10.0.0.5", "prefix": 24}], "gateways": ["10.1.0.1"]},
                    {"addresses": [{"address": "169.254.1.1", "prefix": 16}], "gateways": []},
                    {"addresses": [], "gateways": []}):
            with self.assertRaises(RecoveryError):
                validate_static(bad)

    def test_dhcp_to_static_is_partial(self):
        handler = IPv4ConfigHandler(self.backend)
        capability = handler.captured_capability({}, {"dhcp": False}, {"dhcp": True}, Capability.FULL)
        self.assertEqual(capability, Capability.PARTIAL)


if __name__ == "__main__":
    unittest.main()
