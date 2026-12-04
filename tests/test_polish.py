"""Space finder, empty-box helper, page heights and the welcome tour."""

import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QLabel, QListWidget, QTextEdit, QVBoxLayout, QWidget

from src.core import space_finder as sf

app = QApplication.instance() or QApplication([])
MB = 1024 ** 2


def write(path: Path, size: int):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as handle:
        handle.truncate(size)  # sparse on NTFS is fine; st_size is what we read


class SpaceFinderTests(unittest.TestCase):
    def test_folder_size_and_biggest_files(self):
        with tempfile.TemporaryDirectory() as root:
            write(Path(root, "a.bin"), 3 * MB)
            write(Path(root, "sub", "b.bin"), 5 * MB)
            write(Path(root, "sub", "small.txt"), 10)
            self.assertEqual(sf.folder_size(root), (8 * MB + 10, False))
            files, partial = sf.biggest_files(root, min_bytes=1 * MB)
            self.assertFalse(partial)
            self.assertEqual([os.path.basename(p) for p, _ in files], ["b.bin", "a.bin"])

    def test_time_limit_reports_partial(self):
        with tempfile.TemporaryDirectory() as root:
            write(Path(root, "a.bin"), 1 * MB)
            self.assertTrue(sf.folder_size(root, time_limit=-1)[1])
            self.assertTrue(sf.folder_size(root, stop=lambda: True)[1])

    def test_app_files_never_get_a_recycle_button(self):
        home = os.path.normpath("C:/Users/me")
        cases = {"C:/Users/me/.ollama/models/blobs/sha256-abc": False,
                 "C:/Users/me/AppData/Local/Packages/CanonicalGroupLimited.Ubuntu/LocalState/ext4.vhdx": False,
                 "C:/Users/me/AppData/Roaming/App/cache.bin": False,
                 "C:/Users/me/.cache/whisper/large-v2.pt": False,
                 "C:/Users/me/Downloads/UnitySetup64.exe": True,
                 "C:/Users/me/Videos/clip.mkv": True,
                 "C:/Users/me/java_error_in_idea.hprof": True}
        for path, allowed in cases.items():
            self.assertEqual(sf.file_advice(os.path.normpath(path), home)[1], allowed, path)

    def test_scan_lists_downloads_games_and_files_biggest_first(self):
        with tempfile.TemporaryDirectory() as home:
            write(Path(home, "Downloads", "setup.exe"), 600 * MB)
            write(Path(home, "Videos", "film.mkv"), 900 * MB)
            game_dir = Path(home, "Games", "Big Game")
            write(game_dir / "data.pak", 1100 * MB)
            game = SimpleNamespace(name="Big Game", folder=str(game_dir), source="Steam")
            drive = os.path.splitdrive(home)[0] + os.sep if os.name == "nt" else "/"
            with patch("os.path.expanduser", return_value=home), patch.object(sf, "recycle_bin_size", return_value=0):
                items = sf.scan(drive, games=[game])
        kinds = [(item["kind"], item["name"]) for item in items if item["kind"] in ("game", "downloads", "file")]
        self.assertEqual(kinds[0], ("game", "Big Game"))
        self.assertIn(("file", "film.mkv"), kinds)
        self.assertIn(("downloads", "Downloads folder"), kinds)
        self.assertNotIn(("file", "data.pak"), kinds)  # already counted inside the game
        film = next(item for item in items if item["name"] == "film.mkv")
        self.assertIn("recycle_file", film["actions"])

    @unittest.skipUnless(os.name == "nt", "Recycle Bin is Windows-only")
    def test_send_to_recycle_bin_moves_the_file(self):
        with tempfile.TemporaryDirectory() as root:
            target = Path(root, "throwaway.tmp")
            target.write_text("x")
            self.assertTrue(sf.send_to_recycle_bin(str(target)))
            self.assertFalse(target.exists())
            self.assertFalse(sf.send_to_recycle_bin(str(target)))  # gone already


class EmptyBoxTests(unittest.TestCase):
    def test_list_and_text_box_hide_until_filled(self):
        from src.gui.dashboard import hint_label, show_when_filled
        host = QWidget()
        layout = QVBoxLayout(host)
        listing, text = QListWidget(), QTextEdit()
        hint = hint_label("Nothing yet")
        layout.addWidget(hint)
        layout.addWidget(listing)
        layout.addWidget(text)
        show_when_filled(listing, hint)
        show_when_filled(text)
        host.show()
        self.assertFalse(listing.isVisible())
        self.assertTrue(hint.isVisible())
        self.assertFalse(text.isVisible())
        listing.addItem("result")
        text.setPlainText("output")
        self.assertTrue(listing.isVisible())
        self.assertFalse(hint.isVisible())
        self.assertTrue(text.isVisible())
        listing.clear()
        app.processEvents()  # clear() is re-checked a moment later (see show_when_filled)
        self.assertFalse(listing.isVisible())
        self.assertTrue(hint.isVisible())

    def test_destroying_a_watched_list_does_not_crash(self):
        from PyQt6 import sip
        from src.gui.dashboard import show_when_filled
        listing = QListWidget()
        listing.addItem("row")
        show_when_filled(listing)
        sip.delete(listing)   # emits modelReset while the list is being destroyed
        app.processEvents()   # the delayed re-check must notice it's gone


