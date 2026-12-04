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
            path.write_text(json.dumps({"current_theme": "Ocean", "style": "Hacker"}), encoding="utf-8")
            manager.load_settings()  # a style from the earlier build falls back safely
            self.assertEqual(manager.style, "Ghosty")
            self.assertIn("background", manager.get_theme_colors())

    def test_ui_style_and_colour_theme_are_independent_and_persist(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "theme.json"
            manager = ThemeManager(str(path))
            self.assertEqual(manager.style, "Ghosty")
            self.assertEqual(manager.current_theme, "Ghosty Neon")
            manager.set_theme("Deep Ocean")
            self.assertTrue(manager.set_style("Professional"))
            self.assertEqual(manager.current_theme, "Deep Ocean")
            reloaded = ThemeManager(str(path))
            self.assertEqual(reloaded.style, "Professional")
            self.assertEqual(reloaded.current_theme, "Deep Ocean")
            self.assertNotIn("QWidget#RightPanel {{ background: transparent", reloaded.get_stylesheet())
            self.assertFalse(reloaded.set_style("Unknown"))
            self.assertEqual(reloaded.style, "Professional")
            reloaded.set_style("Ghosty")
            self.assertIn("QWidget#RightPanel { background: transparent; }", reloaded.get_stylesheet())
            self.assertEqual(set(ThemeManager.STYLES), {"Ghosty", "Professional"})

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
        self.assertFalse(window._s_guide_mode.isChecked())
        self.assertFalse(window._app_settings["guide_mode"])
        window._s_guide_mode.click()
        self.assertFalse(window.guide_banner.isHidden())
        self.assertTrue(window._s_guide_mode.isChecked())
        window.switch_page(0)

    def test_ui_style_tiles_change_look_but_keep_colours(self):
        window = self.window
        window.appearance_dialog.apply_preset("Neon Rose")
        for name, tile in window._style_choices.items():
            tile.click()
            self.assertEqual(window.theme_manager.style, name)
            self.assertEqual(window.theme_manager.current_theme, "Neon Rose")
            self.assertTrue(tile.isChecked())
            self.assertEqual(sum(other.isChecked() for other in window._style_choices.values()), 1)
            self.assertEqual(window.backdrop.enabled, name == "Ghosty")
            self.assertFalse(window.grab().isNull())
        window._style_choices["Ghosty"].click()
        window.appearance_dialog.apply_preset("Ghosty Neon")

    def test_every_colour_theme_works_with_both_ui_styles(self):
        window = self.window
        for style in ThemeManager.STYLES:
            window.set_design_style(style)
            for preset in ThemeManager.DEFAULT_THEMES:
                window.appearance_dialog.apply_preset(preset)
                self.assertEqual(window.theme_manager.current_theme, preset)
                self.assertEqual(window.theme_manager.style, style)
        window.set_design_style("Ghosty")
        window.appearance_dialog.apply_preset("Ghosty Neon")

    def test_glass_works_with_every_style_and_colour_theme(self):
        window = self.window
        window._s_glass.click()
        self.assertTrue(window.theme_manager.glass)
        self.assertTrue(window._s_glass_level.isEnabled())
        window._s_glass_level.setValue(80)  # keyboard-style change applies immediately
        self.assertEqual(window.theme_manager.glass_level, 80)
        self.assertEqual(window._s_glass_value.text(), "80%")
        clear_sheet = window.styleSheet()
        window._s_glass_level.setValue(10)
        self.assertNotEqual(clear_sheet, window.styleSheet())
        for style in ThemeManager.STYLES:
            window.set_design_style(style)
            self.assertTrue(window.backdrop.enabled)  # glass always has something to show through
            for preset in ThemeManager.DEFAULT_THEMES:
                window.appearance_dialog.apply_preset(preset)
                self.assertIn("QFrame#DashboardCard", window.styleSheet())
        window._s_window_opacity.setValue(80)
        self.assertEqual(window.theme_manager.window_opacity, 80)
        reloaded = ThemeManager(window.theme_manager.config_path)
        self.assertTrue(reloaded.glass)
        self.assertEqual((reloaded.glass_level, reloaded.window_opacity), (10, 80))
        window._s_window_opacity.setValue(100)
        window._s_glass.click()
        self.assertFalse(window.theme_manager.glass)
        window.set_design_style("Professional")
        self.assertFalse(window.backdrop.enabled)
        window.set_design_style("Ghosty")
        window.appearance_dialog.apply_preset("Ghosty Neon")

    def test_glass_settings_are_clamped(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "theme.json"
            path.write_text(json.dumps({"glass": True, "glass_level": 500, "window_opacity": 5}), encoding="utf-8")
            manager = ThemeManager(str(path))
            self.assertEqual((manager.glass_level, manager.window_opacity), (100, 60))

    def test_colour_theme_reaches_palette_links_and_backdrop(self):
        from PyQt6.QtGui import QPalette
        window = self.window
        for style in ThemeManager.STYLES:
            window.set_design_style(style)
            for preset in ("Warm Ember", "Dark Forest", "Neon Rose"):
                window.appearance_dialog.apply_preset(preset)
                colours = window.theme_manager.get_theme_colors()
                palette = QApplication.instance().palette()
                self.assertEqual(palette.color(QPalette.ColorRole.Highlight).name(), colours["primary"].lower())
                self.assertEqual(window.dashboard.net_card._colors, (colours["primary"], colours["secondary"]))
        window.set_design_style("Ghosty")
        window.appearance_dialog.apply_preset("Ghosty Neon")

    def test_no_fixed_blue_left_in_page_styles(self):
        root = Path(__file__).resolve().parents[1] / "src" / "gui"
        for name in ("main_window.py", "dialogs.py", "dashboard.py"):
            source = (root / name).read_text(encoding="utf-8").lower()
            for blue in ("#4158d0", "#4b6de3", "#569cd6"):
                self.assertNotIn(blue, source, f"{blue} in {name}")

    def test_theming_lives_only_in_settings(self):
        window = self.window
        for removed in ("style_combo", "appearance_btn", "guide_switch", "help_btn", "colour_options_btn"):
            self.assertFalse(hasattr(window, removed), removed)
        self.assertIs(window.appearance_dialog.parentWidget(), window.appearance_card)
        window.open_appearance_settings()
        self.assertEqual(window.content_stack.currentIndex(), 17)
        self.assertTrue(window.appearance_dialog.isVisible())
        for readout in (window.readout_cpu, window.readout_ram, window.readout_net, window.readout_uptime):
            self.assertFalse(window.header_frame.isAncestorOf(readout))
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
