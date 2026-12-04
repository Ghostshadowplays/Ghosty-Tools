"""Game detection, frame-time parsing and performance analysis (no real games or PresentMon needed)."""

import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.core import game_session as gs
from src.core.game_library import Game, GameLibrary, epic_games, steam_games

HW = {"gpu": "NVIDIA GeForce RTX 2060", "vram_gb": 6.0, "cpu": "Intel i7", "cores": 6, "threads": 12, "ram_gb": 24}


def samples(n=60, **values):
    base = {"cpu": 30, "cpu_max_core": 50, "game_cpu": 20, "ram": 50, "gpu": 60, "vram_gb": 3.0, "gpu_temp": 65}
    base.update(values)
    return [dict(base, t=i * 2) for i in range(n)]


def steady(fps, n=2000):
    return [1000.0 / fps] * n


class LibraryTests(unittest.TestCase):
    def test_steam_manifests_and_non_games(self):
        with tempfile.TemporaryDirectory() as root:
            library = Path(root) / "Lib"
            (Path(root) / "steamapps").mkdir()
            (Path(root) / "steamapps" / "libraryfolders.vdf").write_text(
                '"libraryfolders" { "1" { "path" "%s" } }' % str(library).replace("\\", "\\\\"))
            apps = library / "steamapps"
            apps.mkdir(parents=True)
            for appid, name, folder in ((1, "Enshrouded", "Enshrouded"),
                                        (2, "Enshrouded Dedicated Server", "EnshroudedServer"),
                                        (3, "Steamworks Common Redistributables", "Steamworks Shared"),
                                        (4, "appid_2881650", "MysteryGame")):
                (apps / f"appmanifest_{appid}.acf").write_text(
                    f'"AppState" {{ "name" "{name}" "installdir" "{folder}" }}')
            names = sorted(game.name for game in steam_games(root))
        self.assertEqual(names, ["Enshrouded", "MysteryGame"])

    def test_epic_manifest(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "a.item").write_text(json.dumps({"DisplayName": "Jackbox", "InstallLocation": r"G:\Jackbox"}))
            Path(folder, "b.item").write_text("not json")
            self.assertEqual([game.name for game in epic_games(folder)], ["Jackbox"])

    def test_matching_ignores_helpers_and_prefers_biggest_process(self):
        root = os.path.normcase(r"e:\steamlibrary\steamapps\common\enshrouded")
        library = GameLibrary([Game("Enshrouded", root, "Steam")])
        game_exe = r"E:\SteamLibrary\steamapps\common\Enshrouded\enshrouded.exe"
        self.assertEqual(library.match(game_exe).name, "Enshrouded")
        self.assertIsNone(library.match(r"E:\SteamLibrary\steamapps\common\Enshrouded\UnityCrashHandler64.exe"))
        self.assertIsNone(library.match(r"E:\SteamLibrary\steamapps\common\EnshroudedOther\game.exe"))
        self.assertIsNone(library.match(r"C:\Windows\explorer.exe"))
        running = library.find_running([(10, r"E:\SteamLibrary\steamapps\common\Enshrouded\tool.exe", 50),
                                        (11, game_exe, 4_000_000_000)])
        self.assertEqual(running.pid, 11)
        self.assertEqual(library.match(r"C:\Riot Games\VALORANT\live\VALORANT-Win64-Shipping.exe").name, "VALORANT")


class FrameTests(unittest.TestCase):
    def test_parser_reads_v2_and_v1_columns_and_main_swap_chain(self):
        parser = gs.FrameParser()
        parser.feed("Application,ProcessID,SwapChainAddress,PresentRuntime,SyncInterval,PresentFlags,"
                    "AllowsTearing,PresentMode,CPUStartTime,FrameTime,CPUBusy")
        parser.feed("game.exe,1,0xA,DXGI,0,0,1,Hardware: Independent Flip,1.0,NA,1")
        for _ in range(5):
            parser.feed("game.exe,1,0xA,DXGI,0,0,1,Hardware: Independent Flip,1.0,16.6,1")
        parser.feed("game.exe,1,0xB,DXGI,0,0,1,Composed,1.0,100,1")
        self.assertEqual(len(parser.frame_times()), 5)
        old = gs.FrameParser()
        old.feed("Application,ProcessID,SwapChainAddress,Runtime,SyncInterval,PresentFlags,Dropped,MsBetweenPresents")
        old.feed("game.exe,1,0xA,DXGI,0,0,0,8.3")
        self.assertAlmostEqual(old.frame_times()[0], 8.3, places=3)

    def test_frame_stats_one_percent_low(self):
        times = steady(100, 990) + [50.0] * 10   # 1% of frames take 50 ms (20 FPS)
        stats = gs.frame_stats(times)
        self.assertAlmostEqual(stats["low1"], 20.0)
        self.assertGreater(stats["avg"], 90)
        self.assertIsNone(gs.frame_stats(steady(60, 50)))  # too few frames to judge


