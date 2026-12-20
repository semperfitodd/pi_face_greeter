import subprocess

import pytest

from pi_face_greeter import volume
from pi_face_greeter.volume import DEFAULT_SINK, Volume, VolumeError


def fake_wpctl(monkeypatch: pytest.MonkeyPatch, output: str = "") -> list[list[str]]:
    calls: list[list[str]] = []

    def run(command: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, output, "")

    monkeypatch.setattr(volume.subprocess, "run", run)
    return calls


def test_reads_the_default_output_as_a_percentage(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_wpctl(monkeypatch, "Volume: 0.35\n")
    assert Volume(None).get() == 35
    assert calls == [["wpctl", "get-volume", DEFAULT_SINK]]


def test_sets_a_configured_output_and_clamps(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_wpctl(monkeypatch)
    Volume("58").set(140)
    Volume("58").set(40)
    assert calls == [["wpctl", "set-volume", "58", "1.00"], ["wpctl", "set-volume", "58", "0.40"]]


def test_failures_are_volume_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_: object, **__: object) -> None:
        raise FileNotFoundError("wpctl")

    monkeypatch.setattr(volume.subprocess, "run", broken)
    with pytest.raises(VolumeError):
        Volume(None).get()
