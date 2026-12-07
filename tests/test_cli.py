from pathlib import Path

import pytest

from pi_face_greeter import __version__
from pi_face_greeter.cli import main


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("PGF_ROOT", str(tmp_path))
    for name in ("ANTHROPIC_API_KEY", "ADMIN_PIN"):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / "config").mkdir()
    return tmp_path


def run(argv: list[str]) -> int:
    with pytest.raises(SystemExit) as exc:
        main(argv)
    assert isinstance(exc.value.code, int)
    return exc.value.code


def test_version_flag(capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["--version"]) == 0
    assert __version__ in capsys.readouterr().out


def test_config_prints_effective_config(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (project / ".env").write_text("ANTHROPIC_API_KEY=sk-secret\n")
    assert run(["config"]) == 0
    out = capsys.readouterr().out
    assert "model: claude-haiku-5-5" in out
    assert "anthropic_api_key: set" in out
    assert "sk-secret" not in out


def test_config_reports_errors(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (project / "config" / "config.yaml").write_text("camera:\n  fps: 0\n")
    assert run(["config"]) == 2
    assert "camera.fps" in capsys.readouterr().err
