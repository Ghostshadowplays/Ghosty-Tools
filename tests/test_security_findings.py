import unittest

from src.core.security_findings import SEVERITIES, describe, finding_from_result, findings_from_report, summary


class SecurityFindingTests(unittest.TestCase):
    def test_every_finding_has_required_fields(self):
        report = [("Firewall Disabled on some profiles", "Critical", "enable_firewall"),
                  ("SMBv1 Enabled (Security Risk)", "High", "disable_smbv1"),
                  ("BitLocker Not Active on System Drive", "Medium", None),
                  ("Firewall Enabled on all profiles", "Low", None)]
        for finding in findings_from_report(report):
            self.assertIn(finding.severity, SEVERITIES)
            for field in ("name", "explanation", "detected", "recommendation"):
                self.assertTrue(getattr(finding, field), field)
            self.assertIsInstance(finding.can_resolve, bool)
            self.assertTrue(finding.reversible)

    def test_passing_checks_are_informational_not_vulnerabilities(self):
        finding = finding_from_result(("UAC Enabled", "Low", None))
        self.assertEqual(finding.severity, "Informational")
        self.assertEqual(finding.status, "pass")
        self.assertFalse(finding.is_vulnerability)

    def test_failed_checks_are_unavailable_not_vulnerabilities(self):
        finding = finding_from_result(("Error checking Defender", "Medium", None))
        self.assertEqual(finding.status, "unavailable")
        self.assertEqual(finding.severity, "Informational")
        self.assertFalse(finding.is_vulnerability)

    def test_rdp_disabled_does_not_offer_to_enable_it(self):
        finding = finding_from_result(("Remote Desktop (RDP) is Disabled", "Low", "enable_rdp"))
        self.assertIsNone(finding.action_key)
        self.assertFalse(finding.can_resolve)

    def test_resolution_and_reversibility(self):
        firewall = finding_from_result(("Firewall Disabled on some profiles", "Critical", "enable_firewall"))
        self.assertTrue(firewall.can_resolve)
        self.assertEqual(firewall.reversible, "Fully Recoverable")
        smb = finding_from_result(("SMBv1 Enabled (Security Risk)", "High", "disable_smbv1"))
        self.assertEqual(smb.reversible, "Partially Recoverable")
        self.assertIn("not fully reversible", describe(smb))
        linux = finding_from_result(("Firewall Disabled on some profiles", "Critical", "enable_firewall"), "linux")
        self.assertFalse(linux.can_resolve)

    def test_duplicates_removed_and_sorted_by_severity(self):
        report = [("BitLocker Not Active on System Drive", "Medium", None),
                  ("Guest Account is Enabled", "High", "disable_guest"),
                  ("Guest Account is Enabled", "High", "disable_guest")]
        findings = findings_from_report(report)
        self.assertEqual([f.name for f in findings], ["Guest Account is Enabled", "BitLocker Not Active on System Drive"])
        counts = summary(findings)
        self.assertEqual(counts["vulnerabilities"]["High"], 1)
        self.assertEqual(counts["vulnerabilities"]["Medium"], 1)

    def test_legacy_two_tuple_supported(self):
        finding = finding_from_result(("Some new check result", "High"))
        self.assertEqual(finding.severity, "High")
        self.assertIsNone(finding.action_key)



class UrgencyColourTests(unittest.TestCase):
    def test_traffic_light_levels(self):
        from src.core.security_findings import Finding
        def make(status, severity):
            return Finding("x", severity, "", "", "", "", status=status)
        self.assertEqual(make("issue", "Critical").urgency, "red")
        self.assertEqual(make("issue", "High").urgency, "red")
        self.assertEqual(make("issue", "Medium").urgency, "amber")
        self.assertEqual(make("issue", "Low").urgency, "amber")
        self.assertEqual(make("issue", "Informational").urgency, "green")
        self.assertEqual(make("pass", "Informational").urgency, "green")
        self.assertEqual(make("unavailable", "Informational").urgency, "grey")

if __name__ == "__main__":
    unittest.main()
