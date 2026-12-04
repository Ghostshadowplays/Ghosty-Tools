"""Model back-ends for the AI assistant.

Each provider owns its own conversation history (formats differ: Claude keeps
thinking blocks that must be echoed unchanged, OpenAI-style APIs use ``tool``
role messages, Ollama's native API has no tool-call ids).  The shared loop in
``ai_assistant`` only sees ``Turn`` / ``ToolCall`` / ``ToolResult``.

Providers:
- ``ClaudeProvider``       Anthropic API via the official SDK (user's API key).
- ``OllamaProvider``       Free local models through Ollama's native API.
- ``OpenAICompatProvider`` Any OpenAI-compatible Chat Completions endpoint
                           (Groq, OpenRouter, Google Gemini, LM Studio, ...).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Callable

import requests

CLAUDE_MODEL = "claude-opus-5-5"
CLAUDE_EFFORT = "high"
CLAUDE_MAX_TOKENS = 64000
CLAUDE_FALLBACK_BETA = "server-side-fallback-2026-07-01"

OLLAMA_DEFAULT_URL = "http://localhost:11434"
OLLAMA_CONTEXT_TOKENS = 8192  # fits an 8B model plus its cache on a 6 GB graphics card
OLLAMA_DOWNLOAD_URL = "https://ollama.com/download"
OLLAMA_SUGGESTED_MODELS = ("qwen3:8b", "llama3.1:8b", "qwen2.5:7b")

# Display name -> base URL.  Users still type the model name the service offers.
COMPAT_PRESETS = {
    "Groq": "https://api.groq.com/openai/v1",
    "OpenRouter": "https://openrouter.ai/api/v1",
    "Google Gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
    "LM Studio (local)": "http://localhost:1234/v1",
}

REQUEST_TIMEOUT = (10, 600)  # connect, read (local models can be slow)


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: object  # dict when parsed; raw value otherwise (rejected by the loop)


@dataclass
class ToolResult:
    call_id: str
    name: str
    content: str
    is_error: bool = False


@dataclass
class Turn:
    stop: str  # end | tool | max_tokens | refusal | pause | cancelled
    tool_calls: list = field(default_factory=list)


class ProviderError(Exception):
    """A user-presentable failure."""


class Provider:
    key = "base"
    label = "AI"
    local = False            # runs on this PC (nothing leaves the computer)
    reliable = True          # False for small/free models: the UI shows a caution
    max_output_chars = 30000

    def __init__(self):
        self.system = ""
        self.tool: dict = {}
        self.messages: list = []

    def configure(self, system: str, tool: dict) -> None:
        self.system, self.tool = system, tool

    def reset(self) -> None:
        self.messages = []

    def add_user(self, text: str) -> None:
        self.messages.append({"role": "user", "content": text})

    def stream_turn(self, on_text: Callable[[str], None], on_status: Callable[[str], None],
                    cancelled: Callable[[], bool]) -> Turn:
        raise NotImplementedError

    def add_tool_results(self, results: list[ToolResult]) -> None:
        raise NotImplementedError

    def describe_error(self, error: Exception) -> str:
        return describe_http_error(error, self.label)


# ── Claude ─────────────────────────────────────────────────────────────────

def _block_type(block) -> str:
    return block.get("type") if isinstance(block, dict) else getattr(block, "type", "")


def echoable_content(content: list) -> list:
    """After a mid-output model fallback, drop thinking/tool_use blocks that precede the last fallback block.

    The fallback block itself stays where it appeared; everything after it is echoed unchanged.
    """
    boundary = max((i for i, block in enumerate(content) if _block_type(block) == "fallback"), default=-1)
    if boundary < 0:
        return list(content)
    dropped = {"thinking", "redacted_thinking", "tool_use"}
    return [block for i, block in enumerate(content) if i >= boundary or _block_type(block) not in dropped]


class ClaudeProvider(Provider):
    key = "claude"
    label = f"Claude ({CLAUDE_MODEL})"

    def __init__(self, api_key: str | None, *, client=None):
        super().__init__()
        self._api_key = api_key
        self._client = client

    def client(self):
        if self._client is None:
            try:
                import anthropic
            except ImportError as error:
                raise ProviderError("The 'anthropic' package is not installed. Run: pip install anthropic") from error
            self._client = anthropic.Anthropic(api_key=self._api_key) if self._api_key else anthropic.Anthropic()
        return self._client

    def _stream(self, on_text, on_status, cancelled):
        with self.client().beta.messages.stream(
            model=CLAUDE_MODEL,
            max_tokens=CLAUDE_MAX_TOKENS,
            system=self.system,
            tools=[{**self.tool, "eager_input_streaming": True}],
            messages=self.messages,
            output_config={"effort": CLAUDE_EFFORT},
            cache_control={"type": "ephemeral"},
            betas=[CLAUDE_FALLBACK_BETA],
            fallbacks="default",
        ) as stream:
            for event in stream:
                if cancelled():
                    return None
                if event.type == "text":
                    on_text(event.text)
                elif event.type == "content_block_start" and getattr(event.content_block, "type", "") == "fallback":
                    on_status("Switched to a fallback Claude model for this reply.")
            return stream.get_final_message()

    def stream_turn(self, on_text, on_status, cancelled) -> Turn:
        for _attempt in range(3):
            try:
                response = self._stream(on_text, on_status, cancelled)
                break
            except ValueError:
                # Tool input JSON the SDK could not parse at all: no tool_use id to answer, re-issue the turn.
                continue
        else:
            raise ProviderError("Claude sent a command Ghosty couldn't read. Please try again.")
        if response is None:
            return Turn("cancelled")
        content = echoable_content(response.content)
        self.messages.append({"role": "assistant", "content": content})
        calls = [ToolCall(block.id, block.name, block.input) for block in content if _block_type(block) == "tool_use"]
        stop = response.stop_reason
        if stop == "refusal":
            return Turn("refusal")
        if stop == "pause_turn":
            return Turn("pause")
        if stop == "max_tokens":
            return Turn("max_tokens", calls)
        return Turn("tool" if calls else "end", calls)

    def add_tool_results(self, results: list[ToolResult]) -> None:
        blocks = []
        for result in results:
            block = {"type": "tool_result", "tool_use_id": result.call_id, "content": result.content}
            if result.is_error:
                block["is_error"] = True
            blocks.append(block)
        self.messages.append({"role": "user", "content": blocks})

    def describe_error(self, error: Exception) -> str:
        try:
            import anthropic
        except ImportError:
            return str(error)
        if isinstance(error, anthropic.AuthenticationError):
            return "Your Anthropic API key was rejected. Check it in Settings → AI Assistant."
        if isinstance(error, anthropic.PermissionDeniedError):
            return "This API key isn't allowed to use Claude Opus 5.5. Check your Claude Console account."
        if isinstance(error, anthropic.RateLimitError):
            return "Claude is rate limiting this key right now. Wait a minute and try again."
        if isinstance(error, anthropic.BadRequestError):
            if "credit" in str(error.message).lower():
                return "Your Anthropic account is out of credit. Add credit in the Claude Console."
            return f"Claude rejected the request: {error.message}"
        if isinstance(error, anthropic.APIStatusError):
            return f"Claude returned an error ({error.status_code}). Try again shortly."
        if isinstance(error, anthropic.APIConnectionError):
            return "Couldn't reach Claude. Check your internet connection."
        if isinstance(error, anthropic.AnthropicError):
            text = str(error)
            if "api_key" in text.lower() or "auth" in text.lower():
                return "No Anthropic API key is set. Add one in Settings → AI Assistant."
            return text
        return f"Unexpected error: {error}"


# ── Shared HTTP helpers ────────────────────────────────────────────────────

def _parse_arguments(raw):
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            value = json.loads(raw or "{}")
            return value if isinstance(value, dict) else raw
        except json.JSONDecodeError:
            return raw
    return raw


def describe_http_error(error: Exception, label: str) -> str:
    if isinstance(error, ProviderError):
        return str(error)
    if isinstance(error, requests.ConnectionError):
        return f"Couldn't connect to {label}. Check the address in Settings → AI Assistant and your connection."
    if isinstance(error, requests.Timeout):
        return f"{label} took too long to answer. Try again, or pick a smaller/faster model."
    if isinstance(error, requests.HTTPError) and error.response is not None:
        status = error.response.status_code
        detail = _error_detail(error.response)
        if status in (401, 403):
            return f"{label} rejected the API key. Check it in Settings → AI Assistant." + detail
        if status == 404:
            return f"{label} couldn't find that model or address. Check the model name and URL." + detail
        if status == 429:
            return f"{label} says you've hit its rate or free-tier limit. Wait a bit and try again." + detail
        if status == 400 and "tool" in detail.lower():
            return f"This model doesn't support commands (tool calling). Choose a different model." + detail
        return f"{label} returned an error ({status})." + detail
    return f"Unexpected error from {label}: {error}"


def _error_detail(response) -> str:
    try:
        data = response.json()
        message = data.get("error", data)
        if isinstance(message, dict):
            message = message.get("message") or json.dumps(message)
        return f"\nDetails: {str(message)[:300]}"
    except ValueError:
        text = (response.text or "").strip()
        return f"\nDetails: {text[:300]}" if text else ""


# ── Ollama (native API: lets us set the context size) ─────────────────────

def list_ollama_models(base_url: str = OLLAMA_DEFAULT_URL, timeout: float = 3) -> list[str]:
    """Names of downloaded models.  Raises ``requests.RequestException`` if Ollama isn't reachable."""
    response = requests.get(base_url.rstrip("/") + "/api/tags", timeout=timeout)
    response.raise_for_status()
    return sorted(model.get("name", "") for model in response.json().get("models", []) if model.get("name"))


