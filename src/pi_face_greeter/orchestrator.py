"""Wires vision → greeting → listen → brain → speak, and keeps the face page in sync."""

import asyncio
import logging
import queue
import re
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol

from pi_face_greeter.audio_in import (
    Heard,
    Microphone,
    MoonshineRecognizer,
    Samples,
    Utterance,
)
from pi_face_greeter.audio_out import build_speaker
from pi_face_greeter.brain import Brain, Context, build_brain, build_context, camera_note
from pi_face_greeter.camera import Camera, CameraError, open_camera
from pi_face_greeter.config import AudioInConfig, Config
from pi_face_greeter.enrollment import Enroller, photo_path
from pi_face_greeter.events import EventBus
from pi_face_greeter.fetch import HttpError
from pi_face_greeter.gcal import Calendar, CalendarError, build_calendar
from pi_face_greeter.models import ModelError, models_dir
from pi_face_greeter.store import DB_FILENAME, DuplicateNameError, Person, Store, UnknownPersonError
from pi_face_greeter.system import clock_is_set
from pi_face_greeter.tools import (
    Toolbox,
    conversation_tools,
    join,
    owner_tools,
    public_tools,
    update_tool,
)
from pi_face_greeter.update import Updater
from pi_face_greeter.vision import (
    EMBEDDING_MODEL_ID,
    Arrived,
    Left,
    OpenCVFaceModel,
    VisionPipeline,
    VisionResult,
    build_matcher,
)
from pi_face_greeter.volume import build_volume
from pi_face_greeter.wake import WakeWord, WakeWordModel
from pi_face_greeter.weather import Weather, build_weather
from pi_face_greeter.web import Services, create_app, serve

logger = logging.getLogger(__name__)

MAX_SILENCES = 2
HAPPY_SECONDS = 3.0
TRANSCRIPT_LINES = 6
GOODBYE = "Bye for now!"
GOODNIGHT = "Goodnight!"
WAKE_PHRASE = re.compile(r"\b(he\w*|hay|hi|pay)\b|\bf\w", re.IGNORECASE)
"""How speech recognition writes "Hey Freyja": "Hey, friends", "Pay for it", "Hefera"..."""
SLEEP_REQUEST = re.compile(r"\bgo(ing)? (back )?to sleep\b", re.IGNORECASE)
HUM = re.compile(r"(\b(m+|m*h+m+|u+h+|u+m+|hu+h|a+h|o+h)\b\W*)+", re.IGNORECASE)
"""Sounds people make while they follow along ("mm-hmm"), which shouldn't cut the robot off."""
SHUTDOWN_SECONDS = 3.0
STARTUP_WAIT_SECONDS = 60.0
STARTUP_POLL_SECONDS = 0.5
WAKING_SECONDS = 7.6
"""One pass of the face page's wake-up animation (WAKING in face.js)."""
GLITCHING_SECONDS = 5.0
MATRIX_SECONDS = 5.0
SHAKING_SECONDS = 3.2


def greeting_notes(
    config: Config,
    person: Person,
    last_greeted: datetime | None,
    now: datetime,
    calendar: Calendar | None,
) -> tuple[str, ...]:
    """The owner's first greeting of the day may mention their next meeting."""
    first_today = last_greeted is None or last_greeted.astimezone().date() < now.astimezone().date()
    if not (calendar and first_today and person.owner):
        return ()
    try:
        event = calendar.next_event(now)
    except (CalendarError, HttpError) as exc:
        logger.warning("Calendar unavailable for the greeting: %s", exc)
        return ()
    if event is None:
        return ()
    return (f"Their next meeting today is {event.spoken()}. Mention it briefly in the greeting.",)


class Speaker(Protocol):
    def say(self, text: str, on_level: Callable[[float], None] = ...) -> bool: ...

    def chime(self) -> None: ...

    def stop(self) -> None: ...


