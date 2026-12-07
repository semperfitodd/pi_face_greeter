from pathlib import Path

import numpy as np
import pytest

from pi_face_greeter.camera import Image
from pi_face_greeter.config import VisionConfig
from pi_face_greeter.models import FACE_MODELS, is_valid
from pi_face_greeter.store import Embeddings
from pi_face_greeter.vision import (
    Arrived,
    Box,
    Detection,
    Left,
    Matcher,
    OpenCVFaceModel,
    Vector,
    VisionPipeline,
    normalize,
)

REPO_MODELS = Path(__file__).resolve().parents[1] / "data" / "models"
TODD, SAM = 1, 2
CONFIG = VisionConfig(vote_window=4, vote_required=3, track_lost_seconds=1.0)


def vec(*values: float) -> Vector:
    return normalize(values)


def embeddings(*rows: tuple[int, Vector]) -> Embeddings:
    return Embeddings(tuple(pid for pid, _ in rows), np.stack([v for _, v in rows]))


def detection(x: int, y: int = 50, size: int = 100) -> Detection:
    return Detection(Box(x, y, size, size), 0.9, np.zeros(15, dtype=np.float32))


class ScriptedModel:
    """Each frame: a list of (detection, embedding) pairs."""

    def __init__(self) -> None:
        self.frame: list[tuple[Detection, Vector]] = []
        self.embed_calls = 0

    def detect(self, image: Image) -> list[Detection]:
        return [d for d, _ in self.frame]

    def embed(self, image: Image, det: Detection) -> Vector:
        self.embed_calls += 1
        return next(v for d, v in self.frame if d is det)


IMAGE = np.zeros((480, 640, 3), dtype=np.uint8)
TODD_VEC = vec(1, 0, 0)
SAM_VEC = vec(0, 1, 0)
STRANGER = vec(0, 0, 1)


@pytest.fixture
def model() -> ScriptedModel:
    return ScriptedModel()


@pytest.fixture
def pipeline(model: ScriptedModel) -> VisionPipeline:
    matcher = Matcher(embeddings((TODD, TODD_VEC), (SAM, SAM_VEC)), 0.36, 0.05)
    return VisionPipeline(model, matcher, CONFIG)


def run(pipeline: VisionPipeline, model: ScriptedModel, frames: list[list], start: float = 0.0):
    events = []
    for i, frame in enumerate(frames):
        model.frame = frame
        events.extend(pipeline.process(IMAGE, start + i * 0.1).events)
    return events


def test_box_geometry() -> None:
    a, b = Box(0, 0, 10, 10), Box(5, 0, 10, 10)
    assert a.area == 100
    assert a.center == (5.0, 5.0)
    assert a.iou(b) == pytest.approx(50 / 150)
    assert a.iou(Box(20, 20, 5, 5)) == 0.0
    assert Box(0, 0, 0, 0).iou(Box(0, 0, 0, 0)) == 0.0


def test_normalize() -> None:
    assert np.linalg.norm(normalize([3, 4])) == pytest.approx(1.0)
    with pytest.raises(ValueError):
        normalize([0, 0])


def test_matcher_picks_best_person() -> None:
    matcher = Matcher(embeddings((TODD, TODD_VEC), (TODD, vec(1, 0.2, 0)), (SAM, SAM_VEC)), 0.36, 0)
    assert matcher.people == 2
    match = matcher.match(vec(1, 0.1, 0))
    assert match.person_id == TODD
    assert match.score > 0.99


def test_matcher_threshold_and_margin() -> None:
    matcher = Matcher(embeddings((TODD, TODD_VEC), (SAM, SAM_VEC)), 0.5, 0.05)
    assert matcher.match(STRANGER).person_id is None
    ambiguous = matcher.match(vec(1, 1, 0))
    assert ambiguous.person_id is None
    assert ambiguous.score > 0.5


def test_matcher_normalizes_stored_vectors() -> None:
    raw = Embeddings((TODD,), np.array([[10.0, 0.0, 0.0]], dtype=np.float32))
    assert Matcher(raw, 0.36, 0).match(TODD_VEC).score == pytest.approx(1.0)


