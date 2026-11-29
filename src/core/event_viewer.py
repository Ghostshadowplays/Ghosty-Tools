import sys
import logging
import csv
import base64
import json

from src.core.recovery.powershell import windows_powershell_environment
from src.utils.helpers import run_command

logger = logging.getLogger(__name__)


class EventLogError(RuntimeError):
    """The Windows event query failed or returned an unsupported response."""


EVENT_QUERY = r"""
$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue';
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false);
$p=ConvertFrom-Json $env:GHOSTY_EVENT_QUERY;
$filter=@{LogName=[string]$p.log_name};
if ($null -ne $p.level) {$filter.Level=[int]$p.level};
try {
  $events=@(Get-WinEvent -FilterHashtable $filter -MaxEvents ([int]$p.count) -ErrorAction Stop)
} catch {
  if ($_.FullyQualifiedErrorId -like 'NoMatchingEventsFound*') {$events=@()} else {throw}
};
$rows=@(foreach ($event in $events) {
  try {$description=$event.Message} catch {$description=$null};
  [ordered]@{
    TimeCreated=$(if ($null -ne $event.TimeCreated) {$event.TimeCreated.ToString('yyyy-MM-dd HH:mm:ss zzz')} else {$null});
    LevelDisplayName=$event.LevelDisplayName;
    ProviderName=$event.ProviderName;
    Message=$description
  }
});
ConvertTo-Json -InputObject $rows -Depth 4 -Compress
"""

EVENT_DEFAULTS = {
    "TimeCreated": "Unknown time",
    "LevelDisplayName": "Unknown level",
    "ProviderName": "Unknown provider",
    "Message": "No description is available for this event.",
}


def normalize_events(payload):
    """PowerShell can emit a single object or null instead of an array."""
    if payload is None:
        return []
    if isinstance(payload, dict):
        payload = [payload]
    if not isinstance(payload, list) or any(not isinstance(event, dict) for event in payload):
        raise EventLogError("Windows returned an unexpected event log response.")
    events = []
    for event in payload:
        row = dict(event)
        for field, fallback in EVENT_DEFAULTS.items():
            value = event.get(field)
            if value is not None and not isinstance(value, str):
                raise EventLogError("Windows returned an unexpected event field format.")
            row[field] = value if value and value.strip() else fallback
        events.append(row)
    return events


class EventViewer:
    @staticmethod
    def get_windows_events(log_name="System", level=None, count=100):
        """Read recent events, distinguishing an empty log from a failed query."""
        if sys.platform != "win32":
            return []
        if (not isinstance(log_name, str) or not log_name.strip() or len(log_name) > 256
                or any(character in log_name for character in "\x00\r\n")):
            raise ValueError("Choose a valid Windows event log name.")
        if type(count) is not int or not 1 <= count <= 1000:
            raise ValueError("Event count must be between 1 and 1000.")
        if level is not None and (type(level) is not int or not 0 <= level <= 5):
            raise ValueError("Choose a Windows event level between 0 and 5.")
        encoded = base64.b64encode(EVENT_QUERY.encode("utf-16-le")).decode("ascii")
        cmd = ["powershell.exe", "-NoProfile", "-NonInteractive", "-OutputFormat", "Text", "-EncodedCommand", encoded]
        proc = run_command(cmd, timeout=30, env={**windows_powershell_environment(),
            "GHOSTY_EVENT_QUERY": json.dumps({"log_name": log_name, "level": level, "count": count})})
        if proc.returncode:
            detail = (proc.stderr or "Windows could not read the selected event log.").strip()
            raise EventLogError("Unable to load Windows events: " + detail)
        try:
            output = proc.stdout.lstrip("\ufeff").strip()
            return normalize_events(json.loads(output) if output else None)
        except json.JSONDecodeError as error:
            raise EventLogError("Windows returned unreadable event log data. Please try loading events again.") from error

    @staticmethod
    def export_to_csv(events, filename):
        """Export events to CSV."""
        if not events: return False
        try:
            keys = events[0].keys()
            with open(filename, 'w', newline='', encoding='utf-8') as f:
                dict_writer = csv.DictWriter(f, keys)
                dict_writer.writeheader()
                dict_writer.writerows(events)
            return True
        except Exception as e:
            logger.error(f"Failed to export CSV: {e}")
            return False

    @staticmethod
    def get_friendly_explanation(event_id):
        """Provide a friendly explanation for common event IDs."""
        # Mapping common Windows event IDs to friendly text
        explanations = {
            6005: "The Event Log service was started. This occurs at boot.",
            6006: "The Event Log service was stopped. This occurs at shutdown.",
            7036: "A service changed its state (e.g., started or stopped).",
            10016: "A DCOM permission error. Usually harmless and common on Windows.",
            41: "The system has rebooted without cleanly shutting down first (Kernel-Power).",
        }
        return explanations.get(event_id, "No specific explanation available for this Event ID.")
