import io
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from moonshine_voice.transcriber import LineCompleted, LineStarted

from pi_face_greeter import audio_in
from pi_face_greeter.audio_in import (
    CHUNK_SAMPLES,
    SAMPLE_RATE,
    AudioInError,
    ChunkCallback,
    Hearing,
    Microphone,
    MoonshineRecognizer,
    Samples,
    default_microphone,
    to_float,
)
from pi_face_greeter.config import AudioInConfig, AudioOutConfig
from pi_face_greeter.models import VOICES, is_valid

REPO_MODELS = Path(__file__).resolve().parents[1] / "data" / "models"


def pcm_bytes(values: list[int]) -> bytes:
    return np.array(values, dtype="<i2").tobytes()


def test_to_float() -> None:
    samples = to_float(pcm_bytes([0, 16384, -32768]))
    np.testing.assert_allclose(samples, [0.0, 0.5, -1.0])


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


def run_until_drained(state: dict[str, Any]) -> None:
    deadline = time.monotonic() + 2
    while not ("process" in state and state["process"].killed) and time.monotonic() < deadline:
        time.sleep(0.01)


def test_microphone_command_and_chunks(fake_pwcat: dict[str, Any]) -> None:
    fake_pwcat["data"] = chunk_bytes(1000, 3)
    received: list[Samples] = []
    mic = Microphone("usb-mic")
    mic.subscribe(received.append)
    assert not mic.connected
    with mic:
        run_until_drained(fake_pwcat)
    assert fake_pwcat["command"][:2] == ["pw-cat", "--record"]
    assert f"--rate={SAMPLE_RATE}" in fake_pwcat["command"]
    assert "--target=usb-mic" in fake_pwcat["command"]
    assert any("node.dont-fallback=true" in part for part in fake_pwcat["command"])
    assert [len(c) for c in received] == [CHUNK_SAMPLES] * 3
    assert mic.connected


def inspected(media_class: str, name: str) -> Any:
    text = f'id 35\n  * media.class = "{media_class}"\n  * node.name = "{name}"\n'
    return lambda *_, **__: SimpleNamespace(stdout=text)


def test_default_microphone(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(audio_in.subprocess, "run", inspected("Audio/Source", "alsa_input.emeet"))
    assert default_microphone() == "alsa_input.emeet"


def test_she_never_records_her_own_output(
    fake_pwcat: dict[str, Any], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(audio_in.subprocess, "run", inspected("Audio/Sink", "auto_null"))
    monkeypatch.setattr(audio_in, "RECONNECT_SECONDS", 0.01)
    with Microphone(None) as mic:
        time.sleep(0.1)
        assert mic.is_running and not mic.connected
    assert "command" not in fake_pwcat
    assert sum("No microphone" in r.message for r in caplog.records) == 1


def test_microphone_reconnects(fake_pwcat: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    fake_pwcat["data"] = chunk_bytes(1000)
    monkeypatch.setattr(audio_in, "RECONNECT_SECONDS", 0.01)
    received: list[Samples] = []
    again = threading.Event()

    def count(chunk: Samples) -> None:
        received.append(chunk)
        if len(received) == 2:
            again.set()

    mic = Microphone("usb-mic")
    mic.subscribe(count)
    with mic:
        assert again.wait(2)


def test_unsubscribe_and_failing_subscriber(fake_pwcat: dict[str, Any]) -> None:
    fake_pwcat["data"] = chunk_bytes(500, 2)
    good: list[Samples] = []
    removed: list[Samples] = []

    def broken(_: Samples) -> None:
        raise RuntimeError("boom")

    mic = Microphone("usb-mic")
    mic.subscribe(broken)
    mic.subscribe(good.append)
    unsubscribe = mic.subscribe(removed.append)
    unsubscribe()
    unsubscribe()
    with mic:
        run_until_drained(fake_pwcat)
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
    partials: list[str] = []
    mic = ReplayMicrophone(speech_clip("What's on my calendar for tomorrow afternoon?"))

    def heard(text: str) -> bool:
        partials.append(text)
        return True

    utterance = recognizer.listen(mic, AudioInConfig(), heard, ["Freyja"]).wait()  # type: ignore[arg-type]
    assert utterance is not None
    assert "calendar" in utterance.text.lower()
    assert "tomorrow" in utterance.text.lower()
    assert partials[-1] == utterance.text
    assert mic.callbacks == []


@speech_models_present
def test_real_moonshine_times_out_on_silence() -> None:
    recognizer = MoonshineRecognizer(AudioInConfig(), REPO_MODELS)
    mic = ReplayMicrophone(np.zeros(SAMPLE_RATE, dtype=np.float32))
    config = AudioInConfig(start_timeout_seconds=1.0)
    assert recognizer.listen(mic, config).wait() is None  # type: ignore[arg-type]


class FakeStream:
    def __init__(self) -> None:
        self.stops = 0

    def add_listener(self, listener: Any) -> None:
        self.emit = listener

    def start(self) -> None:
        pass

    def stop(self) -> None:
        self.stops += 1

    def close(self) -> None:
        pass


def line(words: str) -> Any:
    return SimpleNamespace(text=words, duration=1.0)


def hearing(heard: Any = lambda _: True, **config: float) -> tuple[Hearing, FakeStream]:
    stream = FakeStream()
    settings = AudioInConfig(**{"start_timeout_seconds": 0.05, **config})  # type: ignore[arg-type]
    return Hearing(stream, Microphone(None), settings, heard), stream


def test_hearing_keeps_what_was_said_before_waiting() -> None:
    ear, stream = hearing()
    stream.emit(LineStarted(line(""), 1))
    stream.emit(LineCompleted(line("Stop."), 1))
    stream.emit(LineCompleted(line("Later words."), 1))
    utterance = ear.wait()
    assert utterance is not None and utterance.text == "Stop."
    ear.close()
    assert stream.stops == 1


def test_hearing_ignores_noise_and_what_does_not_count() -> None:
    ear, stream = hearing(lambda text: text != "Mm.")
    for words in ("", "Mm."):
        stream.emit(LineStarted(line(words), 1))
        stream.emit(LineCompleted(line(words), 1))
    assert ear.wait() is None


def test_hearing_waits_for_a_line_already_under_way() -> None:
    ear, stream = hearing(max_utterance_seconds=5)
    stream.emit(LineStarted(line(""), 1))
    threading.Timer(0.2, lambda: stream.emit(LineCompleted(line("Hi there."), 1))).start()
    utterance = ear.wait()
    assert utterance is not None and utterance.text == "Hi there."
