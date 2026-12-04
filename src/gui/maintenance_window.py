"""Full System Maintenance window.

Professional GhostyWare styling; the Ghosty Wizard personality lives in the
text.  The window only displays what ``MaintenanceWorker`` reports: progress is
the number of finished steps, the running step shows an indeterminate bar, and
the completion screen is built from verified step results.  The lore panel runs
on its own timers and animations, independently of maintenance execution.
"""

from __future__ import annotations

from datetime import datetime
import itertools
import math
import re
import sys

from PyQt6.QtCore import QByteArray, QEasingCurve, QPointF, QPropertyAnimation, QRectF, QTimer, Qt, pyqtSignal
from PyQt6.QtGui import (QColor, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QRadialGradient,
                         QTextBlockFormat, QTextCharFormat, QTextCursor)
from PyQt6.QtSvg import QSvgRenderer
from PyQt6.QtWidgets import (QCheckBox, QDialog, QFrame, QGraphicsDropShadowEffect, QGraphicsOpacityEffect,
                             QGridLayout, QHBoxLayout, QLabel, QPlainTextEdit, QProgressBar, QPushButton,
                             QScrollArea, QSizePolicy, QSpacerItem, QStackedWidget, QTextEdit, QTreeWidget,
                             QTreeWidgetItem, QVBoxLayout, QWidget)

from src.utils.helpers import get_resource_path

PURPLE = "#C586F0"
CYAN = "#00C8FF"
NEON_PURPLE = "#D61CFF"   # vivid magenta from the reference render
AQUA = "#00EEFF"          # electric aqua from the reference render
WIZARD_MAGENTA = "#C21FF0"
MASCOT_PATH = "images/maintenance_ghost.png"  # the ghost from the GhostyWare render, soft-edged
FALLBACK_MASCOT_PATH = "images/ghostmascot.png"

# Shown above everything while maintenance runs.  Interrupting DISM/SFC/CHKDSK or
# a package upgrade part-way can leave system files half-repaired, so say so plainly.
WARNING_BEFORE = ("Once maintenance starts, keep your computer on and plugged in, and leave Ghosty Tools open "
                  "until the wizard has finished.")
WARNING_RUNNING = ("REPAIR IN PROGRESS. Do not turn off, restart, sleep or unplug your computer, or close Ghosty "
                   "Tools, until maintenance has finished.")
WARNING_RUNNING_WHY = "Interrupting a repair can leave system files partially repaired."
WARNING_DONE = "Maintenance has finished. It is now safe to use your computer."
WARNING_DONE_RESTART = ("Maintenance has finished. It is now safe to use your computer. Restart when you can so "
                        "Windows can apply the repairs that run at startup.")

LORE = [
    ("ENTRY 001 — THE STORY BEHIND GHOSTYWARE", "A project built differently.",
     "GhostyWare was created with one simple idea: useful system tools shouldn't have to come with unnecessary costs, "
     "subscriptions or complicated software.\n\nBuilt independently by Ghostshadow, GhostyWare aims to give people more "
     "control over their computers, their privacy and their system maintenance."),
    ("ENTRY 002 — WHY GHOSTYWARE EXISTS", "Technology should work for you.",
     "Technology should empower people, not make their lives more complicated.\n\nGhostyWare is built around making "
     "useful tools accessible to everyone, without unnecessary barriers or complications."),
    ("ENTRY 003 — BUILT INDEPENDENTLY", "One project. Countless possibilities.",
     "Behind every tool is a project built through experimentation, learning, persistence and a determination to create "
     "something worthwhile.\n\nGhostyWare continues to grow through development, feedback and new ideas."),
    ("ENTRY 004 — PRIVACY MATTERS", "Your computer. Your control.",
     "Your computer belongs to you.\n\nGhostyWare believes users should have more control over their systems and "
     "understand the tools they choose to run.\n\nPrivacy and security should always be important parts of software "
     "development."),
    ("ENTRY 005 — THE JOURNEY CONTINUES", "Building something that lasts.",
     "GhostyWare isn't just about what exists today.\n\nIt's about continuously improving, building better tools and "
     "creating something that lasts."),
]

# Operation-specific rotating lines, keyed by step category.
WIZARD_LINES = {
    "recovery": ["The wizard is inspecting your system runes...", "Checking that the recovery wards are intact..."],
    "repair": ["Consulting the ancient scrolls of system integrity...", "Mending the enchanted component store...",
               "Re-binding the old runes to their stones..."],
    "cleanup": ["The dust bunnies are being banished!", "Tidying up the wizard's workshop...",
                "Sweeping the cobwebs from the temporary dungeons..."],
    "registry": ["Pruning ghost entries from the registry tree...", "Reading the registry's dusty pages..."],
    "services": ["Waking the sleeping guardians...", "Making sure every guardian is at its post..."],
    "network": ["Checking the magical network pathways...", "Listening to the whispers of the network adapters..."],
    "disk": ["Examining the storage crystals for cracks...", "Sharpening the solid-state runestones..."],
    "performance": ["Waving the wand of system optimisation...", "Recording every setting before the spell is cast..."],
    "verification": ["Double-checking the protective wards...", "Reading the final omens..."],
    "check": ["Peering into the crystal ball...", "Taking careful notes in the spellbook..."],
    "update": ["Gathering news from the package realms...", "Upgrading the wizard's toolkit..."],
}
STATUS_ICON = {"Succeeded": "✓", "Warning": "!", "Failed": "✗", "Skipped": "–", "Unverified": "?", "Running": "●",
               "Pending": "○"}

