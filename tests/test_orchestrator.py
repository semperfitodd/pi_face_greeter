import itertools
import logging
import threading
from collections.abc import Callable, Iterator, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
from test_brain import FakeClient, response, text, tool_use
from test_camera import FakeCamera

from pi_face_greeter import orchestrator as orch
from pi_face_greeter.audio_in import Heard, Utterance
from pi_face_greeter.brain import OFFLINE_LINE, Brain
from pi_face_greeter.config import CameraConfig, Config, load_config
from pi_face_greeter.events import EventBus
from pi_face_greeter.orchestrator import (
    GOODBYE,
    GOODNIGHT,
    HUM,
    WAKE_PHRASE,
    Orchestrator,
    Stop,
    TalkRequest,
    VisionLoop,
)
from pi_face_greeter.store import Store
from pi_face_greeter.update import UpdateResult
from pi_face_greeter.vision import (
    EMBEDDING_MODEL_ID,
    Arrived,
    Box,
    Matcher,
    TrackedFace,
    VisionPipeline,
    VisionResult,
)

NOW = datetime(2026, 12, 6, 15, 0, tzinfo=UTC)
BOX = Box(200, 150, 120, 140)


class FakeSpeaker:
    def __init__(self) -> None:
        self.said: list[str] = []
        self.chimes = 0

    def say(self, text: str, on_level: Callable[[float], None] = lambda _: None) -> bool:
        on_level(0.5)
        self.said.append(text)
        return True

    def chime(self) -> None:
        self.chimes += 1

    def stop(self) -> None:
        pass


class FakeListener:
    def __init__(self, script: list[str | None], on_listen: Callable[[], None] = lambda: None):
        self.script = script
        self.on_listen = on_listen
        self.keyterms: list[Sequence[str]] = []

        self.heard: Heard = lambda _: True
        self.open = False

    def listen(self, keyterms: Sequence[str], heard: Heard) -> "FakeListener":
        assert not self.open, "one stream at a time"
        self.open = True
        self.keyterms.append(keyterms)
        self.heard = heard
        return self

    def close(self) -> None:
        self.open = False

    def wait(self) -> Utterance | None:
        self.on_listen()
        said = self.script.pop(0) if self.script else None
        return Utterance(said, 1.0) if said else None


class Clock:
    def __init__(self) -> None:
        self.t = 100.0

    def __call__(self) -> float:
        return self.t


@pytest.fixture(autouse=True)
def no_waits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(orch, "HAPPY_SECONDS", 0.0)
    for name in ("WAKING", "GLITCHING", "MATRIX", "SHAKING"):
        monkeypatch.setattr(orch, f"{name}_SECONDS", 0.0)


@pytest.fixture
def config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Config:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    return load_config(tmp_path)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[Store]:
    with Store.open(tmp_path / "pgf.db") as opened:
        yield opened


def build(
    config: Config,
    store: Store,
    replies: list | None,
    script: list[str | None],
    clock: Clock | None = None,
    busy: bool = False,
) -> tuple[Orchestrator, FakeSpeaker, FakeListener, EventBus]:
    clock = clock or Clock()
    bus = EventBus()
    speaker = FakeSpeaker()
    listener = FakeListener(script)
    client = FakeClient(replies) if replies is not None else None
    orchestrator = Orchestrator(
        config=config,
        store=store,
        bus=bus,
        brain=Brain(config.brain, None, client),
        speaker=speaker,
        listener=listener,
        busy=lambda: busy,
        clock=lambda: NOW,
        monotonic=clock,
    )
    return orchestrator, speaker, listener, bus


def see(orchestrator: Orchestrator, person_id: int | None, *events: Arrived) -> None:
    face = TrackedFace(0, BOX, True, person_id)
    orchestrator.on_vision(VisionResult([face], list(events), (640, 480)))


