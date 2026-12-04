"""AI troubleshooting assistant.

The model comes from ``ai_providers``: Claude (the user's own Anthropic API key), a free local
model through Ollama, or any OpenAI-compatible service.  The assistant sees the issue
Ghosty Tools found (a security finding, a maintenance result, ...) and can
propose shell commands through a single ``run_command`` tool.  **Nothing runs
without the user's approval**: every command goes through the ``approve``
callback first, and a declined command is reported back to Claude as declined.

Qt-free so the conversation loop can be tested without a GUI.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from src.core.ai_providers import (ClaudeProvider, OLLAMA_DEFAULT_URL, OllamaProvider, OpenAICompatProvider,
                                   Provider, ProviderError, ToolResult, echoable_content)

logger = logging.getLogger(__name__)

COMMAND_TIMEOUT_SEC = 180
MAX_OUTPUT_CHARS = 30000
KEY_FILE_NAME = "ai_assistant.key"
KEY_FILES = {"claude": KEY_FILE_NAME, "compat": "ai_compat.key"}

PROVIDER_CHOICES = (("claude", "Claude (Anthropic API key)"),
                    ("ollama", "Local AI with Ollama (free)"),
                    ("openai_compat", "Other online service (OpenAI-compatible)"))

# Commands that are never run, even when approved.  Approval dialogs are easy to click
# through; these would destroy data or leave the PC unbootable.
BLOCKED_PATTERNS = [
    (r"\bformat-volume\b|\bformat(\.com)?\s+[a-z]:", "formats a drive"),
    (r"\bdiskpart\b", "edits disk partitions"),
    (r"\bclear-disk\b|\binitialize-disk\b|\bremove-partition\b", "wipes or repartitions a disk"),
    (r"\bcipher\b[^\n]*\s/w", "wipes free disk space"),
    (r"\bbcdedit\b[^\n]*/(delete|set\s+\{?default\}?\s+(path|device))", "changes the Windows boot configuration"),
    (r"\bvssadmin\b[^\n]*delete\s+shadows|\bwmic\b[^\n]*shadowcopy\s+delete", "deletes System Restore / shadow copies"),
    (r"\brm\s+(-[a-z]*r[a-z]*f|-[a-z]*f[a-z]*r)[a-z]*\s+(--no-preserve-root\s+)?/(\s|$|\*)", "deletes the whole file system"),
    (r"\bmkfs(\.\w+)?\b|\bdd\b[^\n]*\bof=/dev/", "overwrites a disk"),
    (r"remove-item[^\n]*[\"']?[a-z]:\\(windows|users|program files)[\\\"' ]*(\s|$)[^\n]*-recurse"
     r"|remove-item[^\n]*-recurse[^\n]*[\"']?[a-z]:\\(windows|users|program files)[\"'\\]*(\s|;|$)",
     "deletes a core system or user folder"),
    (r"\b(rd|rmdir)\b[^\n]*/s[^\n]*[a-z]:\\(windows|users)\b", "deletes a core system or user folder"),
    (r"\breg(\.exe)?\s+delete\s+\"?hk(lm|ey_local_machine)\\(system|software)\"?\s*(/f)?\s*$", "deletes an entire registry hive"),
]

SYSTEM_PROMPT = """You are Ghosty Assistant, the troubleshooting helper built into Ghosty Tools, a PC maintenance \
and security app. You are talking to the owner of this computer, who is usually not technical.

Your job: help them understand the issue Ghosty Tools found and, if they want, fix it.

