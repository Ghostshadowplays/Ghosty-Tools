"""Hand a support request from Ghosty Tools to the GhostyWare intake form.

The form details travel in the URL fragment (``#ghosty=<base64url JSON>``). Browsers never send
the fragment to the server, so names, phone numbers and system details stay out of server and
CDN logs; the form's own script reads it, fills the fields and strips it from the address bar.
The full report is too large for a URL, so it goes to the clipboard and the form attaches it on paste.
"""

import base64
import json
import platform
import subprocess
from datetime import date

INTAKE_URL = "https://ghostyware.com/intake/intake_form"
HANDOFF_VERSION = 1

# Services offered on the intake form (values must match the site's choices exactly)
SERVICE_DIAGNOSTICS = "Diagnostics only"
SERVICE_REPAIR = "Repair hardware issue(s)"
SERVICE_UPGRADE = "Upgrade"
SERVICE_DATA_RECOVERY = "Data recovery attempt"

# Placeholder strings OEMs leave in firmware instead of a real model name
_JUNK_MODELS = {"", "to be filled by o.e.m.", "system product name", "system manufacturer",
                "default string", "not applicable", "none", "o.e.m.", "unknown", "all series"}

MAX_TEXT = 700        # characters kept from the user's own description
MAX_ISSUES = 8        # detected issues carried in the link (the full list is in the report)


def _clean(value):
    value = " ".join(str(value or "").split())
    return "" if value.lower() in _JUNK_MODELS else value


def device_model(run=subprocess.run):
    """Best-effort "Manufacturer Model" for this computer, or '' when the firmware doesn't say."""
    system = platform.system()
    try:
        if system == "Windows":
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            result = run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                          "$c = Get-CimInstance Win32_ComputerSystem; $b = Get-CimInstance Win32_BaseBoard; "
                          "\"$($c.Manufacturer)|$($c.Model)|$($b.Manufacturer)|$($b.Product)\""],
                         capture_output=True, text=True, timeout=15, creationflags=flags)
            fields = ((result.stdout or "").strip().split("|") + ["", "", "", ""])[:4]
            maker, model, board_maker, board = (_clean(f) for f in fields)
            if not model and board:
                # Custom-built PCs leave the model as "System Product Name"; the motherboard is the next best thing
                return f"Custom PC - {board if board.lower().startswith(board_maker.lower()) else (board_maker + ' ' + board).strip()} motherboard"[:120]
        elif system == "Darwin":
            result = run(["sysctl", "-n", "hw.model"], capture_output=True, text=True, timeout=5)
            maker, model = "Apple", (result.stdout or "").strip()
        else:
            def read(name):
                try:
                    with open(f"/sys/class/dmi/id/{name}", encoding="utf-8") as fh:
                        return fh.read().strip()
                except OSError:
                    return ""
            maker, model = read("sys_vendor"), read("product_name")
    except (OSError, subprocess.SubprocessError, ValueError):
        return ""
    maker, model = _clean(maker), _clean(model)
    if maker and model.lower().startswith(maker.lower()):
        return model[:120]
    return " ".join(part for part in (maker, model) if part)[:120]


def detect_issues(security_results=None, disks=None, diagnostics=None, memory_percent=None):
    """Plain-English problems worth a technician's attention, most serious first.

    security_results: [(message, severity), ...] from the security scan
    disks:            [(mountpoint, percent_used), ...]
    diagnostics:      [{'name', 'status', 'message'}, ...] from self-diagnostics
    """
    issues = []
    for entry in security_results or []:
        message, severity = entry[0], entry[1]
        if severity in ("Critical", "High"):
            issues.append(f"Security ({severity.lower()}): {message}")
    for mount, percent in disks or []:
        if percent >= 90:
            issues.append(f"Drive {mount} is {percent:.0f}% full")
    for result in diagnostics or []:
        if str(result.get("status", "")).upper() not in ("OK", "PASS", "PASSED", "INFO"):
            issues.append(f"Self-check {result.get('name', '')}: {result.get('message', '')}".strip())
    if memory_percent is not None and memory_percent >= 90:
        issues.append(f"Memory is {memory_percent:.0f}% used")
    return issues


def suggest_services(issues):
    """Diagnostics is always a safe start; the client adds or removes the rest on the form."""
    return [SERVICE_DIAGNOSTICS]


def build_payload(name="", phone="", email="", problem="", device="", specs="", issues=(),
                  services=None, tool_version=""):
    issues = [str(i)[:160] for i in issues][:MAX_ISSUES]
    return {
        "v": HANDOFF_VERSION,
        "name": str(name).strip()[:120],
        "phone": str(phone).strip()[:50],
        "email": str(email).strip()[:120],
        "device": str(device).strip()[:120],
        "problem": str(problem).strip()[:MAX_TEXT],
        "specs": str(specs).strip()[:200],
        "issues": issues,
        "services": list(services if services is not None else suggest_services(issues)),
        "tool": str(tool_version)[:20],
        "date": date.today().isoformat(),
    }


def encode_payload(payload):
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_payload(token):
    """Inverse of encode_payload (used by tests; the site does the same in JavaScript)."""
    padded = token + "=" * (-len(token) % 4)
    return json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))


def handoff_url(payload, base=INTAKE_URL):
    return f"{base}#ghosty={encode_payload(payload)}"


def support_block(device="", specs="", issues=()):
    """The [SUPPORT REQUEST] section at the top of the report; the intake form reads it on paste."""
    lines = ["[SUPPORT REQUEST]",
             f"  Device Model : {device or 'Not reported by this computer'}",
             f"  System       : {specs or 'Unknown'}",
             "  Detected Issues:"]
    lines += [f"    - {issue}" for issue in issues] or ["    - None found"]
    return lines
