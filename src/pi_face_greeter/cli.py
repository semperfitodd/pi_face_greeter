import argparse
import logging
import sys
import time
from collections.abc import Callable

import cv2
import yaml

from pi_face_greeter import __version__
from pi_face_greeter.camera import CameraError, Image, encode_jpeg, open_camera
from pi_face_greeter.config import Config, ConfigError, load_config
from pi_face_greeter.models import ALL_MODELS, ModelError, ensure_model, models_dir
from pi_face_greeter.store import DB_FILENAME, Store
from pi_face_greeter.vision import (
    EMBEDDING_MODEL_ID,
    Arrived,
    Matcher,
    OpenCVFaceModel,
    TrackedFace,
    VisionPipeline,
)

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
        for model in ALL_MODELS:
            print(f"{model.filename}: {ensure_model(model, directory)}")
    except ModelError as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


def open_store(config: Config) -> Store:
    return Store.open(config.data_path / DB_FILENAME)


def build_matcher(store: Store, config: Config) -> Matcher:
    return Matcher(
        store.load_embeddings(EMBEDDING_MODEL_ID),
        config.vision.match_threshold,
        config.vision.match_margin,
    )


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
        pipeline = VisionPipeline(model, build_matcher(store, config), config.vision)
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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pgf", description="Pi Face Greeter")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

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
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    try:
        config = load_config()
    except ConfigError as exc:
        print(exc, file=sys.stderr)
        sys.exit(2)
    _setup_logging(config)
    handler: Handler = args.handler
    sys.exit(handler(args, config))