class AnalysisTests(unittest.TestCase):
    def test_gpu_bound_suggests_upscaler_for_this_card(self):
        report = gs.analyse(samples(gpu=98), gs.frame_stats(steady(55)), HW, 144)
        self.assertEqual(report["verdict"]["key"], "gpu")
        self.assertTrue(any("DLSS" in tip for tip in report["tips"]))
        amd = gs.analyse(samples(gpu=98), None, dict(HW, gpu="AMD Radeon RX 6600"), 144)
        self.assertTrue(any("FSR" in tip for tip in amd["tips"]))

    def test_cpu_bound(self):
        report = gs.analyse(samples(gpu=55, cpu_max_core=97), gs.frame_stats(steady(70)), HW, 144)
        self.assertEqual(report["verdict"]["key"], "cpu")
        self.assertTrue(any("View/Draw Distance" in tip for tip in report["tips"]))

    def test_vram_full_comes_first_and_mentions_textures(self):
        report = gs.analyse(samples(gpu=97, vram_gb=5.9), gs.frame_stats(steady(60)), HW, 60)
        self.assertEqual(report["verdict"]["key"], "vram")
        self.assertIn("gpu", [f["key"] for f in report["findings"]])
        self.assertTrue(report["tips"][0].startswith("Lower Texture Quality"))
        self.assertFalse(any(tip.startswith("Leave Texture Quality") for tip in report["tips"]))  # no contradiction
        self.assertEqual(sum("Ray Tracing" in tip for tip in report["tips"]), 1)
        self.assertLessEqual(len(report["tips"]), gs.MAX_TIPS)

    def test_every_finding_gets_advice_within_the_tip_limit(self):
        times = steady(60, 980) + [70.0] * 20
        report = gs.analyse(samples(gpu=97, vram_gb=5.9), gs.frame_stats(times), HW, 144)
        self.assertEqual([f["key"] for f in report["findings"]], ["vram", "gpu", "stutter"])
        self.assertEqual(len(report["tips"]), gs.MAX_TIPS)
        self.assertTrue(any("Cap the frame rate" in tip for tip in report["tips"]))   # stutter advice kept
        self.assertTrue(any("DLSS" in tip for tip in report["tips"]))                 # graphics advice kept

    def test_capped_frame_rate_means_headroom(self):
        report = gs.analyse(samples(gpu=45), gs.frame_stats(steady(60)), HW, 60)
        self.assertEqual(report["verdict"]["key"], "capped")
        self.assertEqual(report["level"], "green")

    def test_hot_gpu_and_stutter(self):
        times = steady(90, 980) + [60.0] * 20
        report = gs.analyse(samples(gpu=70, gpu_temp=87), gs.frame_stats(times), HW, 144)
        keys = [f["key"] for f in report["findings"]]
        self.assertEqual(keys[0], "thermal")
        self.assertIn("stutter", keys)
        self.assertEqual(report["level"], "red")

    def test_loading_and_quitting_are_not_stutter(self):
        # A RuneScape-like session: steady 60 FPS with a loading hitch at 20 s and the window closing at the end.
        smooth = steady(60, 60 * 20) + [150.0] * 20 + steady(60, 60 * 150) + [120.0] * 15
        stats = gs.frame_stats(smooth)
        self.assertGreater(stats["low1"], 50)
        report = gs.analyse(samples(gpu=20, gpu_temp=84), stats, dict(HW, laptop=False), 200)
        self.assertEqual([f["key"] for f in report["findings"]], ["thermal", "capped"])
        self.assertEqual(sum("Cap" in tip or "capping" in tip.lower() for tip in report["tips"]), 1)
        self.assertIn("already held at 60 FPS", report["tips"][0])
        self.assertFalse(any("laptop" in tip for tip in report["tips"]))
        self.assertFalse(any("raise Textures" in tip for tip in report["tips"]))  # no extra heat when hot

    def test_stutter_while_playing_is_still_found(self):
        hitchy = []
        for _ in range(180):  # three minutes, with a 120 ms hitch every second
            hitchy += steady(60, 58) + [120.0]
        stats = gs.frame_stats(hitchy)
        self.assertLess(stats["low1"], 20)
        report = gs.analyse(samples(gpu=60), stats, HW, 144)
        self.assertIn("stutter", [f["key"] for f in report["findings"]])

    def test_laptop_keeps_its_cooling_tip(self):
        report = gs.analyse(samples(gpu=70, gpu_temp=90), gs.frame_stats(steady(90)), dict(HW, laptop=True), 144)
        self.assertTrue(any("laptop" in tip for tip in report["tips"]))

    def test_balanced_and_unknown(self):
        self.assertEqual(gs.analyse(samples(gpu=70), gs.frame_stats(steady(97)), HW, 144)["verdict"]["key"],
                         "balanced")
        unknown = gs.analyse(samples(gpu=None), None, HW, None)
        self.assertEqual(unknown["verdict"]["key"], "unknown")


