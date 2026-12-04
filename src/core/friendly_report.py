"""Plain-English wording for maintenance results and recovery records.

The technical summary (statuses, verification verdicts, transaction ids) stays
available for people who want it.  This module turns the same data into short
sentences that someone who has never opened Task Manager can act on.

Qt-free so it can be tested without a GUI.
"""

from __future__ import annotations

from datetime import datetime, timedelta
import re

# step id -> (what it is, said while/when it worked, what to tell the user when it did not work)
STEP_WORDING = {
    "recovery_health": ("Safety backup check",
                        "Checked that Ghosty can back up your settings before changing them",
                        "Ghosty's safety backup system isn't working right now, so it skipped the changes that need a backup."),
    "sfc": ("Windows file check",
            "Checked Windows' own files and fixed any that were damaged",
            "Windows couldn't finish checking its own files. Restart your PC and run maintenance again."),
    "dism": ("Windows repair store",
             "Checked and repaired the store Windows uses to fix itself",
             "Windows couldn't repair its repair store. Make sure you're connected to the internet, restart and try again."),
    "dism_cleanup": ("Old update clean-up",
                     "Removed old leftover Windows update files",
                     "Old Windows update files couldn't be removed this time. This is harmless."),
    "wu_reset": ("Windows Update reset",
                 "Reset Windows Update so it can download updates cleanly",
                 "Windows Update couldn't be fully reset. Restart your PC, then open Windows Update to check it works."),
    "gpupdate": ("Policy refresh",
                 "Refreshed Windows' settings rules",
                 "Windows' settings rules couldn't be refreshed. This is normal on home PCs and is harmless."),
    "cleanup_cbs": ("Old Windows logs",
                    "Deleted old Windows log files",
                    "Some old Windows log files are in use and were left alone. This is harmless."),
    "cleanup_shader": ("Graphics cache",
                       "Cleared the graphics cache (games may take a moment longer to load the first time)",
                       "Some graphics cache files are in use. Close your games and try again if you want them removed."),
    "cleanup_wu": ("Update downloads",
                   "Removed already-installed Windows update downloads",
                   "Some update downloads are in use and were left alone. This is harmless."),
    "cleanup_junk": ("Installer leftovers",
                     "Removed leftover graphics driver installers and game launcher caches",
                     "Some leftovers are in use (for example by an open game launcher) and were left alone."),
    "cleanup_temp": ("Temporary files",
                     "Deleted temporary files",
                     "Some temporary files are being used by open apps and were left alone. This is normal."),
    "windows_old": ("Old Windows copy",
                    "Checked for a leftover copy of an older Windows",
                    "Ghosty couldn't check for an older Windows copy. This is harmless."),
    "dll_register": ("Windows components",
                     "Re-registered core Windows components",
                     "Some Windows components couldn't be re-registered. Restart your PC; if apps misbehave, ask for help."),
    "stale_uninstall": ("Broken app entries",
                        "Removed entries for apps that are no longer installed",
                        "Some broken app entries couldn't be removed. This is harmless."),
    "broken_tasks": ("Broken scheduled tasks",
                     "Turned off scheduled tasks that were broken",
                     "Some broken scheduled tasks couldn't be turned off. This is harmless."),
    "shell_ext": ("File Explorer add-ons",
                  "Counted the add-ons loaded into File Explorer",
                  "File Explorer add-ons couldn't be counted. This is harmless."),
    "services": ("Windows background services",
                 "Made sure Windows' important background services are running",
                 "One or more important Windows services wouldn't start. Restart your PC and run maintenance again."),
    "bits_failure": ("Download service",
                     "Set Windows' download service to restart itself if it crashes",
                     "Windows' download service settings couldn't be changed."),
    "flush_dns": ("Internet address cache",
                  "Cleared the internet address cache (helps when websites won't load)",
                  "The internet address cache couldn't be cleared. This is harmless."),
    "network_report": ("Network check",
                       "Checked your network adapters",
                       "Your network adapters couldn't be checked."),
    "network_reset": ("Network reset",
                      "Reset your network settings back to Windows defaults",
                      "Your network settings couldn't be fully reset. Restart your PC; if the internet doesn't work, ask for help."),
    "disk_report": ("Drive health",
                    "Checked the health of your drives",
                    "Ghosty couldn't read your drive health."),
    "trim": ("SSD tune-up",
             "Gave your SSD a tune-up",
             "The SSD tune-up didn't run. If your drive is an older spinning hard drive, this is expected."),
    "chkdsk": ("Drive error check",
               "Checked your main drive for errors",
               "Your drive may have errors. Windows will check it the next time you restart, which can take a while."),
    "tuning": ("Speed settings",
               "Applied faster shutdown and performance settings (you can undo this in Recovery Centre)",
               "The speed settings couldn't be applied, so Ghosty put your previous settings back."),
    "ram_report": ("Memory check",
                   "Checked how much memory is in use",
                   "Ghosty couldn't read memory usage."),
    "hibernation": ("Hibernation",
                    "Turned off hibernation to free up drive space",
                    "Hibernation couldn't be turned off."),
    "verify_sfc": ("Final file check",
                   "Double-checked that Windows' files are healthy",
                   "Windows still reports damaged files. Restart your PC and run maintenance again."),
    "verify_state": ("Final health check",
                     "Did a final check of services and recent errors",
                     "The final health check couldn't complete."),
    "apt_update": ("Software list",
                   "Refreshed the list of available software updates",
                   "The software list couldn't be refreshed. Check your internet connection."),
    "apt_upgrade": ("Software updates",
                    "Installed available software updates",
                    "Some software updates couldn't be installed."),
    "apt_autoremove": ("Unused software",
                       "Removed software that's no longer needed",
                       "Unused software couldn't be removed."),
    "apt_clean": ("Download cache",
                  "Cleared downloaded software packages",
                  "Downloaded software packages couldn't be cleared."),
    "journal": ("Old system logs",
                "Removed old system logs",
                "Old system logs couldn't be removed."),
    "verify_volume": ("Drive check",
                      "Checked your startup drive for problems",
                      "Your startup drive reported a problem. Back up your files and ask for help."),
    "brew_cleanup": ("Homebrew clean-up",
                     "Removed old Homebrew package versions",
                     "Old Homebrew packages couldn't be removed."),
    "unsupported": ("Software updates",
                    "Checked for a supported package manager",
                    "No supported package manager was found, so nothing was changed."),
}

