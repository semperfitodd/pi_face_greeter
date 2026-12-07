import threading
from collections.abc import Iterator

import numpy as np
import pytest

from pi_face_greeter import camera as camera_module
from pi_face_greeter.camera import (
    Camera,
    CameraError,
    Image,
    OpenCVCamera,
    Picamera2Camera,
    encode_jpeg,
    open_camera,
)
from pi_face_greeter.config import CameraConfig


class FakeCamera(Camera):
    name = "fake"

    def __init__(self, config: CameraConfig, frames: Iterator[Image | None]) -> None:
        super().__init__(config)
        self.frames = frames
        self.opened = threading.Event()
        self.closed = threading.Event()

    def _open(self) -> None:
        self.opened.set()

    def _read(self) -> Image | None:
        try:
            return next(self.frames)
        except StopIteration:
            return None

    def _close(self) -> None:
        self.closed.set()


def image(value: int = 0) -> Image:
    return np.full((48, 64, 3), value, dtype=np.uint8)


def endless(value: int = 0) -> Iterator[Image]:
    while True:
        yield image(value)


FAST = CameraConfig(fps=60)


@pytest.fixture(autouse=True)
def fast_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(camera_module, "FAILURE_BACKOFF_SECONDS", 0.001)


def test_frames_arrive_in_sequence() -> None:
    with FakeCamera(FAST, endless()) as cam:
        first = cam.wait_for_frame()
        second = cam.wait_for_frame(first.seq)
        assert second.seq > first.seq
        assert second.captured_at >= first.captured_at
        assert cam.latest() is not None
        assert cam.is_running
    assert cam.closed.is_set()
    assert not cam.is_running


def test_latest_is_none_before_start() -> None:
    assert FakeCamera(FAST, endless()).latest() is None


def test_start_is_idempotent() -> None:
    cam = FakeCamera(FAST, endless())
    assert cam.start() is cam.start()
    cam.stop()


def test_fps_is_throttled() -> None:
    with FakeCamera(CameraConfig(fps=10), endless()) as cam:
        first = cam.wait_for_frame()
        last = first
        while last.seq < first.seq + 3:
            last = cam.wait_for_frame(last.seq)
    assert last.captured_at - first.captured_at >= 0.25


def test_transient_failures_are_skipped() -> None:
    frames = iter([None, None, image(1), image(2)])
    with FakeCamera(FAST, frames) as cam:
        frame = cam.wait_for_frame()
        assert frame.image[0, 0, 0] in (1, 2)


def test_persistent_failure_raises() -> None:
    with FakeCamera(FAST, iter([])) as cam, pytest.raises(CameraError, match="no frames"):
        cam.wait_for_frame(timeout=5)


def test_read_exception_counts_as_failure() -> None:
    def explode() -> Iterator[Image]:
        raise RuntimeError("boom")
        yield image()

    with FakeCamera(FAST, explode()) as cam, pytest.raises(CameraError):
        cam.wait_for_frame(timeout=5)


def test_wait_times_out() -> None:
    gate = threading.Event()

    def blocked() -> Iterator[Image]:
        gate.wait()
        yield image()

    cam = FakeCamera(FAST, blocked()).start()
    try:
        with pytest.raises(CameraError, match=r"within 0\.05s"):
            cam.wait_for_frame(timeout=0.05)
    finally:
        gate.set()
        cam.stop()


@pytest.mark.parametrize(
    ("backend", "has_picamera2", "expected"),
    [
        ("auto", True, Picamera2Camera),
        ("auto", False, OpenCVCamera),
        ("picamera2", False, Picamera2Camera),
        ("opencv", True, OpenCVCamera),
    ],
)
def test_backend_selection(
    monkeypatch: pytest.MonkeyPatch, backend: str, has_picamera2: bool, expected: type
) -> None:
    monkeypatch.setattr(camera_module, "picamera2_available", lambda: has_picamera2)
    assert isinstance(open_camera(CameraConfig(backend=backend)), expected)  # type: ignore[arg-type]


def test_missing_webcam_raises() -> None:
    with pytest.raises(CameraError, match="cannot open webcam"):
        OpenCVCamera(CameraConfig(backend="opencv", device_index=99)).start()


def test_encode_jpeg() -> None:
    data = encode_jpeg(image(128))
    assert data[:2] == b"\xff\xd8"


@pytest.mark.hardware
def test_real_camera_captures() -> None:
    with open_camera(CameraConfig()) as cam:
        frame = cam.wait_for_frame(timeout=10)
    assert frame.image.shape == (480, 640, 3)