def ollama_model_sizes(base_url: str = OLLAMA_DEFAULT_URL, timeout: float = 3) -> dict[str, int]:
    """Downloaded models and their size in bytes.  Raises ``requests.RequestException`` if unreachable."""
    response = requests.get(base_url.rstrip("/") + "/api/tags", timeout=timeout)
    response.raise_for_status()
    return {model["name"]: int(model.get("size") or 0)
            for model in response.json().get("models", []) if model.get("name")}


# (minimum video memory in GB, model, approximate download in GB) — Qwen3 handles Ghosty's commands well.
_GPU_TIERS = ((14, "qwen3:14b", 9.3), (6, "qwen3:8b", 5.2), (3.5, "qwen3:4b", 2.6))


def recommend_ollama_model(vram_gb: float | None, ram_gb: float | None) -> tuple[str | None, str]:
    """Best local model for this PC and a plain-English reason.  ``(None, reason)`` if it's too small."""
    if vram_gb:
        for minimum, model, size in _GPU_TIERS:
            if vram_gb >= minimum:
                return model, (f"fits your {vram_gb:g} GB graphics card, so replies should take seconds "
                               f"(about a {size:g} GB download)")
    ram = ram_gb or 0
    if ram >= 16:
        return "qwen3:4b", ("your PC has no suitable graphics card, so the AI runs on the processor; replies "
                            "may take a minute (about a 2.6 GB download)")
    if ram >= 8:
        return "qwen3:1.7b", ("your PC has limited memory, so this is a small model; it's slower and makes more "
                              "mistakes (about a 1.4 GB download)")
    return None, ("this PC doesn't have enough memory to run local AI well — use Claude or an online "
                  "service instead")


