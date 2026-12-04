"""'What's using my space?' — a read-only look at what fills a drive, biggest first.

It looks where space usually goes on a home PC: the Recycle Bin, Downloads, the hibernation file, an old
Windows installation, installed games and the biggest single files in your user folder. Nothing is changed
here; the page offers "Open folder" for everything and "Send to Recycle Bin" for single files.
"""

from __future__ import annotations

import ctypes
import os
import sys
import time
from dataclasses import dataclass, field

GB = 1024 ** 3
MB = 1024 ** 2
BIG_FILE_BYTES = 500 * MB
MAX_BIG_FILES = 25
FOLDER_TIME_LIMIT = 20.0      # seconds per folder before we stop counting (and say "at least")
SKIP_DIRS = {"$recycle.bin", "system volume information", "windowsapps", "winsxs", "node_modules", ".git"}


@dataclass
class SpaceItem:
    kind: str            # recycle | downloads | hibernation | windows_old | game | file | folder
    name: str
    path: str
    size: int
    note: str = ""
    partial: bool = False   # counting stopped early, so the size is a minimum
    actions: list[str] = field(default_factory=list)  # open | recycle_file | empty_recycle

    def data(self) -> dict:
        return dict(self.__dict__)


def _is_junction(entry) -> bool:
    is_junction = getattr(entry, "is_junction", None)  # Python 3.12+: free, from the directory listing
    return bool(is_junction()) if is_junction else False


def folder_size(path: str, time_limit: float = FOLDER_TIME_LIMIT, stop=lambda: False) -> tuple[int, bool]:
    """(bytes, partial). Doesn't follow links or junctions; gives up after ``time_limit`` seconds."""
    total, deadline, stack = 0, time.monotonic() + time_limit, [path]
    while stack:
        if stop() or time.monotonic() > deadline:
            return total, True
        try:
            entries = list(os.scandir(stack.pop()))
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_symlink() or _is_junction(entry):
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if entry.name.casefold() not in SKIP_DIRS:
                        stack.append(entry.path)
                else:
                    total += entry.stat(follow_symlinks=False).st_size
            except OSError:
                continue
    return total, False


def biggest_files(root: str, limit: int = MAX_BIG_FILES, min_bytes: int = BIG_FILE_BYTES,
                  time_limit: float = 150.0, stop=lambda: False) -> tuple[list[tuple[str, int]], bool]:
    """The largest files under ``root`` (path, bytes), biggest first, and whether the walk was cut short."""
    found, deadline, stack = [], time.monotonic() + time_limit, [root]
    while stack:
        if stop() or time.monotonic() > deadline:
            return sorted(found, key=lambda f: -f[1])[:limit], True
        try:
            entries = list(os.scandir(stack.pop()))
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_symlink() or _is_junction(entry):
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if entry.name.casefold() not in SKIP_DIRS:
                        stack.append(entry.path)
                    continue
                size = entry.stat(follow_symlinks=False).st_size
                if size >= min_bytes:
                    found.append((entry.path, size))
            except OSError:
                continue
    return sorted(found, key=lambda f: -f[1])[:limit], False


def recycle_bin_size(drive: str | None = None) -> int | None:
    if sys.platform != "win32":
        return None

    class Info(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint32), ("i64Size", ctypes.c_int64), ("i64NumItems", ctypes.c_int64)]

    info = Info(ctypes.sizeof(Info), 0, 0)
    try:
        result = ctypes.windll.shell32.SHQueryRecycleBinW(drive, ctypes.byref(info))
    except (AttributeError, OSError):
        return None
    return int(info.i64Size) if result == 0 else None


def _same_drive(path: str, drive: str) -> bool:
    return os.path.splitdrive(os.path.abspath(path))[0].casefold() == os.path.splitdrive(drive)[0].casefold()


# Big files that belong to an app: deleting them by hand breaks the app, so they never get a Recycle Bin button.
KNOWN_APP_FILES = (
    (".ollama", "An Ollama AI model. Remove models you don't use with \"ollama rm <model>\"."),
    ("lxss", "A WSL Linux disk. Remove the distribution with \"wsl --unregister <name>\" if you don't use it."),
    ("canonicalgrouplimited", "A WSL Linux disk. Remove the distribution with \"wsl --unregister <name>\" if "
                              "you don't use it."),
    ("docker", "Docker's disk. Clean it from Docker Desktop (Troubleshoot → Clean / Purge data)."),
)


def file_advice(path: str, home: str) -> tuple[str, bool]:
    """(note, safe to send to the Recycle Bin). Files inside app data or hidden folders aren't."""
    lowered = os.path.normcase(os.path.abspath(path))
    for marker, note in KNOWN_APP_FILES:
        if marker in lowered:
            return note, False
    relative = os.path.relpath(lowered, os.path.normcase(os.path.abspath(home)))
    parts = relative.split(os.sep)[:-1]
    if parts and (parts[0] in ("appdata", "library") or any(part.startswith(".") for part in parts)):
        return (f"Belongs to an app (it's in {os.path.dirname(path)}). Remove it from inside that app.", False)
    return os.path.dirname(path), True


