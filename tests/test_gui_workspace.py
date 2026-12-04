"""Headless checks for the workspace shell and its live-data widgets."""

import json
import os
import sys
import traceback
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QThread, QTimer, Qt
from PyQt6.QtGui import QFontDatabase
from PyQt6.QtTest import QTest, QSignalSpy
from PyQt6.QtWidgets import QApplication, QListWidgetItem, QTabWidget

from src.core.update_manager import UpdateManager
from src.gui.dashboard import MonitorCard
from src.gui.main_window import GhostyTool
from src.gui.authenticator import AuthenticatorPage
from src.gui.recovery_centre import RecoveryController
from src.utils.theme_manager import ThemeManager


class WorkspaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        if os.name == "nt":
            # The offscreen Qt plugin does not enumerate Windows system fonts.
            fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
            for name in ("segoeui.ttf", "segoeuib.ttf", "seguisb.ttf"):
                QFontDatabase.addApplicationFont(str(fonts / name))
        cls.temp = tempfile.TemporaryDirectory()
        cls.environment = patch.dict(os.environ, {"APPDATA": cls.temp.name})
        cls.environment.start()
        cls.paint_errors = []
        cls.old_exception_hook = sys.excepthook
        def capture_exception(kind, value, tb):
            message = "".join(traceback.format_exception(kind, value, tb))
            cls.paint_errors.append(message)
            print(message, file=sys.stderr, flush=True)
        sys.excepthook = capture_exception
        # Build the actual pages without starting background tasks or prompts.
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
        sys.excepthook = cls.old_exception_hook
        if cls.paint_errors:
            raise AssertionError("\n".join(cls.paint_errors))

    def setUp(self):
        self.window.tool_search.clear()

    def test_roadmap_windows_and_health_breakdown(self):
        self.window.update_system_usage()
        result = self.window._last_health_result
        self.assertIn("Security", result["excluded"])
        self.assertIn("weight", self.window.dashboard.health_circle.toolTip())
        with patch("src.gui.main_window.QMessageBox.exec"):
            self.window.show_health_score_details()
        self.window.run_system_maintenance()
        maintenance = self.window.maintenance_window
        self.assertTrue(maintenance.isVisible())
        options = maintenance.selected_options()
        for step in maintenance.plan:
            self.assertEqual(options[step.id], step.default_enabled or step.id == "recovery_health")
        self.window.run_system_maintenance()  # second request reuses the open window
        self.assertIs(self.window.maintenance_window, maintenance)
        maintenance.close()
        self.window.show_network_guardian()
        self.assertTrue(self.window._network_guardian.isVisible())
        self.window._network_guardian.close()
        self.assertTrue(hasattr(self.window, "network_guardian_btn"))
        self.window._filter_navigation("")
        self.window.log_toggle.setChecked(False)

    def test_file_overwrite_is_queued_and_reports_physical_erasure_limit(self):
        path = Path(self.temp.name) / "disposable-overwrite-fixture"
        path.write_bytes(b"fixture must not actually be removed")
        old_label = self.window.shred_path_label.text()
        self.addCleanup(lambda: self.window.shred_path_label.setText(old_label))
        self.window.shred_path_label.setText(str(path))
        with (patch.object(RecoveryController, "submit") as submit,
              patch.object(RecoveryController, "_report"),
              patch("src.core.file_shredder.FileShredder.shred", return_value=(True, "Fixture completed")) as shred,
              patch.object(self.window, "notify_tray") as notify,
              patch.object(self.window, "log_activity")):
            self.window.run_file_shredder()
            shred.assert_not_called()
            self.assertFalse(self.window.shred_btn.isEnabled())
            function, callback = submit.call_args.args
            callback({"value": function()})
            self.assertIn("Physical erasure is not guaranteed", notify.call_args.args[1])
            self.assertEqual(self.window.shred_path_label.text(), "No file selected")
            self.assertTrue(path.exists())

    def test_failed_quick_cleanup_does_not_report_completion(self):
        from PyQt6.QtWidgets import QMessageBox
        old_status = getattr(self.window, "_session_deep_clean_done", False)
        self.addCleanup(setattr, self.window, "_session_deep_clean_done", old_status)
        self.window._session_deep_clean_done = False
        with (patch("src.gui.main_window.sys.platform", "win32"),
              patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes),
              patch.object(QMessageBox, "warning") as warning,
              patch("src.core.cleanup_engine.CleanupEngine.quick_cleanup",
                    return_value={"error": "Fixture failure", "freed": 0, "deleted": 0, "skipped": 0,
                                  "areas": [], "needs_admin": []}),
              patch.object(RecoveryController, "submit") as submit,
              patch.object(self.window, "notify_tray") as notify):
            self.window.run_disk_cleanup()
            function, callback = submit.call_args.args
            callback({"value": function()})
            self.assertFalse(self.window._session_deep_clean_done)
            notify.assert_not_called()
            warning.assert_called_once()

    def test_quick_cleanup_reports_space_and_admin_only_areas_in_plain_words(self):
        from PyQt6.QtWidgets import QMessageBox
        old_status = getattr(self.window, "_session_deep_clean_done", False)
        self.addCleanup(setattr, self.window, "_session_deep_clean_done", old_status)
        report = {"freed": 300 * 1048576, "deleted": 40, "skipped": 3, "admin": False,
                  "areas": [{"name": "Your temporary files", "freed": 300 * 1048576, "deleted": 40, "skipped": 3}],
                  "needs_admin": ["Windows temporary files"]}
        with (patch("src.gui.main_window.sys.platform", "win32"),
              patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes),
              patch.object(QMessageBox, "information") as information,
              patch("src.core.cleanup_engine.CleanupEngine.quick_cleanup", return_value=report),
              patch.object(RecoveryController, "submit") as submit,
              patch.object(self.window, "notify_tray"),
              patch.object(self.window, "log_activity")):
            self.window.run_disk_cleanup()
            function, callback = submit.call_args.args
            callback({"value": function()})
            text = information.call_args.args[2]
            self.assertIn("freed up 300 MB", text)
            self.assertIn("Windows temporary files", text)
            self.assertIn("Elevate to administrator", text)
            self.assertTrue(self.window._session_deep_clean_done)

    def test_network_info_requires_reveal_and_stays_hidden_after_async_result(self):
        window = self.window
        window._hide_network_info()
        worker = Mock()
        worker.isRunning.return_value = True
        with (patch.dict(window.__dict__, {"network_worker": None, "_network_info_generation": 0}),
              patch("src.gui.main_window.NetworkWorker", return_value=worker) as factory):
            window.switch_page(3)
            self.assertFalse(window.network_info_details.isVisible())
            self.assertEqual(window.show_network_info_btn.text(), "Show network info")
            factory.assert_not_called()

            window.show_network_info_btn.click()
            self.assertTrue(window.network_info_details.isVisible())
            self.assertEqual(window.show_network_info_btn.text(), "Hide network info")
            factory.assert_called_once_with(task="ip")
            worker.start.assert_called_once()
            window.show_network_info_btn.click()
            worker.finished.connect.call_args.args[0]({
                "task": "ip", "data": {"public_ip": "203.0.113.9", "location": "Example City"},
            })
            self.assertFalse(window.public_ip_label.isVisible())
            self.assertFalse(window.location_label.isVisible())

            window.show_network_info_btn.click()
            self.assertTrue(window.public_ip_label.isVisible())
            window.switch_page(0)
            window.switch_page(3)
            self.assertFalse(window.network_info_details.isVisible())
            factory.assert_called_once()
        window.switch_page(0)

    def test_partial_ip_lookup_keeps_public_address_and_explains_missing_metadata(self):
        self.window.refresh_ip_btn.setEnabled(False)
        self.window._on_network_task_finished({"task": "ip", "data": {"local_ip": "192.168.1.10", "public_ip": "8.8.8.8",
            "isp": "Unavailable", "location": "Unavailable", "status": "partial", "message": "Location lookup temporarily unavailable",
            "errors": ["ipapi.co: rate limited"]}})
        self.assertEqual(self.window.public_ip_label.text(), "8.8.8.8")
        self.assertEqual(self.window.local_ip_label.text(), "192.168.1.10")
        self.assertIn("temporarily unavailable", self.window.network_info_status.text())
        self.assertIn("rate limited", self.window.network_info_status.toolTip())
        self.assertTrue(self.window.refresh_ip_btn.isEnabled())

    def test_network_refresh_does_not_replace_a_running_worker(self):
        running = Mock()
        running.isRunning.return_value = True
        with patch.dict(self.window.__dict__, {"network_worker": running}), patch("src.gui.main_window.NetworkWorker") as factory:
            self.window.refresh_network_info()
            factory.assert_not_called()

    def test_late_network_results_cannot_overwrite_a_newer_refresh(self):
        first, second = Mock(), Mock()
        first.isRunning.return_value = second.isRunning.return_value = False
        original = self.window.network_worker
        generation = getattr(self.window, "_network_info_generation", 0)
        with (patch.dict(self.window.__dict__, {"network_worker": original, "_network_info_generation": generation}),
              patch("src.gui.main_window.NetworkWorker", side_effect=[first, second])):
            self.window.refresh_network_info()
            first_result = first.finished.connect.call_args.args[0]
            self.window.refresh_network_info()
            second_result = second.finished.connect.call_args.args[0]
            first_result({"task": "ip", "data": {"public_ip": "old result"}})
            self.assertFalse(self.window.refresh_ip_btn.isEnabled())
            second_result({"task": "ip", "data": {"public_ip": "new result"}})
            self.assertTrue(self.window.refresh_ip_btn.isEnabled())
            self.assertEqual(self.window.public_ip_label.text(), "new result")

    def test_invalid_ip_result_recovers_controls_and_remote_labels_are_plain_text(self):
        self.window.refresh_ip_btn.setEnabled(False)
        self.window._on_network_task_finished({"task": "ip", "data": None})
        self.assertTrue(self.window.refresh_ip_btn.isEnabled())
        self.assertIn("no usable information", self.window.network_info_status.text())
        self.window._on_network_task_finished({"task": "ip", "data": {"isp": "<b>Fixture ISP</b>", "errors": None}})
        self.assertEqual(self.window.isp_label.textFormat(), Qt.TextFormat.PlainText)
        self.assertEqual(self.window.isp_label.text(), "<b>Fixture ISP</b>")

    def test_navigation_keeps_all_page_routes(self):
        self.assertEqual(len(self.window.nav_buttons), 20)
        self.assertEqual(self.window.content_stack.count(), 20)
        self.assertEqual(self.window.nav_buttons[19].text(), "Recovery Centre")
        with (
            patch.object(self.window, "check_tools_status") as apps,
            patch.object(self.window, "scan_bloatware") as debloat,
            patch("src.gui.recovery_centre.RecoveryCentre.refresh") as recovery,
        ):
            self.window._bloat_ever_scanned = False
            for index, button in enumerate(self.window.nav_buttons):
                button.click()
                self.assertEqual(self.window.content_stack.currentIndex(), index)
                self.assertEqual(self.window.page_title.text(), button.text())
            apps.assert_called_once()
            debloat.assert_called_once()
            recovery.assert_called_once()

    def test_sidebar_colours_are_independent_and_persist(self):
        settings = Path(self.temp.name) / "sidebar-theme-test.json"
        manager = ThemeManager(str(settings))
        manager.current_theme = "Custom"
        manager.custom_colors.update({"background": "#182028", "sidebar_background": "#f0e0d0",
                                     "sidebar_selected": "#a01050", "sidebar_selected_text": "#ffffff"})
        manager.save_settings()
        loaded = ThemeManager(str(settings))
        colours = loaded.get_theme_colors()
        self.assertEqual(colours["sidebar_background"], "#f0e0d0")
        self.assertEqual(colours["background"], "#182028")
        self.assertEqual(colours["sidebar_selected"], "#a01050")
        self.assertNotEqual(colours["sidebar_text"], "#ffffff")
        self.assertIn("#a01050", loaded.get_stylesheet())

    def test_log_viewer_reuses_window_and_refreshes_session_and_file(self):
        with patch.object(QTimer, "start"):
            self.window.log_to_terminal("Log viewer regression message")
            self.window.show_log_viewer()
            dialog = self.window._log_viewer
            self.assertTrue(dialog.isVisible())
            self.assertIn("Log viewer regression message", dialog.viewer.toPlainText())
            self.window.show_log_viewer()
            self.assertIs(self.window._log_viewer, dialog)
            path = Path(self.temp.name) / "fixture.log"
            path.write_text("First saved line\n", encoding="utf-8")
            dialog.files.addItem("Fixture", str(path))
            dialog.files.setCurrentIndex(dialog.files.count() - 1)
            self.assertIn("First saved line", dialog.viewer.toPlainText())
            path.write_text("New live line\n", encoding="utf-8")
            dialog.refresh()
            self.assertIn("New live line", dialog.viewer.toPlainText())
            dialog.files.setCurrentIndex(0)
            dialog.close()

    def test_vault_recovery_is_visible_before_unlocking(self):
        self.window.switch_page(14)
        tabs = self.window.content_stack.widget(14).findChild(QTabWidget)
        tabs.setCurrentIndex(1)
        self.app.processEvents()
        self.assertIsNone(self.window.password_manager.cipher)
        self.assertTrue(self.window.vault_recovery.isVisible())
        self.assertTrue(self.window.vault_recovery.buttons[2].isEnabled())
        self.assertIn("Import / Recover", self.window.vault_recovery.buttons[2].text())
        self.assertLess(self.window.vault_recovery.geometry().top(), self.window.vault_stack.geometry().top())
        tabs.setCurrentIndex(0)

    def test_account_findings_open_the_corresponding_sid(self):
        sid = "S-1-5-21-10-20-30-1001"
        item = QListWidgetItem("Account finding")
        item.setData(Qt.ItemDataRole.UserRole, "account:" + sid)
        with patch.object(self.window, "show_account_management") as show:
            self.window._on_security_item_action(item)
            show.assert_called_once_with(sid)

    def test_account_view_shows_unavailable_creation_date_without_inventing_it(self):
        from src.gui.account_management import AccountManagement
        dialog = AccountManagement(self.window)
        account = {"sid": "S-1-5-21-10-20-30-1001", "name": "Fixture", "full_name": "Test Account",
                   "source": "Local", "enabled": True, "administrator": False, "groups": [],
                   "last_logon": None, "password_required": True, "creation_date": None}
        dialog._loaded({"value": {"accounts": [account], "groups": []}})
        dialog.accounts.setCurrentItem(dialog.accounts.topLevelItem(0))
        text = dialog.information.toPlainText()
        self.assertIn("Unavailable from the supported Windows account API", text)
        self.assertIn("passwords are never inspected or stored", text)
        dialog.deleteLater()

    def test_search_finds_tools_by_description(self):
        self.window.tool_search.setText("DNS")
        visible = [i for i, button in enumerate(self.window.nav_buttons) if not button.isHidden()]
        self.assertIn(3, visible)
        self.assertGreater(self.window.workspace_search.results.count(), 0)

    def test_find_wiztree_selects_the_catalogue_app_without_installing_it(self):
        with patch.object(self.window, "check_tools_status"), patch.object(self.window, "install_tools") as install:
            self.window.tool_search.setText("WizTree")
            self.assertIn("WizTree", self.window.workspace_search.results.item(0).text())
            self.assertLess(self.window.workspace_search.results.height(), 120)
            self.window._open_first_search_result()
            self.assertEqual(self.window.content_stack.currentIndex(), 7)
            item = self.window.tools_tree.currentItem()
            self.assertEqual(item.data(0, Qt.ItemDataRole.UserRole), "wiztree")
            self.assertEqual(item.checkState(0), Qt.CheckState.Unchecked)
            self.assertTrue(item.parent().isExpanded())
            install.assert_not_called()

    @unittest.skipUnless(sys.platform == "win32", "Windows Verify Files control")
    def test_find_verify_files_navigates_without_running_the_command(self):
        with patch.object(self.window, "run_win_tool") as run:
            self.window.tool_search.setText("Verify Files")
            target = self.window.workspace_search.results.item(0).data(Qt.ItemDataRole.UserRole)
            self.assertEqual(target.label, "Verify Files")
            self.window._open_first_search_result()
            self.app.processEvents()
            self.assertEqual(self.window.content_stack.currentIndex(), 9)
            self.assertTrue(target.widget.isVisible())
            run.assert_not_called()

    def test_nested_search_opens_a_tab_without_unlocking_the_vault(self):
        self.window.tool_search.setText("Save to Vault")
        self.window._open_first_search_result()
        self.app.processEvents()
        self.assertEqual(self.window.content_stack.currentIndex(), 14)
        self.assertEqual(self.window.content_stack.widget(14).findChild(QTabWidget).currentIndex(), 1)
        self.assertEqual(self.window.vault_stack.currentIndex(), 0)
        self.assertIsNone(self.window.password_manager.cipher)

    def test_empty_search_result_is_explained(self):
        self.window.tool_search.setText("there-is-no-such-tool")
        self.assertTrue(all(button.isHidden() for button in self.window.nav_buttons))
        self.assertFalse(self.window.no_tools_label.isHidden())
        self.window.tool_search.clear()
        self.assertTrue(self.window.no_tools_label.isHidden())

    def test_search_does_not_restore_unsupported_tools(self):
        old = self.window._unavailable_nav
        try:
            self.window._unavailable_nav = {6, 11}
            self.window._filter_navigation("Windows")
            self.window._filter_navigation("")
            self.assertTrue(self.window.nav_buttons[6].isHidden())
            self.assertTrue(self.window.nav_buttons[11].isHidden())
        finally:
            self.window._unavailable_nav = old
            self.window._filter_navigation("")

    def test_enter_opens_matching_tool_without_a_bloat_scan(self):
        with patch.object(self.window, "scan_bloatware") as scan:
            self.window.tool_search.setText("DNS")
            QTest.keyClick(self.window.tool_search, Qt.Key.Key_Return)
            self.assertEqual(self.window.content_stack.currentIndex(), 3)
            scan.assert_not_called()

    def test_log_collapse_keeps_progress_visible(self):
        self.window.progress_bar.show()
        self.window.log_toggle.setChecked(True)
        self.assertFalse(self.window.terminal_container.isHidden())
        self.window.log_toggle.setChecked(False)
        self.assertTrue(self.window.terminal_container.isHidden())
        self.assertTrue(self.window.progress_bar.isVisible())
        self.window.progress_bar.hide()

    def test_recent_events_with_no_description_do_not_crash(self):
        event = {"TimeCreated": None, "LevelDisplayName": None, "ProviderName": "Fixture Provider", "Message": None}
        with patch("src.core.event_viewer.EventViewer.get_windows_events", return_value=[event]):
            self.window.refresh_events()
        self.assertEqual(self.window.event_list.count(), 1)
        text = self.window.event_list.item(0).text()
        self.assertIn("Fixture Provider", text)
        self.assertIn("No description is available", text)
        self.assertIn("Unknown time", text)

    def test_authenticator_codes_search_copy_and_shared_lock(self):
        from src.core.password_manager import PasswordManager
        from test_authenticator import ENTRY, SECRET
        with tempfile.TemporaryDirectory() as directory:
            manager = PasswordManager(str(Path(directory) / "fixture.db"))
            manager.initialize_vault("fixture-master-password")
            identity = manager.save_authenticator(ENTRY)
            page: AuthenticatorPage = self.window.authenticator_page
            with patch.object(self.window, "password_manager", manager), patch.object(page, "manager", manager), \
                    patch.object(self.window, "clear_clipboard"), patch.object(self.window, "copy_to_clipboard") as copy:
                try:
                    self.window.refresh_vault_list()
                    with patch("src.gui.authenticator.time.time", return_value=59):
                        page.refresh()
                        self.assertEqual(page.entries.topLevelItem(0).text(2), "287082")
                        self.assertIn("1 seconds", page.countdown.text())
                        page.copy_code(identity)
                        copy.assert_called_once_with("287082", timeout=1)
                    page.search.setText("no such service")
                    self.assertEqual(page.entries.topLevelItemCount(), 0)
                    page.search.setText(ENTRY["account"])
                    self.assertEqual(page.entries.topLevelItemCount(), 1)
                    self.window.workspace_search.rebuild()
                    self.window.tool_search.setText(SECRET)
                    self.assertEqual(self.window.workspace_search.results.count(), 0)
                    self.window.lock_vault()
                    self.assertEqual(page.entries.topLevelItemCount(), 0)
                    self.assertEqual(page.stack.currentIndex(), 0)
                    self.assertEqual(page.countdown.text(), "")
                    self.assertEqual(manager.authenticators, {})
                    self.assertIsNone(manager.cipher)
                finally:
                    self.window.lock_vault()

    def test_hiding_the_application_locks_and_clears_the_shared_vault(self):
        from src.core.password_manager import PasswordManager
        from test_authenticator import ENTRY
        with tempfile.TemporaryDirectory() as directory:
            manager = PasswordManager(str(Path(directory) / "fixture.db"))
            manager.initialize_vault("fixture-master-password")
            manager.save_authenticator(ENTRY)
            page: AuthenticatorPage = self.window.authenticator_page
            with patch.object(self.window, "password_manager", manager), \
                    patch.object(page, "manager", manager), patch.object(self.window, "clear_clipboard"):
                self.window.authenticator_page.refresh()
                self.window.hide()
                self.app.processEvents()
                self.assertIsNone(manager.cipher)
                self.assertEqual(self.window.authenticator_page.entries.topLevelItemCount(), 0)
                self.window.show_and_raise()
                # The offscreen plugin does not reactivate a restored native
                # window; restore the keyboard-test precondition explicitly.
                self.app.setActiveWindow(self.window)
                self.app.processEvents()

    def test_vault_username_field_saves_and_loads_with_the_password(self):
        from src.core.password_manager import PasswordManager
        with tempfile.TemporaryDirectory() as directory:
            manager = PasswordManager(str(Path(directory) / "fixture.db"))
            manager.initialize_vault("fixture-master-password")
            page: AuthenticatorPage = self.window.authenticator_page
            with patch.object(self.window, "password_manager", manager), \
                    patch.object(page, "manager", manager), \
                    patch.object(self.window, "clear_clipboard"), patch.object(self.window, "copy_to_clipboard"):
                try:
                    self.window.vault_site_entry.setText("fixture-site")
                    self.window.vault_username_entry.setText("fixture@example.test")
                    self.window.vault_pass_entry.setText("  exact-password  ")
                    self.window.save_vault_entry()
                    self.assertEqual(manager.usernames["fixture-site"], "fixture@example.test")
                    self.window.on_vault_item_clicked(self.window.vault_list.item(0))
                    self.assertEqual(self.window.vault_username_entry.text(), "fixture@example.test")
                    self.assertEqual(self.window.vault_pass_entry.text(), "  exact-password  ")
                finally:
                    self.window.lock_vault()

    def test_recent_event_query_failure_and_empty_result_are_explained(self):
        from src.core.event_viewer import EventLogError
        with patch("src.core.event_viewer.EventViewer.get_windows_events", side_effect=EventLogError("Access is denied")), \
                self.assertLogs("src.gui.main_window", level="ERROR"):
            self.window.refresh_events()
        self.assertIn("Unable to load recent events", self.window.event_list.item(0).text())
        self.assertIn("Access is denied", self.window.event_list.item(0).text())
        with patch("src.core.event_viewer.EventViewer.get_windows_events", return_value=[]):
            self.window.refresh_events()
        self.assertEqual(self.window.event_list.count(), 1)
        self.assertIn("No recent system events", self.window.event_list.item(0).text())

    def test_keyboard_shortcut_focuses_tool_search(self):
        self.window.activateWindow()
        self.window.log_toggle.setFocus()
        self.app.processEvents()
        QTest.keyClick(self.window, Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier)
        self.assertTrue(self.window.tool_search.hasFocus())

    def test_system_overview_updates_and_copies_details(self):
        self.window._on_specs_ready("<b>Processor</b><br>Test CPU<br><b>Graphics adapters</b><br>Test GPU")
        details = self.window.dashboard.system_details
        self.assertIn("Test CPU", details.toPlainText())
        self.assertIn("Test GPU", details.toPlainText())
        self.window.dashboard.system_details_toggle.setChecked(True)
        self.assertFalse(details.isHidden())
        self.window.dashboard.system_copy_btn.click()
        self.assertIn("Test CPU", self.app.clipboard().text())
        self.window.dashboard.system_details_toggle.setChecked(False)

    def test_bundled_whats_new_is_shown_once_per_revision(self):
        # Monthly releases can bump the app version without adding bundled notes.
        # Supply our own notes and acknowledgement file for a future version.
        manager: UpdateManager = self.window.update_manager
        version = "v99.0.0"
        with tempfile.TemporaryDirectory() as directory:
            notes = Path(directory) / f"{version}.md"
            notes.write_text("# What's New\nFirst revision.", encoding="utf-8")
            with (
                patch.object(manager, "current_version", version),
                patch.object(manager, "version_file", str(Path(directory) / "version_info.json")),
                patch("src.core.release_notes.get_resource_path", return_value=str(notes)),
                patch("src.gui.main_window.ReleaseInfoWorker") as remote_notes,
                patch("src.gui.main_window.QDialog.exec", return_value=0) as popup,
            ):
                self.window.check_for_whats_new()
                self.window.check_for_whats_new()
                popup.assert_called_once()
                self.assertEqual(manager.get_last_seen_version(), version)
                first_revision = manager.get_last_seen_notes_revision()
                self.assertTrue(first_revision)

                notes.write_text("# What's New\nUpdated revision.", encoding="utf-8")
                self.window.check_for_whats_new()
                self.window.check_for_whats_new()
                self.assertEqual(popup.call_count, 2)
                self.assertNotEqual(manager.get_last_seen_notes_revision(), first_revision)
                remote_notes.assert_not_called()

    def test_dashboard_fits_a_smaller_workspace(self):
        self.window.switch_page(0)
        self.window.resize(960, 640)
        self.app.processEvents()
        self.assertLessEqual(
            self.window.content_stack.width(),
            self.window.content_scroll.viewport().width(),
        )
        self.window.resize(1240, 840)

    def test_startup_status_refresh_does_not_apply_settings(self):
        if not hasattr(self.window, "_s_start_windows"):
            self.skipTest("Windows startup UI only")
        checkbox = self.window._s_start_windows
        blocked = checkbox.blockSignals(True)
        checkbox.setChecked(False)
        checkbox.blockSignals(blocked)
        changes = QSignalSpy(checkbox.stateChanged)
        with (
            patch("src.gui.main_window.winreg.OpenKey", return_value=object()),
            patch("src.gui.main_window.winreg.CloseKey"),
            patch("src.gui.main_window.winreg.QueryValueEx", return_value=("fixture.exe", 1)),
        ):
            self.window._refresh_win_startup_status()
        self.assertTrue(checkbox.isChecked())
        self.assertEqual(len(changes), 0)

    def test_monitor_samples_are_bounded_and_keep_details(self):
        card = MonitorCard("Test")
        for value in range(40):
            card.set_reading(value, "Live sample")
        self.assertEqual(len(card.sparkline.samples), 32)
        self.assertEqual(card.sparkline.samples[0], 8)
        card.set_reading(150)
        self.assertEqual(card.value_label.text(), "100%")
        self.assertEqual(card.details_label.text(), "Live sample")
        card.set_reading(-5)
        self.assertEqual(card.value_label.text(), "0%")
        card.resize(260, 180)
        card.show()
        self.app.processEvents()
        self.assertFalse(card.grab().isNull())
        card.close()
        card.deleteLater()

    def test_graphics_card_updates_without_lhm_and_clears_stale_or_invalid_values(self):
        card = self.window.dashboard.gpu_card
        self.window._on_gpu_ready({"utilization": 37.5, "details": "Windows GPU engines"})
        self.assertEqual(card.value_label.text(), "37%")
        self.assertIn("Windows GPU", card.details_label.text())
        self.window._on_sensors_ready({"GPU Core": {"value": "85 °C", "type": "Temperatures"}})
        self.assertEqual(card.value_label.text(), "37%")
        self.window._on_gpu_ready({"utilization": None, "details": "Driver counter unavailable"})
        self.assertEqual(card.value_label.text(), "—")
        self.assertEqual(len(card.sparkline.samples), 0)
        self.assertIn("unavailable", card.details_label.text())
        self.window._on_gpu_ready({"utilization": 0, "details": "Idle GPU"})
        self.assertEqual(card.value_label.text(), "0%")
        self.window._on_gpu_ready({"utilization": float("nan"), "details": "Invalid sample"})
        self.assertEqual(card.value_label.text(), "—")

    def test_new_theme_default_and_saved_custom_colours(self):
        settings = Path(self.temp.name) / "theme-test.json"
        manager = ThemeManager(str(settings))
        self.assertEqual(manager.current_theme, "Ghost Mint")
        settings.write_text(json.dumps({
            "current_theme": "Custom", "bg_intensity": 63,
            "custom_colors": {"primary": "#780099"},
        }), encoding="utf-8")
        manager.load_settings()
        self.assertEqual(manager.current_theme, "Custom")
        self.assertEqual(manager.get_theme_colors()["primary"], "#780099")
        self.assertIn("background", manager.get_theme_colors())
        for name in manager.DEFAULT_THEMES:
            manager.current_theme = name
            self.assertIn("QFrame#DashboardHero", manager.get_stylesheet())

    def test_zz_preview_export(self):
        output = os.environ.get("GHOSTY_PREVIEW_PATH")
        if not output:
            self.skipTest("Set GHOSTY_PREVIEW_PATH to export a UI preview")
        self.window.switch_page(0)
        self.window.theme_manager.current_theme = "Ghost Mint"
        self.window.theme_manager.bg_intensity = 50
        self.window.apply_current_theme()
        self.window.resize(1240, 940)
        self.window.refresh_system_alerts()
        self.window.update_specs()
        self.assertTrue(self.window.specs_worker.wait(50000), "System detail worker timed out")
        self.app.processEvents()
        for _ in range(3):
            self.window.update_system_usage()
            QTest.qWait(2000)
        self.app.processEvents()
        self.assertTrue(self.window.grab().save(output))
        self.window.switch_page(10)
        self.window.dashboard.system_details_toggle.setChecked(True)
        self.window.dashboard.system_details.verticalScrollBar().setValue(0)
        self.app.processEvents()
        system_preview = Path(output).with_stem(Path(output).stem + "-system")
        self.assertTrue(self.window.grab().save(str(system_preview)))


if __name__ == "__main__":
    unittest.main()
