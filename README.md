# Pi Face Greeter

A Raspberry Pi 5 robot face for the office: it recognizes people as they walk in, greets them by name, and holds a short conversation.

> **v2 rebuild in progress** on the `v2` branch. The step-by-step plan is in [PLAN.md](PLAN.md). The previous version is tagged `v1-final`.

## Hardware

| Part | Used |
|------|------|
| Computer | Raspberry Pi 5, 8 GB |
| Camera | Camera Module 3 |
| Speaker and microphone | EMEET OfficeCore M0 Plus on USB; it cancels its own echo, so talking over her interrupts her |

## Set up on a Raspberry Pi 5

Run on the Pi (Raspberry Pi OS Trixie, desktop user). The installer asks for an admin PIN and a Claude API key; skip the key to add it later on the admin page.

```bash
git clone -b v2 https://github.com/semperfitodd/pi_face_greeter.git
cd pi_face_greeter
scripts/install.sh
```

Then open `http://<pi-address>:8000/admin`, log in, and follow **Finish setting up** on the Dashboard: Claude key, owner, office address, Google Calendar, family and friends.

- Secrets stay on the Pi in `.env` (mode 600). The admin page shows only a key's last four characters, and each key is checked with its service before it's saved.
- "Update yourself" (owner's face in view) runs apt update, upgrade, dist-upgrade, and autoclean. `scripts/allow-updates.sh` grants only that; `install.sh` runs it.
- Check the speakerphone: `.venv/bin/pgf test-audio` (the mic doesn't hear her voice), then `.venv/bin/pgf listen` (it hears yours). Volume and "Interrupt by talking" are on the admin page.
- Forgot the PIN, or want to redo the questions: `.venv/bin/pgf setup` on the Pi.

## Develop on Mac

```bash
brew install uv
uv sync
uv run pytest
uv run ruff check
uv run pgf --version
```
