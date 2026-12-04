"""Apps page: catalogue installs, updates and app lists for a new PC."""

import logging
import os
import re
import subprocess
import sys
import threading
from src.gui.dashboard import DashboardCard, PageHeader
from PIL import Image
from PyQt6.QtWidgets import QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QTreeWidget, QTreeWidgetItem, QTreeWidgetItemIterator, QVBoxLayout, QWidget
from PyQt6.QtGui import QColor, QIcon
from PyQt6.QtCore import Qt
from src.core.system_tools_installer import SystemToolsInstaller
from concurrent.futures import ThreadPoolExecutor
CREATE_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
logger = logging.getLogger(__name__)


class AppsPageMixin:
    def setup_tools_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 20, 28, 20)
        layout.setSpacing(16)
        
        header = PageHeader("Apps", "Install, update and remove popular apps in one go. Tick what you want, "
                                    "then choose an action.")
        layout.addWidget(header)

        apps_card = DashboardCard("")
        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)
        self.tools_search = QLineEdit()
        self.tools_search.setPlaceholderText("Search apps…")
        self.tools_search.setClearButtonEnabled(True)
        self.tools_search.textChanged.connect(self._filter_tools_tree)
        toolbar.addWidget(self.tools_search, 1)
        self.tools_filter = QComboBox()
        self.tools_filter.addItems(["All apps", "Installed", "Not installed", "Ticked"])
        self.tools_filter.currentIndexChanged.connect(lambda _: self._filter_tools_tree())
        toolbar.addWidget(self.tools_filter)
        check_btn = QPushButton("Check what's installed")
        check_btn.clicked.connect(lambda: self.check_tools_status(force=True))
        toolbar.addWidget(check_btn)
        apps_card.layout.addLayout(toolbar)

        self.tools_tree = QTreeWidget()
        self.tools_tree.setHeaderLabels(["App", "Status", "Package"])
        self.tools_tree.setAlternatingRowColors(True)
        self.tools_tree.setColumnWidth(0, 260)
        self.tools_tree.setColumnWidth(1, 130)
        self.tools_tree.setMinimumHeight(460)
        self.tools_tree.itemChanged.connect(lambda *_: self._update_tools_selection_label())
        apps_card.layout.addWidget(self.tools_tree)

        config_path = os.path.join(self.project_root, "config", "system_tools.json")
        self.tools_installer = SystemToolsInstaller(config_path)
        self.populate_tools_tree()

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.tools_selection_label = QLabel()
        self.tools_selection_label.setObjectName("MutedText")
        actions.addWidget(self.tools_selection_label)
        none_btn = QPushButton("Clear ticks")
        none_btn.clicked.connect(lambda _: self.toggle_tools_selection(False))
        actions.addWidget(none_btn)
        actions.addStretch()
        update_all_btn = QPushButton("Update all my apps")
        update_all_btn.setVisible(sys.platform == "win32")
        update_all_btn.clicked.connect(self.update_all_apps)
        uninstall_btn = QPushButton("Uninstall ticked")
        uninstall_btn.setObjectName("DangerBtn")
        uninstall_btn.clicked.connect(self.uninstall_tools)
        install_btn = QPushButton("Install ticked")
        install_btn.setObjectName("PrimaryBtn")
        install_btn.clicked.connect(self.install_tools)
        for button in (update_all_btn, uninstall_btn, install_btn):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            actions.addWidget(button)
        apps_card.layout.addLayout(actions)
        layout.addWidget(apps_card)
        self._update_tools_selection_label()

        moving = DashboardCard("Moving to a new PC?")
        moving_row = QHBoxLayout()
        moving_row.setSpacing(10)
        moving_text = QLabel("Save the apps you use to a small file, then open it with Ghosty Tools on your new "
                             "PC to install them all in one go." if sys.platform == "win32" else
                             "Save the catalogue apps installed here to a file, then install them all on another "
                             "computer with Ghosty Tools.")
        moving_text.setObjectName("MutedText")
        moving_text.setWordWrap(True)
        moving_row.addWidget(moving_text, 1)
        self.save_apps_btn = QPushButton("Save my apps…")
        self.save_apps_btn.clicked.connect(self.save_app_list)
        load_apps_btn = QPushButton("Install apps from a file…")
        load_apps_btn.clicked.connect(self.install_app_list)
        moving_row.addWidget(self.save_apps_btn)
        moving_row.addWidget(load_apps_btn)
        moving.layout.addLayout(moving_row)
        layout.addWidget(moving)
        self.content_stack.addWidget(page)

    # ── App lists (move your apps to a new PC) ──────────────────────────
    def _catalogue_maps(self):
        tools = self.tools_installer.tools.values()
        names = {tool.winget_id.casefold(): tool.name for tool in tools if tool.winget_id}
        return names, {tool.id: tool.winget_id for tool in tools}

    def save_app_list(self):
        from src.core import app_lists
        if sys.platform != "win32":
            apps = []
            iterator = QTreeWidgetItemIterator(self.tools_tree)
            while iterator.value():
                item = iterator.value()
                tool = self.tools_installer.tools.get(item.data(0, Qt.ItemDataRole.UserRole))
                if tool is not None and item.text(1) == "Installed":
                    apps.append({"id": tool.id, "name": tool.name, "source": "catalog"})
                iterator += 1
            if not apps:
                QMessageBox.information(self, "Save my apps", "Ghosty hasn't found any catalogue apps installed yet. "
                                        "Click \"Refresh Status\" first, then try again.")
                return
            self._review_and_save_apps(apps, "")
            return
        if getattr(self, "_app_inventory_worker", None) is not None and self._app_inventory_worker.isRunning():
            return
        from src.gui.app_lists_view import InventoryWorker
        self.save_apps_btn.setEnabled(False)
        self.save_apps_btn.setText("Reading your apps…")
        self.log_signal.emit("Reading the apps installed on this PC (this takes up to a minute)…", "info")
        self._app_inventory_worker = InventoryWorker()
        self._app_inventory_worker.done.connect(self._on_apps_read_for_save)
        self._app_inventory_worker.start()

    def _on_apps_read_for_save(self, ids, error):
        from src.core import app_lists
        self.save_apps_btn.setEnabled(True)
        self.save_apps_btn.setText("Save my apps…")
        if ids is None:
            QMessageBox.warning(self, "Save my apps", "Ghosty couldn't read your installed apps from WinGet.\n\n"
                                f"{error}\n\nMake sure \"App Installer\" is up to date in the Microsoft Store.")
            return
        apps, skipped = app_lists.build_list(ids, self._catalogue_maps()[0])
        note = (f"Left out {skipped} support package{'s' if skipped != 1 else ''} (like Visual C++ and .NET) that "
                "apps install for themselves.") if skipped else ""
        self._review_and_save_apps(apps, note)

    def _review_and_save_apps(self, apps, note):
        from datetime import date
        from PyQt6.QtWidgets import QFileDialog
        from src.core import app_lists
        from src.gui.app_lists_view import AppListDialog
        dialog = AppListDialog(apps, "save", self, note)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        chosen = dialog.selected()
        default = os.path.join(os.path.expanduser("~"), "Documents", f"My apps {date.today().isoformat()}.json")
        path, _ = QFileDialog.getSaveFileName(self, "Save your app list", default, "App list (*.json)")
        if not path:
            return
        try:
            app_lists.save(path, chosen)
        except OSError as error:
            QMessageBox.warning(self, "Save my apps", f"Couldn't save the list:\n{error}")
            return
        self.log_activity(f"Saved an app list with {len(chosen)} apps")
        QMessageBox.information(self, "Save my apps",
                                f"Saved {len(chosen)} apps to:\n{path}\n\nOn your new PC, open Ghosty Tools, go to "
                                "Apps and click \"Install apps from a file…\".")

    def install_app_list(self):
        from PyQt6.QtWidgets import QFileDialog
        from src.core import app_lists
        from src.gui.app_lists_view import AppListDialog, InventoryWorker
        path, _ = QFileDialog.getOpenFileName(self, "Open an app list", os.path.expanduser("~"),
                                              "App list (*.json);;All files (*)")
        if not path:
            return
        try:
            apps = app_lists.load(path)
        except app_lists.AppListError as error:
            QMessageBox.warning(self, "Install apps", str(error))
            return
        apps = app_lists.resolve(apps, self._catalogue_maps()[1], sys.platform == "win32")
        dialog = AppListDialog(apps, "install", self)
        worker = None
        if sys.platform == "win32":
            dialog.status.setText("Checking which apps are already on this PC…")
            worker = InventoryWorker()
            worker.done.connect(lambda ids, error: dialog.mark_installed(set(ids) if ids is not None else None, error))
            worker.start()
            self._app_list_check_worker = worker  # keep it alive while the dialog is open
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        if worker is not None:
            try:
                worker.done.disconnect()  # the dialog is closed; a late answer must not touch it
            except TypeError:
                pass
        if not accepted:
            return
        chosen = dialog.selected()
        if sys.platform == "win32":
            self._run_package_change("install", [app["install_id"] for app in chosen], [])
        else:
            tools = [self.tools_installer.tools[app["install_id"]] for app in chosen]
            self._run_package_change("install", [tool.winget_id for tool in tools], tools)
        self.log_activity(f"Installing {len(chosen)} apps from an app list")

    def toggle_tools_selection(self, checked):
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        iterator = QTreeWidgetItemIterator(self.tools_tree)
        while iterator.value():
            item = iterator.value()
            if item.parent(): # Only leaf nodes
                item.setCheckState(0, state)
            iterator += 1

    def populate_tools_tree(self):
        categories = {}
        icon_path = os.path.join(self.project_root, "images", "ghosty icon.ico")
        ghosty_icon = QIcon(icon_path) if os.path.exists(icon_path) else QIcon()
        
        for tool in self.tools_installer.tools.values():
            cat_name = tool.category.value
            if cat_name not in categories:
                cat_item = QTreeWidgetItem(self.tools_tree, [cat_name])
                categories[cat_name] = cat_item
            child = QTreeWidgetItem(categories[cat_name], [tool.name, "Not checked yet",
                                                           tool.winget_id or tool.description])
            child.setIcon(0, ghosty_icon)
            child.setCheckState(0, Qt.CheckState.Unchecked)
            child.setData(0, Qt.ItemDataRole.UserRole, tool.id)
        self.tools_tree.expandAll()

    def _tool_items(self):
        iterator = QTreeWidgetItemIterator(self.tools_tree)
        while iterator.value():
            item = iterator.value()
            if item.parent():
                yield item
            iterator += 1

    def _filter_tools_tree(self, *_):
        text = self.tools_search.text().casefold().strip()
        mode = self.tools_filter.currentText()
        for index in range(self.tools_tree.topLevelItemCount()):
            category = self.tools_tree.topLevelItem(index)
            shown = 0
            for row in range(category.childCount()):
                item = category.child(row)
                match = not text or text in f"{item.text(0)} {item.text(2)} {category.text(0)}".casefold()
                status = item.text(1)
                if mode == "Installed":
                    match = match and status == "Installed"
                elif mode == "Not installed":
                    match = match and status == "Not installed"
                elif mode == "Ticked":
                    match = match and item.checkState(0) == Qt.CheckState.Checked
                item.setHidden(not match)
                shown += match
            category.setHidden(shown == 0)

    def _update_tools_selection_label(self):
        if not hasattr(self, "tools_selection_label"):
            return
        count = sum(item.checkState(0) == Qt.CheckState.Checked for item in self._tool_items())
        self.tools_selection_label.setText("Nothing ticked" if not count else
                                           f"{count} app{'s' if count != 1 else ''} ticked")

    def check_tools_status(self, force=False):
        if getattr(self, "_checking_tools", False):
            return
        if not force and getattr(self, "_tools_status_ever_checked", False):
            return
            
        self._tools_status_ever_checked = True
        self._checking_tools = True
        self.log_signal.emit("Checking tools status in background...", "info")
        for item in self._tool_items():
            item.setText(1, "Checking…")
        
        def run_check():
            try:
                # Prime the winget cache once on Windows to avoid multiple slow calls
                if sys.platform == "win32":
                    self.log_signal.emit("Refreshing WinGet package cache...", "info")
                    self.tools_installer.refresh_installed_cache()

                items_to_check = []
                iterator = QTreeWidgetItemIterator(self.tools_tree)
                while iterator.value():
                    item = iterator.value()
                    tool_id = item.data(0, Qt.ItemDataRole.UserRole)
                    if tool_id in self.tools_installer.tools:
                        items_to_check.append((item, self.tools_installer.tools[tool_id]))
                    iterator += 1
                
                # Parallel status checking
                with ThreadPoolExecutor(max_workers=10) as executor:
                    futures = []
                    for item, tool in items_to_check:
                        # Pass a copy of the item and future to lambda
                        future = executor.submit(self.tools_installer.check_tool_status, tool)
                        futures.append((item, future))
                    
                    for item, future in futures:
                        is_inst = future.result()
                        # Use a closure helper to avoid lambda capture issues
                        self._dispatch_status_update(item, is_inst)
                
                self.log_signal.emit("Tools status check complete.", "success")
            except Exception as e:
                logger.error(f"Error in tools status check: {e}")
            finally:
                self._checking_tools = False

        threading.Thread(target=run_check, daemon=True).start()

    def _dispatch_status_update(self, item, is_installed):
        self.status_update_signal.emit(item, is_installed)

    def _perform_status_update(self, item, is_installed):
        item.setText(1, "Installed" if is_installed else "Not installed")
        item.setForeground(1, QColor("#3ecf6e") if is_installed else item.foreground(0))


    def _update_tools_tree(self, results):
        # Legacy method kept for compatibility if called elsewhere, but we prefer incremental updates now
        iterator = QTreeWidgetItemIterator(self.tools_tree)
        while iterator.value():
            item = iterator.value()
            tool_id = item.data(0, Qt.ItemDataRole.UserRole)
            if tool_id in results:
                self._dispatch_status_update(item, results[tool_id])
            iterator += 1

    def update_all_apps(self):
        self.log_signal.emit("Checking installed WinGet packages before preparing an update preview...", "info")

        def update():
            from src.core.recovery.integration import get_engine, run_operations
            from src.core.recovery.packages import package_operations
            inventory = get_engine().handlers["package.winget.v1"].backend.inventory()
            identifiers = [row["id"] for row in inventory.values() if row["source"].casefold() == "winget"]
            if not identifiers:
                return True, "No installed packages from the WinGet source were found."
            return run_operations("Check and upgrade installed WinGet packages; manual recovery only", package_operations(identifiers, "upgrade"))

        self.recovery_controller.submit(update, self._package_changes_finished)

    def install_tools(self):
        self._change_selected_packages("install")

    def uninstall_tools(self):
        self._change_selected_packages("uninstall")

    def _change_selected_packages(self, action):
        identifiers = []
        selected_tools = []
        iterator = QTreeWidgetItemIterator(self.tools_tree)
        while iterator.value():
            item = iterator.value()
            tool = self.tools_installer.tools.get(item.data(0, Qt.ItemDataRole.UserRole))
            if tool is not None and item.checkState(0) == Qt.CheckState.Checked:
                selected_tools.append(tool)
                # Catalogue IDs are exact. Fuzzy name detections never select removal targets.
                if sys.platform == "win32" and not tool.winget_id:
                    QMessageBox.warning(self, "Package unavailable", f"{tool.name} has no supported exact WinGet identifier. No selected changes were started.")
                    return
                identifiers.append(tool.winget_id)
            iterator += 1
        if not identifiers:
            QMessageBox.information(self, "Selection Required", "Please select applications first.")
            return
        self._run_package_change(action, identifiers, selected_tools)

    def _run_package_change(self, action, identifiers, selected_tools):
        def change():
            if sys.platform != "win32":
                from src.core.app_manager import AppManager
                mapping = {"brave": "brave-browser", "vscode": "code", "7zip": "p7zip-full", "python": "python3",
                           "chrome": "google-chrome-stable"}
                method = AppManager.install_app if action == "install" else AppManager.uninstall_app
                for selected in selected_tools:
                    result = method(mapping.get(selected.id, selected.id))
                    if result is None or result.returncode != 0:
                        return False, f"{action.capitalize()} failed for {selected.name}. Review the package manager output before retrying."
                return True, f"The package manager completed {action} for the selection."
            from src.core.recovery.integration import run_operations
            from src.core.recovery.packages import package_operations
            return run_operations(f"{action.capitalize()} selected applications", package_operations(identifiers, action))

        self.recovery_controller.submit(change, self._package_changes_finished)

    def _package_changes_finished(self, outcome):
        self.recovery_controller._report(outcome)
        self.progress_bar.hide()
        self.check_tools_signal.emit(True)

    def _update_item_status_by_id(self, tool_id, is_installed):
        iterator = QTreeWidgetItemIterator(self.tools_tree)
        while iterator.value():
            item = iterator.value()
            if item.data(0, Qt.ItemDataRole.UserRole) == tool_id:
                self._dispatch_status_update(item, is_installed)
                break
            iterator += 1

    def _install_tool_bg(self, tool):
        from src.core.app_manager import AppManager
        if sys.platform == "win32" and not tool.winget_id:
            self.log_signal.emit(f"No supported exact package ID is available for {tool.name}.", "error")
            return
        result = AppManager.install_app(tool.winget_id if sys.platform == "win32" else tool.id)
        if result is None:
            self.log_signal.emit(f"Installation is unsupported for {tool.name} on this platform.", "error")
            return
        self.log_signal.emit(result.stdout or result.stderr, "info" if result.returncode == 0 else "error")
        self.check_tools_signal.emit(True)

    def _brand_tool_installation(self, tool):
        """Creates a branded shortcut for the installed tool with icon overlay."""
        if sys.platform != 'win32':
            return # Branding/Shortcuts are currently Windows-only
        try:
            self.log_signal.emit(f"Applying Ghosty branding to {tool.name}...", "info")
            # 1. Determine EXE path
            self.log_signal.emit(f"Locating executable for {tool.name}...", "debug")
            exe_path = None
            
            # Use executable_name if available, fallback to tool name
            lookup_names = []
            if getattr(tool, 'executable_name', None):
                lookup_names.append(tool.executable_name)
            lookup_names.append(tool.name)
            if not tool.name.lower().endswith(".exe"):
                lookup_names.append(f"{tool.name}.exe")

            # A. Look for -OutFile patterns in install commands (manual downloads)
            for cmd in tool.install_commands:
                match = re.search(r'-OutFile\s+["\']?([^"\']+\.exe)["\']?', cmd, re.IGNORECASE)
                if match:
                    potential_path = match.group(1).replace('$env:USERPROFILE', os.environ['USERPROFILE'])
                    potential_path = os.path.expandvars(potential_path)
                    if os.path.exists(potential_path):
                        exe_path = potential_path
                        break
            
            # B. Try Get-Command via PowerShell for each lookup name
            if not exe_path:
                for name in lookup_names:
                    try:
                        from src.utils.helpers import run_command
                        ps_cmd = ["powershell.exe", "-NoProfile", "-Command", f"Write-Host (Get-Command '{name}' -ErrorAction SilentlyContinue).Source"]
                        res = run_command(ps_cmd, timeout=5)
                        if res.stdout.strip() and os.path.exists(res.stdout.strip()):
                            exe_path = res.stdout.strip()
                            break
                    except:
                        continue
            
            # C. Robust search in common directories
            if not exe_path:
                common_roots = [
                    os.environ.get('ProgramFiles', 'C:\\Program Files'),
                    os.environ.get('ProgramFiles(x86)', 'C:\\Program Files (x86)'),
                    os.path.join(os.environ.get('LOCALAPPDATA', ''), 'Programs')
                ]
                
                for root in common_roots:
                    if not os.path.exists(root): continue
                    for name in lookup_names:
                        # Try exact match in root (unlikely but possible)
                        # More likely: root/ToolName/ToolName.exe or root/Manufacturer/ToolName.exe
                        # We'll search one level deep for performance
                        try:
                            for item in os.listdir(root):
                                item_path = os.path.join(root, item)
                                if os.path.isdir(item_path):
                                    # Check if name is in this folder
                                    target = os.path.join(item_path, name if name.lower().endswith(".exe") else f"{name}.exe")
                                    if os.path.exists(target):
                                        exe_path = target
                                        break
                            if exe_path: break
                        except:
                            continue
                    if exe_path: break

            if not exe_path:
                self.log_signal.emit(f"Could not find executable for {tool.name} to create branded shortcut.", "debug")
                return

            self.log_signal.emit(f"Found executable at: {exe_path}", "debug")

            # 2. Find Ghosty Icon
            ghosty_icon_path = os.path.join(self.project_root, "images", "ghosty icon.ico")
            if not os.path.exists(ghosty_icon_path):
                self.log_signal.emit("Ghosty icon not found, skipping branding.", "debug")
                return

            # 3. Create branded icon (Overlay)
            branded_icon_path = ghosty_icon_path
            
            try:
                temp_dir = os.path.join(os.environ['TEMP'], 'GhostyBranding')
                os.makedirs(temp_dir, exist_ok=True)
                # Use a unique name to avoid conflicts
                clean_tool_name = "".join([c for c in tool.name if c.isalnum()])
                original_icon_png = os.path.join(temp_dir, f"{clean_tool_name}_orig.png")
                final_icon_ico = os.path.join(temp_dir, f"{clean_tool_name}_branded.ico")
                
                # Extract original icon via PowerShell
                ps_extract_cmd = f"""
                Add-Type -AssemblyName System.Drawing
                [System.Drawing.Icon]::ExtractAssociatedIcon('{exe_path}').ToBitmap().Save('{original_icon_png}', [System.Drawing.Imaging.ImageFormat]::Png)
                """
                
                subprocess.run(["powershell.exe", "-NoProfile", "-Command", ps_extract_cmd], 
                             shell=False, capture_output=True, creationflags=CREATE_NO_WINDOW)
                
                if os.path.exists(original_icon_png):
                    # Load images
                    base = Image.open(original_icon_png).convert("RGBA")
                    overlay = Image.open(ghosty_icon_path).convert("RGBA")
                    
                    # Resize overlay (small in top right)
                    w, h = base.size
                    # User requested "small in the top right corner"
                    ov_w = int(w * 0.4)
                    ov_h = int(h * 0.4)
                    overlay = overlay.resize((ov_w, ov_h), Image.Resampling.LANCZOS)
                    
                    # Paste in top right
                    # (w - ov_w) is the X coordinate for top-right
                    base.paste(overlay, (w - ov_w, 0), overlay)
                    
                    # Save as ICO (keeping original size)
                    base.save(final_icon_ico, format="ICO", sizes=[(w, h)])
                    branded_icon_path = final_icon_ico
                    self.log_signal.emit("Created composite branded icon with Ghosty overlay.", "debug")
            except Exception as e:
                logger.error(f"Failed to create composite icon: {e}")
                self.log_signal.emit(f"Using standard Ghosty icon (Overlay failed: {e})", "debug")

            # 4. Create Shortcut
            self.log_signal.emit(f"Creating branded desktop shortcut for {tool.name}...", "info")
            desktop = os.path.join(os.environ['USERPROFILE'], 'Desktop')
            # Sanitize name for filename
            safe_name = "".join([c for c in tool.name if c.isalnum() or c in (' ', '.', '_', '-')]).strip()
            shortcut_name = f"{safe_name}.lnk"
            shortcut_path = os.path.join(desktop, shortcut_name)
            
            # Using PowerShell to create the COM object and shortcut
            ps_shortcut_cmd = f"""
            $WshShell = New-Object -ComObject WScript.Shell
            $Shortcut = $WshShell.CreateShortcut('{shortcut_path}')
            $Shortcut.TargetPath = '{exe_path}'
            $Shortcut.IconLocation = '{branded_icon_path}'
            $Shortcut.Description = 'Installed via Ghosty Tools'
            $Shortcut.Save()
            """
            
            subprocess.run(["powershell.exe", "-NoProfile", "-Command", ps_shortcut_cmd], 
                         shell=False, creationflags=CREATE_NO_WINDOW)
            self.log_signal.emit(f"Created branded shortcut for {tool.name} on Desktop.", "success")
            
        except Exception as e:
            logger.error(f"Branding failed for {tool.name}: {e}")
            self.log_signal.emit(f"Ghosty branding failed for {tool.name}: {e}", "warning")