def model_fit_warning(size_bytes: int, vram_gb: float | None, ram_gb: float | None) -> str:
    """Warning when a downloaded model is too big for this PC, or '' if it should run fine."""
    if not size_bytes:
        return ""
    size_gb = size_bytes / 2 ** 30
    needed = size_gb + 1.0  # plus working memory for the conversation
    # Ollama splits a model between video memory and RAM; leave ~40% of RAM for Windows and other apps.
    if ram_gb and needed > ram_gb * 0.6 + (vram_gb or 0):
        return (f"This model is {size_gb:.1f} GB — too big for this PC's {ram_gb:g} GB of memory. "
                "It may fail or freeze the PC; pick a smaller one.")
    if vram_gb and needed > vram_gb:
        return (f"This model is {size_gb:.1f} GB but your graphics card has {vram_gb:g} GB, so most of it runs "
                "on the processor and replies will be slow. A smaller model will be much faster.")
    if not vram_gb and size_gb > 3:
        return f"This model is {size_gb:.1f} GB and will run on the processor, so replies may be slow."
    return ""


def pull_ollama_model(base_url: str, model: str, on_progress, cancelled=lambda: False, *, http=None) -> None:
    """Download a model through Ollama, reporting ``on_progress(status, done_bytes, total_bytes)``."""
    http = http or requests
    with http.post(base_url.rstrip("/") + "/api/pull", json={"model": model, "stream": True},
                   stream=True, timeout=(10, 3600)) as response:
        response.raise_for_status()
        for line in response.iter_lines():
            if cancelled():
                return
            if not line:
                continue
            chunk = json.loads(line)
            if chunk.get("error"):
                raise ProviderError(f"Ollama couldn't download {model}: {chunk['error']}")
            on_progress(chunk.get("status", ""), int(chunk.get("completed") or 0), int(chunk.get("total") or 0))


def find_ollama_app() -> str | None:
    """Path to the installed Ollama program, or None.  Prefers the Windows tray app, which keeps the server up."""
    import os
    import shutil
    import sys
    if sys.platform == "win32":
        folder = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Ollama")
        for name in ("ollama app.exe", "ollama.exe"):
            path = os.path.join(folder, name)
            if os.path.isfile(path):
                return path
    return shutil.which("ollama")