class Hearing(Protocol):
    def wait(self) -> Utterance | None: ...

    def close(self) -> None: ...


class Listener(Protocol):
    def listen(self, keyterms: Sequence[str], heard: Heard) -> Hearing: ...


@dataclass(frozen=True)
class TalkRequest:
    pass


@dataclass(frozen=True)
class Stop:
    pass


WorkerEvent = Arrived | TalkRequest | Stop


class Orchestrator:
    """Vision callbacks arrive on the camera thread; conversations run on `run()`'s thread."""

    def __init__(
        self,
        *,
        config: Config,
        store: Store,
        bus: EventBus,
        brain: Brain,
        speaker: Speaker,
        listener: Listener,
        busy: Callable[[], bool] = lambda: False,
        weather: Weather | None = None,
        calendar: Calendar | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        monotonic: Callable[[], float] = time.monotonic,
        updater: Updater | None = None,
        clock_set: Callable[[], bool] = lambda: True,
        face_shown: Callable[[], bool] = lambda: True,
    ) -> None:
        self.config = config
        self.store = store
        self.bus = bus
        self.brain = brain
        self.speaker = speaker
        self.listener = listener
        self.busy = busy
        self.weather = weather
        self.calendar = calendar
        self.wake: WakeWord | None = None
        self.clock = clock
        self.monotonic = monotonic
        self.updater = updater
        self.clock_set = clock_set
        self.face_shown = face_shown
        self.events: queue.Queue[WorkerEvent] = queue.Queue()
        self.transcript: deque[dict[str, str]] = deque(maxlen=TRANSCRIPT_LINES)
        self._lock = threading.Lock()
        self._visible: dict[int, int | None] = {}
        self._decided: set[int] = set()
        self._largest: int | None = None
        self._strangers: dict[int, Arrived] = {}
        self._last_face_at = -1e9
        self._names: dict[int, str] = {}
        self._conversing = threading.Event()
        self._speaking = threading.Event()
        self._interrupted = threading.Event()
        self._talked_over = threading.Event()
        self._hearing: Hearing | None = None
        self._told_to_sleep = threading.Event()
        self._stopping = threading.Event()
        self._update_asked = threading.Event()
        self.refresh_people()

    def refresh_people(self) -> None:
        self._names = {p.id: p.name for p in self.store.list_people()}

    def set_state(self, state: str, detail: str = "") -> None:
        self.bus.publish("state", state=state, detail=detail)

    def on_vision(self, result: VisionResult) -> None:
        width, height = result.frame_size
        faces = sorted(result.faces, key=lambda f: f.box.area, reverse=True)
        with self._lock:
            self._visible = {f.track_id: f.person_id for f in faces}
            self._decided = {f.track_id for f in faces if f.decided}
            self._largest = faces[0].track_id if faces else None
            if faces:
                self._last_face_at = self.monotonic()
            for event in result.events:
                if isinstance(event, Arrived) and event.person_id is None:
                    self._strangers[event.track_id] = event
                elif isinstance(event, Left):
                    self._strangers.pop(event.track_id, None)
        self.bus.publish(
            "faces",
            width=width,
            height=height,
            faces=[
                {
                    "x": f.box.x,
                    "y": f.box.y,
                    "w": f.box.w,
                    "h": f.box.h,
                    "name": self._names.get(f.person_id) if f.person_id else None,
                }
                for f in faces
            ],
        )
        for event in result.events:
            if isinstance(event, Arrived):
                self.events.put(event)

    def request_talk(self) -> None:
        """A tap or the wake word: start talking when idle. A tap also cuts the robot off."""
        if self._speaking.is_set():
            self.interrupt()
        elif not self._conversing.is_set():
            self.events.put(TalkRequest())

    def interrupt(self) -> None:
        self._interrupted.set()
        self.speaker.stop()

    def stop(self) -> None:
        self._stopping.set()
        self.events.put(Stop())
        self.speaker.stop()

    def _heard(self, text: str) -> bool:
        """Words from the listener; over the robot's own talking, they cut it off."""
        if self._speaking.is_set():
            if HUM.fullmatch(text):
                return False
            if not self._interrupted.is_set():
                self._talked_over.set()
                self.interrupt()
        return True

    def _start_hearing(self) -> Hearing:
        if self._hearing is None:
            keyterms = [self.config.brain.assistant_name, *self._names.values()]
            self._hearing = self.listener.listen(keyterms, self._heard)
        return self._hearing

    def _stop_hearing(self) -> None:
        if self._hearing is not None:
            self._hearing.close()
            self._hearing = None

    def _hear(self) -> Utterance | None:
        """The next thing said, including anything already said over the robot."""
        try:
            return self._start_hearing().wait()
        finally:
            self._stop_hearing()

    def someone_present(self) -> bool:
        grace = self.config.greeter.presence_grace_seconds
        return self.monotonic() - self._last_face_at <= grace

    def _focus(self) -> tuple[int | None, int | None]:
        """(track id, person id) of the largest decided face in view."""
        with self._lock:
            track = self._largest if self._largest in self._decided else None
            return track, self._visible.get(track) if track is not None else None

    def rest(self) -> None:
        self.set_state("sleeping")

    def wake_up(self) -> None:
        """Wakes up on screen after power-up while the clock and the face page get ready.

        Anyone who arrives meanwhile is greeted afterwards. Offline, she stops waiting for the
        clock and carries on without knowing the time.
        """
        self.set_state("waking", "Waking up…")
        deadline = self.monotonic() + STARTUP_WAIT_SECONDS
        while not (self.clock_set() and self.face_shown()):
            if self.monotonic() >= deadline:
                logger.warning(
                    "Still not ready: clock set %s, face shown %s",
                    self.clock_set(),
                    self.face_shown(),
                )
                break
            if self._stopping.wait(STARTUP_POLL_SECONDS):
                return
        self._stopping.wait(WAKING_SECONDS)

    def run(self) -> None:
        self.wake_up()
        logger.info("Awake")
        while True:
            if self.events.empty():
                self.rest()
                if self.wake:
                    self.wake.enable()
            event = self.events.get()
            if self.wake:
                self.wake.disable()
            if isinstance(event, Stop):
                return
            try:
                self.handle(event)
            except Exception:
                logger.exception("Error while handling %s", event)
                self.rest()

    def handle(self, event: WorkerEvent) -> None:
        if isinstance(event, TalkRequest):
            self._told_to_sleep.clear()
            track, person_id = self._focus()
            person = self.store.get_person(person_id) if person_id else None
            stranger = self._strangers.get(track) if track is not None else None
            self.speaker.chime()
            self.converse(person, stranger, greeting=None, called=True)
        elif isinstance(event, Arrived):
            self.arrive(event)

    def arrive(self, event: Arrived) -> None:
        with self._lock:
            still_here = event.track_id in self._visible
        if not still_here or self.busy() or self._told_to_sleep.is_set():
            return
        if event.person_id is None:
            self.converse(None, event, greeting=self.brain.greeting(self._context(None)))
            return
        person = self.store.get_person(event.person_id)
        if person.status != "active":
            return
        now = self.clock()
        last = self.store.last_visit(person.id, greeted_only=True)
        cooldown = timedelta(
            seconds=person.cooldown_seconds or self.config.greeter.cooldown_seconds
        )
        if last and now - last.seen_at < cooldown:
            self.store.record_visit(person.id, greeted=False, at=now)
            self.set_state("happy", person.name)
            time.sleep(HAPPY_SECONDS)
            self.rest()
            return
        notes = greeting_notes(
            self.config, person, last.seen_at if last else None, now, self.calendar
        )
        greeting = person.greeting or self.brain.greeting(self._context(person, notes=notes))
        self.store.record_visit(person.id, greeted=True, at=now)
        self.converse(person, None, greeting)

    def save_stranger(self, arrival: Arrived, name: str) -> int:
        base = " ".join(name.split()).title()
        candidate, n = base, 1
        while True:
            try:
                person = self.store.add_person(candidate, status="pending")
                break
            except DuplicateNameError:
                n += 1
                candidate = f"{base} {n}"
        for vector in arrival.vectors:
            self.store.add_embedding(person.id, EMBEDDING_MODEL_ID, vector)
        if arrival.photo:
            path = photo_path(self.config.data_path, person.id)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(arrival.photo)
        logger.info("Saved stranger as pending %s", person.name)
        return person.id

    def converse(
        self,
        person: Person | None,
        stranger: Arrived | None,
        greeting: str | None,
        called: bool = False,
    ) -> None:
        """Talks until the person goes quiet or leaves.

        A conversation they `called` (wake word or tap) doesn't need their face in view.
        """
        self._conversing.set()
        try:
            self._converse(person, stranger, greeting, called)
        finally:
            self._stop_hearing()
            self._conversing.clear()
            self.rest()

    def _converse(
        self, person: Person | None, stranger: Arrived | None, greeting: str | None, called: bool
    ) -> None:
        self.transcript.clear()
        context = self._context(person, greeting)
        learn = (lambda name: self.save_stranger(stranger, name)) if stranger else None
        toolbox = conversation_tools(self.store, person, learn, public_tools(self.weather))
        conversation = self.brain.converse(context, toolbox)
        if greeting:
            self.speak([greeting])
        silences = 0
        spoke = False
        while not conversation.ended and (called or self.someone_present()):
            self.set_state("listening")
            utterance = self._hear()
            if utterance is None:
                silences += 1
                if silences >= MAX_SILENCES:
                    break
                continue
            silences = 0
            spoke = True
            self.add_line("user", utterance.text)
            if SLEEP_REQUEST.search(utterance.text):
                self.speak([GOODNIGHT], interruptible=False)
                self._told_to_sleep.set()
                logger.info("Told to sleep; greetings are off until the wake word or a tap")
                return
            self.set_state("thinking")
            in_view = self._in_view()
            self._unlock_for_owner(toolbox, in_view)
            reply = conversation.reply(
                utterance.text, self._newcomers(toolbox, in_view), self._interrupted.is_set
            )
            try:
                self.speak(reply, heard_at=self.monotonic())
            finally:
                reply.close()
        if spoke and not called and not self.someone_present() and not conversation.ended:
            self.speak([GOODBYE], interruptible=False)
        if self._update_asked.is_set():
            self._update_asked.clear()
            if self._interrupted.is_set():
                logger.info("Update called off: she was cut off before it started")
            else:
                self.update_system()

    def update_system(self) -> None:
        """Eyes roll back, matrix rain, the real updates, more rain, a head shake, a joke."""
        if self.updater is None:
            return
        for state, seconds in (("glitching", GLITCHING_SECONDS), ("matrix", MATRIX_SECONDS)):
            self.set_state(state)
            self._stopping.wait(seconds)
        self.set_state("updating", "Updating…")
        result = self.updater.run(
            lambda lines: self.bus.publish("console", lines=lines), self._stopping
        )
        for state, seconds in (("matrix", MATRIX_SECONDS), ("shaking", SHAKING_SECONDS)):
            self.set_state(state)
            self._stopping.wait(seconds)
        if not self._stopping.is_set():
            self.speak(result.spoken(), interruptible=False)

    def _context(
        self, person: Person | None, greeting: str | None = None, notes: tuple[str, ...] = ()
    ) -> Context:
        address = self.config.office.address
        return build_context(
            self.store,
            person,
            self.clock(),
            greeting,
            notes,
            office=str(address) if address else None,
            time_known=self.clock_set(),
        )

    def _in_view(self) -> set[int]:
        """Ids of the people the camera recognizes right now."""
        with self._lock:
            return {self._visible[t] for t in self._decided if self._visible.get(t)}

    def _unlock_for_owner(self, toolbox: Toolbox, in_view: set[int]) -> None:
        """The owner's connectors are there only while the camera recognizes the owner's face.

        Saying a name never unlocks them, and they go away as soon as the owner leaves view.
        """
        owner = self.store.owner()
        present = owner is not None and owner.id in in_view
        tools = owner_tools(self.calendar, self.clock)
        if self.updater and self.updater.allowed:
            tools.append(update_tool(toolbox, self._update_asked.set))
        for tool in tools:
            if present:
                toolbox.add(tool)
            else:
                toolbox.tools.pop(tool.name, None)

    def _newcomers(self, toolbox: Toolbox, in_view: set[int]) -> list[str]:
        """Brings in known people the camera recognized since the last reply.

        Each counts as greeted, so they don't get a separate greeting once this chat ends.
        """
        joined = {person.id for person in toolbox.people.values()}
        notes = []
        now = self.clock()
        for person_id in sorted(in_view - joined):
            try:
                person = self.store.get_person(person_id)
            except UnknownPersonError:
                continue
            if person.status != "active":
                continue
            notes.append(camera_note(self.store, person, now))
            join(toolbox, self.store, person)
            self.store.record_visit(person.id, greeted=True, at=now)
            logger.info("%s joined the conversation", person.name)
        return notes

    def add_line(self, who: str, text: str) -> None:
        self.transcript.append({"who": who, "text": text})
        self.bus.publish("transcript", lines=list(self.transcript))

    def speak(
        self, sentences: Iterable[str], interruptible: bool = True, heard_at: float | None = None
    ) -> None:
        """Says each sentence in turn until a tap or someone talking over it cuts it off.

        What they said is kept for `_hear()`. A chime answers a tap.
        """
        self._interrupted.clear()
        self._talked_over.clear()
        if interruptible:
            self._speaking.set()
        try:
            if interruptible and self.config.audio_in.interrupt_by_voice:
                self._start_hearing()
            for sentence in sentences:
                if self._interrupted.is_set():
                    break
                if heard_at is not None:
                    logger.info(
                        "First sentence ready %.2f s after the user stopped talking",
                        self.monotonic() - heard_at,
                    )
                    heard_at = None
                self.set_state("speaking")
                self.add_line("bot", sentence)
                if not self.speaker.say(sentence, lambda v: self.bus.publish("mouth", level=v)):
                    break
        finally:
            self._speaking.clear()
            self.bus.publish("mouth", level=0.0)
        if self._talked_over.is_set():
            logger.info("Cut off by someone talking")
        elif self._interrupted.is_set():
            logger.info("Cut off by a tap")
            self.speaker.chime()


