import hashlib
import io
from pathlib import Path
from typing import Any

import pytest

from pi_face_greeter import models
from pi_face_greeter.models import ModelError, ModelFile, ensure_model, is_valid, require_model

PAYLOAD = b"onnx-bytes"
MODEL = ModelFile(
    filename="tiny.onnx",
    url="https://example.invalid/tiny.onnx",
    sha256=hashlib.sha256(PAYLOAD).hexdigest(),
    size=len(PAYLOAD),
)


class FakeServer:
    def __init__(self) -> None:
        self.payload = PAYLOAD
        self.calls: list[str] = []

    def urlopen(self, url: str, timeout: float) -> Any:
        self.calls.append(url)
        return io.BytesIO(self.payload)


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> FakeServer:
    fake = FakeServer()
    monkeypatch.setattr(models.urllib.request, "urlopen", fake.urlopen)
    return fake


def test_downloads_and_verifies(tmp_path: Path, server: FakeServer) -> None:
    path = ensure_model(MODEL, tmp_path / "models")
    assert path.read_bytes() == PAYLOAD
    assert server.calls == [MODEL.url]
    assert is_valid(MODEL, tmp_path / "models")


def test_valid_file_is_not_downloaded_again(tmp_path: Path, server: FakeServer) -> None:
    ensure_model(MODEL, tmp_path)
    ensure_model(MODEL, tmp_path)
    assert len(server.calls) == 1


def test_corrupt_file_is_replaced(tmp_path: Path, server: FakeServer) -> None:
    (tmp_path / MODEL.filename).write_bytes(b"x" * MODEL.size)
    assert ensure_model(MODEL, tmp_path).read_bytes() == PAYLOAD
    assert len(server.calls) == 1


def test_checksum_mismatch_leaves_nothing(tmp_path: Path, server: FakeServer) -> None:
    server.payload = b"tampered!!"
    with pytest.raises(ModelError, match="checksum mismatch"):
        ensure_model(MODEL, tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_network_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(url: str, timeout: float) -> Any:
        raise OSError("no route")

    monkeypatch.setattr(models.urllib.request, "urlopen", broken)
    with pytest.raises(ModelError, match=r"download of tiny\.onnx failed"):
        ensure_model(MODEL, tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_require_model(tmp_path: Path) -> None:
    with pytest.raises(ModelError, match="pgf download-models"):
        require_model(MODEL, tmp_path)
    (tmp_path / MODEL.filename).write_bytes(PAYLOAD)
    assert require_model(MODEL, tmp_path) == tmp_path / MODEL.filename
