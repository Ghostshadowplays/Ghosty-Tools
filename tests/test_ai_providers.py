"""Ollama and OpenAI-compatible providers: streaming parse, tool calls, history format (no network)."""

import json
import unittest

import requests

from src.core import ai_assistant as ai
from src.core.ai_providers import OllamaProvider, OpenAICompatProvider, list_ollama_models

ARGS = {"command": "Get-Service", "purpose": "Check", "changes_system": False, "needs_admin": False, "undo": ""}


class FakeResponse:
    def __init__(self, lines, status=200, body=None):
        self.lines, self.status_code, self.body = lines, status, body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def close(self):
        pass

    def iter_lines(self, decode_unicode=False):
        yield from self.lines

    def raise_for_status(self):
        if self.status_code >= 400:
            error = requests.HTTPError(f"{self.status_code}")
            error.response = self
            raise error

    def json(self):
        return self.body

    @property
    def text(self):
        return json.dumps(self.body)


class FakeHttp:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def post(self, url, json=None, **kwargs):
        self.calls.append({"url": url, "json": __import__("copy").deepcopy(json), **kwargs})
        return self.responses.pop(0)


def ollama_lines(*chunks):
    return [json.dumps(chunk).encode() for chunk in chunks]


def sse(*chunks):
    return [f"data: {json.dumps(chunk)}" for chunk in chunks] + ["data: [DONE]"]


class Runner:
    def __init__(self):
        self.ran = []

    def __call__(self, command):
        self.ran.append(command)
        return {"exit_code": 0, "stdout": "Running", "stderr": ""}


def approve_all():
    return ai.Callbacks(approve=lambda request: ai.Decision(True))


class OllamaTests(unittest.TestCase):
    def test_tool_call_round_trip(self):
        http = FakeHttp([
            FakeResponse(ollama_lines(
                {"message": {"role": "assistant", "content": "Checking."}, "done": False},
                {"message": {"role": "assistant", "content": "",
                             "tool_calls": [{"function": {"name": "run_command", "arguments": ARGS}}]}, "done": False},
                {"message": {"role": "assistant", "content": ""}, "done": True, "done_reason": "stop"})),
            FakeResponse(ollama_lines({"message": {"role": "assistant", "content": "Fine."}, "done": True,
                                       "done_reason": "stop"}))])
        runner = Runner()
        session = ai.AssistantSession(OllamaProvider("http://localhost:11434", "qwen3:8b", http=http), runner=runner)
        texts = []
        callbacks = approve_all()
        callbacks.on_text = texts.append
        session.send("Help", callbacks)
        self.assertEqual(runner.ran, ["Get-Service"])
        self.assertEqual("".join(texts), "Checking.Fine.")
        first = http.calls[0]
        self.assertTrue(first["url"].endswith("/api/chat"))
        self.assertEqual(first["json"]["messages"][0]["role"], "system")
        self.assertEqual(first["json"]["options"]["num_ctx"], 8192)
        self.assertIs(first["json"]["think"], False)
        second = http.calls[1]["json"]["messages"]
        self.assertEqual(second[-2]["tool_calls"][0]["function"]["arguments"], ARGS)
        self.assertEqual(second[-1]["role"], "tool")
        self.assertEqual(second[-1]["tool_name"], "run_command")

    def test_missing_model_gives_pull_instructions(self):
        http = FakeHttp([FakeResponse([], status=404, body={"error": "model not found"})])
        session = ai.AssistantSession(OllamaProvider("", "llama3.1:8b", http=http))
        with self.assertRaises(ai.AssistantError) as raised:
            session.send("Hi", approve_all())
        self.assertIn("ollama pull llama3.1:8b", str(raised.exception))

    def test_retries_without_think_option_when_rejected(self):
        http = FakeHttp([FakeResponse([], status=400, body={"error": "think value not supported"}),
                         FakeResponse(ollama_lines({"message": {"role": "assistant", "content": "Hi"}, "done": True}))])
        session = ai.AssistantSession(OllamaProvider("", "old-model", http=http))
        session.send("Hi", approve_all())
        self.assertIn("think", http.calls[0]["json"])
        self.assertNotIn("think", http.calls[1]["json"])

    def test_not_running_message(self):
        from unittest import mock
        provider = OllamaProvider("", "qwen3:8b")
        with mock.patch("src.core.ai_providers.find_ollama_app", return_value=None):
            self.assertIn("isn't installed", provider.describe_error(requests.ConnectionError()))
        with mock.patch("src.core.ai_providers.find_ollama_app", return_value="C:/ollama app.exe"):
            self.assertIn("Start menu", provider.describe_error(requests.ConnectionError()))

    def test_pick_model_replaces_names_that_are_not_downloaded(self):
        from src.core.ai_providers import pick_ollama_model
        installed = ["llava:7b", "qwen3.8:27b"]
        self.assertEqual(pick_ollama_model("Claude", installed), "qwen3.8:27b")  # suggested family first
        self.assertEqual(pick_ollama_model("llava:7b", installed), "llava:7b")
        self.assertEqual(pick_ollama_model("", ["mistral:latest"]), "mistral:latest")
        self.assertEqual(pick_ollama_model("mistral", ["mistral:latest"]), "mistral:latest")
        self.assertEqual(pick_ollama_model("x", []), "x")

    def test_string_booleans_from_small_models(self):
        request = ai.parse_request({**ARGS, "changes_system": "false", "needs_admin": "true"})
        self.assertFalse(request.changes_system)
        self.assertTrue(request.needs_admin)
        unclear = ai.parse_request({"command": "x", "purpose": "y"})
        self.assertTrue(unclear.changes_system)  # unknown counts as a change


