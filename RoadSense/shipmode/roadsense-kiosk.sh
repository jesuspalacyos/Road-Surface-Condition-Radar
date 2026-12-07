#!/usr/bin/env bash
# Opens the RoadSense dashboard full screen and keeps it open.
# The Pi is meant to stay powered, so if Chromium ever crashes or is closed it is
# relaunched after 5 s. To really exit: run  pkill -f roadsense-kiosk  (or use ship/uninstall).
URL="http://localhost:8000/?ship=1"
BROWSER=$(command -v chromium || command -v chromium-browser)
while true; do
  for i in $(seq 1 90); do
    curl -fs -o /dev/null http://localhost:8000/api/state && break
    sleep 1
  done
  "$BROWSER" --kiosk --noerrdialogs --disable-infobars --no-first-run \
    --disable-session-crashed-bubble --check-for-update-interval=31536000 \
    --password-store=basic --app="$URL"
  sleep 5
done
