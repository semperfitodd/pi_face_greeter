import socket
import threading
import urllib.parse
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from pi_face_greeter.config import (
    CalendarConfig,
    OfficeConfig,
    Secrets,
    StreetAddress,
    WeatherConfig,
    load_config,
)
from pi_face_greeter.gcal import (
    REVOKE_URL,
    TOKEN_URL,
    Calendar,
    CalendarError,
    GoogleLink,
    authorize,
    build_calendar,
    parse_event,
    pkce_pair,
    start_sign_in,
)
from pi_face_greeter.geocode import ZONE_URL, AddressNotFoundError, Place, locate
from pi_face_greeter.keys import EnvFile, set_env_value
from pi_face_greeter.orchestrator import greeting_notes
from pi_face_greeter.store import Person
from pi_face_greeter.tools import Toolbox, owner_tools, public_tools
from pi_face_greeter.weather import Weather, build_weather

NOW = datetime(2026, 12, 7, 14, 0, tzinfo=UTC)
FORECAST = {
    "current": {
        "temperature_2m": 61.6,
        "apparent_temperature": 55.8,
        "weather_code": 0,
        "wind_speed_10m": 17.2,
    },
    "daily": {
        "weather_code": [61, 3],
        "temperature_2m_max": [64.1, 48.4],
        "temperature_2m_min": [36.2, 33.0],
        "precipitation_probability_max": [99, 0],
        "wind_speed_10m_max": [21.0, 7.0],
    },
}


ADDRESS = StreetAddress(street="1 Main St", city="Springfield", state="IL", zip_code="62701")
OFFICE = OfficeConfig(address=ADDRESS, latitude=1, longitude=2)


def person(name: str, owner: bool = False) -> Person:
    return Person(1, name, "active", None, None, NOW, owner)


def test_weather_reports_and_caches() -> None:
    calls: list[dict[str, str]] = []
    clock = [0.0]

    def fetch(url: str, params: dict[str, str]) -> Any:
        calls.append(params)
        return FORECAST

    weather = Weather(
        WeatherConfig(), OfficeConfig(latitude=38.9, longitude=-77.0), fetch, lambda: clock[0]
    )
    assert weather.report("now") == "Now: clear, 62°F (feels like 56°F), wind 17 mph."
    assert weather.report("today").startswith("Today: light rain, high 64°F, low 36°F, 99%")
    assert "Tomorrow: overcast" in weather.report("tomorrow")
    assert len(calls) == 1 and calls[0]["temperature_unit"] == "fahrenheit"
    clock[0] = 601
    weather.report("now")
    assert len(calls) == 2


def test_weather_is_for_the_office_once_its_address_is_located(tmp_path: Path) -> None:
    config = load_config(tmp_path)
    assert build_weather(config) is None
    weather = build_weather(config.model_copy(update={"office": OFFICE}))
    assert weather is not None and weather.office == OFFICE


def test_locating_an_address_field_by_field() -> None:
    asked: list[dict[str, str]] = []

    def fetch(url: str, params: dict[str, str]) -> Any:
        if url == ZONE_URL:
            assert params["latitude"] == "39.8017"
            return {"timezone": "America/Chicago"}
        asked.append(params)
        return [{"lat": "39.80171", "lon": "-89.64371"}]

    assert locate(ADDRESS, fetch) == Place(39.8017, -89.6437, "address", "America/Chicago")
    assert asked == [
        {
            "street": "1 Main St",
            "city": "Springfield",
            "state": "IL",
            "postalcode": "62701",
            "format": "jsonv2",
            "limit": "1",
        }
    ]


@pytest.mark.parametrize(
    ("known", "precision"),
    [
        ({"street": "Main St", "city": "Springfield", "state": "IL"}, "street"),
        ({"city": "Springfield", "state": "IL", "postalcode": "62701"}, "area"),
        ({"postalcode": "62701", "state": "IL"}, "area"),
        ({"q": "1 Main St, Springfield, IL 62701"}, "address"),
    ],
)
def test_a_house_missing_from_the_map_falls_back_to_its_street_or_town(
    known: dict[str, str], precision: str
) -> None:
    def fetch(url: str, params: dict[str, str]) -> Any:
        if url == ZONE_URL:
            return {"timezone": "America/Chicago"}
        search = {k: v for k, v in params.items() if k not in ("format", "limit")}
        return [{"lat": "1", "lon": "2"}] if search == known else []

    place = locate(ADDRESS, fetch)
    assert (place.latitude, place.longitude, place.precision) == (1.0, 2.0, precision)