STYLE = f"""
QDialog#MaintenanceWindow {{ background-color: #0b0b10; }}
QWidget#MaintBody, QStackedWidget#MaintStack, QScrollArea#MaintScroll > QWidget > QWidget {{ background: transparent; }}
QLabel {{ color: #e6e6eb; }}
QLabel#MaintBrand {{ color: {PURPLE}; font-size: 15px; font-weight: 700; letter-spacing: 3px; }}
QLabel#MaintByline {{ color: #9a9aa6; font-size: 11px; }}
QLabel#MaintSection {{ color: {CYAN}; font-size: 13px; font-weight: 700; letter-spacing: 2px; }}
QLabel#MaintSubtle {{ color: #9a9aa6; font-size: 12px; }}
QLabel#MaintHeading {{ color: #ffffff; font-size: 22px; font-weight: 700; }}
QLabel#MaintWizardLine {{ color: {PURPLE}; font-size: 14px; font-style: italic; }}
QLabel#MaintCurrent {{ color: #ffffff; font-size: 13px; }}
QLabel#MaintPercent {{ color: {CYAN}; font-size: 20px; font-weight: 700; }}
QLabel#MaintLoreTag {{ color: {CYAN}; font-size: 10px; letter-spacing: 2px; }}
QLabel#MaintLoreTitle {{ color: {PURPLE}; font-size: 15px; font-weight: 700; }}
QLabel#MaintLoreBody {{ color: #c8c8d0; font-size: 12px; }}
QFrame#MaintPanel {{ background-color: #13131a; border: 1px solid #2a2140; border-radius: 10px; }}
QFrame#MaintHeader {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #16101f, stop:1 #0d1820);
                      border-bottom: 1px solid #2a2140; }}
QProgressBar#MaintOverall {{ background-color: #1b1b24; border: 1px solid #2a2140; border-radius: 6px; height: 12px;
                             text-align: center; color: transparent; }}
QProgressBar#MaintOverall::chunk {{ border-radius: 5px; background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                                    stop:0 {PURPLE}, stop:1 {CYAN}); }}
QProgressBar#MaintStep {{ background-color: #1b1b24; border: none; border-radius: 2px; max-height: 4px; }}
QProgressBar#MaintStep::chunk {{ background-color: {CYAN}; }}
QPlainTextEdit#MaintLog, QTreeWidget#MaintSteps {{ background-color: #0f0f15; color: #c8c8d0; border: 1px solid #22222c;
                                                  border-radius: 6px; font-family: Consolas, 'Cascadia Mono', monospace;
                                                  font-size: 11px; }}
QPushButton#MaintPrimary {{ background-color: {PURPLE}; color: #0b0b10; border: none; border-radius: 6px;
                            padding: 8px 18px; font-weight: 700; }}
QPushButton#MaintPrimary:disabled {{ background-color: #4a3b5a; color: #888; }}
QPushButton#MaintSecondary, QPushButton#MaintLoreNav {{ background: transparent; color: #c8c8d0;
                            border: 1px solid #2a2140; border-radius: 6px; padding: 6px 14px; }}
QPushButton#MaintSecondary:hover, QPushButton#MaintLoreNav:hover {{ border-color: {CYAN}; color: #ffffff; }}
QCheckBox {{ color: #c8c8d0; }}
QTreeWidget#MaintSteps::indicator {{ width: 12px; height: 12px; border: 1px solid #5a4a75; border-radius: 3px;
                                     background: #0f0f15; }}
QTreeWidget#MaintSteps::indicator:checked {{ background: {PURPLE}; border-color: {PURPLE}; }}
QTreeWidget#MaintSteps::indicator:disabled {{ background: #4a3b5a; border-color: #4a3b5a; }}
QScrollArea#MaintScroll, QScrollArea#MaintScroll > QWidget {{ background-color: #0b0b10; border: none; }}
QHeaderView::section {{ background-color: #16161f; color: #9a9aa6; border: none; border-bottom: 1px solid #2a2140;
                        padding: 4px 6px; }}
QScrollBar:vertical {{ background: #0f0f15; width: 10px; margin: 0; }}
QScrollBar::handle:vertical {{ background: #2a2140; border-radius: 4px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: {PURPLE}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar:horizontal {{ background: #0f0f15; height: 10px; }}
QScrollBar::handle:horizontal {{ background: #2a2140; border-radius: 4px; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
QDialog#MaintenanceWindow {{ background: qradialgradient(cx:0.2, cy:0.35, radius:1.1, fx:0.2, fy:0.35,
                             stop:0 #1a0b3a, stop:0.45 #0a0820, stop:1 #05040f); }}
QFrame#MaintHeader {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #120a2a, stop:1 #071426);
                      border: none; border-bottom: 1px solid qlineargradient(x1:0, y1:0, x2:1, y2:0,
                      stop:0 {NEON_PURPLE}, stop:1 {CYAN}); }}
QLabel#MaintBrand {{ color: {PURPLE}; font-size: 22px; font-weight: 800; font-style: italic; letter-spacing: 2px; }}
QLabel#MaintByline {{ color: #e6e6eb; font-size: 11px; font-weight: 600; }}
QLabel#MaintTitle {{ color: {PURPLE}; font-size: 16px; font-weight: 800; letter-spacing: 1px; }}
QLabel#MaintGear {{ color: {NEON_PURPLE}; font-size: 26px; }}
QFrame#MaintDivider {{ background: #3a2a6e; max-width: 1px; min-width: 1px; }}
QPushButton#MaintWinBtn {{ background: transparent; color: #cfd2ff; border: none; font-size: 18px; padding: 2px 10px; }}
QPushButton#MaintWinBtn:hover {{ color: {CYAN}; }}
QFrame#MaintWarning {{ background: #2a0f1a; border: 1px solid #ff5c7a; border-radius: 10px; }}
QFrame#MaintWarning[state="ready"] {{ background: #1a1430; border-color: #7a5cff; }}
QFrame#MaintWarning[state="done"] {{ background: #0c2420; border-color: #3ee8b5; }}
QLabel#MaintWarningIcon {{ color: #ffcc4d; font-size: 26px; font-weight: 800; }}
QFrame#MaintWarning[state="done"] QLabel#MaintWarningIcon {{ color: #3ee8b5; }}
QLabel#MaintWarningText {{ color: #ffffff; font-size: 14px; font-weight: 700; }}
QLabel#MaintHero {{ color: #ffffff; font-size: 34px; font-weight: 800; }}
QLabel#MaintHeroSub {{ color: {CYAN}; font-size: 17px; font-weight: 700; font-style: italic; }}
QFrame#MaintPanel {{ background-color: rgba(14, 10, 34, 215); border: 1px solid #3b2d8a; border-radius: 14px; }}
QFrame#MaintGlowPanel {{ background-color: rgba(14, 10, 34, 215); border: 1px solid {CYAN}; border-radius: 14px; }}
QLabel#MaintCardTitle {{ color: {PURPLE}; font-size: 14px; font-weight: 700; }}
QLabel#MaintCurrent {{ color: #ffffff; font-size: 15px; font-weight: 600; }}
QLabel#MaintPercent {{ color: {CYAN}; font-size: 40px; font-weight: 800; }}
QLabel#MaintCountIcon {{ font-size: 18px; color: {CYAN}; }}
QLabel#MaintCountIcon[kind="done"] {{ color: {PURPLE}; }}
QLabel#MaintCountName {{ color: #e6e6eb; font-size: 13px; }}
QLabel#MaintCountValue {{ color: #ffffff; font-size: 13px; font-weight: 700; }}
QLabel#MaintCountValue[kind="current"] {{ color: {CYAN}; }}
QProgressBar#MaintOverall {{ background-color: #15122e; border: 1px solid #3b2d8a; border-radius: 9px;
                             min-height: 18px; max-height: 18px; }}
QProgressBar#MaintOverall::chunk {{ border-radius: 8px; background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                                    stop:0 {NEON_PURPLE}, stop:1 {CYAN}); }}
QPlainTextEdit#MaintLog, QTreeWidget#MaintSteps {{ background-color: rgba(5, 4, 18, 160); color: #d8dcf0;
                                                  border: 1px solid #2a2160; border-radius: 8px; }}
QLabel#MaintSection {{ color: {CYAN}; font-size: 15px; font-weight: 700; letter-spacing: 0px; }}
QPushButton#MaintPrimary {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {NEON_PURPLE}, stop:1 #6a5cff);
                            color: #ffffff; border: none; border-radius: 8px; padding: 10px 22px; font-weight: 800; }}
QPushButton#MaintPrimary:hover {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #c77dff, stop:1 {CYAN}); }}
QFrame#MaintLore {{ background-color: rgba(14, 10, 34, 225); border: 1px solid {CYAN}; border-radius: 16px; }}
QLabel#MaintBook {{ color: {NEON_PURPLE}; font-size: 54px; }}
QLabel#MaintLoreTag {{ color: {PURPLE}; font-size: 15px; font-weight: 800; letter-spacing: 0px; }}
QLabel#MaintLoreTitle {{ color: #ffffff; font-size: 20px; font-weight: 800; }}
QLabel#MaintLoreBody {{ color: #e6e6f0; font-size: 13px; }}
QLabel#MaintMotto {{ color: {CYAN}; font-size: 14px; font-weight: 800; letter-spacing: 1px; }}
QPushButton#MaintLoreNav {{ background: transparent; color: {PURPLE}; border: none; font-size: 40px;
                            font-weight: 800; padding: 0 6px; }}
QPushButton#MaintLoreNav:hover {{ color: {CYAN}; }}
QFrame#MaintFooter {{ background: rgba(6, 5, 20, 230); border-top: 1px solid #2a2160; }}
QLabel#MaintFooterLeft {{ color: #c77dff; font-size: 12px; font-weight: 700; letter-spacing: 1px; }}
QLabel#MaintFooterMid {{ color: #c77dff; font-size: 12px; letter-spacing: 6px; }}
QScrollArea#MaintScroll, QScrollArea#MaintScroll > QWidget, QWidget#MaintBody {{ background: transparent; }}
QPlainTextEdit#MaintLog {{ font-family: 'Segoe UI', 'Inter', sans-serif; font-size: 12px; }}
QLabel#MaintFooterRight {{ color: {CYAN}; font-size: 12px; font-weight: 700; letter-spacing: 1px; }}
/* Reference layer: fonts and neon outlines.  The soft glow around each box is painted by the
   window itself (see MaintenanceWindow.paintEvent); QSS draws the crisp 2px gradient line. */
QWidget {{ font-family: 'Segoe UI', 'Inter', 'Helvetica Neue', Arial, sans-serif; }}
QLabel#MaintBrand {{ font-family: 'Segoe UI Black', 'Segoe UI', sans-serif; font-size: 26px; font-weight: 900;
                     font-style: italic; letter-spacing: 1px; color: {NEON_PURPLE}; }}
QLabel#MaintByline {{ font-size: 13px; font-weight: 700; color: #ffffff; }}
QLabel#MaintTitle {{ font-family: 'Segoe UI', sans-serif; font-size: 20px; font-weight: 800; letter-spacing: 0px;
                     color: {NEON_PURPLE}; }}
QLabel#MaintSubtle {{ color: #e6e6f0; font-size: 14px; }}
QLabel#MaintHero {{ font-family: 'Segoe UI', sans-serif; font-size: 40px; font-weight: 800; color: #ffffff; }}
QLabel#MaintHeroSub {{ font-size: 21px; font-weight: 700; font-style: italic; color: {CYAN}; }}
QLabel#MaintCardTitle {{ color: {NEON_PURPLE}; font-size: 17px; font-weight: 600; }}
QLabel#MaintCurrent {{ color: #ffffff; font-size: 18px; font-weight: 600; }}
QLabel#MaintPercent {{ color: {CYAN}; font-size: 48px; font-weight: 800; }}
QLabel#MaintCountName {{ color: #e6e6f0; font-size: 16px; }}
QLabel#MaintCountValue {{ font-size: 16px; font-weight: 700; }}
QLabel#MaintSection {{ color: {CYAN}; font-size: 18px; font-weight: 700; }}
QPlainTextEdit#MaintLog {{ font-family: 'Segoe UI', 'Inter', sans-serif; font-size: 14px; color: #e6e6f0;
                           background: transparent; border: none; border-top: 1px solid rgba(0, 200, 255, 70); }}
QLabel#MaintLoreTag {{ color: {NEON_PURPLE}; font-size: 19px; font-weight: 800; }}
QLabel#MaintLoreTitle {{ color: #ffffff; font-size: 24px; font-weight: 800; }}
QLabel#MaintLoreBody {{ color: #f0f0f8; font-size: 15px; }}
QLabel#MaintMotto {{ color: {CYAN}; font-size: 18px; font-weight: 800; letter-spacing: 1px; }}
QFrame#MaintHeader, QFrame#MaintFooter {{ background: rgba(4, 5, 16, 200); border: 2px solid qlineargradient(
    x1:0, y1:0, x2:1, y2:0, stop:0 {NEON_PURPLE}, stop:0.5 #5b4dff, stop:1 {CYAN}); border-radius: 16px; }}
QFrame#MaintPanel {{ background-color: rgba(6, 7, 22, 205); border-radius: 16px; border: 2px solid qlineargradient(
    x1:0, y1:0, x2:1, y2:1, stop:0 {NEON_PURPLE}, stop:1 #3d7bff); }}
QFrame#MaintGlowPanel {{ background-color: rgba(6, 7, 22, 205); border-radius: 16px; border: 2px solid qlineargradient(
    x1:0, y1:0, x2:1, y2:1, stop:0 #3d7bff, stop:1 {CYAN}); }}
QFrame#MaintLore {{ background-color: rgba(6, 7, 22, 215); border-radius: 18px; border: 3px solid qlineargradient(
    x1:0, y1:0, x2:1, y2:0, stop:0 {NEON_PURPLE}, stop:0.5 #6a5cff, stop:1 {CYAN}); }}
QFrame#MaintLoreInner {{ background: transparent; border: 1px solid rgba(197, 134, 240, 90); border-radius: 12px; }}
QFrame#MaintDivider {{ background: rgba(197, 134, 240, 160); max-width: 2px; min-width: 2px; }}
QPushButton#MaintLoreNav {{ font-size: 46px; font-weight: 900; color: {NEON_PURPLE}; }}
QLabel#MaintFooterLeft {{ font-family: 'Bahnschrift SemiCondensed', 'Bahnschrift', 'Arial Narrow', sans-serif;
                          font-size: 19px; font-weight: 400; letter-spacing: 0px; color: #c77dff; }}
QLabel#MaintFooterMid {{ font-family: 'Bahnschrift', 'Segoe UI', sans-serif; font-size: 16px; letter-spacing: 9px;
                         color: #c77dff; }}
QLabel#MaintFooterRight {{ font-family: 'Bahnschrift SemiCondensed', 'Bahnschrift', 'Arial Narrow', sans-serif;
                           font-size: 19px; font-weight: 400; letter-spacing: 0px; color: {CYAN}; }}
QPushButton#MaintWinBtn {{ color: {NEON_PURPLE}; font-size: 26px; font-weight: 300; padding: 0 14px; }}
QFrame#MaintFooterLine {{ border: none; border-radius: 1px; background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
    stop:0 rgba(177, 76, 255, 0), stop:1 {NEON_PURPLE}); }}
QFrame#MaintFooterLineR {{ border: none; border-radius: 1px; background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
    stop:0 {NEON_PURPLE}, stop:1 rgba(177, 76, 255, 0)); }}
QLabel#MaintBrand {{ font-family: 'Segoe UI Black', 'Arial Black', 'Segoe UI', sans-serif; font-size: 30px;
                     font-weight: 900; font-style: italic; letter-spacing: 1px; color: {NEON_PURPLE}; }}
QLabel#MaintByline {{ font-size: 14px; font-weight: 700; color: #ffffff; }}
QFrame#MaintHeader, QFrame#MaintFooter {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
    stop:0 rgba(14, 4, 30, 235), stop:0.5 rgba(3, 3, 12, 240), stop:1 rgba(2, 10, 28, 235)); }}
QFrame#MaintWarning {{ border-radius: 10px; }}
QLabel#MaintWarningText {{ font-size: 13px; font-weight: 600; }}
/* Pixel layer: sizes measured on the 1361x771 reference; MaintenanceWindow scales every px value
   in this sheet by (window size / reference size), so proportions stay identical at any size. */
QLabel#MaintBrand {{ font-size: 33px; }}
QLabel#MaintByline {{ font-size: 15px; }}
QLabel#MaintTitle {{ font-size: 21px; font-weight: 700; }}
QLabel#MaintSubtle {{ font-size: 16px; }}
QLabel#MaintHero {{ font-size: 43px; font-weight: 800; }}
QLabel#MaintHeroSub {{ font-size: 24px; }}
QLabel#MaintCardTitle {{ font-size: 18px; font-weight: 600; }}
QLabel#MaintCurrent {{ font-size: 18px; font-weight: 500; }}
QLabel#MaintPercent {{ font-size: 46px; font-weight: 700; }}
QLabel#MaintCountName {{ font-size: 16px; }}
QLabel#MaintCountValue {{ font-size: 16px; font-weight: 700; color: #ffffff; }}
QLabel#MaintCountValue[kind="current"] {{ color: {CYAN}; font-weight: 600; }}
QLabel#MaintSection {{ font-size: 18px; font-weight: 600; }}
QPlainTextEdit#MaintLog {{ font-size: 13px; border-top: 1px solid rgba(0, 200, 255, 60); padding-top: 6px; }}
QLabel#MaintLoreTag {{ font-size: 18px; font-weight: 700; }}
QLabel#MaintLoreTitle {{ font-size: 21px; font-weight: 800; }}
QLabel#MaintLoreBody {{ font-size: 15px; }}
QLabel#MaintMotto {{ font-size: 17px; font-weight: 800; }}
QLabel#MaintFooterLeft, QLabel#MaintFooterRight {{ font-size: 18px; }}
QLabel#MaintFooterMid {{ font-size: 15px; letter-spacing: 7px; }}
QPushButton#MaintWinBtn {{ font-size: 30px; padding: 0px 10px; }}
QPushButton#MaintLoreNav {{ font-size: 44px; }}
QProgressBar#MaintOverall {{ min-height: 24px; max-height: 24px; border-radius: 12px; background: #0b0d22;
                             border: 2px solid #2a3070; }}
QProgressBar#MaintOverall::chunk {{ border-radius: 10px; }}
QLabel#MaintMiniText {{ color: #8f93b8; font-size: 12px; }}
QLabel#MaintHeading {{ font-size: 19px; font-weight: 700; color: #ffffff; }}
QTreeWidget#MaintSteps QHeaderView::section {{ font-size: 11px; padding: 2px 6px; }}
QCheckBox {{ font-size: 12px; }}
QPushButton#MaintPrimary {{ font-size: 13px; padding: 6px 18px; border-radius: 8px; }}
QPushButton#MaintSecondary {{ font-size: 12px; padding: 4px 12px; border-radius: 8px; }}
QPushButton#MaintMini {{ background: transparent; color: #8f93b8; border: 1px solid rgba(120, 120, 200, 70);
                         border-radius: 8px; padding: 2px 10px; font-size: 12px; }}
QPushButton#MaintMini:hover, QPushButton#MaintMini:checked {{ color: {CYAN}; border-color: {CYAN}; }}
QLabel#MaintWarningText {{ font-size: 11px; font-weight: 600; color: #ffd27a; }}
QFrame#MaintWarning {{ background: rgba(60, 12, 24, 170); border: 1px solid rgba(255, 92, 122, 170); border-radius: 10px; }}
QFrame#MaintWarning[state="ready"] {{ background: rgba(30, 20, 60, 150); border-color: rgba(122, 92, 255, 170); }}
QFrame#MaintWarning[state="ready"] QLabel#MaintWarningText {{ color: #e6e6f0; }}
QFrame#MaintWarning[state="done"] {{ background: rgba(8, 40, 34, 170); border-color: #3ee8b5; }}
QFrame#MaintWarning[state="done"] QLabel#MaintWarningText {{ color: #c8fff0; }}
QLabel#MaintWarningIcon {{ font-size: 20px; }}
QPlainTextEdit#MaintLog QScrollBar:vertical {{ background: rgba(40, 50, 120, 90); width: 8px; border-radius: 4px; }}
QPlainTextEdit#MaintLog QScrollBar::handle:vertical {{ background: #4a55c8; border-radius: 4px; min-height: 30px; }}
QTreeWidget#MaintSteps {{ font-family: 'Segoe UI', 'Inter', sans-serif; font-size: 12px; color: #e6e6f0;
                          background: rgba(3, 4, 14, 150); border: 1px solid rgba(91, 77, 255, 90); }}
/* Vivid layer: colours and sizes from the second (1366x766) GhostyWare reference render. */
QLabel#MaintBrand {{ font-size: 35px; color: #DB11FE; }}
QLabel#MaintByline {{ font-size: 15px; }}
QLabel#MaintTitle {{ font-size: 21px; font-weight: 700; color: #DB11FE; }}
QLabel#MaintSubtle {{ font-size: 18px; color: #f2f2fa; }}
QLabel#MaintHero {{ font-size: 47px; font-weight: 800; }}
QLabel#MaintHeroSub {{ font-size: 24px; color: {AQUA}; }}
QLabel#MaintCardTitle {{ font-size: 18px; font-weight: 600; color: #E439FD; }}
QLabel#MaintCurrent {{ font-size: 19px; font-weight: 600; }}
QLabel#MaintPercent {{ font-size: 50px; font-weight: 700; color: {AQUA}; }}
QLabel#MaintCountName {{ font-size: 17px; color: #eef0fa; }}
QLabel#MaintCountValue {{ font-size: 18px; font-weight: 700; }}
QLabel#MaintCountValue[kind="current"] {{ color: {AQUA}; font-size: 17px; }}
QLabel#MaintSection {{ font-size: 19px; font-weight: 600; color: {AQUA}; }}
QPlainTextEdit#MaintLog {{ font-size: 14px; color: #eef0fa; border-top: 2px solid rgba(0, 238, 255, 110); padding-top: 8px; }}
QProgressBar#MaintOverall {{ min-height: 20px; max-height: 20px; border-radius: 12px; background: #0a0d2a;
                             border: 2px solid #2b3a8f; }}
QProgressBar#MaintOverall::chunk {{ border-radius: 11px; background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                                    stop:0 #D400FF, stop:0.55 #8a4dff, stop:1 {AQUA}); }}
QLabel#MaintLoreTag {{ font-size: 19px; font-weight: 700; color: #DB11FE; }}
QLabel#MaintLoreTitle {{ font-size: 23px; font-weight: 800; }}
QLabel#MaintLoreBody {{ font-size: 15px; color: #f4f4fa; }}
QLabel#MaintMotto {{ font-size: 19px; font-weight: 800; color: {AQUA}; }}
QPushButton#MaintLoreNav {{ font-size: 52px; color: #E439FD; }}
QPushButton#MaintLoreNav:hover {{ color: {AQUA}; }}
QPushButton#MaintWinBtn {{ font-size: 32px; color: #E439FD; }}
QPushButton#MaintWinBtn:hover {{ color: {AQUA}; }}
QLabel#MaintFooterLeft {{ font-size: 19px; color: #C21BEA; }}
QLabel#MaintFooterMid {{ font-size: 16px; letter-spacing: 6px; color: #B20DD5; font-weight: 600; }}
QLabel#MaintFooterRight {{ font-size: 19px; color: #00E0E4; }}
QFrame#MaintFooterLine {{ min-height: 3px; max-height: 3px; background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
    stop:0 rgba(214, 28, 255, 0), stop:1 #D61CFF); }}
QFrame#MaintFooterLineR {{ min-height: 3px; max-height: 3px; background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
    stop:0 #D61CFF, stop:1 rgba(214, 28, 255, 0)); }}
QFrame#MaintHeader, QFrame#MaintFooter {{ border: 2px solid qlineargradient(x1:0, y1:0, x2:1, y2:0,
    stop:0 #D61CFF, stop:0.5 #7a4dff, stop:1 {AQUA}); border-radius: 16px; background: qlineargradient(
    x1:0, y1:0, x2:1, y2:0, stop:0 rgba(44, 0, 82, 235), stop:0.3 rgba(2, 1, 12, 242), stop:0.7 rgba(1, 2, 14, 242),
    stop:1 rgba(0, 14, 42, 235)); }}
QFrame#MaintPanel {{ background-color: rgba(3, 2, 18, 228); border: 3px solid qlineargradient(
    x1:0, y1:0, x2:1, y2:1, stop:0 #D61CFF, stop:0.6 #6a4dff, stop:1 #2f7bff); }}
QFrame#MaintGlowPanel {{ background-color: rgba(0, 6, 22, 225); border: 3px solid qlineargradient(
    x1:0, y1:0, x2:1, y2:1, stop:0 #2f8cff, stop:1 {AQUA}); }}
QFrame#MaintLore {{ background-color: rgba(1, 3, 16, 205); border: 3px solid qlineargradient(
    x1:0, y1:0, x2:1, y2:0, stop:0 #D61CFF, stop:0.5 #7a5cff, stop:1 {AQUA}); }}
QFrame#MaintDivider {{ background: rgba(214, 28, 255, 170); }}
QPlainTextEdit#MaintLog QScrollBar:vertical {{ background: rgba(60, 70, 190, 110); width: 10px; border-radius: 5px; }}
QPlainTextEdit#MaintLog QScrollBar::handle:vertical {{ background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
    stop:0 #8a5cff, stop:1 #4a6bff); border-radius: 5px; min-height: 40px; }}
"""