FREED = re.compile(r"Freed ([\d.]+) MB", re.IGNORECASE)
SKIPPED_SAFETY = "recovery protection is unavailable"


def wording(step_id: str, title: str) -> tuple[str, str, str]:
    return STEP_WORDING.get(step_id, (title, title, f"{title} didn't finish."))


def plain_name(step_id: str, title: str) -> str:
    return wording(step_id, title)[0]


def human_size(num_bytes: float) -> str:
    if num_bytes >= 1024 ** 3:
        return f"{num_bytes / 1024 ** 3:.1f} GB"
    if num_bytes >= 1024 ** 2:
        return f"{num_bytes / 1024 ** 2:.0f} MB"
    if num_bytes >= 1024:
        return f"{num_bytes / 1024:.0f} KB"
    return f"{int(num_bytes)} bytes"


def freed_bytes(results: list[dict]) -> int:
    total = 0.0
    for row in results:
        for match in FREED.finditer(row.get("detail") or ""):
            total += float(match.group(1)) * 1048576
    return int(total)


def friendly_summary(summary: dict) -> dict:
    """Headline, tone and short bullet lists describing a maintenance run in plain English."""
    results = summary.get("results", [])
    done, notes, problems, next_steps = [], [], [], []
    for row in results:
        name, success, problem = wording(row.get("id", ""), row.get("title", ""))
        status = row.get("status")
        detail = row.get("detail") or ""
        if row.get("id") == "recovery_health":
            if status != "Succeeded":
                notes.append(problem)
            continue
        if status == "Succeeded":
            done.append(success)
        elif status == "Unverified":
            done.append(success + " (Ghosty couldn't double-check this one)")
        elif status == "Warning":
            notes.append(f"{name}: {problem}")
        elif status == "Failed":
            problems.append(f"{name}: {problem}")
        elif status == "Skipped":
            if "Nothing to do" in detail:
                continue
            if SKIPPED_SAFETY in detail:
                notes.append(f"{name}: skipped to keep your PC safe, because Ghosty couldn't make a backup first.")
            elif "Cancel" in detail:
                notes.append(f"{name}: not done, because maintenance was stopped.")
            else:
                notes.append(f"{name}: skipped.")
    freed = freed_bytes(results)
    outcome = summary.get("outcome", "Failed")
    if summary.get("error"):
        problems.append("Something unexpected went wrong: " + str(summary["error"]))
    if outcome == "Successfully completed":
        tone, headline = "good", "All done! Your PC has had a full tune-up."
        subline = "Everything Ghosty tried worked and was double-checked."
    elif outcome == "Completed with warnings":
        tone, headline = "warning", "All done. A few things are worth knowing."
        subline = "Maintenance finished. Nothing here is urgent — read the notes below when you have a moment."
    elif outcome == "Partially completed":
        tone, headline = "warning", "Mostly done, but some fixes didn't work."
        subline = "Most of the maintenance worked. The items below didn't — follow the tips next to each one."
    else:
        tone, headline = "problem", "Maintenance couldn't fix things this time."
        subline = "None of the repairs worked. Restart your PC and try again; if it happens again, ask for help."
    if freed >= 1048576:
        done.insert(0, f"Freed up {human_size(freed)} of space on your drive")
    if summary.get("restart_recommended"):
        next_steps.append("Restart your PC when you're ready, so Windows can finish the repairs.")
    if any(row.get("recovery") and row.get("id") != "recovery_health" and row.get("status") == "Succeeded"
           for row in results):
        next_steps.append("If anything feels wrong afterwards, open Recovery Centre and choose "
                          "\"Undo a recent change\".")
    if problems:
        next_steps.append("If problems keep coming back, click \"Show technical details\" and share them "
                          "with someone who can help.")
    return {"tone": tone, "headline": headline, "subline": subline, "done": done, "notes": notes,
            "problems": problems, "next_steps": next_steps, "freed_bytes": freed}


