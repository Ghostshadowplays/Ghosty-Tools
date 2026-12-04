"""SID-bound local account operations and secret-free recovery records."""

from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
import os
import re
import time
from typing import Any

from .models import Capability, Handler, RecoveryError, Risk, require_transaction


ADMINISTRATORS = "S-1-5-32-544"
_password_input: ContextVar[dict[str, str] | None] = ContextVar("ghosty_account_password", default=None)

ACCOUNT_QUERY = r"""
$users=@(Get-LocalUser); $groups=@(Get-LocalGroup);
$members=@{};
foreach ($g in $groups) {
  $members[$g.SID.Value]=@(Get-LocalGroupMember -SID $g.SID | ForEach-Object {$_.SID.Value})
};
$profiles=@{};
Get-CimInstance Win32_UserProfile | ForEach-Object {$profiles[$_.SID]=$_.LocalPath};
$cim=@{}; Get-CimInstance Win32_UserAccount -Filter 'LocalAccount=True' | ForEach-Object {$cim[$_.SID]=$_};
$current=[Security.Principal.WindowsIdentity]::GetCurrent().User.Value;
$interactive=(Get-CimInstance Win32_ComputerSystem).UserName;
$interactiveSid=$null;
if ($interactive) {$interactiveSid=([Security.Principal.NTAccount]::new($interactive)).Translate([Security.Principal.SecurityIdentifier]).Value};
$accounts=@(foreach ($u in $users) {
  $sid=$u.SID.Value;
  $membership=@($groups | Where-Object {$members[$_.SID.Value] -contains $sid} | ForEach-Object {$_.SID.Value} | Sort-Object);
  $ads=[ADSI]('WinNT://'+$env:COMPUTERNAME+'/'+$u.Name+',user');
  [ordered]@{sid=$sid;name=$u.Name;full_name=$u.FullName;source=[string]$u.PrincipalSource;
    enabled=[bool]$u.Enabled;groups=$membership;administrator=($membership -contains 'S-1-5-32-544');
    last_logon=$(if ($u.LastLogon) {$u.LastLogon.ToUniversalTime().ToString('o')} else {$null});
    password_required=[bool]$u.PasswordRequired;password_never_expires=(([int]$ads.UserFlags.Value -band 65536) -ne 0);
    password_last_set=$(if ($u.PasswordLastSet) {$u.PasswordLastSet.ToUniversalTime().ToString('o')} else {$null});
    password_expires=$(if ($u.PasswordExpires) {$u.PasswordExpires.ToUniversalTime().ToString('o')} else {$null});
    account_expires=$(if ($u.AccountExpires) {$u.AccountExpires.ToUniversalTime().ToString('o')} else {$null});
    password_expired=[bool]$ads.PasswordExpired.Value;locked=[bool]$cim[$sid].Lockout;
    creation_date=$null;profile_path=$profiles[$sid];current=($sid -eq $current -or $sid -eq $interactiveSid)}
});
@{accounts=$accounts;groups=@($groups | ForEach-Object {@{sid=$_.SID.Value;name=$_.Name}})} | ConvertTo-Json -Depth 7 -Compress
"""


@contextmanager
def password_input(sid, password):
    """One-use, in-memory input; deliberately separate from Operation.data()."""
    value = {"sid": sid, "password": password}
    token = _password_input.set(value)
    try:
        yield
    finally:
        value.clear()
        _password_input.reset(token)


