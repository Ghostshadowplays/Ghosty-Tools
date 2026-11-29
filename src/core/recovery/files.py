"""Bounded encrypted file recovery and explicitly irreversible overwriting."""

from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import secrets
import stat
import sys
import tempfile

from src.utils.helpers import get_config_dir
from .models import Capability, ConflictError, Handler, RecoveryError, Risk, require_transaction
from .store import reject_link


MAX_FILES = 10000
MAX_FILE_BACKUP = 2 * 1024 * 1024
MAX_TOTAL_BACKUP = 16 * 1024 * 1024


def cache_roots():
    windows = Path(os.environ.get("WINDIR", "C:/Windows"))
    local = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local"))
    roots = [Path(tempfile.gettempdir()), windows / "Temp", windows / "Logs/CBS", windows / "SoftwareDistribution/Download",
             windows / "SoftwareDistribution.bak", windows / "System32/catroot2.bak", windows / "System32/spool/PRINTERS"]
    roots += [local / name for name in ("D3DSCache", "NVIDIA/GLCache", "AMD/DxCache", "Steam/htmlcache",
              "EpicGamesLauncher/Saved/webcache", "Riot Games/Riot Client/UX/Cache", "GOG.com/Galaxy/webcache",
              "Electronic Arts/EA Desktop/Cache", "Battle.net/Cache", "Google/Chrome/User Data/Default/Cache",
              "Microsoft/Edge/User Data/Default/Cache")]
    firefox = local / "Mozilla/Firefox/Profiles"
    if firefox.is_dir():
        roots += [profile / "cache2" for profile in firefox.iterdir() if profile.is_dir()]
    return [Path(os.path.abspath(root)) for root in roots]


def file_hash(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def named_streams(path):
    """Inventory NTFS streams; content restoration is limited to the main stream."""
    if os.name != "nt":
        return []
    import ctypes
    from ctypes import wintypes

    class StreamData(ctypes.Structure):
        _fields_ = [("size", ctypes.c_longlong), ("name", wintypes.WCHAR * 296)]

    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.FindFirstStreamW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(StreamData), wintypes.DWORD]
    api.FindFirstStreamW.restype = wintypes.HANDLE
    api.FindNextStreamW.argtypes = [wintypes.HANDLE, ctypes.POINTER(StreamData)]
    api.FindNextStreamW.restype = wintypes.BOOL
    api.FindClose.argtypes = [wintypes.HANDLE]
    api.FindClose.restype = wintypes.BOOL
    data = StreamData()
    handle = api.FindFirstStreamW(str(path), 0, ctypes.byref(data), 0)
    if handle == wintypes.HANDLE(-1).value:
        error = ctypes.get_last_error()
        if error in {1, 38, 87}:  # No streams or filesystem does not support them.
            return []
        raise ctypes.WinError(error)
    streams = []
    try:
        while True:
            if data.name != "::$DATA":
                streams.append({"name": data.name, "size": data.size, "sha256": file_hash(Path(str(path) + data.name))})
            if not api.FindNextStreamW(handle, ctypes.byref(data)):
                error = ctypes.get_last_error()
                if error != 38:
                    raise ctypes.WinError(error)
                break
    finally:
        api.FindClose(handle)
    return sorted(streams, key=lambda row: row["name"])


