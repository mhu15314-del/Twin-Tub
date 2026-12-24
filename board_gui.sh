#!/usr/bin/env bash
# Twin-Tub / Local Blackboard Linux & macOS launcher (detached, zero terminal clutter)
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
GUI_PY="${REPO_DIR}/scripts/gui.py"

if command -v python3 >/dev/null 2>&1; then
    PY_BIN="$(command -v python3)"
elif command -v python >/dev/null 2>&1; then
    PY_BIN="$(command -v python)"
else
    echo "[Twin-Tub] Error: python3 not found in PATH." >&2
    exit 1
fi

if ! "${PY_BIN}" -c "import tkinter" >/dev/null 2>&1; then
    echo "[Twin-Tub] Error: Python tkinter module is not installed." >&2
    echo "Install it first:" >&2
    echo "  Ubuntu/Debian: sudo apt install python3-tk" >&2
    echo "  Fedora/RHEL:   sudo dnf install python3-tkinter" >&2
    echo "  Arch/Manjaro:  sudo pacman -S tk" >&2
    exit 1
fi

ARGS=()
if [[ $# -eq 1 && -d "$1" ]]; then
    ARGS=(--root "$1")
elif [[ $# -gt 0 ]]; then
    ARGS=("$@")
fi

nohup "${PY_BIN}" "${GUI_PY}" "${ARGS[@]}" >/dev/null 2>&1 &
disown || true
