"""Read-only GPU telemetry; no driver installation or system configuration changes."""

import csv
import ctypes
from ctypes import wintypes
import io
import math
import os
from pathlib import Path
import re
import shutil
import sys
import time

from src.utils.helpers import run_command


class _PdhValueData(ctypes.Union):
    _fields_ = [("doubleValue", ctypes.c_double), ("largeValue", ctypes.c_longlong)]


class _PdhCounterValue(ctypes.Structure):
    _anonymous_ = ("value",)
    _fields_ = [("status", ctypes.c_uint32), ("value", _PdhValueData)]


class _PdhCounterItem(ctypes.Structure):
    _fields_ = [("name", wintypes.LPWSTR), ("value", _PdhCounterValue)]


def percentage(value):
    try:
        value = float(str(value).strip().rstrip("%").strip().replace(",", "."))
    except (ValueError, TypeError):
        return None
    return value if math.isfinite(value) and 0 <= value <= 100 else None


def parse_lhm_tree(data):
    """Keep the hardware path so equal clock, temperature and load names cannot collide."""
    sensors = {}
    count = 0

    def walk(node, parents=()):
        nonlocal count
        count += 1
        if count > 10000 or len(parents) > 30 or not isinstance(node, dict):
            return
        name = str(node.get("Text", ""))[:256]
        path = parents + (name,)
        children = node.get("Children")
        if isinstance(children, list) and children:
            for child in children:
                walk(child, path)
        elif node.get("Value") not in (None, "", "-") and name:
            key = " / ".join(path)
            if key in sensors:
                key += " / " + str(count)
            sensors[key] = {"name": name, "value": str(node["Value"])[:128],
                            "type": " / ".join(parents[-2:]) or "Other", "path": list(path), "unit": ""}

    walk(data)
    return sensors


def lhm_gpu_reading(sensors):
    candidates = []
    for key, info in (sensors or {}).items():
        if not isinstance(info, dict):
            continue
        name = str(info.get("name", key)).casefold()
        context = " ".join(str(part) for part in info.get("path", [])).casefold() + " " + str(key).casefold()
        value = str(info.get("value", ""))
        if not any(word in context for word in ("gpu", "nvidia", "radeon", "graphics")) or "%" not in value:
            continue
        if any(word in name for word in ("memory", "fan", "power", "bus")):
            continue
        load = percentage(value)
        if load is None or not any(word in name for word in ("core", "3d", "total", "load", "utilization")):
            continue
        candidates.append((2 if "core" in name else 1, load))
    if candidates:
        _, load = max(candidates)
        return {"utilization": load, "details": "GPU core load · LibreHardwareMonitor"}
    return None


def aggregate_engines(rows):
    """Sum process usage for each physical engine; report the busiest engine."""
    engines = {}
    for name, value in rows:
        match = re.search(r"(luid_0x[0-9a-f]+_0x[0-9a-f]+_phys_\d+_eng_\d+)(?:_|$)", name, re.I)
        load = percentage(value)
        if match and load is not None:
            key = match.group(1).casefold()
            engines[key] = engines.get(key, 0) + load
    return min(100.0, max(engines.values())) if engines else None


