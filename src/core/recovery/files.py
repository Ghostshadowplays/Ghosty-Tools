"""Bounded encrypted file recovery and explicitly irreversible overwriting."""

import base64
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

    def _protected(self, path):
        roots = [self.store.root, Path(get_config_dir())]
        if getattr(sys, "_MEIPASS", None):
            roots.append(Path(sys._MEIPASS))
        return any(path == root or path.is_relative_to(root) for root in roots)

    def _path(self, target):
        raw = target.get("path")
        if not isinstance(raw, str) or not Path(raw).is_absolute() or "\x00" in raw:
            raise RecoveryError("Choose an absolute local file or supported cache path")
        path = Path(os.path.abspath(raw))
        if str(path).startswith("\\\\") or path == path.parent or self._protected(path):
            raise RecoveryError("This recovery/application/system path is protected")
        for ancestor in (path, *path.parents):
            reject_link(ancestor)
        roots = self.allowed_cache_roots if self.allowed_cache_roots is not None else cache_roots()
        if target.get("kind") == "cache":
            if not any(path == root or path.is_relative_to(root) for root in roots):
                raise RecoveryError("This directory is not an approved cache location")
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
            return Capability.NONE
        return Capability.PARTIAL if any(row.get("encrypted_content") is None or row.get("links", 1) > 1 for row in original["files"]) else declared

    def _files(self, root, kind):
        if not root.exists():
            return [], []
        if kind in {"file", "shred"}:
            return [root], []
        paths, excluded = [], []
        for folder, directories, files in os.walk(root, followlinks=False):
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
                descriptor = base64.b64encode(security.GetSecurityDescriptorBinaryForm()).decode("ascii")
            rows.append({"path": path.name if target["kind"] != "cache" else str(path.relative_to(root)),
                         "size": info.st_size, "sha256": checksum, "mtime_ns": info.st_mtime_ns,
                         "mode": stat.S_IMODE(info.st_mode), "identity": [info.st_dev, info.st_ino],
                         "links": info.st_nlink,
                         "acl": descriptor, "encrypted_content": content})
        return {"exists": root.exists(), "kind": target["kind"], "removed": not paths, "files": rows, "excluded": excluded}

    def compare_state(self, state):
        return {"exists": state["exists"], "kind": state["kind"], "removed": state["removed"],
                "files": [{key: value for key, value in row.items() if key not in {"encrypted_content", "identity"}}
                          for row in state["files"]]}

    def preview_state(self, state):
        return {**state, "files": [{key: value for key, value in row.items() if key != "encrypted_content"} for row in state["files"]],
                "recovery_notice": "Small files have encrypted content backups. Larger files and overwrite operations cannot be fully restored. "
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
            if desired["method"] == "overwrite":
                if info.st_nlink > 1:
                    raise RecoveryError("Overwriting a hard-linked file could affect other paths and is blocked")
                with path.open("r+b", buffering=0) as stream:
                    opened = os.fstat(stream.fileno())
                    if [opened.st_dev, opened.st_ino] != row["identity"]:
                        raise ConflictError("The selected file was replaced")
                    for _ in range(desired["passes"]):
                        stream.seek(0)
                        remaining = row["size"]
                        while remaining:
                            block = secrets.token_bytes(min(1024 * 1024, remaining))
                            stream.write(block)
                            remaining -= len(block)
                        stream.flush()
                        os.fsync(stream.fileno())
            if [path.stat().st_dev, path.stat().st_ino] != row["identity"]:
                raise ConflictError("The selected file was replaced before deletion")
            path.unlink()

    def restore(self, target, original):
        require_transaction()
        root = self._path(target)
        missing = []
        for row in original["files"]:
            path = self._entry_path(root, target["kind"], row)
            if path.exists():
                if file_hash(path) != row["sha256"]:
                    raise ConflictError("A newer file exists at the restoration path")
                continue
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
                descriptor = win32security.SECURITY_DESCRIPTOR(base64.b64decode(row["acl"], validate=True))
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