def scan(drive: str | None = None, progress=lambda text: None, stop=lambda: False, games=None) -> list[dict]:
    """Everything worth knowing about, biggest first. ``drive`` defaults to the system drive."""
    windows = sys.platform == "win32"
    drive = drive or ((os.environ.get("SystemDrive", "C:") + "\\") if windows else "/")
    home = os.path.expanduser("~")
    items: list[SpaceItem] = []

    progress("Checking the Recycle Bin…")
    size = recycle_bin_size(drive)
    if size:
        items.append(SpaceItem("recycle", "Recycle Bin", drive, size,
                               "Files you deleted are still taking up space until the bin is emptied.",
                               actions=["empty_recycle"]))

    if windows:
        progress("Checking Windows files…")
        # These files are locked, so os.stat() can't open them; the drive's folder listing still has their size.
        system_files = {
            "hiberfil.sys": ("hibernation", "Hibernation file",
                             "Used by Hibernate and Fast Startup. Turn hibernation off in Customization → System "
                             "Tweaks to free it."),
            "pagefile.sys": ("pagefile", "Page file (virtual memory)",
                             "Windows uses this when memory is full. It's normal for it to be about the size of "
                             "your memory, so leave it to Windows."),
        }
        try:
            for entry in os.scandir(drive):
                info = system_files.get(entry.name.casefold())
                if info:
                    items.append(SpaceItem(info[0], info[1], entry.path, entry.stat(follow_symlinks=False).st_size,
                                           info[2]))
        except OSError:
            pass
        old = os.path.join(drive, "Windows.old")
        if os.path.isdir(old):
            size, partial = folder_size(old, stop=stop)
            items.append(SpaceItem("windows_old", "Old Windows installation (Windows.old)", old, size,
                                   "Left behind by a Windows upgrade. Remove it with Windows' Disk Clean-up "
                                   "(\"Previous Windows installation\").", partial, ["open"]))

    progress("Measuring your Downloads folder…")
    downloads = os.path.join(home, "Downloads")
    if os.path.isdir(downloads) and _same_drive(downloads, drive):
        size, partial = folder_size(downloads, stop=stop)
        items.append(SpaceItem("downloads", "Downloads folder", downloads, size,
                               "Old installers and archives pile up here.", partial, ["open"]))

    if games is None:
        try:
            from src.core.game_library import GameLibrary
            games = GameLibrary().games
        except Exception:
            games = []
    for game in games:
        if stop():
            break
        if not os.path.isdir(game.folder) or not _same_drive(game.folder, drive):
            continue
        progress(f"Measuring {game.name}…")
        size, partial = folder_size(game.folder, stop=stop)
        if size >= 1 * GB:
            items.append(SpaceItem("game", game.name, game.folder, size,
                                   f"Installed game ({game.source}). Uninstall games you don't play from "
                                   f"their launcher, or move them to another drive.", partial, ["open"]))

    if _same_drive(home, drive):
        progress("Looking for your biggest files…")
        files, partial = biggest_files(home, stop=stop)
        counted = {os.path.normcase(i.path) for i in items}
        for path, size in files:
            if any(os.path.normcase(path).startswith(c + os.sep) for c in counted if c):
                continue  # already inside a game or folder listed above
            note, can_recycle = file_advice(path, home)
            items.append(SpaceItem("file", os.path.basename(path), path, size, note, partial,
                                   ["open", "recycle_file"] if can_recycle else ["open"]))

    items.sort(key=lambda item: -item.size)
    return [item.data() for item in items]


# ── Actions (Windows) ────────────────────────────────────────────────────────

def send_to_recycle_bin(path: str) -> bool:
    """Move one file to the Recycle Bin (it can be restored from there)."""
    if sys.platform != "win32" or not os.path.isfile(path):
        return False

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [("hwnd", ctypes.c_void_p), ("wFunc", ctypes.c_uint), ("pFrom", ctypes.c_wchar_p),
                    ("pTo", ctypes.c_wchar_p), ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", ctypes.c_int),
                    ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", ctypes.c_wchar_p)]

    FO_DELETE, FOF_ALLOWUNDO, FOF_NOCONFIRMATION, FOF_SILENT = 3, 0x40, 0x10, 0x4
    op = SHFILEOPSTRUCTW(None, FO_DELETE, os.path.abspath(path) + "\0", None,
                         FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT, 0, None, None)
    try:
        result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    except (AttributeError, OSError):
        return False
    return result == 0 and not op.fAnyOperationsAborted and not os.path.exists(path)


def empty_recycle_bin(drive: str | None = None, hwnd: int | None = None) -> bool:
    """Empty the Recycle Bin. Windows shows its own "are you sure?" box."""
    if sys.platform != "win32":
        return False
    try:
        return ctypes.windll.shell32.SHEmptyRecycleBinW(hwnd, drive, 0) == 0
    except (AttributeError, OSError):
        return False


def show_in_folder(path: str) -> None:
    import subprocess
    if sys.platform == "win32":
        if os.path.isfile(path):
            subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
        else:
            os.startfile(path)  # noqa: S606 - opening a folder the user picked
    else:
        target = path if os.path.isdir(path) else os.path.dirname(path)
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", target])