class WindowsGpuCounters:
    """Persistent PDH query uses English names even on localised Windows systems."""
    ENGINE_COUNTER = r"\GPU Engine(*)\Utilization Percentage"
    DEDICATED_MEMORY_COUNTER = r"\GPU Adapter Memory(*)\Dedicated Usage"  # bytes per adapter

    def __init__(self, counter=ENGINE_COUNTER, aggregate=None):
        self.aggregate = aggregate or aggregate_engines
        library = Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32/pdh.dll"
        self.api = ctypes.WinDLL(str(library), use_last_error=True)
        self.query = wintypes.HANDLE()
        self.counter = wintypes.HANDLE()
        self.api.PdhOpenQueryW.argtypes = [wintypes.LPCWSTR, ctypes.c_size_t, ctypes.POINTER(wintypes.HANDLE)]
        self.api.PdhAddEnglishCounterW.argtypes = [wintypes.HANDLE, wintypes.LPCWSTR, ctypes.c_size_t, ctypes.POINTER(wintypes.HANDLE)]
        self.api.PdhCollectQueryData.argtypes = [wintypes.HANDLE]
        self.api.PdhGetFormattedCounterArrayW.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                                                         ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
        self.api.PdhCloseQuery.argtypes = [wintypes.HANDLE]
        try:
            if self.api.PdhOpenQueryW(None, 0, ctypes.byref(self.query)) != 0:
                raise OSError("Windows GPU performance query is unavailable")
            if self.api.PdhAddEnglishCounterW(self.query, counter, 0, ctypes.byref(self.counter)) != 0:
                raise OSError("The display driver does not expose Windows GPU counters")
            self.api.PdhCollectQueryData(self.query)
        except Exception:
            self.close()
            raise

    def sample(self):
        if self.api.PdhCollectQueryData(self.query) != 0:
            return None

        size, count = wintypes.DWORD(), wintypes.DWORD()
        status = self.api.PdhGetFormattedCounterArrayW(self.counter, 0x200, ctypes.byref(size), ctypes.byref(count), None)
        if status & 0xFFFFFFFF != 0x800007D2 or not 0 < size.value <= 16 * 1024 * 1024:
            return None
        buffer = ctypes.create_string_buffer(size.value)
        if self.api.PdhGetFormattedCounterArrayW(self.counter, 0x200, ctypes.byref(size), ctypes.byref(count), buffer) != 0:
            return None
        if count.value > len(buffer) // ctypes.sizeof(_PdhCounterItem):
            return None
        items = ctypes.cast(buffer, ctypes.POINTER(_PdhCounterItem))
        return self.aggregate([(items[index].name or "", items[index].value.doubleValue) for index in range(count.value)
                               if items[index].value.status in (0, 1)])

    def close(self):
        if self.query:
            self.api.PdhCloseQuery(self.query)
            self.query = wintypes.HANDLE()

    def __del__(self):
        if getattr(self, "query", None):
            self.close()


def largest_value(rows):
    """Biggest per-adapter value (e.g. dedicated video memory in use), or None."""
    values = [value for _, value in rows if isinstance(value, (int, float)) and math.isfinite(value) and value >= 0]
    return max(values) if values else None


def nvidia_reading(output):
    values = []
    for row in csv.reader(io.StringIO(output), skipinitialspace=True):
        if len(row) != 5:
            continue
        name, load, temperature, used, total = [part.strip() for part in row]
        load = percentage(load)
        if load is None:
            continue
        details = [name[:160], "NVIDIA GPU load"]
        try:
            degrees = float(temperature)
            if math.isfinite(degrees) and 0 <= degrees <= 150:
                details.append(f"{degrees:.0f} °C")
            used_mb, total_mb = float(used), float(total)
            if math.isfinite(total_mb) and math.isfinite(used_mb) and total_mb > 0 and 0 <= used_mb <= total_mb:
                details.append(f"VRAM {used_mb / 1024:.1f}/{total_mb / 1024:.1f} GB")
        except ValueError:
            pass
        values.append({"utilization": load, "details": " · ".join(details)})
    return max(values, key=lambda value: value["utilization"]) if values else None


