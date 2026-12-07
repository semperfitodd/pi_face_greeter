import itertools
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pytest

from pi_face_greeter.camera import Image
from pi_face_greeter.enrollment import (
    EnrollmentError,
    Progress,
    collect_samples,
    enroll,
    photo_path,
)
from pi_face_greeter.store import Embeddings, Store
from pi_face_greeter.vision import EMBEDDING_MODEL_ID, Box, Detection, Matcher, Vector, normalize

THRESHOLD = 0.36


def detection(x: int = 100) -> Detection:
    return Detection(Box(x, 100, 120, 120), 0.9, np.zeros(15, dtype=np.float32))


def pose(i: int, base: Vector) -> Vector:
    """Same person, slightly different pose each time."""
    jitter = np.zeros_like(base)
    jitter[3 + i % 5] = 0.3 + 0.05 * i
    return normalize(base + jitter)


TODD = normalize([1, 0, 0, 0, 0, 0, 0, 0])
SAM = normalize([0, 1, 0, 0, 0, 0, 0, 0])


class FrameModel:
    """Frames are integer keys into a script of (detections, vectors)."""

    def __init__(self, script: list[list[tuple[Detection, Vector]]]) -> None:
        self.script = script

    def detect(self, image: Image) -> list[Detection]:
        return [d for d, _ in self.script[int(image[0, 0, 0])]]

    def embed(self, image: Image, det: Detection) -> Vector:
        return next(v for d, v in self.script[int(image[0, 0, 0])] if d is det)


def frames(n: int) -> Iterator[Image]:
    for i in range(n):
        yield np.full((480, 640, 3), i, dtype=np.uint8)


def person_script(base: Vector, n: int) -> list[list[tuple[Detection, Vector]]]:
    return [[(detection(), pose(i, base))] for i in range(n)]


@pytest.fixture
def store(tmp_path: Path) -> Iterator[Store]:
    with Store.open(tmp_path / "pgf.db") as opened:
        yield opened


def empty_matcher() -> Matcher:
    return Matcher(Embeddings((), np.empty((0, 0), dtype=np.float32)), THRESHOLD, 0.05)


def test_collect_skips_bad_frames_and_duplicates() -> None:
    a = detection(50)
    script = [
        [],
        [(a, TODD), (detection(400), SAM)],
        [(a, pose(0, TODD))],
        [(a, pose(0, TODD))],
        [(a, pose(1, TODD))],
    ]
    messages: list[Progress] = []
    samples = collect_samples(frames(5), FrameModel(script), 2, messages.append)
    assert len(samples) == 2
    assert [m.message for m in messages] == [
        "Look at the camera",
        "Only one person in view, please",
        "Got it",
        "Turn your head a little",
        "Got it",
    ]


def test_collect_runs_out_of_frames() -> None:
    with pytest.raises(EnrollmentError, match="only captured 1 of 3"):
        collect_samples(frames(1), FrameModel(person_script(TODD, 1)), 3)


def test_enroll_new_person(store: Store, tmp_path: Path) -> None:
    person, saved = enroll(
        name="Todd",
        frames=frames(6),
        model=FrameModel(person_script(TODD, 6)),
        store=store,
        matcher=empty_matcher(),
        data_path=tmp_path,
        count=5,
        threshold=THRESHOLD,
    )
    assert (person.name, saved) == ("Todd", 5)
    assert store.count_embeddings(person.id, EMBEDDING_MODEL_ID) == 5
    photo = photo_path(tmp_path, person.id).read_bytes()
    assert photo[:2] == b"\xff\xd8"


def test_enroll_adds_or_replaces(store: Store, tmp_path: Path) -> None:
    def run(replace: bool) -> int:
        person, _ = enroll(
            name="todd",
            frames=frames(4),
            model=FrameModel(person_script(TODD, 4)),
            store=store,
            matcher=empty_matcher(),
            data_path=tmp_path,
            count=3,
            threshold=THRESHOLD,
            replace=replace,
        )
        return store.count_embeddings(person.id, EMBEDDING_MODEL_ID)

    store.add_person("Todd")
    assert run(replace=False) == 3
    assert run(replace=False) == 6
    assert run(replace=True) == 3
    assert [p.name for p in store.list_people()] == ["Todd"]


