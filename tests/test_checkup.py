import os
import tempfile
import time
import unittest
from datetime import datetime
from unittest.mock import patch

from src.core import checkup

GB = 1024 ** 3


def disk(free_pct, total=500 * GB):
    free = total * free_pct / 100
    return {"total": total, "used": total - free, "free": free, "percent": 100 - free_pct}


def finding(name, urgency):
    return {"name": name, "urgency": urgency}


HEALTHY = {"platform": "win32", "security": [finding("Firewall", "green")], "disk": disk(50),
           "junk_bytes": 100 * 1024 ** 2, "memory_percent": 40, "reboot_pending": False, "update_days": 3,
           "drives": [{"name": "SSD", "status": "Healthy"}], "app_update": False}


def by_key(items):
    return {item["key"]: item for item in items}


class EvaluateTests(unittest.TestCase):
    def test_healthy_pc_is_all_green(self):
        items = checkup.evaluate(HEALTHY)
        self.assertTrue(all(item["level"] == "green" for item in items))
        self.assertEqual(checkup.headline(items), ("green", "Everything looks good. Nothing needs doing."))
        self.assertTrue(all(item["action"] is None for item in items))

    def test_problems_come_first_with_a_fix_button(self):
        facts = dict(HEALTHY, disk=disk(6), security=[finding("Real-time protection off", "red"),
                                                      finding("BitLocker off", "amber")])
        items = checkup.evaluate(facts)
        self.assertEqual([items[0]["level"], items[1]["level"]], ["red", "red"])
        self.assertEqual(by_key(items)["disk"]["action"], "cleanup")
        self.assertIn("Real-time protection off", by_key(items)["security"]["detail"])
        self.assertEqual(checkup.headline(items)[0], "red")

    def test_disk_thresholds(self):
        self.assertEqual(by_key(checkup.evaluate(dict(HEALTHY, disk=disk(9))))["disk"]["level"], "red")
        self.assertEqual(by_key(checkup.evaluate(dict(HEALTHY, disk=disk(15))))["disk"]["level"], "amber")
        self.assertEqual(by_key(checkup.evaluate(dict(HEALTHY, disk=disk(25))))["disk"]["level"], "green")

    def test_disk_fix_on_linux_is_maintenance(self):
        item = by_key(checkup.evaluate(dict(HEALTHY, platform="linux", disk=disk(5))))["disk"]
        self.assertEqual(item["action"], "maintenance")

    def test_junk_updates_memory_drives_reboot(self):
        facts = dict(HEALTHY, junk_bytes=3 * GB, update_days=70, memory_percent=91, reboot_pending=True,
                     drives=[{"name": "Old HDD", "status": "Warning"}, {"name": "SSD", "status": "Healthy"}],
                     app_update=True)
        items = by_key(checkup.evaluate(facts))
        self.assertEqual((items["junk"]["level"], items["junk"]["action"]), ("amber", "quick_cleanup"))
        self.assertIn("3.0 GB", items["junk"]["title"])
        self.assertEqual(items["updates"]["level"], "red")
        self.assertEqual(items["memory"]["level"], "amber")
        self.assertEqual(items["reboot"]["level"], "amber")
        self.assertEqual(items["drives"]["level"], "red")
        self.assertIn("Old HDD (Warning)", items["drives"]["detail"])
        self.assertNotIn("SSD", items["drives"]["detail"])
        self.assertEqual(items["app"]["action"], "app_update")

    def test_update_wording(self):
        self.assertEqual(by_key(checkup.evaluate(dict(HEALTHY, update_days=0)))["updates"]["detail"],
                         "Last update installed today.")
        self.assertEqual(by_key(checkup.evaluate(dict(HEALTHY, update_days=1)))["updates"]["detail"],
                         "Last update installed 1 day ago.")
        self.assertEqual(by_key(checkup.evaluate(dict(HEALTHY, update_days=40)))["updates"]["level"], "amber")

    def test_unreadable_facts_are_left_out_but_security_says_so(self):
        items = by_key(checkup.evaluate({"platform": "win32", "security": None, "disk": None}))
        self.assertEqual(list(items), ["security"])
        self.assertEqual(items["security"]["level"], "grey")
        self.assertEqual(items["security"]["action"], "security")

    def test_headline_counts(self):
        items = checkup.evaluate(dict(HEALTHY, memory_percent=90, reboot_pending=True))
        self.assertEqual(checkup.headline(items),
                         ("amber", "Your PC is in good shape. 2 things are worth a look."))
        items = checkup.evaluate(dict(HEALTHY, reboot_pending=True))
        self.assertEqual(checkup.headline(items)[1], "Your PC is in good shape. 1 thing is worth a look.")


class GatherTests(unittest.TestCase):
    def test_a_failing_check_does_not_stop_the_rest(self):
        def boom():
            raise RuntimeError("no")
        with patch.object(checkup, "security_report", boom), \
                patch.object(checkup, "junk_bytes", lambda admin: 5), \
                patch.object(checkup, "days_since_windows_update", lambda: 4), \
                patch.object(checkup, "drive_health", lambda: []), \
                patch.object(checkup, "reboot_pending", lambda: False):
            seen = []
            facts = checkup.gather(admin=False, app_update=None, progress=seen.append)
        self.assertIsNone(facts["security"])
        self.assertEqual((facts["junk_bytes"], facts["update_days"]), (5, 4))
        self.assertIn("percent", facts["disk"])
        self.assertEqual(len(seen), 7)

    @unittest.skipUnless(os.name == "nt", "Quick Cleanup areas are Windows-only")
    def test_junk_counts_only_old_files_quick_cleanup_would_remove(self):
        with tempfile.TemporaryDirectory() as root:
            old, new = os.path.join(root, "old.tmp"), os.path.join(root, "new.tmp")
            for path, size in ((old, 1000), (new, 500)):
                with open(path, "wb") as handle:
                    handle.write(b"x" * size)
            two_days_ago = time.time() - 2 * 86400
            os.utime(old, (two_days_ago, two_days_ago))
            areas = [("Temp", root, 86400, False), ("Admin only", root, 0, True)]
            with patch("src.core.cleanup_engine.CleanupEngine.quick_cleanup_areas", lambda self, admin: areas):
                self.assertEqual(checkup.junk_bytes(admin=False), 1000)
                self.assertEqual(checkup.junk_bytes(admin=True), 1000 + 1500)


class SaveTests(unittest.TestCase):
    def test_round_trip_and_when_text(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "c.json")
            items = checkup.evaluate(HEALTHY)
            checkup.save(items, datetime(2026, 12, 4, 14, 5), path)
            data = checkup.load(path)
        self.assertEqual(data["items"], items)
        now = datetime(2026, 12, 4, 18, 0)
        self.assertEqual(checkup.when_text(data["time"], now), "today at 14:05")
        self.assertEqual(checkup.when_text(data["time"], datetime(2026, 12, 5, 9)), "yesterday at 14:05")
        self.assertEqual(checkup.when_text(data["time"], datetime(2026, 12, 9, 9)), "5 days ago")

    def test_broken_file_loads_as_none(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "c.json")
            with open(path, "w") as handle:
                handle.write("{not json")
            self.assertIsNone(checkup.load(path))
            self.assertIsNone(checkup.load(os.path.join(folder, "missing.json")))


if __name__ == "__main__":
    unittest.main()