# Line icons drawn as SVG so they stay crisp at any size (local to this window).
_ICON_PATHS = {
    "gear": '<circle cx="12" cy="12" r="3.2"/><path d="M12 2.5v3M12 18.5v3M2.5 12h3M18.5 12h3M5.3 5.3l2.1 2.1'
            'M16.6 16.6l2.1 2.1M5.3 18.7l2.1-2.1M16.6 7.4l2.1-2.1"/><circle cx="12" cy="12" r="6.5"/>',
    "book": '<path d="M2.5 5.5c3-1.2 6.5-1.2 9.5.8v13c-3-2-6.5-2-9.5-.8z"/><path d="M21.5 5.5c-3-1.2-6.5-1.2-9.5.8v13'
            'c3-2 6.5-2 9.5-.8z"/><path d="M5 9h4M5 12h4M5 15h4M15 9h4M15 12h4M15 15h4"/>',
    "log": '<path d="M6 2.5h8l4 4v15H6z"/><path d="M14 2.5v4h4M9 11h6M9 14h6M9 17h4"/>',
    "shield": '<path d="M12 2.5 4 5.5v6c0 5 8 10 8 10s8-5 8-10v-6z"/><path d="M12 6.5v11"/>',
    "infinity": '<path d="M7 8.5c-2 0-3.5 1.5-3.5 3.5s1.5 3.5 3.5 3.5c3.5 0 6.5-7 10-7 2 0 3.5 1.5 3.5 3.5s-1.5 3.5'
                '-3.5 3.5c-3.5 0-6.5-7-10-7z"/>',
    "check": '<circle cx="12" cy="12" r="9" fill="currentColor"/><path d="m7.5 12.5 3 3 6-6.5" stroke="#0b0b10"/>',
    "ring": '<circle cx="12" cy="12" r="8.5"/>',
    "logo": '<path d="M5 20V10a7 7 0 0 1 14 0v10l-3-2-4 3-4-3z"/><path d="M9 10v2m6-2v2"/>',
}


ARTWORK_DIR = "images/maintenance"  # icons cut from the GhostyWare reference render


