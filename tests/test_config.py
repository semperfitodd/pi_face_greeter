from pathlib import Path

import pytest
import yaml

from pi_face_greeter.config import ConfigError, Secrets, load_config

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in [*(field.upper() for field in Secrets.model_fields), "PGF_ROOT"]:
        monkeypatch.delenv(name, raising=False)


def write_config(root: Path, data: object) -> None:
    (root / "config").mkdir(exist_ok=True)
    (root / "config" / "config.yaml").write_text(yaml.safe_dump(data))


def test_defaults_without_files(tmp_path: Path) -> None:
    config = load_config(tmp_path)
    assert config.root == tmp_path.resolve()
    assert config.camera.backend == "auto"
    assert config.brain.model == "claude-haiku-5-5"
    assert config.secrets.anthropic_api_key is None


def test_yaml_overrides_defaults(tmp_path: Path) -> None:
    write_config(tmp_path, {"camera": {"width": 1280}, "brain": {"effort": "medium"}})
    config = load_config(tmp_path)
    assert config.camera.width == 1280
    assert config.camera.height == 480
    assert config.brain.effort == "medium"


def test_example_file_matches_defaults(tmp_path: Path) -> None:
    (tmp_path / "config").mkdir()
    example = (REPO_ROOT / "config" / "config.yaml.example").read_text()
    (tmp_path / "config" / "config.yaml").write_text(example)
    from_example = load_config(tmp_path).public_dict()
    (tmp_path / "config" / "config.yaml").unlink()
    assert from_example == load_config(tmp_path).public_dict()


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ({"camera": {"widht": 1280}}, "camera.widht: Extra inputs are not permitted"),
        ({"camera": {"fps": 0}}, "camera.fps: Input should be greater than or equal to 1"),
        ({"brain": {"effort": "huge"}}, "brain.effort:"),
        ({"vision": {"vote_required": 9}}, "vote_required must be <= vote_window"),
        ({"cameras": {}}, "cameras: Extra inputs are not permitted"),
    ],
)
def test_invalid_values_name_the_field(tmp_path: Path, data: object, expected: str) -> None:
    write_config(tmp_path, data)
    with pytest.raises(ConfigError, match="invalid configuration") as exc:
        load_config(tmp_path)
    assert expected in str(exc.value)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("camera: [", "invalid YAML"),
        ("- a\n- b\n", "top level must be a mapping"),
        ("root: /tmp\n", "reserved keys not allowed: root"),
    ],
)
def test_malformed_yaml(tmp_path: Path, text: str, expected: str) -> None:
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "config.yaml").write_text(text)
    with pytest.raises(ConfigError, match=expected):
        load_config(tmp_path)


def test_empty_yaml_uses_defaults(tmp_path: Path) -> None:
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "config.yaml").write_text("")
    assert load_config(tmp_path).web.port == 8000


def test_secrets_from_env_file(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("ANTHROPIC_API_KEY=sk-test\nADMIN_PIN=1234\n")
    config = load_config(tmp_path)
    assert config.secrets.anthropic_api_key is not None
    assert config.secrets.anthropic_api_key.get_secret_value() == "sk-test"


def test_environment_overrides_env_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / ".env").write_text("ADMIN_PIN=1234\n")
    monkeypatch.setenv("ADMIN_PIN", "9999")
    pin = load_config(tmp_path).secrets.admin_pin
    assert pin is not None
    assert pin.get_secret_value() == "9999"


def test_public_dict_hides_secret_values(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("ANTHROPIC_API_KEY=sk-test\n")
    public = load_config(tmp_path).public_dict()
    assert public["secrets"]["anthropic_api_key"] == "set"
    assert set(public["secrets"].values()) == {"set", "not set"}
    assert "sk-test" not in str(public)


def test_data_path(tmp_path: Path) -> None:
    assert load_config(tmp_path).data_path == tmp_path.resolve() / "data"
    write_config(tmp_path, {"data_dir": "/srv/pgf"})
    assert load_config(tmp_path).data_path == Path("/srv/pgf")


def test_root_from_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PGF_ROOT", str(tmp_path))
    assert load_config().root == tmp_path.resolve()