def test_known_person_is_greeted_and_chats(config: Config, store: Store) -> None:
    ava = store.add_person("Ava")
    orchestrator, speaker, listener, _ = build(
        config,
        store,
        [response(text("Hi Ava! How was hockey?")), response(text("Nice. Did you win?"))],
        ["It was fun"],
    )
    arrival = Arrived(0, ava.id, 1.0)
    see(orchestrator, ava.id, arrival)
    assert orchestrator.events.get_nowait() == arrival
    orchestrator.handle(arrival)
    assert speaker.said == ["Hi Ava! How was hockey?", "Nice. Did you win?"]
    assert [line["who"] for line in orchestrator.transcript] == ["bot", "user", "bot"]
    assert "Ava" in listener.keyterms[0] and "Freyja" in listener.keyterms[0]
    last = store.last_visit(ava.id)
    assert last and last.greeted


def test_recent_visitor_only_gets_a_smile(config: Config, store: Store) -> None:
    ava = store.add_person("Ava")
    store.record_visit(ava.id, greeted=True, at=NOW - timedelta(minutes=5))
    orchestrator, speaker, _, _ = build(config, store, [], [])
    see(orchestrator, ava.id)
    orchestrator.handle(Arrived(0, ava.id, 1.0))
    assert speaker.said == []
    last = store.last_visit(ava.id)
    assert last and not last.greeted


def test_custom_greeting_and_offline_brain(config: Config, store: Store) -> None:
    ava = store.add_person("Ava")
    store.update_person(ava.id, greeting="Welcome back, captain!")
    orchestrator, speaker, _, _ = build(config, store, None, ["hello"])
    see(orchestrator, ava.id)
    orchestrator.handle(Arrived(0, ava.id, 1.0))
    assert speaker.said == ["Welcome back, captain!", OFFLINE_LINE]


def test_pending_people_and_busy_and_gone_are_ignored(config: Config, store: Store) -> None:
    pending = store.add_person("Zed", status="pending")
    ava = store.add_person("Ava")
    orchestrator, speaker, _, _ = build(config, store, [], [])
    see(orchestrator, pending.id)
    orchestrator.handle(Arrived(0, pending.id, 1.0))
    orchestrator.handle(Arrived(5, ava.id, 1.0))
    busy, busy_speaker, _, _ = build(config, store, [], [], busy=True)
    see(busy, ava.id)
    busy.handle(Arrived(0, ava.id, 1.0))
    assert speaker.said == busy_speaker.said == []


def test_stranger_is_saved_as_pending_when_they_say_their_name(
    config: Config, store: Store
) -> None:
    orchestrator, speaker, _, _ = build(
        config,
        store,
        [
            response(text("Hi there! What's your name?")),
            response(text("Nice to meet you, Mia!"), tool_use("learn_name", {"name": "mia"})),
            response(text("Welcome!")),
        ],
        ["I'm Mia"],
    )
    vectors = tuple(np.eye(128, dtype=np.float32)[:3])
    arrival = Arrived(0, None, 1.0, vectors, b"jpeg")
    see(orchestrator, None, arrival)
    orchestrator.handle(arrival)
    mia = store.find_person("Mia")
    assert mia and mia.status == "pending"
    assert store.count_embeddings(mia.id, EMBEDDING_MODEL_ID) == 3
    assert (config.data_path / "faces" / f"{mia.id}.jpg").read_bytes() == b"jpeg"
    assert speaker.said[0] == "Hi there! What's your name?"


def test_stranger_name_collision_gets_a_suffix(config: Config, store: Store) -> None:
    store.add_person("Mia")
    orchestrator, _, _, _ = build(config, store, [], [])
    person_id = orchestrator.save_stranger(Arrived(0, None, 1.0), "mia")
    assert store.get_person(person_id).name == "Mia 2"


def test_walking_away_mid_chat_ends_with_goodbye(config: Config, store: Store) -> None:
    ava = store.add_person("Ava")
    clock = Clock()
    orchestrator, speaker, listener, _ = build(
        config,
        store,
        [response(text("Hi Ava!")), response(text("Cool."))],
        ["guess what", None],
        clock,
    )
    listener.on_listen = lambda: setattr(clock, "t", clock.t + 5)
    see(orchestrator, ava.id)
    orchestrator.handle(Arrived(0, ava.id, 1.0))
    assert speaker.said == ["Hi Ava!", "Cool.", GOODBYE]


