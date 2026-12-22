import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

from pi_face_greeter.cli import use_office_time
from pi_face_greeter.config import OfficeConfig, StreetAddress, load_config
from pi_face_greeter.geocode import Place
from pi_face_greeter.settings import SettingsError, SettingsFile


@pytest.fixture
def root(tmp_path: Path) -> Path:
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "config.yaml").write_text(
        "# hand-written\nbrain:\n  assistant_name: Freyja\nwake:\n  threshold: 0.6\n"
    )
    return tmp_path


def test_changes_are_saved_apart_from_config_yaml_and_loaded_on_top(root: Path) -> None:
    settings = SettingsFile(load_config(root))
    described = settings.update({"wake.threshold": 0.8, "weather.units": "celsius"})
    assert described["values"]["wake.threshold"] == 0.8
    assert described["values"]["brain.assistant_name"] == "Freyja"
    assert described["restart_needed"] is True
    assert yaml.safe_load((root / "data" / "settings.yaml").read_text()) == {
        "wake": {"threshold": 0.8},
        "weather": {"units": "celsius"},
    }
    assert "# hand-written" in (root / "config" / "config.yaml").read_text()
    reloaded = load_config(root)
    assert reloaded.wake.threshold == 0.8 and reloaded.weather.units == "celsius"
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


def test_office_location_is_saved_and_cleared(root: Path) -> None:
    settings = SettingsFile(load_config(root))
    address = StreetAddress(street="1 Main St", city="Springfield", state="IL", zip_code="62701")
    settings.set_office(address, Place(38.9, -77.0, "street", "America/New_York"))
    assert settings.effective().office.located and settings.describe()["restart_needed"]
    office = load_config(root).office
    assert office.address == address and office.timezone == "America/New_York"
    settings.set_office(None, None)
    assert not settings.effective().office.located


def test_her_time_is_the_offices_whatever_the_computer_is_set_to(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TZ", "Europe/London")
    time.tzset()
    config = load_config(root)
    afternoon = datetime(2026, 12, 22, 20, 14, tzinfo=UTC)
    use_office_time(config)
    assert afternoon.astimezone().hour == 20
    office = OfficeConfig(timezone="America/New_York")
    try:
        use_office_time(config.model_copy(update={"office": office}))
        assert afternoon.astimezone().hour == 15
    finally:
        monkeypatch.undo()
        time.tzset()
    with pytest.raises(ValueError, match="unknown time zone"):
        OfficeConfig(timezone="Mars/Base")