class HardwareAdviceTests(unittest.TestCase):
    def test_recommendation_follows_graphics_memory(self):
        from src.core.ai_providers import recommend_ollama_model
        self.assertEqual(recommend_ollama_model(6.0, 24)[0], "qwen3:8b")
        self.assertEqual(recommend_ollama_model(16, 32)[0], "qwen3:14b")
        self.assertEqual(recommend_ollama_model(4, 16)[0], "qwen3:4b")
        self.assertEqual(recommend_ollama_model(None, 16)[0], "qwen3:4b")   # processor only
        self.assertEqual(recommend_ollama_model(2, 8)[0], "qwen3:1.7b")
        model, reason = recommend_ollama_model(None, 4)
        self.assertIsNone(model)
        self.assertIn("online service", reason)

    def test_fit_warning_for_oversized_models(self):
        from src.core.ai_providers import model_fit_warning
        gb = 2 ** 30
        self.assertIn("slow", model_fit_warning(int(16.5 * gb), 6.0, 24))     # the 27B model on an RTX 2060
        self.assertIn("too big", model_fit_warning(int(16.5 * gb), 6.0, 16))
        self.assertEqual(model_fit_warning(int(4.9 * gb), 6.0, 24), "")      # qwen3:8b fits
        self.assertEqual(model_fit_warning(0, 6.0, 24), "")

    def test_pick_prefers_the_recommended_model(self):
        from src.core.ai_providers import pick_ollama_model
        self.assertEqual(pick_ollama_model("", ["llava:7b", "qwen3:8b", "qwen3.8:27b"], "qwen3:8b"), "qwen3:8b")
        self.assertEqual(pick_ollama_model("qwen3.8:27b", ["qwen3:8b", "qwen3.8:27b"], "qwen3:8b"), "qwen3.8:27b")

    def test_pull_reports_progress_and_errors(self):
        from src.core.ai_providers import ProviderError, pull_ollama_model
        http = FakeHttp([FakeResponse(ollama_lines({"status": "pulling manifest"},
                                                   {"status": "downloading", "completed": 50, "total": 100},
                                                   {"status": "success"}))])
        seen = []
        pull_ollama_model("http://localhost:11434", "qwen3:8b", lambda *a: seen.append(a), http=http)
        self.assertEqual(seen[1], ("downloading", 50, 100))
        self.assertTrue(http.calls[0]["url"].endswith("/api/pull"))
        http = FakeHttp([FakeResponse(ollama_lines({"error": "file does not exist"}))])
        with self.assertRaises(ProviderError):
            pull_ollama_model("http://localhost:11434", "nope", lambda *a: None, http=http)


