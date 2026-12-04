#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
if [[ "$(uname -s)" != Linux ]]; then
    echo "Run this script on a Linux host or inside a Linux VM or container." >&2
    exit 1
fi

venv_dir="${GHOSTY_LINUX_VENV:-.venv-linux}"
python3 -m venv "$venv_dir"
python="$venv_dir/bin/python"
"$python" -m pip install -r requirements.txt pyinstaller
"$python" -m PyInstaller ghosty_tools.spec --clean --noconfirm
QT_QPA_PLATFORM=offscreen dist/GhostyTools --ui-smoke-test
printf 'Built and checked %s\n' "$PWD/dist/GhostyTools"
