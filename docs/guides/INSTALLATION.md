# Installation Guide

## Windows (recommended)

* **WinGet:** `winget install ghostytools`
* **Manual:** download the latest `GhostyTools` executable from
  [Releases](https://github.com/Ghostshadowplays/Ghosty-Tools/releases) and run it.

Ghosty Tools runs as a standard user. Use **Elevate** inside the app when a task needs administrator rights.

## Linux (Debian/Ubuntu)

```bash
wget https://github.com/Ghostshadowplays/Ghosty-Tools/releases/latest/download/GhostyTools-Linux-x64.deb
sudo apt update
sudo dpkg -i GhostyTools-Linux-x64.deb
sudo apt install -f
ghostytools
```

Install `xclip` or `xsel` for clipboard support. See [LINUX_SUPPORT.md](../../LINUX_SUPPORT.md) for building from source.

## From source (all platforms)

Requires Python 3.10 or newer. CI uses Python 3.14.

```bash
git clone https://github.com/Ghostshadowplays/Ghosty-Tools.git
cd Ghosty-Tools
python -m venv venv
# Windows: .\venv\Scripts\activate    Linux/macOS: source venv/bin/activate
pip install -r requirements.txt
python main.py
```

## Where your data lives

| Data | Windows | Linux / macOS |
|---|---|---|
| Settings, vault (`vault.db`), logs | `%APPDATA%\GhostyTools\` | `~/.config/GhostyTools/` |
| Recovery snapshots and journals | `%APPDATA%\GhostyTools\Security\Recovery\` | `~/.config/GhostyTools/Security/Recovery/` |

Recovery storage is restricted to your account and SYSTEM on Windows, and to mode 0700 on Linux and macOS.
Nothing is uploaded anywhere.

## Updating

Install the new release over the old one. Vaults, recovery records and settings are kept. Vaults created by older
versions continue to unlock. See [ShadowKeys](SHADOWKEYS.md#key-derivation-and-older-vaults).