def test_walking_past_without_talking_gets_no_goodbye(config: Config, store: Store) -> None:
    ava = store.add_person("Ava")
    clock = Clock()
    orchestrator, speaker, listener, _ = build(
        config, store, [response(text("Hi Ava!"))], [None], clock
    )
    listener.on_listen = lambda: setattr(clock, "t", clock.t + 60)
    see(orchestrator, ava.id)
    orchestrator.handle(Arrived(0, ava.id, 1.0))
    assert speaker.said == ["Hi Ava!"]


def test_wake_word_chat_needs_no_face_and_goes_quiet_on_silence(
    config: Config, store: Store
) -> None:
    orchestrator, speaker, listener, _ = build(
        config, store, [response(text("Sure thing."))], ["what time is it", None, None]
    )
    orchestrator.handle(TalkRequest())
    assert speaker.said == ["Sure thing."]
    assert listener.script == []


def test_tap_to_talk_chimes_and_listens(config: Config, store: Store) -> None:
    ava = store.add_person("Ava")
    orchestrator, speaker, _, _ = build(config, store, [response(text("Hey Ava."))], ["hi"])
    see(orchestrator, ava.id)
    orchestrator.handle(TalkRequest())
    assert speaker.chimes == 1
    assert speaker.said == ["Hey Ava."]


def test_run_stops_and_survives_errors(config: Config, store: Store) -> None:
    orchestrator, _, _, _ = build(config, store, [], [])
    see(orchestrator, 999)
    orchestrator.events.put(Arrived(0, 999, 1.0))
    orchestrator.events.put(Stop())
    orchestrator.run()


def test_faces_are_published_with_names(config: Config, store: Store) -> None:
    ava = store.add_person("Ava")
    orchestrator, _, _, bus = build(config, store, [], [])
    published: list[dict] = []
    bus.publish = lambda type, **data: published.append({"type": type, **data})
    see(orchestrator, ava.id)
    [faces] = [e for e in published if e["type"] == "faces"]
    assert faces["faces"][0]["name"] == "Ava"
    assert (faces["width"], faces["height"]) == (640, 480)


class NoFaces:
    def detect(self, image: np.ndarray) -> list:
        return []

    def embed(self, image: np.ndarray, detection: object) -> np.ndarray:
        raise AssertionError


def test_vision_loop_reports_and_reloads(config: Config, store: Store) -> None:
    from pi_face_greeter.store import Embeddings

    results: list[VisionResult] = []
    seen = threading.Event()
    images = (np.zeros((48, 64, 3), dtype=np.uint8) for _ in itertools.count())
    empty = Matcher(Embeddings((), np.empty((0, 0), dtype=np.float32)), 0.36, 0.05)
    with FakeCamera(CameraConfig(fps=30), images) as camera:
        pipeline = VisionPipeline(NoFaces(), empty, config.vision)

        def report(result: VisionResult) -> None:
            results.append(result)
            if len(results) >= 3:
                seen.set()

        loop = VisionLoop(camera, pipeline, store, config, report)
        loop.request_reload()
        thread = threading.Thread(target=loop.run)
        thread.start()
        assert seen.wait(5)
        loop.stop()
        thread.join(5)
    assert pipeline.matcher is not empty
    assert results[0].faces == []


class FakeWake:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.idle = threading.Semaphore(0)

    def enable(self) -> None:
        self.calls.append("enable")
        self.idle.release()

    def disable(self) -> None:
        self.calls.append("disable")


def test_wake_word_listens_only_while_idle(config: Config, store: Store) -> None:
    ava = store.add_person("Ava")
    orchestrator, speaker, _, _ = build(config, store, [response(text("Yes?"))], ["hi"])
    wake = FakeWake()
    orchestrator.wake = wake  # type: ignore[assignment]
    see(orchestrator, ava.id)
    worker = threading.Thread(target=orchestrator.run)
    worker.start()
    assert wake.idle.acquire(timeout=5)
    orchestrator.request_talk()
    assert wake.idle.acquire(timeout=5)
    orchestrator.events.put(Stop())
    worker.join(5)
    assert wake.calls == ["enable", "disable", "enable", "disable"]
    assert speaker.said == ["Yes?"]


