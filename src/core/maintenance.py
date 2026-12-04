"""Full System Maintenance: an explicit, verifiable plan of real maintenance steps.

The plan replaces the previous fixed command script inside ``MaintenanceWorker``
with data the interface can display before and during execution:

* every step has a phase, a recovery classification, a wizard message and an
  explicit verification rule – a zero exit code alone is only accepted where it
  is the documented success indicator;
* configuration changes (registry tweaks, power plan, hibernation) run through
  the existing Security Rollback & Recovery engine as one transaction with a
  snapshot, approval preview, verification and automatic rollback;
* broad or irreversible actions (network stack resets, registry key deletion,
  disabling scheduled tasks, disabling hibernation) are optional and off by
  default, with their limitations stated up front;
* the Recovery Engine health check runs first; recovery-backed steps are skipped
  – never silently run unprotected – when recovery protection is unavailable;
* progress is the number of finished steps; a running step is indeterminate.

This module is Qt-free so it can be tested without a GUI.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import logging
import os
import re
import shutil
import subprocess
import sys
from typing import Callable

logger = logging.getLogger(__name__)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000 if sys.platform == "win32" else 0)

FULL, PARTIAL, MANUAL, NONE, READ_ONLY = ("Fully Recoverable", "Partially Recoverable", "Manual Recovery Required",
                                          "Non-Recoverable", "No changes (read-only check)")
SUCCEEDED, WARNING, FAILED, SKIPPED, UNVERIFIED = "Succeeded", "Warning", "Failed", "Skipped", "Unverified"


@dataclass
class Command:
    label: str
    argv: list
    success_pattern: str = ""       # regex in output that proves success
    failure_pattern: str = ""       # regex in output that proves failure
    exit_code_verifies: bool = False  # exit code is the documented success indicator
    allowed_codes: tuple = (0,)


@dataclass
class Step:
    id: str
    phase: str
    title: str
    message: str                    # Ghosty Wizard line shown while this step runs
    capability: str
    category: str
    commands: list = field(default_factory=list)
    kind: str = "command"           # command | check | engine | health | python
    optional: bool = False
    default_enabled: bool = True
    limitation: str = ""
    measure_paths: list = field(default_factory=list)   # cleanup verification: bytes before/after
    operations: Callable | None = None                  # engine steps
    function: Callable | None = None                    # python steps returning (verified, detail)
    requires_recovery: bool = False

    def describe(self) -> dict:
        return {"id": self.id, "phase": self.phase, "title": self.title, "capability": self.capability,
                "category": self.category, "optional": self.optional, "default_enabled": self.default_enabled,
                "limitation": self.limitation, "requires_recovery": self.requires_recovery}


@dataclass
class StepResult:
    id: str
    title: str
    phase: str
    status: str
    executed: bool
    verified: bool | None
    detail: str
    capability: str
    started: str = ""
    finished: str = ""
    recovery: dict | None = None
    errors: list = field(default_factory=list)

    def data(self):
        return asdict(self)


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _ps(label, script, success_pattern="", failure_pattern="", **kwargs) -> Command:
    return Command(label, ["powershell", "-NoProfile", "-NonInteractive", "-Command", script], success_pattern,
                   failure_pattern, **kwargs)


def folder_bytes(path: str, limit_files: int = 200000) -> int:
    total = 0
    count = 0
    for root, _dirs, files in os.walk(path, onerror=lambda _e: None):
        for name in files:
            count += 1
            if count > limit_files:
                return total
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                pass
    return total


# ─── Windows plan ────────────────────────────────────────────────────────────

def _maintenance_operations():
    from src.core.recovery.integration import registry_operation
    from src.core.recovery.models import Operation
    return [registry_operation("wait_to_kill_service", "5000"), registry_operation("wait_to_kill_app", "5000"),
            registry_operation("hung_app_timeout", "4000"), registry_operation("auto_end_tasks", "1"),
            registry_operation("visual_fx", 2), registry_operation("game_dvr", 0),
            registry_operation("game_dvr_policy", 0), registry_operation("game_mode", 1),
            registry_operation("auto_game_mode", 1), registry_operation("priority_separation", 38),
            Operation("power.active.v1", {"scope": "Active power plan"},
                      {"scheme": "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"}, "Activate High Performance power plan")]


def _hibernation_operations():
    from src.core.recovery.models import Operation
    return [Operation("power.hibernate.v1", {"scope": "Windows hibernation"}, {"enabled": False},
                      "Disable hibernation; existing hibernation image cannot be recovered")]


def windows_plan(drive: str = "C") -> list[Step]:
    drive = drive if re.fullmatch(r"[A-Za-z]", drive or "") else "C"
    local = os.path.expandvars
    caches = [(tag, local(path)) for tag, path in (
        ("D3D/DirectX", r"%LOCALAPPDATA%\D3DSCache"), ("NVIDIA GL", r"%LOCALAPPDATA%\NVIDIA\GLCache"),
        ("AMD DX", r"%LOCALAPPDATA%\AMD\DxCache"))]
    launchers = [(tag, local(path)) for tag, path in (
        ("Steam", r"%LOCALAPPDATA%\Steam\htmlcache"), ("Epic Games", r"%LOCALAPPDATA%\EpicGamesLauncher\Saved\webcache"),
        ("Riot Client", r"%LOCALAPPDATA%\Riot Games\Riot Client\UX\Cache"), ("GOG Galaxy", r"%LOCALAPPDATA%\GOG.com\Galaxy\webcache"),
        ("EA Desktop", r"%LOCALAPPDATA%\Electronic Arts\EA Desktop\Cache"), ("Battle.net", r"%LOCALAPPDATA%\Battle.net\Cache"))]
    junk = [r"C:\NVIDIA", r"C:\AMD", local(r"%TEMP%\NVIDIA Corporation"), local(r"%TEMP%\AMD"), local(r"%TEMP%\Intel")]
    temp = local("%TEMP%")
    sfc_ok = r"did not find any integrity violations|successfully repaired"
    sfc_bad = r"unable to fix|could not perform"
    dism_ok = r"operation completed successfully|No component store corruption detected"
    services = [("Windows Update", "wuauserv"), ("Background Intelligent Transfer", "bits"), ("Cryptographic Services", "cryptsvc"),
                ("Print Spooler", "spooler"), ("Windows Management Instrumentation", "winmgmt"),
                ("DCOM Server Process Launcher", "DcomLaunch"), ("Remote Procedure Call", "RpcSs"),
                ("Windows Event Log", "EventLog"), ("Task Scheduler", "Schedule")]
    p1, p2, p3, p4 = "System Repair", "Deep Cleanup", "Registry & Task Repair", "Service Health"
    p5, p6, p7, p8 = "Network Maintenance", "Disk & Storage", "Performance Tuning", "Final Verification"
    steps = [
        Step("recovery_health", "Preparation", "Recovery engine health check", "The wizard is inspecting your system runes...",
             READ_ONLY, "recovery", kind="health"),
        Step("sfc", p1, "System File Checker scan", "Consulting the ancient scrolls of system integrity...", PARTIAL, "repair",
             [Command("SFC scan", ["sfc", "/scannow"], sfc_ok, sfc_bad)],
             limitation="Repaired system files are replaced from the Windows component store and cannot be reverted."),
        Step("dism", p1, "DISM component store health and repair", "Mending the enchanted component store...", PARTIAL, "repair",
             [_ps("DISM CheckHealth", "DISM.exe /Online /Cleanup-Image /CheckHealth", dism_ok),
              _ps("DISM ScanHealth", "DISM.exe /Online /Cleanup-Image /ScanHealth", dism_ok),
              _ps("DISM RestoreHealth", "DISM.exe /Online /Cleanup-Image /RestoreHealth", dism_ok)],
             limitation="Component repairs are applied by Windows and cannot be reverted."),
        Step("dism_cleanup", p1, "Component store cleanup (ResetBase)", "Sweeping old spell components from the store...", NONE,
             "cleanup", [_ps("DISM StartComponentCleanup", "DISM.exe /Online /Cleanup-Image /StartComponentCleanup /ResetBase", dism_ok)],
             optional=True, default_enabled=False,
             limitation="After /ResetBase, installed updates can no longer be uninstalled."),
        Step("wu_reset", p1, "Reset Windows Update components", "Untangling the Windows Update spellbook...", PARTIAL, "repair",
             [_ps("Stop Windows Update services", "Stop-Service wuauserv,bits,cryptsvc,msiserver -Force -EA SilentlyContinue"),
              _ps("Reset SoftwareDistribution folder",
                  "$bak='C:\\Windows\\SoftwareDistribution.bak';if(Test-Path $bak){Remove-Item $bak -Recurse -Force -EA SilentlyContinue};"
                  "if(Test-Path 'C:\\Windows\\SoftwareDistribution'){Rename-Item 'C:\\Windows\\SoftwareDistribution' $bak -EA SilentlyContinue}"),
              _ps("Reset catroot2 folder",
                  "$bak='C:\\Windows\\System32\\catroot2.bak';if(Test-Path $bak){Remove-Item $bak -Recurse -Force -EA SilentlyContinue};"
                  "if(Test-Path 'C:\\Windows\\System32\\catroot2'){Rename-Item 'C:\\Windows\\System32\\catroot2' $bak -EA SilentlyContinue}"),
              _ps("Restart Windows Update services and verify",
                  "Start-Service wuauserv,bits,cryptsvc -EA SilentlyContinue; Start-Sleep 2;"
                  "$s=Get-Service wuauserv,bits,cryptsvc; $s | ForEach-Object {Write-Host \"$($_.Name)=$($_.Status)\"};"
                  "if(($s | Where-Object Status -ne 'Running').Count -eq 0){Write-Host 'WU-SERVICES-RUNNING'}",
                  "WU-SERVICES-RUNNING")],
             limitation="The previous folders are kept as .bak until the next maintenance run; update history is rebuilt by Windows."),
        Step("gpupdate", p1, "Refresh Group Policy", "Re-reading the kingdom's laws...", READ_ONLY, "repair",
             [_ps("Force GPUpdate", "gpupdate /force", r"completed successfully")]),
        Step("cleanup_cbs", p2, "Clear CBS logs", "The dust bunnies are being banished!", NONE, "cleanup",
             [_ps("Clear CBS logs", "Remove-Item 'C:\\Windows\\Logs\\CBS\\*' -Recurse -Force -EA SilentlyContinue")],
             measure_paths=[r"C:\Windows\Logs\CBS"], limitation="Deleted log files cannot be restored."),
        Step("cleanup_shader", p2, "Clear shader caches", "Polishing the crystal shaders...", NONE, "cleanup",
             [_ps(f"Clear shader cache ({tag})", f"Remove-Item '{path}\\*' -Recurse -Force -EA SilentlyContinue")
              for tag, path in caches if os.path.exists(path)],
             measure_paths=[path for _, path in caches if os.path.exists(path)],
             limitation="Caches are rebuilt automatically; the first game launch may be slower."),
        Step("cleanup_wu", p2, "Clear Windows Update and Delivery Optimization caches", "Tidying up the wizard's workshop...",
             NONE, "cleanup",
             [_ps("Clear Windows Update download leftovers",
                  "Remove-Item 'C:\\Windows\\SoftwareDistribution.bak' -Recurse -Force -EA SilentlyContinue;"
                  "if(Test-Path 'C:\\Windows\\SoftwareDistribution\\Download'){Remove-Item 'C:\\Windows\\SoftwareDistribution\\Download\\*' -Recurse -Force -EA SilentlyContinue}"),
              _ps("Clean Delivery Optimization cache",
                  "try { Delete-DeliveryOptimizationCache -Force -EA Stop } catch {"
                  "$p='C:\\Windows\\ServiceProfiles\\NetworkService\\AppData\\Local\\Microsoft\\Windows\\DeliveryOptimization\\Cache';"
                  "if(Test-Path $p){ Remove-Item \"$p\\*\" -Recurse -Force -EA SilentlyContinue }}")],
             measure_paths=[r"C:\Windows\SoftwareDistribution\Download"],
             limitation="Downloaded update files are fetched again when needed."),
        Step("cleanup_junk", p2, "Remove GPU installer leftovers and launcher caches", "Banishing leftover installer goblins...",
             NONE, "cleanup",
             [_ps(f"Remove GPU installer junk ({os.path.basename(path)})", f"Remove-Item '{path}' -Recurse -Force -EA SilentlyContinue")
              for path in junk if os.path.exists(path)] +
             [_ps(f"Clean {tag} cache", f"Remove-Item '{path}\\*' -Recurse -Force -EA SilentlyContinue")
              for tag, path in launchers if os.path.exists(path)],
             measure_paths=[path for path in junk if os.path.exists(path)] + [path for _, path in launchers if os.path.exists(path)],
             limitation="Removed installer leftovers and caches cannot be restored."),
        Step("cleanup_temp", p2, "Clear temporary files", "Sweeping the cobwebs from the temporary dungeons...", NONE, "cleanup",
             [_ps("Clear system Temp folder", "Remove-Item 'C:\\Windows\\Temp\\*' -Recurse -Force -EA SilentlyContinue"),
              _ps("Clear current user Temp folder", "Remove-Item \"$env:TEMP\\*\" -Recurse -Force -EA SilentlyContinue"),
              _ps("Clear all user profile Temp folders",
                  "Get-ChildItem 'C:\\Users' -Directory | ForEach-Object {$t=Join-Path $_.FullName 'AppData\\Local\\Temp';"
                  "if(Test-Path $t){ Remove-Item \"$t\\*\" -Recurse -Force -EA SilentlyContinue }}")],
             measure_paths=[r"C:\Windows\Temp", temp], limitation="Temporary files in use are skipped; deleted files cannot be restored."),
        Step("windows_old", p2, "Check for Windows.old", "Peering into the dusty archives...", READ_ONLY, "check",
             [_ps("Windows.old size", "if(Test-Path 'C:\\Windows.old'){$s=(Get-ChildItem 'C:\\Windows.old' -Recurse -Force -EA SilentlyContinue | "
                  "Measure-Object Length -Sum).Sum; Write-Host ('Windows.old present: {0:N1} GB. Use Disk Cleanup to remove it safely.' -f ($s/1GB))}"
                  "else {Write-Host 'Windows.old not present'}")], kind="check"),
        Step("dll_register", p3, "Re-register core COM libraries", "Re-binding the old runes to their stones...", MANUAL, "repair",
             [Command(f"Re-register {dll}", ["regsvr32", "/s", dll], exit_code_verifies=True)
              for dll in ("vbscript.dll", "jscript.dll", "mshtml.dll", "urlmon.dll", "shdocvw.dll", "actxprxy.dll",
                          "oleaut32.dll", "shell32.dll")],
             limitation="Registration entries are rewritten by the libraries themselves; previous entries are not captured."),
        Step("stale_uninstall", p3, "Remove stale uninstall entries and orphan keys", "Pruning ghost entries from the registry tree...",
             NONE, "registry",
             [_ps("Remove stale uninstall entries",
                  "$path='HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Uninstall';"
                  "Get-ChildItem $path -EA SilentlyContinue | ForEach-Object {$dn=$_.GetValue('DisplayName'); $ip=$_.GetValue('InstallLocation');"
                  "if($dn -and $ip -and !(Test-Path $ip)){Write-Host \"Stale entry removed: $dn\"; Remove-Item $_.PSPath -Recurse -Force -EA SilentlyContinue}}"),
              _ps("Remove leftover app data fragments",
                  "Get-ChildItem 'HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Uninstall' -EA SilentlyContinue |"
                  "Where-Object {!$_.GetValue('DisplayName')} | ForEach-Object {Write-Host \"Orphan key removed: $($_.PSChildName)\";"
                  "Remove-Item $_.PSPath -Recurse -Force -EA SilentlyContinue}")],
             optional=True, default_enabled=False,
             limitation="Deleted registry keys are not backed up. An app whose folder moved may disappear from Installed Apps."),
        Step("broken_tasks", p3, "Disable broken scheduled tasks", "Silencing the confused clockwork familiars...", MANUAL, "registry",
             [_ps("Disable broken scheduled tasks",
                  "Get-ScheduledTask -EA SilentlyContinue | Where-Object {$_.State -eq 'Unknown'} | ForEach-Object {"
                  "Write-Host \"Broken task disabled: $($_.TaskPath)$($_.TaskName)\"; Disable-ScheduledTask -TaskName $_.TaskName -TaskPath $_.TaskPath -EA SilentlyContinue}")],
             optional=True, default_enabled=False,
             limitation="Disabled task names are listed in the activity log; re-enable them manually in Task Scheduler if needed."),
        Step("shell_ext", p3, "Report shell extensions", "Counting the charms attached to Explorer...", READ_ONLY, "check",
             [_ps("Report shell extensions",
                  "$ap='HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Shell Extensions\\Approved';"
                  "if(Test-Path $ap){$n=((Get-ItemProperty $ap -EA SilentlyContinue).PSObject.Properties | Where-Object {$_.Name -notlike 'PS*'}).Count;"
                  "Write-Host \"$n approved shell extensions\"}")], kind="check"),
        Step("services", p4, "Verify and start core services", "Waking the sleeping guardians...", MANUAL, "services",
             [_ps(f"Verify/restore: {label}",
                  f"$s=Get-Service '{name}' -EA SilentlyContinue; if(!$s){{Write-Host 'SERVICE-MISSING'; exit 0}};"
                  f"if($s.Status -ne 'Running' -and $s.StartType -ne 'Disabled'){{Start-Service '{name}' -EA SilentlyContinue; Start-Sleep 1; $s.Refresh()}};"
                  f"Write-Host \"{name}=$($s.Status)\"; if($s.Status -eq 'Running' -or $s.StartType -eq 'Disabled'){{Write-Host 'SERVICE-OK'}}",
                  "SERVICE-OK|SERVICE-MISSING") for label, name in services],
             limitation="Only stopped services are started; disabled services are left disabled."),
        Step("bits_failure", p4, "Restore BITS recovery actions", "Teaching BITS to rise again after a fall...", MANUAL, "services",
             [_ps("Reset BITS service failure actions",
                  "sc.exe config bits start= delayed-auto | Out-Null; sc.exe failure bits reset= 86400 actions= restart/60000/restart/120000// | Out-Null;"
                  "if((sc.exe qfailure bits) -match 'RESTART'){Write-Host 'BITS-OK'}", "BITS-OK")],
             limitation="Previous BITS failure actions are not captured; Windows defaults are applied."),
        Step("flush_dns", p5, "Flush DNS cache", "Checking the magical network pathways...", NONE, "network",
             [Command("Flush DNS cache", ["ipconfig", "/flushdns"], r"Successfully flushed")],
             limitation="The DNS cache rebuilds automatically."),
        Step("network_report", p5, "Report adapter and DNS status", "Listening to the whispers of the network adapters...",
             READ_ONLY, "check",
             [_ps("Show network adapter status", "Get-NetAdapter | Select-Object Name,Status,LinkSpeed | Format-Table -AutoSize | Out-String | Write-Host"),
              _ps("DNS server status", "Get-DnsClientServerAddress -EA SilentlyContinue | Where-Object {$_.ServerAddresses} | "
                  "Select-Object InterfaceAlias,ServerAddresses | Format-Table -AutoSize | Out-String | Write-Host")], kind="check"),
        Step("network_reset", p5, "Full network stack reset (Winsock, TCP/IP, IPv6, IP renew)",
             "Rebuilding the network ley lines from scratch...", NONE, "network",
             [Command("Reset Winsock", ["netsh", "winsock", "reset"], r"Successfully reset"),
              Command("Reset TCP/IP stack", ["netsh", "int", "ip", "reset"], exit_code_verifies=True),
              Command("Reset IPv6 stack", ["netsh", "int", "ipv6", "reset"], exit_code_verifies=True),
              Command("Release IP address", ["ipconfig", "/release"], allowed_codes=(0, 1)),
              Command("Renew IP address", ["ipconfig", "/renew"], allowed_codes=(0, 1))],
             optional=True, default_enabled=False,
             limitation="Static IP settings and some VPN/firewall components may be lost. Restart required. Prefer Network "
                        "Guardian, which only repairs detected problems."),
        Step("disk_report", p6, "Disk SMART and volume health", "Examining the storage crystals for cracks...", READ_ONLY, "check",
             [_ps("Physical disk health", "Get-PhysicalDisk | Select-Object FriendlyName,MediaType,HealthStatus,OperationalStatus | "
                  "Format-Table -AutoSize | Out-String | Write-Host"),
              _ps("Volume health & free space", "Get-Volume | Where-Object {$_.DriveLetter} | Select-Object DriveLetter,HealthStatus,"
                  "@{N='Free(GB)';E={[math]::Round($_.SizeRemaining/1GB,1)}} | Format-Table -AutoSize | Out-String | Write-Host")],
             kind="check"),
        Step("trim", p6, f"SSD TRIM on {drive}:", "Sharpening the solid-state runestones...", READ_ONLY, "disk",
             [_ps(f"Optimize {drive}:", f"Optimize-Volume -DriveLetter {drive} -ReTrim -EA Stop; Write-Host 'TRIM-OK'", "TRIM-OK")],
             limitation="TRIM only informs the drive about free blocks; no files are changed. HDDs report failure harmlessly."),
        Step("chkdsk", p6, f"Check volume health on {drive}:", "Listening for creaks in the file system...", MANUAL, "disk",
             [_ps(f"CHKDSK check on {drive}:",
                  f"$v=Get-Volume -DriveLetter '{drive}' -EA SilentlyContinue; if($v -and $v.HealthStatus -ne 'Healthy'){{"
                  f"Write-Host 'Volume not healthy; scheduling CHKDSK on next boot'; echo Y | chkdsk {drive}: /f /r /x; Write-Host 'CHKDSK-SCHEDULED'}}"
                  f"else {{Write-Host 'VOLUME-HEALTHY'}}", "VOLUME-HEALTHY|CHKDSK-SCHEDULED")],
             limitation="CHKDSK repairs run at the next restart and cannot be undone."),
        Step("tuning", p7, "Apply performance and shutdown settings (with recovery snapshot)",
             "Waving the wand of system optimisation...", FULL, "performance", kind="engine",
             operations=_maintenance_operations, requires_recovery=True,
             limitation="All settings are captured first and can be rolled back from Recovery Centre."),
        Step("ram_report", p7, "Memory usage report", "Counting the wizard's memory crystals...", READ_ONLY, "check",
             [_ps("RAM usage", "$os=Get-CimInstance Win32_OperatingSystem -EA SilentlyContinue; if($os){$free=[math]::Round($os.FreePhysicalMemory/1MB,1);"
                  "$total=[math]::Round($os.TotalVisibleMemorySize/1MB,1); Write-Host \"RAM: $([math]::Round($total-$free,1)) GB used / $total GB total\"}")],
             kind="check"),
        Step("hibernation", p7, "Disable hibernation (reclaim hiberfil.sys)", "Convincing the system to stop napping...", PARTIAL,
             "performance", kind="engine", operations=_hibernation_operations, requires_recovery=True, optional=True,
             default_enabled=False, limitation="Hibernation can be re-enabled, but the current hibernation image is deleted."),
        Step("verify_sfc", p8, "Verify system file integrity", "Double-checking the protective wards...", READ_ONLY, "verification",
             [Command("SFC verification", ["sfc", "/verifyonly"], sfc_ok, r"found integrity violations|could not perform")]),
        Step("verify_state", p8, "Confirm services, pending restart and recent errors", "Reading the final omens...", READ_ONLY,
             "verification",
             [_ps("Confirm core service health", "foreach($s in 'wuauserv','bits','cryptsvc','EventLog','Schedule','winmgmt','RpcSs'){"
                  "$svc=Get-Service $s -EA SilentlyContinue; if($svc){Write-Host \"$s : $($svc.Status)\"}else{Write-Host \"$s : NOT FOUND\"}}"),
              _ps("Pending restart", "$pr=Get-ItemProperty 'HKLM:\\SYSTEM\\CurrentControlSet\\Control\\Session Manager' -Name "
                  "'PendingFileRenameOperations' -EA SilentlyContinue; if($pr -and $pr.PendingFileRenameOperations){Write-Host 'Restart pending to finish file operations'}"
                  "else{Write-Host 'No pending rename operations'}"),
              _ps("Recent System errors", "Get-WinEvent -LogName System -MaxEvents 20 -EA SilentlyContinue | Where-Object {$_.Level -le 2} | "
                  "Select-Object -First 5 TimeCreated,ProviderName | Format-List | Out-String | Write-Host")], kind="check"),
    ]
    return [step for step in steps if step.kind != "command" or step.commands]


# ─── Linux / macOS plans ─────────────────────────────────────────────────────

def linux_plan() -> list[Step]:
    steps = [Step("recovery_health", "Preparation", "Recovery engine health check", "The wizard is inspecting your system runes...",
                  READ_ONLY, "recovery", kind="health")]
    if shutil.which("apt"):
        steps += [
            Step("apt_update", "System Update (APT)", "Refresh package lists", "Gathering news from the package realms...", READ_ONLY,
                 "update", [Command("APT Update", ["apt", "update"], exit_code_verifies=True)]),
            Step("apt_upgrade", "System Update (APT)", "Upgrade installed packages", "Upgrading the wizard's toolkit...", MANUAL,
                 "update", [Command("APT Upgrade", ["apt", "upgrade", "-y"], exit_code_verifies=True)],
                 limitation="Package upgrades cannot be rolled back automatically."),
            Step("apt_autoremove", "System Update (APT)", "Remove unused packages", "Dismissing apprentices no longer needed...", MANUAL,
                 "cleanup", [Command("APT Autoremove", ["apt", "autoremove", "-y"], exit_code_verifies=True)],
                 limitation="Removed packages can be reinstalled manually."),
            Step("apt_clean", "System Update (APT)", "Clean package cache", "The dust bunnies are being banished!", NONE, "cleanup",
                 [Command("APT Clean", ["apt", "clean"], exit_code_verifies=True)], measure_paths=["/var/cache/apt/archives"]),
        ]
    if shutil.which("journalctl"):
        steps.append(Step("journal", "Cleanup", "Vacuum system journal (keep 1 day)", "Archiving the old chronicles...", NONE,
                          "cleanup", [Command("Journal Cleanup", ["journalctl", "--vacuum-time=1d"], exit_code_verifies=True)],
                          limitation="Older log entries are deleted permanently."))
    if len(steps) == 1:
        steps.append(Step("unsupported", "System Update", "Package maintenance", "Searching for a familiar package manager...",
                          READ_ONLY, "check", kind="python",
                          function=lambda: (None, "No supported package manager (APT) was found; nothing was changed.")))
    return steps


def macos_plan() -> list[Step]:
    steps = [Step("recovery_health", "Preparation", "Recovery engine health check", "The wizard is inspecting your system runes...",
                  READ_ONLY, "recovery", kind="health"),
             Step("verify_volume", "Disk & Storage", "Verify startup volume", "Examining the storage crystals for cracks...",
                  READ_ONLY, "check", [Command("diskutil verifyVolume /", ["diskutil", "verifyVolume", "/"],
                                               r"appears to be OK|exit code is 0", r"error|corrupt")])]
    if shutil.which("brew"):
        steps.append(Step("brew_cleanup", "Cleanup", "Homebrew cleanup", "Tidying up the wizard's workshop...", NONE, "cleanup",
                          [Command("brew cleanup", ["brew", "cleanup"], exit_code_verifies=True)],
                          limitation="Old package versions are removed permanently."))
    return steps


def select_steps(steps: list[Step], options: dict | None = None) -> list[Step]:
    """Apply the user's choices: optional steps run only when enabled; required steps can be deselected."""
    options = options or {}
    return [step for step in steps if step.id == "recovery_health" or options.get(step.id, step.default_enabled) is True]


