import subprocess
import unittest
from types import SimpleNamespace
from unittest import mock
from urllib.parse import urlsplit

from src.core import support_handoff as sh


class TestDeviceModel(unittest.TestCase):
    def fake_run(self, stdout):
        return lambda *a, **k: SimpleNamespace(stdout=stdout, returncode=0)

    @mock.patch("platform.system", return_value="Windows")
    def test_windows_maker_and_model(self, _):
        self.assertEqual(sh.device_model(self.fake_run("Dell Inc.|XPS 15 9510\r\n")), "Dell Inc. XPS 15 9510")

    @mock.patch("platform.system", return_value="Windows")
    def test_model_already_starts_with_maker(self, _):
        self.assertEqual(sh.device_model(self.fake_run("LENOVO|LENOVO ThinkPad T14")), "LENOVO ThinkPad T14")

    @mock.patch("platform.system", return_value="Windows")
    def test_oem_placeholders_are_dropped(self, _):
        self.assertEqual(sh.device_model(self.fake_run("System manufacturer|System Product Name")), "")
        self.assertEqual(sh.device_model(self.fake_run("ASUS|To Be Filled By O.E.M.")), "ASUS")

    @mock.patch("platform.system", return_value="Windows")
    def test_custom_pc_falls_back_to_motherboard(self, _):
        self.assertEqual(sh.device_model(self.fake_run("ASUS|System Product Name|ASUSTeK COMPUTER INC.|ROG STRIX B550-F GAMING")),
                         "Custom PC - ASUSTeK COMPUTER INC. ROG STRIX B550-F GAMING motherboard")

    @mock.patch("platform.system", return_value="Windows")
    def test_failure_returns_empty(self, _):
        def boom(*a, **k):
            raise subprocess.TimeoutExpired("powershell", 15)
        self.assertEqual(sh.device_model(boom), "")


class TestIssuesAndPayload(unittest.TestCase):
    def test_detect_issues(self):
        issues = sh.detect_issues(
            security_results=[("Firewall is off", "High"), ("Old browser", "Low"), ("No antivirus", "Critical")],
            disks=[("C:\\", 94.2), ("D:\\", 40)],
            diagnostics=[{"name": "Config", "status": "OK", "message": "fine"},
                         {"name": "Logs", "status": "FAIL", "message": "folder not writable"}],
            memory_percent=95)
        self.assertEqual(issues, [
            "Security (high): Firewall is off", "Security (critical): No antivirus",
            "Drive C:\\ is 94% full", "Self-check Logs: folder not writable", "Memory is 95% used"])
        self.assertEqual(sh.detect_issues(), [])

    def test_round_trip_keeps_unicode(self):
        payload = sh.build_payload(name="Zoë O'Brien", phone="07700 900123", email="zoe@example.com",
                                   problem="Won't boot — beeps 3 times", device="HP Pavilion",
                                   issues=["Drive C:\\ is 95% full"], tool_version="8.0.22")
        url = sh.handoff_url(payload)
        parts = urlsplit(url)
        self.assertEqual(parts.scheme + "://" + parts.netloc + parts.path, sh.INTAKE_URL)
        self.assertEqual(parts.query, "")                       # nothing personal in the part servers see
        self.assertTrue(parts.fragment.startswith("ghosty="))
        token = parts.fragment[len("ghosty="):]
        self.assertRegex(token, r"^[A-Za-z0-9_-]+$")            # URL-safe, no padding
        self.assertEqual(sh.decode_payload(token), payload)
        self.assertEqual(payload["services"], [sh.SERVICE_DIAGNOSTICS])
        self.assertEqual(payload["v"], 1)

    def test_payload_is_capped_to_keep_link_short(self):
        payload = sh.build_payload(name="n" * 500, problem="p" * 5000, issues=["i" * 400] * 30, specs="s" * 900)
        self.assertEqual(len(payload["name"]), 120)
        self.assertEqual(len(payload["problem"]), sh.MAX_TEXT)
        self.assertEqual(len(payload["issues"]), sh.MAX_ISSUES)
        self.assertLess(len(sh.handoff_url(payload)), 6000)

    def test_support_block(self):
        block = sh.support_block("Dell XPS", "Windows 11", ["Drive C:\\ is 95% full"])
        self.assertEqual(block[0], "[SUPPORT REQUEST]")
        self.assertIn("  Device Model : Dell XPS", block)
        self.assertIn("    - Drive C:\\ is 95% full", block)
        self.assertIn("    - None found", sh.support_block())


if __name__ == "__main__":
    unittest.main()
