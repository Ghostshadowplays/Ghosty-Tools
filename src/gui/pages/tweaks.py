"""Customization page: Windows tweaks applied through the recovery engine."""

import platform
import sys
from src.gui.dashboard import DashboardCard, PageHeader
from PyQt6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QMessageBox, QPushButton, QScrollArea, QVBoxLayout, QWidget


class TweaksPageMixin:
    def setup_tweaks_page(self):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 20, 28, 20)
        layout.setSpacing(16)

        header = PageHeader("System Tweaks", "Optimize system performance and privacy settings.")
        layout.addWidget(header)

        if sys.platform != 'win32':
            notice_card = DashboardCard("NOT AVAILABLE ON THIS PLATFORM")
            msg = QLabel(
                f"System Tweaks are Windows-only registry and system settings.\n\n"
                f"They are not available on {platform.system()}.\n\n"
                f"Use your system's built-in settings or a platform-specific tool to manage performance and privacy."
            )
            msg.setObjectName("MutedText")
            msg.setWordWrap(True)
            notice_card.layout.addWidget(msg)
            layout.addWidget(notice_card)
            layout.addStretch()
            scroll.setWidget(page)
            self.content_stack.addWidget(scroll)
            # Still need self.tweaks defined so toggle_all_tweaks doesn't crash
            self.tweaks = {}
            return

        layout.addWidget(self._make_admin_notice())

        self.tweaks = {
            "delete_temp": QCheckBox("Delete Temporary Files"),
            "disable_telemetry": QCheckBox("Disable Telemetry"),
            "disable_activity": QCheckBox("Disable Activity History"),
            "disable_gamedvr": QCheckBox("Disable GameDVR"),
            "disable_hibernation": QCheckBox("Disable Hibernation"),
            "disable_homegroup": QCheckBox("Disable HomeGroup"),
            "prefer_ipv4": QCheckBox("Prefer IPv4 over IPv6"),
            "disable_location": QCheckBox("Disable Location Tracking"),
            "disable_storage_sense": QCheckBox("Disable Storage Sense"),
            "disable_wifi_sense": QCheckBox("Disable Wi-Fi Sense"),
            "enable_end_task": QCheckBox("Enable End Task With Right Click"),
            "set_services_manual": QCheckBox("Set Unnecessary Services to Manual"),
            "ultimate_performance": QCheckBox("Enable Ultimate Performance power plan"),
            "disable_web_search": QCheckBox("Disable Start Menu web search"),
            "classic_context_menu": QCheckBox("Windows 11 classic context menu"),
            "disable_ad_id": QCheckBox("Disable Advertising ID"),
            "disable_spotlight": QCheckBox("Disable Lock Screen Spotlight"),
            "disable_copilot": QCheckBox("Disable Windows Copilot"),
            "disable_news": QCheckBox("Disable News and Interests"),
            "show_file_ext": QCheckBox("Show file extensions"),
            "show_hidden": QCheckBox("Show hidden files (incl. protected)"),
            "disable_game_mode": QCheckBox("Disable Game Mode"),
            "disable_background_apps": QCheckBox("Disable Background Apps"),
            "disable_reserved_storage": QCheckBox("Disable Reserved Storage"),
            "disable_fast_startup": QCheckBox("Disable Fast Startup"),
            "disable_search_indexing": QCheckBox("Disable Search Indexing"),
            "disable_sysmain": QCheckBox("Disable Superfetch (SysMain)"),
        }
        
        # Categories mapping
        categories = {
            "Privacy & Security": ["disable_telemetry", "disable_activity", "disable_location", "disable_wifi_sense", "disable_web_search", "disable_ad_id", "disable_spotlight", "disable_background_apps"],
            "System Performance": ["delete_temp", "disable_gamedvr", "disable_hibernation", "disable_storage_sense", "prefer_ipv4", "ultimate_performance", "disable_game_mode", "disable_reserved_storage", "disable_fast_startup", "disable_sysmain"],
            "Interface & Services": ["enable_end_task", "disable_homegroup", "set_services_manual", "classic_context_menu", "disable_copilot", "disable_news", "show_file_ext", "show_hidden", "disable_search_indexing"]
        }

        for cat_name, tweak_keys in categories.items():
            card = DashboardCard(cat_name)
            # Use the internal layout of DashboardCard
            for key in tweak_keys:
                if key in self.tweaks:
                    card.layout.addWidget(self.tweaks[key])
            layout.addWidget(card)

        btn_layout = QHBoxLayout()
        select_all_btn = QPushButton("Select All")
        select_all_btn.setFixedHeight(35)
        select_all_btn.clicked.connect(lambda _: self.toggle_all_tweaks(True))
        
        deselect_all_btn = QPushButton("Deselect All")
        deselect_all_btn.setFixedHeight(35)
        deselect_all_btn.clicked.connect(lambda _: self.toggle_all_tweaks(False))
        
        btn_layout.addWidget(select_all_btn)
        btn_layout.addWidget(deselect_all_btn)
        layout.addLayout(btn_layout)

        confirm_btn = QPushButton("Apply Selected Tweaks")
        confirm_btn.setMinimumHeight(45)
        confirm_btn.setObjectName("PrimaryBtn")
        confirm_btn.clicked.connect(self.confirm_changes)
        layout.addWidget(confirm_btn)
        
        layout.addStretch()
        scroll.setWidget(page)
        self.content_stack.addWidget(scroll)

    def toggle_all_tweaks(self, checked):
        for cb in self.tweaks.values():
            cb.setChecked(checked)

    def _run_recovery_tweaks(self, selected):
        from src.core.recovery.integration import run_operations, tweak_operations
        return self.recovery_controller.submit(lambda: run_operations(
            "Apply selected Windows tweaks", tweak_operations(selected)))

    def confirm_changes(self):
        selected = [name for name, checkbox in self.tweaks.items() if checkbox.isChecked()]
        if not selected:
            QMessageBox.information(self, "No Selection", "Select at least one tweak.")
            return
        return self._run_recovery_tweaks(selected)

    def _delete_temp_files(self):
        return self._run_recovery_tweaks(['delete_temp'])

    def _disable_telemetry(self):
        return self._run_recovery_tweaks(['disable_telemetry'])

    def _disable_activity_history(self):
        return self._run_recovery_tweaks(['disable_activity'])

    def _disable_gamedvr(self):
        return self._run_recovery_tweaks(['disable_gamedvr'])

    def _disable_hibernation(self):
        return self._run_recovery_tweaks(['disable_hibernation'])

    def _disable_homegroup(self):
        return self._run_recovery_tweaks(['disable_homegroup'])

    def _prefer_ipv4(self):
        return self._run_recovery_tweaks(['prefer_ipv4'])

    def _disable_location_tracking(self):
        return self._run_recovery_tweaks(['disable_location'])

    def _disable_storage_sense(self):
        return self._run_recovery_tweaks(['disable_storage_sense'])

    def _disable_wifi_sense(self):
        return self._run_recovery_tweaks(['disable_wifi_sense'])

    def _enable_end_task(self):
        return self._run_recovery_tweaks(['enable_end_task'])

    def _set_services_to_manual(self, services):
        from src.core.recovery.integration import run_operations, service_operation
        return self.recovery_controller.submit(lambda: run_operations("Set selected services to Manual", [
            service_operation(name, startup="Manual") for name in services]))


    def _enable_ultimate_performance(self):
        return self._run_recovery_tweaks(['ultimate_performance'])

    def _disable_web_search(self):
        return self._run_recovery_tweaks(['disable_web_search'])

    def _enable_classic_context_menu(self):
        return self._run_recovery_tweaks(['classic_context_menu'])

    def _disable_advertising_id(self):
        return self._run_recovery_tweaks(['disable_ad_id'])

    def _disable_spotlight(self):
        return self._run_recovery_tweaks(['disable_spotlight'])


    def _disable_copilot(self):
        return self._run_recovery_tweaks(['disable_copilot'])

    def _disable_news_and_interests(self):
        return self._run_recovery_tweaks(['disable_news'])

    def _show_file_extensions(self):
        return self._run_recovery_tweaks(['show_file_ext'])

    def _show_hidden_files(self):
        return self._run_recovery_tweaks(['show_hidden'])

    def _disable_game_mode(self):
        return self._run_recovery_tweaks(['disable_game_mode'])

    def _disable_background_apps(self):
        return self._run_recovery_tweaks(['disable_background_apps'])

    def _disable_reserved_storage(self):
        return self._run_recovery_tweaks(['disable_reserved_storage'])

    def _disable_fast_startup(self):
        return self._run_recovery_tweaks(['disable_fast_startup'])

    def _disable_search_indexing(self):
        return self._run_recovery_tweaks(['disable_search_indexing'])

    def _disable_sysmain(self):
        return self._run_recovery_tweaks(['disable_sysmain'])
    def toggle_windows_theme(self):
        if sys.platform != "win32":
            return
        from src.core.recovery.integration import get_engine, registry_operation, run_operations
        def apply():
            handler = get_engine().handlers["registry.value.v1"]
            state = handler.capture({"id": "apps_light_theme"})
            value = 0 if state.get("value", 1) else 1
            return run_operations("Change Windows light/dark preference", [
                registry_operation("apps_light_theme", value), registry_operation("system_light_theme", value)])
        self.recovery_controller.submit(apply)
