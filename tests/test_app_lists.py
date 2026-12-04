import json
import os
import tempfile
import unittest
from datetime import date

from src.core import app_lists as al


class NameTests(unittest.TestCase):
    def test_friendly_names(self):
        cases = {"Valve.Steam": "Steam", "Git.Git": "Git", "Python.Python.3.12": "Python 3.12",
                 "GitHub.cli": "GitHub cli", "GOG.Galaxy": "GOG Galaxy", "Corsair.iCUE.5": "iCUE 5",
                 "XP8BT8DW290MPQ": "Microsoft Store app (XP8BT8DW290MPQ)", "single": "single"}
        for identifier, expected in cases.items():
            self.assertEqual(al.friendly_name(identifier), expected, identifier)

    def test_catalogue_name_wins(self):
        self.assertEqual(al.friendly_name("Brave.Brave", {"brave.brave": "Brave Browser"}), "Brave Browser")


class BuildTests(unittest.TestCase):
    def test_support_packages_left_out_and_sorted(self):
        ids = ["Valve.Steam", "Microsoft.VCRedist.2015+.x64", "Microsoft.DotNet.DesktopRuntime.8", "7zip.7zip",
               "Microsoft.VisualStudioCode", "Microsoft.Edge", "Ghostshadowplays.GhostyTools", "valve.steam",
               "bad id!"]
        apps, skipped = al.build_list(ids)
        self.assertEqual([a["id"] for a in apps], ["7zip.7zip", "Valve.Steam", "Microsoft.VisualStudioCode"])
        self.assertEqual(skipped, 4)
        self.assertTrue(all(a["source"] == "winget" for a in apps))


class FileTests(unittest.TestCase):
    def test_round_trip(self):
        apps, _ = al.build_list(["Valve.Steam", "Discord.Discord"])
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "apps.json")
            al.save(path, apps)
            with open(path, encoding="utf-8") as handle:
                self.assertEqual(json.load(handle)["format"], "ghosty-apps")
            self.assertEqual(al.load(path), apps)

    def test_reads_winget_export(self):
        text = json.dumps({"Sources": [{"Packages": [{"PackageIdentifier": "Valve.Steam"},
                                                      {"PackageIdentifier": "Valve.Steam"},
                                                      {"PackageIdentifier": "Git.Git"}]}]})
        self.assertEqual([a["id"] for a in al.parse(text)], ["Valve.Steam", "Git.Git"])

    def test_unsafe_ids_and_sources_are_dropped(self):
        text = al.to_json([{"id": "Valve.Steam", "name": "Steam", "source": "winget"},
                           {"id": "x; rm -rf /", "name": "Evil", "source": "winget"},
                           {"id": "--force", "name": "Flag", "source": "winget"},
                           {"id": "Good.App", "name": "Shell", "source": "powershell"}], date(2026, 12, 4))
        self.assertEqual([a["id"] for a in al.parse(text)], ["Valve.Steam"])

    def test_plain_messages_for_bad_files(self):
        for text in ("not json", "[]", json.dumps({"hello": 1}), al.to_json([])):
            with self.assertRaises(al.AppListError):
                al.parse(text)

    def test_too_big_file_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "big.json")
            with open(path, "wb") as handle:
                handle.write(b" " * (al.MAX_FILE_BYTES + 10))
            with self.assertRaises(al.AppListError):
                al.load(path)

    def test_missing_names_get_friendly_ones(self):
        text = json.dumps({"format": "ghosty-apps", "apps": [{"id": "Valve.Steam"}]})
        self.assertEqual(al.parse(text)[0]["name"], "Steam")


class ResolveTests(unittest.TestCase):
    CATALOGUE = {"brave": "Brave.Brave", "notepadpp": None}

    def test_windows(self):
        apps = [{"id": "Valve.Steam", "name": "Steam", "source": "winget"},
                {"id": "brave", "name": "Brave", "source": "catalog"},
                {"id": "notepadpp", "name": "Notepad++", "source": "catalog"}]
        resolved = al.resolve(apps, self.CATALOGUE, windows=True)
        self.assertEqual([a["install_id"] for a in resolved], ["Valve.Steam", "Brave.Brave", None])
        self.assertEqual(resolved[2]["reason"], "Not available here")

    def test_linux_only_installs_catalogue_apps(self):
        apps = [{"id": "Valve.Steam", "name": "Steam", "source": "winget"},
                {"id": "brave", "name": "Brave", "source": "catalog"}]
        resolved = al.resolve(apps, self.CATALOGUE, windows=False)
        self.assertEqual(resolved[0]["reason"], "Windows only")
        self.assertEqual(resolved[1]["install_id"], "brave")


class DialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_installed_apps_are_skipped_and_sink(self):
        from src.gui.app_lists_view import AppListDialog
        apps = [{"id": "A.A", "name": "A", "source": "winget", "install_id": "A.A"},
                {"id": "B.B", "name": "B", "source": "winget", "install_id": "B.B"},
                {"id": "C.C", "name": "C", "source": "winget", "install_id": None, "reason": "Not available here"}]
        dialog = AppListDialog(apps, "install")
        self.assertEqual(dialog.go.text(), "Install 2 apps")
        dialog.mark_installed({"a.a"})
        self.assertEqual([app["id"] for app in dialog.selected()], ["B.B"])
        self.assertTrue(dialog.list.item(0).text().startswith("B"))
        self.assertEqual(dialog.go.text(), "Install 1 app")
        self.assertIn("2 apps in the list will be skipped", dialog.status.text())

    def test_save_mode_search_and_select_none(self):
        from src.gui.app_lists_view import AppListDialog
        apps, _ = al.build_list(["Valve.Steam", "Discord.Discord", "Git.Git"])
        dialog = AppListDialog(apps, "save")
        self.assertEqual(dialog.go.text(), "Save 3 apps…")
        dialog.search.setText("ste")
        dialog._tick_all(False)  # only the visible row is unticked
        self.assertEqual(sorted(app["id"] for app in dialog.selected()), ["Discord.Discord", "Git.Git"])


if __name__ == "__main__":
    unittest.main()