def _icon_pixmap(name, color, size, stroke=1.8):
    """The reference artwork for ``name`` if it ships with the app, else a drawn line icon."""
    artwork = QPixmap(get_resource_path(f"{ARTWORK_DIR}/{name}.png"))
    if not artwork.isNull():
        scaled = artwork.scaledToHeight(size * 2, Qt.TransformationMode.SmoothTransformation)
        scaled.setDevicePixelRatio(2)
        return scaled
    if name == "ring":
        stroke = max(stroke, 2.6)  # the reference's pending ring is a bold outline
    drawing = _ICON_PATHS[name].replace("currentColor", color)
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="none" '
           f'stroke="{color}" stroke-width="{stroke}" stroke-linecap="round" stroke-linejoin="round">{drawing}</svg>')
    pixmap = QPixmap(size * 2, size * 2)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(QByteArray(svg.encode("utf-8"))).render(painter)
    painter.end()
    pixmap.setDevicePixelRatio(2)
    return pixmap


def _icon_label(name, color, size, object_name=None):
    label = QLabel()
    if object_name:
        label.setObjectName(object_name)
    pixmap = _icon_pixmap(name, color, size)
    label.setPixmap(pixmap)
    label.setFixedSize(pixmap.deviceIndependentSize().toSize())
    return label


