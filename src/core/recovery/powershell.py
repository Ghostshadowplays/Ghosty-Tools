"""Environment for the fixed Windows PowerShell 5.1 recovery handlers."""

import os
from pathlib import Path


def windows_powershell_environment():
    environment = dict(os.environ)
    if os.name == "nt":
        # A PowerShell 7 parent can export incompatible built-in modules. Loading
        # its Security module into 5.1 fails with duplicate extended type data.
        # Recovery uses Windows modules only; user modules must not shadow them.
        system = Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32/WindowsPowerShell/v1.0/Modules"
        programs = Path(os.environ.get("ProgramW6432", os.environ.get("ProgramFiles", "C:/Program Files")))
        environment["PSModulePath"] = os.pathsep.join((str(system), str(programs / "WindowsPowerShell/Modules")))
    return environment