def start_ollama(base_url: str = OLLAMA_DEFAULT_URL, wait_seconds: float = 15) -> bool:
    """Start Ollama if it's installed but not running.  True once the server answers."""
    import os
    import subprocess
    import sys
    import time
    app = find_ollama_app()
    if not app:
        return False
    args = [app] if os.path.basename(app).lower() == "ollama app.exe" else [app, "serve"]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0) \
        if sys.platform == "win32" else 0
    try:
        subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=flags, close_fds=True)
    except OSError:
        return False
    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        try:
            list_ollama_models(base_url, timeout=2)
            return True
        except requests.RequestException:
            time.sleep(1)
    return False


def pick_ollama_model(current: str, installed: list[str], preferred: str | None = None) -> str:
    """Keep ``current`` if it's downloaded, otherwise ``preferred`` (the model recommended for this PC) if
    downloaded, otherwise the best installed model (a suggested one first)."""
    if not installed:
        return current
    if current in installed:
        return current
    if current and f"{current}:latest" in installed:
        return f"{current}:latest"
    if preferred in installed:
        return preferred
    families = tuple(name.split(":")[0] for name in OLLAMA_SUGGESTED_MODELS)
    preferred = [name for name in installed if name.startswith(families)]
    return (preferred or installed)[0]


class OllamaProvider(Provider):
    key = "ollama"
    local = True
    reliable = False
    max_output_chars = 6000  # keeps command output inside an 8k-token context

    def __init__(self, base_url: str, model: str, *, http=None):
        super().__init__()
        self.base_url = (base_url or OLLAMA_DEFAULT_URL).rstrip("/")
        self.model = model
        self.http = http or requests
        self.label = f"Ollama ({model})"
        self._counter = 0
        self._think_off_supported = True

    def _messages(self):
        return [{"role": "system", "content": self.system}] + self.messages

    def stream_turn(self, on_text, on_status, cancelled) -> Turn:
        payload = {"model": self.model, "messages": self._messages(),
                   "tools": [{"type": "function", "function": {"name": self.tool["name"],
                                                               "description": self.tool["description"],
                                                               "parameters": self.tool["input_schema"]}}],
                   "stream": True, "options": {"num_ctx": OLLAMA_CONTEXT_TOKENS}}
        if self._think_off_supported:
            payload["think"] = False  # long hidden "thinking" makes local models minutes slower
        text, calls, reason = [], [], ""
        on_status(f"Waiting for {self.model} (the first reply can take a minute while the model loads)…")
        thinking_shown = False
        response = self._post(payload, on_status)
        if response.status_code == 400 and "think" in payload and "think" in (response.text or "").lower():
            response.close()
            self._think_off_supported = False  # older Ollama/model rejects the option; retry without it
            payload.pop("think")
            response = self._post(payload, on_status)
        with response:
            if response.status_code == 404:
                raise ProviderError(self._missing_model_message())
            response.raise_for_status()
            for line in response.iter_lines():
                if cancelled():
                    return Turn("cancelled")
                if not line:
                    continue
                chunk = json.loads(line)
                if chunk.get("error"):
                    raise ProviderError(f"Ollama: {chunk['error']}")
                message = chunk.get("message") or {}
                if message.get("thinking") and not thinking_shown:
                    thinking_shown = True
                    on_status("Thinking…")
                if message.get("content"):
                    text.append(message["content"])
                    on_text(message["content"])
                for call in message.get("tool_calls") or []:
                    function = call.get("function") or {}
                    self._counter += 1
                    calls.append(ToolCall(call.get("id") or f"ollama_{self._counter}",
                                          function.get("name", ""), _parse_arguments(function.get("arguments"))))
                if chunk.get("done"):
                    reason = chunk.get("done_reason", "")
        assistant = {"role": "assistant", "content": "".join(text)}
        if calls:
            assistant["tool_calls"] = [{"function": {"name": call.name, "arguments": call.arguments}} for call in calls]
        self.messages.append(assistant)
        if reason == "length":
            return Turn("max_tokens", calls)
        return Turn("tool" if calls else "end", calls)

    def _post(self, payload, on_status):
        """POST /api/chat, starting Ollama once if it's installed here but not running."""
        url = self.base_url + "/api/chat"
        try:
            return self.http.post(url, json=payload, stream=True, timeout=REQUEST_TIMEOUT)
        except requests.ConnectionError:
            local = self.base_url.split("//")[-1].startswith(("localhost", "127.0.0.1"))
            if not local or self.http is not requests:
                raise
            on_status("Ollama isn't running — starting it…")
            if not start_ollama(self.base_url):
                raise
            return self.http.post(url, json=payload, stream=True, timeout=REQUEST_TIMEOUT)

    def _missing_model_message(self) -> str:
        try:
            installed = list_ollama_models(self.base_url) if self.http is requests else []
        except requests.RequestException:
            installed = []
        if installed:
            return (f"“{self.model}” isn't one of your downloaded Ollama models. In Settings → AI Assistant, "
                    f"click Refresh models and pick one of: {', '.join(installed)}.")
        return (f"The model “{self.model}” isn't downloaded. Open a terminal and run:\n"
                f"ollama pull {self.model}")

    def add_tool_results(self, results: list[ToolResult]) -> None:
        for result in results:
            self.messages.append({"role": "tool", "tool_name": result.name, "content": result.content})

    def describe_error(self, error: Exception) -> str:
        if isinstance(error, requests.ConnectionError):
            if find_ollama_app():
                return (f"Ollama is installed but isn't answering at {self.base_url}. Open Ollama from the "
                        "Start menu, wait a few seconds, then try again.")
            return (f"Ollama isn't installed. Get it from {OLLAMA_DOWNLOAD_URL}, install it, "
                    "then try again.")
        return describe_http_error(error, "Ollama")


