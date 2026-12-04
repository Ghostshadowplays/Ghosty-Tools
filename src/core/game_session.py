"""Measure a game while it runs and explain what limits its performance.

Everything here observes from outside the game: system counters, plus Intel PresentMon (which reads frame
timings Windows already records).  Nothing is injected into the game, so anti-cheat systems aren't affected.
"""

from __future__ import annotations

import functools
import hashlib
import json
import math
import os
import re
import statistics
import subprocess
import sys
import threading
import time
from array import array
from datetime import datetime
from pathlib import Path
import logging

from src.utils.helpers import get_config_dir

logger = logging.getLogger(__name__)

MIN_SESSION_SECONDS = 60          # shorter runs (menus, crashes, launchers) aren't reported
SAMPLE_SECONDS = 2
MAX_REPORTS = 50
MAX_TIPS = 7

PRESENTMON_VERSION = "2.6.0"
PRESENTMON_FILE = f"PresentMon-{PRESENTMON_VERSION}-x64.exe"
PRESENTMON_URL = (f"https://github.com/GameTechDev/PresentMon/releases/download/v{PRESENTMON_VERSION}/"
                  f"{PRESENTMON_FILE}")
PRESENTMON_SHA256 = "b2a706bc6ad475749e3b7e3409263aa1e6906d45bdcf993f6dbc0f660188f1af"
PERFORMANCE_LOG_USERS_SID = "S-1-5-32-559"   # Windows group allowed to read frame timings without admin
SESSION_NAME = "GhostyToolsFrames"

COMMON_CAPS = (30, 60, 75, 120, 144, 165, 240, 360)


# ── PresentMon setup ───────────────────────────────────────────────────────

def tools_dir() -> Path:
    path = Path(get_config_dir()) / "tools"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def presentmon_path() -> str | None:
    """The verified PresentMon copy Ghosty downloaded, or None."""
    path = tools_dir() / PRESENTMON_FILE
    try:
        return str(path) if path.is_file() and _sha256(path) == PRESENTMON_SHA256 else None
    except OSError:
        return None


def _signed_by_intel(path: Path) -> bool:
    if sys.platform != "win32":
        return True
    from src.utils.helpers import clean_powershell_environment
    quoted = str(path).replace("'", "''")  # PowerShell single-quoted string
    script = (f"$s = Get-AuthenticodeSignature -LiteralPath '{quoted}'; "
              "if ($s.Status -eq 'Valid' -and $s.SignerCertificate.Subject -like 'CN=Intel Corporation*') "
              "{ 'ok' } else { 'bad: ' + $s.Status + ' ' + $s.SignerCertificate.Subject }")
    env = dict(os.environ)
    clean_powershell_environment(env)  # a PowerShell 7 module path stops 5.1 loading Get-AuthenticodeSignature
    try:
        result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                                capture_output=True, text=True, timeout=60, env=env,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError) as error:
        logger.warning("PresentMon signature check couldn't run: %s", error)
        return False
    if result.stdout.strip() == "ok":
        return True
    logger.warning("PresentMon signature check failed: %s %s", result.stdout.strip()[:200], result.stderr.strip()[:300])
    return False


def download_presentmon(on_progress=lambda done, total: None, *, http=None) -> str:
    """Download PresentMon from Intel's GitHub release; keep it only if the checksum and signature match."""
    import requests
    http = http or requests
    folder = tools_dir()
    partial = folder / (PRESENTMON_FILE + ".part")
    with http.get(PRESENTMON_URL, stream=True, timeout=(10, 120)) as response:
        response.raise_for_status()
        total = int(response.headers.get("Content-Length") or 0)
        done = 0
        with open(partial, "wb") as handle:
            for block in response.iter_content(1 << 16):
                handle.write(block)
                done += len(block)
                on_progress(done, total)
    if _sha256(partial) != PRESENTMON_SHA256:
        partial.unlink(missing_ok=True)
        raise RuntimeError("The downloaded file didn't match Intel's published checksum, so it was deleted.")
    if not _signed_by_intel(partial):
        partial.unlink(missing_ok=True)
        raise RuntimeError("The downloaded file isn't validly signed by Intel, so it was deleted.")
    final = folder / PRESENTMON_FILE
    os.replace(partial, final)
    return str(final)


