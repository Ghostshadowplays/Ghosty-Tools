"""AI Assistant console window and command-approval dialog."""

from __future__ import annotations

import html
import sys
import threading

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtGui import QFont, QTextCursor
from PyQt6.QtWidgets import (QApplication, QCheckBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QLineEdit,
                             QPlainTextEdit, QPushButton, QTextBrowser, QVBoxLayout)

from src.core.ai_assistant import (AssistantError, AssistantSession, Callbacks, CommandRequest, Decision,
                                   build_provider, clipboard_prompt)
from src.utils.helpers import is_admin

MONO = QFont("Consolas" if sys.platform == "win32" else "Monospace", 10)
MONO.setStyleHint(QFont.StyleHint.Monospace)


class CommandApprovalDialog(QDialog):
    """Shows exactly what the assistant wants to run.  Declining is the default."""

    def __init__(self, request: CommandRequest, offer_restore_point: bool, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Allow this change?" if request.changes_system else "Allow this check?")
        self.setMinimumWidth(560)
        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        kind = QLabel("<b>This will change your computer.</b>" if request.changes_system
                      else "<b>Read-only check</b> (the assistant says this doesn't change anything).")
        kind.setObjectName("WarningText" if request.changes_system else "MutedText")
        layout.addWidget(kind)

        purpose = QLabel(request.purpose or "(No explanation given.)")
        purpose.setWordWrap(True)
        layout.addWidget(purpose)

        layout.addWidget(QLabel("Command:"))
        command = QPlainTextEdit(request.command)
        command.setReadOnly(True)
        command.setFont(MONO)
        command.setMaximumHeight(140)
        layout.addWidget(command)

        if request.changes_system:
            undo = QLabel("<b>How to undo:</b> " + html.escape(request.undo or "Not provided — ask the assistant first."))
            undo.setWordWrap(True)
            layout.addWidget(undo)

        if request.needs_admin and not is_admin():
            notice = QLabel("This needs administrator rights and Ghosty Tools isn't elevated, so it will "
                            "probably fail. Use “Elevate to administrator” in the header first.")
            notice.setObjectName("AdminNotice")
            notice.setWordWrap(True)
            layout.addWidget(notice)

        self.restore_box = QCheckBox("Create a Windows restore point first")
        self.restore_box.setVisible(offer_restore_point)
        self.restore_box.setChecked(offer_restore_point)
        layout.addWidget(self.restore_box)

        self.note = QLineEdit()
        self.note.setPlaceholderText("Optional: tell the assistant why you're declining")
        layout.addWidget(self.note)

        buttons = QDialogButtonBox()
        run = buttons.addButton("Run command", QDialogButtonBox.ButtonRole.AcceptRole)
        run.setObjectName("PrimaryBtn")
        decline = buttons.addButton("Don't run", QDialogButtonBox.ButtonRole.RejectRole)
        decline.setDefault(True)
        decline.setFocus()
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def decision(self) -> Decision:
        if self.result() == QDialog.DialogCode.Accepted:
            return Decision(True, restore_point=self.restore_box.isVisible() and self.restore_box.isChecked())
        return Decision(False, note=self.note.text().strip())


class OllamaModelsWorker(QThread):
    """Lists downloaded Ollama models (and reads this PC's memory) without freezing the Settings page."""
    done = pyqtSignal(list, str)

    def __init__(self, base_url: str, parent=None, auto_start: bool = True):
        super().__init__(parent)
        self.base_url = base_url
        self.auto_start = auto_start
        self.sizes: dict[str, int] = {}
        self.vram_gb = None
        self.ram_gb = None

    def _read_hardware(self):
        try:
            from src.core.gpu_telemetry import gpu_memory_gb
            self.vram_gb = gpu_memory_gb()
        except Exception:
            self.vram_gb = None
        try:
            import psutil
            self.ram_gb = round(psutil.virtual_memory().total / 2 ** 30)
        except Exception:
            self.ram_gb = None

    def _list(self, url):
        from src.core.ai_providers import ollama_model_sizes
        self.sizes = ollama_model_sizes(url)
        return sorted(self.sizes)

    def run(self):
        from src.core.ai_providers import OLLAMA_DEFAULT_URL, start_ollama
        self._read_hardware()
        url = self.base_url or OLLAMA_DEFAULT_URL
        try:
            self.done.emit(self._list(url), "")
            return
        except Exception as error:  # not installed / not running / bad address
            problem = str(error) or type(error).__name__
        local = url.split("//")[-1].startswith(("localhost", "127.0.0.1"))
        if self.auto_start and local and start_ollama(url):
            try:
                self.done.emit(self._list(url), "")
                return
            except Exception as error:
                problem = str(error) or type(error).__name__
        self.done.emit([], problem)


class OllamaPullWorker(QThread):
    """Downloads a model through Ollama so people don't need a terminal."""
    progress = pyqtSignal(str)
    done = pyqtSignal(str, str)  # model, error ('' on success)

    def __init__(self, base_url: str, model: str, parent=None):
        super().__init__(parent)
        self.base_url, self.model = base_url, model
        self._stop = False

    def stop(self):
        self._stop = True

    def run(self):
        from src.core.ai_providers import OLLAMA_DEFAULT_URL, pull_ollama_model

        def report(status, done_bytes, total_bytes):
            if total_bytes:
                self.progress.emit(f"Downloading {self.model}: {done_bytes / 2 ** 30:.1f} of "
                                   f"{total_bytes / 2 ** 30:.1f} GB ({done_bytes * 100 // total_bytes}%)")
            elif status:
                self.progress.emit(f"{self.model}: {status}")

        try:
            pull_ollama_model(self.base_url or OLLAMA_DEFAULT_URL, self.model, report, lambda: self._stop)
            self.done.emit(self.model, "Download cancelled." if self._stop else "")
        except Exception as error:
            self.done.emit(self.model, str(error) or type(error).__name__)


class AssistantWorker(QThread):
    text = pyqtSignal(str)
    status = pyqtSignal(str)
    command_result = pyqtSignal(object, object)
    approval_needed = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, session: AssistantSession, message: str, parent=None):
        super().__init__(parent)
        self.session = session
        self.message = message
        self._decision_ready = threading.Event()
        self._decision = Decision(False)

    def provide_decision(self, decision: Decision):
        self._decision = decision
        self._decision_ready.set()

    def _approve(self, request: CommandRequest) -> Decision:
        self._decision_ready.clear()
        self.approval_needed.emit(request)
        while not self._decision_ready.wait(0.2):
            if self.isInterruptionRequested():
                return Decision(False, note="The user stopped the assistant.")
        return self._decision

    def run(self):
        callbacks = Callbacks(on_text=self.text.emit, on_status=self.status.emit,
                              on_command_result=self.command_result.emit, approve=self._approve)
        try:
            self.session.send(self.message, callbacks)
        except AssistantError as error:
            self.failed.emit(str(error))


