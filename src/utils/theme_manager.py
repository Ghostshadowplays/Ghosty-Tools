import json
import os
from PyQt6.QtGui import QColor

class ThemeManager:
    DEFAULT_THEME = "Ghost Mint"
    DEFAULT_THEMES = {
        "Ghost Mint": {
            "primary": "#19c37d",
            "secondary": "#93b8f5",
            "background": "#0a0e0d",
            "surface": "#111716",
            "text": "#e8efec",
            "accent": "#19c37d"
        },
        "Midnight Ind": {
            "primary": "#4158D0",
            "secondary": "#C850C0",
            "background": "#0f0f13",
            "surface": "#1a1a1f",
            "text": "#ffffff",
            "accent": "#4158D0"
        },
        "Deep Ocean": {
            "primary": "#0093E9",
            "secondary": "#80D0C7",
            "background": "#0b1116",
            "surface": "#151c24",
            "text": "#ffffff",
            "accent": "#0093E9"
        },
        "Dark Forest": {
            "primary": "#009345",
            "secondary": "#80D080",
            "background": "#0b160b",
            "surface": "#152415",
            "text": "#ffffff",
            "accent": "#009345"
        },
        "Neon Rose": {
            "primary": "#FF3CAC",
            "secondary": "#784BA0",
            "background": "#160b11",
            "surface": "#24151c",
            "text": "#ffffff",
            "accent": "#FF3CAC"
        },
        "Violet Night": {
            "primary": "#6A11CB",
            "secondary": "#2575FC",
            "background": "#110b16",
            "surface": "#1c1524",
            "text": "#ffffff",
            "accent": "#6A11CB"
        },
        "Warm Ember": {
            "primary": "#FBAB7E",
            "secondary": "#F7CE68",
            "background": "#16110b",
            "surface": "#241c15",
            "text": "#ffffff",
            "accent": "#FBAB7E"
        },
        "Clean Light": {
            "primary": "#4158D0",
            "secondary": "#8B5CF6",
            "background": "#f0f0f5",
            "surface": "#ffffff",
            "text": "#1a1a2e",
            "accent": "#4158D0"
        },
        "Light Warm": {
            "primary": "#d97706",
            "secondary": "#f59e0b",
            "background": "#faf8f5",
            "surface": "#ffffff",
            "text": "#1c1309",
            "accent": "#d97706"
        }
    }

    # Which themes count as "light" mode
    LIGHT_THEMES = {"Clean Light", "Light Warm"}

    def __init__(self, config_path="config/theme.json"):
        self.config_path = config_path
        self.current_theme = self.DEFAULT_THEME
        self.bg_intensity = 50
        self.custom_colors = {}
        self.load_settings()

    def load_settings(self):
        if os.path.exists(self.config_path):
            try:
                with open(self.config_path, "r") as f:
                    data = json.load(f)
                    self.current_theme = data.get("current_theme", self.DEFAULT_THEME)
                    self.bg_intensity = data.get("bg_intensity", 50)
                    self.custom_colors = data.get("custom_colors", {})
            except:
                pass

    def save_settings(self):
        os.makedirs(os.path.dirname(self.config_path), exist_ok=True)
        with open(self.config_path, "w") as f:
            json.dump({
                "current_theme": self.current_theme,
                "bg_intensity": self.bg_intensity,
                "custom_colors": self.custom_colors
            }, f)

    def get_color_inputs(self):
        colors = self.DEFAULT_THEMES.get(self.current_theme, self.DEFAULT_THEMES[self.DEFAULT_THEME]).copy()
        if self.current_theme == "Custom":
            colors.update(self.custom_colors)
        return colors

    def get_theme_colors(self):
        colors = self.get_color_inputs()
        factor = max(15, round(self.bg_intensity * 2))
        sidebar = colors.get("sidebar_background", self._blend(colors["background"], colors["surface"], 0.25))
        for role, value in (("background", colors["background"]), ("surface", colors["surface"]),
                            ("sidebar_background", sidebar)):
            colors[role] = QColor(value).lighter(factor).name()
        background, surface, sidebar = (colors[key] for key in ("background", "surface", "sidebar_background"))
        primary = colors["primary"]
        colors["text"] = self.readable(colors["text"], background)
        colors["card_text"] = self.readable(colors["text"], surface)
        colors["muted"] = self.readable(self._blend(colors["text"], background, 0.28), background)
        colors["card_muted"] = self.readable(self._blend(colors["card_text"], surface, 0.28), surface)
        colors["border"] = self._blend(surface, colors["card_text"], 0.10)
        colors["primary_ink"] = max(("#000000", "#ffffff"), key=lambda color: self.contrast(color, primary))
        colors["accent_text"] = self.readable(primary, surface)
        colors["hover"] = self._blend(surface, primary, 0.10)
        colors.setdefault("sidebar_hover", self._blend(sidebar, primary, 0.10))
        colors.setdefault("sidebar_selected", self._blend(sidebar, primary, 0.16))
        colors["sidebar_text"] = self.readable(colors.get("sidebar_text", colors["text"]), sidebar)
        colors["sidebar_muted"] = self.readable(
            colors.get("sidebar_muted", self._blend(colors["sidebar_text"], sidebar, 0.28)), sidebar)
        colors["sidebar_selected_text"] = self.readable(
            colors.get("sidebar_selected_text", colors["sidebar_text"]), colors["sidebar_selected"])
        colors.setdefault("sidebar_accent", primary)
        colors.setdefault("sidebar_border", self._blend(sidebar, colors["sidebar_text"], 0.15))
        for role in ("good", "warning", "problem"):
            colors[role] = self.status_color(role, surface)
        return colors

    @staticmethod
    def contrast(first, second):
        def luminance(color):
            channels = QColor(color).getRgbF()[:3]
            linear = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in channels]
            return sum(value * weight for value, weight in zip(linear, (0.2126, 0.7152, 0.0722)))

        dark, light = sorted((luminance(first), luminance(second)))
        return (light + 0.05) / (dark + 0.05)

    @classmethod
    def readable(cls, foreground, background):
        if cls.contrast(foreground, background) >= 4.5:
            return foreground
        return max(("#000000", "#ffffff"), key=lambda color: cls.contrast(color, background))

    @classmethod
    def status_color(cls, role, background):
        base = {"good": "#19c37d", "warning": "#e2aa39", "problem": "#ef8059"}[role]
        target = max(("#000000", "#ffffff"), key=lambda color: cls.contrast(color, background))
        for step in range(21):
            color = cls._blend(base, target, step / 20)
            if cls.contrast(color, background) >= 4.5:
                return color
        return target

    @staticmethod
    def _blend(first, second, weight):
        first, second = QColor(first), QColor(second)
        return QColor(*(round(a * (1 - weight) + b * weight)
                        for a, b in zip(first.getRgb()[:3], second.getRgb()[:3]))).name()

    def set_theme(self, theme_name):
        if theme_name in self.DEFAULT_THEMES or theme_name == "Custom":
            self.current_theme = theme_name
            self.save_settings()

    def get_stylesheet(self):
        colors = self.get_theme_colors()
        background = colors["background"]
        surface = colors["surface"]
        sidebar = colors["sidebar_background"]
        muted = colors["muted"]
        border = colors["border"]
        hover = colors["hover"]
        primary_ink = colors["primary_ink"]
        accent = colors["primary"]
        text = colors["text"]

        system_warning_fill = self._blend(background, self.status_color("warning", background), 0.12)
        system_warning = self.status_color("warning", system_warning_fill)

        hero_background = surface
        if self.contrast(surface, "#ffffff") > self.contrast(surface, "#000000"):
            hero_ink = ("card_text", "card_muted", "accent_text", "good", "warning", "problem")
            for strength in (0.22, 0.16, 0.12):
                hero_tint = self._blend(surface, accent, strength)
                if any(self.contrast(colors[role], hero_tint) < 4.5 for role in hero_ink):
                    continue
                hero_background = (
                    "qradialgradient(cx: 0.08, cy: 0.2, radius: 0.55, fx: 0.08, fy: 0.2, "
                    f"stop: 0 {hero_tint}, stop: 0.55 {self._blend(surface, hero_tint, 0.38)}, stop: 1 {surface})"
                )
                break

        return f"""
            QDialog#UserGuide {{ background: {background}; }}
            QDialog#UserGuide QTextBrowser {{ font-size: 14px; }}
            QLabel#AdminNotice, QFrame#DashboardCard QLabel#AdminNotice,
            QWidget#SystemPage QLabel#SystemAdminNotice {{
                color: {system_warning}; background: {system_warning_fill};
                border: 1px solid {system_warning}; border-radius: 8px; padding: 10px 14px;
            }}
            QWidget#SystemPage QPushButton#SystemDiskConversion, QPushButton#ProcessTerminate, QPushButton#DangerBtn {{
                color: {colors["problem"]}; border-color: {colors["problem"]}; font-weight: 600;
            }}
            QWidget#SystemPage QPushButton#SystemDiskConversion:hover,
            QWidget#SystemPage QPushButton#SystemDiskConversion:focus,
            QPushButton#ProcessTerminate:hover, QPushButton#ProcessTerminate:focus, QPushButton#DangerBtn:hover, QPushButton#DangerBtn:focus {{
                color: {self.status_color("problem", hover)}; background: {hover};
                border-color: {colors["card_text"]};
            }}
            QWidget#SystemPage QPushButton#SystemDiskConversion:pressed, QPushButton#ProcessTerminate:pressed, QPushButton#DangerBtn:pressed {{
                color: {self.status_color("problem", border)}; background: {border};
            }}
            QPushButton#DangerBtn:disabled {{
                color: {colors["card_muted"]}; border-color: {border};
            }}
            QPushButton#PrimaryBtn:disabled {{
                color: {colors["card_muted"]}; background: {surface}; border-color: {border};
            }}
            QCheckBox {{ spacing: 8px; }}
            QCheckBox::indicator, QTreeWidget::indicator {{
                width: 14px; height: 14px; border: 1px solid {colors["card_muted"]};
                border-radius: 3px; background: {surface};
            }}
            QCheckBox::indicator:checked, QTreeWidget::indicator:checked {{
                background: {accent}; border-color: {accent};
            }}
            QCheckBox::indicator:indeterminate, QTreeWidget::indicator:indeterminate {{
                border: 2px solid {accent}; background: {hover};
            }}
            QCheckBox::indicator:hover, QTreeWidget::indicator:hover {{
                border-color: {colors["card_text"]};
            }}
            QCheckBox::indicator:disabled, QTreeWidget::indicator:disabled {{
                border-color: {border};
            }}
            QLabel#WarningText {{ color: {colors["warning"]}; font-weight: 600; }}
            QLabel#GoodText {{ color: {colors["good"]}; font-weight: 600; }}
            QLabel#ProblemText {{ color: {colors["problem"]}; font-weight: 600; }}
            QLabel#SensorOutput, QTextEdit#LogText, QLineEdit#PasswordOutput {{
                font-family: "Consolas", "Menlo", monospace;
            }}
            QTextEdit#LogText, QLineEdit#PasswordOutput {{ color: {text}; }}
            QFrame#DashboardCard QCheckBox {{ color: {colors["card_text"]}; }}
            QFrame#ExeDropZone {{
                border: 1px dashed {border}; border-radius: 8px; background: {surface};
            }}
            QFrame#ExeDropZone[dragActive="true"] {{ border-color: {accent}; background: {hover}; }}
            QFrame#DashboardHero QLabel, QFrame#DashboardCard QLabel, QFrame#MonitorCard QLabel {{
                color: {colors["card_text"]};
            }}
            QFrame#DashboardHero QLabel#MutedText, QFrame#DashboardCard QLabel#MutedText,
            QFrame#DashboardCard QLabel#SectionTitle, QFrame#MonitorCard QLabel#SectionTitle,
            QFrame#MonitorCard QLabel#MutedText, QFrame#DashboardHero QLabel#SectionTitle {{
                color: {colors["card_muted"]};
            }}
            QFrame#AttentionRow {{
                border: 1px solid {border}; border-radius: 8px;
            }}
            QLabel#AttentionTitle, QLabel#PulseStatus {{ font-weight: 700; }}
            QLabel#PulseStatus[role="good"] {{ color: {colors["good"]}; }}
            QLabel#PulseStatus[role="warning"] {{ color: {colors["warning"]}; }}
            QLabel#PulseStatus[role="problem"] {{ color: {colors["problem"]}; }}
            QPushButton#ElevateButton {{ background: {colors["good"]}; color: {self.readable("#000000", colors["good"])}; }}
            QPushButton#ElevateButton:hover {{ border-color: {text}; }}
            QMainWindow, QDialog {{
                background: {background}; color: {text};
            }}
            QWidget {{
                background: transparent; color: {text};
                font-family: "Inter", "Segoe UI"; font-size: 13px;
            }}
            QWidget#RightPanel {{ background: {background}; }}
            QFrame#AppearanceOverlay {{
                background: {surface}; border: 1px solid {border}; border-radius: 12px;
            }}
            QFrame#Sidebar {{
                background: {sidebar}; border: none; border-right: 1px solid {colors['sidebar_border']};
            }}
            QFrame#Sidebar QLabel#BrandName {{ color: {colors['sidebar_text']}; }}
            QFrame#Sidebar QLabel#BrandTagline, QFrame#Sidebar QLabel#NavSection,
            QFrame#Sidebar QLabel#NavTitle, QFrame#Sidebar QLabel#NavChevron {{ color: {colors['sidebar_muted']}; }}
            QFrame#Sidebar QPushButton {{ color: {colors['sidebar_text']}; border-color: {colors['sidebar_border']}; }}
            QFrame#Sidebar QPushButton:hover {{ background: {colors['sidebar_hover']}; border-color: {colors['sidebar_accent']}; }}
            QFrame#Sidebar QPushButton#NavButton {{ background: transparent; border-color: transparent; }}
            QFrame#Sidebar QPushButton#NavButton:hover {{ background: {colors['sidebar_hover']}; }}
            QFrame#Sidebar QPushButton#NavButton:checked {{
                background: {colors['sidebar_selected']}; border-left: 3px solid {colors['sidebar_accent']};
            }}
            QFrame#Sidebar QPushButton#NavButton:checked QLabel#NavTitle {{ color: {colors['sidebar_selected_text']}; }}
            QFrame#Sidebar QPushButton#NavButton:checked QLabel#NavChevron {{ color: {colors['sidebar_accent']}; }}
            QFrame#Sidebar QLineEdit#ToolSearch {{ background: {sidebar}; color: {colors['sidebar_text']}; border-color: {colors['sidebar_border']}; }}
            QFrame#Sidebar QLineEdit#ToolSearch:focus {{ border-color: {colors['sidebar_accent']}; }}
            QFrame#HeaderFrame {{
                background: {background}; border: none; border-bottom: 1px solid {border};
            }}
            QLabel#BrandName {{ font-size: 21px; font-weight: 700; letter-spacing: 1px; }}
            QLabel#BrandTagline, QLabel#SectionTitle, QLabel#NavSection {{
                color: {muted}; font-size: 11px; font-weight: 600; letter-spacing: 1.5px;
            }}
            QLabel#NavSection {{ padding: 18px 12px 5px 12px; }}
            QLabel#MutedText {{ color: {muted}; font-size: 13px; }}
            QLabel#PageTitle {{ font-size: 26px; font-weight: 600; }}
            QLabel#Breadcrumb {{ color: {muted}; font-size: 11px; letter-spacing: 1px; }}
            QLabel#WorkspaceTitle {{ font-size: 14px; font-weight: 600; }}
            QLabel#HeroEyebrow {{ color: {colors["accent_text"]}; font-size: 11px; font-weight: 600; letter-spacing: 2px; }}
            QLabel#HeroTitle {{ font-family: "Space Grotesk", "Inter", "Segoe UI"; font-size: 26px; font-weight: 700; }}
            QLabel#SpeedTestResult {{ color: {colors["card_text"]}; font-size: 17px; font-weight: 600; }}
            QLabel#MetricValue {{ font-family: "Space Grotesk", "Inter", "Segoe UI"; font-size: 26px; font-weight: 700; }}
            QFrame#DashboardHero {{
                background: {hero_background}; border: 1px solid {border};
                border-radius: 14px;
            }}
            QFrame#DashboardCard, QFrame#MonitorCard {{
                background: {surface}; border: 1px solid {border}; border-radius: 14px;
            }}
            QPushButton {{
                background: {surface}; border: 1px solid {border}; border-radius: 7px;
                padding: 8px 14px; color: {colors["card_text"]}; min-height: 16px;
            }}
            QPushButton:hover {{ background: {hover}; border-color: {accent}; color: {self.readable(colors["card_text"], hover)}; }}
            QPushButton:pressed {{ background: {border}; }}
            QPushButton:disabled {{ color: {colors["card_muted"]}; }}
            QPushButton:focus {{ border: 1px solid {accent}; }}
            QPushButton#PrimaryBtn {{
                background: {accent}; color: {primary_ink}; border-color: {accent}; font-weight: 600;
            }}
            QPushButton#PrimaryBtn:hover {{ background: {accent}; color: {primary_ink}; }}
            QPushButton#PrimaryBtn:focus {{ border: 2px solid {primary_ink}; }}
            QPushButton#AppearanceMode:checked {{
                background: {hover}; border: 2px solid {accent}; color: {text};
            }}
            QPushButton#NavButton {{
                background: transparent; border: 1px solid transparent;
                border-radius: 7px; padding: 0; min-height: 37px; max-height: 37px;
            }}
            QPushButton#NavButton:hover {{ background: {hover}; }}
            QPushButton#NavButton:checked {{ background: {hover}; border-left: 3px solid {accent}; }}
            QPushButton#NavButton:focus {{ border: 1px solid {accent}; }}
            QLabel#NavTitle {{ color: {muted}; font-size: 12px; }}
            QLabel#NavChevron {{ color: {muted}; font-size: 16px; }}
            QPushButton#NavButton:checked QLabel#NavTitle {{ color: {text}; font-weight: 600; }}
            QPushButton#NavButton:checked QLabel#NavChevron {{ color: {accent}; }}
            QLineEdit#ToolSearch {{
                background: {surface}; border: 1px solid {border}; border-radius: 7px;
                padding: 9px 10px; font-size: 11px;
            }}
            QLineEdit#ToolSearch:focus {{ border-color: {accent}; }}
            QGroupBox {{
                background: {surface}; border: 1px solid {border}; border-radius: 9px;
                margin-top: 18px; padding: 12px;
            }}
            QGroupBox::title {{
                subcontrol-origin: margin; left: 14px; padding: 0 5px;
                color: {muted}; font-size: 10px; font-weight: 600;
            }}
            QGroupBox#ActivityPane {{ margin: 0; border-radius: 0; border-width: 1px 0 0 0; }}
            QGroupBox#ActivityPane::title {{ color: transparent; }}
            QFrame#WorkspaceFooter {{ background: {surface}; border-top: 1px solid {border}; }}
            QTextEdit#ActivityOutput {{
                background: transparent; border: none; color: {text};
                font-family: 'Consolas', 'Menlo', monospace; font-size: 11px;
            }}
            QPushButton#LogToggle {{ background: transparent; border: none; text-align: left; padding: 4px 8px; }}
            QFrame#DashboardHero QPushButton#LinkButton {{
                color: {colors["accent_text"]}; background: transparent; border: none;
                text-align: left; padding: 2px 0; text-decoration: underline;
            }}
            QPushButton#QuickAction {{ text-align: left; background: transparent; border-color: {border}; }}
            QSplitter::handle {{ background: {border}; }}
            QSplitter::handle:hover {{ background: {accent}; }}
            QScrollArea, QScrollArea > QWidget > QWidget {{ border: none; background: transparent; }}
            QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QSpinBox {{
                background: {background}; border: 1px solid {border}; border-radius: 6px;
                padding: 7px; color: {text}; selection-background-color: {accent}; selection-color: {primary_ink};
            }}
            QComboBox QAbstractItemView {{
                background: {surface}; color: {colors["card_text"]};
                selection-background-color: {hover}; selection-color: {self.readable(colors["card_text"], hover)};
            }}
            QTreeWidget#ProcessList {{ color: {colors["card_text"]}; }}
            QTreeWidget#ProcessList::item:selected {{ color: {self.readable(colors["card_text"], hover)}; }}
            QTreeWidget#ProcessList QHeaderView::section {{ color: {colors["card_muted"]}; }}
            QTreeWidget, QListWidget {{
                background: {surface}; border: 1px solid {border}; border-radius: 8px; color: {colors["card_text"]};
                alternate-background-color: {self._blend(surface, colors["card_text"], 0.04)};
            }}
            QTreeWidget::item, QListWidget::item {{ padding: 8px; border-bottom: 1px solid {border}; }}
            QTreeWidget::item:selected, QListWidget::item:selected {{
                background: {hover}; color: {self.readable(colors["card_text"], hover)};
            }}
            QHeaderView::section {{
                background: {surface}; color: {colors["card_muted"]}; padding: 8px;
                border: none; border-bottom: 1px solid {border}; font-weight: 600;
            }}
            QTabWidget::pane {{ background: {surface}; border: 1px solid {border}; border-radius: 8px; }}
            QTabBar::tab {{ background: transparent; color: {muted}; padding: 11px 16px; border-bottom: 2px solid transparent; }}
            QTabBar::tab:selected {{ color: {text}; border-bottom: 2px solid {accent}; }}
            QProgressBar {{ background: {hover}; border: none; border-radius: 3px; text-align: center; }}
            QProgressBar::chunk {{ background: {accent}; border-radius: 3px; }}
            QSlider::groove:horizontal {{
                background: {border}; height: 4px; border-radius: 2px;
            }}
            QSlider::handle:horizontal {{
                background: {accent}; width: 16px; margin: -6px 0; border-radius: 8px;
            }}
            QScrollBar:vertical {{ background: transparent; width: 7px; margin: 0; }}
            QScrollBar:horizontal {{ background: transparent; height: 7px; margin: 0; }}
            QScrollBar::handle:vertical {{ background: {border}; min-height: 24px; border-radius: 3px; }}
            QScrollBar::handle:horizontal {{ background: {border}; min-width: 24px; border-radius: 3px; }}
            QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
            QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
            QFrame#NotificationBanner {{ background: {hover}; border-bottom: 1px solid {border}; }}
            QToolTip {{ background: {surface}; color: {colors["card_text"]}; border: 1px solid {border}; padding: 6px; }}
        """
