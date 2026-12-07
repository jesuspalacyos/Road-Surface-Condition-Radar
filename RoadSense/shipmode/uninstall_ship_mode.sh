#!/usr/bin/env bash
# Turns off ship mode (keeps the app, venv, recordings and control code).
set -u
sudo systemctl disable --now roadsense.service 2>/dev/null
sudo rm -f /etc/systemd/system/roadsense.service && sudo systemctl daemon-reload
rm -f "$HOME/.config/autostart/roadsense-kiosk.desktop"
[ -f "$HOME/.config/labwc/autostart" ] && sed -i '/roadsense-kiosk/d' "$HOME/.config/labwc/autostart"
[ -f "$HOME/.config/wayfire.ini" ] && sed -i '/^roadsense = /d' "$HOME/.config/wayfire.ini"
echo "Ship mode off. Run the app manually with: .venv/bin/python app.py --ship"