def test_empty_matcher() -> None:
    matcher = Matcher(Embeddings((), np.empty((0, 0), dtype=np.float32)), 0.36, 0.05)
    assert matcher.people == 0
    assert matcher.match(TODD_VEC).person_id is None


def test_known_person_arrives_once_then_leaves(
    pipeline: VisionPipeline, model: ScriptedModel
) -> None:
    walking = [[(detection(100 + 5 * i), TODD_VEC)] for i in range(6)]
    events = run(pipeline, model, walking)
    assert [type(e) for e in events] == [Arrived]
    assert events[0].person_id == TODD
    assert model.embed_calls == 3
    assert run(pipeline, model, [[]] * 15, start=0.6) == [Left(0, TODD, pytest.approx(1.6))]


def test_unknown_person_needs_full_window(pipeline: VisionPipeline, model: ScriptedModel) -> None:
    events = run(pipeline, model, [[(detection(100), STRANGER)]] * 4)
    assert [(type(e), e.person_id) for e in events] == [(Arrived, None)]
    assert run(pipeline, model, [[(detection(100), STRANGER)]] * 3) == []


def test_noisy_votes_still_decide(pipeline: VisionPipeline, model: ScriptedModel) -> None:
    frames = [[(detection(100), v)] for v in (TODD_VEC, STRANGER, TODD_VEC, TODD_VEC)]
    events = run(pipeline, model, frames)
    assert [(type(e), e.person_id) for e in events] == [(Arrived, TODD)]


def test_two_people_tracked_separately(pipeline: VisionPipeline, model: ScriptedModel) -> None:
    frames = [[(detection(50), TODD_VEC), (detection(400), SAM_VEC)]] * 3
    events = run(pipeline, model, frames)
    assert sorted(e.person_id for e in events if isinstance(e, Arrived)) == [TODD, SAM]
    model.frame = frames[0]
    faces = pipeline.process(IMAGE, 0.3).faces
    assert {f.person_id for f in faces} == {TODD, SAM}
    assert all(f.decided for f in faces)


def test_jump_creates_new_track(pipeline: VisionPipeline, model: ScriptedModel) -> None:
    run(pipeline, model, [[(detection(50), TODD_VEC)], [(detection(450), TODD_VEC)]])
    model.frame = [(detection(450), TODD_VEC)]
    assert [f.track_id for f in pipeline.process(IMAGE, 0.2).faces] == [1]


def test_short_gap_keeps_track(pipeline: VisionPipeline, model: ScriptedModel) -> None:
    frames = [[(detection(100), TODD_VEC)]] * 3 + [[]] * 5 + [[(detection(100), TODD_VEC)]]
    events = run(pipeline, model, frames)
    assert [type(e) for e in events] == [Arrived]


def test_reset_matcher_redecides(pipeline: VisionPipeline, model: ScriptedModel) -> None:
    run(pipeline, model, [[(detection(100), STRANGER)]] * 4)
    pipeline.reset_matcher(Matcher(embeddings((SAM, STRANGER)), 0.36, 0.05))
    events = run(pipeline, model, [[(detection(100), STRANGER)]] * 3, start=1.0)
    assert [(type(e), e.person_id) for e in events] == [(Arrived, SAM)]


def test_frame_size_reported(pipeline: VisionPipeline, model: ScriptedModel) -> None:
    assert pipeline.process(IMAGE, 0.0).frame_size == (640, 480)


models_present = pytest.mark.skipif(
    not all(is_valid(m, REPO_MODELS) for m in FACE_MODELS),
    reason="run `pgf download-models` first",
)


@models_present
def test_real_models_load_and_run() -> None:
    real = OpenCVFaceModel(VisionConfig(), REPO_MODELS)
    assert real.detect(IMAGE) == []
    raw = np.array(
        [200, 100, 160, 200, 250, 180, 310, 180, 280, 220, 255, 260, 305, 260, 0.99],
        dtype=np.float32,
    )
    noise = np.random.default_rng(0).integers(0, 255, IMAGE.shape, dtype=np.uint8)
    vector = real.embed(noise, Detection(Box(200, 100, 160, 200), 0.99, raw))
    assert vector.shape == (128,)
    assert np.linalg.norm(vector) == pytest.approx(1.0, abs=1e-5)
