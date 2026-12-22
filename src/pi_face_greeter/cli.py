import argparse
import asyncio
import getpass
import logging
import os
import sys
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime

import cv2
import yaml

from pi_face_greeter import __version__
from pi_face_greeter.audio_in import (
    AudioInError,
    Microphone,
    MoonshineRecognizer,
    NoHooks,
    download_stt_model,
)
from pi_face_greeter.audio_out import AudioOutError, build_speaker
from pi_face_greeter.brain import build_brain, build_context
from pi_face_greeter.camera import CameraError, Image, encode_jpeg, open_camera
from pi_face_greeter.config import ENV_FILENAME, Config, ConfigError, load_config
from pi_face_greeter.enrollment import EnrollmentError, Progress, camera_frames, enroll, photo_path
from pi_face_greeter.fetch import HttpError
from pi_face_greeter.gcal import (
    DAYS,
    CalendarError,
    authorize,
    build_calendar,
)
from pi_face_greeter.keys import GOOGLE_REFRESH_TOKEN_KEY, EnvFile, set_env_value
from pi_face_greeter.models import ModelError, ensure_model, models_dir, required_models
from pi_face_greeter.onboarding import run as run_setup
from pi_face_greeter.orchestrator import greeting_notes, run_robot
from pi_face_greeter.store import DB_FILENAME, Store, StoreError
from pi_face_greeter.system import local_ip
from pi_face_greeter.tools import conversation_tools, owner_tools, public_tools
from pi_face_greeter.vision import (
    EMBEDDING_MODEL_ID,
    Arrived,
    OpenCVFaceModel,
    TrackedFace,
    VisionPipeline,
    build_matcher,
)
from pi_face_greeter.wake import WakeWord, WakeWordModel
from pi_face_greeter.weather import WHEN, build_weather

Handler = Callable[[argparse.Namespace, Config], int]


