#!/usr/bin/env bash
# Install Twin-Tub / Local Blackboard XDG Desktop Entry on Linux
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
LAUNCHER="${REPO_DIR}/board_gui.sh"
ICON_PATH="${SCRIPT_DIR}/blackboard.png"

chmod +x "${LAUNCHER}"

APP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mkdir -p "${APP_DIR}"
DESKTOP_FILE="${APP_DIR}/twin-tub.desktop"

cat > "${DESKTOP_FILE}" <<DESKTOP_EOF
[Desktop Entry]
Version=1.0
Type=Application
Name=Twin-Tub (Local Blackboard)
Comment=Zero-dependency floating HUD & multi-stage local executor for Web/Cloud LLMs
Exec="${LAUNCHER}" %f
Icon=${ICON_PATH}
Terminal=false
Categories=Development;Utility;
StartupWMClass=TwinTub
DESKTOP_EOF

chmod +x "${DESKTOP_FILE}"

if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "${APP_DIR}" >/dev/null 2>&1 || true
fi

if [[ -d "${HOME}/Desktop" ]]; then
    cp "${DESKTOP_FILE}" "${HOME}/Desktop/Twin-Tub.desktop"
    chmod +x "${HOME}/Desktop/Twin-Tub.desktop"
    echo "[Twin-Tub] Desktop shortcut created: ${HOME}/Desktop/Twin-Tub.desktop"
fi

echo "[Twin-Tub] App menu entry installed: ${DESKTOP_FILE}"
echo "[Twin-Tub] Optional clipboard tools for Wayland/X11 persistence: wl-clipboard (Wayland) or xclip (X11)."
