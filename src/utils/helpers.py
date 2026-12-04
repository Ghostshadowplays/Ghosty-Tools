import os
import sys
import logging

# Set up logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

def clean_powershell_environment(environ=None) -> list[str]:
    """Drop PowerShell 7 module folders from PSModulePath (returns what was removed).

    Ghosty runs Windows PowerShell 5.1 (``powershell.exe``). When Ghosty itself was started from PowerShell 7
    (a PyCharm/VS Code/T3 terminal, for example) it inherits PowerShell 7's module folders, and 5.1 then fails
    to load its own built-in modules: Get-AuthenticodeSignature, Get-CimInstance and Get-PhysicalDisk all stop
    working. Removing those folders lets 5.1 find its own modules again; nothing else is affected.
    """
    environ = os.environ if environ is None else environ
    # Windows variable names ignore case, and dict(os.environ) upper-cases them (PSMODULEPATH).
    key = next((name for name in environ if name.casefold() == "psmodulepath"), None)
    if sys.platform != "win32" or not key or not environ[key]:
        return []
    entries = [entry for entry in environ[key].split(os.pathsep) if entry]

    def norm(entry):
        return os.path.expandvars(entry).replace("/", "\\").rstrip("\\").casefold()

    # Rebuild the value a fresh Windows PowerShell gets when opened from the Start menu: the user's
    # Documents\WindowsPowerShell\Modules plus the machine and user PSModulePath from the registry. Matching
    # PowerShell 7 folders by name missed some installs (Store/preview builds), so build the known-good list.
    wanted = []
    try:
        import winreg
        documents = os.path.join(os.path.expanduser("~"), "Documents")
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as k:
                documents = os.path.expandvars(winreg.QueryValueEx(k, "Personal")[0])
        except OSError:
            pass
        wanted.append(os.path.join(documents, "WindowsPowerShell", "Modules"))
        for hive, sub in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                          (winreg.HKEY_CURRENT_USER, "Environment")):
            try:
                with winreg.OpenKey(hive, sub) as k:
                    wanted += [os.path.expandvars(p) for p in winreg.QueryValueEx(k, "PSModulePath")[0].split(";") if p]
            except OSError:
                pass
    except ImportError:
        pass
    system_modules = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsPowerShell",
                                  "v1.0", "Modules")
    if not any(norm(p) == norm(system_modules) for p in wanted):
        wanted.append(system_modules)

    # Keep any of the current entries that are also in the known-good list or are clearly Windows PowerShell's.
    seen, new = set(), []
    for entry in wanted + [e for e in entries if r"\windowspowershell" in norm(e)]:
        if norm(entry) not in seen:
            seen.add(norm(entry))
            new.append(entry)
    removed = [entry for entry in entries if norm(entry) not in seen]
    if removed:
        environ[key] = os.pathsep.join(new)
    return removed


def get_resource_path(relative_path):
    """Return absolute path to resource, works for dev and PyInstaller."""
    if hasattr(sys, "_MEIPASS"):
        base_path = sys._MEIPASS
    else:
        # Go up two levels from src/utils/helpers.py to reach project root
        base_path = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(base_path, relative_path)

def get_config_dir():
    """Get platform-specific configuration directory"""
    if sys.platform == 'win32':
        base = os.environ.get('APPDATA', os.path.expanduser('~'))
        path = os.path.join(base, 'GhostyTools')
    else:
        # Linux/macOS
        path = os.path.join(os.path.expanduser('~'), '.config', 'GhostyTools')
    
    if not os.path.exists(path):
        os.makedirs(path, exist_ok=True)
        try:
            if sys.platform != 'win32':
                os.chmod(path, 0o700)
        except Exception:
            pass
    return path

def get_logs_dir():
    """Get platform-specific logs directory"""
    config_dir = get_config_dir()
    logs_dir = os.path.join(config_dir, 'logs')
    if not os.path.exists(logs_dir):
        os.makedirs(logs_dir, exist_ok=True)
    return logs_dir