class Spinner(QWidget):
    """Small arc spinner painted with QPainter; it only turns while an operation is running."""

    def __init__(self, size=22, color=AQUA, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self.color = QColor(color)
        self.angle = 0
        self.timer = QTimer(self)
        self.timer.setInterval(16)
        self.timer.timeout.connect(self._tick)

    def is_spinning(self):
        return self.timer.isActive()

    def start(self):
        self.timer.start()
        self.update()

    def stop(self):
        self.timer.stop()
        self.angle = 0
        self.update()

    def _tick(self):
        self.angle = (self.angle + 6) % 360
        self.update()

    def paintEvent(self, event):  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(3, 3, self.width() - 6, self.height() - 6)
        track = QColor(self.color)
        track.setAlpha(45)
        thickness = max(2.6, self.width() * 0.11)
        painter.setPen(QPen(track, thickness))
        painter.drawEllipse(rect)
        if self.timer.isActive():
            painter.setPen(QPen(self.color, thickness, cap=Qt.PenCapStyle.RoundCap))
            painter.drawArc(rect, -self.angle * 16, 270 * 16)
        painter.end()


def paint_neon_waves(width, height, first=None, second=None, background=None):
    """Render the premium backdrop to a pixmap: deep black/navy space lit by sharp diagonal
    purple and cyan beams, concentrated lens flares with soft bloom, and faint horizontal streaks.

    Light is added with additive blending so overlaps read as glossy highlights.  Everything is
    drawn once per window size and cached, and it sits behind the translucent panels, which keep
    text readable.
    """
    pixmap = QPixmap(max(1, width), max(1, height))
    pixmap.fill(QColor("#02030a"))
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    w, h = float(width), float(height)
    unit = min(w / 1366.0, h / 766.0)

    # Deep negative space: black in the middle, the faintest navy towards the edges.
    base = QLinearGradient(QPointF(0, 0), QPointF(w, h))
    if background is not None and (first is not None or second is not None):
        # Colour-theme version: a deep base built only from the theme's own colours, no navy.
        def deep(colour, amount):
            c, b = QColor(colour), QColor(background)
            return QColor(*(round(x * amount + y * (1 - amount)) for x, y in zip(c.getRgb()[:3], b.getRgb()[:3])))
        base.setColorAt(0.0, deep(first or "#D61CFF", 0.18))
        base.setColorAt(0.40, QColor(background).darker(115))
        base.setColorAt(1.0, deep(second or AQUA, 0.16))
    else:
        base.setColorAt(0.0, QColor("#12033a"))
        base.setColorAt(0.40, QColor("#010424"))
        base.setColorAt(1.0, QColor("#001640"))
    painter.fillRect(QRectF(0, 0, w, h), base)

    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
    painter.setPen(Qt.PenStyle.NoPen)

    def bloom(cx, cy, radius, colour, alpha):
        gradient = QRadialGradient(QPointF(cx, cy), radius)
        c = QColor(colour)
        c.setAlpha(alpha)
        gradient.setColorAt(0.0, c)
        c2 = QColor(colour)
        c2.setAlpha(alpha // 4)
        gradient.setColorAt(0.35, c2)
        gradient.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.setBrush(gradient)
        painter.drawEllipse(QPointF(cx, cy), radius, radius)

    # Every beam follows the same path: one shared angle, rising from lower left to upper right.
    angle = math.radians(-34)
    direction = QPointF(math.cos(angle), math.sin(angle))
    normal = QPointF(-direction.y(), direction.x())

    def beam(x0, y0, length, width_px, colour, alpha, inward):
        """A tapered light beam: widest and brightest at the screen edge, narrowing and fading
        to nothing as it travels in towards the centre."""
        step = direction * (length if inward > 0 else -length)
        start = QPointF(x0, y0)
        end = start + step
        for spread, strength in ((3.2, 0.18), (1.6, 0.4), (1.0, 1.0), (0.28, 1.0)):
            half = normal * (width_px * spread * unit / 2)
            path = QPainterPath(start + half)
            path.lineTo(end)
            path.lineTo(start - half)
            path.closeSubpath()
            gradient = QLinearGradient(start, end)
            c = QColor(255, 255, 255) if spread < 0.5 else QColor(colour)
            for stop, fade in ((0.0, 1.0), (0.35, 0.55), (1.0, 0.0)):
                c.setAlpha(int(min(255, alpha * strength * fade)))
                gradient.setColorAt(stop, QColor(c))
            painter.setBrush(gradient)
            painter.drawPath(path)

    def streak(cx, cy, length, colour, alpha, thickness=1.2):
        """Subtle horizontal light streak, brightest in the middle."""
        gradient = QLinearGradient(QPointF(cx - length / 2, cy), QPointF(cx + length / 2, cy))
        c = QColor(colour)
        for stop, fade in ((0.0, 0.0), (0.5, 1.0), (1.0, 0.0)):
            c.setAlpha(int(alpha * fade))
            gradient.setColorAt(stop, QColor(c))
        painter.setPen(QPen(gradient, thickness * unit))
        painter.drawLine(QPointF(cx - length / 2, cy), QPointF(cx + length / 2, cy))
        painter.setPen(Qt.PenStyle.NoPen)

    def flare(cx, cy, size, colour):
        """Concentrated lens flare: white-hot core, coloured bloom and a thin anamorphic streak."""
        bloom(cx, cy, size * 3.5, colour, 90)
        bloom(cx, cy, size, colour, 200)
        core = QRadialGradient(QPointF(cx, cy), size * 0.32)
        core.setColorAt(0.0, QColor(255, 255, 255, 235))
        core.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setBrush(core)
        painter.drawEllipse(QPointF(cx, cy), size * 0.32, size * 0.32)
        streak(cx, cy, size * 16, colour, 150, 2.2)
        streak(cx, cy, size * 7, QColor(255, 255, 255), 120, 1.0)

    purple, blue, cyan = QColor("#D61CFF"), QColor("#3d6bff"), QColor(AQUA)
    violet = QColor("#9b30ff")
    deep_violet, soft_violet = QColor("#7a2cff"), QColor("#8a4dff")
    blue_a, blue_b, blue_c = QColor("#1f6bff"), QColor("#0a6bff"), QColor("#2f8cff")
    if first is not None or second is not None:
        # Recoloured for the main window's colour themes; the maintenance window keeps the defaults.
        purple = QColor(first or "#D61CFF")
        cyan = QColor(second or AQUA)
        # In-between shades come only from the theme's two colours, never a fixed blue.
        violet = QColor(*(round(a * 0.75 + b * 0.25) for a, b in zip(purple.getRgb()[:3], cyan.getRgb()[:3])))
        blue = QColor(*(round(a * 0.75 + b * 0.25) for a, b in zip(cyan.getRgb()[:3], purple.getRgb()[:3])))
        deep_violet = soft_violet = violet
        blue_a = blue_b = blue_c = blue

    # Vivid bloom, as in the reference: hot magenta around the ghost, electric blue and aqua on
    # the right, magenta under the lore panel.  Strong but soft, so panel text stays readable.
    bloom(w * 0.15, h * 0.40, w * 0.26, purple, 120)      # behind the ghost
    bloom(w * 0.13, h * 0.42, w * 0.12, violet, 90)
    bloom(w * 0.15, h * 0.60, w * 0.22, deep_violet, 55)  # floor glow under the ghost
    bloom(w * 0.97, h * 0.10, w * 0.24, blue_a, 110)
    bloom(w * 0.99, h * 0.62, w * 0.24, blue_b, 130)
    bloom(w * 0.99, h * 0.40, w * 0.12, cyan, 60)
    bloom(w * 0.02, h * 0.95, w * 0.20, purple, 80)
    bloom(w * 0.93, h * 0.95, w * 0.20, cyan, 60)

    # Beams start at the left and right edges and fade out well before the centre (at most ~38% in).
    # Left edge: purple into violet; right edge: blue into cyan.  Widths vary for depth.
    for y, length, width_px, colour, alpha in ((0.30, 0.26, 7, purple, 170), (0.46, 0.20, 3, violet, 190),
                                               (0.60, 0.32, 12, violet, 130), (0.74, 0.18, 2, purple, 210),
                                               (0.88, 0.27, 5, soft_violet, 170), (1.00, 0.33, 9, purple, 140)):
        beam(0.0, h * y, w * length, width_px, colour, alpha, inward=1)
    for y, length, width_px, colour, alpha in ((0.06, 0.36, 12, cyan, 150), (0.20, 0.22, 3, cyan, 210),
                                               (0.34, 0.30, 7, blue_c, 180), (0.50, 0.16, 2, cyan, 220),
                                               (0.62, 0.30, 9, blue, 150), (0.80, 0.24, 4, cyan, 190)):
        beam(w, h * y, w * length, width_px, colour, alpha, inward=-1)

    # Subtle horizontal streaks.
    for cx, cy, length, colour, alpha in ((w * 0.30, h * 0.135, w * 0.40, violet, 40),
                                          (w * 0.74, h * 0.885, w * 0.45, cyan, 40),
                                          (w * 0.55, h * 0.64, w * 0.30, blue, 26)):
        streak(cx, cy, length, colour, alpha)

    # Concentrated flares at the edges where the beams begin, away from text.
    flare(w * 0.965, h * 0.11, 36 * unit, cyan)
    flare(w * 0.035, h * 0.86, 30 * unit, purple)

    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
    vignette = QRadialGradient(QPointF(w / 2, h / 2), max(w, h) * 0.78)
    vignette.setColorAt(0.62, QColor(0, 0, 0, 0))
    vignette.setColorAt(1.0, QColor(0, 0, 0, 120))
    painter.fillRect(QRectF(0, 0, w, h), vignette)
    painter.end()
    return pixmap


def draw_neon_frame(painter, rect, radius, start=NEON_PURPLE, end=AQUA, strength=1.0):
    """Soft neon glow around a rounded box: wide faint strokes narrowing to a bright edge."""
    gradient = QLinearGradient(rect.topLeft(), rect.topRight())
    for width_px, alpha in ((22, 18), (13, 36), (7, 75), (3, 170)):
        for stop, colour in ((0.0, start), (1.0, end)):
            c = QColor(colour)
            c.setAlpha(int(alpha * strength))
            gradient.setColorAt(stop, c)
        painter.setPen(QPen(gradient, width_px))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rect, radius, radius)


def _glow(widget, color, radius=28):
    """Soft neon glow behind a panel (purely decorative)."""
    effect = QGraphicsDropShadowEffect(widget)
    effect.setColor(QColor(color))
    effect.setBlurRadius(radius)
    effect.setOffset(0, 0)
    widget.setGraphicsEffect(effect)
    return effect


class LorePanel(QFrame):
    """Rotating GhostyWare lore with fade-out → pause → fade-in transitions.

    Runs entirely on its own QTimers/animations, so slow or failed maintenance
    never freezes it, and manual navigation never touches the maintenance worker.
    """

    FADE_MS, PAUSE_MS, READ_MS = 1000, 300, 10000

    def __init__(self, parent=None, reduced_motion=False):
        super().__init__(parent)
        self.setObjectName("MaintLore")
        self.index = 0
        self.reduced_motion = reduced_motion
        self._pending = None
        layout = self._layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 12, 10, 12)
        layout.setSpacing(14)
        self.prev_button = QPushButton("‹")
        self.next_button = QPushButton("›")
        for button, step in ((self.prev_button, -1), (self.next_button, 1)):
            button.setObjectName("MaintLoreNav")
            button.setFixedWidth(44)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setAccessibleName("Previous story" if step < 0 else "Next story")
            button.clicked.connect(lambda _=False, s=step: self.navigate(s))
        layout.addWidget(self.prev_button)
        left_divider = QFrame()
        left_divider.setObjectName("MaintDivider")
        layout.addWidget(left_divider)
        book = self.book = QLabel()
        book.setObjectName("MaintBook")
        book.setPixmap(_icon_pixmap("book", PURPLE, 64, stroke=1.4))
        book.setFixedWidth(120)
        book.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(book)
        divider = QFrame()
        divider.setObjectName("MaintDivider")
        layout.addWidget(divider)
        self.content = QWidget()
        content = QVBoxLayout(self.content)
        content.setContentsMargins(6, 0, 0, 0)
        content.setSpacing(4)
        self.tag = QLabel()
        self.tag.setObjectName("MaintLoreTag")
        self.title = QLabel()
        self.title.setObjectName("MaintLoreTitle")
        self.body = QLabel()
        self.body.setObjectName("MaintLoreBody")
        self.body.setWordWrap(True)
        self.body.setMinimumHeight(70)
        for widget in (self.tag, self.title, self.body):
            content.addWidget(widget)
        motto = QLabel("PRIVATE. SECURE. GHOSTWARE.")
        motto.setObjectName("MaintMotto")
        motto.setAlignment(Qt.AlignmentFlag.AlignCenter)
        content.addWidget(motto)
        layout.addWidget(self.content, 1)
        # The reference's glowing wisp, decoration only (hidden if the artwork is missing).
        self.wisp = QLabel()
        self.wisp.setObjectName("MaintLoreWisp")
        self.wisp.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.wisp)
        right_divider = QFrame()
        right_divider.setObjectName("MaintDivider")
        layout.addWidget(right_divider)
        layout.addWidget(self.next_button)
        # Title and body share one opacity effect so they transition together.
        self.effect = QGraphicsOpacityEffect(self.content)
        self.effect.setOpacity(1.0)
        self.content.setGraphicsEffect(self.effect)
        self.animation = QPropertyAnimation(self.effect, b"opacity", self)
        self.animation.setEasingCurve(QEasingCurve.Type.InOutQuad)
        self.animation.finished.connect(self._animation_finished)
        self.rotate_timer = QTimer(self)
        self.rotate_timer.setSingleShot(True)
        self.rotate_timer.timeout.connect(lambda: self.navigate(1, automatic=True))
        self.pause_timer = QTimer(self)
        self.pause_timer.setSingleShot(True)
        self.pause_timer.timeout.connect(self._fade_in)
        self._show(0)

    def set_scale(self, scale):
        """Resize the lore panel's fixed parts to the window's reference scale."""
        def px(value):
            return max(1, int(round(value * scale)))
        self._layout.setContentsMargins(px(12), px(10), px(12), px(4))
        self.content.layout().setSpacing(px(2))
        self._layout.setSpacing(px(16))
        for button in (self.prev_button, self.next_button):
            button.setFixedWidth(px(52))
        self.book.setPixmap(_icon_pixmap("book", PURPLE, px(90), stroke=1.4))
        self.book.setFixedWidth(px(138))
        wisp = QPixmap(get_resource_path(f"{ARTWORK_DIR}/wisp.png"))
        self.wisp.setVisible(not wisp.isNull())
        if not wisp.isNull():
            wisp = wisp.scaledToHeight(px(132) * 2, Qt.TransformationMode.SmoothTransformation)
            wisp.setDevicePixelRatio(2)
            self.wisp.setPixmap(wisp)
            self.wisp.setFixedWidth(px(200))
        self.body.setMinimumHeight(0)

    def _show(self, index):
        self.index = index % len(LORE)
        tag, title, body = LORE[self.index]
        self.tag.setText(tag.split("—", 1)[-1].strip())
        self.title.setText(title)
        # Paragraphs with a small gap, as in the reference (plain newlines leave a whole blank line).
        paragraphs = "".join(f"<p style='margin:0 0 4px 0'>{part}</p>" for part in body.split("\n\n"))
        self.body.setText(paragraphs)

    def start(self):
        self.rotate_timer.start(self.READ_MS)

    def stop(self):
        for timer in (self.rotate_timer, self.pause_timer):
            timer.stop()
        self.animation.stop()
        self.effect.setOpacity(1.0)

    def set_reduced_motion(self, reduced):
        self.reduced_motion = bool(reduced)

    def navigate(self, step, automatic=False):
        target = (self.index + step) % len(LORE)
        self.rotate_timer.stop()
        if self.reduced_motion:
            self._show(target)
            self.rotate_timer.start(self.READ_MS)
            return
        self.pause_timer.stop()
        self.animation.stop()
        self._pending = target
        self._phase = "out"
        self.animation.setDuration(self.FADE_MS if automatic else self.FADE_MS // 3)
        self.animation.setStartValue(self.effect.opacity())
        self.animation.setEndValue(0.0)
        self.animation.start()

    def _animation_finished(self):
        if getattr(self, "_phase", "") == "out":
            self._show(self._pending)
            self._phase = "pause"
            self.pause_timer.start(self.PAUSE_MS)
        elif getattr(self, "_phase", "") == "in":
            self._phase = ""
            self.rotate_timer.start(self.READ_MS)

    def _fade_in(self):
        self._phase = "in"
        self.animation.setDuration(self.FADE_MS)
        self.animation.setStartValue(0.0)
        self.animation.setEndValue(1.0)
        self.animation.start()


class MaintenanceWindow(QDialog):
    start_requested = pyqtSignal(dict)

    def __init__(self, main_window, plan, reduced_motion=False):
        super().__init__(main_window)
        self.main_window = main_window
        self.plan = plan
        self.worker = None
        self.running = False
        self.summary = None
        self.step_items = {}
        self.completed = 0
        self.total = 0
        self.current_category = "check"
        self.setObjectName("MaintenanceWindow")
        self.setWindowTitle("Ghosty Tools — Full System Maintenance")
        self.setStyleSheet(STYLE)
        self.resize(1280, 820)
        self.setMinimumSize(900, 620)
        # Custom header controls replace the native title bar; the window opens full screen
        # so nothing else competes for attention while repairs run.
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setWindowState(Qt.WindowState.WindowFullScreen)
        self._awake_requested = False
        self._drag_offset = None
        self._current_block = None
        self._icons = []          # (label, name, colour, reference size) re-rendered when the scale changes
        self._scale = None
        outer = self._outer = QVBoxLayout(self)
        outer.setContentsMargins(5, 5, 5, 5)
        outer.setSpacing(4)
        outer.addWidget(self._header())
        scroll = self.scroll = QScrollArea()
        scroll.setObjectName("MaintScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName("MaintBody")
        self.body_layout = QVBoxLayout(body)
        self.body_layout.setContentsMargins(14, 10, 14, 8)
        self.body_layout.setSpacing(26)
        content_row = self._content_row = QHBoxLayout()
        content_row.setSpacing(16)
        content_row.addWidget(self._mascot(), 0, Qt.AlignmentFlag.AlignTop)
        right = self._right_column = QVBoxLayout()
        right.setSpacing(4)
        self.hero_title = QLabel()
        self.hero_title.setObjectName("MaintHero")
        self.hero_title.setTextFormat(Qt.TextFormat.RichText)
        self.hero_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hero_title.setWordWrap(True)
        self.hero_sub = QLabel()
        self.hero_sub.setObjectName("MaintHeroSub")
        self.hero_sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hero_sub.setWordWrap(True)
        right.addWidget(self.hero_title)
        right.addWidget(self.hero_sub)
        for hero in (self.hero_title, self.hero_sub):
            hero.setContentsMargins(0, 0, 40, 0)  # the reference centres the heading slightly left
        cards = self._cards_row = QHBoxLayout()
        cards.setSpacing(10)
        self.stack = QStackedWidget()
        self.stack.setObjectName("MaintStack")
        self.stack.addWidget(self._plan_page())
        self.stack.addWidget(self._progress_page())
        self.stack.addWidget(self._completion_page())
        for flexible in (self.stack,):
            flexible.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        cards.addWidget(self.stack, 515)        # reference card widths: 515 px and 417 px
        cards.addWidget(self._log_panel(), 417)
        self._cards_gap = QSpacerItem(0, 4, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        right.addSpacerItem(self._cards_gap)
        right.addLayout(cards)
        right.addStretch(1)
        content_row.addLayout(right, 1)
        self.body_layout.addLayout(content_row, 1)
        self.lore = LorePanel(self, reduced_motion)
        self.body_layout.addWidget(self.lore)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)
        outer.addWidget(self._footer())
        # The glow is painted by the window, so repaint it whenever a box moves or resizes.
        self.scroll.verticalScrollBar().valueChanged.connect(self.update)
        self.stack.currentChanged.connect(lambda _index: self.update())
        for watched in (self.stack, self._log_frame, self.lore):
            watched.installEventFilter(self)
        self._set_hero("Meet the <span style='color:%s'>Ghosty Wizard</span>" % WIZARD_MAGENTA,
                       "Choose what the wizard should look after today.")
        self.wizard_timer = QTimer(self)
        self.wizard_timer.timeout.connect(self._rotate_wizard_line)
        self._wizard_cycle = itertools.cycle([""])
        self.lore.start()
        self._apply_scale()

    # ── reference scaling ────────────────────────────────────────────────
    REFERENCE_SIZE = (1366, 766)

    def _icon(self, name, color, size, object_name=None):
        label = _icon_label(name, color, size, object_name)
        self._icons.append((label, name, color, size))
        return label

    def _apply_scale(self):
        """Lay the window out in the reference's proportions for the current window size."""
        ref_w, ref_h = self.REFERENCE_SIZE
        scale = max(0.66, min(3.0, min(self.width() / ref_w, self.height() / ref_h)))
        if self._scale is not None and abs(scale - self._scale) < 0.01:
            return
        self._scale = scale

        def px(value):
            return max(1, int(round(value * scale)))

        self.setStyleSheet(re.sub(r"(-?\d+(?:\.\d+)?)px", lambda m: f"{px(float(m.group(1)))}px", STYLE))
        self._outer.setContentsMargins(px(5), px(5), px(5), px(6))
        self._outer.setSpacing(px(4))
        self._header_frame.setFixedHeight(px(77))
        self._header_layout.setContentsMargins(px(36), px(6), px(30), px(6))
        self._header_layout.setSpacing(px(16))
        self._footer_frame.setFixedHeight(px(72))
        self._footer_layout.setContentsMargins(px(26), px(6), px(22), px(6))
        self.body_layout.setContentsMargins(px(20), px(8), px(16), px(18))
        self.body_layout.setSpacing(px(15))
        self.warning_banner.setMinimumWidth(px(250))
        self.warning_banner.setMaximumWidth(px(380))
        self.lore.body.setMaximumWidth(px(770))
        self._content_row.setSpacing(px(16))
        self._cards_gap.changeSize(0, px(4))
        self._cards_row.setSpacing(px(10))
        self.mascot.setFixedSize(px(362), px(352))
        for frame in (self.stack, self._log_frame):
            frame.setFixedHeight(px(264))
        self.lore.setFixedHeight(px(188))
        self._progress_layout.setContentsMargins(px(24), px(12), px(22), px(8))
        self._progress_layout.setSpacing(px(4))
        self._count_grid.setVerticalSpacing(px(18))
        self._grid_gap.changeSize(0, px(14))
        self._count_grid.setHorizontalSpacing(px(20))
        self._log_layout.setContentsMargins(px(18), px(12), px(16), px(14))
        self.lore.set_scale(scale)
        for label, name, color, size in self._icons:
            pixmap = _icon_pixmap(name, color, px(size))
            label.setPixmap(pixmap)
            label.setFixedSize(pixmap.deviceIndependentSize().toSize())
        self.spinner.setFixedSize(px(32), px(32))
        self.log.setTabStopDistance(px(16))
        self._scale_mascot()
        full = self.count_values["current"].property("full_text")
        if full:
            self._set_current_value(full)
        self.update()

    # ── layout ───────────────────────────────────────────────────────────
    def _header(self):
        header = QFrame()
        header.setObjectName("MaintHeader")
        layout = self._header_layout = QHBoxLayout(header)
        layout.setContentsMargins(22, 10, 16, 10)
        layout.setSpacing(16)
        # Brand mark: the app's ghost line icon.  The mascot artwork itself is shown only once.
        layout.addWidget(self._icon("logo", PURPLE, 54, "MaintHeaderLogo"))
        brand = QVBoxLayout()
        brand.setSpacing(0)
        name = QLabel(f"GHOSTY <span style='color:{AQUA}'>TOOLS</span>")
        name.setObjectName("MaintBrand")
        name.setTextFormat(Qt.TextFormat.RichText)
        by = QLabel("by Ghostshadow")
        by.setObjectName("MaintByline")
        by.setAlignment(Qt.AlignmentFlag.AlignRight)
        brand.addWidget(name)
        brand.addWidget(by)
        layout.addLayout(brand)
        divider = QFrame()
        divider.setObjectName("MaintDivider")
        divider.setFixedHeight(40)
        layout.addWidget(divider)
        layout.addWidget(self._icon("gear", PURPLE, 52, "MaintGear"))
        title = QVBoxLayout()
        title.setSpacing(0)
        section = QLabel("FULL SYSTEM MAINTENANCE")
        section.setObjectName("MaintTitle")
        self.header_status = QLabel("Ready when you are")
        self.header_status.setObjectName("MaintSubtle")
        title.addWidget(section)
        title.addWidget(self.header_status)
        layout.addLayout(title)
        layout.addStretch(1)
        # The do-not-interrupt notice lives in the header's free space, so the reference layout
        # below is untouched while it stays visible the whole time.
        layout.addWidget(self._warning_banner(), 3)
        self.minimise_button = QPushButton("—")
        self.minimise_button.setToolTip("Minimise (maintenance keeps running)")
        self.minimise_button.clicked.connect(self.showMinimized)
        self.fullscreen_button = QPushButton("☐")
        self.fullscreen_button.setToolTip("Maximise / restore")
        self.fullscreen_button.clicked.connect(self.toggle_full_screen)
        self.close_button = QPushButton("✕")
        self.close_button.setToolTip("Close (if maintenance is running it keeps going in the background)")
        self.close_button.clicked.connect(self.close)
        for button in (self.minimise_button, self.fullscreen_button, self.close_button):
            button.setObjectName("MaintWinBtn")
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            layout.addWidget(button)
        header.installEventFilter(self)
        self._header_frame = header
        return header

    def eventFilter(self, obj, event):  # noqa: N802 - Qt API
        """Drag the frameless window by its header; repaint glows when boxes move."""
        if obj in (getattr(self, "stack", None), getattr(self, "_log_frame", None), getattr(self, "lore", None)):
            if event.type() in (event.Type.Move, event.Type.Resize, event.Type.Show, event.Type.Hide):
                self.update()
            return False
        if obj is getattr(self, "_header_frame", None) and not (self.isFullScreen() or self.isMaximized()):
            kind = event.type()
            if kind == event.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                return True
            if kind == event.Type.MouseMove and self._drag_offset is not None:
                self.move(event.globalPosition().toPoint() - self._drag_offset)
                return True
            if kind == event.Type.MouseButtonRelease:
                self._drag_offset = None
        elif obj is getattr(self, "_header_frame", None) and event.type() == event.Type.MouseButtonDblClick:
            self.toggle_full_screen()
            return True
        return super().eventFilter(obj, event)

    def _warning_banner(self):
        """Do-not-interrupt notice; its wording follows the maintenance state."""
        self.warning_banner = QFrame()
        self.warning_banner.setObjectName("MaintWarning")
        self.warning_banner.setMaximumWidth(760)
        layout = QHBoxLayout(self.warning_banner)
        layout.setContentsMargins(10, 4, 10, 4)
        layout.setSpacing(8)
        self.warning_icon = QLabel("⚠")
        self.warning_icon.setObjectName("MaintWarningIcon")
        layout.addWidget(self.warning_icon)
        self.warning_label = QLabel()
        self.warning_label.setObjectName("MaintWarningText")
        self.warning_label.setWordWrap(True)
        layout.addWidget(self.warning_label, 1)
        self._set_warning("ready")
        return self.warning_banner

    def _set_warning(self, state, restart=False):
        text = {"ready": WARNING_BEFORE, "running": WARNING_RUNNING,
                "done": WARNING_DONE_RESTART if restart else WARNING_DONE}[state]
        self.warning_label.setText(text)
        self.warning_banner.setToolTip(text + (" " + WARNING_RUNNING_WHY if state == "running" else ""))
        self.warning_icon.setText("✓" if state == "done" else "⚠")
        self.warning_banner.setProperty("state", state)
        self.warning_banner.style().unpolish(self.warning_banner)
        self.warning_banner.style().polish(self.warning_banner)

    # The ghost sits in the middle of a large transparent canvas; crop to it (plus room
    # for the glow) so scaling makes the ghost itself bigger rather than the empty margin.
    MASCOT_CROP = (380, 140, 730, 800)  # ghost area of the original ghostmascot.png

    def _mascot(self):
        self.mascot = QLabel()
        self.mascot.setObjectName("MaintMascot")
        self.mascot.setAccessibleName("Ghosty mascot")
        self.mascot.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.mascot.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._mascot_source = QPixmap(get_resource_path(MASCOT_PATH))
        if self._mascot_source.isNull():
            # Older installs without the new artwork: use the original mascot, cropped to the ghost.
            self._mascot_source = QPixmap(get_resource_path(FALLBACK_MASCOT_PATH))
            x, y, w, h = self.MASCOT_CROP
            if self._mascot_source.width() >= x + w and self._mascot_source.height() >= y + h:
                self._mascot_source = self._mascot_source.copy(x, y, w, h)
        if not self._mascot_source.isNull():
            self._scale_mascot()
        return self.mascot

    def _scale_mascot(self):
        """Fit the ghost into its reference-sized box, keeping its proportions."""
        if getattr(self, "_mascot_source", None) is None or self._mascot_source.isNull():
            return
        box = self.mascot.size()
        scaled = self._mascot_source.scaled(box.width(), box.height(), Qt.AspectRatioMode.KeepAspectRatio,
                                            Qt.TransformationMode.SmoothTransformation)
        self.mascot.setPixmap(scaled)

    def resizeEvent(self, event):  # noqa: N802 - Qt API
        super().resizeEvent(event)
        if getattr(self, "spinner", None) is not None:
            self._apply_scale()

    def _footer(self):
        footer = self._footer_frame = QFrame()
        footer.setObjectName("MaintFooter")
        layout = self._footer_layout = QHBoxLayout(footer)
        layout.setContentsMargins(28, 10, 28, 10)
        layout.addWidget(self._icon("shield", PURPLE, 38))
        layout.addSpacing(10)
        left = QLabel("GHOSTY TOOLS  |  SECURITY DIVISION")
        left.setObjectName("MaintFooterLeft")
        mid = QLabel("POWERED BY GHOSTYWARE")
        mid.setObjectName("MaintFooterMid")
        mid.setAlignment(Qt.AlignmentFlag.AlignCenter)
        right = QLabel("MORE THAN JUST TOOLS...")
        right.setObjectName("MaintFooterRight")
        right.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(left)
        layout.addSpacing(20)
        layout.addWidget(self._footer_line(reverse=False), 1)
        layout.addSpacing(20)
        layout.addWidget(mid)
        layout.addSpacing(20)
        layout.addWidget(self._footer_line(reverse=True), 1)
        layout.addSpacing(20)
        layout.addWidget(right)
        layout.addSpacing(10)
        layout.addWidget(self._icon("infinity", AQUA, 28))
        return footer

    @staticmethod
    def _footer_line(reverse):  # noqa: D401
        line = QFrame()
        line.setObjectName("MaintFooterLineR" if reverse else "MaintFooterLine")
        line.setFixedHeight(3)
        line.setMinimumWidth(12)
        return line

    def _set_hero(self, title_html, subtitle):
        self.hero_title.setText(title_html)
        self.hero_sub.setText(subtitle)

    def toggle_full_screen(self):
        if self.isFullScreen() or self.isMaximized():
            self.showNormal()
            self.fullscreen_button.setText("☐")
        else:
            self.showFullScreen()
            self.fullscreen_button.setText("❐")

    def show_full_screen(self):
        """Open (or bring back) the window full screen."""
        self.showFullScreen()
        self.raise_()
        self.activateWindow()

    def _plan_page(self):
        page = QFrame()
        page.setObjectName("MaintPanel")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 14, 18, 14)
        heading = QLabel("Review the maintenance plan")
        heading.setObjectName("MaintHeading")
        layout.addWidget(heading)
        intro = QLabel("Each step shows how it can be recovered. Optional steps are off by default because they are broad "
                       "or cannot be undone. Settings changes create a recovery snapshot first and are verified afterwards.")
        intro.setWordWrap(True)
        intro.setObjectName("MaintMiniText")
        layout.addWidget(intro)
        self.plan_tree = QTreeWidget()
        self.plan_tree.setObjectName("MaintSteps")
        self.plan_tree.setHeaderLabels(["Step", "Recovery", "Phase"])
        self.plan_tree.setRootIsDecorated(False)
        self.plan_tree.setMinimumHeight(0)
        for step in self.plan:
            item = QTreeWidgetItem([step.title + (" (optional)" if step.optional else ""), step.capability, step.phase])
            item.setData(0, Qt.ItemDataRole.UserRole, step.id)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(0, Qt.CheckState.Checked if step.default_enabled else Qt.CheckState.Unchecked)
            if step.id == "recovery_health":
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
            if step.limitation:
                for column in range(3):
                    item.setToolTip(column, step.limitation)
            self.plan_tree.addTopLevelItem(item)
        for column in range(3):
            self.plan_tree.resizeColumnToContents(column)
        layout.addWidget(self.plan_tree, 1)
        row = QHBoxLayout()
        self.reduce_motion = QCheckBox("Reduce animations")
        self.reduce_motion.toggled.connect(lambda value: self.lore.set_reduced_motion(value))
        row.addWidget(self.reduce_motion)
        row.addStretch()
        cancel = QPushButton("Cancel")
        cancel.setObjectName("MaintSecondary")
        cancel.clicked.connect(self.close)
        self.start_button = QPushButton("Start Maintenance")
        self.start_button.setObjectName("MaintPrimary")
        self.start_button.clicked.connect(self._start_clicked)
        row.addWidget(cancel)
        row.addWidget(self.start_button)
        layout.addLayout(row)
        return page

    def _progress_page(self):
        page = self._progress_page_frame = QFrame()
        page.setObjectName("MaintPanel")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(20, 14, 20, 10)
        layout.setSpacing(8)
        self._progress_layout = layout
        # The rotating wizard line is the hero subtitle above the cards.
        self.wizard_line = self.hero_sub
        row = QHBoxLayout()
        labels = QVBoxLayout()
        labels.setSpacing(2)
        caption = QLabel("Current Operation:")
        caption.setObjectName("MaintCardTitle")
        labels.addWidget(caption)
        self.current_label = QLabel("—")
        self.current_label.setObjectName("MaintCurrent")
        self.current_label.setWordWrap(True)
        labels.addWidget(self.current_label)
        row.addLayout(labels, 1)
        self.percent_label = QLabel("0%")
        self.percent_label.setObjectName("MaintPercent")
        row.addWidget(self.percent_label, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(row)
        self.overall_bar = QProgressBar()
        self.overall_bar.setObjectName("MaintOverall")
        self.overall_bar.setRange(0, 100)
        self.overall_bar.setValue(0)
        self.overall_bar.setTextVisible(False)
        layout.addWidget(self.overall_bar)
        self.step_bar = QProgressBar()
        self.step_bar.setObjectName("MaintStep")
        self.step_bar.setTextVisible(False)
        self.step_bar.setRange(0, 1)
        self.step_bar.hide()  # the spinner below shows that a step is running
        layout.addWidget(self.step_bar)
        # The bar glides to each real value (finished steps / total); it never runs ahead of them.
        self.bar_animation = QPropertyAnimation(self.overall_bar, b"value", self)
        self.bar_animation.setDuration(600)
        self.bar_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._grid_gap = QSpacerItem(0, 14, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        layout.addSpacerItem(self._grid_gap)
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(12)
        self._count_grid = grid
        self.count_values = {}
        for row_index, (key, icon, name) in enumerate((("done", "✔", "Completed Operations"),
                                                         ("current", "◌", "Current Operation"),
                                                         ("pending", "○", "Pending Operations"))):
            if key == "current":
                icon_label = self.spinner = Spinner(26, AQUA)
            else:
                icon_label = self._icon("check" if key == "done" else "ring",
                                        "#D61CFF" if key == "done" else "#2f6bff", 30, "MaintCountIcon")
                icon_label.setProperty("kind", key)
            name_label = QLabel(name)
            name_label.setObjectName("MaintCountName")
            value = QLabel("—")
            value.setObjectName("MaintCountValue")
            value.setProperty("kind", key)
            value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            grid.addWidget(icon_label, row_index, 0)
            grid.addWidget(name_label, row_index, 1)
            grid.addWidget(value, row_index, 2)
            self.count_values[key] = value
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)
        self.counts_label = QLabel("Completed 0 · Running 0 · Pending 0")
        self.counts_label.setObjectName("MaintSubtle")
        self.counts_label.hide()  # kept for the log/tests; the grid above is the visible summary
        layout.addWidget(self.counts_label)
        layout.addStretch(1)
        # Recovery status is kept (and also written to the activity log); it shares one small
        # line with the stop control so the card keeps the reference's proportions.
        actions = QHBoxLayout()
        self.recovery_label = QLabel("Recovery status: checking…")
        self.recovery_label.setObjectName("MaintMiniText")
        actions.addWidget(self.recovery_label, 1)
        self.stop_button = QPushButton("Stop after current step")
        self.stop_button.setObjectName("MaintMini")
        self.stop_button.clicked.connect(self._request_stop)
        actions.addWidget(self.stop_button)
        layout.addLayout(actions)
        # Per-step results: shown in the activity-log card when "Steps" is toggled on.
        self.steps_tree = QTreeWidget()
        self.steps_tree.setObjectName("MaintSteps")
        self.steps_tree.setHeaderLabels(["", "Operation", "Result"])
        self.steps_tree.setRootIsDecorated(False)
        return page

    def _completion_page(self):
        page = QFrame()
        page.setObjectName("MaintPanel")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 16)
        self.done_heading = QLabel("THE WIZARD HAS FINISHED HIS WORK!")
        self.done_heading.setObjectName("MaintHeading")
        layout.addWidget(self.done_heading)
        self.outcome_label = QLabel()
        self.outcome_label.setObjectName("MaintWizardLine")
        self.outcome_label.setWordWrap(True)
        layout.addWidget(self.outcome_label)
        self.summary_text = QPlainTextEdit()
        self.summary_text.setObjectName("MaintLog")
        self.summary_text.setReadOnly(True)
        self.summary_text.setMinimumHeight(0)  # scrolls inside the reference-sized card
        layout.addWidget(self.summary_text, 1)
        row = QHBoxLayout()
        recovery = QPushButton("Open Recovery Centre")
        recovery.setObjectName("MaintSecondary")
        recovery.clicked.connect(self._open_recovery)
        row.addWidget(recovery)
        row.addStretch()
        close = QPushButton("Close")
        close.setObjectName("MaintPrimary")
        close.clicked.connect(self.close)
        row.addWidget(close)
        layout.addLayout(row)
        return page

    def _log_panel(self):
        panel = self._log_frame = QFrame()
        panel.setObjectName("MaintGlowPanel")
        panel.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(20, 12, 18, 12)
        top = QHBoxLayout()
        top.addWidget(self._icon("log", AQUA, 30))
        top.addSpacing(6)
        label = QLabel("Maintenance Activity Log")
        label.setObjectName("MaintSection")
        top.addWidget(label)
        top.addStretch()
        self.steps_toggle = QPushButton("≣")
        self.steps_toggle.setObjectName("MaintMini")
        self.steps_toggle.setCheckable(True)
        self.steps_toggle.setToolTip("Show each step's result instead of the activity log")
        self.steps_toggle.toggled.connect(self._toggle_steps)
        top.addWidget(self.steps_toggle)
        self.log_toggle = QPushButton("–")
        self.log_toggle.setObjectName("MaintMini")
        self.log_toggle.setToolTip("Collapse or expand the activity log")
        self.log_toggle.clicked.connect(self._toggle_log)
        top.addWidget(self.log_toggle)
        layout.addLayout(top)
        self.log = QPlainTextEdit()
        self.log.setObjectName("MaintLog")
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(4000)
        self.log.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        layout.addWidget(self.log, 1)
        layout.addWidget(self.steps_tree, 1)
        self.steps_tree.hide()
        self._log_layout = layout
        return panel

    def _toggle_steps(self, show_steps):
        self.steps_tree.setVisible(show_steps)
        self.log.setVisible(not show_steps)

    # ── interactions ─────────────────────────────────────────────────────
    def _toggle_log(self):
        visible = not self.log.isVisible()
        self.log.setVisible(visible)
        self.log_toggle.setText("–" if visible else "+")

    def selected_options(self) -> dict:
        options = {}
        for index in range(self.plan_tree.topLevelItemCount()):
            item = self.plan_tree.topLevelItem(index)
            options[item.data(0, Qt.ItemDataRole.UserRole)] = item.checkState(0) == Qt.CheckState.Checked
        options["recovery_health"] = True
        return options

    def _start_clicked(self):
        self.start_requested.emit(self.selected_options())

    def _request_stop(self):
        if self.worker is not None and self.running:
            self.worker.request_cancel()
            self.stop_button.setEnabled(False)
            self.add_activity({"message": "Stop requested: the current step will finish safely, then the rest is skipped.",
                               "level": "warning"})

    def _open_recovery(self):
        controller = getattr(self.main_window, "recovery_controller", None)
        if controller is not None:
            controller.show()

    # ── worker binding (slots run on the GUI thread) ─────────────────────
    def attach(self, worker, steps):
        self.worker = worker
        self.running = True
        self.total = len(steps)
        self.completed = 0
        self.steps_tree.clear()
        self.step_items = {}
        for step in steps:
            item = QTreeWidgetItem([STATUS_ICON["Pending"], step.title, "Pending"])
            item.setToolTip(1, f"{step.capability}. {step.limitation}".strip())
            self.steps_tree.addTopLevelItem(item)
            self.step_items[step.id] = item
        self.steps_tree.resizeColumnToContents(0)
        self.steps_tree.setColumnWidth(1, 380)
        worker.step_started.connect(self.on_step_started)
        worker.step_finished.connect(self.on_step_finished)
        worker.progress_changed.connect(self.on_progress)
        worker.activity.connect(self.add_activity)
        worker.summary_ready.connect(self.on_summary)
        self.stack.setCurrentIndex(1)
        self.header_status.setText("Optimising your system...")
        self._set_hero("The <span style='color:%s'>Ghosty Wizard</span> is at work!" % WIZARD_MAGENTA,
                       "Preparing the spellbook...")
        self._set_warning("running")
        self._keep_awake(True)
        self.add_activity({"message": "Maintenance started", "level": "info"})
        self._update_counts(running=0)

    def add_activity(self, payload, current=False):
        """Append a timestamped line; ``current`` marks the line of the operation now running."""
        stamp = datetime.now().strftime("%H:%M:%S")
        # "▸" marks the running operation, as in the reference; it is removed when it finishes.
        self.log.appendPlainText(f"{'▸' if current else ''}\t[{stamp}]\t{payload.get('message', '')}")
        # Airy line spacing, as in the reference log.
        spacing = QTextBlockFormat()
        spacing.setLineHeight(138, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
        cursor = QTextCursor(self.log.document().lastBlock())
        cursor.mergeBlockFormat(spacing)
        if current:
            self._clear_current_marker()
            self._current_block = self.log.document().lastBlock().blockNumber()
        self._refresh_highlight()
        self.log.verticalScrollBar().setValue(self.log.verticalScrollBar().maximum())

    def _clear_current_marker(self):
        if self._current_block is None:
            return
        block = self.log.document().findBlockByNumber(self._current_block)
        if block.isValid() and block.text().startswith("▸"):
            cursor = QTextCursor(block)
            cursor.deleteChar()

    def _refresh_highlight(self):
        """Colour the running operation's log line cyan (cleared when it finishes)."""
        selections = []
        if self._current_block is not None:
            block = self.log.document().findBlockByNumber(self._current_block)
            if block.isValid():
                selection = QTextEdit.ExtraSelection()
                fmt = QTextCharFormat()
                fmt.setForeground(QColor(AQUA))
                fmt.setFontWeight(700)
                fmt.setBackground(QColor(0, 200, 255, 28))
                selection.format = fmt
                cursor = QTextCursor(block)
                cursor.select(QTextCursor.SelectionType.LineUnderCursor)
                selection.cursor = cursor
                selections.append(selection)
        self.log.setExtraSelections(selections)

    def on_step_started(self, step):
        self.current_category = step.get("category", "check")
        self.current_label.setText(step["title"])
        self.current_label.setToolTip(f"{step['title']} · {step['phase']}")
        self._set_current_value(step["title"])
        self.wizard_line.setText(step.get("message") or "The wizard is at work...")
        lines = [line for line in WIZARD_LINES.get(self.current_category, []) if line != step.get("message")]
        self._wizard_cycle = itertools.cycle(lines or [step.get("message", "")])
        self.wizard_timer.start(7000)
        # The step cannot report its own progress: indeterminate animation until it finishes.
        self.step_bar.setRange(0, 0)
        self.spinner.start()
        self.add_activity({"message": f"{step['title']}..."}, current=True)
        item = self.step_items.get(step["id"])
        if item is not None:
            item.setText(0, STATUS_ICON["Running"])
            item.setText(2, "Running…")
            self.steps_tree.scrollToItem(item)
        self._update_counts(running=1)

    def _set_current_value(self, text):
        """Show the running step in the counts row, shortened with … if it does not fit (full text on hover)."""
        label = self.count_values["current"]
        label.setProperty("full_text", text)
        label.setToolTip(text)
        label.ensurePolished()
        width = max(60, int(self._progress_page_frame.width() * 0.42))
        label.setText(label.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, width))

    def _rotate_wizard_line(self):
        line = next(self._wizard_cycle, "")
        if line:
            self.wizard_line.setText(line)

    def on_step_finished(self, result):
        self.step_bar.setRange(0, 1)
        self.step_bar.setValue(1)
        self.spinner.stop()
        self._clear_current_marker()
        self._current_block = None
        self.add_activity({"message": f"{result.get('title', result['id'])}: {result['status']}"})
        item = self.step_items.get(result["id"])
        if item is not None:
            item.setText(0, STATUS_ICON.get(result["status"], "?"))
            item.setText(2, result["status"])
            item.setToolTip(2, result.get("detail", ""))
        if result.get("recovery"):
            rec = result["recovery"]
            self.add_activity({"message": f"Recovery: {rec.get('status')} {rec.get('transaction_id', '')}".strip()})
        if result["id"] == "recovery_health" and result.get("recovery"):
            self.recovery_label.setText(f"Recovery status: {result['recovery']['status']} — {result['detail']}")
        elif result.get("recovery"):
            self.recovery_label.setText(f"Recovery: {result['title']} — {result['recovery'].get('status')} "
                                        f"({result['recovery'].get('transaction_id', '')})")

    def on_progress(self, completed, total):
        self.completed, self.total = completed, total
        percent = int(round(completed * 100 / total)) if total else 0
        self.bar_animation.stop()
        if self.reduce_motion.isChecked() or not self.isVisible():
            self.overall_bar.setValue(percent)
        else:
            self.bar_animation.setStartValue(self.overall_bar.value())
            self.bar_animation.setEndValue(percent)
            self.bar_animation.start()
        self.percent_label.setText(f"{percent}%")
        self._update_counts(running=0 if completed >= total else None)

    def _update_counts(self, running=None):
        running_count = running if running is not None else (1 if self.running and self.completed < self.total else 0)
        pending = max(0, self.total - self.completed - running_count)
        self.counts_label.setText(f"Completed {self.completed} of {self.total} · Running {running_count} · Pending {pending}")
        self.count_values["done"].setText(f"{self.completed} / {self.total}")
        self.count_values["pending"].setText(str(pending))
        if not running_count:
            self._set_current_value("—")

    def on_summary(self, summary):
        self.summary = summary
        self.running = False
        self.wizard_timer.stop()
        self.step_bar.setRange(0, 1)
        self.spinner.stop()
        self._clear_current_marker()
        self._current_block = None
        self._refresh_highlight()
        counts = summary.get("counts", {})
        outcome = summary.get("outcome", "Failed")
        self.header_status.setText(f"Maintenance {outcome.lower()}")
        self._keep_awake(False)
        self._set_warning("done", restart=bool(summary.get("restart_recommended")))
        self._set_hero("The <span style='color:%s'>Ghosty Wizard</span> has finished!" % WIZARD_MAGENTA, outcome)
        self.outcome_label.setText({
            "Successfully completed": "Successfully completed. Every step finished and was verified.",
            "Completed with warnings": "Completed with warnings. Some steps could not be verified or need your attention.",
            "Partially completed": "Partially completed. Some steps failed; details are below.",
            "Failed": "Maintenance failed. No step completed successfully."}.get(outcome, outcome))
        lines = [f"Overall result: {outcome}", "",
                 f"Completed and verified: {counts.get('Succeeded', 0)}",
                 f"Completed with warnings: {counts.get('Warning', 0)}",
                 f"Completed but unverified: {counts.get('Unverified', 0)}",
                 f"Failed: {counts.get('Failed', 0)}", f"Skipped: {counts.get('Skipped', 0)}",
                 f"Recovery protection: {summary.get('recovery_status', 'Unknown')}", ""]
        for label, wanted in (("FAILED OPERATIONS", {"Failed"}), ("WARNINGS / UNVERIFIED", {"Warning", "Unverified"}),
                              ("SKIPPED OPERATIONS", {"Skipped"}), ("COMPLETED OPERATIONS", {"Succeeded"})):
            rows = [r for r in summary.get("results", []) if r["status"] in wanted]
            if rows:
                lines.append(label)
                lines += [f"  {STATUS_ICON.get(r['status'], '?')} {r['title']}: {r['detail']}" for r in rows]
                lines.append("")
        if summary.get("recovery_actions"):
            lines.append("RECOVERY ACTIONS")
            for row in summary["recovery_actions"]:
                rec = row.get("recovery") or {}
                lines.append(f"  {row['title']}: {rec.get('status')} · transaction {rec.get('transaction_id', '')} · "
                             f"snapshot {rec.get('snapshot', 'n/a')}")
            lines.append("")
        lines.append("VERIFICATION RESULTS")
        for row in summary.get("results", []):
            verdict = {True: "verified", False: "verification failed", None: "not verified"}[row.get("verified")]
            lines.append(f"  {row['title']}: {verdict}")
        if summary.get("restart_recommended"):
            lines += ["", "Restart your computer to finish repairs that Windows applies at startup."]
        if summary.get("error"):
            lines += ["", "Error: " + summary["error"]]
        self.summary_text.setPlainText("\n".join(lines))
        self.add_activity({"message": f"Maintenance completion: {outcome}", "level": "info"})
        self.stack.setCurrentIndex(2)

    def closeEvent(self, event):  # noqa: N802 - Qt API
        if self.running:
            # Closing never terminates Windows operations mid-way; the window just hides.
            self.hide()
            self.main_window.log_signal.emit("Maintenance continues in the background. Reopen Full System Maintenance "
                                             "to view progress.", "info")
            event.ignore()
            return
        self.lore.stop()
        self.wizard_timer.stop()
        self._keep_awake(False)
        super().closeEvent(event)

    def paintEvent(self, event):  # noqa: N802 - Qt API
        size = (self.width(), self.height())
        if getattr(self, "_backdrop_size", None) != size:
            self._backdrop = paint_neon_waves(*size)
            self._backdrop_size = size
        painter = QPainter(self)
        painter.drawPixmap(0, 0, self._backdrop)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        # Outer window frame and the boxed main area, like the reference.
        draw_neon_frame(painter, QRectF(self.rect()).adjusted(4, 4, -4, -4), 22, NEON_PURPLE, "#2f8cff", 0.8)
        header, footer = self._header_frame, self._footer_frame
        main = QRectF(4, header.geometry().bottom() + 5, self.width() - 8,
                      footer.geometry().top() - header.geometry().bottom() - 10).adjusted(10, 0, -10, 0)
        draw_neon_frame(painter, main, 18, NEON_PURPLE, AQUA, 1.0)
        for frame in (header, footer):
            draw_neon_frame(painter, QRectF(frame.geometry()).adjusted(1, 1, -1, -1), 16, NEON_PURPLE, AQUA)
        # Glow around the cards inside the scroll area (clipped to what is visible).
        viewport = self.scroll.viewport()
        clip = QRectF(QPointF(viewport.mapTo(self, viewport.rect().topLeft())), viewport.size().toSizeF())
        painter.setClipRect(clip.adjusted(-20, -20, 20, 20))
        for panel, start, end, radius in self._glow_panels():
            top_left = panel.mapTo(self, panel.rect().topLeft())
            rect = QRectF(top_left.x(), top_left.y(), panel.width(), panel.height()).adjusted(1, 1, -1, -1)
            draw_neon_frame(painter, rect, radius, start, end)
            if panel is self.lore:  # the lore box has a second, inner outline in the reference
                painter.setPen(QPen(QColor(197, 134, 240, 80), 1))
                painter.drawRoundedRect(rect.adjusted(10, 10, -10, -10), 12, 12)
        painter.end()

    def _glow_panels(self):
        panels = []
        page = self.stack.currentWidget()
        if page is not None and page.isVisible():
            panels.append((page, NEON_PURPLE, "#3d7bff", 16))
        if self._log_frame.isVisible():
            panels.append((self._log_frame, "#3d7bff", AQUA, 16))
        if self.lore.isVisible():
            panels.append((self.lore, NEON_PURPLE, AQUA, 18))
        return panels

    def keyPressEvent(self, event):  # noqa: N802 - Qt API
        # Escape would hide the dialog without warning; while a repair runs, ignore it.
        if event.key() == Qt.Key.Key_Escape and self.running:
            event.ignore()
            return
        super().keyPressEvent(event)

    def _keep_awake(self, enabled):
        """Ask Windows not to sleep while repairs run (SetThreadExecutionState).

        This only blocks idle sleep; it cannot stop someone pressing the power button,
        which is why the warning banner is shown as well.
        """
        if sys.platform != "win32" or enabled == self._awake_requested:
            return
        try:
            import ctypes
            es_continuous, es_system_required = 0x80000000, 0x00000001
            flags = es_continuous | es_system_required if enabled else es_continuous
            ctypes.windll.kernel32.SetThreadExecutionState(flags)
            self._awake_requested = enabled
        except Exception:  # noqa: BLE001 - best effort; the warning still applies
            pass
