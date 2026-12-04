"""Find installed games and recognise a running game process.

Reads launcher data only (Steam, Epic, GOG, Xbox, EA, Ubisoft, Riot folders and a list of well-known game
executables); nothing is changed.  ``GameLibrary.find_running`` matches running processes against it.
"""

from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

# Steam entries that are tools rather than games.
NOT_GAMES = re.compile(r"redistributable|dedicated server|\bserver$|wallpaper engine|steamvr|proton|"
                       r"soundtrack|\bsdk\b|steam linux runtime|benchmark tool|\bmod tools?\b|editor$|^ea desktop$|^ea app$",
                       re.IGNORECASE)

# Helper programs that live inside game folders but aren't the game itself.
HELPER_EXES = re.compile(r"crash|report|easyanticheat|eac_|battleye|beservice|be_service|launcher|"
                         r"updater|setup|install|uninst|unins\d|redist|vc_redist|dxsetup|ue4prereq|"
                         r"cefprocess|webhelper|overlay|helper|server\.exe$|dedicated", re.IGNORECASE)

# Popular games that are often installed outside the launchers above (exe name -> display name).
KNOWN_GAME_EXES = {
    "valorant-win64-shipping.exe": "VALORANT",
    "fortniteclient-win64-shipping.exe": "Fortnite",
    "league of legends.exe": "League of Legends",
    "robloxplayerbeta.exe": "Roblox",
    "minecraft.windows.exe": "Minecraft",
    "overwatch.exe": "Overwatch 2",
    "diablo iv.exe": "Diablo IV",
    "wow.exe": "World of Warcraft",
    "hearthstone.exe": "Hearthstone",
    "cod.exe": "Call of Duty",
    "cs2.exe": "Counter-Strike 2",
    "r5apex.exe": "Apex Legends",
    "r5apex_dx12.exe": "Apex Legends",
    "rocketleague.exe": "Rocket League",
    "gta5.exe": "Grand Theft Auto V",
    "gta5_enhanced.exe": "Grand Theft Auto V",
    "rdr2.exe": "Red Dead Redemption 2",
    "eldenring.exe": "Elden Ring",
    "cyberpunk2077.exe": "Cyberpunk 2077",
    "dota2.exe": "Dota 2",
    "tslgame.exe": "PUBG: Battlegrounds",
    "destiny2.exe": "Destiny 2",
    "eurotrucks2.exe": "Euro Truck Simulator 2",
    "starfield.exe": "Starfield",
    "bg3.exe": "Baldur's Gate 3",
    "bg3_dx11.exe": "Baldur's Gate 3",
}


@dataclass(frozen=True)
class Game:
    name: str
    folder: str          # normalised, lower-case install folder ("" for exe-name matches)
    source: str          # Steam, Epic, GOG, Xbox, Folder, Known


@dataclass
class RunningGame:
    game: Game
    pid: int
    exe: str


def _norm(path: str) -> str:
    return os.path.normcase(os.path.normpath(path)).rstrip("\\/")


def _vdf_values(text: str, key: str) -> list[str]:
    return [match.replace("\\\\", "\\") for match in re.findall(rf'"{key}"\s+"([^"]*)"', text)]


def steam_games(steam_root: str | None = None) -> list[Game]:
    roots = []
    if steam_root:
        roots.append(steam_root)
    elif sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
                roots.append(winreg.QueryValueEx(key, "SteamPath")[0])
        except OSError:
            pass
    else:
        roots += [str(Path.home() / ".steam/steam"), str(Path.home() / ".local/share/Steam")]
    libraries = []
    for root in roots:
        vdf = Path(root) / "steamapps" / "libraryfolders.vdf"
        libraries.append(root)
        try:
            libraries += _vdf_values(vdf.read_text(encoding="utf-8", errors="replace"), "path")
        except OSError:
            continue
    games, seen = [], set()
    for library in libraries:
        apps = Path(library) / "steamapps"
        for manifest in apps.glob("appmanifest_*.acf"):
            try:
                text = manifest.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            names, dirs = _vdf_values(text, "name"), _vdf_values(text, "installdir")
            if not names or not dirs or NOT_GAMES.search(names[0]):
                continue
            name = dirs[0] if names[0].startswith("appid_") else names[0]  # unnamed manifest: use its folder
            folder = _norm(str(apps / "common" / dirs[0]))
            if folder not in seen:
                seen.add(folder)
                games.append(Game(name, folder, "Steam"))
    return games