How to work:
- Explain things in short, plain English. Avoid jargon; when you must use a technical term, explain it.
- Answer the question you were asked straight away. When the user wants advice, give concrete \nrecommendations in this reply; never end by asking whether they want you to proceed.
- In-game graphics settings live inside the game, not in Windows. For a game performance report, list \nthe exact settings to change in the game's menus and the value to pick, based on the hardware and findings \ngiven, without running any commands. Never contradict Ghosty's findings and tips: if the graphics card runs \nhot, the first fix is a frame-rate cap near the monitor's refresh rate (or VSync on), so never suggest turning \nVSync or a frame limiter off for a heat problem.
- Use the run_command tool to inspect the system before deciding on a fix. Prefer read-only checks first.
- Every command you request is shown to the user, who must approve it before it runs. Make the `purpose` \
field a one-sentence plain-English explanation they can judge. Set `changes_system` to true for anything \
that modifies settings, files, services, the registry, installed software or network configuration, and \
give an `undo` command or instructions whenever a change can be reversed.
- Make one change at a time, then verify it worked before moving on.
- If the user declines a command, respect that. Offer an alternative or manual steps instead of asking again.
- Prefer the smallest, most reversible fix. Never turn off security protections (antivirus, firewall, UAC, \
updates) unless the user explicitly asks and you have explained the risk.
- Never delete personal files, wipe disks, change boot settings or remove restore points.
- Commands that need administrator rights fail when Ghosty Tools is not elevated; say so and tell the user \
to click "Elevate to administrator" in Ghosty Tools if a fix needs it.
- When the issue is resolved, or cannot be fixed safely from here, say so clearly and summarise what changed."""

RUN_COMMAND_TOOL = {
    "name": "run_command",
    "description": (
        "Run one command on the user's computer after they approve it. On Windows this is PowerShell "
        "(powershell.exe -NoProfile); on Linux and macOS it is /bin/sh. Returns the exit code, stdout and "
        "stderr, or a note that the user declined. Use for both read-only checks and fixes."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "command": {"type": "string", "description": "The exact command to run."},
            "purpose": {"type": "string",
                        "description": "One plain-English sentence telling the user what this does and why."},
            "changes_system": {"type": "boolean",
                               "description": "True if the command modifies anything; false for read-only checks."},
            "needs_admin": {"type": "boolean", "description": "True if the command needs administrator/root rights."},
            "undo": {"type": "string",
                     "description": "How to reverse the change (a command or short instructions). Empty for read-only."},
        },
        "required": ["command", "purpose", "changes_system", "needs_admin", "undo"],
    },
}


# ── API key storage ────────────────────────────────────────────────────────

def _key_path(config_dir: str | None = None, name: str = "claude") -> Path:
    if config_dir is None:
        from src.utils.helpers import get_config_dir
        config_dir = get_config_dir()
    return Path(config_dir) / KEY_FILES[name]


def _protect(data: bytes, decrypt: bool = False) -> bytes:
    """Encrypt with Windows DPAPI (tied to this Windows user); other platforms rely on file permissions."""
    if sys.platform != "win32":
        return data
    from src.core.recovery.store import dpapi
    return dpapi(data, decrypt=decrypt)


def save_api_key(key: str, config_dir: str | None = None, name: str = "claude") -> None:
    key = key.strip()
    if not key:
        raise ValueError("The API key is empty.")
    path = _key_path(config_dir, name)
    path.write_bytes(base64.b64encode(_protect(key.encode("utf-8"))))
    if sys.platform != "win32":
        os.chmod(path, 0o600)


def load_api_key(config_dir: str | None = None, name: str = "claude") -> str | None:
    path = _key_path(config_dir, name)
    if not path.exists():
        return None
    try:
        return _protect(base64.b64decode(path.read_bytes()), decrypt=True).decode("utf-8").strip() or None
    except Exception as error:  # corrupt file, or encrypted by a different Windows user
        logger.warning("Stored AI assistant key could not be read: %s", type(error).__name__)
        return None


def clear_api_key(config_dir: str | None = None, name: str = "claude") -> None:
    try:
        _key_path(config_dir, name).unlink()
    except FileNotFoundError:
        pass


def mask_key(key: str | None) -> str:
    if not key:
        return ""
    return key[:7] + "…" + key[-4:] if len(key) > 14 else "…" + key[-4:]


# ── Issue context ──────────────────────────────────────────────────────────

def environment_context(admin: bool | None = None) -> str:
    import platform
    if admin is None:
        try:
            from src.utils.helpers import is_admin
            admin = bool(is_admin())
        except Exception:
            admin = False
    return (f"Operating system: {platform.system()} {platform.release()} ({platform.version()})\n"
            f"Ghosty Tools running as administrator: {'yes' if admin else 'no'}")


def finding_context(finding: dict) -> str:
    """Describe a security finding (``Finding.data()``) for the assistant."""
    lines = [f"Security finding: {finding.get('name', 'Unknown')}",
             f"Severity: {finding.get('severity', 'Unknown')} (status: {finding.get('status', 'issue')})"]
    for label, key in (("What was detected", "detected"), ("Explanation", "explanation"),
                       ("Why it matters", "why_it_matters"), ("Ghosty's recommendation", "recommendation"),
                       ("Ghosty's built-in fix", "proposed_change"), ("Side effects of that fix", "consequences")):
        value = (finding.get(key) or "").strip()
        if value:
            lines.append(f"{label}: {value}")
    return "\n".join(lines)


def maintenance_context(summary: dict) -> str:
    """Describe a maintenance run summary for the assistant: the plain-English report plus failed steps."""
    from src.core.friendly_report import friendly_text
    lines = ["Maintenance run results:", friendly_text(summary).strip()]
    problems = [row for row in summary.get("results", [])
                if row.get("status") not in ("Succeeded", "Skipped", "Not applicable")]
    if problems:
        lines.append("\nSteps that did not succeed (technical detail):")
        for row in problems:
            detail = (row.get("detail") or "").strip()
            lines.append(f"- {row.get('title') or row.get('id')}: {row.get('status')}"
                         + (f" - {detail[:1500]}" if detail else ""))
    return "\n".join(lines)


# ── Command execution ──────────────────────────────────────────────────────

def blocked_reason(command: str) -> str | None:
    lowered = command.lower()
    for pattern, reason in BLOCKED_PATTERNS:
        if re.search(pattern, lowered):
            return reason
    return None


def run_shell(command: str, timeout: int = COMMAND_TIMEOUT_SEC) -> dict:
    if sys.platform == "win32":
        argv = ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                "-Command", command]
        extra = {"creationflags": 0x08000000}
    else:
        argv = ["/bin/sh", "-c", command]
        extra = {}
    try:
        result = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                timeout=timeout, stdin=subprocess.DEVNULL, **extra)
        return {"exit_code": result.returncode, "stdout": result.stdout, "stderr": result.stderr}
    except subprocess.TimeoutExpired as error:
        return {"exit_code": None, "stdout": error.stdout or "", "stderr":
                f"The command was stopped after {timeout} seconds. It may have partly run."}
    except OSError as error:
        return {"exit_code": None, "stdout": "", "stderr": f"The command could not be started: {error}"}


def _clip(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    text = text or ""
    if len(text) <= limit:
        return text
    half = limit // 2
    return f"{text[:half]}\n\n[... {len(text) - limit} characters omitted ...]\n\n{text[-half:]}"


def format_result(result: dict, limit: int = MAX_OUTPUT_CHARS) -> str:
    return json.dumps({"exit_code": result.get("exit_code"), "stdout": _clip(result.get("stdout", ""), limit),
                       "stderr": _clip(result.get("stderr", ""), max(limit // 3, 1000))}, ensure_ascii=False)


def create_restore_point(description: str = "Before Ghosty AI Assistant change") -> tuple[bool, str]:
    """Windows System Restore checkpoint.  Needs admin; Windows allows one per 24 hours by default."""
    if sys.platform != "win32":
        return False, "System Restore is only available on Windows."
    safe = description.replace("'", "''")
    result = run_shell(f"Checkpoint-Computer -Description '{safe}' -RestorePointType MODIFY_SETTINGS "
                       "-ErrorAction Stop; 'ok'", timeout=300)
    if result.get("exit_code") == 0:
        return True, "Restore point created (Windows skips it if one was made in the last 24 hours)."
    return False, (result.get("stderr") or "Restore point could not be created.").strip()[:500]


# ── Conversation loop ──────────────────────────────────────────────────────

@dataclass
class CommandRequest:
    command: str
    purpose: str
    changes_system: bool
    needs_admin: bool
    undo: str = ""
    blocked: str | None = None


@dataclass
class Decision:
    approved: bool
    restore_point: bool = False
    note: str = ""


@dataclass
class Callbacks:
    on_text: Callable[[str], None] = lambda text: None
    on_status: Callable[[str], None] = lambda text: None
    on_command_result: Callable[[CommandRequest, dict], None] = lambda request, result: None
    approve: Callable[[CommandRequest], Decision] = lambda request: Decision(False)


class AssistantError(Exception):
    """A user-presentable failure (bad key, network, rate limit...)."""


def parse_request(args) -> CommandRequest | None:
    if not isinstance(args, dict):
        return None
    command, purpose = args.get("command"), args.get("purpose")
    if not isinstance(command, str) or not command.strip() or not isinstance(purpose, str):
        return None
    changes, admin = args.get("changes_system"), args.get("needs_admin")
    # Small models sometimes send "true"/"false" strings; anything unclear counts as a change.
    if isinstance(changes, str):
        changes = changes.strip().lower() != "false"
    if isinstance(admin, str):
        admin = admin.strip().lower() == "true"
    if not isinstance(changes, bool):
        changes = True
    if not isinstance(admin, bool):
        admin = False
    undo = args.get("undo") if isinstance(args.get("undo"), str) else ""
    request = CommandRequest(command.strip(), purpose.strip(), changes, admin, undo.strip())
    request.blocked = blocked_reason(request.command)
    return request


class AssistantSession:
    """One conversation with one provider.  ``send`` is blocking; run it on a worker thread."""

    def __init__(self, provider: Provider, *, runner: Callable[[str], dict] = run_shell,
                 restore_point: Callable[[], tuple[bool, str]] = create_restore_point):
        self.provider = provider
        provider.configure(SYSTEM_PROMPT, RUN_COMMAND_TOOL)
        self._runner = runner
        self._restore_point = restore_point
        self.pending_context: str = ""
        self._started = False
        self._cancel = threading.Event()
        self._lock = threading.Lock()

    @property
    def messages(self) -> list:
        return self.provider.messages

    # Context attached to the next user message (e.g. the finding the user clicked "Ask AI" on).
    def attach_context(self, context: str) -> None:
        self.pending_context = context.strip()

    def cancel(self) -> None:
        self._cancel.set()

    def reset(self) -> None:
        self.provider.reset()
        self.pending_context = ""
        self._started = False

    def send(self, text: str, callbacks: Callbacks) -> None:
        with self._lock:
            self._cancel.clear()
            parts = []
            if not self._started:
                parts.append("About this computer:\n" + environment_context())
                self._started = True
            if self.pending_context:
                parts.append("Issue found by Ghosty Tools:\n" + self.pending_context)
                self.pending_context = ""
            parts.append(text.strip())
            self.provider.add_user("\n\n".join(parts))
            try:
                self._loop(callbacks)
            except (AssistantError, ProviderError) as error:
                raise AssistantError(str(error)) from error
            except Exception as error:
                logger.warning("AI assistant request failed: %s", error)
                raise AssistantError(self.provider.describe_error(error)) from error

    def _loop(self, callbacks: Callbacks) -> None:
        while not self._cancel.is_set():
            callbacks.on_status("Thinking…")
            turn = self.provider.stream_turn(callbacks.on_text, callbacks.on_status, self._cancel.is_set)
            if turn.stop == "cancelled":
                # The partial turn is not kept.  History ends on a user turn; the next message joins it.
                callbacks.on_status("Stopped.")
                return
            if turn.stop == "refusal":
                callbacks.on_text("\n\n[The AI declined to continue with this request. "
                                  "Try rephrasing, or start a new conversation.]")
                callbacks.on_status("Declined.")
                return
            if turn.stop == "pause":
                continue
            if not turn.tool_calls:
                if turn.stop == "max_tokens":
                    callbacks.on_text("\n\n[The reply hit its length limit.]")
                callbacks.on_status("Ready.")
                return
            if turn.stop == "max_tokens":
                # A truncated tool input can parse as a valid-looking partial object; never run it.
                self.provider.add_tool_results([
                    ToolResult(call.id, call.name, "Command was cut off by the length limit and was not run.", True)
                    for call in turn.tool_calls])
                continue
            self.provider.add_tool_results([self._handle_tool(call, callbacks) for call in turn.tool_calls])
        callbacks.on_status("Stopped.")

    def _handle_tool(self, call, callbacks: Callbacks) -> ToolResult:
        def result(content: str, error: bool = False) -> ToolResult:
            return ToolResult(call.id, call.name, content, error)

        if call.name != "run_command":
            return result(f"Unknown tool: {call.name}. The only tool is run_command.", error=True)
        request = parse_request(call.arguments)
        if request is None:
            return result("Invalid run_command input. Send a JSON object with command, purpose, changes_system, "
                          "needs_admin and undo. Received: " + json.dumps(call.arguments, default=str)[:500],
                          error=True)
        if request.blocked:
            logger.warning("AI assistant command blocked (%s): %s", request.blocked, request.command)
            callbacks.on_command_result(request, {"blocked": request.blocked})
            return result(f"Ghosty Tools' safety policy blocks commands that {request.blocked}. "
                          "It was not run and the user was not asked. Suggest a safer approach.", error=True)
        if self._cancel.is_set():
            return result("The user stopped the assistant before this command ran.", error=True)

        callbacks.on_status("Waiting for your approval…")
        decision = callbacks.approve(request)
        if not decision.approved:
            logger.info("AI assistant command declined by user: %s", request.command)
            callbacks.on_command_result(request, {"declined": True})
            note = f" Their note: {decision.note}" if decision.note else ""
            return result("The user declined to run this command." + note, error=True)

        prefix = ""
        if decision.restore_point:
            callbacks.on_status("Creating a restore point…")
            ok, message = self._restore_point()
            prefix = f"[Restore point: {message}]\n"
            if not ok:
                logger.warning("Restore point before AI change failed: %s", message)

        callbacks.on_status("Running command…")
        logger.info("AI assistant (%s) running approved command (changes_system=%s): %s",
                    self.provider.key, request.changes_system, request.command)
        outcome = self._runner(request.command)
        logger.info("AI assistant command finished with exit code %s", outcome.get("exit_code"))
        callbacks.on_command_result(request, outcome)
        return result(prefix + format_result(outcome, self.provider.max_output_chars),
                      error=outcome.get("exit_code") not in (0,))


# ── Provider selection & copy-paste fallback ──────────────────────────────

def build_provider(settings: dict, config_dir: str | None = None) -> tuple[Provider | None, str]:
    """Provider from the user's settings, or ``(None, reason)`` when it isn't set up yet."""
    choice = settings.get("ai_provider", "claude")
    if choice == "ollama":
        model = (settings.get("ai_ollama_model") or "").strip()
        if not model:
            return None, "Choose an Ollama model in Settings → AI Assistant."
        return OllamaProvider(settings.get("ai_ollama_url") or OLLAMA_DEFAULT_URL, model), ""
    if choice == "openai_compat":
        url = (settings.get("ai_compat_url") or "").strip()
        model = (settings.get("ai_compat_model") or "").strip()
        if not url or not model:
            return None, "Enter the service address and model name in Settings → AI Assistant."
        return OpenAICompatProvider(url, load_api_key(config_dir, "compat"), model), ""
    key = load_api_key(config_dir)
    if not key and not os.environ.get("ANTHROPIC_API_KEY"):
        return None, ("No Anthropic API key is saved. Add one in Settings → AI Assistant, or switch to a "
                      "free option there.")
    return ClaudeProvider(key), ""


def clipboard_prompt(context: str = "") -> str:
    """A ready-to-paste prompt for claude.ai / Claude Code / any chat app (uses the person's own subscription)."""
    parts = ["I'm using a PC maintenance app called Ghosty Tools and need help with a problem it found. "
             "Please explain it in plain English and walk me through fixing it safely, one step at a time. "
             "If you suggest commands, tell me what each one does and how to undo it.",
             "About my computer:\n" + environment_context()]
    if context:
        parts.append("What Ghosty Tools found:\n" + context.strip())
    return "\n\n".join(parts)