@functools.lru_cache(maxsize=1)
def can_read_frame_times() -> bool:
    """True if this process may start a frame-timing trace (administrator or Performance Log Users).

    Cached: group membership in a Windows sign-in token only changes when the user signs in again."""
    if sys.platform != "win32":
        return False
    from src.utils.helpers import is_admin
    if is_admin():
        return True
    try:
        result = subprocess.run(["whoami", "/groups", "/fo", "csv", "/nh"], capture_output=True, text=True,
                                timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return PERFORMANCE_LOG_USERS_SID in result.stdout
    except (OSError, subprocess.SubprocessError):
        return False


def current_user_sid() -> str | None:
    try:
        result = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, text=True,
                                timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        match = re.search(r"S-1-5-[\d-]+", result.stdout)
        return match.group(0) if match else None
    except (OSError, subprocess.SubprocessError):
        return None


def _run_elevated_powershell(command: str) -> tuple[bool, str]:
    """Run one PowerShell command with a UAC prompt and wait for it.  (ok, message)."""
    outer = ("try { $p = Start-Process powershell -Verb RunAs -Wait -PassThru -WindowStyle Hidden "
             f"-ArgumentList '-NoProfile','-NonInteractive','-Command',\"{command}\"; exit $p.ExitCode }} "
             "catch { Write-Output $_.Exception.Message; exit 1223 }")
    try:
        result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", outer],
                                capture_output=True, text=True, timeout=300,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError) as error:
        return False, str(error)
    if result.returncode == 0:
        return True, ""
    if result.returncode == 1223:
        return False, "The administrator prompt was cancelled."
    return False, (result.stdout or result.stderr).strip() or f"exit code {result.returncode}"


def set_frame_time_permission(enable: bool) -> tuple[bool, str]:
    """Add (or remove) this user to Windows' Performance Log Users group.  Takes effect after signing in again."""
    sid = current_user_sid()
    if not sid:
        return False, "Couldn't identify your Windows account."
    verb = "Add-LocalGroupMember" if enable else "Remove-LocalGroupMember"
    # The user's SID is resolved here, before elevation, so a different admin account typing its
    # password in the UAC prompt still changes *this* user's membership.
    command = (f"{verb} -SID {PERFORMANCE_LOG_USERS_SID} -Member {sid} -ErrorAction Stop")
    ok, message = _run_elevated_powershell(command)
    if not ok and enable and "already a member" in message.lower():
        return True, ""
    return ok, message


# ── Frame timings ──────────────────────────────────────────────────────────

class FrameParser:
    """Turns PresentMon CSV lines into frame times (ms) per swap chain."""

    def __init__(self):
        self.columns: dict[str, int] | None = None
        self.by_chain: dict[str, array] = {}

    def feed(self, line: str) -> float | None:
        line = line.strip()
        if not line:
            return None
        parts = line.split(",")
        if self.columns is None:
            if "Application" in parts and "ProcessID" in parts:
                self.columns = {name: index for index, name in enumerate(parts)}
            return None
        index = self.columns.get("FrameTime", self.columns.get("MsBetweenPresents"))
        if index is None or index >= len(parts):
            return None
        try:
            value = float(parts[index])
        except ValueError:
            return None  # "NA" on the first frame of a swap chain
        if not 0 < value < 5000:
            return None
        chain_index = self.columns.get("SwapChainAddress")
        chain = parts[chain_index] if chain_index is not None and chain_index < len(parts) else ""
        self.by_chain.setdefault(chain, array("f")).append(value)
        return value

    def frame_times(self) -> list[float]:
        """Frames from the game's main swap chain (the one that presented most)."""
        if not self.by_chain:
            return []
        return list(max(self.by_chain.values(), key=len))


