from pathlib import Path

import numpy as np
import pytest

from pi_face_greeter.audio_out import Synthesizer
from pi_face_greeter.config import AudioOutConfig, WakeConfig
from pi_face_greeter.models import (
    VOICES,
    WAKE_FEATURES,
    WAKE_WORDS,
    ModelError,
    is_valid,
    required_models,
)
from pi_face_greeter.wake import STEP_SAMPLES, WakeWord, WakeWordModel, wake_model_path

REPO_MODELS = Path(__file__).resolve().parents[1] / "data" / "models"


class ScriptedModel:
    def __init__(self, scores: list[float]) -> None:
        self.scripted = scores
        self.calls = 0
        self.resets = 0

    def reset(self) -> None:
        self.resets += 1

    def scores(self, samples: np.ndarray) -> list[float]:
        self.calls += 1
        return [self.scripted.pop(0)] if self.scripted else [0.0]


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def chunk() -> np.ndarray:
    return np.zeros(1600, dtype=np.float32)


def test_wake_word_only_listens_while_enabled() -> None:
    model = ScriptedModel([0.9])
    hits: list[float] = []
    wake = WakeWord(model, WakeConfig(patience=1), hits.append)  # type: ignore[arg-type]
    wake.feed(chunk())
    assert model.calls == 0
    wake.enable()
    assert model.resets == 1
    wake.feed(chunk())
    assert hits == [0.9]
    wake.feed(chunk())
    assert model.calls == 1, "a hit disables listening until the next enable()"


def test_enabling_again_keeps_the_audio_context() -> None:
    model = ScriptedModel([0.1])
    wake = WakeWord(model, WakeConfig(), lambda _: None)  # type: ignore[arg-type]
    wake.enable()
    wake.enable()
    assert model.resets == 1


def test_wake_word_threshold_and_cooldown() -> None:
    clock = Clock()
    model = ScriptedModel([0.3, 0.8, 0.8, 0.8])
    hits: list[float] = []
    wake = WakeWord(
        model, WakeConfig(threshold=0.5, patience=1, cooldown_seconds=2), hits.append, clock
    )  # type: ignore[arg-type]
    wake.enable()
    wake.feed(chunk())
    wake.feed(chunk())
    assert hits == [0.8]
    wake.enable()
    clock.t = 1.0
    wake.feed(chunk())
    assert hits == [0.8]
    clock.t = 3.0
    wake.feed(chunk())
    assert hits == [0.8, 0.8]


def test_a_short_blip_does_not_wake_but_a_held_score_does() -> None:
    model = ScriptedModel([0.99, 0.1, 0.9, 0.9, 0.2, 0.8, 0.9, 0.95])
    hits: list[float] = []
    wake = WakeWord(model, WakeConfig(threshold=0.7, patience=3), hits.append)  # type: ignore[arg-type]
    wake.enable()
    for _ in range(7):
        wake.feed(chunk())
    assert hits == []
    wake.feed(chunk())
    assert hits == [0.95]


def test_required_models_include_wake_files() -> None:
    names = {m.filename for m in required_models("en_US-lessac-high", "hey_jarvis")}
    assert {m.filename for m in WAKE_FEATURES} <= names
    assert WAKE_WORDS["hey_jarvis"].filename in names
    custom = {m.filename for m in required_models("en_US-lessac-high", "hey_freyja.onnx")}
    assert WAKE_WORDS["hey_jarvis"].filename not in custom


def test_custom_wake_model_must_exist(tmp_path: Path) -> None:
    with pytest.raises(ModelError, match=r"hey_freyja\.onnx"):
        wake_model_path(WakeConfig(model="hey_freyja.onnx"), tmp_path)
    (tmp_path / "hey_freyja.onnx").write_bytes(b"onnx")
    assert wake_model_path(WakeConfig(model="hey_freyja.onnx"), tmp_path).name == "hey_freyja.onnx"


models_present = pytest.mark.skipif(
    not all(is_valid(m, REPO_MODELS) for m in (*WAKE_FEATURES, WAKE_WORDS["hey_jarvis"]))
    or not all(is_valid(f, REPO_MODELS) for v in VOICES.values() for f in (v.model, v.config)),
    reason="run `pgf download-models` first",
)


@models_present
def test_real_model_hears_hey_jarvis_and_ignores_other_speech() -> None:
    synth = Synthesizer(AudioOutConfig(), REPO_MODELS)
    model = WakeWordModel(WakeConfig(), REPO_MODELS)

    def speech(text: str) -> np.ndarray:
        audio = np.concatenate(list(synth.synthesize(text))).astype(np.float32)
        n = int(len(audio) * 16000 / synth.sample_rate)
        resampled = np.interp(np.linspace(0, len(audio) - 1, n), np.arange(len(audio)), audio)
        pad = np.zeros(16000)
        return np.concatenate([pad, resampled, pad]).astype(np.int16)

    def scores(pcm: np.ndarray, chunk_size: int) -> list[float]:
        model.reset()
        return [
            s for i in range(0, len(pcm), chunk_size) for s in model.scores(pcm[i : i + chunk_size])
        ]

    hey_jarvis = speech("Hey Jarvis.")
    in_steps = scores(hey_jarvis, 1600)
    assert max(in_steps) > 0.9
    assert len(in_steps) == len(hey_jarvis) // STEP_SAMPLES
    assert np.allclose(in_steps, scores(hey_jarvis, 777), atol=1e-4)
    assert max(scores(speech("Hello there, how are you today?"), 1600)) < 0.1


def test_a_hit_speech_recognition_rejects_does_not_wake() -> None:
    model = ScriptedModel([0.9, 0.9])
    hits: list[float] = []
    heard: list[int] = []

    def confirm(audio: np.ndarray) -> bool:
        heard.append(len(audio))
        return len(heard) > 1

    config = WakeConfig(patience=1)
    wake = WakeWord(model, config, hits.append, confirm=confirm)  # type: ignore[arg-type]
    wake.enable()
    wake.feed(chunk())
    assert hits == []
    wake.feed(chunk())
    assert hits == [0.9]
    assert heard == [1600, 3200], "the check hears the recent audio, not just the last chunk"