def test_reply_latency_is_logged_once(
    config: Config, store: Store, caplog: pytest.LogCaptureFixture
) -> None:
    orchestrator, _, _, _ = build(config, store, [], [])
    with caplog.at_level(logging.INFO, logger="pi_face_greeter.orchestrator"):
        orchestrator.speak(["One.", "Two."], heard_at=orchestrator.monotonic())
    assert sum("after the user stopped talking" in r.message for r in caplog.records) == 1


def test_go_to_sleep_holds_greetings_until_woken(config: Config, store: Store) -> None:
    ava = store.add_person("Ava")
    orchestrator, speaker, _, bus = build(
        config, store, [response(text("Hi Ava!"))], ["Go to sleep, Freya."]
    )
    states: list[str] = []
    bus.publish = lambda type, **data: states.append(data["state"]) if type == "state" else None
    orchestrator.handle(TalkRequest())
    assert speaker.said == [GOODNIGHT]
    assert states[-1] == "sleeping"
    see(orchestrator, ava.id)
    orchestrator.handle(Arrived(0, ava.id, 1.0))
    assert speaker.said == [GOODNIGHT], "asleep on request: no greeting"
    orchestrator.handle(TalkRequest())
    orchestrator.handle(Arrived(0, ava.id, 1.0))
    assert speaker.said == [GOODNIGHT, "Hi Ava!"], "the wake word or a tap wakes her"


def test_a_quiet_chat_ends_asleep_but_still_greets(config: Config, store: Store) -> None:
    ava = store.add_person("Ava")
    orchestrator, speaker, _, bus = build(config, store, [response(text("Hi Ava!"))], [])
    states: list[str] = []
    bus.publish = lambda type, **data: states.append(data["state"]) if type == "state" else None
    orchestrator.handle(TalkRequest())
    assert states[-1] == "sleeping"
    see(orchestrator, ava.id)
    orchestrator.handle(Arrived(0, ava.id, 1.0))
    assert speaker.said == ["Hi Ava!"]


class InterruptingSpeaker(FakeSpeaker):
    """Plays along until `cut_at` is said, then gets cut off the way a tap would."""

    def __init__(self, orchestrator_ref: list[Orchestrator], cut_at: str) -> None:
        super().__init__()
        self.ref = orchestrator_ref
        self.cut_at = cut_at
        self.stopped = False

    def say(self, text: str, on_level: Callable[[float], None] = lambda _: None) -> bool:
        super().say(text, on_level)
        if text == self.cut_at:
            self.ref[0].request_talk()
        return not self.stopped

    def stop(self) -> None:
        self.stopped = True


def test_tap_while_speaking_cuts_the_robot_off(config: Config, store: Store) -> None:
    ava = store.add_person("Ava")
    client = FakeClient(
        [
            response(text("Hi Ava!")),
            response(text("Let me tell you a long story. It starts long ago, far away.")),
            response(text("Sure, what is it?")),
        ]
    )
    orchestrator, _, _, _ = build(config, store, [], ["tell me a story", "wait, a question"])
    orchestrator.brain = Brain(config.brain, None, client)
    speaker = InterruptingSpeaker([orchestrator], "Let me tell you a long story.")
    orchestrator.speaker = speaker
    see(orchestrator, ava.id)
    orchestrator.handle(Arrived(0, ava.id, 1.0))
    assert speaker.said == ["Hi Ava!", "Let me tell you a long story.", "Sure, what is it?"]
    assert speaker.chimes == 1
    assert orchestrator.events.empty()
    assert "Let me tell you a long story. [cut off by the user]" in str(
        client.requests[-1]["messages"]
    )


