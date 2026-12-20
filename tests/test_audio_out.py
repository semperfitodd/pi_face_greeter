import io
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from pi_face_greeter import audio_out
from pi_face_greeter.audio_out import (
    CHIME_RATE,
    AfplayPlayer,
    AudioOutError,
    LevelCallback,
    Pcm,
    PipeWirePlayer,
    Player,
    Speaker,
    Synthesizer,
    chime,
    chunks,
    default_player,
    level,
    play_paced,
)
from pi_face_greeter.config import AudioOutConfig
from pi_face_greeter.models import VOICES, is_valid

REPO_MODELS = Path(__file__).resolve().parents[1] / "data" / "models"


def tone(seconds: float = 0.1, rate: int = 1000, amplitude: float = 0.5) -> Pcm:
    t = np.arange(int(seconds * rate)) / rate
    return (amplitude * 32767 * np.sin(2 * np.pi * 50 * t)).astype(np.int16)


def test_level_scales_and_clips() -> None:
    assert level(np.zeros(100, dtype=np.int16)) == 0.0
    assert level(np.array([], dtype=np.int16)) == 0.0
    quiet = level(tone(amplitude=0.05))
    loud = level(tone(amplitude=0.9))
    assert 0 < quiet < loud == 1.0


def test_chunks_cover_everything() -> None:
    pcm = tone(seconds=0.105, rate=1000)
    parts = list(chunks(pcm, 1000))
    assert [len(p) for p in parts] == [20, 20, 20, 20, 20, 5]
    np.testing.assert_array_equal(np.concatenate(parts), pcm)


def test_chime_is_short_and_not_clipped() -> None:
    sound = chime()
    assert sound.dtype == np.int16
    assert 0.15 < len(sound) / CHIME_RATE < 0.25
    assert np.abs(sound).max() < 32767 * 0.3


class FakeProcess:
    def __init__(self, returncode: int = 0, stderr: bytes = b"") -> None:
        self.stdin = io.BytesIO()
        self.stdin.close = lambda: None  # type: ignore[method-assign]
        self.stderr = io.BytesIO(stderr)
        self.returncode = returncode
        self.killed = False

    def wait(self) -> int:
        return self.returncode

    def kill(self) -> None:
        self.killed = True


@pytest.fixture
def popen(monkeypatch: pytest.MonkeyPatch) -> list[tuple[list[str], FakeProcess]]:
    calls: list[tuple[list[str], FakeProcess]] = []

    def fake(command: list[str], **_: Any) -> FakeProcess:
        process = FakeProcess()
        calls.append((command, process))
        return process

    monkeypatch.setattr(audio_out.subprocess, "Popen", fake)
    return calls


def test_pipewire_streams_pcm_and_levels(popen: list[tuple[list[str], FakeProcess]]) -> None:
    levels: list[float] = []
    pcm = tone()
    assert PipeWirePlayer(None).play(pcm, 1000, levels.append, threading.Event())
    command, process = popen[0]
    assert command[:2] == ["pw-cat", "--playback"]
    assert "--rate=1000" in command
    assert command[-1] == "-"
    assert not any(arg.startswith("--target") for arg in command)
    assert process.stdin.getvalue() == pcm.astype("<i2").tobytes()
    assert levels[0] > 0 and levels[-1] == 0.0
    assert not process.killed


def test_pipewire_target(popen: list[tuple[list[str], FakeProcess]]) -> None:
    PipeWirePlayer("alsa_output.usb").play(tone(), 1000, lambda _: None, threading.Event())
    assert "--target=alsa_output.usb" in popen[0][0]


def test_pipewire_stop_kills(popen: list[tuple[list[str], FakeProcess]]) -> None:
    stop = threading.Event()
    stop.set()
    assert not PipeWirePlayer(None).play(tone(), 1000, lambda _: None, stop)
    assert popen[0][1].killed


def test_pipewire_error_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        audio_out.subprocess, "Popen", lambda *_, **__: FakeProcess(1, b"no such device")
    )
    with pytest.raises(AudioOutError, match="no such device"):
        PipeWirePlayer("nope").play(tone(), 1000, lambda _: None, threading.Event())