def get_os_info():
    """Return OS information without launching a version probe on Windows."""
    if sys.platform == "win32":
        windows = sys.getwindowsversion()
        major, minor, build = windows.platform_version or windows[:3]
        if windows.product_type != 1:
            release = "Server"
        elif major == 10:
            release = "11" if build >= 22000 else "10"
        else:
            release = {(6, 0): "Vista", (6, 1): "7", (6, 2): "8", (6, 3): "8.1"}.get(
                (major, minor), str(major)
            )
        return {
            "os": sys.platform,
            "platform": "Windows",
            "release": release,
            "version": f"{major}.{minor}.{build}",
            "architecture": os.environ.get("PROCESSOR_ARCHITEW6432") or os.environ.get("PROCESSOR_ARCHITECTURE", ""),
        }

    import platform
    return {
        "os": sys.platform,
        "platform": platform.system(),
        "release": platform.release(),
        "version": platform.version(),
        "architecture": platform.machine()
    }

def get_cpu_name():
    """Read the Windows processor name locally, with a portable fallback elsewhere."""
    if sys.platform == "win32":
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
                return winreg.QueryValueEx(key, "ProcessorNameString")[0].strip()
        except OSError:
            return os.environ.get("PROCESSOR_IDENTIFIER", "")

    import platform
    return platform.processor()


def is_admin():
    """Check if the script is running with administrator/root privileges"""
    if sys.platform == 'win32':
        import ctypes
        try:
            return ctypes.windll.shell32.IsUserAnAdmin() != 0
        except Exception as e:
            logger.error(f"Error checking admin privileges: {e}")
            return False
    else:
        # Linux/Mac: use geteuid() (effective UID), not getuid() (real UID).
        # sudo sets the effective UID to 0 but leaves the real UID as the original user.
        try:
            return os.geteuid() == 0
        except AttributeError:
            return False

def elevate_privileges(extra_args=()):
    """Attempt to elevate privileges (restart the app with root/admin rights).

    ``extra_args`` are passed to the new instance (for example ``--open-maintenance``
    to reopen the screen that asked for elevation).  Returns False, and keeps this
    instance running, when the user declines the Windows permission prompt.
    """
    import subprocess

    restart_args = [arg for arg in sys.argv[1:] if arg not in ("--after-elevation", *extra_args)]
    restart_args += ["--after-elevation", *extra_args]

    if sys.platform == 'win32':
        import ctypes
        if getattr(sys, 'frozen', False):
            executable = sys.executable
            params = ' '.join([f'"{arg}"' for arg in restart_args])
        else:
            executable = sys.executable
            params = ' '.join([f'"{sys.argv[0]}"'] + [f'"{arg}"' for arg in restart_args])

        try:
            for key in list(os.environ.keys()):
                if key == '_MEIPASS' or key.startswith('PYI'):
                    del os.environ[key]
            if 'PATH' in os.environ:
                paths = os.environ['PATH'].split(os.pathsep)
                os.environ['PATH'] = os.pathsep.join([p for p in paths if '_MEI' not in p])
            result = ctypes.windll.shell32.ShellExecuteW(None, "runas", executable, params, None, 1)
        except Exception as e:
            logger.error(f"Failed to elevate privileges: {e}")
            return False
        if result <= 32:
            # 5 = access denied / the user chose "No" on the UAC prompt: keep this instance open.
            logger.info(f"Elevation was not started (ShellExecuteW returned {result})")
            return False
        sys.exit()

    else:
        # Linux / macOS — relaunch with pkexec (preferred) or sudo
        if getattr(sys, 'frozen', False):
            cmd = [sys.executable] + restart_args
        else:
            cmd = [sys.executable, sys.argv[0]] + restart_args

        import shutil
        if sys.platform == 'darwin':
            # macOS: use osascript to request admin via GUI
            script_args = ' '.join(f'"{a}"' for a in cmd)
            apple_script = f'do shell script "{script_args}" with administrator privileges'
            try:
                subprocess.Popen(['osascript', '-e', apple_script])
                sys.exit()
            except Exception as e:
                logger.error(f"macOS elevation failed: {e}")
                return
        else:
            # Linux: prefer pkexec (GUI prompt), fall back to gksudo/kdesudo, then plain sudo in terminal
            if shutil.which('pkexec'):
                elevate_cmd = ['pkexec'] + cmd
            elif shutil.which('gksudo'):
                elevate_cmd = ['gksudo', '--'] + cmd
            elif shutil.which('kdesudo'):
                elevate_cmd = ['kdesudo', '--'] + cmd
            else:
                # Last resort: try running in a terminal with sudo
                terminal = (shutil.which('x-terminal-emulator') or
                            shutil.which('gnome-terminal') or
                            shutil.which('konsole') or
                            shutil.which('xterm'))
                if terminal:
                    sudo_cmd = 'sudo ' + ' '.join(f'"{a}"' for a in cmd)
                    try:
                        subprocess.Popen([terminal, '-e', f'bash -c "{sudo_cmd}; exec bash"'])
                        sys.exit()
                    except Exception as e:
                        logger.error(f"Terminal elevation failed: {e}")
                        return
                logger.error("No suitable elevation tool found (pkexec, gksudo, kdesudo, or terminal with sudo).")
                return
            try:
                subprocess.Popen(elevate_cmd)
                sys.exit()
            except Exception as e:
                logger.error(f"Linux elevation failed: {e}")

