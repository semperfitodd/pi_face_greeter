#!/usr/bin/env bash
# Started by labwc at login: wait for the face page, then show it full screen.
set -euo pipefail

url="${1:?usage: kiosk.sh URL}"

until curl -fsS -o /dev/null "$url"; do
  sleep 2
done

# The page hides the pointer, but only once the pointer moves over it.
if command -v wlrctl >/dev/null; then
  (sleep 8 && wlrctl pointer move 10000 10000) &
fi

exec chromium \
  --kiosk \
  --noerrdialogs \
  --disable-infobars \
  --disable-session-crashed-bubble \
  --no-first-run \
  --password-store=basic \
  --autoplay-policy=no-user-gesture-required \
  --ozone-platform=wayland \
  "$url"
