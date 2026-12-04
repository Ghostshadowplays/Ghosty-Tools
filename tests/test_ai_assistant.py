"""AI assistant conversation loop, approval gate, safety policy and key storage (no network)."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from src.core import ai_assistant as ai
from src.core.ai_providers import ClaudeProvider


def text_block(text):
    return SimpleNamespace(type="text", text=text)


def tool_block(block_id, **args):
    return SimpleNamespace(type="tool_use", id=block_id, name="run_command", input=args)


def command_args(command="Get-Service", changes=False):
    return {"command": command, "purpose": "Check things", "changes_system": changes,
            "needs_admin": False, "undo": ""}


class FakeStream:
    def __init__(self, message):
        self.message = message

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __iter__(self):
        for block in self.message.content:
            if block.type == "text":
                yield SimpleNamespace(type="text", text=block.text)

    def get_final_message(self):
        return self.message


class FakeClient:
    """Returns scripted responses and records every request's messages."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))

    def _stream(self, **kwargs):
        self.requests.append({**kwargs, "messages": list(kwargs["messages"])})
        return FakeStream(self.responses.pop(0))


def reply(*content, stop="end_turn"):
    return SimpleNamespace(content=list(content), stop_reason=stop)


class Recorder(ai.Callbacks):
    def __init__(self, decision):
        self.texts, self.results, self.asked = [], [], []
        super().__init__(on_text=self.texts.append, on_status=lambda s: None,
                         on_command_result=lambda r, o: self.results.append(o),
                         approve=lambda request: (self.asked.append(request), decision)[1])


class LoopTests(unittest.TestCase):
    def setUp(self):
        self.ran = []

    def session(self, responses):
        client = FakeClient(responses)
        runner = lambda command: (self.ran.append(command), {"exit_code": 0, "stdout": "ok", "stderr": ""})[1]
        return ai.AssistantSession(ClaudeProvider("sk-ant-test", client=client), runner=runner,
                                   restore_point=lambda: (True, "made")), client

    def test_approved_command_runs_and_result_goes_back(self):
        session, client = self.session([
            reply(text_block("Let me check."), tool_block("t1", **command_args()), stop="tool_use"),
            reply(text_block("All good."))])
        calls = Recorder(ai.Decision(True))
        session.attach_context("Firewall is off")
        session.send("Help", calls)
        self.assertEqual(self.ran, ["Get-Service"])
        self.assertEqual(len(calls.asked), 1)
        first = client.requests[0]
        self.assertEqual(first["model"], "claude-opus-5-5")
        self.assertEqual(first["fallbacks"], "default")
        self.assertIn("Firewall is off", first["messages"][0]["content"])
        tool_result = client.requests[1]["messages"][-1]["content"][0]
        self.assertEqual(tool_result["tool_use_id"], "t1")
        self.assertNotIn("is_error", tool_result)
        self.assertEqual("".join(calls.texts), "Let me check.All good.")

    def test_declined_command_never_runs(self):
        session, client = self.session([
            reply(tool_block("t1", **command_args("netsh advfirewall set allprofiles state on", True)),
                  stop="tool_use"),
            reply(text_block("OK, here are manual steps."))])
        decision = ai.Decision(False, note="not now")
        session.send("Fix it", Recorder(decision))
        self.assertEqual(self.ran, [])
        tool_result = client.requests[1]["messages"][-1]["content"][0]
        self.assertTrue(tool_result["is_error"])
        self.assertIn("declined", tool_result["content"])
        self.assertIn("not now", tool_result["content"])

    def test_blocked_command_is_not_offered_or_run(self):
        session, client = self.session([
            reply(tool_block("t1", **command_args("Format-Volume -DriveLetter C", True)), stop="tool_use"),
            reply(text_block("I won't do that."))])
        calls = Recorder(ai.Decision(True))
        session.send("Wipe", calls)
        self.assertEqual(self.ran, [])
        self.assertEqual(calls.asked, [])
        self.assertIn("safety policy", client.requests[1]["messages"][-1]["content"][0]["content"])

    def test_invalid_tool_input_is_rejected(self):
        session, client = self.session([
            reply(tool_block("t1", command="dir"), stop="tool_use"), reply(text_block("Sorry."))])
        calls = Recorder(ai.Decision(True))
        session.send("Hi", calls)
        self.assertEqual(self.ran, [])
        self.assertTrue(client.requests[1]["messages"][-1]["content"][0]["is_error"])

    def test_truncated_tool_call_is_not_run(self):
        session, _ = self.session([
            reply(tool_block("t1", **command_args()), stop="max_tokens"), reply(text_block("Retrying."))])
        session.send("Hi", Recorder(ai.Decision(True)))
        self.assertEqual(self.ran, [])

    def test_restore_point_requested_before_change(self):
        made = []
        session, client = self.session([
            reply(tool_block("t1", **command_args("Set-Thing", True)), stop="tool_use"), reply(text_block("Done."))])
        session._restore_point = lambda: (made.append(1), (True, "made"))[1]
        session.send("Fix", Recorder(ai.Decision(True, restore_point=True)))
        self.assertEqual(made, [1])
        self.assertIn("Restore point", client.requests[1]["messages"][-1]["content"][0]["content"])

    def test_environment_only_in_first_message(self):
        session, client = self.session([reply(text_block("a")), reply(text_block("b"))])
        session.send("one", Recorder(ai.Decision(False)))
        session.send("two", Recorder(ai.Decision(False)))
        messages = client.requests[1]["messages"]
        self.assertIn("About this computer", messages[0]["content"])
        self.assertEqual(messages[2]["content"], "two")