def ensure_private_file(path: str):
    """Best-effort to restrict file visibility/permissions for sensitive files.
    - On Linux/Mac: chmod 600
    - On Windows: set Hidden attribute (does not enforce ACL, but reduces visibility)
    """
    try:
        if sys.platform == 'win32':
            try:
                import ctypes
                FILE_ATTRIBUTE_HIDDEN = 0x2
                ctypes.windll.kernel32.SetFileAttributesW(str(path), FILE_ATTRIBUTE_HIDDEN)
            except Exception:
                pass
        else:
            os.chmod(path, 0o600)
    except Exception:
        # Best-effort; ignore failures
        pass

def run_command(cmd, **kwargs):
    """Run a subprocess command with proper encoding and error handling."""
    import subprocess
    
    # Default parameters
    params = {
        'capture_output': True,
        'text': False,  # Capture as bytes to handle encoding manually
        'timeout': 30,
    }
    
    # Handle creationflags for Windows to hide console window
    if sys.platform == 'win32':
        if 'creationflags' not in kwargs:
            # CREATE_NO_WINDOW = 0x08000000
            params['creationflags'] = 0x08000000
    
    # Allow overrides
    params.update(kwargs)
    
    try:
        result = subprocess.run(cmd, **params)
        
        def safe_decode(data):
            if not data:
                return ""
            if isinstance(data, str):
                return data
            # Try UTF-8 first
            try:
                decoded = data.decode('utf-8')
                # If it's full of null bytes, it's probably UTF-16
                if decoded.count('\x00') > len(decoded) / 3:
                    return data.decode('utf-16', errors='replace')
                return decoded
            except UnicodeDecodeError:
                # Try UTF-16
                try:
                    return data.decode('utf-16', errors='replace')
                except UnicodeDecodeError:
                    # Fallback to system default with replacement
                    return data.decode(sys.getdefaultencoding(), errors='replace')

        stdout_str = safe_decode(result.stdout)
        stderr_str = safe_decode(result.stderr)

        class DecodedProcess:
            def __init__(self, returncode, stdout, stderr):
                self.returncode = returncode
                self.stdout = stdout
                self.stderr = stderr
        
        return DecodedProcess(result.returncode, stdout_str, stderr_str)

    except Exception as e:
        if isinstance(e, subprocess.TimeoutExpired):
            message = "The command timed out before completion. Its effects may require inspection."
        elif isinstance(e, subprocess.CalledProcessError):
            message = f"The command failed with exit status {e.returncode}."
        elif isinstance(e, FileNotFoundError):
            message = "The required executable was not found."
        elif isinstance(e, PermissionError):
            message = "Permission to run the command was denied."
        else:
            message = "The external command could not be completed."
        logger.error(message)
        class FailedProcess:
            def __init__(self, error):
                self.returncode = -1
                self.stdout = ""
                self.stderr = str(error)
        return FailedProcess(message)