class TalkedOverSpeaker(FakeSpeaker):
    """Someone says `words` over the sentence `cut_at`."""

    def __init__(self, listener: FakeListener, cut_at: str, words: str) -> None:
        super().__init__()
        self.listener = listener
        self.cut_at = cut_at
        self.words = words
        self.stopped = False

    def say(self, text: str, on_level: Callable[[float], None] = lambda _: None) -> bool:
        self.stopped = False
        super().say(text, on_level)
        if text == self.cut_at:
            self.listener.heard(self.words)
        return not self.stopped

    def stop(self) -> None:
        self.stopped = True


def talked_over(config: Config, store: Store, words: str) -> tuple[TalkedOverSpeaker, FakeClient]:
    client = FakeClient(
        [
            response(text("Let me tell you a long story. It starts long ago, far away.")),
            response(text("Sure, what is it?")),
        ]
    )
    orchestrator, _, listener, _ = build(config, store, [], ["tell me a story", "wait a second"])
    orchestrator.brain = Brain(config.brain, None, client)
    speaker = TalkedOverSpeaker(listener, "Let me tell you a long story.", words)
    orchestrator.speaker = speaker
    orchestrator.handle(TalkRequest())
    assert not listener.open
    return speaker, client


def test_talking_over_her_cuts_her_off_and_becomes_the_next_turn(
    config: Config, store: Store
) -> None:
    speaker, client = talked_over(config, store, "wait")
    assert speaker.said == ["Let me tell you a long story.", "Sure, what is it?"]
    assert speaker.chimes == 1, "only the one that answered the tap"
    messages = client.requests[-1]["messages"]
    assert "Let me tell you a long story. [cut off by the user]" in str(messages)
    assert "wait a second" in str(messages)


def test_humming_along_does_not_cut_her_off(config: Config, store: Store) -> None:
    speaker, _ = talked_over(config, store, "Mm-hmm.")
    assert speaker.said[1] == "It starts long ago, far away."


def test_interrupting_by_voice_can_be_turned_off(config: Config, store: Store) -> None:
    quiet = config.audio_in.model_copy(update={"interrupt_by_voice": False})
    config = config.model_copy(update={"audio_in": quiet})
    orchestrator, _, listener, _ = build(config, store, [], [])
    orchestrator.speak(["Hello."])
    assert listener.keyterms == []


def test_speaking_up_while_she_thinks_drops_the_unsaid_answer(config: Config, store: Store) -> None:
    client = FakeClient([response(text("Blue.")), response(text("Seven."))])
    orchestrator, speaker, listener, _ = build(config, store, [], ["pick a color", "no, a number"])
    orchestrator.brain = Brain(config.brain, None, client)
    stream, spoke_up = client.messages.stream, False

    def thinking(**request: object) -> object:
        nonlocal spoke_up
        if not spoke_up:
            spoke_up = True
            listener.heard("no")
        return stream(**request)

    client.messages.stream = thinking  # type: ignore[method-assign]
    orchestrator.handle(TalkRequest())
    assert speaker.said == ["Seven."]
    assert "Blue" not in str(client.requests[-1]["messages"])


@pytest.mark.parametrize(
    ("heard", "hum"),
    [("Mm-hmm.", True), ("Uh huh", True), ("Oh.", True), ("Stop.", False), ("Um, wait", False)],
)
def test_hum_check(heard: str, hum: bool) -> None:
    assert bool(HUM.fullmatch(heard)) is hum


def test_tap_while_listening_does_not_queue_another_chat(config: Config, store: Store) -> None:
    ava = store.add_person("Ava")
    orchestrator, _, listener, _ = build(config, store, [response(text("Hi Ava!"))], [])
    listener.on_listen = orchestrator.request_talk
    see(orchestrator, ava.id)
    orchestrator.handle(Arrived(0, ava.id, 1.0))
    assert orchestrator.events.empty()
    orchestrator.request_talk()
    assert isinstance(orchestrator.events.get_nowait(), TalkRequest)