class PageHeightTests(unittest.TestCase):
    def test_stack_height_follows_the_current_page(self):
        from PyQt6.QtWidgets import QScrollArea
        from src.gui.dashboard import WorkspaceStack
        stack = WorkspaceStack()
        tall, short = QWidget(), QWidget()
        for page, rows in ((tall, 60), (short, 2)):
            layout = QVBoxLayout(page)
            for _ in range(rows):
                label = QLabel("Some wrapping text that makes the layout ask for height-for-width " * 2)
                label.setWordWrap(True)
                layout.addWidget(label)
            stack.addWidget(page)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(stack)
        scroll.resize(600, 400)
        scroll.show()
        stack.setCurrentWidget(short)
        for _ in range(3):
            app.processEvents()
        self.assertLessEqual(stack.height(), scroll.viewport().height() + 1)
        stack.setCurrentWidget(tall)
        for _ in range(3):
            app.processEvents()
        self.assertGreater(stack.height(), scroll.viewport().height())


class WelcomeTourTests(unittest.TestCase):
    def test_steps_and_final_choice(self):
        from src.gui.welcome import STEPS, WelcomeTour
        tour = WelcomeTour(offer_shortcut=True)
        self.assertEqual(tour.next.text(), "Next")
        for _ in range(len(STEPS) - 1):
            tour._next()
        self.assertEqual(tour.next.text(), "Check my PC now")
        self.assertTrue(tour.explore.isVisibleTo(tour))
        tour._next()
        self.assertEqual(tour.choice, "checkup")
        self.assertEqual(tour.wants_shortcut, os.name == "nt")

    def test_no_shortcut_offer_when_reopened(self):
        from src.gui.welcome import WelcomeTour
        tour = WelcomeTour(offer_shortcut=False)
        tour._go(3)
        self.assertFalse(tour.shortcut.isVisibleTo(tour))
        self.assertFalse(tour.wants_shortcut)

    def test_first_launch_shows_tour_not_release_notes(self):
        from PyQt6.QtWidgets import QDialog, QMessageBox
        import contextlib
        import importlib
        scheduled = []
        with tempfile.TemporaryDirectory() as config, contextlib.ExitStack() as stack, \
                patch.object(QDialog, "exec", return_value=0), \
                patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No), \
                patch("src.gui.main_window.QTimer.singleShot",
                      side_effect=lambda ms, fn: scheduled.append(getattr(fn, "__name__", "lambda"))):
            # Each module that imported get_config_dir keeps its own reference, so patch them all: this test
            # must never read or write the real settings folder.
            for name in ("src.utils.helpers", "src.gui.main_window", "src.gui.pages.about", "src.core.automation",
                         "src.core.cleanup_engine", "src.core.diagnostics", "src.core.game_session",
                         "src.core.update_manager"):
                module = importlib.import_module(name)
                if hasattr(module, "get_config_dir"):
                    stack.enter_context(patch.object(module, "get_config_dir", return_value=config))
            from src.gui.main_window import GhostyTool
            window = GhostyTool()
            self.assertNotIn("check_for_whats_new", scheduled)
            self.assertIn("<lambda>", scheduled)
            window.show_welcome_tour(first_launch=True)
            self.assertTrue(window._app_settings["welcome_seen"])
            self.assertTrue(window._app_settings["shortcut_prompted"])
            window.close()


class AIAssistantLabelTests(unittest.TestCase):
    def _dialog(self, label):
        from src.gui import ai_assistant
        provider = SimpleNamespace(label=label, local="Ollama" in label, reliable="Claude" in label,
                                   messages=[], configure=lambda *a, **k: None, reset=lambda: None)
        with patch.object(ai_assistant, "build_provider", return_value=(provider, "")):
            return ai_assistant.AIAssistantDialog(None)

    def test_replies_are_labelled_with_the_ai_in_use(self):
        for label, name in (("Ollama (qwen3:8b)", "AI ›"), ("Claude (claude-sonnet-5-5)", "Claude ›")):
            dialog = self._dialog(label)
            dialog._stream_text("hello")
            self.assertIn(name, dialog.transcript.toPlainText())
            if name == "AI ›":
                self.assertNotIn("Claude ›", dialog.transcript.toPlainText())

    def test_game_report_suggests_a_settings_question(self):
        dialog = self._dialog("Ollama (qwen3:8b)")
        dialog.ask_about("Aniimo performance", "Game: Aniimo", "Which settings should I change in Aniimo's menus?")
        self.assertIn("Aniimo's menus", dialog.input.text())
        dialog.ask_about("Firewall", "Firewall off")
        self.assertIn("plain English", dialog.input.text())

    def test_prompt_tells_the_ai_to_answer_rather_than_ask(self):
        from src.core.ai_assistant import SYSTEM_PROMPT
        self.assertIn("never end by asking whether they want you to proceed", SYSTEM_PROMPT)


if __name__ == "__main__":
    unittest.main()
