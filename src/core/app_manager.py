import sys
import logging
import subprocess
from src.utils.helpers import run_command

logger = logging.getLogger(__name__)

class AppManager:
    @staticmethod
    def _windows_change(app_id, action):
        from src.core.recovery.integration import run_operations
        from src.core.recovery.packages import package_operations
        try:
            success, message = run_operations(f"{action.capitalize()} selected application", package_operations([app_id], action))
        except ValueError:
            success, message = False, "The application identifier is invalid. No package change was started."
        except RuntimeError as error:
            success, message = False, str(error)
        return subprocess.CompletedProcess(["winget.exe", action, "--id", app_id], 0 if success else 1, message, "" if success else message)

    @staticmethod
    def get_installed_apps():
        """List installed apps using platform-specific tools."""
        if sys.platform == "win32":
            # winget list or registry
            proc = run_command(["winget", "list"])
            return proc.stdout
        elif sys.platform == "darwin":
            proc = run_command(["brew", "list"])
            return proc.stdout
        elif sys.platform == "linux":
            # apt list --installed (Debian/Ubuntu)
            proc = run_command(["apt", "list", "--installed"])
            return proc.stdout
        return "Unsupported platform."

    @staticmethod
    def install_app(app_id):
        """Install an app."""
        if sys.platform == "win32":
            return AppManager._windows_change(app_id, "install")
        elif sys.platform == "darwin":
            return run_command(["brew", "install", app_id])
        elif sys.platform == "linux":
            return run_command(["sudo", "apt-get", "install", "-y", app_id])
        return None

    @staticmethod
    def uninstall_app(app_id):
        """Uninstall an app and try to clean up residue."""
        if sys.platform == "win32":
            return AppManager._windows_change(app_id, "uninstall")
        elif sys.platform == "darwin":
            return run_command(["brew", "uninstall", app_id])
        elif sys.platform == "linux":
            return run_command(["sudo", "apt-get", "remove", "-y", app_id])
        return None

    @staticmethod
    def search_apps(query):
        """Search for apps in the catalog."""
        if sys.platform == "win32":
            return run_command(["winget", "search", query]).stdout
        elif sys.platform == "darwin":
            return run_command(["brew", "search", query]).stdout
        return "Search not implemented for this platform."
