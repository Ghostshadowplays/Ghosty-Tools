import unittest

from src.core.health_score import HealthScorer, calculate, explanation


class HealthScoreTests(unittest.TestCase):
    def test_healthy_system_scores_100(self):
        result = calculate(cpu_average=10, ram=40, disk_percent=50, reboot_pending=False, app_update=False,
                           security_findings=[])
        self.assertEqual(result["score"], 100)
        self.assertEqual(result["status"], "Excellent")
        self.assertEqual(result["excluded"], [])

    def test_unscanned_security_is_excluded_not_guessed(self):
        result = calculate(cpu_average=10, ram=40, disk_percent=50, reboot_pending=False, app_update=False)
        self.assertIn("Security", result["excluded"])
        self.assertEqual(result["score"], 100)
        security = next(row for row in result["categories"] if row["name"] == "Security")
        self.assertIsNone(security["score"])

    def test_duplicate_findings_count_once(self):
        finding = {"name": "Guest Account is Enabled", "severity": "High", "status": "issue", "check": "guest",
                   "recommendation": "Disable it"}
        once = calculate(security_findings=[finding])
        twice = calculate(security_findings=[finding, dict(finding)])
        self.assertEqual(once["score"], twice["score"])
        security = next(row for row in twice["categories"] if row["name"] == "Security")
        self.assertEqual(security["score"], 75)
        self.assertEqual(len(security["deductions"]), 1)

    def test_passing_and_unavailable_checks_never_deduct(self):
        findings = [{"name": "UAC Enabled", "severity": "Informational", "status": "pass"},
                    {"name": "Error checking Defender", "severity": "Informational", "status": "unavailable"},
                    {"name": "legacy", "severity": "Medium", "status": "pass"}]
        result = calculate(security_findings=findings)
        security = next(row for row in result["categories"] if row["name"] == "Security")
        self.assertEqual(security["score"], 100)

    def test_momentary_cpu_spike_does_not_drop_score(self):
        scorer = HealthScorer()
        for _ in range(9):
            scorer.calculate(cpu=5, ram=30, disk_percent=40, reboot_pending=False)
        spike = scorer.calculate(cpu=100, ram=30, disk_percent=40, reboot_pending=False)
        self.assertEqual(spike["score"], 100)
        for _ in range(10):
            sustained = scorer.calculate(cpu=98, ram=30, disk_percent=40, reboot_pending=False)
        self.assertLess(sustained["score"], 100)

    def test_categories_are_distinct_and_weighted(self):
        result = calculate(cpu_average=10, ram=95, disk_percent=97, reboot_pending=True, app_update=True,
                           security_findings=[{"name": "Firewall Disabled", "severity": "Critical", "status": "issue"}])
        scores = {row["name"]: row["score"] for row in result["categories"]}
        self.assertEqual(scores, {"Security": 60, "Performance": 60, "Hardware & Storage": 40, "Maintenance": 55})
        self.assertEqual(result["score"], round((60 * 35 + 60 * 25 + 40 * 20 + 55 * 20) / 100))
        text = explanation(result)
        self.assertIn("Recommendation", text)
        self.assertIn("weight 35%", text)

    def test_nothing_assessed(self):
        result = calculate()
        self.assertIsNone(result["score"])
        self.assertEqual(result["status"], "Not assessed")


if __name__ == "__main__":
    unittest.main()
