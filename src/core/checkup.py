"""One-click PC check-up for people who aren't technical.

Every check is read-only. ``gather`` collects facts (each one optional: a fact that can't be read is simply
left out), ``evaluate`` turns facts into plain-English traffic-light items, and each item names the one tool
that fixes it. Keeping the two halves apart means the wording and thresholds are tested without a real PC.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import time
from datetime import datetime

logger = logging.getLogger(__name__)

LEVELS = ("red", "amber", "green", "grey")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
GB = 1024 ** 3

# Thresholds (kept here so tests and the wording agree).
DISK_RED_FREE, DISK_AMBER_FREE = 10, 20          # percent free on the system drive
JUNK_AMBER_BYTES = 1 * GB                        # temporary files worth a clean-up
MEMORY_AMBER = 85                                # percent in use right now
UPDATE_AMBER_DAYS, UPDATE_RED_DAYS = 35, 60      # days since Windows last installed an update
JUNK_FILE_LIMIT = 150_000                        # stop counting after this many files (keeps the check quick)

REBOOT_KEYS = (
    r"SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired",
    r"SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending",
    r"SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\PackagesPending",
)


def human_size(size: float) -> str:
    for unit in ("bytes", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit in ("bytes", "KB") else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


# ── Facts ────────────────────────────────────────────────────────────────────

def reboot_pending() -> bool | None:
    """True when Windows Update or servicing is waiting for a restart (None if it can't be read)."""
    if sys.platform == "win32":
        try:
            import winreg
        except ImportError:
            return None
        for key in REBOOT_KEYS:
            try:
                winreg.CloseKey(winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key))
                return True
            except OSError:
                continue
        return False
    return os.path.exists("/var/run/reboot-required")


def system_drive() -> str:
    return (os.environ.get("SystemDrive", "C:") + "\\") if sys.platform == "win32" else "/"


def junk_bytes(admin: bool, now: float | None = None) -> int | None:
    """Size of the files Quick Cleanup would actually remove (same folders, same age rule)."""
    if sys.platform != "win32":
        return None
    from src.core.cleanup_engine import CleanupEngine
    now = now or time.time()
    total, files = 0, 0
    for _name, root, min_age, needs_admin in CleanupEngine().quick_cleanup_areas(admin):
        if needs_admin and not admin:
            continue
        stack = [root]
        while stack and files < JUNK_FILE_LIMIT:
            try:
                entries = list(os.scandir(stack.pop()))
            except OSError:
                continue
            for entry in entries:
                try:
                    if entry.is_symlink():
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        stack.append(entry.path)
                    else:
                        stat = entry.stat(follow_symlinks=False)
                        files += 1
                        if now - stat.st_mtime >= min_age:
                            total += stat.st_size
                except OSError:
                    continue
    return total


def _powershell(script: str, timeout: int = 20) -> str:
    result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                            capture_output=True, text=True, timeout=timeout, creationflags=NO_WINDOW)
    return result.stdout.strip()


def days_since_windows_update(now: datetime | None = None) -> int | None:
    """Days since the newest installed Windows update (hotfix list), or None if unknown."""
    if sys.platform != "win32":
        return None
    try:
        out = _powershell("Get-CimInstance Win32_QuickFixEngineering | Where-Object InstalledOn | "
                          "Sort-Object InstalledOn | Select-Object -Last 1 | "
                          "ForEach-Object { $_.InstalledOn.ToString('yyyy-MM-dd') }")
        newest = datetime.strptime(out.splitlines()[-1].strip(), "%Y-%m-%d")
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None
    return max(0, ((now or datetime.now()) - newest).days)


def drive_health() -> list[dict] | None:
    """[{name, status}] for every physical drive, from Windows Storage (no admin needed)."""
    if sys.platform != "win32":
        return None
    try:
        out = _powershell("Get-PhysicalDisk | Select-Object FriendlyName, HealthStatus | ConvertTo-Json -Compress")
        data = json.loads(out) if out else []
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    data = [data] if isinstance(data, dict) else data
    return [{"name": str(d.get("FriendlyName") or "Drive").strip(), "status": str(d.get("HealthStatus") or "")}
            for d in data if isinstance(d, dict)]


