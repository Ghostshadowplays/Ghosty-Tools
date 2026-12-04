import sys
import os

# The connectivity guard runs independently and never creates the GUI.
if __name__ == "__main__" and len(sys.argv) == 3 and sys.argv[1] == "--ghosty-recovery-watchdog":
    from src.core.recovery.watchdog import main as recovery_watchdog_main
    raise SystemExit(recovery_watchdog_main(sys.argv[2]))

from src.utils.helpers import clean_powershell_environment

# Before anything starts PowerShell: undo PowerShell 7's module path if Ghosty was launched from a pwsh terminal.
_PS7_MODULE_PATHS_REMOVED = clean_powershell_environment()

import logging
import traceback
from datetime import datetime
from PyQt6.QtWidgets import QApplication
from src.gui.main_window import GhostyTool
from src.utils.helpers import get_logs_dir, get_os_info
from src.utils.helpers import get_config_dir
from PyQt6.QtCore import QLockFile

# Determine version
VERSION = "v8.0.21"

def setup_logging():
    """Configure logging to both file and console."""
    # In PyInstaller noconsole builds sys.stdout/stderr are None — redirect to devnull
    # so any module that writes to them at import time doesn't crash.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, 'w')
    if sys.stderr is None:
        sys.stderr = open(os.devnull, 'w')

    logs_dir = get_logs_dir()
    log_file = os.path.join(logs_dir, f"ghostytools_{datetime.now().strftime('%Y%m%d')}.log")

    handlers: list[logging.Handler] = [logging.FileHandler(log_file, encoding='utf-8')]
    if sys.stdout is not None:
        handlers.append(logging.StreamHandler(sys.stdout))

    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        handlers=handlers,
        force=True
    )
    return log_file

def global_exception_handler(exctype, value, tb):
    """Global exception handler to capture unhandled exceptions."""
    if issubclass(exctype, SystemExit):
        # sys.exit() inside a Qt slot (for example "Restart as administrator") lands here.
        # It is a request to quit, not a crash: end the event loop so the instance lock is
        # released and the elevated instance can start.
        app = QApplication.instance()
        if app is not None:
            code = value.code if isinstance(getattr(value, "code", None), int) else 0
            app.exit(code)
            return
        sys.__excepthook__(exctype, value, tb)
        return
    logger = logging.getLogger("CRASH_REPORT")
    os_info = get_os_info()
    
    error_msg = f"Unhandled Exception: {exctype.__name__}: {value}\n"
    error_msg += f"App Version: {VERSION}\n"
    error_msg += f"OS Info: {os_info}\n"
    error_msg += "Traceback:\n"
    error_msg += "".join(traceback.format_exception(exctype, value, tb))
    
    logger.critical(error_msg)
    
    # Optionally show a message box (but only if QApplication is running)
    if QApplication.instance():
        from PyQt6.QtWidgets import QMessageBox
        QMessageBox.critical(None, "Ghosty Tools - Fatal Error", 
                           f"An unhandled error occurred:\n{value}\n\nLogs saved to: {get_logs_dir()}")
    
    # Still call the default handler
    sys.__excepthook__(exctype, value, tb)

def smoke_test_ui():
    """Verify bundled Qt widgets and assets without starting system workers."""
    from pathlib import Path
    from tempfile import TemporaryDirectory

    from src.gui.dashboard import DashboardPage
    from src.gui.user_guide import UserGuide
    from src.utils.helpers import get_resource_path
    from src.utils.theme_manager import ThemeManager

    app = QApplication([sys.argv[0]])
    with TemporaryDirectory() as directory:
        theme = ThemeManager(os.path.join(directory, "theme.json"))
        app.setStyleSheet(theme.get_stylesheet())
        dashboard = DashboardPage()
        dashboard.apply_theme(theme.get_theme_colors())
        dashboard.resize(1050, 780)
        dashboard.show()
        guide = UserGuide(dashboard)
        guide.show()
        app.processEvents()
        if dashboard.grab().isNull() or guide.grab().isNull():
            raise RuntimeError("Qt could not render the bundled dashboard or User Guide.")
        if dashboard.mascot_label.pixmap().isNull() or guide.topics.count() == 0:
            raise RuntimeError("The bundled mascot or User Guide is missing.")
        if not Path(get_resource_path("config/version.json")).is_file():
            raise RuntimeError("The bundled version file is missing.")
        guide.close()
        dashboard.close()
    print(f"Ghosty Tools UI smoke test passed on {sys.platform} ({app.platformName()}).")


def main():
    """Main entry point for Ghosty Tools."""
    log_file = setup_logging()
    logger = logging.getLogger(__name__)
    logger.info(f"Starting Ghosty Tools {VERSION} on {sys.platform}")
    if _PS7_MODULE_PATHS_REMOVED:
        logger.info("Started from PowerShell 7; removed its module folders so Windows PowerShell works: %s",
                    "; ".join(_PS7_MODULE_PATHS_REMOVED))
    
    # Install global exception handler
    sys.excepthook = global_exception_handler
    
    try:
        app = QApplication(sys.argv)

        instance_lock = QLockFile(os.path.join(get_config_dir(), "ghostytools-instance.lock"))
        # After "Restart as administrator" the previous instance may still be closing.
        if not instance_lock.tryLock(15000 if "--after-elevation" in sys.argv else 0):
            from PyQt6.QtWidgets import QMessageBox
            QMessageBox.information(None, "Ghosty Tools", "Ghosty Tools is already running. Open the existing window or its tray icon.")
            return
        
        # Initialize the main window
        window = GhostyTool()
        window.show()
        if "--open-maintenance" in sys.argv:
            # Reopen Full System Maintenance after restarting as administrator.
            from PyQt6.QtCore import QTimer
            QTimer.singleShot(600, window.run_system_maintenance)
        elif "--open-recovery" in sys.argv:
            from PyQt6.QtCore import QTimer
            QTimer.singleShot(600, lambda: window.switch_page(19))
        
        # Execute the application
        sys.exit(app.exec())
    except Exception as e:
        logger.critical(f"Application failed to start: {e}", exc_info=True)
        sys.exit(1)

if __name__ == "__main__":
    if sys.argv[1:] == ["--ui-smoke-test"]:
        smoke_test_ui()
    else:
        main()
