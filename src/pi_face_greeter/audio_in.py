"""Microphone capture through PipeWire and streaming speech-to-text with Moonshine."""

import logging
import shutil
import subprocess
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import numpy as np
import numpy.typing as npt

from pi_face_greeter.config import AudioInConfig

logger = logging.getLogger(__name__)

SAMPLE_RATE = 16_000
CHUNK_SAMPLES = 1_600
LEVEL_GAIN = 8.0
STT_UPDATE_INTERVAL = 0.2
MOONSHINE_DIR = "moonshine"

Samples = npt.NDArray[np.float32]
ChunkCallback = Callable[[Samples], None]


class AudioInError(Exception):
    pass


def to_float(raw: bytes) -> Samples:
    return np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0


def level(samples: Samples) -> float:
    if samples.size == 0:
        return 0.0
    return min(1.0, float(np.sqrt(np.mean(samples**2))) * LEVEL_GAIN)


class Microphone:
    """Reads 100 ms chunks from `pw-cat --record` and hands them to subscribers.

    While muted (the robot is talking) chunks only reach subscribers that asked for them,
    so speech recognition never hears the robot itself.
    """

    def __init__(self, target: str | None) -> None:
        self._target = target
        self._process: subprocess.Popen[bytes] | None = None
        self._thread: threading.Thread | None = None
        self._subscribers: list[tuple[ChunkCallback, bool]] = []
        self._lock = threading.Lock()
        self._muted = threading.Event()
        self._stopping = threading.Event()
        self.level = 0.0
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

    def mute(self) -> None:
        self._muted.set()
        self.level = 0.0

    def unmute(self) -> None:
        self._muted.clear()

    def subscribe(
        self, callback: ChunkCallback, *, while_muted: bool = False
    ) -> Callable[[], None]:
        entry = (callback, while_muted)
        with self._lock:
            self._subscribers.append(entry)

        def unsubscribe() -> None:
            with self._lock:
                if entry in self._subscribers:
                    self._subscribers.remove(entry)

        return unsubscribe

    def _run(self) -> None:
        assert self._process is not None and self._process.stdout is not None
        stdout = self._process.stdout
        size = CHUNK_SAMPLES * 2
        while raw := stdout.read(size):
            self.last_chunk_at = time.monotonic()
            muted = self._muted.is_set()
            with self._lock:
                subscribers = [cb for cb, always in self._subscribers if always or not muted]
            if not subscribers:
                continue
            samples = to_float(raw)
            if not muted:
                self.level = level(samples)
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


class SpeechHooks(Protocol):
    def on_speech_start(self) -> None: ...

    def on_partial(self, text: str) -> None: ...


class NoHooks:
    def on_speech_start(self) -> None:
        pass

    def on_partial(self, text: str) -> None:
        pass


class Recognizer(Protocol):
    def listen(
        self,
        microphone: Microphone,
        config: AudioInConfig,
        hooks: SpeechHooks,
        keyterms: Sequence[str],
    ) -> Utterance | None: ...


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
    """One utterance per `listen()`: waits for speech to start, returns the completed line."""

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
        hooks: SpeechHooks,
        keyterms: Sequence[str] = (),
    ) -> Utterance | None:
        from moonshine_voice.transcriber import LineCompleted, LineStarted, LineTextChanged

        with self._lock:
            self._transcriber.set_keyterms(list(keyterms) or None)
        stream = self._transcriber.create_stream(STT_UPDATE_INTERVAL)
        started = threading.Event()
        completed: list[Utterance] = []
        finished = threading.Event()

        def on_event(event: Any) -> None:
            if isinstance(event, LineStarted) and not started.is_set():
                started.set()
                hooks.on_speech_start()
            elif isinstance(event, LineTextChanged) and not finished.is_set():
                hooks.on_partial(event.line.text.strip())
            elif isinstance(event, LineCompleted) and event.line.text.strip():
                completed.append(Utterance(event.line.text.strip(), event.line.duration))
                finished.set()

        feeding = threading.Lock()
        open_for_audio = True

        def feed(chunk: Samples) -> None:
            with feeding:
                if open_for_audio:
                    stream.add_audio(chunk.tolist())

        stream.add_listener(on_event)
        stream.start()
        unsubscribe = microphone.subscribe(feed)
        try:
            if not started.wait(config.start_timeout_seconds):
                return None
            finished.wait(config.max_utterance_seconds)
        finally:
            unsubscribe()
            with feeding:
                open_for_audio = False
                stream.stop()
                stream.close()
        return completed[0] if completed else None


def download_stt_model(config: AudioInConfig, models_path: Path) -> str:
    path, _ = moonshine_model(config, models_path, download=True)
    return path
