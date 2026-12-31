import os
from pathlib import Path
from typing import Annotated, Any, Literal, Self
from zoneinfo import ZoneInfo

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StringConstraints,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

CONFIG_RELATIVE_PATH = Path("config") / "config.yaml"
SETTINGS_FILENAME = "settings.yaml"
ENV_FILENAME = ".env"
RESERVED_KEYS = frozenset({"root", "secrets"})


class ConfigError(Exception):
    pass


class Section(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class CameraConfig(Section):
    backend: Literal["auto", "picamera2", "opencv"] = "auto"
    device_index: int = Field(0, ge=0)
    width: int = Field(640, ge=160)
    height: int = Field(480, ge=120)
    fps: int = Field(15, ge=1, le=60)


class VisionConfig(Section):
    detect_score_threshold: float = Field(0.8, gt=0, lt=1)
    match_threshold: float = Field(0.36, gt=0, lt=1)
    match_margin: float = Field(0.05, ge=0, lt=1)
    min_face_px: int = Field(60, ge=20)
    vote_window: int = Field(8, ge=1)
    vote_required: int = Field(5, ge=1)
    track_lost_seconds: float = Field(1.5, gt=0)
    process_fps: float = Field(5.0, gt=0)
    threads: int = Field(1, ge=1)

    @model_validator(mode="after")
    def _vote_required_fits_window(self) -> Self:
        if self.vote_required > self.vote_window:
            raise ValueError("vote_required must be <= vote_window")
        return self


class AudioOutConfig(Section):
    device: str | None = None
    voice: str = "en_US-amy-medium"
    """Also en_US-lessac-medium, or en_US-lessac-high (about 3 s per sentence on the Pi)."""
    length_scale: float = Field(1.0, ge=0.5, le=2.0)
    pronunciations: dict[str, str] = Field(default_factory=lambda: {"Freyja": "Frayya"})
    """Whole words respelled for the voice only; the screen still shows the real spelling."""


class AudioInConfig(Section):
    device: str | None = None
    stt_model: Literal["tiny", "small", "medium"] = "small"
    vad_threshold: float | None = Field(None, gt=0, lt=1)
    start_timeout_seconds: float = Field(6.0, gt=0)
    max_utterance_seconds: float = Field(15.0, gt=0)
    interrupt_by_voice: bool = True
    """Talking over the robot cuts it off; needs a speakerphone that cancels its own echo."""


class WakeConfig(Section):
    model: str | None = "hey_jarvis"
    """A stock name (hey_jarvis) or an .onnx file in data/models; null turns the wake word off."""
    threshold: float = Field(0.7, gt=0, lt=1)
    patience: int = Field(3, ge=1)
    """Scores in a row (80 ms each) that must reach the threshold; noises rarely last that long."""
    cooldown_seconds: float = Field(2.0, ge=0)
    confirm: bool = True
    """Double-check each hit with speech recognition, so room noise can't wake the robot."""


class BrainConfig(Section):
    assistant_name: str = Field("Freyja", min_length=1)
    model: str = "claude-haiku-5-5"
    effort: Literal["low", "medium", "high", "xhigh", "max"] = "low"
    max_tokens: int = Field(1024, ge=64)
    timeout_seconds: float = Field(15.0, gt=0)
    greeting_timeout_seconds: float = Field(4.0, gt=0)
    max_turns: int = Field(12, ge=1)


class GreeterConfig(Section):
    cooldown_seconds: int = Field(1800, ge=0)
    presence_grace_seconds: float = Field(8.0, gt=0)


class WebConfig(Section):
    host: str = "0.0.0.0"
    port: int = Field(8000, ge=1, le=65535)


class LoggingConfig(Section):
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"


AddressLine = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class StreetAddress(Section):
    street: AddressLine
    city: AddressLine
    state: AddressLine
    zip_code: AddressLine

    def __str__(self) -> str:
        return f"{self.street}, {self.city}, {self.state} {self.zip_code}"


class OfficeConfig(Section):
    address: StreetAddress | None = None
    """Set from the admin page, which also looks up its coordinates for the weather."""
    latitude: float | None = Field(None, ge=-90, le=90)
    longitude: float | None = Field(None, ge=-180, le=180)
    precision: Literal["address", "street", "area"] | None = None
    """How closely the map matched: the house, its street, or just the town and ZIP."""
    timezone: str | None = None
    """Looked up with the address, e.g. America/New_York. Without it, the computer's own zone."""

    @field_validator("timezone")
    @classmethod
    def _known_zone(cls, name: str | None) -> str | None:
        if name is not None:
            try:
                ZoneInfo(name)
            except (KeyError, OSError) as exc:
                raise ValueError(f"unknown time zone {name!r}") from exc
        return name

    @property
    def located(self) -> bool:
        return self.latitude is not None and self.longitude is not None


class WeatherConfig(Section):
    units: Literal["fahrenheit", "celsius"] = "fahrenheit"


class CalendarConfig(Section):
    calendar_id: str = "primary"
    auth_port: int = Field(8765, ge=1024, le=65535)


class Secrets(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", frozen=True)

    anthropic_api_key: SecretStr | None = None
    admin_pin: SecretStr | None = None
    google_client_id: SecretStr | None = None
    google_client_secret: SecretStr | None = None
    google_refresh_token: SecretStr | None = None


class Config(Section):
    root: Path
    secrets: Secrets
    data_dir: Path = Path("data")
    camera: CameraConfig = CameraConfig()
    vision: VisionConfig = VisionConfig()
    audio_out: AudioOutConfig = AudioOutConfig()
    audio_in: AudioInConfig = AudioInConfig()
    wake: WakeConfig = WakeConfig()
    brain: BrainConfig = BrainConfig()
    greeter: GreeterConfig = GreeterConfig()
    office: OfficeConfig = OfficeConfig()
    weather: WeatherConfig = WeatherConfig()
    calendar: CalendarConfig = CalendarConfig()
    web: WebConfig = WebConfig()
    logging: LoggingConfig = LoggingConfig()

    @property
    def data_path(self) -> Path:
        return self.data_dir if self.data_dir.is_absolute() else self.root / self.data_dir

    def public_dict(self) -> dict[str, Any]:
        """Effective config with secrets reduced to set/not set, safe to print or log."""
        data = self.model_dump(mode="json", exclude={"secrets"})
        data["secrets"] = {
            name: "set" if getattr(self.secrets, name) else "not set"
            for name in Secrets.model_fields
        }
        return data


def project_root() -> Path:
    return Path(os.environ.get("PGF_ROOT", Path.cwd())).resolve()


def _format_validation_error(source: str, error: ValidationError) -> str:
    lines = [f"{source}: invalid configuration"]
    for item in error.errors():
        location = ".".join(str(part) for part in item["loc"]) or "(top level)"
        lines.append(f"  {location}: {item['msg']}")
    return "\n".join(lines)


def read_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path}: invalid YAML: {exc}") from exc
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ConfigError(f"{path}: top level must be a mapping")
    reserved = RESERVED_KEYS & raw.keys()
    if reserved:
        raise ConfigError(f"{path}: reserved keys not allowed: {', '.join(sorted(reserved))}")
    return raw


def settings_path(root: Path, raw: dict[str, Any]) -> Path:
    """Where the admin page saves its changes; they override config.yaml."""
    data_dir = Path(raw.get("data_dir", "data"))
    return (data_dir if data_dir.is_absolute() else root / data_dir) / SETTINGS_FILENAME


def merge(base: dict[str, Any], overrides: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def load_config(root: Path | None = None) -> Config:
    root = (root or project_root()).resolve()
    config_path = root / CONFIG_RELATIVE_PATH
    raw = read_yaml(config_path)
    raw = merge(raw, read_yaml(settings_path(root, raw)))
    try:
        secrets = Secrets(_env_file=root / ENV_FILENAME)
    except ValidationError as exc:
        raise ConfigError(_format_validation_error(ENV_FILENAME, exc)) from exc
    try:
        return Config(root=root, secrets=secrets, **raw)
    except ValidationError as exc:
        raise ConfigError(_format_validation_error(str(CONFIG_RELATIVE_PATH), exc)) from exc