# ── OpenAI-compatible Chat Completions (Groq, OpenRouter, Gemini, LM Studio, ...) ──

class OpenAICompatProvider(Provider):
    key = "openai_compat"
    reliable = False
    max_output_chars = 12000

    def __init__(self, base_url: str, api_key: str | None, model: str, *, http=None):
        super().__init__()
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.http = http or requests
        host = self.base_url.split("//", 1)[-1].split("/", 1)[0]
        self.local = host.startswith(("localhost", "127.0.0.1"))
        self.label = f"{model} via {host}"

    def _headers(self):
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def stream_turn(self, on_text, on_status, cancelled) -> Turn:
        payload = {"model": self.model, "stream": True,
                   "messages": [{"role": "system", "content": self.system}] + self.messages,
                   "tools": [{"type": "function", "function": {"name": self.tool["name"],
                                                               "description": self.tool["description"],
                                                               "parameters": self.tool["input_schema"]}}]}
        text, partial, finish = [], {}, ""
        with self.http.post(self.base_url + "/chat/completions", json=payload, headers=self._headers(),
                            stream=True, timeout=REQUEST_TIMEOUT) as response:
            response.raise_for_status()
            for raw in response.iter_lines(decode_unicode=True):
                if cancelled():
                    return Turn("cancelled")
                if not raw or not raw.startswith("data:"):
                    continue
                data = raw[5:].strip()
                if data == "[DONE]":
                    break
                chunk = json.loads(data)
                if chunk.get("error"):
                    message = chunk["error"].get("message") if isinstance(chunk["error"], dict) else chunk["error"]
                    raise ProviderError(f"{self.label}: {message}")
                for choice in chunk.get("choices") or []:
                    delta = choice.get("delta") or {}
                    if delta.get("content"):
                        text.append(delta["content"])
                        on_text(delta["content"])
                    for call in delta.get("tool_calls") or []:
                        slot = partial.setdefault(call.get("index", len(partial)), {"id": "", "name": "", "args": ""})
                        slot["id"] = call.get("id") or slot["id"]
                        function = call.get("function") or {}
                        slot["name"] += function.get("name") or ""
                        arguments = function.get("arguments")
                        if isinstance(arguments, dict):  # a few servers send parsed objects
                            arguments = json.dumps(arguments)
                        slot["args"] += arguments or ""
                    if choice.get("finish_reason"):
                        finish = choice["finish_reason"]
        calls = []
        for number, (_index, slot) in enumerate(sorted(partial.items())):
            calls.append(ToolCall(slot["id"] or f"call_{len(self.messages)}_{number}", slot["name"],
                                  _parse_arguments(slot["args"])))
        assistant = {"role": "assistant", "content": "".join(text)}
        if calls:
            assistant["tool_calls"] = [{"id": call.id, "type": "function",
                                        "function": {"name": call.name, "arguments": partial_args}}
                                       for call, partial_args in zip(calls, (s["args"] or "{}" for _, s in sorted(partial.items())))]
        self.messages.append(assistant)
        if finish == "length":
            return Turn("max_tokens", calls)
        if finish == "content_filter":
            return Turn("refusal")
        return Turn("tool" if calls else "end", calls)

    def add_tool_results(self, results: list[ToolResult]) -> None:
        for result in results:
            self.messages.append({"role": "tool", "tool_call_id": result.call_id, "content": result.content})
