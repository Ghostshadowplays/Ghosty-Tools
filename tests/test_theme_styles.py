"""Theme styles (Ghosty / Professional / Hacker), Guide mode and the live dashboard readouts."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QThread, QTimer
from PyQt6.QtWidgets import QApplication

from src.gui.dashboard import NetworkCard, RingGauge, format_rate
from src.gui.guides import PAGE_GUIDES, guide_for
from src.gui.main_window import GhostyTool
from src.utils.theme_manager import ThemeManager


class ThemeStyleManagerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_default_style_is_balanced_and_existing_files_still_load(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "theme.json"
            path.write_text(json.dumps({"current_theme": "Neon Rose", "bg_intensity": 40}), encoding="utf-8")
            manager = ThemeManager(str(path))
            self.assertEqual(manager.style, "Ghosty")
            self.assertEqual(manager.current_theme, "Neon Rose")

    def test_style_switch_persists_and_picks_matching_colours(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "theme.json"
            manager = ThemeManager(str(path))
            self.assertTrue(manager.set_style("Hacker"))
            self.assertEqual(manager.current_theme, "Ghosty Hacker")
            reloaded = ThemeManager(str(path))
            self.assertEqual(reloaded.style, "Hacker")
            self.assertIn("Consolas", reloaded.get_stylesheet())
            self.assertFalse(reloaded.set_style("Unknown"))
            self.assertEqual(reloaded.style, "Hacker")

    def test_style_can_keep_custom_colours(self):
        with tempfile.TemporaryDirectory() as directory:
            manager = ThemeManager(str(Path(directory) / "theme.json"))
            manager.current_theme = "Custom"
            manager.set_style("Professional", use_palette=False)
            self.assertEqual(manager.current_theme, "Custom")

    def test_every_style_and_preset_builds_a_stylesheet(self):
        with tempfile.TemporaryDirectory() as directory:
            manager = ThemeManager(str(Path(directory) / "theme.json"))
            for style in ThemeManager.STYLES:
                manager.style = style
                for preset in list(ThemeManager.DEFAULT_THEMES) + ["Custom"]:
                    manager.current_theme = preset
                    sheet = manager.get_stylesheet()
                    self.assertIn("QFrame#DashboardHero", sheet)
                    self.assertIn("QFrame#GuideBanner", sheet)

    def test_rates_and_gauges(self):
        self.assertEqual(format_rate(0), "0 B/s")
        self.assertEqual(format_rate(2048), "2.0 KB/s")
        self.assertEqual(format_rate(5 * 1024 * 1024), "5.0 MB/s")
        gauge = RingGauge()
        gauge.set_value(150)
        self.assertEqual(gauge.value, 100)
        gauge.set_value(None)
        self.assertIsNone(gauge.value)
        card = NetworkCard()
        for _ in range(50):
            card.set_rates(1024, 512, True)
        self.assertEqual(len(card.graph.first), 40)
        self.assertIn("KB/s", card.down_label.text())
        card.set_rates(0, 0, False)
        self.assertEqual(card.status_line.label.text(), "Offline")
        card.resize(320, 200)
        self.assertFalse(card.grab().isNull())


class ThemeStyleWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.temp = tempfile.TemporaryDirectory()
        cls.environment = patch.dict(os.environ, {"APPDATA": cls.temp.name, "HOME": cls.temp.name})
        cls.environment.start()
        with (
            patch.object(QThread, "start"),
            patch.object(QTimer, "start"),
            patch.object(QTimer, "singleShot"),
            patch.object(GhostyTool, "init_tray"),
            patch.object(GhostyTool, "refresh_disk_list"),
            patch.object(GhostyTool, "_apply_windows_startup"),
            patch.object(GhostyTool, "_refresh_win_startup_status"),
        ):
            cls.window = GhostyTool()
        cls.window.resize(1240, 840)
        cls.window.show()
        cls.app.processEvents()

    @classmethod
    def tearDownClass(cls):
        cls.window._app_settings["minimize_to_tray"] = False
        with patch.object(cls.window, "clear_clipboard"):
            cls.window.close()
        cls.window.deleteLater()
        cls.app.processEvents()
        cls.environment.stop()
        cls.temp.cleanup()

    def test_every_page_has_a_guide(self):
        for button in self.window.nav_buttons:
            self.assertIn(button.text(), PAGE_GUIDES)
        self.assertEqual(guide_for("Not a page")[0], "Not a page")

    def test_guide_follows_the_open_page_and_both_switches_stay_in_sync(self):
        window = self.window
        window.set_guide_mode(True)
        for index, button in enumerate(window.nav_buttons):
            with patch.object(window, "check_tools_status"), patch.object(window, "scan_bloatware"), \
                 patch("src.gui.recovery_centre.RecoveryCentre.refresh"):
                window.switch_page(index)
            self.assertFalse(window.guide_banner.isHidden())
            self.assertEqual(window.guide_banner.title_label.text(), PAGE_GUIDES[button.text()][0])
            self.assertEqual(window.page_title.text(), button.text())
        window.guide_banner.hide_btn.click()
        self.assertTrue(window.guide_banner.isHidden())
        self.assertFalse(window.guide_switch.isChecked())
        self.assertFalse(window._s_guide_mode.isChecked())
        self.assertFalse(window._app_settings["guide_mode"])
        window.guide_switch.click()
        self.assertFalse(window.guide_banner.isHidden())
        self.assertTrue(window._s_guide_mode.isChecked())
        window.switch_page(0)

    def test_every_theme_is_one_click_in_settings_appearance(self):
        window = self.window
        self.assertGreaterEqual(len(ThemeManager.STYLES), 8)
        self.assertEqual(set(window._style_choices), set(ThemeManager.STYLES))
        for name, tile in window._style_choices.items():
            tile.click()
            self.assertEqual(window.theme_manager.style, name)
            self.assertEqual(window.theme_manager.current_theme, ThemeManager.STYLES[name]["palette"])
            self.assertTrue(tile.isChecked())
            self.assertEqual(sum(other.isChecked() for other in window._style_choices.values()), 1)
            self.assertFalse(window.grab().isNull())
        window._style_choices["Ghosty"].click()
        self.assertEqual(window.theme_manager.current_theme, "Ghost Mint")

    def test_theming_has_one_home(self):
        window = self.window
        self.assertFalse(hasattr(window, "style_combo"))
        self.assertIs(window.appearance_dialog.parentWidget(), window.appearance_card)
        window.appearance_btn.click()
        self.assertEqual(window.content_stack.currentIndex(), 17)
        self.assertFalse(window.appearance_dialog.isVisible())
        window.colour_options_btn.setChecked(True)
        self.assertTrue(window.appearance_dialog.isVisible())
        window.appearance_dialog.apply_preset("Neon Rose")
        self.assertEqual(window.theme_manager.current_theme, "Neon Rose")
        window.colour_options_btn.setChecked(False)
        window._style_choices["Ghosty"].click()
        window.switch_page(0)

    def test_live_usage_updates_cards_header_and_network(self):
        window = self.window
        window._net_sample = None
        window.update_system_usage()
        window._net_sample = (window._net_sample[0] - 2, window._net_sample[1] - 4096, window._net_sample[2] - 2048)
        window.update_system_usage()
        self.assertTrue(window.dashboard.cpu_card.value_label.text().endswith("%"))
        self.assertIsNotNone(window.dashboard.cpu_card.gauge.value)
        self.assertTrue(window.readout_cpu.text().startswith("CPU"))
        self.assertIn("B/s", window.readout_net.text())
        self.assertGreaterEqual(len(window.dashboard.net_card.graph.first), 1)
        self.assertNotEqual(window.readout_uptime.text(), "UP —")

    def test_dashboard_reflows_symmetrically(self):
        window = self.window
        window.switch_page(0)
        window.resize(960, 640)
        self.app.processEvents()
        self.assertEqual(window.dashboard._columns, 2)
        self.assertLessEqual(window.content_stack.width(), window.content_scroll.viewport().width())
        window.resize(1440, 900)
        self.app.processEvents()
        self.assertEqual(window.dashboard._columns, 3)
        window.resize(1240, 840)


if __name__ == "__main__":
    unittest.main()
