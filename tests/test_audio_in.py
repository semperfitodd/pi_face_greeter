import io
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from pi_face_greeter import audio_in
from pi_face_greeter.audio_in import (
    CHUNK_SAMPLES,
    SAMPLE_RATE,
    AudioInError,
    ChunkCallback,
    Microphone,
    MoonshineRecognizer,
    Samples,
    level,
    to_float,
)
from pi_face_greeter.config import AudioInConfig, AudioOutConfig
from pi_face_greeter.models import VOICES, is_valid

REPO_MODELS = Path(__file__).resolve().parents[1] / "data" / "models"


def pcm_bytes(values: list[int]) -> bytes:
    return np.array(values, dtype="<i2").tobytes()


def test_to_float_and_level() -> None:
    samples = to_float(pcm_bytes([0, 16384, -32768]))
    np.testing.assert_allclose(samples, [0.0, 0.5, -1.0])
    assert level(np.zeros(10, dtype=np.float32)) == 0.0
    assert level(np.array([], dtype=np.float32)) == 0.0
    assert 0 < level(np.full(10, 0.05, dtype=np.float32)) < level(np.full(10, 0.1, np.float32))
    assert level(np.ones(10, dtype=np.float32)) == 1.0


class FakeProcess:
    def __init__(self, data: bytes) -> None:
        self.stdout = io.BytesIO(data)
        self.killed = False

    def kill(self) -> None:
        self.killed = True

    def wait(self) -> int:
        return 0