ROOT_STEP_IDS = {"apt_update", "apt_upgrade", "apt_autoremove", "apt_clean", "journal"}


def plan_requires_admin(steps: list[Step], platform: str | None = None) -> bool:
    """Whether this plan can only do its job with administrator/root rights.

    On Windows almost every step (SFC, DISM, services, registry, CHKDSK, Temp under
    C:\\Windows) is refused for a standard user, so the run would only produce a list
    of failures.  On Linux only the APT/journal steps need root; macOS steps run as
    the user (Homebrew must not run as root).
    """
    platform = platform or sys.platform
    if platform == "win32":
        return any(step.id != "recovery_health" for step in steps)
    if platform == "darwin":
        return False
    return any(step.id in ROOT_STEP_IDS for step in steps)


def build_plan(platform: str | None = None, drive: str = "C") -> list[Step]:
    platform = platform or sys.platform
    if platform == "win32":
        return windows_plan(drive)
    if platform == "darwin":
        return macos_plan()
    return linux_plan()


# ─── Runner ──────────────────────────────────────────────────────────────────

def stream_command(argv, on_line, *, popen=subprocess.Popen) -> tuple[int, str]:
    process = popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, shell=False, creationflags=NO_WINDOW)
    lines = []
    for raw in process.stdout:
        try:
            text = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else str(raw)
        except Exception:
            text = raw.decode("cp1252", errors="replace")
        # SFC/DISM print NUL-padded UTF-16 fragments and spinner characters.
        text = text.replace("\x00", "")
        for part in text.split("\r"):
            clean = part.strip()
            if clean and not re.match(r"^[\.\-\s\\|/?]+$", clean):
                lines.append(clean)
                on_line(clean)
    process.wait()
    return process.returncode, "\n".join(lines)


