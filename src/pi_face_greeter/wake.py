"""Always-on wake word detection with openWakeWord's ONNX models on onnxruntime.

The streaming math (80 ms steps, a 76-frame mel window per embedding, 16 embeddings per score)
follows openWakeWord's reference implementation, which is Apache-2.0 licensed.
"""

import threading
import time
from collections.abc import Callable
from pathlib import Path

import numpy as np
import numpy.typing as npt

from pi_face_greeter.config import WakeConfig
from pi_face_greeter.models import (
    MELSPECTROGRAM,
    SPEECH_EMBEDDING,
    WAKE_WORDS,
    ModelError,
    require_model,
)

STEP_SAMPLES = 1280
MEL_CONTEXT_SAMPLES = 480
MEL_WINDOW = 76
MEL_BINS = 32
MEL_PER_STEP = 8
EMBEDDING_SIZE = 96
CONFIRM_SAMPLES = 32_000
"""The last 2 s of audio, long enough to hold the whole wake phrase."""
WARMUP_STEPS = 5
"""Scores right after a reset are unreliable while the buffers refill."""

Pcm16 = npt.NDArray[np.int16]


def wake_model_path(config: WakeConfig, models_path: Path) -> Path:
    assert config.model is not None
    if config.model in WAKE_WORDS:
        return require_model(WAKE_WORDS[config.model], models_path)
    path = models_path / config.model
    if not path.is_file():
        raise ModelError(f"wake word model {path} is missing")
    return path


def session(path: Path) -> object:
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.intra_op_num_threads = 1
    options.inter_op_num_threads = 1
    return ort.InferenceSession(str(path), sess_options=options, providers=["CPUExecutionProvider"])


class WakeWordModel:
    """Turns 16 kHz int16 audio into wake word scores, one per 80 ms step."""

    def __init__(self, config: WakeConfig, models_path: Path) -> None:
        self._mel = session(require_model(MELSPECTROGRAM, models_path))
        self._embedding = session(require_model(SPEECH_EMBEDDING, models_path))
        self._wake = session(wake_model_path(config, models_path))
        wake_input = self._wake.get_inputs()[0]
        self._wake_input = wake_input.name
        self._wake_frames = int(wake_input.shape[1])
        silence = np.zeros((1, 16000), dtype=np.float32)
        silent_mels = np.squeeze(self._mel.run(None, {"input": silence})[0]) / 10 + 2
        window = silent_mels[-MEL_WINDOW:][None, :, :, None].astype(np.float32)
        self._silence = self._embedding.run(None, {"input_1": window})[0].reshape(1, EMBEDDING_SIZE)
        self.reset()

    def reset(self) -> None:
        self._audio = np.zeros(0, dtype=np.int16)
        self._context = np.zeros(MEL_CONTEXT_SAMPLES, dtype=np.int16)
        self._mels = np.ones((MEL_WINDOW, MEL_BINS), dtype=np.float32)
        self._embeddings = np.repeat(self._silence, self._wake_frames, axis=0).astype(np.float32)
        self._steps = 0

    def _step(self, block: Pcm16) -> float:
        audio = np.concatenate([self._context, block]).astype(np.float32)[None, :]
        mel = np.squeeze(self._mel.run(None, {"input": audio})[0]) / 10 + 2
        self._context = block[-MEL_CONTEXT_SAMPLES:]
        self._mels = np.vstack([self._mels, mel[-MEL_PER_STEP:]])[-MEL_WINDOW:]
        window = self._mels[None, :, :, None].astype(np.float32)
        embedding = self._embedding.run(None, {"input_1": window})[0].reshape(1, EMBEDDING_SIZE)
        self._embeddings = np.vstack([self._embeddings, embedding])[-self._wake_frames :]
        features = self._embeddings[None, :, :]
        score = float(self._wake.run(None, {self._wake_input: features})[0].max())
        self._steps += 1
        return score if self._steps > WARMUP_STEPS else 0.0

    def scores(self, samples: Pcm16) -> list[float]:
        self._audio = np.concatenate([self._audio, samples])
        steps = len(self._audio) // STEP_SAMPLES
        blocks = self._audio[: steps * STEP_SAMPLES].reshape(steps, STEP_SAMPLES)
        self._audio = self._audio[steps * STEP_SAMPLES :]
        return [self._step(block) for block in blocks]


class WakeWord:
    """Feeds microphone chunks to the model while enabled and calls `on_wake` on a hit."""

    def __init__(
        self,
        model: WakeWordModel,
        config: WakeConfig,
        on_wake: Callable[[float], None],
        monotonic: Callable[[], float] = time.monotonic,
        confirm: Callable[[npt.NDArray[np.float32]], bool] | None = None,
    ) -> None:
        self._model = model
        self._config = config
        self._on_wake = on_wake
        self._monotonic = monotonic
        self._enabled = threading.Event()
        self._lock = threading.Lock()
        self._quiet_until = 0.0
        self._streak = 0
        self._confirm = confirm
        self._recent = np.zeros(0, dtype=np.float32)

    def enable(self) -> None:
        if self._enabled.is_set():
            return
        with self._lock:
            self._model.reset()
            self._streak = 0
            self._recent = np.zeros(0, dtype=np.float32)
        self._enabled.set()

    def disable(self) -> None:
        self._enabled.clear()

    def feed(self, chunk: npt.NDArray[np.float32]) -> None:
        if not self._enabled.is_set():
            return
        pcm = (np.clip(chunk, -1, 1) * 32767).astype(np.int16)
        best = 0.0
        with self._lock:
            self._recent = np.concatenate([self._recent, chunk])[-CONFIRM_SAMPLES:]
            for score in self._model.scores(pcm):
                self._streak = self._streak + 1 if score >= self._config.threshold else 0
                if self._streak >= self._config.patience:
                    best = max(best, score)
        now = self._monotonic()
        if not best or now < self._quiet_until:
            return
        if self._confirm and not self._confirm(self._recent):
            with self._lock:
                self._streak = 0
            return
        self._quiet_until = now + self._config.cooldown_seconds
        self.disable()
        self._on_wake(best)