class ReportTests(unittest.TestCase):
    def test_build_save_load_and_context(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(gs, "get_config_dir", return_value=folder):
            report = gs.build_report("Enshrouded", r"E:\x\enshrouded.exe", 1_000_000, 1_000_900,
                                     samples(400, gpu=98), steady(55), HW, 144)
            self.assertEqual(report["duration_s"], 900)
            self.assertLessEqual(len(report["timeline"]), 400)
            gs.save_report(report)
            loaded = gs.load_reports()
            self.assertEqual(loaded[0]["game"], "Enshrouded")
            text = gs.report_context(loaded[0])
            self.assertIn("RTX 2060", text)
            self.assertIn("in-game settings", text)
            no_fps = gs.build_report("X", "x.exe", 0, 100, samples(gpu=98), [], HW, None, "Needs setup.")
            self.assertEqual(no_fps["fps_note"], "Needs setup.")


class GameProfileTests(unittest.TestCase):
    def test_lookup_by_name_exe_and_longer_titles(self):
        from src.core.game_settings_db import lookup
        self.assertEqual(lookup("Fortnite")["name"], "Fortnite")
        self.assertEqual(lookup("", "FortniteClient-Win64-Shipping.exe")["name"], "Fortnite")
        self.assertEqual(lookup("Call of Duty®: Black Ops 6")["name"], "Call of Duty")
        self.assertEqual(lookup("Minecraft for Windows")["name"], "Minecraft")
        self.assertEqual(lookup("Grand Theft Auto V", "GTA5_Enhanced.exe")["name"], "Grand Theft Auto V")
        self.assertIsNone(lookup("Enshrouded", "enshrouded.exe"))
        self.assertIsNone(lookup("Among Us"))

    def test_every_profile_is_complete(self):
        from src.core.game_settings_db import GAMES
        for game in GAMES:
            for key in ("gpu", "cpu", "vram", "stutter", "headroom"):
                self.assertTrue(game.get(key), f"{game['name']} has no {key} tips")

    def test_game_tips_come_first_and_cap_is_respected(self):
        from src.core.game_settings_db import lookup
        fortnite = gs.analyse(samples(gpu=55, cpu_max_core=97), gs.frame_stats(steady(70)), HW, 144,
                              lookup("Fortnite"))
        self.assertIn("Rendering Mode", fortnite["tips"][0])
        elden = gs.analyse(samples(gpu=60), gs.frame_stats(steady(60)), HW, 144, lookup("Elden Ring"))
        self.assertEqual(elden["verdict"]["key"], "capped")       # Elden Ring's built-in 60 FPS limit
        self.assertIn("60 FPS cap", elden["tips"][0])

    def test_report_records_profile_and_note(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(gs, "get_config_dir", return_value=folder):
            report = gs.build_report("ELDEN RING™", r"C:\x\eldenring.exe", 0, 600, samples(gpu=97),
                                     steady(50), HW, 144)
        self.assertEqual(report["settings_profile"], "Elden Ring")
        self.assertIn("60 FPS", report["game_note"])
        self.assertIn("Ray Tracing Quality", report["tips"][0])

    def test_general_tips_dont_repeat_game_tips(self):
        from src.core.game_settings_db import lookup
        report = gs.analyse(samples(gpu=97, vram_gb=5.9), gs.frame_stats(steady(55)), HW, 144, lookup("Elden Ring"))
        self.assertEqual(sum("texture" in tip.lower() for tip in report["tips"]), 1)
        self.assertEqual(sum("ray tracing" in tip.lower() for tip in report["tips"]), 1)


class DownloadTests(unittest.TestCase):
    class Response:
        def __init__(self, body):
            self.body, self.headers = body, {"Content-Length": str(len(body))}

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def raise_for_status(self):
            pass

        def iter_content(self, size):
            yield self.body

    class Http:
        def __init__(self, body):
            self.body = body

        def get(self, url, **kwargs):
            return DownloadTests.Response(self.body)

    def test_checksum_mismatch_is_deleted(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(gs, "get_config_dir", return_value=folder):
            with self.assertRaises(RuntimeError):
                gs.download_presentmon(http=self.Http(b"not the real file"))
            self.assertEqual(list(Path(folder, "tools").iterdir()), [])
            self.assertIsNone(gs.presentmon_path())

    def test_matching_file_is_kept(self):
        body = b"pretend presentmon"
        with tempfile.TemporaryDirectory() as folder, patch.object(gs, "get_config_dir", return_value=folder), \
                patch.object(gs, "PRESENTMON_SHA256", hashlib.sha256(body).hexdigest()), \
                patch.object(gs, "_signed_by_intel", return_value=True):
            path = gs.download_presentmon(http=self.Http(body))
            self.assertEqual(gs.presentmon_path(), path)


if __name__ == "__main__":
    unittest.main()


PS7_PATH = os.pathsep.join([r"C:\Users\me\Documents\PowerShell\Modules", r"C:\Program Files\PowerShell\Modules",
                            r"c:\program files\powershell\7\Modules", r"C:\Program Files\WindowsPowerShell\Modules",
                            r"C:\WINDOWS\system32\WindowsPowerShell\v1.0\Modules",
                            r"C:\Program Files\WindowsApps\Microsoft.PowerShell_7.5.4.0_x64__8wekyb3d8bbwe\Modules"])


@unittest.skipUnless(os.name == "nt", "PowerShell module paths are Windows-only")
class PowerShell7LaunchTests(unittest.TestCase):
    """Ghosty started from a PowerShell 7 terminal must still be able to run Windows PowerShell commands."""

    def test_ps7_folders_removed_whatever_the_name_case(self):
        from src.utils.helpers import clean_powershell_environment
        for name in ("PSModulePath", "PSMODULEPATH"):
            env = {name: PS7_PATH}
            removed = clean_powershell_environment(env)
            self.assertEqual(len(removed), 4)  # includes the Microsoft Store build of PowerShell 7
            left = [p.casefold().rstrip("\\") for p in env[name].split(os.pathsep)]
            # Only the PowerShell 7 folders go. Other modules registered for Windows PowerShell stay (on the
            # GitHub runner, SQL Server's ...\Tools\PowerShell\Modules), so check exactly the ones put in.
            ps7 = [p.casefold() for p in PS7_PATH.split(os.pathsep) if "windowspowershell" not in p.casefold()]
            self.assertEqual(sorted(p.casefold() for p in removed), sorted(ps7))
            self.assertFalse(set(ps7) & set(left), left)
            self.assertIn(r"c:\windows\system32\windowspowershell\v1.0\modules",
                          [os.path.expandvars(p).casefold() for p in left])

    def test_normal_windows_powershell_path_untouched(self):
        from src.utils.helpers import clean_powershell_environment
        env = {"PSModulePath": r"C:\Program Files\WindowsPowerShell\Modules"}
        self.assertEqual(clean_powershell_environment(env), [])
        self.assertEqual(env, {"PSModulePath": r"C:\Program Files\WindowsPowerShell\Modules"})
        self.assertEqual(clean_powershell_environment({}), [])

    def test_signature_check_runs_without_ps7_folders(self):
        seen = {}

        def fake_run(args, **kwargs):
            seen.update(kwargs["env"])
            return type("R", (), {"stdout": "ok", "stderr": ""})()

        with patch.dict(os.environ, {"PSModulePath": PS7_PATH}), patch.object(gs.subprocess, "run", fake_run):
            self.assertTrue(gs._signed_by_intel(Path("C:/it's here/PresentMon.exe")))
        path = next(value for key, value in seen.items() if key.casefold() == "psmodulepath")
        self.assertNotIn(r"Program Files\PowerShell\Modules", path)