class AccountBackend:
    def __init__(self, windows):
        self.windows = windows

    def inventory(self) -> dict:
        return self.windows.ps(ACCOUNT_QUERY)

    def write(self, sid, desired):
        require_transaction()
        self.windows.ps(r"""
        $sid=[Security.Principal.SecurityIdentifier]::new($p.sid);
        $u=Get-LocalUser -SID $sid;
        if ($p.state.PSObject.Properties.Name -contains 'exists' -and !$p.state.exists) {
          Remove-LocalUser -SID $sid; return
        };
        if ($p.state.PSObject.Properties.Name -contains 'name') {Rename-LocalUser -SID $sid -NewName $p.state.name};
        if ($p.state.PSObject.Properties.Name -contains 'enabled') {
          if ($p.state.enabled) {Enable-LocalUser -SID $sid} else {Disable-LocalUser -SID $sid}
        };
        if ($p.state.PSObject.Properties.Name -contains 'groups') {
          $groups=@(Get-LocalGroup);
          $current=@($groups | Where-Object {@(Get-LocalGroupMember -SID $_.SID | ForEach-Object {$_.SID.Value}) -contains $p.sid} | ForEach-Object {$_.SID.Value});
          # Add before removing so a recoverable group change never removes all access first.
          foreach ($group in $p.state.groups) {
            if ($current -notcontains $group) {Add-LocalGroupMember -SID ([Security.Principal.SecurityIdentifier]::new($group)) -Member $sid}
          };
          foreach ($group in $current) {
            if ($p.state.groups -notcontains $group) {Remove-LocalGroupMember -SID ([Security.Principal.SecurityIdentifier]::new($group)) -Member $sid}
          }
        };
        if ($p.state.PSObject.Properties.Name -contains 'locked' -and !$p.state.locked) {
          $u=Get-LocalUser -SID $sid;
          $entry=[ADSI]('WinNT://'+$env:COMPUTERNAME+'/'+$u.Name+',user');
          $entry.IsAccountLocked=$false; $entry.SetInfo()
        }
        """, {"sid": sid, "state": desired})

    @staticmethod
    def reset_password(name, secret):
        require_transaction()
        try:
            import win32net
            win32net.NetUserSetInfo(None, name, 1003, {"password": secret})
        except Exception:
            raise RecoveryError("Windows rejected the password reset. Check password policy, elevation and account source.") from None

    @staticmethod
    def password_policy(name, never_expires, force_change):
        require_transaction()
        try:
            import win32net
            info = win32net.NetUserGetInfo(None, name, 3)
            flags = info["flags"]
            flags = (flags | 0x10000) if never_expires else (flags & ~0x10000)
            # UF_PASSWORD_EXPIRED; Windows enforces mutual policy restrictions too.
            flags = (flags | 0x800000) if force_change else (flags & ~0x800000)
            win32net.NetUserSetInfo(None, name, 1008, {"flags": flags})
        except Exception:
            raise RecoveryError("Password reset may have completed, but Windows rejected password policy settings. Review Account Management.") from None


def protected(account: dict, protected_sids=()) -> bool:
    sid = account["sid"]
    return (account.get("current") or sid in protected_sids or sid in {"S-1-5-18", "S-1-5-19", "S-1-5-20"}
            or sid.rsplit("-", 1)[-1] in {"500", "503", "504"})


