"""Read-only event queries must handle missing descriptions and JSON shapes."""

import base64
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from src.core.event_viewer import EVENT_DEFAULTS, EventLogError, EventViewer


class EventViewerTests(unittest.TestCase):
    def query(self, payload, **kwargs):
        with patch("src.core.event_viewer.sys.platform", "win32"), patch(
                "src.core.event_viewer.run_command", return_value=SimpleNamespace(
                    returncode=0, stdout=json.dumps(payload), stderr="")):
            return EventViewer.get_windows_events(**kwargs)

    def test_missing_and_null_descriptions_preserve_other_event_details(self):
        events = self.query([{"TimeCreated": "2026-11-29 12:00:00 +00:00", "ProviderName": "Fixture", "Message": None},
                             {"ProviderName": "Another fixture"}])
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0]["ProviderName"], "Fixture")
        self.assertEqual(events[0]["Message"], EVENT_DEFAULTS["Message"])
        self.assertEqual(events[1]["Message"], EVENT_DEFAULTS["Message"])
        self.assertEqual(events[1]["TimeCreated"], EVENT_DEFAULTS["TimeCreated"])

    def test_single_event_object_always_returns_a_list(self):
        events = self.query({"Message": "One event", "LevelDisplayName": "Information"})
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["Message"], "One event")

    def test_empty_and_null_results_are_empty_lists(self):
        for payload in (None, []):
            with self.subTest(payload=payload):
                self.assertEqual(self.query(payload), [])

    def test_malformed_records_are_reported_instead_of_treated_as_an_empty_log(self):
        for payload in ("invalid", 7, [None], ["bad row"], {"Message": {"unexpected": "object"}}):
            with self.subTest(payload=payload), self.assertRaises(EventLogError):
                self.query(payload)

    def test_failed_query_surfaces_the_windows_error(self):
        with patch("src.core.event_viewer.sys.platform", "win32"), patch(
                "src.core.event_viewer.run_command", return_value=SimpleNamespace(
                    returncode=1, stdout="[]", stderr="Access is denied")):
            with self.assertRaisesRegex(EventLogError, "Access is denied"):
                EventViewer.get_windows_events()

    def test_invalid_json_is_reported_instead_of_silently_discarded(self):
        with patch("src.core.event_viewer.sys.platform", "win32"), patch(
                "src.core.event_viewer.run_command", return_value=SimpleNamespace(
                    returncode=0, stdout="broken JSON", stderr="")):
            with self.assertRaises(EventLogError):
                EventViewer.get_windows_events()

    def test_query_arguments_stay_data_and_filter_precedes_limit(self):
        log_name = "Fixture'; throw 'should stay data"
        with patch("src.core.event_viewer.sys.platform", "win32"), patch(
                "src.core.event_viewer.run_command", return_value=SimpleNamespace(
                    returncode=0, stdout="[]", stderr="")) as run:
            EventViewer.get_windows_events(log_name, level=2, count=20)
        args, kwargs = run.call_args
        script = base64.b64decode(args[0][-1]).decode("utf-16-le")
        self.assertNotIn(log_name, script)
        self.assertEqual(json.loads(kwargs["env"]["GHOSTY_EVENT_QUERY"]), {"log_name": log_name, "level": 2, "count": 20})
        self.assertIn("Get-WinEvent -FilterHashtable $filter -MaxEvents", script)
        self.assertNotIn("Where-Object", script)
        self.assertEqual(kwargs["timeout"], 30)

    def test_invalid_limits_are_rejected_without_executing_a_command(self):
        with patch("src.core.event_viewer.sys.platform", "win32"), patch("src.core.event_viewer.run_command") as run:
            for kwargs in ({"count": 0}, {"count": 1001}, {"count": True}, {"level": 6}, {"level": True}, {"log_name": ""}):
                with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                    EventViewer.get_windows_events(**kwargs)
            run.assert_not_called()
