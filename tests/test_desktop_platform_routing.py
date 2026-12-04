"""Cross-platform update and cleanup routing, without launching system commands."""

from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from src.core.hardware_info import HardwareInfo
from src.gui.main_window import GhostyTool


class DesktopPlatformRoutingTests(unittest.TestCase):
    def test_macos_checks_updates_with_softwareupdate(self):
        window = Mock()
        with (patch("src.gui.main_window.sys.platform", "darwin"),
              patch("src.gui.main_window.threading.Thread") as thread):
            GhostyTool.check_system_updates(window)
            thread.assert_called_once_with(target=window._macos_update_check_thread, daemon=True)

        result = SimpleNamespace(returncode=0, stdout="Software Update found a new update", stderr="")
        with patch("src.utils.helpers.run_command", return_value=result) as run:
            GhostyTool._macos_update_check_thread(window)
        run.assert_called_once_with(["/usr/sbin/softwareupdate", "--list"], timeout=120)
        window.system_update_status_signal.emit.assert_called_once_with("Status: Check complete · see Activity log")

    def test_linux_apt_errors_are_not_reported_as_zero_updates(self):
        window = Mock()
        result = SimpleNamespace(returncode=1, stdout="", stderr="APT index unavailable")
        with patch("src.utils.helpers.run_command", return_value=result) as run:
            GhostyTool._linux_update_check_thread(window)
        run.assert_called_once_with(["apt", "list", "--upgradable"])
        window.system_update_status_signal.emit.assert_called_once_with("Status: Check failed")

    def test_non_apt_linux_has_no_apt_update_action(self):
        window = Mock(pkg_manager="dnf")
        with (patch("src.gui.main_window.sys.platform", "linux"),
              patch("src.gui.main_window.threading.Thread") as thread):
            GhostyTool.check_system_updates(window)
        thread.assert_not_called()

    def test_unix_cleanup_opens_review_and_skips_windows_install_commands(self):
        for platform in ("darwin", "linux"):
            with self.subTest(platform=platform):
                window = Mock()
                with (patch("src.gui.main_window.sys.platform", platform),
                      patch("src.gui.main_window.subprocess.run") as run,
                      patch("src.gui.main_window.subprocess.Popen") as popen):
                    GhostyTool.run_disk_cleanup(window)
                    GhostyTool.install_windows_updates(window)
                window.run_system_maintenance.assert_called_once_with()
                run.assert_not_called()
                popen.assert_not_called()

    def test_missing_unix_sensors_do_not_offer_windows_installer(self):
        window = Mock()
        with patch("src.gui.main_window.sys.platform", "linux"):
            GhostyTool._on_sensors_ready(window, {})
        window.lhm_download_btn.setVisible.assert_called_once_with(False)
        window.lhm_launch_btn.setVisible.assert_called_once_with(False)
        window._find_lhm_exe.assert_not_called()

    def test_macos_hardware_info_queries_startup_volume_without_changing_it(self):
        result = SimpleNamespace(returncode=0, stdout="Volume Name: Macintosh HD", stderr="")
        with (patch("src.core.hardware_info.sys.platform", "darwin"),
              patch("src.core.hardware_info.run_command", return_value=result) as run):
            self.assertEqual(HardwareInfo.get_disk_health(), result.stdout)
        run.assert_called_once_with(["/usr/sbin/diskutil", "info", "/"])
