import argparse
import logging
import sys
import time
from collections.abc import Callable

import yaml

from pi_face_greeter import __version__
from pi_face_greeter.camera import CameraError, encode_jpeg, open_camera
from pi_face_greeter.config import Config, ConfigError, load_config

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
