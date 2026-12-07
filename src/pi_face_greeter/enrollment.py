"""Capture face samples for one person and store them as embeddings plus a profile photo."""

import logging
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from pi_face_greeter.camera import Camera, CameraError, Image, encode_jpeg
from pi_face_greeter.config import VisionConfig
from pi_face_greeter.store import Person, Store, StoreError
from pi_face_greeter.vision import (
    EMBEDDING_MODEL_ID,
    Detection,
    FaceModel,
    Matcher,
    Vector,
    build_matcher,
)

logger = logging.getLogger(__name__)

DUPLICATE_SIMILARITY = 0.97
"""Samples closer than this to one already taken add nothing; ask for a new pose instead."""

PHOTO_MARGIN = 0.25


class EnrollmentError(Exception):
    pass


@dataclass(frozen=True)
class Sample:
    vector: Vector
    image: Image
    detection: Detection


@dataclass(frozen=True)
class Progress:
    captured: int
    target: int
    message: str


ProgressCallback = Callable[[Progress], None]


def photo_path(data_path: Path, person_id: int) -> Path:
    return data_path / "faces" / f"{person_id}.jpg"


def camera_frames(camera: Camera, timeout: float, interval: float = 0.3) -> Iterator[Image]:
    """Frames spaced `interval` apart so each sample can catch a slightly different pose."""
    deadline = time.monotonic() + timeout
    frame = camera.wait_for_frame(timeout=10)
    while time.monotonic() < deadline:
        yield frame.image
        time.sleep(interval)
        frame = camera.wait_for_frame(frame.seq)


def collect_samples(
    frames: Iterator[Image],
    model: FaceModel,
    count: int,
    on_progress: ProgressCallback = lambda _: None,
) -> list[Sample]:
    samples: list[Sample] = []
    for image in frames:
        detections = model.detect(image)
        if not detections:
            on_progress(Progress(len(samples), count, "Look at the camera"))
            continue
        if len(detections) > 1:
            on_progress(Progress(len(samples), count, "Only one person in view, please"))
            continue
        vector = model.embed(image, detections[0])
        if any(float(s.vector @ vector) > DUPLICATE_SIMILARITY for s in samples):
            on_progress(Progress(len(samples), count, "Turn your head a little"))
            continue
        samples.append(Sample(vector, image, detections[0]))
        on_progress(Progress(len(samples), count, "Got it"))
        if len(samples) >= count:
            return samples
    raise EnrollmentError(f"only captured {len(samples)} of {count} samples before time ran out")


def consistent_samples(samples: list[Sample], threshold: float) -> list[Sample]:
    """Drop samples that disagree with the group (someone else stepped in)."""
    centroid = np.mean([s.vector for s in samples], axis=0)
    centroid /= np.linalg.norm(centroid)
    kept = [s for s in samples if float(s.vector @ centroid) >= threshold]
    if len(kept) * 2 < len(samples):
        raise EnrollmentError("samples don't look like one person; try again alone")
    return kept


def check_not_someone_else(
    samples: list[Sample], matcher: Matcher, person: Person | None, names: dict[int, str]
) -> None:
    matches = [matcher.match(s.vector).person_id for s in samples]
    others = [pid for pid in matches if pid is not None and (person is None or pid != person.id)]
    if len(others) * 2 > len(samples):
        name = names.get(max(set(others), key=others.count), "someone else")
        raise EnrollmentError(f"this face already belongs to {name}")


def profile_photo(sample: Sample) -> bytes:
    box = sample.detection.box
    height, width = sample.image.shape[:2]
    pad_w, pad_h = int(box.w * PHOTO_MARGIN), int(box.h * PHOTO_MARGIN)
    top, left = max(0, box.y - pad_h), max(0, box.x - pad_w)
    bottom, right = min(height, box.y + box.h + pad_h), min(width, box.x + box.w + pad_w)
    return encode_jpeg(sample.image[top:bottom, left:right], quality=90)


def save_enrollment(
    store: Store,
    data_path: Path,
    name: str,
    samples: list[Sample],
    *,
    replace: bool,
) -> Person:
    person = store.find_person(name) or store.add_person(name)
    if replace:
        store.delete_embeddings(person.id, EMBEDDING_MODEL_ID)
    for sample in samples:
        store.add_embedding(person.id, EMBEDDING_MODEL_ID, sample.vector)
    best = max(samples, key=lambda s: s.detection.score * s.detection.box.area)
    path = photo_path(data_path, person.id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(profile_photo(best))
    return person


def enroll(
    *,
    name: str,
    frames: Iterator[Image],
    model: FaceModel,
    store: Store,
    matcher: Matcher,
    data_path: Path,
    count: int,
    threshold: float,
    replace: bool = False,
    on_progress: ProgressCallback = lambda _: None,
) -> tuple[Person, int]:
    """Capture, validate, and store samples. Returns the person and samples saved."""
    existing = store.find_person(name)
    samples = consistent_samples(collect_samples(frames, model, count, on_progress), threshold)
    check_not_someone_else(samples, matcher, existing, {p.id: p.name for p in store.list_people()})
    return save_enrollment(store, data_path, name, samples, replace=replace), len(samples)


@dataclass(frozen=True)
class EnrollStatus:
    name: str
    running: bool
    progress: Progress
    error: str | None = None
    saved: int = 0


class Enroller:
    """Runs one enrollment at a time in the background against a shared camera."""

    def __init__(
        self,
        *,
        camera: Camera,
        model: FaceModel,
        store: Store,
        config: VisionConfig,
        data_path: Path,
        on_done: Callable[[], None] = lambda: None,
    ) -> None:
        self._camera = camera
        self._model = model
        self._store = store
        self._config = config
        self._data_path = data_path
        self._on_done = on_done
        self._lock = threading.Lock()
        self._status: EnrollStatus | None = None

    @property
    def status(self) -> EnrollStatus | None:
        return self._status

    def start(
        self, name: str, *, count: int = 10, timeout: float = 60.0, replace: bool = False
    ) -> bool:
        with self._lock:
            if self._status and self._status.running:
                return False
            self._status = EnrollStatus(name, True, Progress(0, count, "Look at the camera"))
        threading.Thread(
            target=self._run, args=(name, count, timeout, replace), daemon=True, name="enroll"
        ).start()
        return True

    def _set_progress(self, progress: Progress) -> None:
        assert self._status is not None
        self._status = EnrollStatus(self._status.name, True, progress)

    def _run(self, name: str, count: int, timeout: float, replace: bool) -> None:
        assert self._status is not None
        try:
            person, saved = enroll(
                name=name,
                frames=camera_frames(self._camera, timeout),
                model=self._model,
                store=self._store,
                matcher=build_matcher(self._store, self._config),
                data_path=self._data_path,
                count=count,
                threshold=self._config.match_threshold,
                replace=replace,
                on_progress=self._set_progress,
            )
        except (CameraError, EnrollmentError, StoreError, ValueError) as exc:
            logger.warning("Enrollment of %s failed: %s", name, exc)
            self._status = EnrollStatus(name, False, self._status.progress, str(exc))
            return
        except Exception as exc:
            logger.exception("Enrollment of %s crashed", name)
            self._status = EnrollStatus(
                name, False, self._status.progress, f"internal error: {exc}"
            )
            return
        logger.info("Enrolled %s with %d samples", person.name, saved)
        self._status = EnrollStatus(person.name, False, self._status.progress, saved=saved)
        self._on_done()