def test_outlier_sample_is_dropped(store: Store, tmp_path: Path) -> None:
    script = person_script(TODD, 4)
    script[2] = [(detection(), SAM)]
    _, saved = enroll(
        name="Todd",
        frames=frames(4),
        model=FrameModel(script),
        store=store,
        matcher=empty_matcher(),
        data_path=tmp_path,
        count=4,
        threshold=THRESHOLD,
    )
    assert saved == 3


def test_mixed_people_rejected(store: Store, tmp_path: Path) -> None:
    script = [[(detection(), v)] for v in (pose(0, TODD), pose(1, TODD), SAM, pose(2, SAM))]
    with pytest.raises(EnrollmentError, match="one person"):
        enroll(
            name="Todd",
            frames=frames(4),
            model=FrameModel(script),
            store=store,
            matcher=empty_matcher(),
            data_path=tmp_path,
            count=4,
            threshold=0.9,
        )
    assert store.list_people() == []


def test_face_of_someone_else_rejected(store: Store, tmp_path: Path) -> None:
    sam = store.add_person("Sam")
    store.add_embedding(sam.id, EMBEDDING_MODEL_ID, SAM)
    matcher = Matcher(store.load_embeddings(EMBEDDING_MODEL_ID), THRESHOLD, 0.05)
    with pytest.raises(EnrollmentError, match="already belongs to Sam"):
        enroll(
            name="Not Sam",
            frames=frames(3),
            model=FrameModel(person_script(SAM, 3)),
            store=store,
            matcher=matcher,
            data_path=tmp_path,
            count=3,
            threshold=THRESHOLD,
        )
    assert [p.name for p in store.list_people()] == ["Sam"]


def test_reenrolling_same_person_is_allowed(store: Store, tmp_path: Path) -> None:
    todd = store.add_person("Todd")
    store.add_embedding(todd.id, EMBEDDING_MODEL_ID, TODD)
    matcher = Matcher(store.load_embeddings(EMBEDDING_MODEL_ID), THRESHOLD, 0.05)
    _, saved = enroll(
        name="Todd",
        frames=frames(3),
        model=FrameModel(person_script(TODD, 3)),
        store=store,
        matcher=matcher,
        data_path=tmp_path,
        count=3,
        threshold=THRESHOLD,
    )
    assert saved == 3


def test_enroller_runs_in_background(store: Store, tmp_path: Path) -> None:
    from test_camera import FakeCamera

    from pi_face_greeter.config import CameraConfig, VisionConfig
    from pi_face_greeter.enrollment import Enroller

    script = person_script(TODD, 256)
    images = (np.full((480, 640, 3), i % 256, dtype=np.uint8) for i in itertools.count())
    done = threading.Event()
    with FakeCamera(CameraConfig(fps=30), images) as camera:
        enroller = Enroller(
            camera=camera,
            model=FrameModel(script),
            store=store,
            config=VisionConfig(),
            data_path=tmp_path,
            on_done=done.set,
        )
        assert enroller.start("Todd", count=3, timeout=10)
        assert not enroller.start("Sam")
        assert done.wait(10)
    status = enroller.status
    assert status and not status.running and status.error is None
    assert (status.name, status.saved) == ("Todd", 3)
    assert store.find_person("Todd") is not None


def test_enroller_reports_failure(store: Store, tmp_path: Path) -> None:
    from test_camera import FakeCamera

    from pi_face_greeter.config import CameraConfig, VisionConfig
    from pi_face_greeter.enrollment import Enroller

    images = (np.zeros((480, 640, 3), dtype=np.uint8) for _ in itertools.count())
    with FakeCamera(CameraConfig(fps=30), images) as camera:
        enroller = Enroller(
            camera=camera,
            model=FrameModel([[]]),
            store=store,
            config=VisionConfig(),
            data_path=tmp_path,
        )
        enroller.start("Todd", count=3, timeout=0.5)
        deadline = time.monotonic() + 5
        while (status := enroller.status) and status.running and time.monotonic() < deadline:
            time.sleep(0.05)
    assert status and status.error
