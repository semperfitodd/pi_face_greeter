#!/usr/bin/env bash
# Install or update Pi Face Greeter on Raspberry Pi OS (Trixie). Safe to re-run after `git pull`.
set -euo pipefail

usage() {
  echo "usage: scripts/install.sh [--remove-ollama]" >&2
  exit 2
}

remove_ollama=false
for arg in "$@"; do
  case "$arg" in
    --remove-ollama) remove_ollama=true ;;
    *) usage ;;
  esac
done

if [[ $EUID -eq 0 ]]; then
  echo "Run as your desktop user, not root; sudo is used where needed." >&2
  exit 1
fi

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
port=8000
cd "$repo"

echo "==> apt packages"
sudo apt-get update -qq
sudo apt-get install -y -qq python3-picamera2 pipewire-bin chromium curl wlrctl

echo "==> uv"
if ! command -v uv >/dev/null && [[ ! -x "$HOME/.local/bin/uv" ]]; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi
export PATH="$HOME/.local/bin:$PATH"

echo "==> Python environment"
if [[ ! -d .venv ]]; then
  uv venv --system-site-packages --python /usr/bin/python3
fi
uv sync --locked

echo "==> Speakerphone"
audio_conf="$HOME/.config/wireplumber/wireplumber.conf.d/50-pi-face-greeter.conf"
if ! cmp -s deploy/wireplumber-emeet.conf "$audio_conf"; then
  install -D -m 644 deploy/wireplumber-emeet.conf "$audio_conf"
  systemctl --user restart wireplumber
  sleep 3
fi
for default in SINK SOURCE; do
  if wpctl inspect "@DEFAULT_AUDIO_$default@" 2>/dev/null | grep -q 'node.name = "alsa_.*\.usb-'; then
    echo "    ${default,,}: USB"
  else
    echo "    Warning: the default audio ${default,,} isn't a USB device. Plug in the speakerphone." >&2
  fi
done

echo "==> Local config"
if [[ ! -f .env ]]; then
  cp .env.example .env
fi
chmod 600 .env
if [[ ! -f config/config.yaml ]]; then
  cp config/config.yaml.example config/config.yaml
fi

echo "==> Models"
.venv/bin/pgf download-models

echo "==> Persistent logs"
journald_conf=/etc/systemd/journald.conf.d/50-pi-face-greeter.conf
if [[ ! -f $journald_conf ]]; then
  sudo mkdir -p "$(dirname "$journald_conf")"
  printf '[Journal]\nStorage=persistent\nSystemMaxUse=200M\n' | sudo tee "$journald_conf" >/dev/null
  sudo systemctl restart systemd-journald
fi

echo "==> Wi-Fi power saving off"
nm_conf=/etc/NetworkManager/conf.d/50-pi-face-greeter-wifi.conf
if [[ ! -f $nm_conf ]]; then
  printf '[connection]\nwifi.powersave=2\n' | sudo tee "$nm_conf" >/dev/null
  sudo systemctl reload NetworkManager
fi
if [[ -e /sys/class/net/wlan0 ]]; then
  sudo iw dev wlan0 set power_save off
fi

echo "==> Setup questions"
if [[ -t 0 && -t 1 ]]; then
  .venv/bin/pgf setup || echo "    Setup stopped. Run .venv/bin/pgf setup any time to finish it."
else
  echo "    Not running in a terminal, so skipped. Run .venv/bin/pgf setup to choose the admin PIN."
fi

echo "==> Service"
unit_dir="$HOME/.config/systemd/user"
mkdir -p "$unit_dir"
sed "s|@REPO@|$repo|g" deploy/pi-face-greeter.service > "$unit_dir/pi-face-greeter.service"
sudo loginctl enable-linger "$USER"
systemctl --user daemon-reload
systemctl --user enable pi-face-greeter.service
systemctl --user restart pi-face-greeter.service

echo "==> Updates on request"
scripts/allow-updates.sh

echo "==> Kiosk"
autostart="$HOME/.config/labwc/autostart"
mkdir -p "$(dirname "$autostart")"
touch "$autostart"
kiosk_line="$repo/deploy/kiosk.sh http://localhost:$port &"
if ! grep -qF "deploy/kiosk.sh" "$autostart"; then
  echo "$kiosk_line" >> "$autostart"
fi
sudo raspi-config nonint do_blanking 1

if $remove_ollama; then
  echo "==> Removing Ollama (v1)"
  if systemctl list-unit-files ollama.service >/dev/null 2>&1; then
    sudo systemctl disable --now ollama.service || true
  fi
  sudo rm -f /usr/local/bin/ollama /etc/systemd/system/ollama.service
  sudo rm -rf /usr/share/ollama /usr/local/lib/ollama
  sudo userdel ollama 2>/dev/null || true
  sudo groupdel ollama 2>/dev/null || true
  rm -rf "$HOME/.ollama"
  rm -f "$HOME/greeter.log"
  sudo systemctl daemon-reload
fi

address="$(hostname -I | awk '{print $1}')"
echo
echo "Done. Face page: http://$address:$port  Admin: http://$address:$port/admin"
echo "Logs: journalctl --user-unit pi-face-greeter -f"
echo "The kiosk starts at the next desktop login (or reboot)."
