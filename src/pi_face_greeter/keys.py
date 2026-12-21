"""The secrets in `.env` (admin PIN, API keys), set by `pgf setup` or the admin page.

Values are written only to `.env` (mode 600) and never sent back to a browser: the admin page
sees whether a key is set and its last four characters.
"""

import secrets
from collections.abc import Callable
from pathlib import Path
from typing import Any

import anthropic

from pi_face_greeter.config import Secrets

ANTHROPIC_KEY = "ANTHROPIC_API_KEY"
PIN_KEY = "ADMIN_PIN"
GOOGLE_CLIENT_ID_KEY = "GOOGLE_CLIENT_ID"
GOOGLE_CLIENT_SECRET_KEY = "GOOGLE_CLIENT_SECRET"
GOOGLE_REFRESH_TOKEN_KEY = "GOOGLE_REFRESH_TOKEN"
KEYS = (
    ANTHROPIC_KEY,
    PIN_KEY,
    GOOGLE_CLIENT_ID_KEY,
    GOOGLE_CLIENT_SECRET_KEY,
    GOOGLE_REFRESH_TOKEN_KEY,
)
LIVE_KEYS = frozenset({PIN_KEY})
"""Keys the running robot picks up at once; the rest take effect after a restart."""
PIN_LENGTHS = range(6, 13)
CLAUDE_KEY_PREFIX = "sk-ant-"
CLAUDE_KEYS_URL = "https://console.anthropic.com/settings/keys"


class KeyProblem(Exception):
    """A key or PIN that can't be used, with a message for the person setting it up."""


def set_env_value(path: Path, key: str, value: str | None) -> None:
    """Sets one key in the .env file, or removes it when value is None."""
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    lines = [line for line in lines if not line.startswith(f"{key}=")]
    if value is not None:
        lines.append(f"{key}={value}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    path.chmod(0o600)


class EnvFile:
    def __init__(self, path: Path, loaded: Secrets) -> None:
        self.path = path
        self._values: dict[str, str | None] = {}
        for key in KEYS:
            secret = getattr(loaded, key.lower())
            self._values[key] = secret.get_secret_value() if secret else None
        self._running = dict(self._values)

    def get(self, key: str) -> str | None:
        return self._values[key]

    def set(self, key: str, value: str | None) -> None:
        set_env_value(self.path, key, value)
        self._values[key] = value

    @property
    def changed(self) -> bool:
        """Whether a key the robot reads at startup changed since it started."""
        return any(self._values[k] != self._running[k] for k in KEYS if k not in LIVE_KEYS)

    def hint(self, key: str) -> str | None:
        value = self._values[key]
        return f"…{value[-4:]}" if value else None


def check_pin(pin: str) -> str:
    pin = pin.strip()
    if not pin.isdigit() or len(pin) not in PIN_LENGTHS:
        raise KeyProblem(f"Use {PIN_LENGTHS.start} to {PIN_LENGTHS.stop - 1} digits.")
    return pin


def random_pin() -> str:
    return f"{secrets.randbelow(10**PIN_LENGTHS.start):0{PIN_LENGTHS.start}d}"


def check_claude_key(key: str, client: Callable[..., Any] = anthropic.Anthropic) -> str:
    """Asks Anthropic whether the key works (listing models costs nothing)."""
    key = key.strip()
    if not key.startswith(CLAUDE_KEY_PREFIX):
        raise KeyProblem(f"That isn't a Claude API key. They start with {CLAUDE_KEY_PREFIX}.")
    try:
        client(api_key=key, max_retries=0, timeout=10).models.list(limit=1)
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as exc:
        raise KeyProblem("Anthropic didn't accept that key. Check it was copied whole.") from exc
    except anthropic.APIConnectionError as exc:
        raise KeyProblem("Couldn't reach Anthropic to check the key. Is the Pi online?") from exc
    except anthropic.APIError as exc:
        raise KeyProblem(f"Anthropic couldn't check the key right now: {exc}") from exc
    return key
