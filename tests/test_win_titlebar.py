"""Native title bar theming: the DWM plan per Windows build, and safe failure."""

import unittest

from src.utils import win_titlebar as wt


class FakeDwm:
    def __init__(self, fail=()):
        self.calls, self.fail = [], set(fail)

    def DwmSetWindowAttribute(self, hwnd, attribute, data, size):  # noqa: N802 - Win32 name
        self.calls.append((hwnd, attribute, data._obj.value))
        return 0x80070057 if attribute in self.fail else 0


class TitleBarTests(unittest.TestCase):
    def test_colorref_is_bgr(self):
        self.assertEqual(wt.colorref("#112233"), 0x332211)

    def test_windows_11_solid_caption_follows_theme(self):
        steps = dict(wt.plan(True, "#05041a", "#f1ecff", "#d61cff", False, 22631))
        self.assertEqual(steps[wt.DWMWA_USE_IMMERSIVE_DARK_MODE], 1)
        self.assertEqual(steps[wt.DWMWA_CAPTION_COLOR], wt.colorref("#05041a"))
        self.assertEqual(steps[wt.DWMWA_TEXT_COLOR], wt.colorref("#f1ecff"))
        self.assertEqual(steps[wt.DWMWA_BORDER_COLOR], wt.colorref("#d61cff"))
        self.assertEqual(steps[wt.DWMWA_SYSTEMBACKDROP_TYPE], wt.DWMSBT_NONE)

    def test_glass_uses_acrylic_on_22h2_and_falls_back_before_it(self):
        steps = dict(wt.plan(True, "#000000", "#ffffff", "#ff00ff", True, 22621))
        self.assertEqual(steps[wt.DWMWA_SYSTEMBACKDROP_TYPE], wt.DWMSBT_TRANSIENTWINDOW)
        self.assertEqual(steps[wt.DWMWA_CAPTION_COLOR], wt.DWMWA_COLOR_DEFAULT)
        older = dict(wt.plan(True, "#000000", "#ffffff", "#ff00ff", True, 22000))
        self.assertNotIn(wt.DWMWA_SYSTEMBACKDROP_TYPE, older)
        self.assertEqual(older[wt.DWMWA_CAPTION_COLOR], 0)

    def test_windows_10_only_gets_dark_mode(self):
        self.assertEqual(wt.plan(False, "#ffffff", "#000000", "#123456", True, 19045),
                         [(wt.DWMWA_USE_IMMERSIVE_DARK_MODE, 0)])
        self.assertEqual(wt.plan(True, "#000000", "#ffffff", "#123456", False, 18362),
                         [(wt.DWMWA_USE_IMMERSIVE_DARK_MODE_OLD, 1)])
        self.assertEqual(wt.plan(True, "#000000", "#ffffff", "#123456", False, 10240), [])

    def test_apply_reports_failures_without_raising(self):
        dwm = FakeDwm(fail={wt.DWMWA_CAPTION_COLOR})
        results = wt.apply_title_bar(42, True, "#101010", "#eeeeee", "#d61cff", glass=False, build=22631, dwm=dwm)
        self.assertIn((wt.DWMWA_CAPTION_COLOR, False), results)
        self.assertTrue(all(ok for attribute, ok in results if attribute != wt.DWMWA_CAPTION_COLOR))
        self.assertEqual({call[0] for call in dwm.calls}, {42})
        self.assertIn((42, wt.DWMWA_SYSTEMBACKDROP_TYPE, wt.DWMSBT_NONE), dwm.calls)

    def test_non_windows_is_a_no_op(self):
        if wt.sys.platform == "win32":
            self.skipTest("Linux/macOS behaviour")
        self.assertEqual(wt.apply_title_bar(1, True, "#000000", "#ffffff", "#ffffff"), [])


if __name__ == "__main__":
    unittest.main()
