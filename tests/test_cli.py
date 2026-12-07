import io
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


def test_people_and_forget(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from pi_face_greeter.enrollment import photo_path
    from pi_face_greeter.store import DB_FILENAME, Store

    assert run(["people"]) == 0
    assert "Nobody enrolled yet" in capsys.readouterr().out

    with Store.open(project / "data" / DB_FILENAME) as store:
        person = store.add_person("Todd")
    photo = photo_path(project / "data", person.id)
    photo.parent.mkdir(parents=True)
    photo.write_bytes(b"jpeg")

    assert run(["people"]) == 0
    assert "Todd" in capsys.readouterr().out
    assert run(["forget", "todd"]) == 0
    assert not photo.exists()
    assert run(["forget", "Todd"]) == 1
    assert "Nobody named" in capsys.readouterr().err


def test_chat_offline(
    project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from pi_face_greeter.store import DB_FILENAME, Store

    with Store.open(project / "data" / DB_FILENAME) as store:
        store.add_person("Todd")
    monkeypatch.setattr("sys.stdin", io.StringIO("hello\n"))
    assert run(["chat", "--as", "todd"]) == 0
    out = capsys.readouterr().out
    assert "not set" in out
    assert "Freyja: Hi Todd! How's your day going?" in out
    assert "can't reach my brain" in out
    assert run(["chat", "--as", "Nobody"]) == 1