class GpuSampler:
    def __init__(self):
        self.counters = None
        self.retry_after = 0
        self.nvidia_retry_after = 0
        self.nvidia_path = None
        self.nvidia_checked = False

    def sample(self, sensors=None):
        sensor = lhm_gpu_reading(sensors)
        if sensor:
            return sensor
        if sys.platform == "win32" and time.monotonic() >= self.retry_after:
            try:
                if self.counters is None:
                    self.counters = WindowsGpuCounters()
                value = self.counters.sample()
                if value is not None:
                    return {"utilization": value, "details": "Windows GPU engines · busiest engine across adapters"}
            except (OSError, AttributeError):
                self.close()
                self.retry_after = time.monotonic() + 30
        if not self.nvidia_checked:
            candidates = []
            if os.name == "nt":
                candidates = [Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32/nvidia-smi.exe",
                              Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "NVIDIA Corporation/NVSMI/nvidia-smi.exe"]
            self.nvidia_path = next((str(path) for path in candidates if path.is_file()), None) or shutil.which("nvidia-smi")
            self.nvidia_checked = True
        if self.nvidia_path and time.monotonic() >= self.nvidia_retry_after:
            try:
                result = run_command([self.nvidia_path, "--query-gpu=name,utilization.gpu,temperature.gpu,memory.used,memory.total",
                                      "--format=csv,noheader,nounits"], timeout=3)
                if result.returncode == 0:
                    reading = nvidia_reading(result.stdout)
                    if reading:
                        return reading
                self.nvidia_retry_after = time.monotonic() + 30
            except (OSError, ValueError):
                self.nvidia_retry_after = time.monotonic() + 30
        if sys.platform.startswith("linux"):
            loads = []
            for path in Path("/sys/class/drm").glob("card[0-9]*/device/gpu_busy_percent"):
                try:
                    value = percentage(path.read_text().strip())
                    if value is not None:
                        loads.append(value)
                except OSError:
                    continue
            if loads:
                return {"utilization": max(loads), "details": "Linux GPU busy counters · busiest adapter"}
        return {"utilization": None, "details": "GPU load unavailable from the display driver. Optional LibreHardwareMonitor can provide additional sensors."}

    def close(self):
        if self.counters is not None:
            self.counters.close()
            self.counters = None


def primary_gpu():
    """``(name, dedicated video memory in GB)`` of the largest graphics card; ``(None, None)`` if unknown.

    Windows: the driver's ``HardwareInformation.qwMemorySize`` registry value (accurate above 4 GB, unlike
    WMI's AdapterRAM).  Linux: amdgpu's sysfs counter, then nvidia-smi.  Integrated graphics report None.
    """
    cards = []  # (bytes, name)
    if sys.platform == "win32":
        try:
            import winreg
            base = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base) as root:
                index = 0
                while True:
                    try:
                        sub = winreg.EnumKey(root, index)
                    except OSError:
                        break
                    index += 1
                    try:
                        with winreg.OpenKey(root, sub) as adapter:
                            value, _ = winreg.QueryValueEx(adapter, "HardwareInformation.qwMemorySize")
                            try:
                                name = winreg.QueryValueEx(adapter, "DriverDesc")[0]
                            except OSError:
                                name = None
                            if isinstance(value, int) and value > 0:
                                cards.append((value, name))
                    except OSError:
                        continue
        except OSError:
            pass
    elif sys.platform.startswith("linux"):
        for path in Path("/sys/class/drm").glob("card[0-9]*/device/mem_info_vram_total"):
            try:
                cards.append((int(path.read_text().strip()), "AMD Radeon"))
            except (OSError, ValueError):
                continue
    if not cards:
        tool = shutil.which("nvidia-smi")
        if tool:
            try:
                result = run_command([tool, "--query-gpu=memory.total,name", "--format=csv,noheader,nounits"], timeout=3)
                for line in result.stdout.splitlines():
                    total, _, name = line.partition(",")
                    if total.strip():
                        cards.append((int(float(total)) * 1024 * 1024, name.strip() or None))
            except (OSError, ValueError):
                pass
    if not cards:
        return None, None
    size, name = max(cards, key=lambda card: card[0])
    return name, round(size / 2 ** 30, 1)


def gpu_memory_gb():
    """Dedicated video memory of the largest graphics card in GB, or None if it can't be read."""
    return primary_gpu()[1]