@pytest.fixture
def fake_pwcat(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    state: dict[str, Any] = {"data": b""}

    def popen(command: list[str], **_: Any) -> FakeProcess:
        state["command"] = command
        state["process"] = FakeProcess(state["data"])
        return state["process"]

    monkeypatch.setattr(audio_in.shutil, "which", lambda _: "/usr/bin/pw-cat")
    monkeypatch.setattr(audio_in.subprocess, "Popen", popen)
    return state


def chunk_bytes(value: int, chunks: int = 1) -> bytes:
    return pcm_bytes([value] * CHUNK_SAMPLES * chunks)


def run_until_drained(mic: Microphone) -> None:
    deadline = time.monotonic() + 2
    while mic.is_running and time.monotonic() < deadline:
        time.sleep(0.01)


def test_microphone_command_and_chunks(fake_pwcat: dict[str, Any]) -> None:
    fake_pwcat["data"] = chunk_bytes(1000, 3)
    received: list[Samples] = []
    mic = Microphone("usb-mic")
    mic.subscribe(received.append)
    with mic:
        run_until_drained(mic)
    assert fake_pwcat["command"][:2] == ["pw-cat", "--record"]
    assert f"--rate={SAMPLE_RATE}" in fake_pwcat["command"]
    assert "--target=usb-mic" in fake_pwcat["command"]
    assert [len(c) for c in received] == [CHUNK_SAMPLES] * 3
    assert mic.level > 0
    assert mic.last_chunk_at > 0
    assert fake_pwcat["process"].killed


def test_default_target_omitted(fake_pwcat: dict[str, Any]) -> None:
    assert not any(a.startswith("--target") for a in Microphone(None).command())


def test_muted_chunks_are_dropped(fake_pwcat: dict[str, Any]) -> None:
    fake_pwcat["data"] = chunk_bytes(1000, 2)
    received: list[Samples] = []
    mic = Microphone(None)
    mic.subscribe(received.append)
    mic.mute()
    with mic:
        run_until_drained(mic)
    assert received == []
    assert mic.level == 0.0


def test_wake_word_can_hear_while_muted(fake_pwcat: dict[str, Any]) -> None:
    fake_pwcat["data"] = chunk_bytes(1000, 2)
    always: list[Samples] = []
    mic = Microphone(None)
    mic.subscribe(always.append, while_muted=True)
    mic.mute()
    with mic:
        run_until_drained(mic)
    assert len(always) == 2
    assert mic.level == 0.0


def test_unsubscribe_and_failing_subscriber(fake_pwcat: dict[str, Any]) -> None:
    fake_pwcat["data"] = chunk_bytes(500, 2)
    good: list[Samples] = []
    removed: list[Samples] = []

    def broken(_: Samples) -> None:
        raise RuntimeError("boom")

    mic = Microphone(None)
    mic.subscribe(broken)
    mic.subscribe(good.append)
    unsubscribe = mic.subscribe(removed.append)
    unsubscribe()
    unsubscribe()
    with mic:
        run_until_drained(mic)
    assert len(good) == 2
    assert removed == []


def test_missing_pwcat(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(audio_in.shutil, "which", lambda _: None)
    with pytest.raises(AudioInError, match="pw-cat"):
        Microphone(None).start()


def test_recognizer_requires_downloaded_model(tmp_path: Path) -> None:
    with pytest.raises(AudioInError, match="pgf download-models"):
        MoonshineRecognizer(AudioInConfig(), tmp_path)


class ReplayMicrophone:
    """Feeds a clip to subscribers in real time, then silence."""

    def __init__(self, clip: Samples, delay: float = 0.3) -> None:
        self.clip = clip
        self.delay = delay
        self.callbacks: list[ChunkCallback] = []

    def subscribe(self, callback: ChunkCallback) -> Any:
        self.callbacks.append(callback)
        threading.Thread(target=self._play, daemon=True).start()
        return lambda: self.callbacks.remove(callback)

    def _play(self) -> None:
        silence = np.zeros(int(self.delay * SAMPLE_RATE), dtype=np.float32)
        audio = np.concatenate([silence, self.clip, np.zeros(SAMPLE_RATE * 3, np.float32)])
        for start in range(0, len(audio), CHUNK_SAMPLES):
            if not self.callbacks:
                return
            for callback in list(self.callbacks):
                callback(audio[start : start + CHUNK_SAMPLES])
            time.sleep(CHUNK_SAMPLES / SAMPLE_RATE / 4)


class RecordingHooks:
    def __init__(self) -> None:
        self.started = 0
        self.partials: list[str] = []

    def on_speech_start(self) -> None:
        self.started += 1

    def on_partial(self, text: str) -> None:
        self.partials.append(text)


def speech_clip(text: str) -> Samples:
    from pi_face_greeter.audio_out import Synthesizer

    synth = Synthesizer(AudioOutConfig(), REPO_MODELS)
    pcm = np.concatenate(list(synth.synthesize(text))).astype(np.float32) / 32768
    n = int(len(pcm) * SAMPLE_RATE / synth.sample_rate)
    return np.interp(np.linspace(0, len(pcm) - 1, n), np.arange(len(pcm)), pcm).astype(np.float32)


speech_models_present = pytest.mark.skipif(
    not (REPO_MODELS / audio_in.MOONSHINE_DIR).exists()
    or not all(is_valid(f, REPO_MODELS) for v in VOICES.values() for f in (v.model, v.config)),
    reason="run `pgf download-models` first",
)


@speech_models_present
def test_real_moonshine_transcribes_speech() -> None:
    recognizer = MoonshineRecognizer(AudioInConfig(), REPO_MODELS)
    hooks = RecordingHooks()
    mic = ReplayMicrophone(speech_clip("What's on my calendar for tomorrow afternoon?"))
    utterance = recognizer.listen(mic, AudioInConfig(), hooks, ["Freyja"])  # type: ignore[arg-type]
    assert utterance is not None
    assert "calendar" in utterance.text.lower()
    assert "tomorrow" in utterance.text.lower()
    assert hooks.started == 1
    assert mic.callbacks == []


@speech_models_present
def test_real_moonshine_times_out_on_silence() -> None:
    recognizer = MoonshineRecognizer(AudioInConfig(), REPO_MODELS)
    mic = ReplayMicrophone(np.zeros(SAMPLE_RATE, dtype=np.float32))
    config = AudioInConfig(start_timeout_seconds=1.0)
    assert recognizer.listen(mic, config, RecordingHooks(), ()) is None  # type: ignore[arg-type]