class OpenAICompatTests(unittest.TestCase):
    def test_streamed_tool_call_fragments_are_assembled(self):
        raw = json.dumps(ARGS)
        http = FakeHttp([
            FakeResponse(sse(
                {"choices": [{"delta": {"content": "Let me look."}}]},
                {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_1", "type": "function",
                                                        "function": {"name": "run_command", "arguments": raw[:10]}}]}}]},
                {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": raw[10:]}}]}}]},
                {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]})),
            FakeResponse(sse({"choices": [{"delta": {"content": "Done."}, "finish_reason": "stop"}]}))])
        runner = Runner()
        provider = OpenAICompatProvider("https://api.example.com/v1/", "key123", "some-model", http=http)
        session = ai.AssistantSession(provider, runner=runner)
        session.send("Help", approve_all())
        self.assertEqual(runner.ran, ["Get-Service"])
        first = http.calls[0]
        self.assertEqual(first["url"], "https://api.example.com/v1/chat/completions")
        self.assertEqual(first["headers"]["Authorization"], "Bearer key123")
        messages = http.calls[1]["json"]["messages"]
        self.assertEqual(messages[-2]["tool_calls"][0]["id"], "call_1")
        self.assertEqual(json.loads(messages[-2]["tool_calls"][0]["function"]["arguments"]), ARGS)
        self.assertEqual(messages[-1], {"role": "tool", "tool_call_id": "call_1",
                                        "content": messages[-1]["content"]})
        self.assertIn("Running", messages[-1]["content"])

    def test_rate_limit_message(self):
        http = FakeHttp([FakeResponse([], status=429, body={"error": {"message": "slow down"}})])
        session = ai.AssistantSession(OpenAICompatProvider("https://x/v1", None, "m", http=http))
        with self.assertRaises(ai.AssistantError) as raised:
            session.send("Hi", approve_all())
        self.assertIn("free-tier limit", str(raised.exception))
        self.assertIn("slow down", str(raised.exception))

    def test_local_server_detection_and_no_auth_header(self):
        provider = OpenAICompatProvider("http://localhost:1234/v1", None, "m")
        self.assertTrue(provider.local)
        self.assertNotIn("Authorization", provider._headers())


class SelectionTests(unittest.TestCase):
    def test_build_provider(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            provider, problem = ai.build_provider({"ai_provider": "ollama"}, folder)
            self.assertIsNone(provider)
            self.assertIn("Ollama model", problem)
            provider, _ = ai.build_provider({"ai_provider": "ollama", "ai_ollama_model": "qwen3:8b"}, folder)
            self.assertIsInstance(provider, OllamaProvider)
            ai.save_api_key("gsk_123456789012345", folder, name="compat")
            provider, _ = ai.build_provider({"ai_provider": "openai_compat", "ai_compat_url": "https://x/v1",
                                             "ai_compat_model": "m"}, folder)
            self.assertEqual(provider.api_key, "gsk_123456789012345")

    def test_clipboard_prompt_includes_issue(self):
        text = ai.clipboard_prompt("Firewall is off")
        self.assertIn("Firewall is off", text)
        self.assertIn("About my computer", text)

    def test_list_ollama_models_unreachable(self):
        with self.assertRaises(requests.RequestException):
            list_ollama_models("http://127.0.0.1:9", timeout=0.5)


if __name__ == "__main__":
    unittest.main()