def epic_games(manifest_dir: str | None = None) -> list[Game]:
    folder = Path(manifest_dir or os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"),
                                               r"Epic\EpicGamesLauncher\Data\Manifests"))
    games = []
    for item in folder.glob("*.item"):
        try:
            data = json.loads(item.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            continue
        name, location = data.get("DisplayName"), data.get("InstallLocation")
        if name and location and not NOT_GAMES.search(name):
            games.append(Game(name, _norm(location), "Epic"))
    return games


def gog_games() -> list[Game]:
    if sys.platform != "win32":
        return []
    games = []
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\GOG.com\Games") as root:
            index = 0
            while True:
                try:
                    sub = winreg.EnumKey(root, index)
                except OSError:
                    break
                index += 1
                try:
                    with winreg.OpenKey(root, sub) as key:
                        name = winreg.QueryValueEx(key, "gameName")[0]
                        path = winreg.QueryValueEx(key, "path")[0]
                        games.append(Game(name, _norm(path), "GOG"))
                except OSError:
                    continue
    except OSError:
        pass
    return games


def folder_games(drives: list[str] | None = None) -> list[Game]:
    """Launchers that put one game per sub-folder (Xbox app, EA, Ubisoft, Riot)."""
    if sys.platform != "win32":
        return []
    if drives is None:
        drives = [f"{letter}:\\" for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ" if os.path.exists(f"{letter}:\\")]
    containers = {"XboxGames": "Xbox", r"Program Files\EA Games": "EA", r"Program Files\Electronic Arts": "EA",
                  r"Program Files (x86)\Ubisoft\Ubisoft Game Launcher\games": "Ubisoft", "Riot Games": "Riot",
                  r"Program Files\Epic Games": "Epic"}
    games = []
    for drive in drives:
        for relative, source in containers.items():
            base = Path(drive) / relative
            try:
                children = [child for child in base.iterdir() if child.is_dir()]
            except OSError:
                continue
            for child in children:
                name = child.name
                if name.lower() in {"gamesave", "riot client", "launcher", "directx", "ea desktop", "ea app"} \
                        or "launcher" in name.lower():
                    continue
                games.append(Game(name, _norm(str(child)), source))
    return games


class GameLibrary:
    def __init__(self, games: list[Game] | None = None):
        if games is None:
            games = []
            for finder in (steam_games, epic_games, gog_games, folder_games):
                try:
                    games += finder()
                except Exception:  # one broken launcher must never stop detection
                    continue
        unique = {}
        for game in games:
            unique.setdefault(game.folder, game)
        # Longest folders first so a game inside another library folder wins.
        self.games = sorted(unique.values(), key=lambda game: len(game.folder), reverse=True)

    def __len__(self):
        return len(self.games)

    def match(self, exe_path: str) -> Game | None:
        """The game an executable belongs to, or None.  Helper programs never match."""
        if not exe_path:
            return None
        name = os.path.basename(exe_path).lower()
        if name in KNOWN_GAME_EXES:
            path = _norm(exe_path)
            for game in self.games:
                if path.startswith(game.folder + os.sep):
                    return game
            return Game(KNOWN_GAME_EXES[name], "", "Known")
        if HELPER_EXES.search(name) or not name.endswith((".exe", "")):
            return None
        path = _norm(exe_path)
        for game in self.games:
            if game.folder and path.startswith(game.folder + os.sep):
                return game
        return None

    def find_running(self, processes) -> RunningGame | None:
        """Pick the running game from ``(pid, exe_path, memory_bytes)`` tuples — the biggest process wins."""
        best = None
        for pid, exe, memory in processes:
            game = self.match(exe)
            if game is None:
                continue
            if best is None or memory > best[2]:
                best = (RunningGame(game, pid, exe), game, memory)
        return best[0] if best else None


class ProcessScanner:
    """Finds the running game cheaply: each process's path is looked up once and then remembered."""

    def __init__(self):
        self._exes: dict[int, str | None] = {}

    def scan(self, library: GameLibrary) -> RunningGame | None:
        import psutil
        pids = set(psutil.pids())
        for gone in set(self._exes) - pids:
            del self._exes[gone]
        candidates = []
        for pid in pids:
            if pid not in self._exes:
                try:
                    self._exes[pid] = psutil.Process(pid).exe() or None
                except (psutil.Error, OSError):
                    self._exes[pid] = None  # protected/system process: don't ask again
            exe = self._exes[pid]
            if exe and library.match(exe) is not None:
                try:
                    candidates.append((pid, exe, psutil.Process(pid).memory_info().rss))
                except (psutil.Error, OSError):
                    continue
        return library.find_running(candidates)
