"""Face detection (YuNet), embedding (SFace), identity matching, tracking, and voting."""

from collections import Counter, deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import cv2
import numpy as np
import numpy.typing as npt

from pi_face_greeter.camera import Image, encode_jpeg
from pi_face_greeter.config import VisionConfig
from pi_face_greeter.models import SFACE, YUNET, require_model
from pi_face_greeter.store import Embeddings, Store

Vector = npt.NDArray[np.float32]

EMBEDDING_MODEL_ID = "sface-2021dec"
IOU_MATCH_THRESHOLD = 0.3
NMS_THRESHOLD = 0.3
TOP_K = 50
PHOTO_MARGIN = 0.25


@dataclass(frozen=True)
class Box:
    x: int
    y: int
    w: int
    h: int

    @property
    def area(self) -> int:
        return self.w * self.h

    @property
    def center(self) -> tuple[float, float]:
        return self.x + self.w / 2, self.y + self.h / 2

    def iou(self, other: "Box") -> float:
        left, top = max(self.x, other.x), max(self.y, other.y)
        right = min(self.x + self.w, other.x + other.w)
        bottom = min(self.y + self.h, other.y + other.h)
        overlap = max(0, right - left) * max(0, bottom - top)
        union = self.area + other.area - overlap
        return overlap / union if union else 0.0


@dataclass(frozen=True, eq=False)
class Detection:
    box: Box
    score: float
    raw: npt.NDArray[np.float32]
    """YuNet row: box, five landmarks, score. SFace uses it to align the crop."""


class FaceModel(Protocol):
    def detect(self, image: Image) -> list[Detection]: ...

    def embed(self, image: Image, detection: Detection) -> Vector: ...


def normalize(vector: npt.ArrayLike) -> Vector:
    array = np.asarray(vector, dtype=np.float32).ravel()
    norm = float(np.linalg.norm(array))
    if norm == 0:
        raise ValueError("cannot normalize a zero vector")
    return array / norm


class OpenCVFaceModel:
    """YuNet + SFace from the OpenCV model zoo, running on the CPU."""

    def __init__(self, config: VisionConfig, models_path: Path) -> None:
        self._config = config
        # OpenCV 5 logs a harmless "Targets are not supported by the new graph engine" warning.
        cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_ERROR)
        cv2.setNumThreads(config.threads)
        self._detector = cv2.FaceDetectorYN.create(
            str(require_model(YUNET, models_path)),
            "",
            (320, 320),
            config.detect_score_threshold,
            NMS_THRESHOLD,
            TOP_K,
        )
        self._recognizer = cv2.FaceRecognizerSF.create(str(require_model(SFACE, models_path)), "")
        self._input_size: tuple[int, int] | None = None

    def detect(self, image: Image) -> list[Detection]:
        height, width = image.shape[:2]
        if self._input_size != (width, height):
            self._detector.setInputSize((width, height))
            self._input_size = (width, height)
        _, faces = self._detector.detect(image)
        if faces is None:
            return []
        detections = []
        for row in faces:
            x, y = max(0, int(row[0])), max(0, int(row[1]))
            w = min(int(row[2]), width - x)
            h = min(int(row[3]), height - y)
            if min(w, h) < self._config.min_face_px:
                continue
            detections.append(Detection(Box(x, y, w, h), float(row[14]), row.astype(np.float32)))
        return sorted(detections, key=lambda d: d.box.area, reverse=True)

    def embed(self, image: Image, detection: Detection) -> Vector:
        aligned = self._recognizer.alignCrop(image, detection.raw)
        return normalize(self._recognizer.feature(aligned))


@dataclass(frozen=True)
class Match:
    person_id: int | None
    score: float


class Matcher:
    """Best cosine match per person, with a minimum score and a margin over the runner-up."""

    def __init__(self, embeddings: Embeddings, threshold: float, margin: float) -> None:
        self._threshold = threshold
        self._margin = margin
        self._ids = np.asarray(embeddings.person_ids, dtype=np.int64)
        self._vectors = (
            embeddings.vectors / np.linalg.norm(embeddings.vectors, axis=1, keepdims=True)
            if len(self._ids)
            else embeddings.vectors
        )

    @property
    def people(self) -> int:
        return len(set(self._ids.tolist()))

    def match(self, vector: Vector) -> Match:
        if not len(self._ids):
            return Match(None, 0.0)
        similarities = self._vectors @ vector
        best_per_person: dict[int, float] = {}
        for person_id, score in zip(self._ids.tolist(), similarities.tolist(), strict=True):
            best_per_person[person_id] = max(score, best_per_person.get(person_id, -1.0))
        ranked = sorted(best_per_person.items(), key=lambda item: item[1], reverse=True)
        person_id, score = ranked[0]
        if score < self._threshold:
            return Match(None, score)
        if len(ranked) > 1 and score - ranked[1][1] < self._margin:
            return Match(None, score)
        return Match(person_id, score)


