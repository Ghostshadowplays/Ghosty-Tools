"""Monitor page: process list."""

from src.gui.dashboard import DashboardCard, PageHeader
from PyQt6.QtWidgets import QHBoxLayout, QHeaderView, QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget
from PyQt6.QtCore import Qt
from src.core.workers import TaskManagerWorker


class ProcessesPageMixin:
    def setup_processes_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 20, 28, 20)
        layout.setSpacing(16)
        layout.addWidget(PageHeader("Process Monitor", "See which processes are using the most CPU or memory."))

        card = DashboardCard("Resource usage")
        self.proc_tree = QTreeWidget()
        self.proc_tree.setObjectName("ProcessList")
        self.proc_tree.setHeaderLabels(["PID", "Process", "CPU %", "Memory %"])
        self.proc_tree.setRootIsDecorated(False)
        self.proc_tree.setMinimumHeight(260)
        self.proc_tree.setMaximumHeight(440)
        header = self.proc_tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for column in (0, 2, 3):
            self.proc_tree.headerItem().setTextAlignment(column, Qt.AlignmentFlag.AlignRight)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        refresh_btn = QPushButton("Refresh Processes")
        refresh_btn.setObjectName("PrimaryBtn")
        refresh_btn.clicked.connect(self.refresh_processes)
        actions.addWidget(refresh_btn)
        actions.addStretch()

        kill_btn = QPushButton("Terminate Selected Process")
        kill_btn.setObjectName("ProcessTerminate")
        kill_btn.clicked.connect(self.kill_selected_process)
        actions.addWidget(kill_btn)
        card.layout.addLayout(actions)
        card.layout.addWidget(self.proc_tree)

        layout.addWidget(card)
        layout.addStretch()
        self.content_stack.addWidget(page)
        self.refresh_processes()

    def refresh_processes(self):
        self.proc_worker = TaskManagerWorker()
        self.proc_worker.finished.connect(self._on_processes_ready)
        self.proc_worker.start()

    def _on_processes_ready(self, hogs):
        self.proc_tree.clear()
        # Combine and deduplicate
        combined = {p['pid']: p for p in hogs['cpu'] + hogs['memory']}
        for pid, info in combined.items():
            item = QTreeWidgetItem([str(pid), info['name'], f"{info['cpu_percent']:.1f}%", f"{info['memory_percent']:.1f}%"])
            for column in (0, 2, 3):
                item.setTextAlignment(column, Qt.AlignmentFlag.AlignRight)
            self.proc_tree.addTopLevelItem(item)

    def kill_selected_process(self):
        item = self.proc_tree.currentItem()
        if not item:
            return
        pid = int(item.text(0))
        from src.core.task_manager import TaskManager
        success, msg = TaskManager.kill_process(pid)
        if success:
            self.log_signal.emit(msg, "success")
            self.refresh_processes()
        else:
            self.log_signal.emit(msg, "error")
