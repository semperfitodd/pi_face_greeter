from pathlib import Path

import pytest

from pi_face_greeter import system
from pi_face_greeter.system import (
    CpuMeter,
    clock_is_set,
    meminfo,
    restart_service,
    throttling,
    wifi_dbm,
)


def test_throttle_flags_now_and_since_boot(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(system, "run", lambda *_: "throttled=0x50004")
    assert throttling() == {
        "now": ["throttled"],
        "since_boot": ["under-voltage", "throttled"],
    }


def test_cpu_percent_between_readings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(system, "PROC", tmp_path)
    stat = tmp_path / "stat"
    stat.write_text("cpu  100 0 100 700 100 0 0 0 0 0\n")
    meter = CpuMeter()
    assert meter.percent() is None
    stat.write_text("cpu  200 0 200 800 100 0 0 0 0 0\n")
    assert meter.percent() == pytest.approx(66.7)


def test_memory_and_wifi_from_proc(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(system, "PROC", tmp_path)
    (tmp_path / "meminfo").write_text("MemTotal: 8000 kB\nMemAvailable: 6000 kB\n")
    (tmp_path / "net").mkdir()
    (tmp_path / "net/wireless").write_text(
        "header\nheader\n wlan0: 0000   58.  -52.  -256 0 0 0 0 0 0\n"
    )
    assert meminfo() == {"MemTotal": 8_192_000, "MemAvailable": 6_144_000}
    assert wifi_dbm() == -52


def test_clock_is_trusted_once_a_time_server_answers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(system, "TIME_SYNC", tmp_path / "timesync")
    assert clock_is_set(), "a computer without systemd-timesyncd keeps its own time"
    (tmp_path / "timesync").mkdir()
    assert not clock_is_set()
    (tmp_path / "timesync/synchronized").touch()
    assert clock_is_set()


def test_restart_only_when_run_by_systemd(monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[list[str]] = []
    monkeypatch.setattr(system.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(system.subprocess, "Popen", lambda command, **_: started.append(command))
    monkeypatch.delenv("INVOCATION_ID", raising=False)
    assert not restart_service() and not started
    monkeypatch.setenv("INVOCATION_ID", "abc")
    assert restart_service()
    assert started == [["systemctl", "--user", "--no-block", "restart", "pi-face-greeter"]]
