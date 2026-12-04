"""Structured security findings and recommendations.

``SecurityScanner.get_report()`` keeps returning its original
``(text, severity, action_key)`` tuples for compatibility.  This module turns
those results into complete findings: what was detected, why it matters, what
to do, whether Ghosty Tools can resolve it safely and whether the change is
reversible.  Passing checks and checks that could not run are reported as
*Informational*, never as vulnerabilities.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import re

SEVERITIES = ("Critical", "High", "Medium", "Low", "Informational")
SEVERITY_RANK = {name: index for index, name in enumerate(SEVERITIES)}

# Actions that have a validated recovery plan (see recovery.integration.security_operations)
# and their recovery classification.  Anything not listed is "not resolved automatically".
RESOLVABLE_ACTIONS = {
    "enable_firewall": ("Fully Recoverable", "Enables Windows Firewall on the Domain, Private and Public profiles.",
                        "Programs that relied on unrestricted inbound access may need an explicit firewall rule."),
    "enable_uac": ("Fully Recoverable", "Sets EnableLUA=1 so User Account Control prompts for elevation.",
                   "Requires a restart. Some legacy programs may start asking for administrator approval."),
    "enable_windows_update": ("Fully Recoverable", "Removes the NoAutoUpdate policy value so Windows Update runs automatically.",
                              "Windows will download and install updates on its normal schedule."),
    "disable_guest": ("Fully Recoverable", "Disables the built-in Guest account.",
                      "Anyone who used the Guest account will no longer be able to sign in with it."),
    "enable_defender_rt": ("Fully Recoverable", "Turns on Microsoft Defender real-time protection.",
                           "Tamper Protection or another antivirus product may prevent this change."),
    "disable_smbv1": ("Partially Recoverable", "Disables the SMBv1 optional feature.",
                      "Very old NAS devices or printers that only speak SMBv1 will stop working. Re-enabling may need a restart."),
    "disable_rdp": ("Fully Recoverable", "Disables Remote Desktop and its firewall rules.",
                    "Remote Desktop sessions to this PC will stop working. Do not run this over a remote session."),
    "enable_rdp": ("Fully Recoverable", "Enables Remote Desktop and its firewall rules.",
                   "This PC will accept Remote Desktop connections from the network."),
    "enable_ufw": ("Manual Recovery Required", "Runs 'ufw enable' to activate the Linux firewall.",
                   "Existing SSH sessions may be dropped if no allow rule exists. Undo with 'sudo ufw disable'."),
}


@dataclass
class Finding:
    name: str
    severity: str
    explanation: str
    why_it_matters: str
    detected: str
    recommendation: str
    category: str = "security"
    status: str = "issue"            # issue | pass | unavailable
    action_key: str | None = None
    can_resolve: bool = False
    reversible: str = "Not applicable"
    proposed_change: str = ""
    consequences: str = ""
    check: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def is_vulnerability(self) -> bool:
        return self.status == "issue" and self.severity != "Informational"

    @property
    def urgency(self) -> str:
        """Traffic-light level: red (fix now), amber (look at it), green (fine), grey (couldn't check)."""
        if self.status == "pass":
            return "green"
        if self.status != "issue":
            return "grey"
        if self.severity in ("Critical", "High"):
            return "red"
        if self.severity in ("Medium", "Low"):
            return "amber"
        return "green"  # an informational note, nothing to fix

    def data(self) -> dict:
        return asdict(self)

    def as_tuple(self):
        return self.name, self.severity, self.action_key


# (check id, pattern, status, overridden severity or None, explanation, why it matters, recommendation)
CATALOG = [
    ("defender", r"Defender passive", "pass", "Informational",
     "Microsoft Defender is in passive mode because another antivirus product is active.",
     "Only one real-time antivirus engine should be active; passive mode is expected here.",
     "No action needed. Keep the other antivirus product up to date."),
    ("defender", r"Defender.*Real-time Protection Enabled", "pass", "Informational",
     "Microsoft Defender real-time protection is on.", "Real-time scanning blocks known malware as files are opened.",
     "No action needed."),
    ("defender", r"Real-time Protection is Off", "issue", None,
     "Microsoft Defender real-time protection is turned off and no other active antivirus was detected.",
     "Without real-time scanning, malware can run without being checked.",
     "Turn real-time protection back on, or install and enable another antivirus product."),
    ("firewall", r"Firewall Disabled", "issue", None,
     "Windows Firewall is turned off on at least one network profile.",
     "Services listening on this PC can be reached from the network without filtering.",
     "Enable Windows Firewall on every profile."),
    ("firewall", r"Firewall Enabled", "pass", "Informational", "Windows Firewall is on for every profile.",
     "Inbound connections are filtered.", "No action needed."),
    ("uac", r"^UAC Disabled", "issue", None, "User Account Control is disabled (EnableLUA=0).",
     "Every program runs with full administrator rights, so malware can change the system without a prompt.",
     "Re-enable User Account Control and restart."),
    ("uac", r"^UAC Enabled", "pass", "Informational", "User Account Control is enabled.",
     "Administrator changes require approval.", "No action needed."),
    ("smbv1", r"SMBv1 Enabled", "issue", None, "The legacy SMBv1 file-sharing protocol is installed.",
     "SMBv1 has no modern protections and was used by worms such as WannaCry.",
     "Disable SMBv1 unless a very old device on your network requires it."),
    ("smbv1", r"SMBv1 Disabled", "pass", "Informational", "SMBv1 is disabled.", "The legacy protocol cannot be abused.",
     "No action needed."),
    ("shares", r"Active Network Shares", "pass", "Informational",
     "This PC shares folders on the network. Administrative shares (C$, ADMIN$, IPC$) are normal on Windows.",
     "Shares are only a risk when they grant broader access than intended.",
     "Review shared folders and their permissions in Computer Management if you did not create them."),
    ("shares", r"No Active Network Shares", "pass", "Informational", "No folders are shared.", "Nothing is exposed.",
     "No action needed."),
    ("rdp", r"Remote Desktop \(RDP\) is Enabled", "issue", None, "Remote Desktop is enabled.",
     "RDP is a common target for password-guessing attacks when reachable from untrusted networks.",
     "Disable Remote Desktop if you do not use it, or restrict it to trusted networks and use strong passwords."),
    ("rdp", r"Remote Desktop \(RDP\) is Disabled", "pass", "Informational", "Remote Desktop is disabled.",
     "Remote Desktop cannot be used to sign in to this PC.", "No action needed. Enable it only if you need it."),
    ("updates", r"Updates Disabled via Policy", "issue", None,
     "A group policy value (NoAutoUpdate) prevents automatic Windows Updates.",
     "Security fixes are not installed, leaving known vulnerabilities open.",
     "Remove the policy so Windows Update can install security fixes."),
    ("updates", r"Automatic Updates Active", "pass", "Informational", "Automatic Windows Updates are allowed.",
     "Security fixes are installed on schedule.", "No action needed."),
    ("autorun", r"autorun entries detected \(review", "issue", "Low",
     "An unusually large number of programs start automatically.",
     "Unknown startup entries can indicate unwanted software and slow down sign-in.",
     "Review startup programs in the Startup Manager and disable anything you do not recognise."),
    ("autorun", r"autorun entries \(normal", "pass", "Informational", "Startup program count is in the normal range.",
     "", "No action needed."),
    ("bitlocker", r"BitLocker Encryption is Active", "pass", "Informational", "The system drive is encrypted with BitLocker.",
     "Data on the drive is protected if the device is lost or stolen.", "No action needed. Keep your BitLocker recovery key safe."),
    ("bitlocker", r"BitLocker Not Active", "issue", None, "The system drive is not encrypted with BitLocker.",
     "If the device is lost or stolen, data on the drive can be read by removing the disk.",
     "Enable BitLocker or Device Encryption if your Windows edition supports it, and back up the recovery key."),
    ("guest", r"Guest Account is Enabled", "issue", None, "The built-in Guest account is enabled.",
     "Anyone with physical or network access may be able to sign in without a password.", "Disable the Guest account."),
    ("guest", r"Guest Account is Disabled", "pass", "Informational", "The Guest account is disabled.", "", "No action needed."),
    ("ports", r"Risky ports open", "issue", None, "Services commonly targeted by attackers are listening for connections.",
     "Exposed legacy or remote-access services increase the attack surface.",
     "Identify the owning process in Port Manager and close or firewall ports you do not need."),
    ("ports", r"ports listening \(review", "issue", "Low", "More listening ports than usual were found.",
     "Each listening service is a possible entry point.", "Review listening ports in Port Manager."),
    ("ports", r"ports listening \(normal", "pass", "Informational", "Listening ports are in the normal range.", "",
     "No action needed."),
    ("ufw", r"UFW Firewall is Inactive", "issue", None, "The Uncomplicated Firewall (ufw) is installed but inactive.",
     "Services listening on this machine are reachable without filtering.",
     "Add allow rules for services you need (for example 'sudo ufw allow ssh'), then enable ufw."),
    ("ufw", r"UFW Firewall is Active", "pass", "Informational", "ufw is active.", "", "No action needed."),
    ("ufw", r"ufw firewall not found", "unavailable", "Informational",
     "ufw is not installed. Another firewall such as firewalld or nftables may be in use.",
     "This check cannot determine whether another firewall is active.",
     "Confirm that your distribution's firewall is enabled."),
    ("ssh", r"SSH Service is Active", "pass", "Informational", "The SSH server is running.",
     "SSH is secure when key authentication is used and root login is disabled.",
     "Keep SSH only if you use it; prefer key-based authentication."),
    ("ssh", r"SSH Service is Inactive|SSH service not found", "pass", "Informational", "The SSH server is not running.", "",
     "No action needed."),
    ("ssh_root", r"SSH Root Login is Enabled", "issue", None, "sshd allows direct root login.",
     "Attackers only need to guess one password to gain full control.",
     "Set 'PermitRootLogin no' (or 'prohibit-password') in /etc/ssh/sshd_config and restart sshd."),
    ("ssh_root", r"SSH Root Login is Disabled", "pass", "Informational", "Direct root login over SSH is not enabled.", "",
     "No action needed."),
    ("sudo", r"sudo NOPASSWD rule", "issue", None, "A sudoers rule allows commands as root without a password.",
     "Any process running as that user can gain root silently.", "Remove NOPASSWD unless it is required for automation."),
    ("sudo", r"No sudo NOPASSWD", "pass", "Informational", "No passwordless sudo rules were found.", "", "No action needed."),
    ("permissions", r"World-writable sensitive directory", "issue", None,
     "A system directory can be modified by any user.", "Any local user could replace system files or binaries.",
     "Restore restrictive permissions (for example 'sudo chmod o-w <directory>')."),
    ("permissions", r"No world-writable", "pass", "Informational", "System directories have restrictive permissions.", "",
     "No action needed."),
]

UNAVAILABLE = re.compile(r"^(Could not|Error checking|Error |.*assessment is unavailable)", re.IGNORECASE)


def _resolution(action_key, platform):
    if not action_key or action_key == "tamper_protected":
        return False, "Not applicable", "", ""
    if action_key.startswith("account:"):
        return False, "Depends on the selected account action", "Opens Account Management for review.", ""
    if action_key in RESOLVABLE_ACTIONS:
        capability, change, consequences = RESOLVABLE_ACTIONS[action_key]
        # On Windows these run through the recovery engine with snapshot and verification.
        managed = platform == "win32" or action_key == "enable_ufw"
        return managed, capability, change, consequences
    return False, "Not resolved automatically", "", ""


def finding_from_result(entry, platform: str = "win32") -> Finding:
    """Turn one ``(text, severity[, action])`` tuple into a complete Finding."""
    text = str(entry[0]) if len(entry) > 0 else "Unknown result"
    severity = str(entry[1]) if len(entry) > 1 else "Informational"
    action = entry[2] if len(entry) > 2 else None
    if severity not in SEVERITY_RANK:
        severity = "Informational"
    can_resolve, reversible, change, consequences = _resolution(action, platform)
    if UNAVAILABLE.match(text):
        return Finding(name=text, severity="Informational", status="unavailable", detected=text, check="unavailable",
                       explanation="This check could not complete, so its result is unknown.",
                       why_it_matters="An unknown result is not evidence of a vulnerability, but the setting was not verified.",
                       recommendation="Run Ghosty Tools as administrator and scan again, or verify this setting manually.",
                       action_key=action, can_resolve=False)
    for check, pattern, status, override, explanation, why, recommendation in CATALOG:
        if re.search(pattern, text, re.IGNORECASE):
            final = override or severity
            if status == "pass":
                final = "Informational"
                # A passing check never offers a "fix" that weakens security.
                action_out = None if action in {"enable_rdp"} else action
                can, rev, chg, cons = _resolution(action_out, platform) if action_out else (False, "Not applicable", "", "")
            else:
                action_out, can, rev, chg, cons = action, can_resolve, reversible, change, consequences
            return Finding(name=text, severity=final, status=status, detected=text, check=check, explanation=explanation,
                           why_it_matters=why, recommendation=recommendation, action_key=action_out,
                           can_resolve=can, reversible=rev, proposed_change=chg, consequences=cons)
    # Account findings and anything new keep the scanner's own severity.
    return Finding(name=text, severity=severity, status="issue" if severity != "Low" or action else "pass", detected=text,
                   check="account" if action and str(action).startswith("account:") else "other",
                   explanation=text, why_it_matters="Reported by the scanner; review the details before acting.",
                   recommendation="Open the related tool to review this item." if action else "Review this item manually.",
                   action_key=action, can_resolve=can_resolve, reversible=reversible, proposed_change=change,
                   consequences=consequences)


def findings_from_report(issues, platform: str = "win32") -> list[Finding]:
    """Enrich and de-duplicate a scanner report, most severe first."""
    seen = set()
    findings = []
    for entry in issues or []:
        if not entry:
            continue
        finding = finding_from_result(entry, platform)
        key = (finding.check, finding.name.casefold())
        if key in seen:
            continue
        seen.add(key)
        findings.append(finding)
    findings.sort(key=lambda item: (SEVERITY_RANK[item.severity], item.status != "issue"))
    return findings


def describe(finding: Finding) -> str:
    """Multi-line explanation used for tooltips and the details dialog."""
    lines = [f"{finding.name}", f"Severity: {finding.severity}"
             + ("" if finding.status == "issue" else " (passing check)" if finding.status == "pass" else " (check unavailable)"),
             "", f"What was found: {finding.explanation}"]
    if finding.why_it_matters:
        lines.append(f"Why it matters: {finding.why_it_matters}")
    lines.append(f"Detected: {finding.detected}")
    lines.append(f"Recommended action: {finding.recommendation}")
    if finding.can_resolve:
        lines += ["", "Ghosty Tools can resolve this safely.", f"Proposed change: {finding.proposed_change}",
                  f"Possible consequences: {finding.consequences}", f"Reversibility: {finding.reversible}"]
        if finding.reversible != "Fully Recoverable":
            lines.append("This change is not fully reversible; read the consequences before continuing.")
    elif finding.status == "issue":
        lines += ["", "Ghosty Tools does not change this automatically. Follow the recommended action."]
    return "\n".join(lines)


def summary(findings: list[Finding]) -> dict:
    counts = {severity: 0 for severity in SEVERITIES}
    for finding in findings:
        if finding.is_vulnerability:
            counts[finding.severity] += 1
    return {"vulnerabilities": counts, "passed": sum(f.status == "pass" for f in findings),
            "unavailable": sum(f.status == "unavailable" for f in findings), "total_checks": len(findings)}