@contextmanager
def removal_handle(path, overwrite):
    """On Windows hold an exclusive handle through verification and deletion."""
    if os.name != "nt":
        with path.open("r+b" if overwrite else "rb", buffering=0) as stream:
            yield stream, path.unlink
        return
    import ctypes
    from ctypes import wintypes
    import msvcrt

    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                               wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    api.CreateFileW.restype = wintypes.HANDLE
    api.CloseHandle.argtypes = [wintypes.HANDLE]
    api.SetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    api.SetFileInformationByHandle.restype = wintypes.BOOL
    access = 0x80000000 | 0x10000 | (0x40000000 if overwrite else 0)  # Read, delete, optional write.
    handle = api.CreateFileW(str(path), access, 0, None, 3, 0x00200000, None)
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        descriptor = msvcrt.open_osfhandle(handle, os.O_BINARY | (os.O_RDWR if overwrite else os.O_RDONLY))
    except Exception:
        api.CloseHandle(handle)
        raise

    def delete_open_file():
        disposition = wintypes.BOOL(True)
        if not api.SetFileInformationByHandle(handle, 4, ctypes.byref(disposition), ctypes.sizeof(disposition)):
            raise ctypes.WinError(ctypes.get_last_error())

    with os.fdopen(descriptor, "r+b" if overwrite else "rb", buffering=0) as stream:
        yield stream, delete_open_file


@contextmanager
def restore_privilege():
    token = None
    previous = None
    if os.name == "nt":
        import win32api
        import win32con
        import win32security
        try:
            token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_ADJUST_PRIVILEGES | win32con.TOKEN_QUERY)
            privilege = win32security.LookupPrivilegeValue(None, "SeRestorePrivilege")
            previous = win32security.AdjustTokenPrivileges(token, False, [(privilege, win32con.SE_PRIVILEGE_ENABLED)])
        except Exception:
            # Own-file ACL restoration can succeed without this privilege.
            pass
    try:
        yield
    finally:
        if token is not None:
            try:
                if previous:
                    import win32security
                    win32security.AdjustTokenPrivileges(token, False, previous)
            finally:
                token.Close()


