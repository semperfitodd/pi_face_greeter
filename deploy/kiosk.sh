#!/usr/bin/env bash
# Started by labwc at login: wait for the face page, then show it full screen.
set -euo pipefail

url="${1:?usage: kiosk.sh URL}"

until curl -fsS -o /dev/null "$url"; do
  sleep 2
done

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
