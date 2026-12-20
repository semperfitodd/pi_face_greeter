"""Settings the admin page can change, saved to data/settings.yaml on top of config.yaml.

Secrets stay in .env and are never editable from the web.
"""

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from pi_face_greeter.config import CONFIG_RELATIVE_PATH, Config, merge, read_yaml, settings_path
from pi_face_greeter.models import VOICES, models_dir

CLAUDE_MODELS = ("claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5")


@dataclass(frozen=True)
class Setting:
    key: str
    """Dotted path into the config, e.g. wake.threshold."""
    group: str
    label: str
    help: str
    kind: str
    """text, number, toggle, or choice."""
    minimum: float | None = None
    maximum: float | None = None
    step: float | None = None
    unit: str = ""
    optional: bool = False


SETTINGS = (
    Setting("brain.assistant_name", "Personality", "Name", "What she calls herself.", "text"),
    Setting(
        "brain.owner_name",
        "Personality",
        "Owner",
        "Whose office this is. Only the owner can ask about the calendar.",
        "text",
        optional=True,
    ),
    Setting(
        "brain.model",
        "Personality",
        "Claude model",
        "Haiku is fastest. Sonnet and Opus think harder but take longer to answer.",
        "choice",
    ),
    Setting(
        "brain.effort",
        "Personality",
        "Thinking effort",
        "Higher effort gives more careful answers but slower replies.",
        "choice",
    ),
    Setting(
        "brain.max_turns",
        "Personality",
        "Longest conversation",
        "Replies before she wraps up a conversation.",
        "number",
        1,
        50,
        1,
        "replies",
    ),
    Setting("audio_out.voice", "Voice", "Voice", "Installed text-to-speech voices.", "choice"),
    Setting(
        "audio_out.length_scale",
        "Voice",
        "Speaking pace",
        "Above 1 speaks slower, below 1 faster.",
        "number",
        0.5,
        2.0,
        0.05,
        "x",
    ),
    Setting(
        "wake.threshold",
        "Wake word",
        "Sensitivity threshold",
        "Higher means fewer false wake-ups but she needs clearer speech.",
        "number",
        0.3,
        0.99,
        0.01,
    ),
    Setting(
        "wake.patience",
        "Wake word",
        "Steps in a row",
        "How long the wake word must be heard (80 ms each). Filters out short noises.",
        "number",
        1,
        8,
        1,
        "steps",
    ),
    Setting(
        "wake.confirm",
        "Wake word",
        "Double-check with speech recognition",
        "Only wake when the recognizer also hears something like Hey Freyja.",
        "toggle",
    ),
    Setting(
        "wake.while_speaking",
        "Wake word",
        "Interrupt while she talks",
        "Saying the wake word while she's speaking cuts her off.",
        "toggle",
    ),
    Setting(
        "greeter.cooldown_seconds",
        "Greetings",
        "Greet the same person again after",
        "Within this time she only smiles at someone she already greeted.",
        "number",
        0,
        86400,
        60,
        "seconds",
    ),
    Setting(
        "vision.match_threshold",
        "Greetings",
        "Face match strictness",
        "Higher means fewer mix-ups between people, but she may not recognize you as often.",
        "number",
        0.2,
        0.7,
        0.01,
    ),
    Setting(
        "weather.latitude",
        "Weather",
        "Latitude",
        "For local weather, e.g. 38.9.",
        "number",
        -90,
        90,
        0.0001,
        optional=True,
    ),
    Setting(
        "weather.longitude",
        "Weather",
        "Longitude",
        "For local weather, e.g. -77.0.",
        "number",
        -180,
        180,
        0.0001,
        optional=True,
    ),
    Setting("weather.units", "Weather", "Units", "Temperature units.", "choice"),
)
BY_KEY = {setting.key: setting for setting in SETTINGS}


class SettingsError(Exception):
    pass


def lookup(data: dict[str, Any], key: str) -> Any:
    for part in key.split("."):
        data = data.get(part) if isinstance(data, dict) else None
    return data


def nested(key: str, value: Any) -> dict[str, Any]:
    section, name = key.split(".", 1)
    return {section: {name: value}}


def installed_voices(config: Config) -> list[str]:
    directory = models_dir(config.data_path)
    return [
        name
        for name, voice in VOICES.items()
        if (directory / voice.model.filename).exists() or name == config.audio_out.voice
    ]


def choices(config: Config) -> dict[str, list[str]]:
    return {
        "brain.model": sorted({*CLAUDE_MODELS, config.brain.model}),
        "brain.effort": ["low", "medium", "high"],
        "audio_out.voice": installed_voices(config),
        "weather.units": ["fahrenheit", "celsius"],
    }


class SettingsFile:
    """Reads and validates admin changes against the running config, and saves them."""

    def __init__(self, running: Config) -> None:
        self.running = running
        raw = read_yaml(running.root / CONFIG_RELATIVE_PATH)
        self.path: Path = settings_path(running.root, raw)
        self._base = raw

    def saved(self) -> dict[str, Any]:
        return read_yaml(self.path)

    def effective(self) -> Config:
        return self._build(merge(self._base, self.saved()))

    def _build(self, raw: dict[str, Any]) -> Config:
        try:
            return Config(root=self.running.root, secrets=self.running.secrets, **raw)
        except ValidationError as exc:
            problems = "; ".join(
                f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()
            )
            raise SettingsError(problems) from exc

    def describe(self) -> dict[str, Any]:
        effective = self.effective().model_dump(mode="json")
        running = self.running.model_dump(mode="json")
        return {
            "settings": [asdict(setting) for setting in SETTINGS],
            "values": {s.key: lookup(effective, s.key) for s in SETTINGS},
            "choices": choices(self.running),
            "restart_needed": any(
                lookup(effective, s.key) != lookup(running, s.key) for s in SETTINGS
            ),
        }

    def update(self, changes: dict[str, Any]) -> dict[str, Any]:
        unknown = set(changes) - BY_KEY.keys()
        if unknown:
            raise SettingsError(f"not editable: {', '.join(sorted(unknown))}")
        options = choices(self.running)
        overrides = self.saved()
        for key, value in changes.items():
            setting = BY_KEY[key]
            if value in ("", None):
                if not setting.optional:
                    raise SettingsError(f"{setting.label} can't be empty")
                value = None
            if setting.kind == "choice" and value not in options[key]:
                raise SettingsError(f"{setting.label} must be one of {', '.join(options[key])}")
            overrides = merge(overrides, nested(key, value))
        self._build(merge(self._base, overrides))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(yaml.safe_dump(overrides, sort_keys=True), encoding="utf-8")
        return self.describe()
