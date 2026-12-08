#!/usr/bin/env bash
# Opens the RoadSense dashboard full screen and keeps it open.
# - Only one copy can run (flock), so a double autostart can't cause a refresh loop.
# - Chromium is only opened once the server answers, so you never land on
#   "localhost refused to connect" at boot.
# - If the server goes down while the page is open (crash, restart, update),
#   Chromium is closed and reopened when the server is back.
# To really exit:  pkill -f roadsense-kiosk ; pkill -f roadsense-kiosk-profile
exec 9>/tmp/roadsense-kiosk.lock; flock -n 9 || exit 0

URL="http://localhost:8000/?ship=1"
PING="http://localhost:8000/api/state"
BROWSER=$(command -v chromium || command -v chromium-browser)
PROFILE="$HOME/.config/roadsense-kiosk-profile"

server_up() { curl -fs -m 2 -o /dev/null "$PING"; }

while true; do
  # wait (as long as it takes) for the server
  until server_up; do sleep 1; done

  "$BROWSER" --kiosk --noerrdialogs --disable-infobars --no-first-run \
    --disable-session-crashed-bubble --check-for-update-interval=31536000 \
    --password-store=basic --user-data-dir="$PROFILE" --app="$URL" &
  BPID=$!

  # watchdog: if the server is unreachable for ~10 s, close Chromium so the
  # loop waits for the server and reopens the page cleanly
  fails=0
  while kill -0 "$BPID" 2>/dev/null; do
    sleep 2
    if server_up; then fails=0; else fails=$((fails+1)); fi
    if [ "$fails" -ge 5 ]; then
      kill "$BPID" 2>/dev/null; sleep 2; pkill -f "$PROFILE" 2>/dev/null
      break
    fi
  done
  wait "$BPID" 2>/dev/null
  sleep 3
done
