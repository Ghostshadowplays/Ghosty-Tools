"""Speed test presentation and failure handling with no network access."""

from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from src.core.speed_test import display_speed_test_result
from src.core.workers import SpeedTestWorker


class SpeedTestTests(unittest.TestCase):
    def run_with_server_latency(self, latency):
        client = Mock(headers={}, results=SimpleNamespace(ping=latency))
        client.download.return_value = 13_410_000
        client.upload.return_value = 2_350_000
        worker = SpeedTestWorker()
        results, errors = [], []
        worker.result_ready.connect(results.append)
        worker.error_occurred.connect(errors.append)
        with patch("src.core.workers.speedtest", Mock(Speedtest=Mock(return_value=client))):
            worker.run()
        return client, results, errors

    def test_failed_latency_probe_stops_before_transferring_test_data(self):
        client, results, errors = self.run_with_server_latency(602182.74)
        client.download.assert_not_called()
        client.upload.assert_not_called()
        self.assertEqual(results, [])
        self.assertIn("valid latency reading", errors[0])

    def test_high_but_valid_latency_is_still_reported(self):
        _, results, errors = self.run_with_server_latency(905.89)
        self.assertEqual(errors, [])
        self.assertEqual(results, ["Download: 13.41 Mbps\nUpload: 2.35 Mbps\nLatency: 905.89 ms"])

    def test_saved_history_masks_probe_penalties_and_preserves_other_measurements(self):
        self.assertEqual(
            display_speed_test_result("Download: 0.77 Mbps\nUpload: 3.01 Mbps\nPing: 602182.74 ms"),
            "Download: 0.77 Mbps\nUpload: 3.01 Mbps\nLatency: Unavailable",
        )
        self.assertEqual(display_speed_test_result("Ping: 53.31 ms"), "Latency: 53.31 ms")