def test_an_unknown_town_is_reported() -> None:
    with pytest.raises(AddressNotFoundError, match="Springfield, IL"):
        locate(ADDRESS, lambda *_: [])


class FakeGoogle:
    def __init__(self, items: list[dict[str, Any]]) -> None:
        self.items = items
        self.token_requests = 0
        self.event_requests: list[dict[str, Any]] = []

    def __call__(self, url: str, **kwargs: Any) -> Any:
        if url == TOKEN_URL:
            self.token_requests += 1
            assert kwargs["form"]["grant_type"] == "refresh_token"
            return {"access_token": "at", "expires_in": 3600}
        assert kwargs["headers"] == {"Authorization": "Bearer at"}
        self.event_requests.append(kwargs["params"])
        return {"items": self.items}


def event(summary: str, start: datetime | None, status: str = "confirmed") -> dict[str, Any]:
    when = {"dateTime": start.isoformat()} if start else {"date": "2026-12-07"}
    return {"summary": summary, "start": when, "status": status}


def test_calendar_reports_and_reuses_token() -> None:
    google = FakeGoogle(
        [
            event("Birthday", None),
            event("Standup", NOW - timedelta(hours=4)),
            event("Sync with Sam", NOW + timedelta(hours=1)),
            event("Dropped", NOW + timedelta(hours=2), "cancelled"),
        ]
    )
    calendar = Calendar(CalendarConfig(), "id", "secret", "refresh", google)
    report = calendar.report("today", NOW)
    assert report.startswith("Calendar today: All day: Birthday; ")
    assert "Sync with Sam" in report and "Dropped" not in report
    next_event = calendar.next_event(NOW)
    assert next_event and next_event.summary == "Sync with Sam"
    assert google.token_requests == 1
    assert google.event_requests[0]["singleEvents"] == "true"


def test_empty_day_and_untitled_events() -> None:
    assert Calendar(CalendarConfig(), "i", "s", "r", FakeGoogle([])).report("tomorrow", NOW) == (
        "Nothing on the calendar tomorrow."
    )
    assert parse_event({"start": {"date": "2026-12-07"}}).summary == "(busy)"


def test_calendar_needs_all_google_secrets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GOOGLE_REFRESH_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / ".env").write_text("GOOGLE_CLIENT_ID=a\nGOOGLE_CLIENT_SECRET=b\n")
    assert build_calendar(load_config(tmp_path)) is None
    set_env_value(tmp_path / ".env", "GOOGLE_REFRESH_TOKEN", "c")
    assert build_calendar(load_config(tmp_path)) is not None
    assert (tmp_path / ".env").stat().st_mode & 0o777 == 0o600