class AIAssistantDialog(QDialog):
    """A chat-style console.  Claude explains the issue and proposes commands; the user approves each one."""

    def __init__(self, main_window):
        super().__init__(main_window)
        self.main_window = main_window
        self.setWindowTitle("Ghosty AI Assistant")
        self.resize(820, 640)
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        self.worker: AssistantWorker | None = None
        self.session: AssistantSession | None = None
        self._restore_point_made = False
        self._mid_reply = False
        self._last_context = ""
        self._pending_refresh = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(8)

        top = QHBoxLayout()
        self.title_label = QLabel("<b>AI Assistant</b>")
        top.addWidget(self.title_label, 1)
        self.status_label = QLabel("Ready.")
        self.status_label.setObjectName("MutedText")
        top.addWidget(self.status_label)
        layout.addLayout(top)

        self.privacy_label = QLabel()
        self.privacy_label.setObjectName("MutedText")
        self.privacy_label.setWordWrap(True)
        layout.addWidget(self.privacy_label)
        self.caution_label = QLabel("Free and local models make more mistakes than Claude. Read each command "
                                    "carefully before you allow it, and decline anything you're unsure about.")
        self.caution_label.setObjectName("WarningText")
        self.caution_label.setWordWrap(True)
        layout.addWidget(self.caution_label)

        self.transcript = QTextBrowser()
        self.transcript.setObjectName("LogText")
        self.transcript.setFont(MONO)
        self.transcript.setOpenExternalLinks(True)
        layout.addWidget(self.transcript, 1)

        row = QHBoxLayout()
        self.input = QLineEdit()
        self.input.setPlaceholderText("Describe the problem or ask a question, then press Enter…")
        self.input.setMinimumHeight(36)
        self.input.returnPressed.connect(self.send)
        row.addWidget(self.input, 1)
        self.send_button = QPushButton("Send")
        self.send_button.setObjectName("PrimaryBtn")
        self.send_button.setMinimumHeight(36)
        self.send_button.clicked.connect(self.send)
        row.addWidget(self.send_button)
        self.stop_button = QPushButton("Stop")
        self.stop_button.setMinimumHeight(36)
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self.stop)
        row.addWidget(self.stop_button)
        self.new_button = QPushButton("New conversation")
        self.new_button.setMinimumHeight(36)
        self.new_button.clicked.connect(self.new_conversation)
        row.addWidget(self.new_button)
        layout.addLayout(row)

        extra = QHBoxLayout()
        copy_button = QPushButton("Copy for Claude.ai")
        copy_button.setToolTip("Copy the issue and a ready-made prompt, to paste into claude.ai, Claude Code "
                               "or another chat app with your own subscription")
        copy_button.clicked.connect(self.copy_for_chat)
        extra.addWidget(copy_button)
        settings_button = QPushButton("AI settings…")
        settings_button.clicked.connect(self._open_settings)
        extra.addWidget(settings_button)
        extra.addStretch()
        layout.addLayout(extra)

        self.new_conversation()

    # ── transcript helpers ────────────────────────────────────────────────
    def _append_html(self, markup: str):
        self._mid_reply = False
        self.transcript.moveCursor(QTextCursor.MoveOperation.End)
        self.transcript.insertHtml(markup + "<br>")
        self.transcript.moveCursor(QTextCursor.MoveOperation.End)

    def _line(self, prefix: str, text: str, color: str = ""):
        style = f' style="color:{color}"' if color else ""
        body = html.escape(text).replace("\n", "<br>")
        self._append_html(f"<br><span{style}><b>{prefix}</b> {body}</span>")

    def _stream_text(self, text: str):
        if not self._mid_reply:
            self._append_html(f"<br><b>{html.escape(self._reply_name)} ›</b>")
            self._mid_reply = True
        self.transcript.moveCursor(QTextCursor.MoveOperation.End)
        self.transcript.insertPlainText(text)
        self.transcript.moveCursor(QTextCursor.MoveOperation.End)

    # ── public API ────────────────────────────────────────────────────────
    def new_conversation(self):
        if self.worker and self.worker.isRunning():
            return
        self._pending_refresh = False
        self._settings_note_shown = False
        provider, problem = build_provider(getattr(self.main_window, "_app_settings", {}) or {})
        self.session = AssistantSession(provider) if provider else None
        # Label replies with the AI actually in use: a local Ollama model is not Claude.
        self._reply_name = "Claude" if provider and "claude" in provider.label.casefold() else "AI"
        self._restore_point_made = False
        self.transcript.clear()
        if provider is None:
            self.title_label.setText("<b>AI Assistant</b> · not set up")
            self.privacy_label.setText("Every command needs your approval before it runs.")
            self.caution_label.hide()
            self._line("ghosty ›", problem + "\nYou can also use “Copy for Claude.ai” to paste the issue "
                                             "into a chat app you already use.", "#e0a040")
            return
        self.title_label.setText(f"<b>AI Assistant</b> · {html.escape(provider.label)}")
        where = ("This model runs on your PC, so nothing leaves your computer." if provider.local else
                 "The issue details you send, and the output of commands you approve, are sent to this "
                 "AI service to generate replies.")
        self.privacy_label.setText(where + " Every command needs your approval before it runs.")
        self.caution_label.setVisible(not provider.reliable)
        self._line("ghosty ›", "Ask me about any problem Ghosty Tools found, or describe what's wrong.")

    def refresh_provider(self):
        """Called when AI settings change: switch provider now unless a conversation is under way."""
        busy = self.worker is not None and self.worker.isRunning()
        if busy:
            self._pending_refresh = True
            return
        if self.session is not None and self.session.messages:
            self._note_settings_changed()
            return
        self._pending_refresh = False
        self.new_conversation()
        if self._last_context and self.session is not None:
            self.session.attach_context(self._last_context)
            self._line("ghosty ›", "The issue you picked is still attached to your next message.", "#7fa7ff")

    def _note_settings_changed(self):
        if not self._settings_note_shown:
            self._settings_note_shown = True
            self._line("ghosty ›", "Your AI settings changed. Click “New conversation” to switch to the new AI.",
                       "#7fa7ff")

    def ask_about(self, title: str, context: str, question: str | None = None):
        """Attach an issue (from an 'Ask AI' button) to the next message and suggest a question."""
        if self.worker and self.worker.isRunning():
            self._line("ghosty ›", "Wait for the current reply to finish, then try again.", "#e0a040")
            return
        if self.session is None or self.session.messages:
            self.new_conversation()
        self._last_context = context
        if self.session is not None:
            self.session.attach_context(context)
        self._line("ghosty ›", f"Attached issue: {title}\n{context}", "#7fa7ff")
        self.input.setText(question or "Can you explain this issue in plain English and help me fix it?")
        self.input.setFocus()
        self.input.selectAll()

    def send(self):
        text = self.input.text().strip()
        if not text or (self.worker and self.worker.isRunning()):
            return
        if self.session is None:
            self.new_conversation()  # settings may have changed since the window opened
            if self.session is None:
                return
            if self._last_context:
                self.session.attach_context(self._last_context)
        self.input.clear()
        self._line("you ›", text, "#9ad19a")
        self.worker = AssistantWorker(self.session, text, self)
        self.worker.text.connect(self._stream_text)
        self.worker.status.connect(self.status_label.setText)
        self.worker.command_result.connect(self._show_command_result)
        self.worker.approval_needed.connect(self._ask_approval)
        self.worker.failed.connect(lambda message: self._line("error ›", message, "#ff6b6b"))
        self.worker.finished.connect(self._worker_done)
        self._set_busy(True)
        self.worker.start()

    def copy_for_chat(self):
        QApplication.clipboard().setText(clipboard_prompt(self._last_context))
        self._line("ghosty ›", "Copied. Paste it into claude.ai, Claude Code or another chat app.", "#7fa7ff")

    def _open_settings(self):
        opener = getattr(self.main_window, "show_ai_settings", None)
        if opener:
            opener()

    def stop(self):
        if self.session:
            self.session.cancel()
        if self.worker:
            self.worker.requestInterruption()
        self.status_label.setText("Stopping…")

    # ── slots ─────────────────────────────────────────────────────────────
    def _set_busy(self, busy: bool):
        self.send_button.setEnabled(not busy)
        self.new_button.setEnabled(not busy)
        self.stop_button.setEnabled(busy)

    def _worker_done(self):
        self._set_busy(False)
        if self._pending_refresh:
            self._pending_refresh = False
            self._note_settings_changed()
        if self.status_label.text() in ("Thinking…", "Stopping…", "Running command…"):
            self.status_label.setText("Ready.")
        self.input.setFocus()

    def _ask_approval(self, request: CommandRequest):
        self._line("claude wants to run ›", request.command, "#e0a040")
        offer = (sys.platform == "win32" and request.changes_system and is_admin() and not self._restore_point_made)
        dialog = CommandApprovalDialog(request, offer, self)
        dialog.exec()
        decision = dialog.decision()
        if decision.restore_point:
            self._restore_point_made = True
        if decision.approved:
            self.main_window.log_activity(f"AI Assistant: approved command — {request.purpose[:80]}")
        if self.worker:
            self.worker.provide_decision(decision)

    def _show_command_result(self, request: CommandRequest, outcome: dict):
        if outcome.get("blocked"):
            self._line("blocked ›", f"Ghosty's safety policy stopped a command that {outcome['blocked']}.", "#ff6b6b")
            return
        if outcome.get("declined"):
            self._line("ghosty ›", "You declined that command. It was not run.", "#e0a040")
            return
        code = outcome.get("exit_code")
        output = (outcome.get("stdout") or "").strip()
        error = (outcome.get("stderr") or "").strip()
        shown = output[-3000:] if output else ""
        if error:
            shown += ("\n" if shown else "") + "[stderr] " + error[-1500:]
        self._line(f"output (exit {code}) ›", shown or "(no output)", "#a0a0a0")

    def closeEvent(self, event):  # noqa: N802 - Qt API
        if self.worker and self.worker.isRunning():
            self.stop()
            self.worker.wait(3000)
        super().closeEvent(event)
