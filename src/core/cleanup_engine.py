import os
import sys
import logging
from src.utils.helpers import is_admin

logger = logging.getLogger(__name__)

class CleanupEngine:
    def __init__(self):
        self.is_windows = sys.platform == "win32"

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
