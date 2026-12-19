"""Model files fetched once into data/models and verified by SHA-256."""

import hashlib
import logging
import shutil
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

OPENCV_ZOO = "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models"
CHUNK_BYTES = 1 << 20


class ModelError(Exception):
    pass


@dataclass(frozen=True)
class ModelFile:
    filename: str
    url: str
    sha256: str
    size: int


YUNET = ModelFile(
    filename="face_detection_yunet_2023mar.onnx",
    url=f"{OPENCV_ZOO}/face_detection_yunet/face_detection_yunet_2023mar.onnx",
    sha256="8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
    size=232_589,
)

SFACE = ModelFile(
    filename="face_recognition_sface_2021dec.onnx",
    url=f"{OPENCV_ZOO}/face_recognition_sface/face_recognition_sface_2021dec.onnx",
    sha256="0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79",
    size=38_696_353,
)

PIPER_VOICES_REVISION = "b9110752e0ab85cfcf6fc4606b9a08df4c5c1c25"
PIPER_VOICES = f"https://huggingface.co/rhasspy/piper-voices/resolve/{PIPER_VOICES_REVISION}"


@dataclass(frozen=True)
class Voice:
    name: str
    model: ModelFile
    config: ModelFile


VOICES = {
    "en_US-amy-medium": Voice(
        name="en_US-amy-medium",
        model=ModelFile(
            filename="en_US-amy-medium.onnx",
            url=f"{PIPER_VOICES}/en/en_US/amy/medium/en_US-amy-medium.onnx",
            sha256="cf9ccdec59f05adee47173f6fb4d89e8b0c5f30c178748d2572fe4efd1d2724c",
            size=63_221_984,
        ),
        config=ModelFile(
            filename="en_US-amy-medium.onnx.json",
            url=f"{PIPER_VOICES}/en/en_US/amy/medium/en_US-amy-medium.onnx.json",
            sha256="27490c2197e3e7b566b051fc0b1dae21200e72b44c209731419effdbbe0789e5",
            size=6_289,
        ),
    ),
    "en_US-lessac-medium": Voice(
        name="en_US-lessac-medium",
        model=ModelFile(
            filename="en_US-lessac-medium.onnx",
            url=f"{PIPER_VOICES}/en/en_US/lessac/medium/en_US-lessac-medium.onnx",
            sha256="5efe09e69902187827af646e1a6e9d269dee769f9877d17b16b1b46eeaaf019f",
            size=63_201_294,
        ),
        config=ModelFile(
            filename="en_US-lessac-medium.onnx.json",
            url=f"{PIPER_VOICES}/en/en_US/lessac/medium/en_US-lessac-medium.onnx.json",
            sha256="efe19c417bed055f2d69908248c6ba650fa135bc868b0e6abb3da181dab690a0",
            size=4_885,
        ),
    ),
    "en_US-lessac-high": Voice(
        name="en_US-lessac-high",
        model=ModelFile(
            filename="en_US-lessac-high.onnx",
            url=f"{PIPER_VOICES}/en/en_US/lessac/high/en_US-lessac-high.onnx",
            sha256="4cabf7c3a638017137f34a1516522032d4fe3f38228a843cc9b764ddcbcd9e09",
            size=113_895_201,
        ),
        config=ModelFile(
            filename="en_US-lessac-high.onnx.json",
            url=f"{PIPER_VOICES}/en/en_US/lessac/high/en_US-lessac-high.onnx.json",
            sha256="db42b97d9859f257bc1561b8ed980e7fb2398402050a74ddd6cbec931a92412f",
            size=4_883,
        ),
    ),
}

OPENWAKEWORD = "https://github.com/dscripka/openWakeWord/releases/download/v0.5.1"
MELSPECTROGRAM = ModelFile(
    filename="melspectrogram.onnx",
    url=f"{OPENWAKEWORD}/melspectrogram.onnx",
    sha256="ba2b0e0f8b7b875369a2c89cb13360ff53bac436f2895cced9f479fa65eb176f",
    size=1_087_958,
)
SPEECH_EMBEDDING = ModelFile(
    filename="embedding_model.onnx",
    url=f"{OPENWAKEWORD}/embedding_model.onnx",
    sha256="70d164290c1d095d1d4ee149bc5e00543250a7316b59f31d056cff7bd3075c1f",
    size=1_326_578,
)
WAKE_WORDS = {
    "hey_jarvis": ModelFile(
        filename="hey_jarvis_v0.1.onnx",
        url=f"{OPENWAKEWORD}/hey_jarvis_v0.1.onnx",
        sha256="94a13cfe60075b132f6a472e7e462e8123ee70861bc3fb58434a73712ee0d2cb",
        size=1_271_370,
    ),
}
"""Stock models; a custom one (e.g. hey_freyja.onnx) is a file you put in data/models."""

FACE_MODELS = (YUNET, SFACE)
WAKE_FEATURES = (MELSPECTROGRAM, SPEECH_EMBEDDING)


def voice(name: str) -> Voice:
    if name not in VOICES:
        raise ModelError(f"unknown voice {name!r}; known voices: {', '.join(sorted(VOICES))}")
    return VOICES[name]


def required_models(voice_name: str, wake_word: str | None) -> tuple[ModelFile, ...]:
    selected = voice(voice_name)
    stock_wake = (WAKE_WORDS[wake_word],) if wake_word in WAKE_WORDS else ()
    return (*FACE_MODELS, selected.model, selected.config, *WAKE_FEATURES, *stock_wake)


def models_dir(data_path: Path) -> Path:
    return data_path / "models"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def is_valid(model: ModelFile, directory: Path) -> bool:
    path = directory / model.filename
    return path.is_file() and path.stat().st_size == model.size and _sha256(path) == model.sha256


def ensure_model(model: ModelFile, directory: Path) -> Path:
    """Return the local path, downloading and verifying the file if it is missing or corrupt."""
    path = directory / model.filename
    if is_valid(model, directory):
        return path
    directory.mkdir(parents=True, exist_ok=True)
    logger.info("Downloading %s (%.1f MB)", model.filename, model.size / 1e6)
    with tempfile.NamedTemporaryFile(dir=directory, delete=False) as tmp:
        tmp_path = Path(tmp.name)
        try:
            with urllib.request.urlopen(model.url, timeout=60) as response:
                shutil.copyfileobj(response, tmp, CHUNK_BYTES)
        except Exception as exc:
            tmp_path.unlink(missing_ok=True)
            raise ModelError(f"download of {model.filename} failed: {exc}") from exc
    actual = _sha256(tmp_path)
    if actual != model.sha256:
        tmp_path.unlink(missing_ok=True)
        raise ModelError(f"{model.filename} checksum mismatch: got {actual}")
    tmp_path.replace(path)
    return path


def require_model(model: ModelFile, directory: Path) -> Path:
    """Return the local path without downloading; fail with a hint if it is missing."""
    path = directory / model.filename
    if not path.is_file():
        raise ModelError(f"{path} is missing; run `pgf download-models`")
    return path
