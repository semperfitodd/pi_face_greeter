"""Microphone capture through PipeWire and streaming speech-to-text with Moonshine."""

import logging
import shutil
import subprocess
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt

from pi_face_greeter.config import AudioInConfig

logger = logging.getLogger(__name__)

SAMPLE_RATE = 16_000
CHUNK_SAMPLES = 1_600
STT_UPDATE_INTERVAL = 0.2
MOONSHINE_DIR = "moonshine"

Samples = npt.NDArray[np.float32]
ChunkCallback = Callable[[Samples], None]


class AudioInError(Exception):
    pass


def to_float(raw: bytes) -> Samples:
    return np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0


class Microphone:
    """Reads 100 ms chunks from `pw-cat --record` and hands them to subscribers.

    It stays open while the robot talks, so it needs a speakerphone that cancels its own echo.
    """

    def __init__(self, target: str | None) -> None:
        self._target = target
        self._process: subprocess.Popen[bytes] | None = None
        self._thread: threading.Thread | None = None
        self._subscribers: list[ChunkCallback] = []
        self._lock = threading.Lock()
        self._stopping = threading.Event()
        self.last_chunk_at = 0.0

    def command(self) -> list[str]:
        command = [
            "pw-cat",
            "--record",
            "--raw",
            "--format=s16",
            "--channels=1",
            f"--rate={SAMPLE_RATE}",
        ]
        if self._target:
            command.append(f"--target={self._target}")
        return [*command, "-"]

    def start(self) -> "Microphone":
        if self._thread is not None:
            return self
        if not shutil.which("pw-cat"):
            raise AudioInError("pw-cat not found; the microphone needs PipeWire")
        self._stopping.clear()
        self._process = subprocess.Popen(
            self.command(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
        )
        self._thread = threading.Thread(target=self._run, name="microphone", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stopping.set()
        if self._process is not None:
            self._process.kill()
            self._process.wait()
            self._process = None
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None

    def __enter__(self) -> "Microphone":
        return self.start()

    def __exit__(self, *_: object) -> None:
        self.stop()

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def subscribe(self, callback: ChunkCallback) -> Callable[[], None]:
        with self._lock:
            self._subscribers.append(callback)

        def unsubscribe() -> None:
            with self._lock:
                if callback in self._subscribers:
                    self._subscribers.remove(callback)

        return unsubscribe

    def _run(self) -> None:
        assert self._process is not None and self._process.stdout is not None
        stdout = self._process.stdout
        size = CHUNK_SAMPLES * 2
        while raw := stdout.read(size):
            self.last_chunk_at = time.monotonic()
            with self._lock:
                subscribers = list(self._subscribers)
            if not subscribers:
                continue
            samples = to_float(raw)
            for callback in subscribers:
                try:
                    callback(samples)
                except Exception:
                    logger.exception("Microphone subscriber failed")
        if not self._stopping.is_set():
            logger.warning("Microphone stream ended unexpectedly")


@dataclass(frozen=True)
class Utterance:
    text: str
    duration: float


Heard = Callable[[str], bool]
"""Gets the words so far each time they change; False means they don't count as speech."""


class Hearing:
    """Listens from the moment it's created until one utterance is complete.

    It can be opened while the robot is still talking: `wait()` then returns what was said over
    it, or carries on listening.
    """

    def __init__(
        self, stream: Any, microphone: Microphone, config: AudioInConfig, heard: Heard
    ) -> None:
        self._stream = stream
        self._config = config
        self._heard = heard
        self._changed = threading.Condition()
        self._line_started_at: float | None = None
        self._utterance: Utterance | None = None
        self._feeding = threading.Lock()
        self._open = True
        stream.add_listener(self._on_event)
        stream.start()
        self._unsubscribe = microphone.subscribe(self._feed)

    def _feed(self, chunk: Samples) -> None:
        with self._feeding:
            if self._open:
                self._stream.add_audio(chunk.tolist())

    def _on_event(self, event: Any) -> None:
        from moonshine_voice.transcriber import LineCompleted, LineStarted, LineTextChanged

        if self._utterance is not None:
            return
        if isinstance(event, LineStarted):
            with self._changed:
                self._line_started_at = time.monotonic()
                self._changed.notify_all()
        elif isinstance(event, LineTextChanged | LineCompleted):
            text = event.line.text.strip()
            counts = bool(text) and self._heard(text)
            if isinstance(event, LineCompleted):
                with self._changed:
                    self._line_started_at = None
                    if counts:
                        self._utterance = Utterance(text, event.line.duration)
                    self._changed.notify_all()

    def wait(self) -> Utterance | None:
        """The utterance, or None if nobody starts talking in time. Closes the stream."""
        give_up_at = time.monotonic() + self._config.start_timeout_seconds
        with self._changed:
            while self._utterance is None:
                limit = give_up_at
                if self._line_started_at is not None:
                    limit = self._line_started_at + self._config.max_utterance_seconds
                remaining = limit - time.monotonic()
                if remaining <= 0:
                    break
                self._changed.wait(remaining)
        self.close()
        return self._utterance

    def close(self) -> None:
        self._unsubscribe()
        with self._feeding:
            if self._open:
                self._open = False
                self._stream.stop()
                self._stream.close()


def moonshine_model(config: AudioInConfig, models_path: Path, download: bool) -> tuple[str, Any]:
    from moonshine_voice import ModelArch, get_model_for_language

    arch = {
        "tiny": ModelArch.TINY_STREAMING,
        "small": ModelArch.SMALL_STREAMING,
        "medium": ModelArch.MEDIUM_STREAMING,
    }[config.stt_model]
    cache = models_path / MOONSHINE_DIR
    if not download and not cache.exists():
        raise AudioInError(f"{cache} is missing; run `pgf download-models`")
    path, arch = get_model_for_language("en", arch, cache_root=cache, on_progress=lambda *_: None)
    return path, arch


class MoonshineRecognizer:
    def __init__(self, config: AudioInConfig, models_path: Path) -> None:
        from moonshine_voice import Transcriber

        path, arch = moonshine_model(config, models_path, download=False)
        options = {} if config.vad_threshold is None else {"vad_threshold": config.vad_threshold}
        self._transcriber = Transcriber(path, arch, STT_UPDATE_INTERVAL, options)
        self._lock = threading.Lock()

    def transcribe(self, samples: Samples) -> str:
        """All of a short clip at once, without keyterms biasing what it hears."""
        with self._lock:
            self._transcriber.set_keyterms(None)
            transcript = self._transcriber.transcribe_without_streaming(
                samples.tolist(), SAMPLE_RATE
            )
        return " ".join(line.text.strip() for line in transcript.lines).strip()

    def listen(
        self,
        microphone: Microphone,
        config: AudioInConfig,
        heard: Heard = lambda _: True,
        keyterms: Sequence[str] = (),
    ) -> Hearing:
        with self._lock:
            self._transcriber.set_keyterms(list(keyterms) or None)
        return Hearing(
            self._transcriber.create_stream(STT_UPDATE_INTERVAL), microphone, config, heard
        )


def download_stt_model(config: AudioInConfig, models_path: Path) -> str:
    path, _ = moonshine_model(config, models_path, download=True)
    return path