def test_set_env_value_replaces_existing(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text("A=1\nB=2\n")
    set_env_value(env, "A", "3")
    assert env.read_text() == "B=2\nA=3\n"


def test_pkce_pair() -> None:
    verifier, challenge = pkce_pair()
    assert len(verifier) >= 43 and "=" not in challenge


def test_calendar_is_an_owner_connector_and_weather_is_for_everyone() -> None:
    calendar = Calendar(CalendarConfig(), "i", "s", "r", FakeGoogle([]))
    weather = Weather(WeatherConfig(), OFFICE, lambda *_: FORECAST)
    assert [t.name for t in public_tools(weather)] == ["get_weather"]
    assert [t.name for t in owner_tools(calendar, lambda: NOW)] == ["get_calendar"]
    assert public_tools(None) == [] and owner_tools(None, lambda: NOW) == []


def test_info_tools_validate_choices() -> None:
    weather = Weather(WeatherConfig(), OFFICE, lambda *_: FORECAST)
    toolbox = Toolbox()
    for tool in public_tools(weather):
        toolbox.add(tool)
    assert toolbox.run("get_weather", {"when": "Today"})[1] is False
    content, is_error = toolbox.run("get_weather", {"when": "next week"})
    assert is_error and "must be one of" in content


def test_owner_morning_note(tmp_path: Path) -> None:
    config = load_config(tmp_path)
    google = FakeGoogle([event("Sync with Sam", NOW + timedelta(hours=1))])
    calendar = Calendar(CalendarConfig(), "i", "s", "r", google)
    todd = person("Todd", owner=True)
    [note] = greeting_notes(config, todd, NOW - timedelta(days=1), NOW, calendar)
    assert "Sync with Sam" in note
    assert greeting_notes(config, todd, NOW - timedelta(minutes=40), NOW, calendar) == ()
    assert greeting_notes(config, person("Ava"), None, NOW, calendar) == ()
    assert greeting_notes(config, todd, None, NOW, None) == ()


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.parametrize(
    ("answer", "expected"), [("code=abc", "refresh-1"), ("error=denied", None)]
)
def test_authorize_loopback(answer: str, expected: str | None) -> None:
    port = free_port()

    def browser(url: str) -> None:
        state = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))["state"]

        def visit() -> None:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/?{answer}&state={state}", timeout=5)

        threading.Timer(0.2, visit).start()

    def exchange(url: str, **kwargs: Any) -> Any:
        assert kwargs["form"]["code"] == "abc" and kwargs["form"]["code_verifier"]
        return {"refresh_token": "refresh-1"}

    if expected:
        assert authorize("id", "secret", port, browser, exchange) == expected
    else:
        with pytest.raises(CalendarError, match="denied"):
            authorize("id", "secret", port, browser, exchange)


def returned_from(url: str, **answer: str) -> str:
    state = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))["state"]
    return "http://127.0.0.1:8765/?" + urllib.parse.urlencode({**answer, "state": state})


def test_google_link_connects_from_a_pasted_address_and_disconnects(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text("ADMIN_PIN=1\n")
    calls: list[tuple[str, dict[str, str]]] = []

    def fetch(url: str, **kwargs: Any) -> Any:
        calls.append((url, kwargs["form"]))
        return {"refresh_token": "refresh-1"} if url == TOKEN_URL else {}

    link = GoogleLink(EnvFile(env, Secrets()), 8765, fetch)
    assert not link.has_client and not link.env.changed
    with pytest.raises(CalendarError, match="client ID"):
        link.start()

    link.set_client(" id.apps.googleusercontent.com ", "secret")
    url = link.start()
    assert "calendar.readonly" in url and "redirect_uri=http%3A%2F%2F127.0.0.1%3A8765" in url
    link.finish(returned_from(url, code="abc"))
    assert link.connected and link.env.changed
    assert (
        calls[0][1]["code"] == "abc" and calls[0][1]["client_id"] == "id.apps.googleusercontent.com"
    )
    assert env.read_text().splitlines() == [
        "ADMIN_PIN=1",
        "GOOGLE_CLIENT_ID=id.apps.googleusercontent.com",
        "GOOGLE_CLIENT_SECRET=secret",
        "GOOGLE_REFRESH_TOKEN=refresh-1",
    ]

    link.disconnect()
    assert calls[-1] == (REVOKE_URL, {"token": "refresh-1"})
    assert not link.connected and "GOOGLE_REFRESH_TOKEN" not in env.read_text()


@pytest.mark.parametrize(
    ("answer", "problem"),
    [
        ({"error": "access_denied"}, "access_denied"),
        ({}, "no sign-in code"),
    ],
)
def test_a_bad_pasted_address_is_explained(answer: dict[str, str], problem: str) -> None:
    sign_in = start_sign_in("id", "secret", 8765)
    with pytest.raises(CalendarError, match=problem):
        sign_in.finish(returned_from(sign_in.url, **answer), lambda *_, **__: {})


def test_an_address_from_another_sign_in_is_refused() -> None:
    old, new = start_sign_in("id", "s", 8765), start_sign_in("id", "s", 8765)
    with pytest.raises(CalendarError, match="different sign-in"):
        new.finish(returned_from(old.url, code="abc"), lambda *_, **__: {})
