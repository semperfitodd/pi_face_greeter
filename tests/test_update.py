import sys
import threading
from pathlib import Path

import pytest

from pi_face_greeter import update
from pi_face_greeter.update import FAILED_LINES, REBOOT_LINE, Updater, UpdateResult, tail

LOG = """Reading package lists...
(Reading database ... 5%\r(Reading database ... 100%
2 upgraded, 1 newly installed, 0 to remove and 0 not upgraded.
Setting up linux-image-rpi-2712 (1:6.12) ...
0 upgraded, 0 newly installed, 0 to remove and 0 not upgraded.
"""


@pytest.fixture(autouse=True)
def fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(update, "POLL_SECONDS", 0.01)


def updater(tmp_path: Path, code: str) -> Updater:
    return Updater((sys.executable, "-c", code), tmp_path / "unit", tmp_path / "log")


def test_update_shows_live_output_and_counts_packages(tmp_path: Path) -> None:
    (tmp_path / "log").write_text(LOG)
    shown: list[list[str]] = []
    result = updater(tmp_path, "import time; time.sleep(0.3)").run(shown.append, threading.Event())
    assert result == UpdateResult(True, 3, True)
    assert len(shown) == 1 and "(Reading database ... 100%" in shown[0]


@pytest.mark.parametrize("code", ["raise SystemExit(1)", None])
def test_a_failed_update_is_admitted(tmp_path: Path, code: str | None) -> None:
    job = updater(tmp_path, code) if code else Updater(("/no/such/command",))
    result = job.run(lambda _: None, threading.Event())
    assert result.spoken()[0] in FAILED_LINES


def test_only_allowed_once_the_job_is_installed(tmp_path: Path) -> None:
    job = updater(tmp_path, "")
    assert not job.allowed
    (tmp_path / "unit").touch()
    assert job.allowed


def test_what_she_says_afterwards() -> None:
    first = lambda lines: lines[0]  # noqa: E731
    assert "1 new package." in UpdateResult(True, 1).spoken(first)[0]
    assert UpdateResult(True, 9, True).spoken(first)[1] == REBOOT_LINE
    assert "nothing to update" in UpdateResult(True).spoken(first)[0]


def test_tail_is_short() -> None:
    lines = tail("\n".join("x" * 500 for _ in range(50)))
    assert len(lines) == update.SHOWN_LINES and len(lines[0]) == update.SHOWN_CHARS
