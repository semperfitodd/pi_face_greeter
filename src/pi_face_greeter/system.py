"""Health of the computer the robot runs on, read from Linux and the Raspberry Pi firmware.

Anything a machine doesn't offer (a Mac, a Pi without a fan) comes back as None.
"""

import os
import platform
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

PROC = Path("/proc")
SYS = Path("/sys")
SERVICE = "pi-face-greeter"
LOG_LINES = 150
TIME_SYNC = Path("/run/systemd/timesync")

THROTTLE_FLAGS = {
    0: "under-voltage",
    1: "CPU speed capped",
    2: "throttled",
    3: "soft temperature limit",
}
"""Bits of `vcgencmd get_throttled`; the same bit + 16 means it happened since boot."""


def read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip().rstrip("\x00")
    except OSError:
        return None


def run(*command: str) -> str | None:
    if not shutil.which(command[0]):
        return None
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=3, check=True)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip()


def clock_is_set() -> bool:
    """Whether the time can be trusted. A Pi without a clock battery starts up at the time it was
    switched off, until it hears from a time server."""
    return not TIME_SYNC.exists() or (TIME_SYNC / "synchronized").exists()


def number(text: str | None, scale: float = 1.0) -> float | None:
    try:
        return float(text) * scale if text is not None else None
    except ValueError:
        return None


def meminfo() -> dict[str, int]:
    """Values in bytes."""
    values = {}
    for line in (read(PROC / "meminfo") or "").splitlines():
        key, _, rest = line.partition(":")
        parts = rest.split()
        if parts and parts[0].isdigit():
            values[key] = int(parts[0]) * 1024
    return values


def throttling() -> dict[str, list[str]] | None:
    raw = run("vcgencmd", "get_throttled")
    if not raw or "=" not in raw:
        return None
    bits = int(raw.split("=", 1)[1], 16)
    return {
        "now": [name for bit, name in THROTTLE_FLAGS.items() if bits >> bit & 1],
        "since_boot": [name for bit, name in THROTTLE_FLAGS.items() if bits >> (bit + 16) & 1],
    }


def supply_volts() -> float | None:
    raw = run("vcgencmd", "pmic_read_adc", "EXT5V_V")
    if not raw or "=" not in raw:
        return None
    return number(raw.rsplit("=", 1)[1].rstrip("V"))


def fan_rpm() -> float | None:
    for path in SYS.glob("devices/platform/cooling_fan/hwmon/*/fan1_input"):
        return number(read(path))
    return None


def wifi_dbm() -> float | None:
    lines = (read(PROC / "net/wireless") or "").splitlines()[2:]
    fields = lines[0].split() if lines else []
    return number(fields[3].rstrip(".")) if len(fields) > 3 else None


def local_ip() -> str | None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.0.2.1", 9))
            return str(probe.getsockname()[0])
        except OSError:
            return None


def os_name() -> str:
    for line in (read(Path("/etc/os-release")) or "").splitlines():
        if line.startswith("PRETTY_NAME="):
            return line.split("=", 1)[1].strip('"')
    return platform.platform()


def process_memory() -> int | None:
    for line in (read(PROC / "self/status") or "").splitlines():
        if line.startswith("VmRSS:"):
            return int(line.split()[1]) * 1024
    return None


class CpuMeter:
    """CPU use between one reading and the next."""

    def __init__(self) -> None:
        self._last: tuple[int, int] | None = None
        self._lock = threading.Lock()

    def percent(self) -> float | None:
        line = (read(PROC / "stat") or "").splitlines()[:1]
        if not line or not line[0].startswith("cpu "):
            return None
        ticks = [int(v) for v in line[0].split()[1:]]
        idle, total = ticks[3] + ticks[4], sum(ticks)
        with self._lock:
            last, self._last = self._last, (idle, total)
        if last is None or total == last[1]:
            return None
        return round(100 * (1 - (idle - last[0]) / (total - last[1])), 1)


class SystemMonitor:
    def __init__(self, data_path: Path) -> None:
        self._data_path = data_path
        self._cpu = CpuMeter()
        self._started = time.monotonic()
        self._cpu.percent()

    def stats(self) -> dict[str, Any]:
        memory = meminfo()
        disk = shutil.disk_usage(self._data_path if self._data_path.exists() else "/")
        load = os.getloadavg() if hasattr(os, "getloadavg") else None
        return {
            "model": read(PROC / "device-tree/model") or platform.machine(),
            "os": os_name(),
            "kernel": platform.release(),
            "hostname": socket.gethostname(),
            "ip": local_ip(),
            "uptime_seconds": number(((read(PROC / "uptime") or "").split() or [None])[0]),
            "cpu_percent": self._cpu.percent(),
            "cores": os.cpu_count(),
            "load": [round(v, 2) for v in load] if load else None,
            "cpu_mhz": number(
                read(SYS / "devices/system/cpu/cpu0/cpufreq/scaling_cur_freq"), 1 / 1000
            ),
            "temperature_c": number(read(SYS / "class/thermal/thermal_zone0/temp"), 1 / 1000),
            "fan_rpm": fan_rpm(),
            "throttling": throttling(),
            "supply_volts": supply_volts(),
            "memory": {
                "used": memory["MemTotal"] - memory["MemAvailable"],
                "total": memory["MemTotal"],
            }
            if "MemTotal" in memory and "MemAvailable" in memory
            else None,
            "swap": {"used": memory["SwapTotal"] - memory["SwapFree"], "total": memory["SwapTotal"]}
            if memory.get("SwapTotal")
            else None,
            "disk": {"used": disk.used, "total": disk.total},
            "wifi_dbm": wifi_dbm(),
            "app": {
                "uptime_seconds": round(time.monotonic() - self._started),
                "memory": process_memory(),
            },
        }


def recent_logs(lines: int = LOG_LINES) -> list[str]:
    """The robot service's latest log lines, newest last; empty when not run by systemd."""
    output = run(
        "journalctl", "--user-unit", SERVICE, "-n", str(lines), "-o", "short-iso", "--no-pager"
    )
    return output.splitlines() if output else []


def restart_service() -> bool:
    """Asks systemd to restart the robot; False when it isn't running under systemd."""
    if "INVOCATION_ID" not in os.environ or not shutil.which("systemctl"):
        return False
    subprocess.Popen(
        ["systemctl", "--user", "--no-block", "restart", SERVICE], start_new_session=True
    )
    return True