@dataclass(frozen=True)
class Arrived:
    track_id: int
    person_id: int | None
    at: float
    vectors: tuple[Vector, ...] = field(default=(), compare=False)
    """For a stranger: the embeddings seen, so they can be saved once they say their name."""
    photo: bytes | None = field(default=None, compare=False)


@dataclass(frozen=True)
class Left:
    track_id: int
    person_id: int | None
    at: float


VisionEvent = Arrived | Left


@dataclass
class Track:
    id: int
    box: Box
    last_seen: float
    votes: deque[int | None]
    vectors: deque[Vector]
    decided: bool = False
    person_id: int | None = None
    best_score: float = 0.0

    def decide(self, required: int) -> bool:
        """Settle the identity once enough votes in the window agree."""
        counts = Counter(self.votes)
        people = [(n, pid) for pid, n in counts.items() if pid is not None and n >= required]
        if people:
            self.decided, self.person_id = True, max(people)[1]
        elif len(self.votes) == self.votes.maxlen and counts[None] >= required:
            self.decided, self.person_id = True, None
        return self.decided


@dataclass(frozen=True)
class TrackedFace:
    track_id: int
    box: Box
    decided: bool
    person_id: int | None


@dataclass(frozen=True)
class VisionResult:
    faces: list[TrackedFace]
    events: list[VisionEvent]
    frame_size: tuple[int, int]


@dataclass
class VisionPipeline:
    model: FaceModel
    matcher: Matcher
    config: VisionConfig
    _tracks: dict[int, Track] = field(default_factory=dict)
    _next_id: int = 0

    def process(self, image: Image, now: float) -> VisionResult:
        detections = self.model.detect(image)
        events: list[VisionEvent] = []
        for track, detection in self._associate(detections, now):
            if track.decided:
                continue
            vector = self.model.embed(image, detection)
            match = self.matcher.match(vector)
            track.votes.append(match.person_id)
            track.vectors.append(vector)
            track.best_score = max(track.best_score, match.score)
            if track.decide(self.config.vote_required):
                events.append(self._arrived(track, image, detection, now))
        events.extend(self._expire(now))
        faces = [
            TrackedFace(t.id, t.box, t.decided, t.person_id)
            for t in self._tracks.values()
            if t.last_seen == now
        ]
        height, width = image.shape[:2]
        return VisionResult(faces, events, (width, height))

    @staticmethod
    def _arrived(track: Track, image: Image, detection: Detection, now: float) -> Arrived:
        if track.person_id is not None:
            return Arrived(track.id, track.person_id, now)
        strangers = [v for v, pid in zip(track.vectors, track.votes, strict=True) if pid is None]
        return Arrived(track.id, None, now, tuple(strangers), face_jpeg(image, detection.box))

    def _associate(self, detections: list[Detection], now: float) -> list[tuple[Track, Detection]]:
        pairs = sorted(
            (
                (track.box.iou(det.box), track_id, index)
                for track_id, track in self._tracks.items()
                for index, det in enumerate(detections)
            ),
            reverse=True,
        )
        used_tracks: set[int] = set()
        used_detections: set[int] = set()
        matched: list[tuple[Track, Detection]] = []
        for iou, track_id, index in pairs:
            if iou < IOU_MATCH_THRESHOLD:
                break
            if track_id in used_tracks or index in used_detections:
                continue
            used_tracks.add(track_id)
            used_detections.add(index)
            track = self._tracks[track_id]
            track.box, track.last_seen = detections[index].box, now
            matched.append((track, detections[index]))
        for index, det in enumerate(detections):
            if index in used_detections:
                continue
            window = self.config.vote_window
            track = Track(self._next_id, det.box, now, deque(maxlen=window), deque(maxlen=window))
            self._tracks[track.id] = track
            self._next_id += 1
            matched.append((track, det))
        return matched

    def _expire(self, now: float) -> list[VisionEvent]:
        gone = [
            t for t in self._tracks.values() if now - t.last_seen > self.config.track_lost_seconds
        ]
        for track in gone:
            del self._tracks[track.id]
        return [Left(t.id, t.person_id, now) for t in gone if t.decided]

    def reset_matcher(self, matcher: Matcher) -> None:
        """Swap in fresh embeddings (after enrollment) and re-decide every visible face."""
        self.matcher = matcher
        for track in self._tracks.values():
            track.votes.clear()
            track.vectors.clear()
            track.decided, track.person_id, track.best_score = False, None, 0.0


def build_matcher(store: Store, config: VisionConfig) -> Matcher:
    return Matcher(
        store.load_embeddings(EMBEDDING_MODEL_ID), config.match_threshold, config.match_margin
    )


def face_jpeg(image: Image, box: Box, margin: float = PHOTO_MARGIN) -> bytes:
    height, width = image.shape[:2]
    pad_w, pad_h = int(box.w * margin), int(box.h * margin)
    top, left = max(0, box.y - pad_h), max(0, box.x - pad_w)
    bottom, right = min(height, box.y + box.h + pad_h), min(width, box.x + box.w + pad_w)
    return encode_jpeg(image[top:bottom, left:right], quality=90)
