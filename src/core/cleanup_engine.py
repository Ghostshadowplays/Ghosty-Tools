import os
import stat
import sys
import time
import logging
from src.utils.helpers import get_config_dir, is_admin

logger = logging.getLogger(__name__)

REPARSE_POINT = 0x400          # FILE_ATTRIBUTE_REPARSE_POINT (junctions, symlinks, OneDrive placeholders)
TEMP_MIN_AGE = 24 * 3600       # temp files newer than this may belong to a running installer


class CleanupEngine:
    def __init__(self):
        self.is_windows = sys.platform == "win32"

    # ─── Quick Cleanup ────────────────────────────────────────────────────────
    #
    # Temp and cache folders change constantly and always contain files that open
    # apps hold locked.  Running them through a recovery transaction (capture every
    # file, refuse if anything changed, roll back if any file reappears) made Quick
    # Cleanup fail almost every time, and a standard user was refused outright
    # because C:\Windows\Temp needs administrator rights.  These files are rebuilt
    # automatically, so Quick Cleanup is best effort: delete what is safe, skip
    # anything in use, recent or outside the folder, and report what happened.

    def quick_cleanup_areas(self, admin=None):
        """[(name, path, min_age_seconds, needs_admin)] for this machine."""
        if not self.is_windows:
            return []
        import tempfile
        windows = os.environ.get("WINDIR", r"C:\Windows")
        local = os.environ.get("LOCALAPPDATA", os.path.join(os.path.expanduser("~"), "AppData", "Local"))
        areas = [("Your temporary files", tempfile.gettempdir(), TEMP_MIN_AGE, False),
                 ("Graphics cache (DirectX)", os.path.join(local, "D3DSCache"), 0, False),
                 ("Graphics cache (NVIDIA)", os.path.join(local, "NVIDIA", "GLCache"), 0, False),
                 ("Graphics cache (AMD)", os.path.join(local, "AMD", "DxCache"), 0, False),
                 ("Windows temporary files", os.path.join(windows, "Temp"), TEMP_MIN_AGE, True),
                 ("Old Windows logs", os.path.join(windows, "Logs", "CBS"), 0, True),
                 ("Windows Update downloads", os.path.join(windows, "SoftwareDistribution", "Download"), 0, True)]
        seen, unique = set(), []
        for name, path, age, needs_admin in areas:
            key = os.path.normcase(os.path.abspath(path))
            if key not in seen:
                seen.add(key)
                unique.append((name, path, age, needs_admin))
        return unique

    def _protected_roots(self):
        roots = [get_config_dir()]
        frozen = getattr(sys, "_MEIPASS", None)  # PyInstaller unpacks the running app into %TEMP%\_MEIxxxx
        if frozen:
            roots.append(frozen)
        return [os.path.normcase(os.path.abspath(root)) for root in roots]

    @staticmethod
    def _is_link(entry):
        try:
            if entry.is_symlink() or getattr(entry, "is_junction", lambda: False)():
                return True
            return bool(getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0) & REPARSE_POINT)
        except OSError:
            return True  # cannot tell: leave it alone

    def _clean_folder(self, root, min_age, protected, cutoff):
        """Delete old-enough regular files under ``root``; never follow links or leave ``root``."""
        stats = {"freed": 0, "deleted": 0, "skipped": 0}

        def walk(folder):
            try:
                entries = list(os.scandir(folder))
            except OSError:
                stats["skipped"] += 1
                return False
            empty = True
            for entry in entries:
                path = os.path.normcase(os.path.abspath(entry.path))
                if any(path == root_ or path.startswith(root_ + os.sep) for root_ in protected) or self._is_link(entry):
                    stats["skipped"] += 1
                    empty = False
                    continue
                try:
                    if entry.is_dir(follow_symlinks=False):
                        young = min_age and entry.stat(follow_symlinks=False).st_mtime > cutoff - min_age
                        if walk(entry.path) and not young:
                            try:
                                os.rmdir(entry.path)
                            except OSError:
                                empty = False
                        else:
                            empty = False
                        continue
                    info = entry.stat(follow_symlinks=False)
                    if not stat.S_ISREG(info.st_mode) or (min_age and info.st_mtime > cutoff - min_age):
                        stats["skipped"] += 1
                        empty = False
                        continue
                    if info.st_mode & stat.S_IREAD and not info.st_mode & stat.S_IWRITE:
                        os.chmod(entry.path, stat.S_IWRITE | stat.S_IREAD)
                    os.unlink(entry.path)
                    stats["freed"] += info.st_size
                    stats["deleted"] += 1
                except OSError:
                    # In use by an open app, or no permission: leave it.
                    stats["skipped"] += 1
                    empty = False
            return empty

        walk(root)  # the root folder itself is never removed
        return stats

    def quick_cleanup(self, admin=None, *, now=None):
        """Best-effort cleanup of temp files and rebuildable caches.

        Returns a dict: freed (bytes), deleted, skipped, areas [{name, freed, deleted, skipped}],
        needs_admin [names skipped for lack of rights], admin (bool).
        """
        if not self.is_windows:
            return {"freed": 0, "deleted": 0, "skipped": 0, "areas": [], "needs_admin": [], "admin": False,
                    "error": "Quick Cleanup is only available on Windows."}
        admin = is_admin() if admin is None else admin
        cutoff = time.time() if now is None else now
        protected = self._protected_roots()
        report = {"freed": 0, "deleted": 0, "skipped": 0, "areas": [], "needs_admin": [], "admin": admin}
        for name, path, min_age, needs_admin in self.quick_cleanup_areas():
            if not os.path.isdir(path):
                continue
            if needs_admin and not admin:
                report["needs_admin"].append(name)
                continue
            root = os.path.normcase(os.path.abspath(path))
            if any(root == p or root.startswith(p + os.sep) for p in protected):
                continue
            stats = self._clean_folder(path, min_age, protected, cutoff)
            report["areas"].append({"name": name, **stats})
            for key in ("freed", "deleted", "skipped"):
                report[key] += stats[key]
        self._journal_quick_cleanup(report)
        return report

    @staticmethod
    def _journal_quick_cleanup(report):
        try:
            from src.core.recovery.integration import get_engine
            get_engine().record_activity(
                "maintenance", "Quick Cleanup",
                result="Completed with Warnings" if report["needs_admin"] else "Succeeded",
                requested_changes=[{"area": area["name"]} for area in report["areas"]],
                execution=report["areas"],
                warnings=([f"Needs administrator: {name}" for name in report["needs_admin"]] +
                          ([f"{report['skipped']} item(s) in use, recent or protected were left alone"]
                           if report["skipped"] else [])))
        except Exception as error:  # noqa: BLE001 - the journal is a record, not a requirement
            logger.info("Quick Cleanup could not be journalled: %s", error)

    def get_windows_update_cache_size(self):
        if not self.is_windows: return 0
        path = r"C:\Windows\SoftwareDistribution\Download"
        return self._get_dir_size(path)

    def clean_windows_update_cache(self):
        if not self.is_windows: return False, "Only available on Windows."
        if not is_admin(): return False, "Administrator privileges required."
        
        from src.core.recovery.integration import run_operations
        from src.core.recovery.models import Operation
        return run_operations("Clean Windows Update download cache", [Operation("cache.service.v1",
            {"id": "windows_update"}, {"removed": True}, "Clean download cache and preserve the original Windows Update service state")])

    def clean_cbs_logs(self):
        if not self.is_windows: return False, "Only available on Windows."
        from src.core.recovery.integration import cleanup_paths
        return cleanup_paths([os.path.join(os.environ.get("WINDIR", "C:\\Windows"), "Logs", "CBS")], "Clean CBS logs")

    def clean_disk_caches(self):
        """One preview and transaction for the complete supported deep-clean plan."""
        if not self.is_windows:
            return False, "Only available on Windows."
        import tempfile
        from pathlib import Path
        from src.core.recovery.integration import removal_operation, run_operations
        from src.core.recovery.models import Operation
        windows = Path(os.environ.get("WINDIR", "C:/Windows"))
        local = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local"))
        paths = [windows / "Logs/CBS", windows / "Temp", Path(tempfile.gettempdir()),
                 *[local / name for name in ("D3DSCache", "NVIDIA/GLCache", "AMD/DxCache")]]
        # A customised TEMP can coincide with another selected cache.
        scopes = []
        for path in sorted(set(paths), key=lambda candidate: len(candidate.parts)):
            if path.is_dir() and not any(path == root or path.is_relative_to(root) for root in scopes):
                scopes.append(path)
        operations = [Operation("cache.service.v1", {"id": "windows_update"}, {"removed": True},
                      "Clean captured Windows Update downloads and preserve its service state")]
        operations += [removal_operation(path, cache=True) for path in scopes]
        return run_operations("Deep cache cleanup", operations)

    def clean_shader_cache(self):
        if not self.is_windows: return False, "Only available on Windows."
        paths = [
            os.path.expandvars(r"%LOCALAPPDATA%\D3DSCache"),
            os.path.expandvars(r"%LOCALAPPDATA%\NVIDIA\GLCache"),
            os.path.expandvars(r"%LOCALAPPDATA%\AMD\DxCache"),
        ]
        from src.core.recovery.integration import cleanup_paths
        return cleanup_paths(paths, "Clean shader caches")

    def clean_launcher_caches(self):
        paths = {
            "Steam":       os.path.expandvars(r"%LOCALAPPDATA%\Steam\htmlcache") if self.is_windows else None,
            "Epic Games":  os.path.expandvars(r"%LOCALAPPDATA%\EpicGamesLauncher\Saved\webcache") if self.is_windows else None,
            "Riot Client": os.path.expandvars(r"%LOCALAPPDATA%\Riot Games\Riot Client\UX\Cache") if self.is_windows else None,
            "GOG Galaxy":  os.path.expandvars(r"%LOCALAPPDATA%\GOG.com\Galaxy\webcache") if self.is_windows else None,
            "EA Desktop":  os.path.expandvars(r"%LOCALAPPDATA%\Electronic Arts\EA Desktop\Cache") if self.is_windows else None,
            "Battle.net":  os.path.expandvars(r"%LOCALAPPDATA%\Battle.net\Cache") if self.is_windows else None,
        }
        from src.core.recovery.integration import cleanup_paths
        return cleanup_paths([path for path in paths.values() if path], "Clean launcher caches")

    def detect_windows_old(self):
        if not self.is_windows: return None
        path = r"C:\Windows.old"
        if os.path.exists(path):
            size = self._get_dir_size(path)
            return f"Windows.old detected ({size / (1024**3):.2f} GB). Use Disk Cleanup to remove it safely."
        return None

    def find_large_files(self, root_dir, min_size_mb=100):
        large_files = []
        for root, dirs, files in os.walk(root_dir):
            for file in files:
                path = os.path.join(root, file)
                try:
                    size = os.path.getsize(path)
                    if size > min_size_mb * 1024 * 1024:
                        large_files.append((path, size))
                except:
                    continue
        return sorted(large_files, key=lambda x: x[1], reverse=True)

    def clean_broken_shortcuts(self, root_dir):
        if not self.is_windows: return []
        broken = []
        import win32com.client # Requires pywin32
        shell = win32com.client.Dispatch("WScript.Shell")
        
        for root, dirs, files in os.walk(root_dir):
            for file in files:
                if file.endswith(".lnk"):
                    path = os.path.join(root, file)
                    try:
                        shortcut = shell.CreateShortCut(path)
                        target = shortcut.Targetpath
                        if target and not os.path.exists(target):
                            broken.append(path)
                    except:
                        continue
        return broken

    def _get_dir_size(self, path):
        total = 0
        try:
            for root, dirs, files in os.walk(path):
                for f in files:
                    fp = os.path.join(root, f)
                    total += os.path.getsize(fp)
        except:
            pass
        return total

    def _empty_dir(self, path):
        from src.core.recovery.integration import cleanup_paths, require_success
        return require_success(cleanup_paths([path]))
