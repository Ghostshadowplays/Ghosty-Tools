"""IP/provider failure and cache tests use simulated HTTPS responses only."""

import json
import unittest
from unittest.mock import MagicMock, patch

import requests

from src.core.ip_intelligence import IpIntelligence, local_address, public_address
from src.core.network_tools import NetworkTools
from src.core.workers import NetworkWorker


class Response:
    def __init__(self, value=None, *, status=200, raw=None):
        self.status_code = status
        self.payload = raw if raw is not None else json.dumps(value).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def iter_content(self, chunk_size):
        yield self.payload


class Session:
    def __init__(self):
        self.headers = {}
        self.replies = []
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if not self.replies:
            raise AssertionError("Unexpected provider request: " + url)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def whois(address="8.8.8.8"):
    return Response({"success": True, "ip": address, "connection": {"isp": "Fixture ISP"},
                     "city": "Fixture City", "region": "Fixture Region", "country": "Fixture Country"})


def ipapi(address="8.8.8.8"):
    return Response({"ip": address, "org": "Backup ISP", "city": "Backup City", "region": "Backup Region", "country_name": "Backup Country"})


class IpIntelligenceTests(unittest.TestCase):
    def setUp(self):
        self.session = Session()
        self.now = 0
        self.client = IpIntelligence(session_factory=lambda: self.session, clock=lambda: self.now,
            wall_clock=lambda: 1800000000, local_reader=lambda: "192.168.1.10")

    def test_primary_lookup_returns_public_ip_isp_and_location(self):
        self.session.replies = [Response({"ip": "8.8.8.8"}), whois()]
        data = self.client.lookup()
        self.assertEqual(data["status"], "complete")
        self.assertEqual(data["local_ip"], "192.168.1.10")
        self.assertEqual(data["public_ip"], "8.8.8.8")
        self.assertEqual(data["isp"], "Fixture ISP")
        self.assertEqual(data["location"], "Fixture City, Fixture Region, Fixture Country")
        self.assertIn("https://ipwho.is/8.8.8.8", self.session.calls[1][0])

    def test_ipv6_public_address_is_used_consistently_for_geolocation(self):
        address = "2606:4700:4700::1111"
        self.session.replies = [Response({"ip": address}), whois(address)]
        data = self.client.lookup()
        self.assertEqual(data["status"], "complete")
        self.assertEqual(data["public_ip"], address)
        self.assertIn(address, self.session.calls[1][0])

    def test_rate_limited_geolocation_provider_uses_independent_fallback(self):
        self.session.replies = [Response({"ip": "8.8.8.8"}), Response(status=429), ipapi()]
        data = self.client.lookup()
        self.assertEqual(data["status"], "complete")
        self.assertEqual(data["isp"], "Backup ISP")
        self.assertIn("ipwho.is: rate limited", data["errors"])

    def test_ip_resolver_timeout_uses_backup_and_still_fetches_metadata(self):
        self.session.replies = [requests.Timeout("fixture timeout"), Response(raw=b"8.8.8.8\n"), whois()]
        data = self.client.lookup()
        self.assertEqual(data["public_ip"], "8.8.8.8")
        self.assertEqual(data["status"], "complete")
        self.assertEqual(self.session.calls[1][0], "https://checkip.amazonaws.com/")

    def test_combined_provider_can_resolve_public_ip_when_both_ip_services_fail(self):
        self.session.replies = [Response(status=503), Response(status=429), whois()]
        data = self.client.lookup()
        self.assertEqual(data["status"], "complete")
        self.assertEqual(self.session.calls[2][0], "https://ipwho.is/")

    def test_geolocation_failure_preserves_fresh_public_and_local_ip(self):
        self.session.replies = [Response({"ip": "8.8.8.8"}), requests.Timeout(), Response(status=429)]
        data = self.client.lookup()
        self.assertEqual(data["status"], "partial")
        self.assertEqual(data["public_ip"], "8.8.8.8")
        self.assertEqual(data["local_ip"], "192.168.1.10")
        self.assertEqual(data["isp"], "Unavailable")
        self.assertIn("temporarily unavailable", data["message"])

    def test_offline_results_keep_local_ip_and_explain_the_failure(self):
        self.session.replies = [requests.ConnectionError("fixture offline")] * 4
        data = self.client.lookup()
        self.assertEqual(data["status"], "unavailable")
        self.assertEqual(data["local_ip"], "192.168.1.10")
        self.assertEqual(data["public_ip"], "Unavailable")
        self.assertTrue(data["message"])

    def test_recent_metadata_is_cached_but_public_ip_is_always_checked_again(self):
        self.session.replies = [Response({"ip": "8.8.8.8"}), whois(), Response({"ip": "8.8.8.8"})]
        first = self.client.lookup()
        self.now += 30
        second = self.client.lookup()
        self.assertEqual(len(self.session.calls), 3)
        self.assertTrue(second["metadata_cached"])
        self.assertEqual(second["metadata_checked_at"], first["metadata_checked_at"])

    def test_vpn_or_public_address_change_never_reuses_previous_isp_location(self):
        self.session.replies = [Response({"ip": "8.8.8.8"}), whois(), Response({"ip": "1.1.1.1"}), Response(status=429), Response(status=503)]
        self.client.lookup()
        data = self.client.lookup()
        self.assertEqual(data["public_ip"], "1.1.1.1")
        self.assertFalse(data["metadata_cached"])
        self.assertEqual(data["isp"], "Unavailable")

    def test_expired_same_address_metadata_can_be_shown_with_an_explicit_cached_notice(self):
        self.session.replies = [Response({"ip": "8.8.8.8"}), whois(), Response({"ip": "8.8.8.8"}), Response(status=429), Response(status=503)]
        self.client.lookup()
        self.now += 301
        data = self.client.lookup()
        self.assertTrue(data["metadata_cached"])
        self.assertIn("last verified", data["message"])
        self.assertEqual(data["isp"], "Fixture ISP")

    def test_a_failed_public_lookup_never_presents_an_old_ip_as_current(self):
        self.session.replies = [Response({"ip": "8.8.8.8"}), whois()] + [Response(status=503)] * 4
        self.client.lookup()
        data = self.client.lookup()
        self.assertEqual(data["public_ip"], "Unavailable")
        self.assertFalse(data["metadata_cached"])

    def test_metadata_for_a_different_address_is_rejected(self):
        self.session.replies = [Response({"ip": "8.8.8.8"}), whois("1.1.1.1"), ipapi()]
        data = self.client.lookup()
        self.assertEqual(data["isp"], "Backup ISP")
        self.assertIn("ipwho.is: address could not be verified", data["errors"])

    def test_invalid_json_and_api_error_payloads_trigger_fallback(self):
        for invalid in (Response(raw=b"<html>Unavailable</html>"), Response({"success": False, "message": "fixture error"}),
                        Response({"error": True, "reason": "fixture error"}), Response(["unexpected array"]), Response(raw=b"x" * 65537)):
            self.session.replies = [Response({"ip": "8.8.8.8"}), invalid, ipapi()]
            self.client.cached_ip = ""
            with self.subTest(payload=type(invalid).__name__):
                self.assertEqual(self.client.lookup()["isp"], "Backup ISP")

    def test_public_address_validation_supports_ipv6_and_rejects_non_public_values(self):
        for value in ("192.168.1.2", "127.0.0.1", "224.0.0.1", "::1", "fc00::1", "not an ip", None, "8.8.8.8/extra", "2606:4700:4700::1111%eth0"):
            self.assertIsNone(public_address(value))
        self.assertEqual(public_address("2606:4700:4700::1111"), "2606:4700:4700::1111")
        self.assertEqual(public_address("::ffff:8.8.8.8"), "8.8.8.8")

    def test_tls_and_proxy_failures_do_not_bypass_security_or_leak_details(self):
        self.session.replies = [requests.exceptions.SSLError("sensitive fixture content"),
            requests.exceptions.ProxyError("sensitive fixture credentials"), whois()]
        data = self.client.lookup()
        self.assertEqual(data["status"], "complete")
        self.assertNotIn("sensitive fixture", str(data))
        for url, options in self.session.calls:
            self.assertTrue(url.startswith("https://"))
            self.assertNotEqual(options.get("verify"), False)
            self.assertNotIn("proxies", options)
            self.assertFalse(options["allow_redirects"])

    def test_lookup_budget_stops_additional_network_requests(self):
        client = self.client

        class LateResponse(Response):
            def iter_content(self, chunk_size):
                client.clock = lambda: 100
                yield from super().iter_content(chunk_size)

        self.session.replies = [LateResponse({"ip": "8.8.8.8"})]
        data = self.client.lookup()
        self.assertEqual(len(self.session.calls), 1)
        self.assertEqual(data["status"], "unavailable")

    def test_local_socket_handles_are_closed_after_failed_route_probes(self):
        probe = MagicMock()
        probe.__enter__.return_value.connect.side_effect = OSError("Fixture no route")
        with (patch("src.core.ip_intelligence.socket.socket", return_value=probe),
              patch("src.core.ip_intelligence.psutil.net_if_stats", return_value={}),
              patch("src.core.ip_intelligence.psutil.net_if_addrs", return_value={})):
            self.assertEqual(local_address(), "Unavailable")
        self.assertEqual(probe.__exit__.call_count, 2)

    def test_existing_network_tools_api_delegates_to_shared_lookup(self):
        with patch("src.core.ip_intelligence.get_ip_intelligence", return_value={"public_ip": "fixture"}) as lookup:
            self.assertEqual(NetworkTools.get_ip_intelligence(), {"public_ip": "fixture"})
        lookup.assert_called_once()

    def test_worker_still_emits_a_result_when_the_lookup_raises_unexpectedly(self):
        result = []
        worker = NetworkWorker(task="ip")
        worker.finished.connect(result.append)
        with (patch.object(NetworkTools, "get_ip_intelligence", side_effect=RuntimeError("Fixture failure")),
              self.assertLogs("src.core.workers", level="ERROR") as logged):
            worker.run()
        self.assertEqual(result[0]["task"], "ip")
        self.assertEqual(result[0]["error"], "Fixture failure")
        self.assertNotIn("Fixture failure", "\n".join(logged.output))
