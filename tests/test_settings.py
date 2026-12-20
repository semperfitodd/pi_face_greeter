from pathlib import Path

import pytest
import yaml

from pi_face_greeter.config import load_config
from pi_face_greeter.settings import SettingsError, SettingsFile


@pytest.fixture
def root(tmp_path: Path) -> Path:
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "config.yaml").write_text(
        "# hand-written\nbrain:\n  owner_name: Todd\nwake:\n  threshold: 0.6\n"
    )
    return tmp_path


def test_changes_are_saved_apart_from_config_yaml_and_loaded_on_top(root: Path) -> None:
    settings = SettingsFile(load_config(root))
    described = settings.update({"wake.threshold": 0.8, "weather.latitude": 38.9})
    assert described["values"]["wake.threshold"] == 0.8
    assert described["values"]["brain.owner_name"] == "Todd"
    assert described["restart_needed"] is True
    assert yaml.safe_load((root / "data" / "settings.yaml").read_text()) == {
        "wake": {"threshold": 0.8},
        "weather": {"latitude": 38.9},
    }
    assert "# hand-written" in (root / "config" / "config.yaml").read_text()
    reloaded = load_config(root)
    assert reloaded.wake.threshold == 0.8 and reloaded.brain.owner_name == "Todd"
    assert SettingsFile(reloaded).describe()["restart_needed"] is False


def test_bad_changes_are_refused_and_nothing_is_written(root: Path) -> None:
    settings = SettingsFile(load_config(root))
    for changes in (
        {"wake.threshold": 1.5},
        {"secrets.admin_pin": "1"},
        {"brain.assistant_name": ""},
        {"audio_out.voice": "en_US-nobody-medium"},
    ):
        with pytest.raises(SettingsError):
            settings.update(changes)
    assert not (root / "data" / "settings.yaml").exists()


def test_optional_settings_can_be_cleared(root: Path) -> None:
    settings = SettingsFile(load_config(root))
    assert settings.update({"brain.owner_name": ""})["values"]["brain.owner_name"] is None
