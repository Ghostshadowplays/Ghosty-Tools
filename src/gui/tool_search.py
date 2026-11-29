"""Find existing pages, controls and catalogue apps without running actions."""

from dataclasses import dataclass
import re
import unicodedata

from PyQt6 import sip
from PyQt6.QtCore import QEvent, QObject, QTimer, Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import (QAbstractButton, QGroupBox, QLabel, QListWidget, QListWidgetItem,
                            QScrollArea, QTabWidget, QTreeWidgetItemIterator, QWidget)


def searchable(value):
    return " ".join(re.findall(r"\w+", unicodedata.normalize("NFKC", value).casefold()))


@dataclass
class SearchTarget:
    label: str
    page: int
    context: str
    text: str
    widget: QWidget | None = None
    app_id: str | None = None
    kind: str = "control"


class WorkspaceSearch(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.targets: list[SearchTarget] = []
        self.results = QListWidget(window.sidebar)
        self.results.setObjectName("ToolSearchResults")
        self.results.setAccessibleName("Matching apps and tool actions")
        self.results.setMaximumHeight(240)
        self.results.setWordWrap(True)
        self.results.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.results.hide()
        position = window.sidebar_outer_layout.indexOf(window.tool_search)
        window.sidebar_outer_layout.insertWidget(position + 1, self.results)
        self.results.itemClicked.connect(self.activate)
        self.results.itemActivated.connect(self.activate)
        window.tool_search.installEventFilter(self)
        self.results.installEventFilter(self)
        self.rebuild()

    def _context(self, widget, page):
        parts: list[str] = []
        ancestor = widget.parentWidget()
        while ancestor is not None and ancestor is not self.window.content_stack:
            if isinstance(ancestor, QTabWidget):
                for index in range(ancestor.count()):
                    tab = ancestor.widget(index)
                    if tab is widget or tab.isAncestorOf(widget):
                        parts.append(ancestor.tabText(index).replace("&", ""))
                        break
            elif isinstance(ancestor, QGroupBox) and ancestor.title():
                parts.append(ancestor.title())
            elif ancestor.objectName() == "DashboardCard":
                title = ancestor.findChild(QLabel, "SectionTitle", Qt.FindChildOption.FindDirectChildrenOnly)
                if title is not None:
                    parts.append(title.text())
            ancestor = ancestor.parentWidget()
        parts.insert(0, str(self.window.nav_buttons[page].text()))
        ordered = [parts[0], *reversed(parts[1:])]
        return " › ".join(dict.fromkeys(ordered))

    def rebuild(self):
        self.targets.clear()
        for page, navigation in enumerate(self.window.nav_buttons):
            self.targets.append(SearchTarget(navigation.text(), page, "Page", searchable(navigation.search_text), kind="page"))
            root = self.window.content_stack.widget(page)
            for button in root.findChildren(QAbstractButton):
                label = button.text().replace("&", "").strip()
                if not label:
                    continue
                context = self._context(button, page)
                aliases = button.property("searchAliases") or ""
                self.targets.append(SearchTarget(label, page, context,
                    searchable(" ".join((label, context, button.toolTip(), str(aliases)))), button))
            for label in root.findChildren(QLabel):
                if label.objectName() in {"SectionTitle", "PageTitle"} and label.text().strip():
                    context = self._context(label, page)
                    self.targets.append(SearchTarget(label.text(), page, context, searchable(label.text() + " " + context), label))
            for tabs in root.findChildren(QTabWidget):
                for index in range(tabs.count()):
                    label = tabs.tabText(index).replace("&", "")
                    self.targets.append(SearchTarget(label, page, navigation.text(),
                        searchable(label + " " + navigation.text()), tabs.widget(index), kind="tab"))
        # Index catalogue metadata only. Password entries, typed input, logs and
        # other user data in lists/text fields are deliberately never searched.
        for tool in self.window.tools_installer.tools.values():
            context = "Apps › " + tool.category.value
            text = " ".join((tool.name, tool.description, tool.id, tool.winget_id or "", tool.executable_name or "", context))
            self.targets.append(SearchTarget(tool.name, 7, context, searchable(text),
                                             self.window.tools_tree, tool.id, "app"))

    def update(self, value):
        query = searchable(value)
        self.results.clear()
        if not query:
            self.results.hide()
            return set()
        tokens = query.split()
        matches = [target for target in self.targets if target.page not in self.window._unavailable_nav
                   and all(token in target.text for token in tokens) and (target.widget is None or not sip.isdeleted(target.widget))]
        def rank(target):
            label = searchable(target.label)
            priority = (0 if label == query else 1 if target.kind == "page" else
                        2 if label.startswith(query) else 3 if all(token in label for token in tokens) else 4)
            return priority, target.page, label, target.context
        for target in sorted(matches, key=rank):
            item = QListWidgetItem(target.label + "\n" + target.context)
            item.setData(Qt.ItemDataRole.UserRole, target)
            item.setToolTip(target.label + " · " + target.context)
            self.results.addItem(item)
        self.results.setVisible(bool(matches))
        if matches:
            height = sum(self.results.sizeHintForRow(row) for row in range(min(5, self.results.count())))
            self.results.setFixedHeight(min(240, height + 2 * self.results.frameWidth() + 4))
            self.results.setCurrentRow(0)
        return {target.page for target in matches}

    def open_first(self):
        item = self.results.currentItem()
        if item is not None and not self.results.isHidden():
            self.activate(item)
            return True
        return False

    def activate(self, item):
        target = item.data(Qt.ItemDataRole.UserRole)
        if target is None or target.page in self.window._unavailable_nav:
            return
        widget = target.widget
        if widget is not None and sip.isdeleted(widget):
            return
        self.window.switch_page(target.page)
        self.window.tool_search.clear()
        if widget is None:
            return
        ancestors = []
        ancestor = widget.parentWidget()
        while ancestor is not None and ancestor is not self.window.content_stack:
            ancestors.append(ancestor)
            ancestor = ancestor.parentWidget()
        for tabs in reversed(ancestors):
            if isinstance(tabs, QTabWidget):
                for index in range(tabs.count()):
                    tab = tabs.widget(index)
                    if (tab is widget or tab.isAncestorOf(widget)) and tabs.isTabEnabled(index):
                        tabs.setCurrentIndex(index)
                        break
        if target.app_id is not None:
            tree = self.window.tools_tree
            iterator = QTreeWidgetItemIterator(tree)
            while iterator.value():
                app = iterator.value()
                if app.data(0, Qt.ItemDataRole.UserRole) == target.app_id:
                    parent = app.parent()
                    while parent is not None:
                        parent.setExpanded(True)
                        parent = parent.parent()
                    tree.setCurrentItem(app)
                    tree.scrollToItem(app, tree.ScrollHint.PositionAtCenter)
                    break
                iterator += 1
        # Only tabs, scrolling, focus and row selection change. In particular,
        # never reveal a locked vault stack or click an action/checkbox.
        self._reveal(widget)
        QTimer.singleShot(0, lambda: self._reveal(widget))

    def _reveal(self, widget):
        if sip.isdeleted(widget) or not widget.isVisible():
            return
        ancestor = widget.parentWidget()
        while ancestor is not None:
            if isinstance(ancestor, QScrollArea) and ancestor.widget() is not None:
                ancestor.ensureWidgetVisible(widget, 20, 70)
            ancestor = ancestor.parentWidget()
        widget.setFocus(Qt.FocusReason.OtherFocusReason)

    def eventFilter(self, a0, a1):
        if isinstance(a1, QKeyEvent) and a1.type() == QEvent.Type.KeyPress:
            if a1.key() == Qt.Key.Key_Escape:
                self.window.tool_search.clear()
                self.window.tool_search.setFocus()
                return True
            if a0 is self.window.tool_search and a1.key() == Qt.Key.Key_Down and self.results.count():
                self.results.setFocus()
                return True
        return super().eventFilter(a0, a1)
