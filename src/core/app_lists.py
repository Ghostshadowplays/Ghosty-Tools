"""Save the apps on this PC to a file, and install them again on another PC.

A list is plain JSON so people can read or edit it::

    {"format": "ghosty-apps", "version": 1, "created": "2026-12-04",
     "apps": [{"id": "Valve.Steam", "name": "Steam", "source": "winget"}, ...]}

``source`` is ``winget`` (an exact WinGet id, Windows) or ``catalog`` (an id from Ghosty's own app catalogue,
which also works on Linux/macOS). WinGet's own ``winget export`` files can be opened too. Nothing here installs
anything; installing goes through the recovery engine like the App Manager's Install button.
"""

from __future__ import annotations

import json
import re
from datetime import date

FORMAT = "ghosty-apps"
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_APPS = 2000
ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.+-]{0,255}")

# Libraries and system parts that Windows or the apps themselves install when needed. They clutter a list and
# reinstalling them by hand is pointless, so they're left out of saved lists.
SUPPORT_PACKAGES = re.compile(
    r"^(Microsoft\.(VCRedist|VCLibs|UI\.Xaml|WindowsAppRuntime|DotNet|DirectX|GameInput|AppInstaller|Edge"
    r"|EdgeWebView2Runtime|WindowsSDK|WindowsPCHealthCheck|WindowsInstallationAssistant|NuGet)\b"
    r"|Nvidia\.PhysX$|CreativeTechnology\.OpenAL$|Python\.Launcher$|EpicGames\.EpicOnlineServices$"
    r"|Ghostshadowplays\.GhostyTools$)", re.IGNORECASE)
STORE_ID = re.compile(r"^(9|XP)[0-9A-Z]{10,13}$")  # Microsoft Store product ids: 9NBLGGH4NNS1, XP8BT8DW290MPQ


class AppListError(ValueError):
    pass


def friendly_name(identifier: str, catalogue: dict[str, str] | None = None) -> str:
    """Best readable name without asking WinGet: the catalogue's name, else the id's product part.

    WinGet ids are ``Publisher.Product[.Variant]``. The product keeps its own spelling (GitHubDesktop, PyCharm);
    the publisher is added when the product alone would be unclear (GitHub cli, Epic Games "Launcher").
    """
    if catalogue and identifier.casefold() in catalogue:
        return catalogue[identifier.casefold()]
    if STORE_ID.match(identifier):
        return f"Microsoft Store app ({identifier})"
    parts = identifier.split(".")
    if len(parts) == 1:
        return identifier
    publisher, rest = parts[0], parts[2:]
    variant = ".".join(rest) if rest and all(part.isdigit() for part in rest) else " ".join(rest)
    product = f"{parts[1]} {variant}".strip()  # Python.Python.3.12 -> "Python 3.12"
    if parts[1].casefold() == publisher.casefold():
        return product
    if len(parts[1]) <= 3 or product.casefold() in ("app", "launcher", "galaxy", "desktop", "client"):
        return f"{publisher} {product}"
    return product
def build_list(installed_ids: list[str], catalogue: dict[str, str] | None = None) -> tuple[list[dict], int]:
    """WinGet ids on this PC → (apps worth saving, how many support packages were left out)."""
    apps, skipped, seen = [], 0, set()
    for identifier in installed_ids:
        key = identifier.casefold()
        if key in seen or not ID_PATTERN.fullmatch(identifier):
            continue
        seen.add(key)
        if SUPPORT_PACKAGES.match(identifier):
            skipped += 1
            continue
        apps.append({"id": identifier, "name": friendly_name(identifier, catalogue), "source": "winget"})
    apps.sort(key=lambda app: app["name"].casefold())
    return apps, skipped


def to_json(apps: list[dict], today: date | None = None) -> str:
    return json.dumps({"format": FORMAT, "version": 1, "created": (today or date.today()).isoformat(),
                       "apps": [{"id": a["id"], "name": a["name"], "source": a["source"]} for a in apps]},
                      indent=2, ensure_ascii=False)


def save(path: str, apps: list[dict]) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(to_json(apps))


def parse(text: str) -> list[dict]:
    """A Ghosty list or a ``winget export`` file → validated apps. Raises AppListError with a plain message."""
    try:
        data = json.loads(text)
    except ValueError as error:
        raise AppListError("This file isn't an app list (it isn't valid JSON).") from error
    if not isinstance(data, dict):
        raise AppListError("This file isn't an app list.")
    rows = []
    if data.get("format") == FORMAT:
        if not isinstance(data.get("apps"), list):
            raise AppListError("This app list is damaged (no apps section).")
        for row in data["apps"]:
            if isinstance(row, dict):
                rows.append((row.get("id"), row.get("name"), row.get("source", "winget")))
    elif isinstance(data.get("Sources"), list):  # winget export
        for source in data["Sources"]:
            for row in (source.get("Packages") or []) if isinstance(source, dict) else []:
                if isinstance(row, dict):
                    rows.append((row.get("PackageIdentifier"), None, "winget"))
    else:
        raise AppListError("This file isn't a Ghosty Tools app list or a WinGet export.")
    apps, seen = [], set()
    for identifier, name, source in rows:
        if source not in ("winget", "catalog") or not isinstance(identifier, str) \
                or not ID_PATTERN.fullmatch(identifier):
            continue  # skip anything that isn't an exact, safe package id
        key = (source, identifier.casefold())
        if key in seen:
            continue
        seen.add(key)
        name = name.strip()[:120] if isinstance(name, str) and name.strip() else friendly_name(identifier)
        apps.append({"id": identifier, "name": name, "source": source})
    if not apps:
        raise AppListError("There are no apps in this list.")
    if len(apps) > MAX_APPS:
        raise AppListError(f"This list has more than {MAX_APPS} apps, which doesn't look right.")
    return apps


def load(path: str) -> list[dict]:
    try:
        with open(path, "rb") as handle:
            raw = handle.read(MAX_FILE_BYTES + 1)
    except OSError as error:
        raise AppListError(f"Couldn't open the file: {error.strerror or error}") from error
    if len(raw) > MAX_FILE_BYTES:
        raise AppListError("This file is too big to be an app list.")
    return parse(raw.decode("utf-8-sig", errors="replace"))


def resolve(apps: list[dict], catalogue_winget: dict[str, str], windows: bool) -> list[dict]:
    """Attach what will actually be installed. Each app gets ``install_id`` (or None plus a ``reason``).

    ``catalogue_winget`` maps catalogue id → WinGet id. On Windows catalogue entries install by their WinGet id;
    elsewhere only catalogue entries can be installed (by the package manager the App Manager already uses).
    """
    resolved = []
    for app in apps:
        app = dict(app)
        if windows:
            app["install_id"] = app["id"] if app["source"] == "winget" else catalogue_winget.get(app["id"])
        else:
            app["install_id"] = app["id"] if app["source"] == "catalog" and app["id"] in catalogue_winget else None
        if not app["install_id"]:
            app["reason"] = "Windows only" if not windows and app["source"] == "winget" else "Not available here"
        resolved.append(app)
    return resolved