class MaintenanceRunner:
    """Executes a plan sequentially.  ``emit(event, payload)`` reports every state change."""

    def __init__(self, steps: list[Step], emit: Callable[[str, object], None], *, engine_provider=None,
                 command_runner=stream_command, cancelled: Callable[[], bool] = lambda: False):
        if engine_provider is None:
            from src.core.recovery.integration import get_engine
            engine_provider = get_engine
        self.steps = steps
        self.emit = emit
        self.engine_provider = engine_provider
        self.command_runner = command_runner
        self.cancelled = cancelled
        self.recovery_available = True
        self.recovery_status = "Not checked"
        self.results: list[StepResult] = []

    def log(self, message, level="info"):
        self.emit("activity", {"time": now(), "message": message, "level": level})

    def run(self) -> dict:
        started = now()
        total = len(self.steps)
        self.log(f"Maintenance started: {total} step(s) planned")
        self.emit("progress", {"completed": 0, "total": total})
        for index, step in enumerate(self.steps):
            if self.cancelled():
                result = StepResult(step.id, step.title, step.phase, SKIPPED, False, None, "Cancelled before this step started",
                                    step.capability)
                self.results.append(result)
                self.emit("step_finished", result.data())
                continue
            self.emit("step_started", {"index": index, "total": total, **step.describe(), "message": step.message})
            self.emit("phase", step.phase)
            result = self._run_step(step)
            self.results.append(result)
            self.emit("step_finished", result.data())
            self.emit("progress", {"completed": index + 1, "total": total})
        summary = self.summary(started)
        self._journal(summary)
        self.log(f"Maintenance finished: {summary['outcome']}", "success" if summary["outcome"] == "Successfully completed" else "warning")
        self.emit("summary", summary)
        return summary

    def _run_step(self, step: Step) -> StepResult:
        result = StepResult(step.id, step.title, step.phase, UNVERIFIED, False, None, "", step.capability, started=now())
        try:
            if step.requires_recovery and not self.recovery_available:
                result.status = SKIPPED
                result.detail = "Skipped: recovery protection is unavailable (" + self.recovery_status + ")"
                self.log(f"{step.title}: {result.detail}", "warning")
            elif step.kind == "health":
                self._health(result)
            elif step.kind == "engine":
                self._engine(step, result)
            elif step.kind == "python":
                verified, detail = step.function()
                result.executed, result.verified, result.detail = True, verified, detail
                result.status = SUCCEEDED if verified is not False else FAILED
            else:
                self._commands(step, result)
        except Exception as error:
            logger.exception("Maintenance step failed: %s", step.id)
            result.status = FAILED
            result.errors.append(str(error))
            result.detail = result.detail or f"Unexpected error: {error}"
            self.log(f"{step.title}: unexpected error: {error}", "error")
        result.finished = now()
        return result

    def _health(self, result: StepResult):
        self.log("Recovery checks: running Recovery Engine health monitor")
        try:
            report = self.engine_provider().health_report()
        except Exception as error:
            report = {"status": "Fault", "summary": str(error), "checks": [], "block_all": True}
        result.executed = True
        self.recovery_status = f"{report['status']}: {report['summary']}"
        self.recovery_available = not report.get("block_all") and not report.get("block_high_risk")
        result.recovery = {"status": report["status"], "summary": report["summary"],
                           "failed": [c["name"] for c in report.get("checks", []) if c.get("status") == "Failed"]}
        result.verified = report["status"] != "Fault"
        if report["status"] == "Healthy":
            result.status, result.detail = SUCCEEDED, "Recovery protection is available"
        elif self.recovery_available:
            result.status, result.detail = WARNING, report["summary"]
        else:
            result.status = WARNING
            result.detail = ("Recovery protection is unavailable. Steps that need a recovery snapshot will be skipped. "
                             + report["summary"])
        self.log("Recovery checks: " + result.detail, "info" if result.status == SUCCEEDED else "warning")

    def _engine(self, step: Step, result: StepResult):
        operations = step.operations()
        self.log(f"Snapshot creation: preparing recovery snapshot for {len(operations)} setting(s)")
        engine = self.engine_provider()
        outcome = engine.run(f"Full System Maintenance: {step.title}", operations, profile="maintenance")
        result.executed = outcome.status not in {"Cancelled"}
        result.recovery = {"transaction_id": outcome.transaction_id, "status": outcome.status, "message": outcome.message}
        try:
            result.recovery["snapshot"] = engine.details(outcome.transaction_id)["transaction"]["snapshot"]
        except Exception:
            pass
        if outcome.status == "Completed":
            result.status, result.verified = SUCCEEDED, True
            result.detail = "Applied and verified. Roll back any time from Recovery Centre."
            self.log(f"Verification: {step.title} verified (transaction {outcome.transaction_id})", "success")
        elif outcome.status == "Cancelled":
            result.status, result.verified, result.detail = SKIPPED, None, "Cancelled at the recovery preview; nothing changed"
            self.log(f"{step.title}: cancelled at preview", "info")
        elif outcome.status == "Pending Reboot":
            result.status, result.verified, result.detail = WARNING, None, outcome.message
        elif outcome.status == "Recovered":
            result.status, result.verified = FAILED, False
            result.detail = "Could not be verified; the previous settings were restored and verified."
            self.log(f"Rollback: {step.title} rolled back and verified", "warning")
        else:
            result.status, result.verified = FAILED, False
            result.detail = outcome.message
            self.log(f"Rollback: {step.title} needs attention in Recovery Centre ({outcome.status})", "error")

    def _commands(self, step: Step, result: StepResult):
        before = sum(folder_bytes(path) for path in step.measure_paths if os.path.exists(path)) if step.measure_paths else None
        verdicts, details = [], []
        for command in step.commands:
            if self.cancelled():
                details.append(f"{command.label}: not started (cancelled)")
                verdicts.append(None)
                break
            self.log(f"{command.label}…")
            try:
                code, output = self.command_runner(command.argv, lambda line: self.emit("output", line))
            except FileNotFoundError:
                details.append(f"{command.label}: command not available on this system")
                verdicts.append(False)
                continue
            result.executed = True
            if command.failure_pattern and re.search(command.failure_pattern, output, re.IGNORECASE):
                verdict = False
            elif command.success_pattern:
                if re.search(command.success_pattern, output, re.IGNORECASE):
                    verdict = True
                elif code not in command.allowed_codes:
                    verdict = False
                else:
                    verdict = True if step.kind == "check" else None
            elif command.exit_code_verifies:
                verdict = code in command.allowed_codes
            elif code not in command.allowed_codes:
                verdict = False
            else:
                verdict = True if step.kind == "check" else None
            verdicts.append(verdict)
            details.append(f"{command.label}: exit {code}" + ("" if verdict is None else " · verified" if verdict else " · failed"))
            self.log(f"{command.label}: " + {True: "verified", False: "failed", None: "completed (unverified)"}[verdict],
                     {True: "success", False: "error", None: "warning"}[verdict])
        if before is not None:
            after = sum(folder_bytes(path) for path in step.measure_paths if os.path.exists(path))
            freed = max(0, before - after)
            details.append(f"Freed {freed / 1048576:.1f} MB ({after / 1048576:.1f} MB remains in use or locked)")
            # Cleanup is verified by measurement, not by the command's exit code.
            verdicts = [False if v is False else True for v in verdicts] if after <= before else verdicts
        result.detail = "; ".join(details)
        if not verdicts:
            result.status, result.verified = SKIPPED, None
            result.detail = "Nothing to do on this system"
        elif any(v is False for v in verdicts):
            result.verified = False
            result.status = FAILED if all(v is False for v in verdicts) else WARNING
        elif all(v is True for v in verdicts):
            result.status, result.verified = SUCCEEDED, True
        else:
            result.status, result.verified = UNVERIFIED, None

    def summary(self, started: str) -> dict:
        counts = {status: 0 for status in (SUCCEEDED, WARNING, FAILED, SKIPPED, UNVERIFIED)}
        for result in self.results:
            counts[result.status] += 1
        recovery = [r.data() for r in self.results if r.recovery and r.id != "recovery_health"]
        if counts[FAILED] and not counts[SUCCEEDED]:
            outcome = "Failed"
        elif counts[FAILED]:
            outcome = "Partially completed"
        elif counts[WARNING] or counts[UNVERIFIED] or not self.recovery_available:
            outcome = "Completed with warnings"
        elif counts[SUCCEEDED]:
            outcome = "Successfully completed"
        else:
            outcome = "Failed"
        return {"started": started, "finished": now(), "outcome": outcome, "counts": counts,
                "results": [r.data() for r in self.results], "recovery_actions": recovery,
                "recovery_status": self.recovery_status, "restart_recommended": any(
                    r.id in {"network_reset", "chkdsk", "sfc", "dism", "tuning"} and r.executed for r in self.results)}

    def _journal(self, summary):
        mapping = {"Successfully completed": "Succeeded", "Partially completed": "Partially Completed",
                   "Completed with warnings": "Completed with Warnings", "Failed": "Failed"}
        try:
            self.engine_provider().record_activity(
                "maintenance", "Full System Maintenance", result=mapping[summary["outcome"]],
                requested_changes=[{"step": r["title"], "capability": r["capability"]} for r in summary["results"]],
                execution=[{"step": r["title"], "status": r["status"], "detail": r["detail"]} for r in summary["results"]],
                verification={r["title"]: r["verified"] for r in summary["results"]},
                rollback=summary["recovery_actions"] or None,
                errors=[e for r in summary["results"] for e in r["errors"]],
                warnings=[r["title"] + ": " + r["detail"] for r in summary["results"] if r["status"] in {WARNING, UNVERIFIED}])
        except Exception as error:
            logger.warning("Maintenance session could not be journalled: %s", error)
            self.log("The maintenance record could not be written to the Security Operation Journal", "warning")
