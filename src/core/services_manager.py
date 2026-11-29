import sys
import logging
from src.core.recovery.models import RecoveryError
from src.utils.helpers import run_command

logger = logging.getLogger(__name__)

class ServicesManager:
    SERVICE_INFO = {
        "SysMain": {"desc": "Superfetch - Prefetches apps into RAM. Safe to disable for SSDs.", "safe": True},
        "wuauserv": {"desc": "Windows Update - Handles system updates.", "safe": False},
        "PrintSpooler": {"desc": "Handles print jobs. Safe to disable if not printing.", "safe": True},
        "DiagTrack": {"desc": "Telemetry - Sends usage data to Microsoft. Safe to disable.", "safe": True},
        "XblAuthManager": {"desc": "Xbox Live Auth - Required for Xbox apps.", "safe": True}
    }

    @staticmethod
    def get_services():
        """List all services and their status."""
        if sys.platform == "win32":
            from src.core.recovery.windows import WindowsBackend
            services = WindowsBackend().services()
            for service in services:
                service['info'] = ServicesManager.SERVICE_INFO.get(service['Name'], {"desc": "Review the service's dependencies before making changes.", "safe": False})
            return services
        elif sys.platform == "linux":
            # systemctl
            proc = run_command(["systemctl", "list-units", "--type=service", "--all"])
            return proc.stdout
        return []

    @staticmethod
    def manage_service(name, action):
        if sys.platform == "win32":
            from src.core.recovery.integration import run_operations, service_operation
            changes = {"start": {"running": True}, "stop": {"running": False},
                       "restart": {"running": True, "restart": True},
                       "enable": {"startup": "Auto", "delayed": False}, "disable": {"startup": "Disabled"}}
            if action not in changes:
                return False, "Unsupported service operation"
            return run_operations(f"{action.title()} service {name}", [service_operation(name, **changes[action])])
        if sys.platform == "linux":
            proc = run_command(["sudo", "systemctl", action, name])
            return proc.returncode == 0, proc.stdout
        return False, "Not supported."

    @staticmethod
    def operations(names, action):
        from src.core.recovery.integration import service_operation
        choices = {"start": {"running": True}, "stop": {"running": False}, "restart": {"running": True, "restart": True},
                   "automatic": {"startup": "Auto", "delayed": False},
                   "delayed": {"startup": "Auto", "delayed": True}, "manual": {"startup": "Manual"},
                   "disabled": {"startup": "Disabled"}}
        if action not in choices or not names:
            raise RecoveryError("Select services and a supported action")
        if len(set(name.casefold() for name in names)) != len(names):
            raise RecoveryError("Duplicate service selection")
        return [service_operation(name, **choices[action]) for name in names]
