"""Security page widgets: summary tiles, result rows and the details panel.

The list still stores each finding on a ``QListWidgetItem`` (UserRole = action key, UserRole + 1 = finding
data) so the existing action and "Ask AI" handlers keep working unchanged.
"""

from __future__ import annotations

from datetime import datetime

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton,
                             QSizePolicy, QVBoxLayout, QWidget)

URGENCY = {  # level: (colour, short label, group heading)
    "red": ("#ff5c5c", "Fix now", "Needs fixing now"),
    "amber": ("#f5a623", "Worth a look", "Worth a look"),
    "green": ("#3ecf6e", "Fine", "Passed"),
    "grey": ("#8a8f98", "Not checked", "Couldn't check"),
}
ORDER = ("red", "amber", "green", "grey")
FINDING_ROLE = Qt.ItemDataRole.UserRole + 1
HEADER_ROLE = Qt.ItemDataRole.UserRole + 2


def rgba(colour: str, alpha: float) -> str:
    """``#rrggbb`` plus opacity as a Qt ``rgba()`` (Qt reads 8-digit hex as #AARRGGBB, not #RRGGBBAA)."""
    red, green, blue = (int(colour[i:i + 2], 16) for i in (1, 3, 5))
    return f"rgba({red},{green},{blue},{int(alpha * 255)})"


def chip(text: str, colour: str) -> QLabel:
    label = QLabel(text)
    label.setStyleSheet(f"color:{colour}; background:{rgba(colour, 0.14)}; border:1px solid {rgba(colour, 0.4)}; "
                        "border-radius:10px; padding:2px 10px; font-size:12px; font-weight:600;")
    label.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
    return label


def dot(colour: str, size: int = 10) -> QLabel:
    label = QLabel()
    label.setFixedSize(size, size)
    label.setStyleSheet(f"background:{colour}; border-radius:{size // 2}px;")
    return label


class SummaryTiles(QWidget):
    """Four counters across the top: fix now / worth a look / fine / not checked, plus last-scan time."""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self.headline = QLabel()
        self.headline.setStyleSheet("font-size:17px; font-weight:600;")
        self.headline.setWordWrap(True)
        layout.addWidget(self.headline)
        row = QHBoxLayout()
        row.setSpacing(10)
        self.counts: dict[str, QLabel] = {}
        for level in ORDER:
            colour, label, _ = URGENCY[level]
            tile = QFrame()
            tile.setObjectName("SummaryTile")
            tile.setStyleSheet(f"QFrame#SummaryTile {{ border:1px solid {rgba(colour, 0.35)}; border-radius:10px; "
                               f"background:{rgba(colour, 0.08)}; }}")
            tile_layout = QVBoxLayout(tile)
            tile_layout.setContentsMargins(14, 10, 14, 10)
            tile_layout.setSpacing(2)
            number = QLabel("–")
            number.setStyleSheet(f"color:{colour}; font-size:24px; font-weight:700;")
            tile_layout.addWidget(number)
            caption = QLabel(label)
            caption.setObjectName("MutedText")
            tile_layout.addWidget(caption)
            row.addWidget(tile)
            self.counts[level] = number
        layout.addLayout(row)
        self.when = QLabel()
        self.when.setObjectName("MutedText")
        layout.addWidget(self.when)
        self.show_empty()

    def show_empty(self):
        self.headline.setText("No scan yet — run a scan to check your firewall, antivirus, updates and more.")
        for number in self.counts.values():
            number.setText("–")
        self.when.setText("")

    def show_scanning(self):
        self.headline.setText("Scanning… this usually takes a few seconds.")
        self.when.setText("")

    def show_counts(self, counts: dict[str, int], when: datetime | None = None):
        for level, number in self.counts.items():
            number.setText(str(counts.get(level, 0)))
        red, amber = counts.get("red", 0), counts.get("amber", 0)
        if red:
            self.headline.setText(f"{red} problem{'s' if red != 1 else ''} need{'' if red != 1 else 's'} "
                                  "fixing now. Start with the red items below.")
        elif amber:
            self.headline.setText(f"No urgent problems. {amber} thing{'s' if amber != 1 else ''} "
                                  "worth a look when you have a moment.")
        else:
            self.headline.setText("All clear — nothing needs your attention.")
        when = when or datetime.now()
        self.when.setText(f"Last scanned {when.strftime('%d %b %Y at %H:%M')}")


