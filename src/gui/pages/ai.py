"""AI Assistant settings window and Ask AI entry points."""

import os
import sys
from src.gui.dashboard import DashboardCard
from PyQt6.QtWidgets import QCheckBox, QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QStackedWidget, QVBoxLayout, QWidget
from PyQt6.QtCore import QTimer, Qt


class AiSettingsMixin:
    # ── AI Assistant ─────────────────────────────────────────────────────
    def _build_ai_summary_card(self):
        """Compact card on the Settings page; the full AI options live in their own window."""
        card = DashboardCard("AI ASSISTANT")
        note = QLabel("Get help from AI with problems Ghosty Tools finds. Nothing runs on your computer "
                      "until you approve it.")
        note.setWordWrap(True)
        note.setObjectName("MutedText")
        card.layout.addWidget(note)
        self._s_ai_summary = QLabel()
        self._s_ai_summary.setWordWrap(True)
        card.layout.addWidget(self._s_ai_summary)
        buttons = QHBoxLayout()
        settings_btn = QPushButton("AI settings…")
        settings_btn.setFixedHeight(36)
        settings_btn.clicked.connect(self.show_ai_settings)
        buttons.addWidget(settings_btn)
        open_btn = QPushButton("Open AI Assistant")
        open_btn.setObjectName("PrimaryBtn")
        open_btn.setFixedHeight(36)
        open_btn.clicked.connect(lambda: self.open_ai_assistant())
        buttons.addWidget(open_btn)
        buttons.addStretch()
        card.layout.addLayout(buttons)
        self._refresh_ai_summary()
        return card

    def _refresh_ai_summary(self):
        label = getattr(self, "_s_ai_summary", None)
        if label is None:
            return
        from src.core.ai_assistant import PROVIDER_CHOICES, load_api_key
        settings = self._app_settings
        choice = settings.get("ai_provider", "claude")
        name = dict(PROVIDER_CHOICES).get(choice, choice)
        if choice == "ollama":
            model = settings.get("ai_ollama_model", "")
            detail = f"model {model}" if model else "no model chosen yet"
            ready = bool(model)
        elif choice == "openai_compat":
            model, url = settings.get("ai_compat_model", ""), settings.get("ai_compat_url", "")
            detail = f"model {model}" if model and url else "service not set up yet"
            ready = bool(model and url)
        else:
            ready = bool(load_api_key() or os.environ.get("ANTHROPIC_API_KEY"))
            detail = "API key saved" if ready else "no API key saved yet"
        colour = "#3ecf6e" if ready else "#f5a623"
        label.setText(f'<span style="color:{colour}">●</span> Using <b>{name}</b> · {detail}')

    def _build_ai_settings_card(self):
        from src.core.ai_assistant import PROVIDER_CHOICES
        from src.core.ai_providers import COMPAT_PRESETS, OLLAMA_DEFAULT_URL, OLLAMA_DOWNLOAD_URL

        card = DashboardCard("AI ASSISTANT")
        note = QLabel("Get help from AI with problems Ghosty Tools finds. The AI can look into the issue and "
                      "suggest commands, but nothing runs on your computer until you approve it.")
        note.setWordWrap(True)
        note.setObjectName("MutedText")
        card.layout.addWidget(note)

        provider_form = QFormLayout()
        self._s_ai_provider = QComboBox()
        for key, label in PROVIDER_CHOICES:
            self._s_ai_provider.addItem(label, key)
        self._s_ai_provider.setCurrentIndex(max(0, self._s_ai_provider.findData(
            self._app_settings.get("ai_provider", "claude"))))
        self._s_ai_provider.currentIndexChanged.connect(self._on_ai_provider_changed)
        provider_form.addRow("AI provider:", self._s_ai_provider)
        card.layout.addLayout(provider_form)

        def muted(text):
            label = QLabel(text.replace("<a href=", '<a style="color:#b388ff" href='))
            label.setWordWrap(True)
            label.setObjectName("MutedText")
            label.setOpenExternalLinks(True)
            return label

        def key_row(name, placeholder):
            row = QHBoxLayout()
            field = QLineEdit()
            field.setEchoMode(QLineEdit.EchoMode.Password)
            field.setPlaceholderText(placeholder)
            field.returnPressed.connect(lambda: self._save_ai_key(name))
            row.addWidget(field, 1)
            save = QPushButton("Save key")
            save.clicked.connect(lambda: self._save_ai_key(name))
            row.addWidget(save)
            remove = QPushButton("Remove key")
            remove.clicked.connect(lambda: self._remove_ai_key(name))
            row.addWidget(remove)
            return row, field

        self._s_ai_pages = QStackedWidget()

        # Claude
        claude_page = QWidget()
        claude_layout = QVBoxLayout(claude_page)
        claude_layout.setContentsMargins(0, 0, 0, 0)
        claude_layout.addWidget(muted(
            "The most capable option. Uses your own Anthropic API key — create one in the Claude Console at "
            "platform.claude.com. Usage is billed to that account; a Claude Pro or Max subscription can't be "
            "used here. Issue details and approved command output are sent to Anthropic."))
        self._s_ai_status = muted("")
        claude_layout.addWidget(self._s_ai_status)
        row, self._s_ai_key = key_row("claude", "Paste your Anthropic API key (sk-ant-…)")
        claude_layout.addLayout(row)
        self._s_ai_pages.addWidget(claude_page)

        # Ollama
        ollama_page = QWidget()
        ollama_layout = QVBoxLayout(ollama_page)
        ollama_layout.setContentsMargins(0, 0, 0, 0)
        ollama_layout.addWidget(muted(
            "Free. Runs an AI model on this PC with Ollama, so nothing leaves your computer. Local models "
            "make more mistakes than Claude, so read each command before approving it."))
        self._s_ollama_status = muted("")
        ollama_layout.addWidget(self._s_ollama_status)
        ollama_form = QFormLayout()
        self._s_ollama_url = QLineEdit(self._app_settings.get("ai_ollama_url") or OLLAMA_DEFAULT_URL)
        self._s_ollama_url.editingFinished.connect(self._save_ai_settings)
        ollama_form.addRow("Ollama address:", self._s_ollama_url)
        model_row = QHBoxLayout()
        self._s_ollama_model = QComboBox()
        self._s_ollama_model.setEditable(True)
        self._s_ollama_model.setMinimumWidth(220)
        saved_model = self._app_settings.get("ai_ollama_model", "")
        if saved_model:
            self._s_ollama_model.addItem(saved_model)
        self._s_ollama_model.setCurrentText(saved_model)
        self._s_ollama_model.activated.connect(lambda _index: self._save_ai_settings())
        self._s_ollama_model.lineEdit().editingFinished.connect(self._save_ai_settings)
        self._s_ollama_model.currentTextChanged.connect(lambda _text: self._update_ollama_fit())
        model_row.addWidget(self._s_ollama_model, 1)
        refresh = QPushButton("Refresh models")
        refresh.clicked.connect(self._refresh_ollama_models)
        model_row.addWidget(refresh)
        ollama_form.addRow("Model:", model_row)
        ollama_layout.addLayout(ollama_form)
        self._s_ollama_fit = muted("")
        self._s_ollama_fit.setStyleSheet("color:#f5a623;")
        self._s_ollama_fit.hide()
        ollama_layout.addWidget(self._s_ollama_fit)
        advice_row = QHBoxLayout()
        self._s_ollama_advice = muted("")
        advice_row.addWidget(self._s_ollama_advice, 1)
        self._s_ollama_pull_btn = QPushButton("Download")
        self._s_ollama_pull_btn.hide()
        self._s_ollama_pull_btn.clicked.connect(self._pull_recommended_model)
        advice_row.addWidget(self._s_ollama_pull_btn, 0, Qt.AlignmentFlag.AlignTop)
        ollama_layout.addLayout(advice_row)
        ollama_layout.addWidget(muted(
            f'<a href="{OLLAMA_DOWNLOAD_URL}">Download Ollama</a> · Other models can be downloaded from a '
            'terminal with <code>ollama pull &lt;name&gt;</code>, then click Refresh models.'))
        self._s_ai_pages.addWidget(ollama_page)

        # OpenAI-compatible services
        compat_page = QWidget()
        compat_layout = QVBoxLayout(compat_page)
        compat_layout.setContentsMargins(0, 0, 0, 0)
        compat_layout.addWidget(muted(
            "Any service with an OpenAI-compatible API, such as Groq, OpenRouter or Google Gemini. Several have "
            "free tiers with low rate limits, and some free tiers may use what you send to improve their "
            "models — check the service's terms. Local servers such as LM Studio also work."))
        compat_form = QFormLayout()
        self._s_compat_preset = QComboBox()
        self._s_compat_preset.addItem("Choose a service…", "")
        for name, url in COMPAT_PRESETS.items():
            self._s_compat_preset.addItem(name, url)
        self._s_compat_preset.activated.connect(self._apply_compat_preset)
        compat_form.addRow("Preset:", self._s_compat_preset)
        self._s_compat_url = QLineEdit(self._app_settings.get("ai_compat_url", ""))
        self._s_compat_url.setPlaceholderText("https://…/v1")
        self._s_compat_url.editingFinished.connect(self._save_ai_settings)
        compat_form.addRow("Service address:", self._s_compat_url)
        self._s_compat_model = QLineEdit(self._app_settings.get("ai_compat_model", ""))
        self._s_compat_model.setPlaceholderText("Model name exactly as the service lists it")
        self._s_compat_model.editingFinished.connect(self._save_ai_settings)
        compat_form.addRow("Model:", self._s_compat_model)
        compat_layout.addLayout(compat_form)
        self._s_compat_status = muted("")
        compat_layout.addWidget(self._s_compat_status)
        row, self._s_compat_key = key_row("compat", "Paste the service's API key (leave empty for local servers)")
        compat_layout.addLayout(row)
        self._s_ai_pages.addWidget(compat_page)

        card.layout.addWidget(self._s_ai_pages)

        self._s_ai_buttons = QCheckBox("Show “Ask AI” buttons on security findings and maintenance results")
        self._s_ai_buttons.setChecked(self._app_settings.get("ai_ask_buttons", True))
        self._s_ai_buttons.stateChanged.connect(self._save_ai_settings)
        card.layout.addWidget(self._s_ai_buttons)

        self._s_ai_pages.setCurrentIndex(self._s_ai_provider.currentIndex())
        self._refresh_ai_status()
        if self._s_ai_provider.currentData() == "ollama":
            QTimer.singleShot(0, self._refresh_ollama_models)
        return card

    def _on_ai_provider_changed(self, index):
        self._s_ai_pages.setCurrentIndex(index)
        self._save_ai_settings()
        if self._s_ai_provider.currentData() == "ollama":
            self._refresh_ollama_models()

    def _apply_compat_preset(self, index):
        url = self._s_compat_preset.itemData(index)
        if url:
            self._s_compat_url.setText(url)
            self._save_ai_settings()

    def _refresh_ollama_models(self):
        from src.gui.ai_assistant import OllamaModelsWorker
        if getattr(self, "_ollama_models_worker", None) and self._ollama_models_worker.isRunning():
            return
        self._s_ollama_status.setText("Looking for Ollama…")
        self._ollama_models_worker = OllamaModelsWorker(self._s_ollama_url.text().strip(), self)
        self._ollama_models_worker.done.connect(self._on_ollama_models)
        self._ollama_models_worker.start()

    def _on_ollama_models(self, models, error):
        from src.core.ai_providers import OLLAMA_DOWNLOAD_URL, find_ollama_app, pick_ollama_model
        worker = getattr(self, "_ollama_models_worker", None)
        self._ollama_sizes = dict(getattr(worker, "sizes", {}) or {})
        self._ollama_hardware = (getattr(worker, "vram_gb", None), getattr(worker, "ram_gb", None))
        self._show_ollama_advice(models, running=not error)
        if error:
            if find_ollama_app():
                self._s_ollama_status.setText(
                    "Ollama is installed but Ghosty couldn't start it. Open Ollama from the Start menu, wait a few "
                    "seconds, then click Refresh models.")
            else:
                self._s_ollama_status.setText(
                    f'Ollama isn\'t installed. <a style="color:#b388ff" href="{OLLAMA_DOWNLOAD_URL}">Download '
                    'Ollama</a>, install it, '
                    "then click Refresh models.")
            return
        typed = self._s_ollama_model.currentText().strip()
        current = pick_ollama_model(typed, models, getattr(self, "_ollama_recommended", None))
        self._s_ollama_model.blockSignals(True)
        self._s_ollama_model.clear()
        self._s_ollama_model.addItems(models)
        self._s_ollama_model.setCurrentText(current)
        self._s_ollama_model.blockSignals(False)
        self._save_ai_settings()
        if models:
            note = (f" “{typed}” isn't a downloaded model, so Ghosty switched to {current}."
                    if typed and typed != current else "")
            count = f"{len(models)} model downloaded" if len(models) == 1 else f"{len(models)} models downloaded"
            self._s_ollama_status.setText(f"Ollama is running · {count}.{note}")
        else:
            self._s_ollama_status.setText("Ollama is running but no models are downloaded yet. Open a terminal "
                                          "and run <code>ollama pull qwen3:8b</code>, then click Refresh models.")

    def _show_ollama_advice(self, models, running=True):
        from src.core.ai_providers import recommend_ollama_model
        vram, ram = getattr(self, "_ollama_hardware", (None, None))
        model, reason = recommend_ollama_model(vram, ram)
        self._ollama_recommended = model
        pulling = getattr(self, "_ollama_pull_worker", None)
        if pulling is not None and pulling.isRunning():
            return
        if model is None:
            self._s_ollama_advice.setText(f"<b>Local AI isn't a good fit here:</b> {reason}.")
            self._s_ollama_pull_btn.hide()
        elif model in models:
            self._s_ollama_advice.setText(f"<b>Recommended for this PC:</b> {model} — {reason}. It's downloaded.")
            self._s_ollama_pull_btn.hide()
        else:
            self._s_ollama_advice.setText(f"<b>Recommended for this PC:</b> {model} — {reason}.")
            self._s_ollama_pull_btn.setText(f"Download {model}")
            self._s_ollama_pull_btn.setVisible(running)
        self._update_ollama_fit()

    def _update_ollama_fit(self):
        label = getattr(self, "_s_ollama_fit", None)
        if label is None:
            return
        from src.core.ai_providers import model_fit_warning
        vram, ram = getattr(self, "_ollama_hardware", (None, None))
        size = getattr(self, "_ollama_sizes", {}).get(self._s_ollama_model.currentText().strip(), 0)
        warning = model_fit_warning(size, vram, ram)
        label.setText(warning)
        label.setVisible(bool(warning))

    def _pull_recommended_model(self):
        from src.gui.ai_assistant import OllamaPullWorker
        model = getattr(self, "_ollama_recommended", None)
        if not model:
            return
        self._s_ollama_pull_btn.setEnabled(False)
        self._s_ollama_advice.setText(f"Starting download of {model}…")
        worker = OllamaPullWorker(self._s_ollama_url.text().strip(), model, self)
        worker.progress.connect(self._s_ollama_advice.setText)
        worker.done.connect(self._on_model_pulled)
        self._ollama_pull_worker = worker
        worker.start()
        self.log_activity(f"AI Assistant: downloading Ollama model {model}")

    def _on_model_pulled(self, model, error):
        self._s_ollama_pull_btn.setEnabled(True)
        if error:
            self._s_ollama_advice.setText(f"The download didn't finish: {error}")
            return
        self.log_activity(f"AI Assistant: downloaded Ollama model {model}")
        self._s_ollama_model.setCurrentText(model)  # select it; the refresh keeps it because it's installed now
        self._save_ai_settings()
        self._refresh_ollama_models()

    def _refresh_ai_status(self):
        from src.core.ai_assistant import load_api_key, mask_key
        storage = "encrypted for your Windows account" if sys.platform == "win32" else "readable only by your user"
        key = load_api_key()
        if key:
            self._s_ai_status.setText(f"Key saved: {mask_key(key)} ({storage}).")
        elif os.environ.get("ANTHROPIC_API_KEY"):
            self._s_ai_status.setText("No key saved here; the ANTHROPIC_API_KEY environment variable will be used.")
        else:
            self._s_ai_status.setText("No API key saved yet.")
        compat_key = load_api_key(name="compat")
        self._s_compat_status.setText(f"Key saved: {mask_key(compat_key)} ({storage})." if compat_key
                                      else "No key saved (fine for local servers).")

    def _save_ai_key(self, name="claude"):
        from src.core.ai_assistant import save_api_key
        field = self._s_ai_key if name == "claude" else self._s_compat_key
        key = field.text().strip()
        if not key:
            return
        if name == "claude" and not key.startswith("sk-ant-"):
            reply = QMessageBox.question(self, "AI Assistant",
                                         "That doesn't look like an Anthropic API key (they start with “sk-ant-”). "
                                         "Save it anyway?")
            if reply != QMessageBox.StandardButton.Yes:
                return
        try:
            save_api_key(key, name=name)
        except Exception as error:
            QMessageBox.warning(self, "AI Assistant", f"The key could not be saved: {error}")
            return
        field.clear()
        self._refresh_ai_status()
        self._ai_settings_changed()
        self.log_activity("AI Assistant: API key saved")

    def _remove_ai_key(self, name="claude"):
        from src.core.ai_assistant import clear_api_key
        clear_api_key(name=name)
        self._refresh_ai_status()
        self._ai_settings_changed()
        self.log_activity("AI Assistant: API key removed")

    def _save_ai_settings(self):
        self._app_settings["ai_provider"] = self._s_ai_provider.currentData()
        self._app_settings["ai_ollama_url"] = self._s_ollama_url.text().strip()
        self._app_settings["ai_ollama_model"] = self._s_ollama_model.currentText().strip()
        self._app_settings["ai_compat_url"] = self._s_compat_url.text().strip()
        self._app_settings["ai_compat_model"] = self._s_compat_model.text().strip()
        self._app_settings["ai_ask_buttons"] = self._s_ai_buttons.isChecked()
        self._save_json(self.settings_path, self._app_settings)
        self._ai_settings_changed()

    def _ai_settings_changed(self):
        self._apply_ai_button_visibility()
        self._refresh_ai_summary()
        dialog = getattr(self, "_ai_assistant", None)
        if dialog is not None:
            dialog.refresh_provider()

    def show_ai_settings(self):
        """Open the AI Assistant settings window (built on first use)."""
        dialog = getattr(self, "_ai_settings_dialog", None)
        if dialog is None:
            dialog = QDialog(self)
            dialog.setWindowTitle("AI Assistant settings")
            dialog.setMinimumWidth(640)
            layout = QVBoxLayout(dialog)
            layout.setContentsMargins(16, 16, 16, 16)
            layout.addWidget(self._build_ai_settings_card())
            buttons = QHBoxLayout()
            buttons.addStretch()
            open_btn = QPushButton("Open AI Assistant")
            open_btn.setObjectName("PrimaryBtn")
            open_btn.clicked.connect(lambda: (dialog.close(), self.open_ai_assistant()))
            buttons.addWidget(open_btn)
            close_btn = QPushButton("Done")
            close_btn.clicked.connect(dialog.close)
            buttons.addWidget(close_btn)
            layout.addLayout(buttons)
            self._ai_settings_dialog = dialog
        elif self._s_ai_provider.currentData() == "ollama":
            self._refresh_ollama_models()
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()


    def ai_buttons_enabled(self) -> bool:
        return bool(self._app_settings.get("ai_ask_buttons", True))

    def _apply_ai_button_visibility(self):
        if getattr(self, "security_details", None) is not None:
            self._show_security_details()

    def open_ai_assistant(self, title=None, context=None, question=None):
        from src.gui.ai_assistant import AIAssistantDialog
        if getattr(self, "_ai_assistant", None) is None:
            self._ai_assistant = AIAssistantDialog(self)
        dialog = self._ai_assistant
        if title and context:
            dialog.ask_about(title, context, question)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _ask_ai_about_security(self):
        item = self.security_list.currentItem()
        finding = item.data(Qt.ItemDataRole.UserRole + 1) if item else None
        if not finding:
            QMessageBox.information(self, "Ask AI", "Select a scan result first.")
            return
        from src.core.ai_assistant import finding_context
        self.open_ai_assistant(finding.get("name", "Security finding"), finding_context(finding))