class HelperTests(unittest.TestCase):
    def test_blocklist(self):
        for command in ("format c:", "diskpart", "vssadmin delete shadows /all", "rm -rf /",
                        "Remove-Item C:\\Windows -Recurse -Force", "bcdedit /delete {current}"):
            self.assertIsNotNone(ai.blocked_reason(command), command)
        for command in ("Get-MpComputerStatus", "sfc /scannow", "ipconfig /flushdns",
                        "Remove-Item $env:TEMP\\foo.txt", "Format-List"):
            self.assertIsNone(ai.blocked_reason(command), command)

    def test_echoable_content_drops_pre_fallback_thinking_and_tool_use(self):
        content = [SimpleNamespace(type="thinking"), text_block("partial"), tool_block("x", **command_args()),
                   SimpleNamespace(type="fallback"), SimpleNamespace(type="thinking"), text_block("rest")]
        kept = [block.type for block in ai.echoable_content(content)]
        self.assertEqual(kept, ["text", "fallback", "thinking", "text"])
        self.assertEqual(len(ai.echoable_content(content[:3])), 3)

    def test_finding_context(self):
        text = ai.finding_context({"name": "Firewall disabled", "severity": "High", "status": "issue",
                                   "detected": "Public profile off", "recommendation": "Turn it on"})
        self.assertIn("Firewall disabled", text)
        self.assertIn("Public profile off", text)

    def test_key_roundtrip(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertIsNone(ai.load_api_key(folder))
            ai.save_api_key("  sk-ant-abc123456789xyz  ", folder)
            self.assertEqual(ai.load_api_key(folder), "sk-ant-abc123456789xyz")
            self.assertNotIn(b"sk-ant", (Path(folder) / ai.KEY_FILE_NAME).read_bytes())
            ai.clear_api_key(folder)
            self.assertIsNone(ai.load_api_key(folder))

    def test_output_is_clipped_with_notice(self):
        clipped = ai._clip("x" * (ai.MAX_OUTPUT_CHARS + 500))
        self.assertIn("characters omitted", clipped)


if __name__ == "__main__":
    unittest.main()
