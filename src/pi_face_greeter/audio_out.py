"""Text to speech with Piper and playback that reports a loudness level for the mouth."""

import logging
import re
import shutil
import subprocess
import tempfile
import threading
import time
import wave
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator
from pathlib import Path

import numpy as np
import numpy.typing as npt

from pi_face_greeter.config import AudioOutConfig
from pi_face_greeter.models import require_model, voice

logger = logging.getLogger(__name__)

Pcm = npt.NDArray[np.int16]
LevelCallback = Callable[[float], None]

CHUNK_SECONDS = 0.02
LEVEL_GAIN = 4.0
PLAYBACK_LATENCY = "100ms"
PLAYBACK_DELAY_SECONDS = 0.15
"""From writing the first chunk to hearing it: pw-cat starting up plus its buffer."""
WRITE_AHEAD_SECONDS = 0.3
"""How far the audio is fed ahead of what's heard, so the speaker never runs dry."""
CHIME_RATE = 22_050


class AudioOutError(Exception):
    pass


def level(chunk: Pcm) -> float:
    """Mouth openness 0..1 from the chunk's RMS loudness."""
    if chunk.size == 0:
        return 0.0
    rms = float(np.sqrt(np.mean(chunk.astype(np.float32) ** 2))) / 32768.0
    return min(1.0, rms * LEVEL_GAIN)


def chunks(pcm: Pcm, rate: int) -> Iterator[Pcm]:
    step = max(1, int(rate * CHUNK_SECONDS))
    for start in range(0, len(pcm), step):
        yield pcm[start : start + step]


