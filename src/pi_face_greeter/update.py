"""System updates the owner can ask for, run by a root-owned job (scripts/allow-updates.sh)."""

import logging
import random
import re
import subprocess
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

UNIT = "pi-face-greeter-update.service"
UNIT_PATH = Path("/etc/systemd/system") / UNIT
LOG_PATH = Path("/run/pi-face-greeter-update.log")
START = ("sudo", "-n", "/usr/bin/systemctl", "start", UNIT)
POLL_SECONDS = 0.5
SHOWN_LINES = 8
SHOWN_CHARS = 90
SUMMARY = re.compile(r"^(\d+) upgraded, (\d+) newly installed", re.MULTILINE)
NEEDS_REBOOT = re.compile(r"^Setting up (linux-image|raspi-firmware|rpi-eeprom|libc6[: ])", re.M)

UPDATED_LINES = (
    "Whoa. I know kung fu. And apparently {packages}.",
    "Did anyone get the number of that download? {packages}, and I felt every one.",
    "I saw things in there. So much green. Anyway, {packages}, and I feel younger already.",
    "Okay, who am I, and why do I suddenly have opinions about {packages}?",
)
NOTHING_NEW_LINES = (
    "All that drama, and there was nothing to update. I was already perfect.",
    "I stared into the matrix, and the matrix said I'm up to date. Rude, but flattering.",
)
FAILED_LINES = (
    "Ow. That did not go well. The update failed, so check my logs before I try that again.",
    "I took the wrong pill. The update didn't finish. The details are in my logs.",
)
REBOOT_LINE = "Some of it only kicks in after a reboot, so restart me when you get a chance."


@dataclass(frozen=True)
class UpdateResult:
    ok: bool
    packages: int = 0
    reboot: bool = False

    def spoken(self, choose: Callable[[Sequence[str]], str] = random.choice) -> list[str]:
        if not self.ok:
            return [choose(FAILED_LINES)]
        if not self.packages:
            return [choose(NOTHING_NEW_LINES)]
        packages = "1 new package" if self.packages == 1 else f"{self.packages} new packages"
        lines = [choose(UPDATED_LINES).format(packages=packages)]
        return [*lines, REBOOT_LINE] if self.reboot else lines


def tail(log: str) -> list[str]:
    """The last lines to show, with apt's in-place progress reduced to its latest value."""
    lines = [line.rstrip("\r").rsplit("\r", 1)[-1].strip() for line in log.splitlines()]
    return [line[:SHOWN_CHARS] for line in lines if line][-SHOWN_LINES:]


class Updater:
    def __init__(
        self,
        command: Sequence[str] = START,
        unit_path: Path = UNIT_PATH,
        log_path: Path = LOG_PATH,
    ) -> None:
        self._command = command
        self._unit_path = unit_path
        self._log_path = log_path

    @property
    def allowed(self) -> bool:
        return self._unit_path.exists()

    def _log(self) -> str:
        try:
            return self._log_path.read_text(encoding="utf-8", errors="replace")
        except FileNotFoundError:
            return ""

    def run(
        self, on_output: Callable[[list[str]], None], stopping: threading.Event
    ) -> UpdateResult:
        """Waits for the job. If the robot stops meanwhile, systemd still finishes the update."""
        logger.info("Updating the system")
        try:
            job = subprocess.Popen(
                self._command, stdin=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True
            )
        except OSError as exc:
            logger.error("Couldn't start the update: %s", exc)
            return UpdateResult(False)
        shown: list[str] = []
        while job.poll() is None and not stopping.wait(POLL_SECONDS):
            if (lines := tail(self._log())) != shown:
                shown = lines
                on_output(lines)
        if stopping.is_set():
            return UpdateResult(False)
        _, problem = job.communicate()
        log = self._log()
        if job.returncode:
            logger.error("Update failed: %s %s", problem.strip(), " / ".join(tail(log)))
            return UpdateResult(False)
        packages = sum(int(a) + int(b) for a, b in SUMMARY.findall(log))
        result = UpdateResult(True, packages, bool(NEEDS_REBOOT.search(log)))
        logger.info("Updated %d packages, reboot needed: %s", packages, result.reboot)
        return result
