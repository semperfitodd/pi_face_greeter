"""Speaker volume through WirePlumber's wpctl, which remembers it across reboots."""

import re
import shutil
import subprocess

DEFAULT_SINK = "@DEFAULT_AUDIO_SINK@"
READING = re.compile(r"Volume:\s*([\d.]+)")


class VolumeError(Exception):
    pass


class Volume:
    """Reads and sets the output's volume as a percentage, 0 to 100."""

    def __init__(self, target: str | None) -> None:
        self.target = target or DEFAULT_SINK

    def _wpctl(self, *args: str) -> str:
        try:
            done = subprocess.run(
                ["wpctl", *args], capture_output=True, text=True, timeout=5, check=True
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise VolumeError(f"wpctl failed: {exc}") from exc
        return done.stdout

    def get(self) -> int:
        match = READING.search(self._wpctl("get-volume", self.target))
        if match is None:
            raise VolumeError("wpctl gave no volume")
        return round(float(match[1]) * 100)

    def set(self, percent: int) -> None:
        self._wpctl("set-volume", self.target, f"{max(0, min(percent, 100)) / 100:.2f}")


def build_volume(target: str | None) -> Volume | None:
    return Volume(target) if shutil.which("wpctl") else None