class FindingRow(QWidget):
    """One result: coloured dot, name, one-line summary and a status chip."""

    def __init__(self, finding: dict, level: str, parent=None):
        super().__init__(parent)
        colour, label, _ = URGENCY[level]
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(12)
        layout.addWidget(dot(colour), 0, Qt.AlignmentFlag.AlignVCenter)
        text = QVBoxLayout()
        text.setSpacing(2)
        title = QLabel(finding.get("name", ""))
        title.setStyleSheet("font-weight:600;")
        text.addWidget(title)
        summary = finding.get("explanation") or ""
        if summary and summary.strip().casefold() != finding.get("name", "").strip().casefold():
            short = summary if len(summary) <= 80 else summary[:77].rsplit(" ", 1)[0] + "…"
            sub = QLabel(short)
            sub.setObjectName("MutedText")
            sub.setToolTip(summary)
            text.addWidget(sub)
        layout.addLayout(text, 1)
        if finding.get("can_resolve") and level in ("red", "amber"):
            layout.addWidget(chip("Fix available", "#b388ff"))
        layout.addWidget(chip(label, colour))


class GroupHeader(QWidget):
    def __init__(self, level: str, count: int, parent=None):
        super().__init__(parent)
        colour, _, heading = URGENCY[level]
        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 10, 6, 2)
        text = QLabel(f"{heading.upper()}  ·  {count}")
        text.setStyleSheet(f"color:{colour}; font-size:11px; font-weight:700; letter-spacing:1px;")
        layout.addWidget(text)