def play_paced(
    pcm: Pcm,
    rate: int,
    on_level: LevelCallback,
    stop: threading.Event,
    write: Callable[[Pcm], None],
    *,
    ahead: float,
    delay: float,
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> bool:
    """Feeds `write` a little ahead of real time and reports each chunk's loudness when it is
    heard, `delay` after the first write, so the mouth moves with the voice rather than with
    how fast the audio can be handed over. Returns False if `stop` interrupted it."""
    parts = list(chunks(pcm, rate))
    levels = [level(part) for part in parts]
    start = monotonic() + delay
    written, reported = 0, -1
    while True:
        if stop.is_set():
            return False
        elapsed = monotonic() - start
        heard = int(elapsed / CHUNK_SECONDS) if elapsed >= 0 else -1
        if heard >= len(parts):
            return True
        if heard >= 0 and heard != reported:
            on_level(levels[heard])
            reported = heard
        while written < len(parts) and written * CHUNK_SECONDS < elapsed + delay + ahead:
            write(parts[written])
            written += 1
        sleep(CHUNK_SECONDS / 2)


def chime(rate: int = CHIME_RATE) -> Pcm:
    """Two short rising notes that say "I'm listening"."""
    notes = []
    for frequency in (660.0, 880.0):
        t = np.arange(int(rate * 0.09)) / rate
        envelope = np.minimum(1.0, np.minimum(t, t[::-1]) * 60)
        notes.append(0.25 * envelope * np.sin(2 * np.pi * frequency * t))
    return (np.concatenate(notes) * 32767).astype(np.int16)


class Player(ABC):
    @abstractmethod
    def play(self, pcm: Pcm, rate: int, on_level: LevelCallback, stop: threading.Event) -> bool:
        """Play mono 16-bit audio; return False if `stop` interrupted it."""


class PipeWirePlayer(Player):
    """Streams to PipeWire with pw-cat: default output unless a target node is configured."""

    def __init__(self, target: str | None) -> None:
        self.target = target

    def play(self, pcm: Pcm, rate: int, on_level: LevelCallback, stop: threading.Event) -> bool:
        command = [
            "pw-cat",
            "--playback",
            "--raw",
            "--format=s16",
            "--channels=1",
            f"--rate={rate}",
            f"--latency={PLAYBACK_LATENCY}",
        ]
        if self.target:
            command.append(f"--target={self.target}")
        command.append("-")
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        assert process.stdin is not None
        stdin = process.stdin
        completed = False
        try:
            completed = play_paced(
                pcm,
                rate,
                on_level,
                stop,
                lambda chunk: stdin.write(chunk.astype("<i2").tobytes()),
                ahead=WRITE_AHEAD_SECONDS,
                delay=PLAYBACK_DELAY_SECONDS,
            )
            stdin.close()
        except BrokenPipeError:
            completed = False
        finally:
            if not completed:
                process.kill()
            stderr = process.stderr.read() if process.stderr else b""
            process.wait()
            on_level(0.0)
        if completed and process.returncode != 0:
            raise AudioOutError(f"pw-cat failed: {stderr.decode().strip()}")
        return completed


class AfplayPlayer(Player):
    """macOS development playback: plays a temp WAV, paces the level by the clock."""

    def play(self, pcm: Pcm, rate: int, on_level: LevelCallback, stop: threading.Event) -> bool:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "speech.wav"
            with wave.open(str(path), "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(rate)
                wav.writeframes(pcm.astype("<i2").tobytes())
            process = subprocess.Popen(["afplay", str(path)])
            completed = play_paced(pcm, rate, on_level, stop, lambda _: None, ahead=0, delay=0)
            if not completed:
                process.kill()
            process.wait()
            on_level(0.0)
        return completed


def default_player(config: AudioOutConfig) -> Player:
    if shutil.which("pw-cat"):
        return PipeWirePlayer(config.device)
    if shutil.which("afplay"):
        return AfplayPlayer()
    raise AudioOutError("no audio player found (need pw-cat or afplay)")


def respeller(pronunciations: dict[str, str]) -> Callable[[str], str]:
    """Replaces whole words, ignoring case, with spellings the voice says correctly."""
    if not pronunciations:
        return lambda text: text
    spellings = {word.casefold(): spelling for word, spelling in pronunciations.items()}
    pattern = re.compile(
        r"\b(" + "|".join(re.escape(word) for word in pronunciations) + r")\b", re.IGNORECASE
    )
    return lambda text: pattern.sub(lambda m: spellings[m.group(0).casefold()], text)


class Synthesizer:
    def __init__(self, config: AudioOutConfig, models_path: Path) -> None:
        from piper_tts import PiperVoice, SynthesisConfig

        selected = voice(config.voice)
        self._voice = PiperVoice.load(
            require_model(selected.model, models_path),
            require_model(selected.config, models_path),
        )
        self._settings = SynthesisConfig(length_scale=config.length_scale)
        self._respell = respeller(config.pronunciations)
        self.sample_rate: int = self._voice.config.sample_rate

    def synthesize(self, text: str) -> Iterator[Pcm]:
        """One PCM array per sentence, so playback can start before the rest is ready."""
        for chunk in self._voice.synthesize(self._respell(text), self._settings):
            yield np.frombuffer(chunk.audio_int16_bytes, dtype=np.int16)


class Speaker:
    """Speaks one thing at a time; `stop()` cuts off the current utterance."""

    def __init__(self, synthesizer: Synthesizer, player: Player) -> None:
        self._synth = synthesizer
        self._player = player
        self._lock = threading.Lock()
        self._stop = threading.Event()

    def say(self, text: str, on_level: LevelCallback = lambda _: None) -> bool:
        text = " ".join(text.split())
        if not text:
            return True
        with self._lock:
            self._stop.clear()
            for pcm in self._synth.synthesize(text):
                if not self._player.play(pcm, self._synth.sample_rate, on_level, self._stop):
                    return False
            return True

    def chime(self) -> None:
        with self._lock:
            self._stop.clear()
            self._player.play(chime(), CHIME_RATE, lambda _: None, self._stop)

    def stop(self) -> None:
        self._stop.set()


def build_speaker(config: AudioOutConfig, models_path: Path) -> Speaker:
    return Speaker(Synthesizer(config, models_path), default_player(config))