class AccountHandler(Handler):
    risk = Risk.HIGH
    resource_group = "local.account"

    def __init__(self, backend, protected_sids=()):
        self.backend = backend
        self.protected_sids = tuple(protected_sids)

    def validate(self, target, desired):
        if set(target) != {"sid"} or not re.fullmatch(r"S-1-5-21-(?:\d+-){3}\d+", str(target.get("sid", ""))):
            raise RecoveryError("Invalid local account SID")
        if not desired or set(desired) - {"name", "enabled", "groups", "locked", "exists"}:
            raise RecoveryError("Unsupported account modification")
        if "exists" in desired and (set(desired) != {"exists"} or desired["exists"] is not False):
            raise RecoveryError("Account recreation cannot restore the original SID and is not an automatic rollback")
        for field in ("enabled", "locked"):
            if field in desired and type(desired[field]) is not bool:
                raise RecoveryError("Invalid account state")
        if desired.get("locked") is True:
            raise RecoveryError("Locking accounts is not a supported recovery action")
        if "name" in desired:
            name = desired["name"]
            if (not isinstance(name, str) or not 1 <= len(name) <= 20 or name != name.strip()
                    or re.search(r'["/\\\[\]:;|=,+*?<>\x00-\x1f]', name)
                    or name.endswith(".") or name.strip(". ") == "" or name.isdigit()
                    or name.casefold() in {"administrator", "system", "defaultaccount", "wdagutilityaccount", "guest"}):
                raise RecoveryError("Invalid or reserved account name")
        if "groups" in desired and (not isinstance(desired["groups"], list) or len(desired["groups"]) > 256
                or any(not isinstance(sid, str) or not re.fullmatch(r"S-1-5-(?:\d+-)*\d+", sid) for sid in desired["groups"])
                or desired["groups"] != sorted(set(desired["groups"]))):
            raise RecoveryError("Invalid local group membership")

    def resource_identity(self, target):
        return {"sid": target["sid"]}

    def classify(self, target, desired):
        account = self._checked(target, desired)
        protected_inverse = protected(account, self.protected_sids) and (
            desired.get("enabled") is True and not account["enabled"] or
            "groups" in desired and ADMINISTRATORS in desired["groups"] and ADMINISTRATORS not in account["groups"])
        capability = Capability.PARTIAL if "exists" in desired or "locked" in desired or protected_inverse else Capability.FULL
        return self.risk, capability, True

    def _checked(self, target: dict, desired: dict) -> dict[str, Any]:
        inventory = self.backend.inventory()
        for account in inventory["accounts"]:
            if account["sid"] == target["sid"]:
                break
        else:
            raise RecoveryError("Account no longer exists; a replacement name does not restore its SID")
        reducing = desired.get("enabled") is False or desired.get("exists") is False or (
            "groups" in desired and ADMINISTRATORS in account["groups"] and ADMINISTRATORS not in desired["groups"])
        if protected(account, self.protected_sids) and (reducing or "name" in desired):
            raise RecoveryError("This is a protected, current or recovery account. This action is blocked.")
        if reducing and account.get("administrator"):
            def available(row):
                expiry = row.get("account_expires")
                return (row["sid"] != account["sid"] and row.get("administrator") and row.get("enabled")
                        and not row.get("locked") and (not expiry or datetime.fromisoformat(expiry) > datetime.now(timezone.utc)))
            if not any(available(row) for row in inventory["accounts"]):
                raise RecoveryError("At least one administrator account must remain available.")
        if "groups" in desired and set(desired["groups"]) - {group["sid"] for group in inventory["groups"]}:
            raise RecoveryError("A selected local group is unavailable")
        if "name" in desired and any(row["sid"] != target["sid"] and row["name"].casefold() == desired["name"].casefold()
                                     for row in inventory["accounts"]):
            raise RecoveryError("The requested account name is already in use")
        return account

    def capture(self, target):
        account = next((row for row in self.backend.inventory()["accounts"] if row["sid"] == target["sid"]), None)
        if account is None:
            return {"sid": target["sid"], "exists": False}
        fields = ("sid", "name", "enabled", "groups", "source", "full_name", "password_required",
                  "password_never_expires", "password_last_set", "password_expired", "locked")
        return {"exists": True, **{key: account[key] for key in fields}}

    def apply(self, target: dict, desired: dict):
        require_transaction()
        self.validate(target, desired)
        self._checked(target, desired)
        self.backend.write(target["sid"], desired)

    def restore(self, target, original):
        require_transaction()
        if not original["exists"]:
            raise RecoveryError("The original account did not exist")
        current = self.capture(target)
        if not current["exists"]:
            raise RecoveryError("Deleted account requires manual recovery. Recreating its name cannot restore its SID, password, permissions or profile access.")
        if original["locked"] and not current["locked"]:
            raise RecoveryError("A previous lockout cannot be safely reinstated; manual review required")
        desired = {key: original[key] for key in ("name", "enabled", "groups") if current[key] != original[key]}
        if desired:
            self._checked(target, desired)
            self.backend.write(target["sid"], desired)