class VisionLoop:
    """Runs the face pipeline on every new camera frame and reports to the orchestrator."""

    def __init__(
        self,
        camera: Camera,
        pipeline: VisionPipeline,
        store: Store,
        config: Config,
        on_result: Callable[[VisionResult], None],
    ) -> None:
        self.camera = camera
        self.pipeline = pipeline
        self.store = store
        self.config = config
        self.on_result = on_result
        self._reload = threading.Event()
        self._stop = threading.Event()

    def request_reload(self) -> None:
        self._reload.set()

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        seq = -1
        interval = 1 / self.config.vision.process_fps
        next_at = 0.0
        while not self._stop.is_set():
            delay = next_at - time.monotonic()
            if delay > 0 and self._stop.wait(delay):
                return
            next_at = time.monotonic() + interval
            if self._reload.is_set():
                self._reload.clear()
                self.pipeline.reset_matcher(build_matcher(self.store, self.config.vision))
            try:
                frame = self.camera.wait_for_frame(seq)
            except CameraError as exc:
                logger.error("Vision stopped: %s", exc)
                return
            seq = frame.seq
            self.on_result(self.pipeline.process(frame.image, time.monotonic()))


class MicListener:
    """Adapts the recognizer to the orchestrator and streams partial text to the face page."""

    def __init__(
        self,
        recognizer: MoonshineRecognizer,
        microphone: Microphone,
        config: AudioInConfig,
        bus: EventBus,
    ) -> None:
        self.recognizer = recognizer
        self.microphone = microphone
        self.config = config
        self.bus = bus

    def listen(self, keyterms: Sequence[str], heard: Heard) -> Hearing:
        first = True

        def show(text: str) -> bool:
            nonlocal first
            if not heard(text):
                return False
            if first:
                first = False
                self.bus.publish("state", state="listening", detail="Hearing you")
            self.bus.publish("partial", text=text)
            return True

        return self.recognizer.listen(self.microphone, self.config, show, keyterms)


