from collections.abc import Callable
from pathlib import Path
from typing import Any

import anthropic
import httpx2
import pytest

from pi_face_greeter.config import Secrets
from pi_face_greeter.keys import (
    ANTHROPIC_KEY,
    PIN_KEY,
    EnvFile,
    KeyProblem,
    check_claude_key,
    check_pin,
    random_pin,
)
from pi_face_greeter.onboarding import run

GOOD_KEY = "sk-ant-api03-good-key-1234"
REQUEST = httpx2.Request("GET", "https://api.anthropic.com/v1/models")


def client_that(raises: Exception | None = None) -> Callable[..., Any]:
    class Models:
        def list(self, **_: Any) -> list[str]:
            if raises:
                raise raises
            return ["claude"]

    class Client:
        def __init__(self, **options: Any) -> None:
            assert options["max_retries"] == 0
            self.models = Models()

    return Client


def test_env_file_saves_privately_and_tracks_what_needs_a_restart(tmp_path: Path) -> None:
    path = tmp_path / ".env"
    env = EnvFile(path, Secrets(admin_pin="482100"))
    assert env.get(PIN_KEY) == "482100" and env.get(ANTHROPIC_KEY) is None
    env.set(PIN_KEY, "135790")
    assert not env.changed, "a new PIN applies at once"
    env.set(ANTHROPIC_KEY, GOOD_KEY)
    assert env.changed and env.last_four(ANTHROPIC_KEY) == "1234"
    assert path.read_text().splitlines() == ["ADMIN_PIN=135790", f"ANTHROPIC_API_KEY={GOOD_KEY}"]
    assert path.stat().st_mode & 0o777 == 0o600
    env.set(ANTHROPIC_KEY, None)
    assert "ANTHROPIC" not in path.read_text() and not env.changed


@pytest.mark.parametrize("pin", ["12345", "1234567890123", "12ab56", ""])
def test_weak_pins_are_refused(pin: str) -> None:
    with pytest.raises(KeyProblem, match="6 to 12 digits"):
        check_pin(pin)


def test_pins() -> None:
    assert check_pin(" 246810 ") == "246810"
    assert all(len(p := random_pin()) == 6 and p.isdigit() for _ in range(50))


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (
            anthropic.AuthenticationError(
                "no", response=httpx2.Response(401, request=REQUEST), body=None
            ),
            "didn't accept",
        ),
        (anthropic.APIConnectionError(request=REQUEST), "Couldn't reach"),
    ],
)
def test_claude_keys_are_checked_with_anthropic(error: Exception, message: str) -> None:
    assert check_claude_key(f" {GOOD_KEY} ", client_that()) == GOOD_KEY
    with pytest.raises(KeyProblem, match=message):
        check_claude_key(GOOD_KEY, client_that(error))
    with pytest.raises(KeyProblem, match="start with sk-ant-"):
        check_claude_key("hello", client_that())


class Terminal:
    def __init__(self, answers: list[str], secrets: list[str]) -> None:
        self.answers, self.secrets, self.said = answers, secrets, []

    def ask(self, _: str) -> str:
        return self.answers.pop(0)

    def ask_secret(self, _: str) -> str:
        return self.secrets.pop(0)

    def say(self, text: str) -> None:
        self.said.append(text)


def check(key: str) -> str:
    if key != GOOD_KEY:
        raise KeyProblem("Anthropic didn't accept that key.")
    return key


def test_first_setup_asks_for_a_pin_and_a_working_key(tmp_path: Path) -> None:
    env = EnvFile(tmp_path / ".env", Secrets())
    terminal = Terminal([], ["123", "246810", "999999", "246810", "246810", "sk-ant-bad", GOOD_KEY])
    run(env, terminal.ask, terminal.ask_secret, terminal.say, "http://pi:8000/admin", check)
    assert env.get(PIN_KEY) == "246810" and env.get(ANTHROPIC_KEY) == GOOD_KEY
    said = "\n".join(terminal.said)
    assert "6 to 12 digits" in said and "didn't match" in said and "didn't accept" in said
    assert "http://pi:8000/admin" in said and GOOD_KEY not in said


def test_setup_can_generate_a_pin_and_skip_the_key(tmp_path: Path) -> None:
    env = EnvFile(tmp_path / ".env", Secrets())
    terminal = Terminal([], ["", ""])
    run(env, terminal.ask, terminal.ask_secret, terminal.say, "url", check)
    pin = env.get(PIN_KEY)
    assert pin and any(pin in line for line in terminal.said), "a generated PIN is shown once"
    assert env.get(ANTHROPIC_KEY) is None and any("Skipped" in line for line in terminal.said)


def test_running_setup_again_keeps_what_is_set(tmp_path: Path) -> None:
    env = EnvFile(tmp_path / ".env", Secrets(admin_pin="246810", anthropic_api_key=GOOD_KEY))
    terminal = Terminal(["n", ""], [])
    run(env, terminal.ask, terminal.ask_secret, terminal.say, "url", check)
    assert env.get(PIN_KEY) == "246810" and env.get(ANTHROPIC_KEY) == GOOD_KEY
    assert not (tmp_path / ".env").exists(), "nothing rewritten"