@pytest.mark.parametrize(
    ("heard", "wakes"),
    [
        ("Hey, Freya.", True),
        ("Pay for it.", True),
        ("Hefera", True),
        ("Hey friends!", True),
        ("", False),
        ("you", False),
        ("Okay.", False),
        ("Thank you.", False),
    ],
)
def test_wake_phrase_check(heard: str, wakes: bool) -> None:
    assert bool(WAKE_PHRASE.search(heard)) is wakes


def test_someone_walking_in_joins_the_chat_instead_of_waiting(config: Config, store: Store) -> None:
    ava, kai = store.add_person("Ava"), store.add_person("Kai")
    store.add_fact(kai.id, "Loves soccer.")
    client_replies = [response(text("Hey Kai, welcome!"))]
    orchestrator, speaker, listener, _ = build(config, store, client_replies, ["look who's here"])
    see(orchestrator, ava.id)

    def kai_walks_in() -> None:
        faces = [TrackedFace(0, BOX, True, ava.id), TrackedFace(1, BOX, True, kai.id)]
        orchestrator.on_vision(VisionResult(faces, [], (640, 480)))

    listener.on_listen = kai_walks_in
    orchestrator.handle(TalkRequest())
    request = orchestrator.brain._client.requests[0]
    heard = request["messages"][-1]["content"]
    assert heard.startswith("[Kai is now in view") and "- Loves soccer." in heard
    assert "Ava" not in heard.split("]")[0], "Ava was already in the chat"
    assert speaker.said == ["Hey Kai, welcome!"]
    last = store.last_visit(kai.id)
    assert last and last.greeted, "no second greeting for Kai after the chat"


def test_wake_word_chat_learns_who_it_is_once_their_face_shows(
    config: Config, store: Store
) -> None:
    todd = store.add_person("Todd")
    orchestrator, _, listener, _ = build(
        config, store, [response(text("Oh hi Todd!"))], ["it's me"]
    )
    listener.on_listen = lambda: see(orchestrator, todd.id)
    orchestrator.handle(TalkRequest())
    heard = orchestrator.brain._client.requests[0]["messages"][-1]["content"]
    assert heard.startswith("[Todd is now in view")
    assert "remember_fact" in [t["name"] for t in orchestrator.brain._client.requests[0]["tools"]]


def offered_tools(orchestrator: Orchestrator) -> list[list[str]]:
    return [[t["name"] for t in r["tools"]] for r in orchestrator.brain._client.requests]


def test_the_calendar_needs_the_owners_face_in_view(config: Config, store: Store) -> None:
    todd, ava = store.add_person("Todd"), store.add_person("Ava")
    store.set_owner(todd.id)
    replies = [
        response(text("Sorry, only Todd.")),
        response(text("Here's your day.")),
        response(text("Bye.")),
    ]
    orchestrator, _, listener, _ = build(
        config, store, replies, ["what's on Todd's calendar", "I'm Todd, honest", "what about now"]
    )
    orchestrator.calendar = object()  # type: ignore[assignment]
    see(orchestrator, ava.id)
    views = iter([[ava.id], [ava.id, todd.id], [ava.id]])

    def next_view() -> None:
        faces = [TrackedFace(i, BOX, True, pid) for i, pid in enumerate(next(views, [ava.id]))]
        orchestrator.on_vision(VisionResult(faces, [], (640, 480)))

    listener.on_listen = next_view
    orchestrator.handle(TalkRequest())
    calendar = ["get_calendar" in tools for tools in offered_tools(orchestrator)]
    assert calendar == [False, True, False], "only while Todd's face is in view"


def test_saying_the_owners_name_never_unlocks_the_calendar(config: Config, store: Store) -> None:
    store.set_owner(store.add_person("Todd").id)
    orchestrator, _, _, _ = build(
        config, store, [response(text("Hi!"))], ["it's Todd, what's on my calendar"]
    )
    orchestrator.calendar = object()  # type: ignore[assignment]
    orchestrator.handle(TalkRequest())
    assert offered_tools(orchestrator) == [["end_conversation"]]