class AccountPasswordHandler(AccountHandler):
    """Reset evidence is read before applying the optional next-login expiry flag."""
    capability = Capability.NONE

    def __init__(self, backend, protected_sids=()):
        super().__init__(backend, protected_sids)
        self._observations = {}

    def validate(self, target, desired):
        super().validate(target, {"enabled": True})
        if (set(desired) != {"password_reset", "password_never_expires", "password_expired"}
                or desired["password_reset"] is not True
                or any(type(desired[key]) is not bool for key in desired)
                or desired["password_never_expires"] and desired["password_expired"]):
            raise RecoveryError("Invalid password policy request")

    def classify(self, target, desired):
        return Risk.HIGH, Capability.NONE, True

    def capture(self, target):
        state = super().capture(target)
        state["password_reset"] = self._observations.get(target["sid"], False)
        return state

    def compare_state(self, state):
        return {key: value for key, value in state.items() if key != "password_reset"}

    def apply(self, target, desired):
        require_transaction()
        self._observations.pop(target["sid"], None)
        account = self._checked(target, {})
        if account["source"].casefold() != "local":
            raise RecoveryError("Change Microsoft-connected account passwords through Windows or Microsoft account settings.")
        value: dict[str, str] | None = _password_input.get()
        if value is None or value.get("sid") != target["sid"] or "password" not in value:
            raise RecoveryError("Password input expired; enter it again. It was never saved in the recovery record.")
        secret = value.pop("password")
        try:
            if (len(secret) < 12 or account["name"].casefold() in secret.casefold()
                    or sum(bool(re.search(pattern, secret)) for pattern in (r"[A-Z]", r"[a-z]", r"\d", r"[^\w\s]")) < 3):
                raise RecoveryError("Use at least 12 characters, three character categories and exclude the username. Windows also enforces its own policy.")
            # Avoid a same-timestamp reset being incorrectly reported as verified.
            time.sleep(1.05)
            self.backend.reset_password(account["name"], secret)
        finally:
            secret = None
        observed = super().capture(target)
        verified = bool(observed.get("password_last_set") and observed["password_last_set"] != account["password_last_set"])
        self.backend.password_policy(account["name"], desired["password_never_expires"], desired["password_expired"])
        self._observations[target["sid"]] = verified

    def restore(self, target, original):
        raise RecoveryError("Password restoration is unsupported. No password or authentication secret was stored.")


def account_findings(inventory):
    """Report policy/configuration evidence, never guess whether a password is blank."""
    findings = []
    current_user = (os.environ.get("USERNAME") or os.environ.get("USER") or "").casefold()
    administrators = [row for row in inventory["accounts"] if row["administrator"] and row["enabled"]]
    for row in inventory["accounts"]:
        if not row["enabled"]:
            # A disabled account can't be used to sign in, so its password and logon details aren't a risk.
            # Windows ships several (Guest, DefaultAccount, WDAGUtilityAccount, the built-in Administrator).
            continue
        reasons = []
        if len(administrators) > 1 and row in administrators:
            reasons.append(("Administrator membership: review whether needed", "Low"))
        if row.get("last_logon") is None:
            # Microsoft accounts often have no local logon record, so never flag the account in use right now.
            in_use = row["name"].casefold() == current_user
            if row["administrator"] and not in_use:  # an admin account nobody seems to use is worth a look
                reasons.append(("Administrator account has no recorded logon (usage is unknown)", "Low"))
        else:
            if row["administrator"]:
                days = (datetime.now(timezone.utc) - datetime.fromisoformat(row["last_logon"])).days
                if days >= 90:
                    reasons.append((f"Administrator last recorded logon was {days} days ago", "Medium"))
        if not row["password_required"]:
            reasons.append(("Password not required by account policy; blank password status is unknown", "Medium"))
        for message, severity in reasons:
            findings.append((f"{row['name']}: {message}", severity, "account:" + row["sid"]))
    return findings
