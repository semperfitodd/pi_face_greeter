"""Read-only Google Calendar for the owner, plus the one-time loopback sign-in that stores a
refresh token in `.env`."""

import base64
import hashlib
import http.server
import secrets
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from pi_face_greeter.config import CalendarConfig, Config
from pi_face_greeter.fetch import HttpError, request_json

SCOPE = "https://www.googleapis.com/auth/calendar.readonly"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
EVENTS_URL = "https://www.googleapis.com/calendar/v3/calendars/{calendar}/events"
REFRESH_TOKEN_KEY = "GOOGLE_REFRESH_TOKEN"
MAX_EVENTS = 15
TOKEN_EARLY_SECONDS = 60
DAYS = ("today", "tomorrow")

Fetch = Callable[..., Any]


class CalendarError(Exception):
    pass


@dataclass(frozen=True)
class Event:
    summary: str
    start: datetime | None
    """None for all-day events."""

    def spoken(self) -> str:
        when = self.start.strftime("%-I:%M %p") if self.start else "All day"
        return f"{when}: {self.summary}"


def parse_event(item: dict[str, Any]) -> Event:
    start = item.get("start", {})
    when = datetime.fromisoformat(start["dateTime"]).astimezone() if "dateTime" in start else None
    return Event(item.get("summary") or "(busy)", when)


class Calendar:
    def __init__(
        self,
        config: CalendarConfig,
        client_id: str,
        client_secret: str,
        refresh_token: str,
        fetch: Fetch = request_json,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.config = config
        self._client = {"client_id": client_id, "client_secret": client_secret}
        self._refresh_token = refresh_token
        self._fetch = fetch
        self._monotonic = monotonic
        self._token: tuple[str, float] | None = None

    def _access_token(self) -> str:
        if self._token and self._monotonic() < self._token[1]:
            return self._token[0]
        data = self._fetch(
            TOKEN_URL,
            form={
                **self._client,
                "refresh_token": self._refresh_token,
                "grant_type": "refresh_token",
            },
        )
        expires = self._monotonic() + int(data.get("expires_in", 3600)) - TOKEN_EARLY_SECONDS
        self._token = (data["access_token"], expires)
        return self._token[0]

    def events(self, start: datetime, end: datetime) -> list[Event]:
        try:
            data = self._fetch(
                EVENTS_URL.format(calendar=urllib.parse.quote(self.config.calendar_id)),
                params={
                    "timeMin": start.isoformat(),
                    "timeMax": end.isoformat(),
                    "singleEvents": "true",
                    "orderBy": "startTime",
                    "maxResults": str(MAX_EVENTS),
                },
                headers={"Authorization": f"Bearer {self._access_token()}"},
            )
        except HttpError as exc:
            raise CalendarError(str(exc)) from exc
        return [
            parse_event(item) for item in data.get("items", []) if item.get("status") != "cancelled"
        ]

    def day(self, day: str, now: datetime) -> list[Event]:
        local = now.astimezone()
        midnight = datetime.combine(local.date(), datetime.min.time(), local.tzinfo)
        start = midnight + timedelta(days=DAYS.index(day))
        return self.events(start, start + timedelta(days=1))

    def report(self, day: str, now: datetime) -> str:
        events = self.day(day, now)
        if not events:
            return f"Nothing on the calendar {day}."
        return f"Calendar {day}: " + "; ".join(event.spoken() for event in events) + "."

    def next_event(self, now: datetime) -> Event | None:
        """The next timed event later today, for the morning greeting."""
        upcoming = [e for e in self.day("today", now) if e.start and e.start > now]
        return upcoming[0] if upcoming else None


def set_env_value(path: Path, key: str, value: str) -> None:
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    lines = [line for line in lines if not line.startswith(f"{key}=")] + [f"{key}={value}"]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    path.chmod(0o600)


def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode()).digest()
    return verifier, base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def authorize(
    client_id: str,
    client_secret: str,
    port: int,
    show: Callable[[str], None],
    fetch: Fetch = request_json,
) -> str:
    """Runs the OAuth loopback flow on 127.0.0.1:`port` and returns a refresh token."""
    verifier, challenge = pkce_pair()
    state = secrets.token_urlsafe(16)
    redirect = f"http://127.0.0.1:{port}"
    show(
        AUTH_URL
        + "?"
        + urllib.parse.urlencode(
            {
                "client_id": client_id,
                "redirect_uri": redirect,
                "response_type": "code",
                "scope": SCOPE,
                "access_type": "offline",
                "prompt": "consent",
                "state": state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            }
        )
    )
    result: dict[str, str] = {}

    class Callback(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.path).query))
            if "code" not in query and "error" not in query:
                self.send_response(404)
                self.end_headers()
                return
            result.update(query)
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"Signed in. You can close this tab.")

        def log_message(self, *_: object) -> None:
            pass

    with http.server.HTTPServer(("127.0.0.1", port), Callback) as server:
        while not result:
            server.handle_request()
    if "error" in result:
        raise CalendarError(f"Google sign-in failed: {result['error']}")
    if result.get("state") != state:
        raise CalendarError("Google sign-in failed: state mismatch")
    data = fetch(
        TOKEN_URL,
        form={
            "client_id": client_id,
            "client_secret": client_secret,
            "code": result["code"],
            "code_verifier": verifier,
            "grant_type": "authorization_code",
            "redirect_uri": redirect,
        },
    )
    if "refresh_token" not in data:
        raise CalendarError("Google returned no refresh token; remove the app's access and retry")
    return data["refresh_token"]


def build_calendar(config: Config) -> Calendar | None:
    """None until the Google client and refresh token are all in `.env`."""
    keys = config.secrets
    if not (keys.google_client_id and keys.google_client_secret and keys.google_refresh_token):
        return None
    return Calendar(
        config.calendar,
        keys.google_client_id.get_secret_value(),
        keys.google_client_secret.get_secret_value(),
        keys.google_refresh_token.get_secret_value(),
    )
