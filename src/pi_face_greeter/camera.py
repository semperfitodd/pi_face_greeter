"""Background camera capture with one interface for Picamera2 (Pi) and OpenCV (webcam)."""

import importlib.util
import logging
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Self

import cv2
import numpy as np
import numpy.typing as npt

from pi_face_greeter.config import CameraConfig

logger = logging.getLogger(__name__)

Image = npt.NDArray[np.uint8]

MAX_CONSECUTIVE_FAILURES = 30
FAILURE_BACKOFF_SECONDS = 0.1


class CameraError(Exception):
    pass


@dataclass(frozen=True)
class Frame:
    """A BGR image as captured; `seq` increases by one per frame."""

    seq: int
    image: Image
    captured_at: float


class Camera(ABC):
    name: str

    def __init__(self, config: CameraConfig) -> None:
        self.config = config
        self._latest: Frame | None = None
        self._error: str | None = None
        self._ready = threading.Condition()
        self._running = threading.Event()
        self._thread: threading.Thread | None = None

    @abstractmethod
    def _open(self) -> None: ...

    @abstractmethod
    def _read(self) -> Image | None: ...

    @abstractmethod
    def _close(self) -> None: ...

    def start(self) -> Self:
        if self._thread is not None:
            return self
        self._open()
        self._running.set()
        self._thread = threading.Thread(target=self._run, name=f"camera-{self.name}", daemon=True)
        self._thread.start()
        logger.info(
            "Camera %s started at %dx%d, %d fps",
            self.name,
            self.config.width,
            self.config.height,
            self.config.fps,
        )
        return self

    def stop(self) -> None:
        self._running.clear()
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None
        self._close()

    def __enter__(self) -> Self:
        return self.start()

    def __exit__(self, *_: object) -> None:
        self.stop()

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def latest(self) -> Frame | None:
        with self._ready:
            return self._latest

    def wait_for_frame(self, after_seq: int = -1, timeout: float = 2.0) -> Frame:
        """Block until a frame newer than `after_seq` arrives."""
        with self._ready:
            arrived = self._ready.wait_for(
                lambda: (
                    self._error is not None
                    or (self._latest is not None and self._latest.seq > after_seq)
                ),
                timeout,
            )
            if self._error is not None:
                raise CameraError(self._error)
            if not arrived or self._latest is None:
                raise CameraError(f"no frame from {self.name} camera within {timeout}s")
            return self._latest

    def _run(self) -> None:
        interval = 1.0 / self.config.fps
        failures = 0
        seq = 0
        next_due = time.monotonic()
        while self._running.is_set():
            try:
                image = self._read()
            except Exception:
                logger.exception("Camera %s read raised", self.name)
                image = None
            if image is None:
                failures += 1
                if failures >= MAX_CONSECUTIVE_FAILURES:
                    self._fail(f"{self.name} camera returned no frames {failures} times in a row")
                    return
                time.sleep(FAILURE_BACKOFF_SECONDS)
                continue
            failures = 0
            with self._ready:
                self._latest = Frame(seq, image, time.monotonic())
                self._ready.notify_all()
            seq += 1
            next_due += interval
            delay = next_due - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            else:
                next_due = time.monotonic()

    def _fail(self, message: str) -> None:
        logger.error(message)
        with self._ready:
            self._error = message
            self._ready.notify_all()


class OpenCVCamera(Camera):
    name = "opencv"

    def __init__(self, config: CameraConfig) -> None:
        super().__init__(config)
        self._capture: cv2.VideoCapture | None = None

    def _open(self) -> None:
        capture = cv2.VideoCapture(self.config.device_index)
        if not capture.isOpened():
            raise CameraError(f"cannot open webcam {self.config.device_index}")
        capture.set(cv2.CAP_PROP_FRAME_WIDTH, self.config.width)
        capture.set(cv2.CAP_PROP_FRAME_HEIGHT, self.config.height)
        capture.set(cv2.CAP_PROP_FPS, self.config.fps)
        self._capture = capture

    def _read(self) -> Image | None:
        assert self._capture is not None
        ok, image = self._capture.read()
        return image if ok else None

    def _close(self) -> None:
        if self._capture is not None:
            self._capture.release()
            self._capture = None


class Picamera2Camera(Camera):
    name = "picamera2"

    def __init__(self, config: CameraConfig) -> None:
        super().__init__(config)
        self._picam: Any = None

    def _open(self) -> None:
        from picamera2 import Picamera2

        if not Picamera2.global_camera_info():
            raise CameraError("no Raspberry Pi camera detected")
        picam = Picamera2()
        frame_us = int(1_000_000 / self.config.fps)
        video = picam.create_video_configuration(
            main={"size": (self.config.width, self.config.height), "format": "RGB888"},
            controls={"FrameDurationLimits": (frame_us, frame_us)},
        )
        picam.configure(video)
        if "AfMode" in picam.camera_controls:
            from libcamera import controls

            picam.set_controls({"AfMode": controls.AfModeEnum.Continuous})
        picam.start()
        self._picam = picam

    def _read(self) -> Image | None:
        # Picamera2's "RGB888" is stored B, G, R in memory, which is OpenCV's BGR order.
        return self._picam.capture_array("main")

    def _close(self) -> None:
        if self._picam is not None:
            self._picam.close()
            self._picam = None


def picamera2_available() -> bool:
    return importlib.util.find_spec("picamera2") is not None


def open_camera(config: CameraConfig) -> Camera:
    backend = config.backend
    if backend == "auto":
        backend = "picamera2" if picamera2_available() else "opencv"
    if backend == "picamera2":
        return Picamera2Camera(config)
    return OpenCVCamera(config)


def encode_jpeg(image: Image, quality: int = 80) -> bytes:
    ok, buffer = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise CameraError("JPEG encoding failed")
    return buffer.tobytes()
