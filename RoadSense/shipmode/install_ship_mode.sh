#!/usr/bin/env bash
# RoadSense ship mode installer for Raspberry Pi OS (Bookworm, desktop).
# After this, switching the device on does everything:
#   Pi boots -> auto-login desktop -> roadsense.service starts (radar config + sensors + server)
#   -> Chromium opens full screen on the live dashboard.
# Run from the RoadSense folder:   bash shipmode/install_ship_mode.sh
set -euo pipefail
APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
USER_NAME="${SUDO_USER:-$USER}"
USER_HOME="$(getent passwd "$USER_NAME" | cut -d: -f6)"
[ "$USER_NAME" = root ] && { echo "Run as your normal user (it will ask for sudo)."; exit 1; }

echo "== RoadSense ship mode =="
echo "App folder: $APP_DIR   User: $USER_NAME"

# 1. Packages + Python environment
sudo apt-get update
sudo apt-get install -y python3-venv python3-pip curl
if ! command -v chromium >/dev/null && ! command -v chromium-browser >/dev/null; then
  sudo apt-get install -y chromium || sudo apt-get install -y chromium-browser
fi
python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install --upgrade pip
"$APP_DIR/.venv/bin/pip" install -r "$APP_DIR/requirements.txt"

# 2. Serial port permission
sudo usermod -aG dialout "$USER_NAME"

# 3. Control code (6 digits) kept outside the project
CODE_DIR="$USER_HOME/.config/roadsense"; CODE_FILE="$CODE_DIR/control_code"
mkdir -p "$CODE_DIR"
if [ ! -s "$CODE_FILE" ]; then
  printf '%06d\n' $(( $(od -An -N4 -tu4 /dev/urandom) % 1000000 )) > "$CODE_FILE"
fi
chmod 600 "$CODE_FILE"

# 4. Background service: radar + sensors + dashboard server, restarts if anything crashes
EXTRA=""
[ -n "${ROADMONITOR_FIREBASE_KEY:-}" ] && EXTRA="Environment=ROADMONITOR_FIREBASE_KEY=$ROADMONITOR_FIREBASE_KEY"
sudo tee /etc/systemd/system/roadsense.service >/dev/null <<UNIT
[Unit]
Description=RoadSense ship mode (TI radar + sensors + dashboard)
After=network.target
[Service]
User=$USER_NAME
WorkingDirectory=$APP_DIR
ExecStart=$APP_DIR/.venv/bin/python $APP_DIR/app.py --ship --code-file $CODE_FILE --host 0.0.0.0 --port 8000
$EXTRA
Restart=always
RestartSec=3
[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable roadsense.service

# 5. Full-screen browser at desktop login
chmod +x "$APP_DIR/shipmode/roadsense-kiosk.sh"
# Exactly ONE launcher: labwc or wayfire autostart if present, otherwise XDG autostart.
# (Two launchers = two Chromiums fighting = the endless refresh loop.)
rm -f "$USER_HOME/.config/autostart/roadsense-kiosk.desktop"
if ! { [ -d "$USER_HOME/.config/labwc" ] || command -v labwc >/dev/null || [ -f "$USER_HOME/.config/wayfire.ini" ]; }; then
mkdir -p "$USER_HOME/.config/autostart"
cat > "$USER_HOME/.config/autostart/roadsense-kiosk.desktop" <<DESK
[Desktop Entry]
Type=Application
Name=RoadSense kiosk
Exec=$APP_DIR/shipmode/roadsense-kiosk.sh
X-GNOME-Autostart-enabled=true
DESK
fi
# labwc (newer Pi OS) also reads its own autostart file
if [ -d "$USER_HOME/.config/labwc" ] || command -v labwc >/dev/null; then
  mkdir -p "$USER_HOME/.config/labwc"
  touch "$USER_HOME/.config/labwc/autostart"
  grep -q roadsense-kiosk "$USER_HOME/.config/labwc/autostart" || echo "$APP_DIR/shipmode/roadsense-kiosk.sh &" >> "$USER_HOME/.config/labwc/autostart"
fi
# wayfire (early Bookworm)
if [ -f "$USER_HOME/.config/wayfire.ini" ] && ! grep -q roadsense "$USER_HOME/.config/wayfire.ini"; then
  printf '\n[autostart]\nroadsense = %s\n' "$APP_DIR/shipmode/roadsense-kiosk.sh" >> "$USER_HOME/.config/wayfire.ini"
fi

# 6. Boot straight to the desktop with auto-login and no screen blanking
if command -v raspi-config >/dev/null; then
  sudo raspi-config nonint do_boot_behaviour B4 || true
  sudo raspi-config nonint do_blanking 1 || true
fi

echo
echo "Done. Control code for Start/Stop recording and Calibrate: $(cat "$CODE_FILE")"
echo "Reboot to test:  sudo reboot"
echo "Logs:            journalctl -u roadsense -f"
echo "Turn ship mode off: bash shipmode/uninstall_ship_mode.sh"
