"""Exact WinGet package operations with inventory evidence and honest limitations."""

import json
from pathlib import Path
import re
import tempfile

from src.utils.helpers import run_command
from .models import Capability, Handler, Operation, RecoveryError, Risk, require_transaction


def package_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.+-]{0,255}", value):
        raise RecoveryError("A complete, exact WinGet package identifier is required")
    return value


def package_operations(identifiers, action):
    if action not in {"install", "uninstall", "upgrade"}:
        raise RecoveryError("Unsupported package action")
    unique = {}
    for identifier in identifiers:
        unique[package_id(identifier).casefold()] = identifier
    if not unique:
        raise RecoveryError("No exact package identifiers were selected")
    return [Operation("package.winget.v1", {"id": identifier}, {"action": action},
        f"{action.capitalize()} {identifier}. Installer effects, application data and previous versions cannot be automatically restored.")
        for identifier in unique.values()]


class WingetBackend:
    def __init__(self):
        self.pending = set()

    def inventory(self):
        # Export provides versioned JSON, independent of translated table headings.
        with tempfile.TemporaryDirectory(prefix="ghosty-package-inventory-") as temporary:
            path = Path(temporary) / "inventory.json"
            process = run_command(["winget.exe", "export", "--output", str(path), "--include-versions",
                "--accept-source-agreements", "--disable-interactivity"], timeout=120)
            if process.returncode != 0 or not path.is_file() or path.stat().st_size > 16 * 1024 * 1024:
                raise RecoveryError("WinGet could not provide a complete supported package inventory; no package change was verified")
            try:
                data = json.loads(path.read_text(encoding="utf-8-sig"))
                sources = data["Sources"]
                if not isinstance(sources, list):
                    raise ValueError("Invalid source list")
                inventory = {}
                for source in sources:
                    for row in source["Packages"]:
                        identifier = package_id(row["PackageIdentifier"])
                        version = row.get("Version")
                        if version is not None and (not isinstance(version, str) or len(version) > 1024):
                            raise ValueError("Invalid package version")
                        key = identifier.casefold()
                        if key in inventory and inventory[key]["version"] != version:
                            raise ValueError("Multiple installed versions require manual package management")
                        inventory[key] = {"id": identifier, "version": version,
                                          "source": source.get("SourceDetails", {}).get("Name", "")}
                return inventory
            except (KeyError, TypeError, ValueError) as error:
                raise RecoveryError("WinGet package inventory is malformed or unsupported") from error

    def read(self, identifier):
        row = self.inventory().get(package_id(identifier).casefold())
        return {"installed": row is not None, "version": row["version"] if row else None,
                "pending_reboot": identifier.casefold() in self.pending}

    def change(self, identifier, action):
        require_transaction()
        if action not in {"install", "uninstall", "upgrade"}:
            raise RecoveryError("Unsupported package action")
        command = ["winget.exe", action, "--id", package_id(identifier), "--exact", "--silent",
                   "--accept-source-agreements", "--disable-interactivity"]
        if action in {"install", "upgrade"}:
            command += ["--source", "winget", "--accept-package-agreements"]
        process = run_command(command, timeout=1800)
        code = process.returncode & 0xFFFFFFFF
        if code in {1641, 3010}:
            self.pending.add(identifier.casefold())
        elif code not in ({0, 0x8A15002B} if action in {"install", "upgrade"} else {0}):
            raise RecoveryError(f"WinGet {action} did not complete (exit 0x{code:08X}). Inspect the package and Recovery Centre before retrying.")


class PackageHandler(Handler):
    risk = Risk.HIGH
    capability = Capability.NONE
    resource_group = "package.winget"

    def __init__(self, backend=None, protected=()):
        self.backend = backend or WingetBackend()
        self.protected = {name.casefold() for name in protected}

    def validate(self, target, desired):
        if set(target) != {"id"} or set(desired) != {"action"} or desired["action"] not in {"install", "uninstall", "upgrade"}:
            raise RecoveryError("Invalid package modification")
        identifier = package_id(target["id"])
        if desired["action"] == "uninstall" and identifier.casefold() in self.protected:
            raise RecoveryError("This package is protected against removal")

    def resource_identity(self, target):
        return {"id": target["id"].casefold()}

    def capture(self, target):
        return self.backend.read(target["id"])

    def preview_state(self, state):
        return {**state, "recovery_notice": "Inventory records cannot undo a third-party installer or restore its previous data. "
                "Keep an independent backup. Exported inventory includes only packages recognised by WinGet."}

    def apply(self, target, desired):
        self.backend.change(target["id"], desired["action"])

    def restore(self, target, original):
        raise RecoveryError("Package installation, upgrade and removal require manual recovery from an independent backup")

    def compare_state(self, state):
        return {"installed": state["installed"], "version": state["version"]}

    def verify(self, current, expected):
        return current["installed"] is (expected["action"] != "uninstall")

    def pending_reboot(self, current, expected):
        return current.get("pending_reboot", False)