class FrameRecorder:
    """Runs PresentMon for one process and collects its frame times in the background."""

    def __init__(self, pid: int, executable: str | None = None):
        self.pid = pid
        self.executable = executable or presentmon_path()
        self.parser = FrameParser()
        self.process = None
        self.error = ""
        self._window = []
        self._lock = threading.Lock()

    def start(self) -> bool:
        if not self.executable:
            self.error = "PresentMon isn't set up."
            return False
        if not can_read_frame_times():
            self.error = "Windows hasn't given Ghosty permission to read frame timings yet."
            return False
        args = [self.executable, "--process_id", str(self.pid), "--output_stdout", "--v2_metrics",
                "--no_console_stats", "--session_name", SESSION_NAME, "--stop_existing_session",
                "--terminate_on_proc_exit", "--no_track_input"]
        try:
            self.process = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                            bufsize=1, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError as error:
            self.error = f"PresentMon couldn't start: {error}"
            return False
        threading.Thread(target=self._read, daemon=True).start()
        return True

    def _read(self):
        for line in self.process.stdout:
            value = self.parser.feed(line)
            if value is not None:
                with self._lock:
                    self._window.append(value)
        if not self.parser.by_chain:
            try:
                self.process.wait(timeout=5)
                details = (self.process.stderr.read() or "").strip().splitlines()
            except (OSError, ValueError, subprocess.TimeoutExpired):
                details = []
            errors = [line for line in details if "error" in line.lower()]
            self.error = f"PresentMon: {(errors or details or ['stopped without recording frames'])[-1][:200]}"

    def fps_since_last(self) -> float | None:
        """Average frame rate since the previous call (for the timeline)."""
        with self._lock:
            window, self._window = self._window, []
        if not window:
            return None
        return round(1000.0 / (sum(window) / len(window)), 1)

    def stop(self):
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
        if self.executable and sys.platform == "win32":
            try:  # make sure the trace session doesn't linger if PresentMon was killed
                subprocess.run([self.executable, "--terminate_existing_session", "--session_name", SESSION_NAME],
                               capture_output=True, timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except (OSError, subprocess.SubprocessError):
                pass


# ── System sampling ────────────────────────────────────────────────────────

class SystemSampler:
    """Processor, memory, graphics card and temperature readings every few seconds."""

    def __init__(self, pid: int):
        import psutil
        self.psutil = psutil
        self.cores = psutil.cpu_count() or 1
        try:
            self.process = psutil.Process(pid)
            self.process.cpu_percent(None)
        except psutil.Error:
            self.process = None
        psutil.cpu_percent(None, percpu=True)
        self.engines = self.memory = None
        if sys.platform == "win32":
            from src.core.gpu_telemetry import WindowsGpuCounters, largest_value
            try:
                self.engines = WindowsGpuCounters()
            except (OSError, AttributeError):
                self.engines = None
            try:
                self.memory = WindowsGpuCounters(WindowsGpuCounters.DEDICATED_MEMORY_COUNTER, largest_value)
            except (OSError, AttributeError):
                self.memory = None
        import shutil
        self.nvidia = shutil.which("nvidia-smi") or next(
            (str(path) for path in (Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/nvidia-smi.exe",)
             if path.is_file()), None)

    def _nvidia(self):
        if not self.nvidia:
            return None, None, None
        try:
            result = subprocess.run([self.nvidia, "--query-gpu=utilization.gpu,temperature.gpu,memory.used",
                                     "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=3,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            load, temp, used = [part.strip() for part in result.stdout.splitlines()[0].split(",")][:3]
            return float(load), float(temp), float(used) / 1024
        except (OSError, subprocess.SubprocessError, ValueError, IndexError):
            self.nvidia = None
            return None, None, None

    @staticmethod
    def _lhm_gpu_temperature():
        try:
            import requests
            from src.core.gpu_telemetry import parse_lhm_tree
            sensors = parse_lhm_tree(requests.get("http://localhost:8085/data.json", timeout=0.5).json())
        except Exception:
            return None
        for info in sensors.values():
            context = " ".join(info.get("path", [])).casefold()
            if ("gpu" in context or "radeon" in context) and "temperature" in context and "°c" in info["value"].casefold():
                try:
                    return float(info["value"].split()[0].replace(",", "."))
                except ValueError:
                    continue
        return None

    def sample(self) -> dict:
        cores = self.psutil.cpu_percent(None, percpu=True) or [0]
        game_cpu = None
        if self.process is not None:
            try:
                game_cpu = round(self.process.cpu_percent(None) / self.cores, 1)
            except self.psutil.Error:
                game_cpu = None
        nv_load, nv_temp, nv_used = self._nvidia()
        gpu = self.engines.sample() if self.engines else None
        if gpu is None:
            gpu = nv_load
        vram = self.memory.sample() if self.memory else None
        vram_gb = round(vram / 2 ** 30, 2) if vram else nv_used
        temp = nv_temp if nv_temp is not None else self._lhm_gpu_temperature()
        return {"cpu": round(sum(cores) / len(cores), 1), "cpu_max_core": round(max(cores), 1),
                "game_cpu": game_cpu, "ram": self.psutil.virtual_memory().percent,
                "gpu": None if gpu is None else round(gpu, 1), "vram_gb": vram_gb,
                "gpu_temp": temp}

    def close(self):
        for counter in (self.engines, self.memory):
            if counter is not None:
                counter.close()


def hardware_snapshot() -> dict:
    import psutil
    from src.core.gpu_telemetry import primary_gpu
    try:
        from src.utils.helpers import get_cpu_name
        cpu = get_cpu_name()
    except Exception:
        cpu = None
    name, vram = primary_gpu()
    try:
        laptop = psutil.sensors_battery() is not None
    except Exception:
        laptop = None  # unknown
    return {"gpu": name, "vram_gb": vram, "cpu": cpu, "cores": psutil.cpu_count(logical=False),
            "threads": psutil.cpu_count(), "ram_gb": round(psutil.virtual_memory().total / 2 ** 30),
            "laptop": laptop}


# ── Analysis ───────────────────────────────────────────────────────────────

def _median(values):
    values = [value for value in values if value is not None]
    return statistics.median(values) if values else None


WARMUP_MS = 30_000    # loading into the game, compiling shaders
SHUTDOWN_MS = 5_000   # quitting: menus, saving, the window closing


def _trim_load_and_quit(times: list[float]) -> list[float]:
    """Drop the first 30 s and last 5 s of frames when the session is long enough.

    Loading screens and quitting make a few very slow frames that aren't what playing feels like; left in,
    they drag the '1% low' down and report stutter in a game that ran smoothly."""
    if sum(times) < WARMUP_MS + SHUTDOWN_MS + 60_000:
        return times  # under ~1.5 min: keep everything rather than judge from too little
    start, elapsed = 0, 0.0
    while elapsed < WARMUP_MS:
        elapsed += times[start]
        start += 1
    end, elapsed = len(times), 0.0
    while elapsed < SHUTDOWN_MS:
        end -= 1
        elapsed += times[end]
    return times[start:end]


def frame_stats(frame_times: list[float]) -> dict | None:
    """Average FPS and '1% low' (the frame rate of the slowest 1% of frames), leaving out loading and quitting."""
    times = [value for value in frame_times if value > 0]
    if len(times) < 100:
        return None
    times = _trim_load_and_quit(times)
    average = 1000.0 / (sum(times) / len(times))
    worst = sorted(times, reverse=True)[:max(1, len(times) // 100)]  # the slowest 1% of frames
    return {"avg": round(average, 1), "low1": round(1000.0 / (sum(worst) / len(worst)), 1), "frames": len(times)}


def upscaler_for(gpu_name: str | None) -> str:
    name = (gpu_name or "").lower()
    if "rtx" in name:
        return "DLSS (Quality mode)"
    if "arc" in name and "intel" in name:
        return "XeSS (Quality mode)"
    if "radeon" in name or "amd" in name:
        return "FSR (Quality mode)"
    return "FSR or XeSS (Quality mode)"


def _cap_near(fps: float, refresh: float | None, game_cap: float | None = None) -> float | None:
    caps = set(COMMON_CAPS) | ({game_cap} if game_cap else set())
    if refresh:
        caps.update({round(refresh), round(refresh) - 3})  # V-Sync, or the usual G-Sync/FreeSync cap
    for cap in sorted(caps):
        if abs(fps - cap) <= max(1.0, cap * 0.015):
            return cap
    return None


# Settings a tip can be about; a general tip is dropped when a game-specific tip covers the same setting.
SETTING_TOPICS = ("texture", "ray tracing", "shadow", "reflection", "volumetric", "fog", "ambient occlusion",
                  "dlss", "fsr", "upscal", "super resolution", "render scale", "resolution scale",
                  "view distance", "draw distance", "render distance", "crowd", "frame rate", "fps",
                  "anti-alias", "msaa", "reflex", "grass", "foliage", "vegetation", "lod", "level of detail")


def _topics(tip: str) -> set[str]:
    text = tip.lower()
    return {topic for topic in SETTING_TOPICS if topic in text}


# Which part of a game's settings profile answers each finding.
PROFILE_KEYS = {"gpu": "gpu", "low": "gpu", "cpu": "cpu", "vram": "vram", "stutter": "stutter",
                "capped": "headroom", "balanced": "headroom"}


def analyse(samples: list[dict], frames: dict | None, hardware: dict, refresh_hz: float | None = None,
            profile: dict | None = None) -> dict:
    """Find what limits the game and turn it into in-game settings advice.

    ``profile`` is the game's entry from ``game_settings_db`` — its tips (named after the game's own menus)
    come before the general ones."""
    profile = profile or {}
    gpu = _median([s.get("gpu") for s in samples])
    core = _median([s.get("cpu_max_core") for s in samples])
    cpu_total = _median([s.get("cpu") for s in samples])
    ram_peak = max((s.get("ram") or 0 for s in samples), default=0)
    vram_peak = max((s.get("vram_gb") or 0 for s in samples), default=0)
    temp_peak = max((s.get("gpu_temp") or 0 for s in samples), default=0) or None
    vram_total = hardware.get("vram_gb")
    upscaler = upscaler_for(hardware.get("gpu"))
    findings, advice_for = [], {}

    def add(key, title, detail, advice):
        findings.append({"key": key, "title": title, "detail": detail})
        advice_for[key] = advice

    fps = frames["avg"] if frames else None
    cap = _cap_near(fps, refresh_hz, profile.get("fps_cap")) if fps else None
    hot = temp_peak is not None and temp_peak >= (83 if "nvidia" in (hardware.get("gpu") or "").lower() else 88)
    if hot:
        cooling = []
        if cap:
            lower = max(30, int(cap * 0.75) // 5 * 5)
            if lower < cap:
                cooling.append(f"The game is already held at {cap:g} FPS. Capping it lower (about {lower} FPS) "
                               "would cut the heat further, at the cost of some smoothness.")
        else:
            cooling.append("Cap the frame rate in the game's settings — fewer frames means less heat and "
                           "steadier play.")
        cooling.append("Clean dust from the PC's fans and filters and make sure air can flow in and out.")
        if hardware.get("laptop") is not False:  # unknown (older reports) still gets it
            cooling.append("On a laptop, play on a hard surface or a cooling pad, plugged in.")
        add("thermal", "Your graphics card is running hot",
            f"It reached {temp_peak:.0f} °C. Graphics cards slow themselves down to cool off, which costs frames.",
            cooling)
    if vram_total and vram_peak >= vram_total * 0.94:
        add("vram", "Video memory is full",
            f"The game used {vram_peak:.1f} of {vram_total:g} GB. When video memory runs out, the game has to "
            "swap textures in and out, which causes stutter.",
            ["Lower Texture Quality one step — it's the biggest video-memory saver and barely changes the look "
             "at normal viewing distance.",
             "Turn off Ray Tracing if it's on — it needs a lot of extra video memory.",
             "Close other programs that use the graphics card (web browsers, video, Wallpaper Engine)."])
    if ram_peak >= 90:
        add("ram", "Your PC's memory (RAM) is nearly full",
            f"RAM use peaked at {ram_peak:.0f}%. Windows starts moving data to the disk, which causes hitches.",
            ["Close web browsers and other apps before playing, or turn on Gaming Mode in Ghosty.",
             f"If this happens often, more RAM would help (this PC has {hardware.get('ram_gb', '?')} GB)."])

    vram_full = any(finding["key"] == "vram" for finding in findings)
    if gpu is not None and gpu >= 90:
        advice = [f"Turn on {upscaler}, or set Render/Resolution Scale to about 85%. This is the biggest single win.",
                  "Lower Shadows to Medium — shadows are one of the most demanding settings.",
                  "Lower Volumetric Fog/Clouds/Lighting and Ambient Occlusion one step."]
        if vram_full:
            advice.append("Lower Reflections one step.")  # ray tracing and textures are already covered above
        else:
            advice += ["Turn off Ray Tracing and lower Reflections if they're on.",
                       "Leave Texture Quality alone — with video memory to spare it costs little speed."]
        add("gpu", "Your graphics card is the limit",
            f"It was busy {gpu:.0f}% of the time, so it can't draw frames any faster.", advice)
    elif gpu is not None and gpu < 80 and core is not None and core >= 85 and not cap:
        add("cpu", "Your processor is the limit",
            f"One processor core was {core:.0f}% busy while the graphics card was only {gpu:.0f}% busy, so the "
            "graphics card is waiting for the processor.",
            ["Lower View/Draw Distance and Level of Detail (LOD).",
             "Lower Crowd/NPC Density, Traffic, Physics and Foliage/Grass Density.",
             "Graphics settings like Resolution, Textures and Anti-aliasing can stay high — the graphics card "
             "has spare power.",
             "Close background apps and turn on Gaming Mode to give the game more processor time."])
    elif cap and gpu is not None and gpu < 85:
        add("capped", f"The frame rate is held at {cap:g} FPS",
            f"The game sat at its frame-rate cap (V-Sync or a limit) with the graphics card only {gpu:.0f}% busy.",
            ["Keep the cap: the graphics card is already running hot, so extra detail would only add heat."]
            if hot else
            ["You have spare performance: raise Textures, Shadows or Resolution until the frame rate starts to "
             "drop below the cap — or keep it as is for a cooler, quieter PC."])

    if frames and frames["low1"] < frames["avg"] * 0.5 and frames["avg"] >= 30:
        add("stutter", "Frame pacing is uneven (stutter)",
            f"The slowest 1% of frames ran at {frames['low1']:.0f} FPS against an average of {frames['avg']:.0f}.",
            ([] if cap or hot else  # a cap is already in place, or the heat advice already covers capping
             ["Cap the frame rate a little below your usual average (for example "
              f"{max(30, int(frames['avg'] * 0.85) // 5 * 5)} FPS) — a steady frame rate feels smoother."]) + [
             "Let the game finish compiling shaders on the first launch after an update before judging.",
             "Keep the game on an SSD rather than a hard drive if you can."])
    if fps is not None and fps < 30:
        add("low", "The frame rate is low",
            f"It averaged {fps:.0f} FPS — under 30 feels choppy.",
            [f"Start with a lower preset (Low or Medium), turn on {upscaler}, then raise settings one at a time."])

    if not findings:
        if gpu is None and fps is None:
            add("unknown", "Not enough information",
                "Ghosty couldn't read the graphics card or frame rate for this session.",
                ["Run Ghosty as administrator, or set up frame-rate measurement on the Gaming page."])
        else:
            add("balanced", "Running well — nothing is holding it back",
                "The graphics card and processor both had headroom and nothing ran out of memory.",
                ["You could raise visual settings a step if you'd like it to look better."])

    order = ["thermal", "vram", "ram", "gpu", "cpu", "stutter", "low", "capped", "balanced", "unknown"]
    findings.sort(key=lambda finding: order.index(finding["key"]))
    # Share the tip slots: every finding gets its top tips (the main one three, others two), then leftovers.
    # A game's own tips beat general ones about the same setting, wherever in the report they'd appear.
    game_tips = {key: profile.get(PROFILE_KEYS.get(key, ""), []) for key in (f["key"] for f in findings)}
    game_topics = set().union(set(), *(_topics(tip) for tips_ in game_tips.values() for tip in tips_))
    tips, rest = [], []
    for index, finding in enumerate(findings):
        share = 3 if index == 0 else 2
        general = [tip for tip in advice_for[finding["key"]] if not (_topics(tip) & game_topics)]
        advice = [tip for tip in [*game_tips[finding["key"]], *general] if tip not in tips]
        tips += advice[:share]
        rest += advice[share:]
    tips = (tips + [tip for tip in rest if tip not in tips])[:MAX_TIPS]
    severity = "red" if any(f["key"] in ("thermal", "low") for f in findings) else \
        "amber" if any(f["key"] in ("vram", "ram", "stutter", "gpu", "cpu") for f in findings) else "green"
    return {"verdict": findings[0], "findings": findings, "tips": tips, "level": severity,
            "metrics": {"fps": frames, "gpu_busy": gpu, "cpu_busiest_core": core, "cpu_total": cpu_total,
                        "vram_peak_gb": round(vram_peak, 1) if vram_peak else None, "vram_total_gb": vram_total,
                        "ram_peak": ram_peak or None, "gpu_temp_peak": temp_peak}}


def build_report(game: str, exe: str, started: float, ended: float, samples: list[dict],
                 frame_times: list[float], hardware: dict, refresh_hz: float | None,
                 fps_note: str = "") -> dict:
    from src.core.game_settings_db import lookup
    frames = frame_stats(frame_times)
    profile = lookup(game, os.path.basename(exe))
    report = analyse(samples, frames, hardware, refresh_hz, profile)
    report["settings_profile"] = profile["name"] if profile else None
    report["game_note"] = (profile or {}).get("note", "")
    step = max(1, len(samples) // 300)
    report.update({
        "game": game, "exe": os.path.basename(exe), "started": datetime.fromtimestamp(started).isoformat(timespec="seconds"),
        "duration_s": int(ended - started), "hardware": hardware, "refresh_hz": refresh_hz,
        "fps_note": "" if frames else (fps_note or "Frame rate wasn't measured."),
        "timeline": [{key: sample.get(key) for key in ("t", "fps", "gpu", "cpu_max_core", "vram_gb", "gpu_temp")}
                     for sample in samples[::step]],
    })
    return report


# ── Saved reports ──────────────────────────────────────────────────────────

def reports_dir() -> Path:
    path = Path(get_config_dir()) / "game_reports"
    path.mkdir(parents=True, exist_ok=True)
    return path


def save_report(report: dict) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", report.get("game", "game").lower()).strip("-")[:40] or "game"
    stamp = report.get("started", datetime.now().isoformat()).replace(":", "").replace("-", "")[:15]
    path = reports_dir() / f"{stamp}-{slug}.json"
    path.write_text(json.dumps(report, indent=1), encoding="utf-8")
    old = sorted(reports_dir().glob("*.json"))[:-MAX_REPORTS]
    for stale in old:
        stale.unlink(missing_ok=True)
    return str(path)


def load_reports(limit: int = MAX_REPORTS) -> list[dict]:
    reports = []
    for path in sorted(reports_dir().glob("*.json"), reverse=True)[:limit]:
        try:
            report = json.loads(path.read_text(encoding="utf-8"))
            report["_path"] = str(path)
            reports.append(report)
        except (OSError, ValueError):
            continue
    return reports


def report_context(report: dict) -> str:
    """Plain-text summary for the AI Assistant."""
    metrics, hardware = report.get("metrics", {}), report.get("hardware", {})
    fps = metrics.get("fps") or {}
    lines = [f"Game: {report.get('game')} ({report.get('exe')}), played {report.get('duration_s', 0) // 60} min",
             f"Hardware: {hardware.get('gpu')} ({hardware.get('vram_gb')} GB), {hardware.get('cpu')}, "
             f"{hardware.get('ram_gb')} GB RAM, monitor {report.get('refresh_hz') or '?'} Hz",
             f"Average FPS: {fps.get('avg', 'not measured')}, 1% low: {fps.get('low1', 'not measured')}",
             f"Graphics card busy: {metrics.get('gpu_busy')}%, busiest processor core: {metrics.get('cpu_busiest_core')}%",
             f"Video memory peak: {metrics.get('vram_peak_gb')} of {metrics.get('vram_total_gb')} GB, "
             f"RAM peak: {metrics.get('ram_peak')}%, GPU temperature peak: {metrics.get('gpu_temp_peak')} °C",
             "Ghosty's findings: " + "; ".join(f["title"] for f in report.get("findings", []))]
    return "\n".join(lines) + ("\nPlease suggest the best in-game settings for this game on this PC, naming the "
                               "game's actual settings menu options.")
