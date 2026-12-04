"""Quick Cleanup is best effort: it never fails because a temp file is busy or new."""

import os
import sys
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from src.core.cleanup_engine import CleanupEngine


class QuickCleanupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.user_temp = self.root / "UserTemp"
        self.windows_temp = self.root / "WindowsTemp"
        self.config = self.root / "Config"
        for folder in (self.user_temp, self.windows_temp, self.config):
            folder.mkdir()
        self.engine = CleanupEngine()
        self.engine.is_windows = True
        areas = [("Your temporary files", str(self.user_temp), 3600, False),
                 ("Windows temporary files", str(self.windows_temp), 0, True)]
        patches = (patch.object(CleanupEngine, "quick_cleanup_areas", return_value=areas),
                   patch("src.core.cleanup_engine.get_config_dir", return_value=str(self.config)),
                   patch.object(CleanupEngine, "_journal_quick_cleanup"))
        for item in patches:
            item.start()
            self.addCleanup(item.stop)

    def _file(self, path, size=10, age=7200):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * size)
        stamp = time.time() - age
        os.utime(path, (stamp, stamp))
        return path

    def test_old_files_go_recent_files_stay_and_root_is_kept(self):
        old = self._file(self.user_temp / "old.tmp", 100)
        nested = self._file(self.user_temp / "setup" / "part.bin", 50)
        os.utime(nested.parent, (time.time() - 7200, time.time() - 7200))
        recent = self._file(self.user_temp / "installer-running.msi", age=10)
        report = self.engine.quick_cleanup(admin=False)
        self.assertFalse(old.exists())
        self.assertFalse(nested.parent.exists())
        self.assertTrue(recent.exists())
        self.assertTrue(self.user_temp.is_dir())
        self.assertEqual(report["freed"], 150)
        self.assertEqual(report["deleted"], 2)
        self.assertEqual(report["skipped"], 1)

    def test_standard_user_skips_admin_areas_instead_of_failing(self):
        kept = self._file(self.windows_temp / "system.tmp")
        report = self.engine.quick_cleanup(admin=False)
        self.assertTrue(kept.exists())
        self.assertEqual(report["needs_admin"], ["Windows temporary files"])
        self.assertNotIn("error", report)

    def test_administrator_cleans_admin_areas(self):
        gone = self._file(self.windows_temp / "system.tmp")
        report = self.engine.quick_cleanup(admin=True)
        self.assertFalse(gone.exists())
        self.assertEqual(report["needs_admin"], [])

    def test_busy_file_is_skipped_not_fatal(self):
        busy = self._file(self.user_temp / "busy.tmp")
        other = self._file(self.user_temp / "other.tmp")
        real_unlink = os.unlink

        def unlink(path, *args, **kwargs):
            if str(path).endswith("busy.tmp"):
                raise PermissionError("in use")
            return real_unlink(path, *args, **kwargs)

        with patch("src.core.cleanup_engine.os.unlink", side_effect=unlink):
            report = self.engine.quick_cleanup(admin=False)
        self.assertTrue(busy.exists())
        self.assertFalse(other.exists())
        self.assertEqual(report["skipped"], 1)

    @staticmethod
    def _link_folder(target, link):
        """Folder link that works without admin: a symlink if allowed, otherwise a Windows junction."""
        try:
            os.symlink(target, link, target_is_directory=True)
        except OSError:
            if sys.platform != "win32":
                raise
            # Junctions need no special privilege and are what Windows itself uses for folder links.
            subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                           check=True, capture_output=True)

    def test_links_and_protected_folders_are_never_followed(self):
        outside = self._file(self.root / "Precious" / "keep.txt")
        self._link_folder(outside.parent, self.user_temp / "link-to-precious")
        self._file(self.config / "vault.dat")
        with patch("src.core.cleanup_engine.sys._MEIPASS", str(self.user_temp / "_MEI123"), create=True):
            frozen = self._file(self.user_temp / "_MEI123" / "app.pyd")
            self.engine.quick_cleanup(admin=False)
        self.assertTrue(outside.exists())
        self.assertTrue(frozen.exists())
        self.assertTrue((self.config / "vault.dat").exists())


if __name__ == "__main__":
    unittest.main()
