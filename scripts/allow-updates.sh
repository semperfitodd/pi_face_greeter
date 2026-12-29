#!/usr/bin/env bash
# Lets the robot start one fixed, root-owned job (apt update, upgrade, dist-upgrade, autoclean) and nothing else.
set -euo pipefail

if [[ $EUID -eq 0 ]]; then
  echo "Run as the robot's user, not root; sudo is used where needed." >&2
  exit 1
fi

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
unit=pi-face-greeter-update.service
rule="$(mktemp)"
trap 'rm -f "$rule"' EXIT

printf '%s ALL=(root) NOPASSWD: /usr/bin/systemctl start %s\n' "$(id -un)" "$unit" > "$rule"
sudo visudo -cqf "$rule"
sudo install -o root -g root -m 644 "$repo/deploy/$unit" "/etc/systemd/system/$unit"
sudo install -o root -g root -m 440 "$rule" /etc/sudoers.d/pi-face-greeter-update
sudo systemctl daemon-reload
echo "Freyja can now update the Pi when her owner asks."