def security_report() -> list | None:
    """The full security scan (the same one the Security page runs)."""
    from src.core.security_scanner import SecurityScanner
    return SecurityScanner().get_report() or None


def security_findings(report, platform: str = sys.platform) -> list[dict] | None:
    from src.core.security_findings import findings_from_report
    if not report:
        return None
    return [dict(finding.data(), urgency=finding.urgency) for finding in findings_from_report(report, platform)]


def gather(admin: bool, app_update: bool | None = None, progress=lambda text: None) -> dict:
    """Collect every fact the check-up needs. Each step is independent; a failure leaves that fact out."""
    import psutil
    facts: dict = {"platform": sys.platform, "app_update": app_update}
    steps = [
        ("Checking security settings…", "security_report", security_report),
        ("Checking free space…", "disk", lambda: psutil.disk_usage(system_drive())._asdict()),
        ("Looking for junk files…", "junk_bytes", lambda: junk_bytes(admin)),
        ("Checking memory…", "memory_percent", lambda: psutil.virtual_memory().percent),
        ("Checking for a pending restart…", "reboot_pending", reboot_pending),
        ("Checking Windows updates…", "update_days", days_since_windows_update),
        ("Checking drive health…", "drives", drive_health),
    ]
    for text, key, read in steps:
        progress(text)
        try:
            facts[key] = read()
        except Exception as error:  # one broken check must never stop the others
            logger.warning("Check-up step %s failed: %s", key, error)
            facts[key] = None
    facts["security"] = security_findings(facts["security_report"])
    return facts


# ── Verdicts ─────────────────────────────────────────────────────────────────

def _item(key, level, title, detail="", action=None, action_label=""):
    return {"key": key, "level": level, "title": title, "detail": detail, "action": action,
            "action_label": action_label if action else ""}


def _security_item(findings):
    if findings is None:
        return _item("security", "grey", "Security couldn't be checked",
                     "Open the Security page and run a full scan.", "security", "Open Security")
    red = [f for f in findings if f.get("urgency") == "red"]
    amber = [f for f in findings if f.get("urgency") == "amber"]
    passed = sum(f.get("urgency") == "green" for f in findings)
    if red:
        names = ", ".join(f["name"] for f in red[:2]) + ("…" if len(red) > 2 else "")
        noun = "problem needs" if len(red) == 1 else "problems need"
        return _item("security", "red", f"{len(red)} security {noun} fixing", names, "security", "Show me")
    if amber:
        names = ", ".join(f["name"] for f in amber[:2]) + ("…" if len(amber) > 2 else "")
        noun = "setting is" if len(amber) == 1 else "settings are"
        return _item("security", "amber", f"{len(amber)} security {noun} worth a look", names, "security", "Show me")
    return _item("security", "green", "Security looks good", f"{passed} checks passed.")


def _disk_item(disk, platform):
    if not disk:
        return None
    free_pct = 100 - disk["percent"]
    detail = f"{human_size(disk['free'])} free of {human_size(disk['total'])}."
    action, label = ("cleanup", "Free up space") if platform == "win32" else ("maintenance", "Tidy up")
    if free_pct < DISK_RED_FREE:
        return _item("disk", "red", "Your main drive is almost full",
                     detail + " A full drive makes the PC slow and can stop updates installing.", action, label)
    if free_pct < DISK_AMBER_FREE:
        return _item("disk", "amber", "Your main drive is getting full", detail, action, label)
    return _item("disk", "green", "Plenty of free space", detail)


def _junk_item(size):
    if size is None:
        return None
    if size >= JUNK_AMBER_BYTES:
        return _item("junk", "amber", f"About {human_size(size)} of junk files can go",
                     "Temporary files and caches that Windows and your apps rebuild by themselves.",
                     "quick_cleanup", "Clean up")
    return _item("junk", "green", "Not much junk to clean", f"About {human_size(size)} of temporary files.")


def _memory_item(percent):
    if percent is None:
        return None
    if percent >= MEMORY_AMBER:
        return _item("memory", "amber", f"Memory is {percent:.0f}% full right now",
                     "Closing apps you aren't using will make the PC feel quicker.", "processes", "See what's using it")
    return _item("memory", "green", "Memory is fine", f"{percent:.0f}% in use.")