def _setup_logging(config: Config) -> None:
    logging.basicConfig(
        level=config.logging.level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


def _show_config(_: argparse.Namespace, config: Config) -> int:
    print(yaml.safe_dump(config.public_dict(), sort_keys=False), end="")
    return 0


def _test_camera(args: argparse.Namespace, config: Config) -> int:
    camera = open_camera(config.camera)
    try:
        with camera:
            first = camera.wait_for_frame(timeout=10)
            deadline = time.monotonic() + args.seconds
            last = first
            while time.monotonic() < deadline:
                last = camera.wait_for_frame(last.seq)
    except CameraError as exc:
        print(f"Camera test failed: {exc}", file=sys.stderr)
        return 1
    elapsed = last.captured_at - first.captured_at
    fps = (last.seq - first.seq) / elapsed if elapsed > 0 else 0.0
    out = config.data_path / "captures" / "camera-test.jpg"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(encode_jpeg(last.image))
    height, width = last.image.shape[:2]
    print(f"Camera OK: {camera.name} {width}x{height} at {fps:.1f} fps. Saved {out}")
    return 0


def _download_models(_: argparse.Namespace, config: Config) -> int:
    directory = models_dir(config.data_path)
    try:
        for model in required_models(config.audio_out.voice, config.wake.model):
            print(f"{model.filename}: {ensure_model(model, directory)}")
        stt_path = download_stt_model(config.audio_in, directory)
        print(f"moonshine {config.audio_in.stt_model}: {stt_path}")
    except (ModelError, AudioInError) as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


def open_store(config: Config) -> Store:
    return Store.open(config.data_path / DB_FILENAME)


def annotate(image: Image, faces: list[TrackedFace], names: dict[int, str]) -> Image:
    out = image.copy()
    for face in faces:
        box = face.box
        if not face.decided:
            label, color = "...", (0, 255, 255)
        elif face.person_id is None:
            label, color = "unknown", (0, 0, 255)
        else:
            label, color = names.get(face.person_id, "?"), (0, 255, 0)
        cv2.rectangle(out, (box.x, box.y), (box.x + box.w, box.y + box.h), color, 2)
        cv2.putText(out, label, (box.x, max(12, box.y - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, color)
    return out


def _test_vision(args: argparse.Namespace, config: Config) -> int:
    try:
        model = OpenCVFaceModel(config.vision, models_dir(config.data_path))
    except ModelError as exc:
        print(exc, file=sys.stderr)
        return 1
    with open_store(config) as store:
        names = {p.id: p.name for p in store.list_people()}
        pipeline = VisionPipeline(model, build_matcher(store, config.vision), config.vision)
    print(f"Watching for {args.seconds:.0f}s; {pipeline.matcher.people} people enrolled.")
    frames, busy, faces_seen = 0, 0.0, 0
    camera = open_camera(config.camera)
    try:
        with camera:
            frame = camera.wait_for_frame(timeout=10)
            deadline = time.monotonic() + args.seconds
            while time.monotonic() < deadline:
                frame = camera.wait_for_frame(frame.seq)
                started = time.monotonic()
                result = pipeline.process(frame.image, frame.captured_at)
                busy += time.monotonic() - started
                frames += 1
                faces_seen += bool(result.faces)
                for event in result.events:
                    who = "unknown" if event.person_id is None else names.get(event.person_id)
                    verb = "arrived" if isinstance(event, Arrived) else "left"
                    print(f"track {event.track_id}: {who} {verb}")
                last = (frame.image, result.faces)
    except CameraError as exc:
        print(f"Camera failed: {exc}", file=sys.stderr)
        return 1
    if frames:
        out = config.data_path / "captures" / "vision-test.jpg"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(encode_jpeg(annotate(*last, names)))
        print(
            f"Processed {frames} frames, faces in {faces_seen}, "
            f"{1000 * busy / frames:.0f} ms/frame. Saved {out}"
        )
    return 0


def _enroll(args: argparse.Namespace, config: Config) -> int:
    try:
        model = OpenCVFaceModel(config.vision, models_dir(config.data_path))
    except ModelError as exc:
        print(exc, file=sys.stderr)
        return 1
    last_message = ""

    def show(progress: Progress) -> None:
        nonlocal last_message
        if progress.message != last_message or progress.message == "Got it":
            print(f"[{progress.captured}/{progress.target}] {progress.message}")
            last_message = progress.message

    print(f"Enrolling {args.name}: look at the camera and slowly turn your head.")
    try:
        with open_store(config) as store, open_camera(config.camera) as camera:
            person, saved = enroll(
                name=args.name,
                frames=camera_frames(camera, args.timeout),
                model=model,
                store=store,
                matcher=build_matcher(store, config.vision),
                data_path=config.data_path,
                count=args.count,
                threshold=config.vision.match_threshold,
                replace=args.replace,
                on_progress=show,
            )
            total = store.count_embeddings(person.id, EMBEDDING_MODEL_ID)
    except (CameraError, EnrollmentError, StoreError, ValueError) as exc:
        print(f"Enrollment failed: {exc}", file=sys.stderr)
        return 1
    print(f"Enrolled {person.name}: saved {saved} samples ({total} total).")
    return 0


def _list_people(_: argparse.Namespace, config: Config) -> int:
    with open_store(config) as store:
        people = store.list_people()
        if not people:
            print("Nobody enrolled yet. Run: pgf enroll NAME")
        for person in people:
            samples = store.count_embeddings(person.id, EMBEDDING_MODEL_ID)
            last = store.last_visit(person.id)
            seen = last.seen_at.astimezone().strftime("%Y-%m-%d %H:%M") if last else "never"
            role = "owner" if person.owner else person.status
            print(f"{person.name:<20} {role:<8} {samples:>3} samples  last seen {seen}")
    return 0


def _owner(args: argparse.Namespace, config: Config) -> int:
    with open_store(config) as store:
        person = store.find_person(args.name)
        if person is None:
            print(
                f"Nobody named {args.name!r}. Enroll them first: pgf enroll NAME", file=sys.stderr
            )
            return 1
        store.set_owner(person.id)
    print(f"{person.name} is now the owner.")
    return 0


def _forget(args: argparse.Namespace, config: Config) -> int:
    with open_store(config) as store:
        person = store.find_person(args.name)
        if person is None:
            print(f"Nobody named {args.name!r}", file=sys.stderr)
            return 1
        store.delete_person(person.id)
    photo_path(config.data_path, person.id).unlink(missing_ok=True)
    print(f"Forgot {person.name}: face samples, facts, visits, and photo deleted.")
    return 0


def _say(args: argparse.Namespace, config: Config) -> int:
    try:
        speaker = build_speaker(config.audio_out, models_dir(config.data_path))
        peak = 0.0

        def track(value: float) -> None:
            nonlocal peak
            peak = max(peak, value)

        started = time.monotonic()
        if args.chime:
            speaker.chime()
        speaker.say(args.text, track)
    except (ModelError, AudioOutError) as exc:
        print(f"Speech failed: {exc}", file=sys.stderr)
        return 1
    print(f"Spoke in {time.monotonic() - started:.1f}s (peak mouth level {peak:.2f}).")
    return 0


def _listen(args: argparse.Namespace, config: Config) -> int:
    try:
        recognizer = MoonshineRecognizer(config.audio_in, models_dir(config.data_path))
        speaker = build_speaker(config.audio_out, models_dir(config.data_path))
        with Microphone(config.audio_in.device) as microphone:
            speaker.chime()
            print("Listening...")
            started = time.monotonic()
            utterance = recognizer.listen(microphone, config.audio_in, NoHooks(), args.keyterm)
    except (AudioInError, AudioOutError, ModelError) as exc:
        print(f"Listen failed: {exc}", file=sys.stderr)
        return 1
    if utterance is None:
        print("Heard nothing.")
        return 1
    print(f"Heard ({time.monotonic() - started:.1f}s): {utterance.text}")
    return 0


def _test_audio(args: argparse.Namespace, config: Config) -> int:
    """Speak a phrase and transcribe it through the mic: checks speaker, mic, and STT together."""
    try:
        recognizer = MoonshineRecognizer(config.audio_in, models_dir(config.data_path))
        speaker = build_speaker(config.audio_out, models_dir(config.data_path))
        with Microphone(config.audio_in.device) as microphone:
            result: list[object] = []
            listener = threading.Thread(
                target=lambda: result.append(
                    recognizer.listen(microphone, config.audio_in, NoHooks(), ())
                )
            )
            listener.start()
            time.sleep(0.3)
            speaker.say(args.phrase)
            listener.join(config.audio_in.max_utterance_seconds + 2)
            peak_age = time.monotonic() - microphone.last_chunk_at
    except (AudioInError, AudioOutError, ModelError) as exc:
        print(f"Audio test failed: {exc}", file=sys.stderr)
        return 1
    if peak_age > 1:
        print("Audio test failed: no audio arrived from the microphone", file=sys.stderr)
        return 1
    heard = result[0] if result else None
    print(f"Said:  {args.phrase}")
    print(f"Heard: {heard.text if heard else '(nothing)'}")  # type: ignore[attr-defined]
    return 0 if heard else 1


def _chat(args: argparse.Namespace, config: Config) -> int:
    """Typed conversation, exactly as the robot would hold it once it recognizes someone."""
    brain = build_brain(config)
    if not brain.online:
        print("ANTHROPIC_API_KEY is not set in .env; replies will be the offline line.")
    with open_store(config) as store:
        person = store.find_person(args.as_name) if args.as_name else None
        if args.as_name and person is None:
            print(f"No one named {args.as_name}. See: pgf people", file=sys.stderr)
            return 1
        now = datetime.now(UTC)
        weather, calendar = build_weather(config), build_calendar(config)
        office = str(config.office.address) if config.office.address else None
        notes: tuple[str, ...] = ()
        if person:
            last = store.last_visit(person.id, greeted_only=True)
            notes = greeting_notes(config, person, last.seen_at if last else None, now, calendar)
        greeting = brain.greeting(build_context(store, person, now, notes=notes, office=office))
        print(f"{config.brain.assistant_name}: {greeting}")
        extras = public_tools(weather)
        if person and person.owner:
            extras += owner_tools(calendar, lambda: datetime.now(UTC))
        conversation = brain.converse(
            build_context(store, person, now, greeting, notes, office),
            conversation_tools(store, person, extras=extras),
        )
        if person:
            store.record_visit(person.id, greeted=True, at=now)
        while not conversation.ended:
            try:
                text = input("you: ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if text:
                for sentence in conversation.reply(text):
                    print(f"{config.brain.assistant_name}: {sentence}")
    return 0


def _test_wake(args: argparse.Namespace, config: Config) -> int:
    """Print every wake word detection from the live mic, to tune the threshold."""
    if not config.wake.model:
        print("The wake word is off (wake.model is null).", file=sys.stderr)
        return 1
    try:
        model = WakeWordModel(config.wake, models_dir(config.data_path))
        with Microphone(config.audio_in.device) as microphone:
            hits = 0

            def woke(score: float) -> None:
                nonlocal hits
                hits += 1
                print(f"Heard {config.wake.model} (score {score:.2f})")
                wake.enable()

            wake = WakeWord(model, config.wake, woke)
            microphone.subscribe(wake.feed)
            wake.enable()
            print(f"Say the wake word; listening for {args.seconds:.0f} s...")
            time.sleep(args.seconds)
    except (AudioInError, ModelError) as exc:
        print(f"Wake test failed: {exc}", file=sys.stderr)
        return 1
    print(f"{hits} detection(s).")
    return 0


def _test_info(_: argparse.Namespace, config: Config) -> int:
    """Print what the weather and calendar tools would tell Claude."""
    now = datetime.now(UTC)
    weather, calendar = build_weather(config), build_calendar(config)
    status = 0
    if weather is None:
        print("Weather: off (set the office address on the admin page's Owner tab)")
    for when in WHEN if weather else ():
        try:
            print(weather.report(when))
        except HttpError as exc:
            print(f"Weather failed: {exc}", file=sys.stderr)
            status = 1
    if calendar is None:
        print("Calendar: off (run `pgf calendar-auth`)")
    for day in DAYS if calendar else ():
        try:
            print(calendar.report(day, now))
        except (CalendarError, HttpError) as exc:
            print(f"Calendar failed: {exc}", file=sys.stderr)
            status = 1
    return status


def _setup(_: argparse.Namespace, config: Config) -> int:
    admin_url = f"http://{local_ip() or 'this-pi'}:{config.web.port}/admin"
    try:
        run_setup(
            EnvFile(config.root / ENV_FILENAME, config.secrets),
            input,
            getpass.getpass,
            print,
            admin_url,
        )
    except (EOFError, KeyboardInterrupt):
        print("\nStopped. Run `pgf setup` again any time.")
        return 1
    return 0


def _calendar_auth(_: argparse.Namespace, config: Config) -> int:
    keys = config.secrets
    if not (keys.google_client_id and keys.google_client_secret):
        print("Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET in .env first.", file=sys.stderr)
        return 1
    port = config.calendar.auth_port
    print(f"Over SSH? Reconnect with a tunnel first: ssh -L {port}:127.0.0.1:{port} <this host>")
    try:
        token = authorize(
            keys.google_client_id.get_secret_value(),
            keys.google_client_secret.get_secret_value(),
            port,
            lambda url: print(f"\nOpen this link in your browser and allow access:\n{url}\n"),
        )
    except (CalendarError, HttpError, OSError) as exc:
        print(f"Calendar sign-in failed: {exc}", file=sys.stderr)
        return 1
    set_env_value(config.root / ENV_FILENAME, GOOGLE_REFRESH_TOKEN_KEY, token)
    print("Saved. Check it with `pgf test-info`, then restart the service.")
    return 0


def _run(_: argparse.Namespace, config: Config) -> int:
    try:
        asyncio.run(run_robot(config))
    except (AudioInError, AudioOutError, CameraError, ModelError, StoreError) as exc:
        print(f"Could not start: {exc}", file=sys.stderr)
        return 1
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pgf", description="Pi Face Greeter")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    run = commands.add_parser("run", help="run the robot: face page, greetings, conversation")
    run.set_defaults(handler=_run)

    commands.add_parser("config", help="validate and print the effective config").set_defaults(
        handler=_show_config
    )

    camera = commands.add_parser("test-camera", help="capture frames, report fps, save a JPEG")
    camera.add_argument("--seconds", type=float, default=3.0)
    camera.set_defaults(handler=_test_camera)

    commands.add_parser(
        "download-models", help="fetch and verify face models into data/models"
    ).set_defaults(handler=_download_models)

    vision = commands.add_parser("test-vision", help="detect and recognize faces live")
    vision.add_argument("--seconds", type=float, default=20.0)
    vision.set_defaults(handler=_test_vision)

    enroll_cmd = commands.add_parser("enroll", help="capture face samples for a person")
    enroll_cmd.add_argument("name")
    enroll_cmd.add_argument("--count", type=int, default=10)
    enroll_cmd.add_argument("--timeout", type=float, default=60.0)
    enroll_cmd.add_argument("--replace", action="store_true", help="discard earlier samples")
    enroll_cmd.set_defaults(handler=_enroll)

    say = commands.add_parser("say", help="speak text through the speaker")
    say.add_argument("text")
    say.add_argument("--chime", action="store_true", help="play the listening chime first")
    say.set_defaults(handler=_say)

    listen = commands.add_parser("listen", help="chime, then transcribe one thing you say")
    listen.add_argument("--keyterm", action="append", default=[], help="word to favor")
    listen.set_defaults(handler=_listen)

    audio = commands.add_parser("test-audio", help="speak a phrase and transcribe it via the mic")
    audio.add_argument("--phrase", default="The quick brown fox jumps over the lazy dog.")
    audio.set_defaults(handler=_test_audio)

    wake = commands.add_parser("test-wake", help="print wake word detections from the mic")
    wake.add_argument("--seconds", type=float, default=30.0)
    wake.set_defaults(handler=_test_wake)

    info = commands.add_parser("test-info", help="print the weather and calendar tool output")
    info.set_defaults(handler=_test_info)

    commands.add_parser(
        "setup", help="first-run questions: admin PIN and Claude API key"
    ).set_defaults(handler=_setup)

    auth = commands.add_parser("calendar-auth", help="sign in to Google Calendar (read-only)")
    auth.set_defaults(handler=_calendar_auth)

    chat = commands.add_parser("chat", help="type a conversation with the brain")
    chat.add_argument("--as", dest="as_name", metavar="NAME", help="talk as an enrolled person")
    chat.set_defaults(handler=_chat)

    commands.add_parser("people", help="list enrolled people").set_defaults(handler=_list_people)

    owner = commands.add_parser("owner", help="make someone the owner of the office")
    owner.add_argument("name")
    owner.set_defaults(handler=_owner)

    forget = commands.add_parser("forget", help="delete a person and everything about them")
    forget.add_argument("name")
    forget.set_defaults(handler=_forget)
    return parser


def use_office_time(config: Config) -> None:
    """Makes every local time in this process the office's, whatever the computer is set to."""
    if config.office.timezone:
        os.environ["TZ"] = config.office.timezone
        time.tzset()


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    try:
        config = load_config()
    except ConfigError as exc:
        print(exc, file=sys.stderr)
        sys.exit(2)
    use_office_time(config)
    _setup_logging(config)
    handler: Handler = args.handler
    sys.exit(handler(args, config))