class ResultsList(QListWidget):
    """Grouped, colour-coded results.  Group headers can't be selected."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setStyleSheet("QListWidget::item { padding: 0px; }")
        self.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)

    def show_findings(self, findings: list) -> dict[str, int]:
        """Fill the list from ``Finding`` objects; returns how many fall in each urgency level."""
        self.clear()
        groups = {level: [f for f in findings if f.urgency == level] for level in ORDER}
        for level in ORDER:
            if not groups[level]:
                continue
            header = QListWidgetItem()
            header.setFlags(Qt.ItemFlag.NoItemFlags)
            header.setData(HEADER_ROLE, level)
            self.addItem(header)
            header_widget = GroupHeader(level, len(groups[level]))
            header.setSizeHint(header_widget.sizeHint())
            self.setItemWidget(header, header_widget)
            for finding in groups[level]:
                data = finding.data()
                item = QListWidgetItem()
                item.setData(Qt.ItemDataRole.UserRole, finding.action_key)
                item.setData(FINDING_ROLE, data)
                item.setData(Qt.ItemDataRole.AccessibleTextRole, f"{URGENCY[level][1]}: {finding.name}")
                self.addItem(item)
                row = FindingRow(data, level)
                item.setSizeHint(row.sizeHint())
                self.setItemWidget(item, row)
        first = next((self.item(i) for i in range(self.count())
                      if self.item(i).flags() & Qt.ItemFlag.ItemIsSelectable), None)
        if first is not None:
            self.setCurrentItem(first)
        return {level: len(groups[level]) for level in ORDER}


class FindingDetails(QFrame):
    """Right-hand panel explaining the selected result, with Fix / Ask AI buttons."""

    fix_requested = pyqtSignal()
    ask_ai_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 0, 0, 0)
        layout.setSpacing(10)
        top = QHBoxLayout()
        self.title = QLabel()
        self.title.setWordWrap(True)
        self.title.setStyleSheet("font-size:16px; font-weight:600;")
        top.addWidget(self.title, 1)
        self.chip_holder = QHBoxLayout()
        top.addLayout(self.chip_holder)
        layout.addLayout(top)
        self.sections: dict[str, tuple[QLabel, QLabel]] = {}
        for key, heading in (("found", "What we found"), ("why", "Why it matters"), ("todo", "What to do"),
                             ("change", "What the fix changes")):
            head = QLabel(heading.upper())
            head.setObjectName("SectionTitle")
            body = QLabel()
            body.setWordWrap(True)
            body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            layout.addWidget(head)
            layout.addWidget(body)
            self.sections[key] = (head, body)
        buttons = QHBoxLayout()
        self.fix_button = QPushButton("Fix this…")
        self.fix_button.setObjectName("PrimaryBtn")
        self.fix_button.setFixedHeight(36)
        self.fix_button.clicked.connect(self.fix_requested)
        buttons.addWidget(self.fix_button)
        self.ask_button = QPushButton("Ask AI about this")
        self.ask_button.setFixedHeight(36)
        self.ask_button.clicked.connect(self.ask_ai_requested)
        buttons.addWidget(self.ask_button)
        buttons.addStretch()
        layout.addLayout(buttons)
        self.manual_note = QLabel()
        self.manual_note.setObjectName("MutedText")
        self.manual_note.setWordWrap(True)
        layout.addWidget(self.manual_note)
        layout.addStretch()
        self.show_finding(None)

    def _set(self, key: str, text: str):
        head, body = self.sections[key]
        body.setText(text)
        head.setVisible(bool(text))
        body.setVisible(bool(text))

    def show_finding(self, finding: dict | None, level: str = "grey", ai_enabled: bool = True):
        while self.chip_holder.count():
            widget = self.chip_holder.takeAt(0).widget()
            if widget is not None:
                widget.hide()  # deleteLater only runs on the next event-loop pass
                widget.setParent(None)
                widget.deleteLater()
        if not finding:
            self.title.setText("Select a result to see what it means and how to fix it.")
            for key in self.sections:
                self._set(key, "")
            self.fix_button.hide()
            self.ask_button.hide()
            self.manual_note.setText("")
            return
        colour, label, _ = URGENCY[level]
        self.title.setText(finding.get("name", ""))
        self.chip_holder.addWidget(chip(label, colour))
        found = finding.get("explanation") or finding.get("detected") or ""
        if found.strip().casefold() == finding.get("name", "").strip().casefold():
            found = ""  # the title already says it
        self._set("found", found)
        why = finding.get("why_it_matters") or ""
        self._set("why", "" if why.startswith("Reported by the scanner") else why)
        self._set("todo", finding.get("recommendation") or "")
        change = ""
        if finding.get("can_resolve") and finding.get("proposed_change"):
            change = finding["proposed_change"]
            if finding.get("consequences"):
                change += f"\n\nPossible side effects: {finding['consequences']}"
            if finding.get("reversible"):
                change += f"\nCan it be undone? {finding['reversible']}"
        self._set("change", change)
        has_action = bool(finding.get("action_key")) and level in ("red", "amber", "green")
        problem = level in ("red", "amber")
        self.fix_button.setVisible(has_action and problem)
        self.ask_button.setVisible(ai_enabled and level != "green")
        if problem and not has_action:
            self.manual_note.setText("Ghosty doesn't change this automatically — follow “What to do” above"
                                     + (", or ask the AI to walk you through it." if ai_enabled else "."))
        elif has_action and not problem:
            self.fix_button.setText("Change this setting…")
            self.fix_button.setVisible(True)
            self.manual_note.setText("")
        else:
            self.manual_note.setText("")
        if problem:
            self.fix_button.setText("Fix this…")