class FileRemovalHandler(Handler):
    resource_group = "filesystem.removal"

    def __init__(self, store, allowed_cache_roots=None):
        self.store = store
        self.allowed_cache_roots = allowed_cache_roots

    def _protected(self, path: Path):
        roots: list[Path] = [self.store.root, Path(get_config_dir())]
        frozen_root = getattr(sys, "_MEIPASS", None)
        if frozen_root:
            roots.append(Path(frozen_root))
        return any(path == root or path.is_relative_to(root) for root in roots)

    def _path(self, target):
        raw = target.get("path")
        if not isinstance(raw, str) or not Path(raw).is_absolute() or "\x00" in raw:
            raise RecoveryError("Choose an absolute local file or supported cache path")
        path = Path(os.path.abspath(raw))
        if str(path).startswith("\\\\") or ":" in str(path)[len(path.drive):] or path == path.parent or self._protected(path):
            raise RecoveryError("This recovery/application/system path is protected")
        for ancestor in (path, *path.parents):
            reject_link(ancestor)
        roots = self.allowed_cache_roots if self.allowed_cache_roots is not None else cache_roots()
        if target.get("kind") == "cache":
            if not any(path == root or path.is_relative_to(root) for root in roots):
                raise RecoveryError("This directory is not an approved cache location")
            if path.exists() and not path.is_dir():
                raise RecoveryError("The selected cache location is not a directory")
        elif target.get("kind") in {"file", "shred"}:
            if path.is_dir():
                raise RecoveryError("Choose an individual file; directory deletion requires an approved cache scope")
            windows = Path(os.path.abspath(os.environ.get("WINDIR", "C:/Windows")))
            if path.is_relative_to(windows):
                raise RecoveryError("Windows system files cannot be removed through selected-file cleanup")
        else:
            raise RecoveryError("Invalid file removal scope")
        return path

    def validate(self, target, desired):
        if set(target) != {"path", "kind"} or set(desired) != {"removed", "method", "passes"} or desired["removed"] is not True:
            raise RecoveryError("Invalid file removal request")
        if desired["method"] not in {"delete", "overwrite"} or type(desired["passes"]) is not int or not 1 <= desired["passes"] <= 7:
            raise RecoveryError("Choose deletion or between one and seven overwrite passes")
        if (desired["method"] == "overwrite") != (target["kind"] == "shred"):
            raise RecoveryError("Overwrite operations require an individual selected file")
        self._path(target)

    def resource_identity(self, target):
        return {"path": os.path.normcase(str(self._path(target)))}

    def classify(self, target, desired):
        path = self._path(target)
        risk = Risk.HIGH if desired["method"] == "overwrite" or target["kind"] == "file" else Risk.MEDIUM
        return risk, Capability.NONE if desired["method"] == "overwrite" else Capability.FULL, not path.is_relative_to(Path.home())

    def captured_capability(self, target, desired, original, declared):
        if desired["method"] == "overwrite":
            if any(row.get("links", 1) > 1 or row.get("streams") for row in original["files"]):
                raise RecoveryError("Overwriting hard-linked files or files with named streams is blocked")
            return Capability.NONE
        return Capability.PARTIAL if any(row.get("encrypted_content") is None or row.get("links", 1) > 1 or row.get("streams")
                                         or row.get("special_attributes") for row in original["files"]) else declared

    def _files(self, root, kind):
        if not root.exists():
            return [], []
        if kind in {"file", "shred"}:
            return [root], []
        paths, excluded = [], []
        def walk_error(error):
            raise RecoveryError("A cache directory could not be inspected; no complete file manifest is available") from error

        for folder, directories, files in os.walk(root, followlinks=False, onerror=walk_error):
            for name in directories[:]:
                child = Path(folder) / name
                try:
                    reject_link(child)
                    if self._protected(child):
                        raise RecoveryError("Protected application directory")
                except RecoveryError:
                    directories.remove(name)
                    excluded.append(str(child.relative_to(root)))
            for name in files:
                path = Path(folder) / name
                try:
                    reject_link(path)
                    if self._protected(path):
                        raise RecoveryError("Protected application file")
                except RecoveryError:
                    excluded.append(str(path.relative_to(root)))
                    continue
                paths.append(path)
                if len(paths) > MAX_FILES:
                    raise RecoveryError("This cleanup exceeds the per-transaction file limit; select a smaller scope")
        return sorted(paths), excluded

    def capture(self, target):
        root = self._path(target)
        paths, excluded = self._files(root, target["kind"])
        rows = []
        budget = MAX_TOTAL_BACKUP
        for path in paths:
            reject_link(path)
            info = path.stat()
            if not stat.S_ISREG(info.st_mode):
                raise RecoveryError("Only regular files can be removed")
            content = None
            if target["kind"] != "shred" and info.st_size <= min(MAX_FILE_BACKUP, budget):
                data = path.read_bytes()
                if len(data) != info.st_size:
                    raise ConflictError("A file changed during state capture")
                content = self.store.seal_content(data)
                checksum = hashlib.sha256(data).hexdigest()
                budget -= len(data)
            else:
                checksum = file_hash(path)
            descriptor = None
            if os.name == "nt":
                import win32security
                security = win32security.GetFileSecurity(str(path), 7)
                descriptor = win32security.ConvertSecurityDescriptorToStringSecurityDescriptor(security, 1, 7)
            rows.append({"path": path.name if target["kind"] != "cache" else str(path.relative_to(root)),
                         "size": info.st_size, "sha256": checksum, "mtime_ns": info.st_mtime_ns,
                         "mode": stat.S_IMODE(info.st_mode), "identity": [info.st_dev, info.st_ino],
                         "links": info.st_nlink,
                         "streams": named_streams(path),
                         "special_attributes": getattr(info, "st_file_attributes", 0) & (0x200 | 0x800 | 0x4000),
                         "acl": descriptor, "encrypted_content": content})
        return {"exists": root.exists(), "kind": target["kind"], "removed": not paths, "files": rows, "excluded": excluded}

    def compare_state(self, state):
        return {"exists": state["exists"], "kind": state["kind"], "removed": state["removed"],
                "files": [{key: value for key, value in row.items() if key not in {"encrypted_content", "identity"}}
                          for row in state["files"]]}

    def preview_state(self, state):
        return {**state, "files": [{key: value for key, value in row.items() if key != "encrypted_content"} for row in state["files"]],
                "recovery_notice": "Small files have encrypted content backups. Larger files and overwrite operations cannot be fully restored. "
                                   "Named streams, hard-link relationships and special filesystem attributes require manual recovery. "
                                   "SSD wear levelling, filesystem snapshots and external copies prevent guarantees of physical erasure."}

    def journal_state(self, state):
        return {**state, "files": [{key: value for key, value in row.items() if key != "encrypted_content"} for row in state["files"]]}

    def _entry_path(self, root, kind, row):
        relative = Path(row["path"])
        if relative.is_absolute() or ".." in relative.parts:
            raise RecoveryError("Invalid recovery file location")
        path = root if kind != "cache" else root / relative
        for parent in (path, *path.parents):
            reject_link(parent)
        if self._protected(path):
            raise RecoveryError("Protected recovery path")
        return path

    def apply(self, target, desired):
        raise RecoveryError("File removal requires the immutable approved file manifest")

    def apply_prepared(self, target, desired, original):
        require_transaction()
        root = self._path(target)
        for row in original["files"]:
            path = self._entry_path(root, target["kind"], row)
            info = path.stat()
            if [info.st_dev, info.st_ino] != row["identity"] or file_hash(path) != row["sha256"]:
                raise ConflictError("A selected file changed after preview; remaining files were retained")
            overwrite = desired["method"] == "overwrite"
            if overwrite and (info.st_nlink > 1 or row.get("streams")):
                raise RecoveryError("Overwriting hard-linked files or files with named streams is blocked")
            with removal_handle(path, overwrite) as (stream, delete):
                opened = os.fstat(stream.fileno())
                checksum = hashlib.sha256()
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    checksum.update(block)
                if [opened.st_dev, opened.st_ino] != row["identity"] or checksum.hexdigest() != row["sha256"]:
                    raise ConflictError("The selected file was replaced or modified")
                if overwrite:
                    for _ in range(desired["passes"]):
                        stream.seek(0)
                        remaining = row["size"]
                        while remaining:
                            block = secrets.token_bytes(min(1024 * 1024, remaining))
                            stream.write(block)
                            remaining -= len(block)
                        stream.flush()
                        os.fsync(stream.fileno())
                if os.name != "nt" and [path.stat().st_dev, path.stat().st_ino] != row["identity"]:
                    raise ConflictError("The selected file was replaced before deletion")
                delete()

    def restore(self, target, original):
        require_transaction()
        root = self._path(target)
        missing = []
        for row in original["files"]:
            path = self._entry_path(root, target["kind"], row)
            if path.exists():
                if file_hash(path) != row["sha256"]:
                    raise ConflictError("A newer file exists at the restoration path")
            else:
                if row["encrypted_content"] is None:
                    missing.append(row["path"])
                    continue
                data = self.store.open_content(row["encrypted_content"])
                if hashlib.sha256(data).hexdigest() != row["sha256"]:
                    raise RecoveryError("Recovery content does not match the captured file digest")
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("xb") as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
            os.chmod(path, row["mode"])
            os.utime(path, ns=(row["mtime_ns"], row["mtime_ns"]))
            if os.name == "nt" and row.get("acl"):
                import win32security
                descriptor = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(row["acl"], 1)
                with restore_privilege():
                    protection = 0x80000000 if descriptor.GetSecurityDescriptorControl()[0] & 0x1000 else 0x20000000
                    win32security.SetFileSecurity(str(path), 7 | protection, descriptor)
        if missing:
            raise RecoveryError(f"{len(missing)} files had no content backup and require manual recovery")

    def verify(self, current, expected):
        return current["removed"] is expected["removed"]

    def owns_partial(self, current, original, proposed):
        originals = {row["path"]: row for row in self.compare_state(original)["files"]}
        return all(row["path"] in originals and row == originals[row["path"]] for row in self.compare_state(current)["files"])