def friendly_text(summary: dict) -> str:
    view = friendly_summary(summary)
    lines = [view["headline"], view["subline"], ""]
    for title, rows in (("What Ghosty did", view["done"]), ("Good to know", view["notes"]),
                        ("Didn't work", view["problems"]), ("What to do next", view["next_steps"])):
        if rows:
            lines.append(title)
            lines += [f"  • {row}" for row in rows]
            lines.append("")
    return "\n".join(lines).rstrip()


# ─── Recovery records in plain words ─────────────────────────────────────────

UNDOABLE = {"Completed", "Pending Reboot", "Partial Recovery", "Recovery Required", "Running", "Rolling Back", "Failed"}


def when_text(created: str, now: datetime | None = None) -> str:
    try:
        moment = datetime.fromisoformat(created).astimezone()
    except (TypeError, ValueError):
        return "Unknown time"
    now = now or datetime.now().astimezone()
    clock = moment.strftime("%H:%M")
    if moment.date() == now.date():
        return f"Today at {clock}"
    if moment.date() == (now - timedelta(days=1)).date():
        return f"Yesterday at {clock}"
    return moment.strftime("%d %b %Y at %H:%M")


def change_title(record: dict) -> str:
    label = record.get("label") or "A system change"
    if label.startswith("Full System Maintenance: "):
        return "Full System Maintenance — " + label.split(": ", 1)[1].split(" (")[0]
    return label


def change_state(record: dict, capability: str = "") -> str:
    status = record.get("status", "")
    if status in {"Running", "Rolling Back", "Recovery Required", "Partial Recovery"}:
        return "Interrupted — needs checking"
    if status == "Pending Reboot":
        return "Waiting for a restart"
    if status == "Recovered":
        return "Already undone"
    if status == "Completed":
        if capability == "Fully Recoverable":
            return "Can be undone"
        return "Can be partly undone"
    return status


def can_undo(record: dict) -> bool:
    return record.get("status") in UNDOABLE


def undo_check_text(assessment: dict) -> tuple[bool, bool, str]:
    """(can_go_ahead, needs_admin, explanation) for a rollback assessment in plain words."""
    rows = assessment.get("operations", [])
    if rows and all(row.get("already_restored") for row in rows):
        return False, False, "This change has already been undone — your previous settings are in place."
    if any(row.get("permissions") is False for row in rows):
        return False, True, ("Undoing this needs administrator access. Click \"Restart as administrator\", "
                             "then come back here and try again.")
    if any(row.get("conflict") for row in rows):
        return False, False, ("Some of these settings have been changed since, by Windows, another app or you. "
                              "Undoing it now could overwrite those newer changes, so the simple guide won't do it. "
                              "Ask someone technical to use Advanced tools → Roll Back if you still need it undone.")
    errors = [row.get("error") for row in rows if row.get("error")]
    if errors:
        return False, False, "Ghosty couldn't check this change: " + errors[0]
    limited = [row for row in rows if row.get("capability") != "Fully Recoverable"]
    count = len(rows)
    noun = "setting" if count == 1 else "settings"
    if limited:
        return True, False, (f"Ghosty will put back {count} {noun} as they were before. Some parts of this change "
                             "can't be fully reversed (for example deleted cache files), so a few things may stay "
                             "as they are.")
    return True, False, f"Ghosty will put {count} {noun} back exactly as they were before this change."


def undo_result_text(status: str, message: str = "") -> tuple[bool, str]:
    if status == "Recovered":
        return True, "Done! Your settings are back to how they were. Restarting your PC is a good idea."
    if status == "Partial Recovery":
        return False, ("Ghosty put back what it could, but some parts need a person to look at them. "
                       "Ask someone technical to open Advanced tools.")
    if status == "Recovery Required":
        return False, "Undoing this needs administrator access. Restart Ghosty Tools as administrator and try again."
    return False, "The change couldn't be undone. " + (message or "Ask someone technical to open Advanced tools.")


def health_plain(report: dict) -> tuple[str, str]:
    """(tone, sentence) for a Recovery Engine health report."""
    status = report.get("status")
    if status == "Healthy":
        return "good", "Everything is ready. Ghosty can safely back up and undo its changes."
    if report.get("block_all"):
        return "problem", ("Ghosty's safety backups aren't working, so it won't change any settings until this is "
                           "fixed. Ask someone technical to open Advanced tools → Run Health Check.")
    if report.get("block_high_risk"):
        return "warning", ("Ghosty's safety backups are partly working. Small changes are fine, but bigger ones are "
                           "paused until it's fixed.")
    return "warning", "Ghosty's safety backups mostly work, but something needs a look: " + str(report.get("summary", ""))
