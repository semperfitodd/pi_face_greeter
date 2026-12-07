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

ALL_MODELS = (YUNET, SFACE)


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