def test_default_player_choice(monkeypatch: pytest.MonkeyPatch) -> None:
    available: set[str] = {"pw-cat"}
    monkeypatch.setattr(audio_out.shutil, "which", lambda name: name if name in available else None)
    player = default_player(AudioOutConfig(device="speaker"))
    assert isinstance(player, PipeWirePlayer) and player.target == "speaker"
    available.clear()
    available.add("afplay")
    assert isinstance(default_player(AudioOutConfig()), AfplayPlayer)
    available.clear()
    with pytest.raises(AudioOutError):
        default_player(AudioOutConfig())


class FakeSynth:
    sample_rate = 1000

    def __init__(self) -> None:
        self.texts: list[str] = []

    def synthesize(self, text: str) -> Iterator[Pcm]:
        self.texts.append(text)
        yield tone()
        yield tone()


class RecordingPlayer(Player):
    def __init__(self, gate: threading.Event | None = None) -> None:
        self.played: list[int] = []
        self.gate = gate
        self.entered = threading.Event()

    def play(self, pcm: Pcm, rate: int, on_level: LevelCallback, stop: threading.Event) -> bool:
        self.entered.set()
        if self.gate is not None:
            self.gate.wait(2)
        if stop.is_set():
            return False
        on_level(0.5)
        self.played.append(len(pcm))
        return True


def test_speaker_plays_each_sentence() -> None:
    synth, player = FakeSynth(), RecordingPlayer()
    levels: list[float] = []
    speaker = Speaker(synth, player)  # type: ignore[arg-type]
    assert speaker.say("  Hello   there. ", levels.append)
    assert synth.texts == ["Hello there."]
    assert player.played == [100, 100]
    assert levels == [0.5, 0.5]


def test_speaker_ignores_blank_text() -> None:
    synth = FakeSynth()
    assert Speaker(synth, RecordingPlayer()).say("   ")  # type: ignore[arg-type]
    assert synth.texts == []


def test_speaker_stop_interrupts() -> None:
    gate = threading.Event()
    player = RecordingPlayer(gate)
    speaker = Speaker(FakeSynth(), player)  # type: ignore[arg-type]
    result: list[bool] = []
    worker = threading.Thread(target=lambda: result.append(speaker.say("Hi")))
    worker.start()
    assert player.entered.wait(2)
    speaker.stop()
    gate.set()
    worker.join(2)
    assert result == [False]
    assert player.played == []
    assert speaker.say("Again")


def test_speaker_chime() -> None:
    player = RecordingPlayer()
    Speaker(FakeSynth(), player).chime()  # type: ignore[arg-type]
    assert player.played == [len(chime())]


voice_present = pytest.mark.skipif(
    not all(is_valid(f, REPO_MODELS) for v in VOICES.values() for f in (v.model, v.config)),
    reason="run `pgf download-models` first",
)


@voice_present
def test_real_piper_synthesizes_sentences() -> None:
    synth = Synthesizer(AudioOutConfig(), REPO_MODELS)
    parts = list(synth.synthesize("Hello Todd. Nice to see you."))
    assert synth.sample_rate == 22050
    assert len(parts) == 2
    assert all(p.dtype == np.int16 and len(p) > 0.3 * synth.sample_rate for p in parts)


def test_respeller_fixes_whole_words_only() -> None:
    respell = audio_out.respeller({"Freyja": "Frayya"})
    assert respell("Hi, I'm Freyja! freyja's here.") == "Hi, I'm Frayya! Frayya's here."
    assert respell("Freyjas") == "Freyjas"
    assert audio_out.respeller({})("Freyja") == "Freyja"


def test_mouth_moves_when_the_sound_is_heard_not_when_it_is_handed_over() -> None:
    clock = [0.0]
    pcm = np.concatenate([np.zeros(20, np.int16), tone(0.02), np.zeros(60, np.int16)])
    written: list[float] = []
    heard: list[tuple[float, float]] = []

    def sleep(seconds: float) -> None:
        clock[0] += seconds

    done = play_paced(
        pcm,
        1000,
        lambda value: heard.append((round(clock[0], 3), value)),
        threading.Event(),
        lambda _: written.append(round(clock[0], 3)),
        ahead=0.04,
        delay=0.1,
        monotonic=lambda: clock[0],
        sleep=sleep,
    )
    assert done
    assert len(written) == 5 and written[0] == 0.0
    assert written[-1] >= 0.04, "fed a little ahead, not all at once"
    assert len(heard) == 5 and 0.1 <= heard[0][0] < 0.12, "nothing shows before the sound starts"
    [loud] = [t for t, value in heard if value > 0]
    assert 0.12 <= loud < 0.14, "the loud chunk shows when it plays"