async def run_robot(config: Config) -> None:
    """Everything at once: camera, vision, voice, brain, and the web server, until Ctrl-C."""
    models = models_dir(config.data_path)
    bus = EventBus()
    bus.bind(asyncio.get_running_loop())
    with (
        Store.open(config.data_path / DB_FILENAME) as store,
        open_camera(config.camera) as camera,
        Microphone(config.audio_in.device) as microphone,
    ):
        recognizer = MoonshineRecognizer(config.audio_in, models)
        orchestrator = Orchestrator(
            config=config,
            store=store,
            bus=bus,
            brain=build_brain(config),
            speaker=build_speaker(config.audio_out, models),
            listener=MicListener(recognizer, microphone, config.audio_in, bus),
            busy=lambda: bool(enroller.status and enroller.status.running),
            weather=build_weather(config),
            calendar=build_calendar(config),
            updater=Updater(),
            clock_set=clock_is_set,
            face_shown=lambda: bus.watched,
        )
        if config.wake.model:

            def heard_wake_phrase(audio: Samples) -> bool:
                text = recognizer.transcribe(audio)
                if WAKE_PHRASE.search(text):
                    return True
                logger.info("Wake word ignored: speech recognition heard %r", text)
                return False

            def woke(score: float) -> None:
                logger.info("Wake word heard (score %.2f)", score)
                orchestrator.request_talk()

            try:
                model = WakeWordModel(config.wake, models)
            except ModelError as exc:
                logger.warning("Wake word off: %s", exc)
            else:
                confirm = heard_wake_phrase if config.wake.confirm else None
                orchestrator.wake = WakeWord(model, config.wake, woke, confirm=confirm)
                microphone.subscribe(orchestrator.wake.feed)
        vision = VisionLoop(
            camera,
            VisionPipeline(
                OpenCVFaceModel(config.vision, models),
                build_matcher(store, config.vision),
                config.vision,
            ),
            store,
            config,
            orchestrator.on_vision,
        )

        def people_changed() -> None:
            vision.request_reload()
            orchestrator.refresh_people()

        enroller = Enroller(
            camera=camera,
            model=OpenCVFaceModel(config.vision, models),
            store=store,
            config=config.vision,
            data_path=config.data_path,
            on_done=people_changed,
        )
        threads = [
            threading.Thread(target=vision.run, name="vision", daemon=True),
            threading.Thread(target=orchestrator.run, name="conversation", daemon=True),
        ]
        for thread in threads:
            thread.start()
        services = Services(
            config=config,
            store=store,
            bus=bus,
            camera=camera,
            microphone=microphone,
            enroller=enroller,
            on_talk=orchestrator.request_talk,
            on_people_changed=people_changed,
            volume=build_volume(config.audio_out.device),
        )
        logger.info("Face page on http://%s:%d", config.web.host, config.web.port)
        try:
            await serve(create_app(services), config.web)
        finally:
            orchestrator.stop()
            vision.stop()
            for thread in threads:
                await asyncio.to_thread(thread.join, SHUTDOWN_SECONDS)