def _reboot_item(pending):
    if pending is None:
        return None
    if pending:
        return _item("reboot", "amber", "Restart to finish installing updates",
                     "Updates are waiting for a restart. Save your work and restart when it suits you.")
    return _item("reboot", "green", "No restart needed")


def _update_item(days):
    if days is None:
        return None
    detail = "Last update installed today." if days == 0 else \
        f"Last update installed {days} day{'s' if days != 1 else ''} ago."
    if days >= UPDATE_RED_DAYS:
        return _item("updates", "red", "Windows is missing updates",
                     detail + " Updates fix security holes, so it's worth catching up.", "updates", "Check for updates")
    if days >= UPDATE_AMBER_DAYS:
        return _item("updates", "amber", "Windows updates are a bit behind", detail, "updates", "Check for updates")
    return _item("updates", "green", "Windows updates are recent", detail)


def _drive_item(drives):
    if not drives:
        return None
    bad = [d for d in drives if d["status"] and d["status"].lower() != "healthy"]
    if bad:
        names = ", ".join(f"{d['name']} ({d['status']})" for d in bad)
        return _item("drives", "red", "A drive is reporting problems",
                     names + ". Back up anything important soon.", "hardware", "Details")
    noun = "drive reports" if len(drives) == 1 else "drives report"
    return _item("drives", "green", f"{len(drives)} {noun} healthy")


def _app_item(available):
    if available is None:
        return None
    if available:
        return _item("app", "amber", "A new version of Ghosty Tools is out", "", "app_update", "Update")
    return _item("app", "green", "Ghosty Tools is up to date")


def evaluate(facts: dict) -> list[dict]:
    """Facts → items, worst first. Facts that couldn't be read produce no item (except security)."""
    platform = facts.get("platform", sys.platform)
    items = [
        _security_item(facts.get("security")),
        _disk_item(facts.get("disk"), platform),
        _junk_item(facts.get("junk_bytes")),
        _update_item(facts.get("update_days")),
        _drive_item(facts.get("drives")),
        _memory_item(facts.get("memory_percent")),
        _reboot_item(facts.get("reboot_pending")),
        _app_item(facts.get("app_update")),
    ]
    items = [item for item in items if item]
    return sorted(items, key=lambda item: LEVELS.index(item["level"]))


def headline(items: list[dict]) -> tuple[str, str]:
    """(level, sentence) summarising the whole check-up."""
    red = sum(item["level"] == "red" for item in items)
    amber = sum(item["level"] == "amber" for item in items)
    if red:
        return "red", f"Found {red} thing{'s' if red != 1 else ''} to fix" + \
            (f" and {amber} worth a look." if amber else ".")
    if amber:
        return "amber", f"Your PC is in good shape. {amber} thing{'s are' if amber != 1 else ' is'} worth a look."
    return "green", "Everything looks good. Nothing needs doing."


# ── Remembering the last check-up ────────────────────────────────────────────

def _path() -> str:
    from src.utils.helpers import get_config_dir
    return os.path.join(get_config_dir(), "last_checkup.json")


def save(items: list[dict], when: datetime | None = None, path: str | None = None) -> None:
    try:
        with open(path or _path(), "w", encoding="utf-8") as handle:
            json.dump({"time": (when or datetime.now()).isoformat(timespec="minutes"), "items": items}, handle)
    except OSError as error:
        logger.warning("Couldn't save the check-up: %s", error)


def load(path: str | None = None) -> dict | None:
    try:
        with open(path or _path(), encoding="utf-8") as handle:
            data = json.load(handle)
        datetime.fromisoformat(data["time"])
        return data if isinstance(data.get("items"), list) else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def when_text(iso: str, now: datetime | None = None) -> str:
    when, now = datetime.fromisoformat(iso), now or datetime.now()
    days = (now.date() - when.date()).days
    if days == 0:
        return f"today at {when:%H:%M}"
    if days == 1:
        return f"yesterday at {when:%H:%M}"
    return f"{days} days ago"