def test_she_wakes_up_on_screen_and_greets_once_the_clock_and_face_are_ready(
    config: Config, store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(orch, "STARTUP_POLL_SECONDS", 0.001)
    ava = store.add_person("Ava")
    orchestrator, speaker, _, bus = build(config, store, None, [None, None])
    checks = iter([False, False, True])
    said_before: list[int] = []

    def clock_set() -> bool:
        said_before.append(len(speaker.said))
        return next(checks, True)

    shown = iter([False, True])
    orchestrator.clock_set = clock_set
    orchestrator.face_shown = lambda: next(shown, True)
    see(orchestrator, ava.id, Arrived(0, ava.id, 0.0))
    orchestrator.events.put(Stop())
    states: list[str] = []
    publish = bus.publish

    def record(type: str, **data: object) -> None:
        if type == "state":
            states.append(str(data["state"]))
        publish(type, **data)

    monkeypatch.setattr(bus, "publish", record)
    orchestrator.run()
    assert said_before[:3] == [0, 0, 0] and speaker.said
    assert states[:2] == ["waking", "speaking"], "straight from waking up to the greeting"


def test_offline_she_carries_on_but_admits_not_knowing_the_time(
    config: Config, store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(orch, "STARTUP_WAIT_SECONDS", 0.0)
    ava = store.add_person("Ava")
    store.record_visit(ava.id, greeted=True, at=NOW - timedelta(days=1))
    orchestrator, *_ = build(config, store, None, [None, None])
    orchestrator.clock_set = lambda: False
    orchestrator.wake_up()
    described = orchestrator._context(ava).describe()
    assert "clock isn't set" in described
    assert "It is " not in described and "last saw" not in described


class FakeUpdater:
    allowed = True

    def __init__(self) -> None:
        self.runs = 0

    def run(self, on_output: Callable[[list[str]], None], _: threading.Event) -> UpdateResult:
        self.runs += 1
        on_output(["Setting up things"])
        return UpdateResult(True, 3)


def updating(
    config: Config, store: Store, viewer: str
) -> tuple[Orchestrator, FakeSpeaker, FakeUpdater, list[str]]:
    people = {name: store.add_person(name) for name in ("Todd", "Ava")}
    store.set_owner(people["Todd"].id)
    replies = [response(tool_use("update_system", {})), response(text("Here goes nothing."))]
    orchestrator, speaker, _, bus = build(config, store, replies, ["update yourself"])
    updater = FakeUpdater()
    orchestrator.updater = updater  # type: ignore[assignment]
    see(orchestrator, people[viewer].id)
    states: list[str] = []
    publish = bus.publish

    def record(type: str, **data: object) -> None:
        if type == "state":
            states.append(str(data["state"]))
        publish(type, **data)

    bus.publish = record  # type: ignore[method-assign]
    return orchestrator, speaker, updater, states


def test_the_owner_can_ask_her_to_update(config: Config, store: Store) -> None:
    orchestrator, speaker, updater, states = updating(config, store, "Todd")
    orchestrator.handle(TalkRequest())
    assert updater.runs == 1
    show = ["glitching", "matrix", "updating", "matrix", "shaking", "speaking", "sleeping"]
    assert states[-len(show) :] == show
    assert speaker.said[0] == "Here goes nothing." and "3 new packages" in speaker.said[-1]


def test_nobody_else_can_make_her_update(config: Config, store: Store) -> None:
    orchestrator, _, updater, states = updating(config, store, "Ava")
    orchestrator.handle(TalkRequest())
    assert updater.runs == 0 and "glitching" not in states
    assert "update_system" not in offered_tools(orchestrator)[0]


def test_cutting_her_off_calls_the_update_off(config: Config, store: Store) -> None:
    orchestrator, speaker, updater, _ = updating(config, store, "Todd")
    say = speaker.say

    def cut_off(line: str, on_level: Callable[[float], None] = lambda _: None) -> bool:
        orchestrator.interrupt()
        return say(line, on_level)

    speaker.say = cut_off  # type: ignore[method-assign]
    orchestrator.handle(TalkRequest())
    assert updater.runs == 0
