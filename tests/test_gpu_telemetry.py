"""GPU data parsing, fallback selection and worker error handling without changing hardware."""

import subprocess
import unittest
from unittest.mock import Mock, patch

import requests

from src.core.gpu_telemetry import GpuSampler, aggregate_engines, lhm_gpu_reading, nvidia_reading, parse_lhm_tree, percentage
from src.core.workers import SensorWorker


class GpuTelemetryTests(unittest.TestCase):
    def test_percentages_preserve_zero_and_reject_invalid_or_temperature_values(self):
        self.assertEqual(percentage("0 %"), 0)
        self.assertEqual(percentage("12,5 %"), 12.5)
        for value in (None, "nan", "inf", "-1", "101", "65 °C", "1550 MHz"):
            self.assertIsNone(percentage(value))

    def test_equal_sensor_names_keep_their_types_and_temperature_cannot_be_load(self):
        data = {"Text": "Computer", "Children": [{"Text": "NVIDIA GPU", "Children": [
            {"Text": "Temperatures", "Children": [{"Text": "GPU Core", "Value": "65 °C"}]},
            {"Text": "Load", "Children": [{"Text": "GPU Core", "Value": "12.5 %"}, {"Text": "GPU Memory", "Value": "90 %"}]},
            {"Text": "Clocks", "Children": [{"Text": "GPU Core", "Value": "1550 MHz"}]},
        ]}]}
        sensors = parse_lhm_tree(data)
        self.assertEqual(len(sensors), 4)
        self.assertEqual(lhm_gpu_reading(sensors)["utilization"], 12.5)
        self.assertIsNone(lhm_gpu_reading({key: value for key, value in sensors.items() if "Load" not in key}))

    def test_gpu_counter_aggregation_sums_processes_per_engine_not_all_engine_types(self):
        suffix = "luid_0x00000000_0x0000abcd_phys_0_"
        rows = [("pid_1_" + suffix + "eng_0_engtype_3D", 20), ("pid_2_" + suffix + "eng_0_engtype_3D", 25),
                ("pid_1_" + suffix + "eng_1_engtype_Copy", 30), ("malformed", 100)]
        self.assertEqual(aggregate_engines(rows), 45)
        rows.append(("pid_3_" + suffix + "eng_0_engtype_3D", 90))
        self.assertEqual(aggregate_engines(rows), 100)
        self.assertIsNone(aggregate_engines([("unknown", 3)]))

    def test_multiple_nvidia_adapters_select_busiest_and_keep_temperature_and_vram(self):
        reading = nvidia_reading('Idle GPU, 0, 40, 500, 8192\nBusy GPU, 58, 65, 4096, 8192\nUnavailable GPU, N/A, N/A, N/A, N/A\n')
        self.assertEqual(reading["utilization"], 58)
        self.assertIn("Busy GPU", reading["details"])
        self.assertIn("65 °C", reading["details"])
        self.assertIn("4.0/8.0 GB", reading["details"])
        self.assertIsNone(nvidia_reading("Driver failure"))

    def test_windows_native_zero_is_a_valid_reading_without_external_tools(self):
        sampler = GpuSampler()
        counter = Mock()
        counter.sample.return_value = 0
        with patch("src.core.gpu_telemetry.sys.platform", "win32"), patch("src.core.gpu_telemetry.WindowsGpuCounters", return_value=counter):
            reading = sampler.sample()
        self.assertEqual(reading["utilization"], 0)
        self.assertIn("Windows GPU", reading["details"])
        sampler.close()
        counter.close.assert_called_once()

    def test_native_counter_failure_uses_nvidia_with_bounded_timeout(self):
        sampler = GpuSampler()
        sampler.nvidia_checked = True
        sampler.nvidia_path = "/fixture/nvidia-smi"
        with (patch("src.core.gpu_telemetry.sys.platform", "win32"),
              patch("src.core.gpu_telemetry.WindowsGpuCounters", side_effect=OSError("No WDDM counters")),
              patch("src.core.gpu_telemetry.run_command", return_value=subprocess.CompletedProcess([], 0, "Fixture GPU, 10, 55, 1024, 8192")) as run):
            reading = sampler.sample()
        self.assertEqual(reading["utilization"], 10)
        self.assertEqual(run.call_args.kwargs["timeout"], 3)
        self.assertEqual(run.call_args.args[0][0], "/fixture/nvidia-smi")

    def test_unavailable_native_tools_produce_an_explicit_unavailable_value(self):
        sampler = GpuSampler()
        sampler.nvidia_checked = True
        with patch("src.core.gpu_telemetry.sys.platform", "win32"), patch("src.core.gpu_telemetry.WindowsGpuCounters", side_effect=OSError("Unsupported driver")):
            reading = sampler.sample()
        self.assertIsNone(reading["utilization"])
        self.assertIn("unavailable", reading["details"])

    def test_missing_lhm_does_not_prevent_worker_gpu_updates(self):
        sampler = Mock()
        sampler.sample.return_value = {"utilization": 32, "details": "Fixture GPU"}
        worker = SensorWorker(sampler)
        gpu, sensors = [], []
        worker.gpu_ready.connect(gpu.append)
        worker.finished.connect(sensors.append)
        with patch("src.core.workers.requests.Session") as session:
            session.return_value.__enter__.return_value.get.side_effect = requests.ConnectionError("Fixture LHM unavailable")
            worker.run()
        self.assertEqual(gpu, [{"utilization": 32, "details": "Fixture GPU"}])
        self.assertEqual(sensors, [None])

    def test_worker_emits_clear_failure_if_driver_reader_raises(self):
        sampler = Mock()
        sampler.sample.side_effect = OSError("Fixture driver error")
        worker = SensorWorker(sampler)
        results = []
        worker.gpu_ready.connect(results.append)
        with patch("src.core.workers.requests.Session") as session:
            session.return_value.__enter__.return_value.get.side_effect = requests.ConnectionError("Fixture offline")
            worker.run()
        self.assertIsNone(results[0]["utilization"])
