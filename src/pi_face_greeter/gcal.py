"""Read-only Google Calendar for the owner, plus the one-time loopback sign-in that stores a
refresh token in `.env`."""

import base64
import hashlib
import http.server
import logging
import secrets
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from pydantic import SecretStr

from pi_face_greeter.config import CalendarConfig, Config, Secrets
from pi_face_greeter.fetch import HttpError, request_json

logger = logging.getLogger(__name__)

SCOPE = "https://www.googleapis.com/auth/calendar.readonly"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
EVENTS_URL = "https://www.googleapis.com/calendar/v3/calendars/{calendar}/events"
CLIENT_ID_KEY = "GOOGLE_CLIENT_ID"
CLIENT_SECRET_KEY = "GOOGLE_CLIENT_SECRET"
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


def set_env_value(path: Path, key: str, value: str | None) -> None:
    """Sets one key in the .env file, or removes it when value is None."""
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    lines = [line for line in lines if not line.startswith(f"{key}=")]
    if value is not None:
        lines.append(f"{key}={value}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    path.chmod(0o600)


def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode()).digest()
    return verifier, base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


@dataclass(frozen=True)
class SignIn:
    """A Google sign-in in progress: the link to open, then the address Google sends you back to.

    Google only returns desktop apps to a loopback address, which is the browser's own computer,
    so from the admin page the person pastes that address back instead.
    """

    url: str
    client_id: str
    client_secret: str
    redirect: str
    state: str
    verifier: str

    def finish(self, returned: str, fetch: Fetch = request_json) -> str:
        """Takes the address (or just its query) Google returned to and gives a refresh token."""
        returned = returned.strip()
        query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(returned).query or returned))
        if "error" in query:
            raise CalendarError(f"Google sign-in failed: {query['error']}")
        if "code" not in query:
            raise CalendarError("That address has no sign-in code. Copy the whole address.")
        if query.get("state") != self.state:
            raise CalendarError("That address is from a different sign-in. Start again.")
        data = fetch(
            TOKEN_URL,
            form={
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "code": query["code"],
                "code_verifier": self.verifier,
                "grant_type": "authorization_code",
                "redirect_uri": self.redirect,
            },
        )
        if "refresh_token" not in data:
            raise CalendarError(
                "Google returned no refresh token; remove the app's access and retry"
            )
        return data["refresh_token"]


def start_sign_in(client_id: str, client_secret: str, port: int) -> SignIn:
    verifier, challenge = pkce_pair()
    state = secrets.token_urlsafe(16)
    redirect = f"http://127.0.0.1:{port}"
    url = (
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
    return SignIn(url, client_id, client_secret, redirect, state, verifier)


def authorize(
    client_id: str,
    client_secret: str,
    port: int,
    show: Callable[[str], None],
    fetch: Fetch = request_json,
) -> str:
    """Runs the OAuth loopback flow on 127.0.0.1:`port` and returns a refresh token."""
    sign_in = start_sign_in(client_id, client_secret, port)
    show(sign_in.url)
    returned: list[str] = []

    class Callback(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            query = urllib.parse.urlsplit(self.path).query
            if "code=" not in query and "error=" not in query:
                self.send_response(404)
                self.end_headers()
                return
            returned.append(self.path)
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"Signed in. You can close this tab.")

        def log_message(self, *_: object) -> None:
            pass

    with http.server.HTTPServer(("127.0.0.1", port), Callback) as server:
        while not returned:
            server.handle_request()
    return sign_in.finish(returned[0], fetch)


def revoke(token: str, fetch: Fetch = request_json) -> None:
    fetch(REVOKE_URL, form={"token": token})


def _value(secret: SecretStr | None) -> str | None:
    return secret.get_secret_value() if secret else None


class GoogleLink:
    """The Google sign-in client and calendar access kept in `.env`, managed from the admin page.

    The robot reads them at startup, so a change here takes effect after a restart.
    """

    def __init__(self, env_path: Path, keys: Secrets, port: int, fetch: Fetch = request_json):
        self._env = env_path
        self._port = port
        self._fetch = fetch
        self.client_id = _value(keys.google_client_id)
        self.client_secret = _value(keys.google_client_secret)
        self.refresh_token = _value(keys.google_refresh_token)
        self._running = (self.client_id, self.client_secret, self.refresh_token)
        self._sign_in: SignIn | None = None

    @property
    def has_client(self) -> bool:
        return bool(self.client_id and self.client_secret)

    @property
    def connected(self) -> bool:
        return self.has_client and bool(self.refresh_token)

    @property
    def changed(self) -> bool:
        return (self.client_id, self.client_secret, self.refresh_token) != self._running

    def set_client(self, client_id: str, client_secret: str) -> None:
        """A new client can't use the old client's access, so that is dropped."""
        self.client_id, self.client_secret = client_id.strip(), client_secret.strip()
        set_env_value(self._env, CLIENT_ID_KEY, self.client_id)
        set_env_value(self._env, CLIENT_SECRET_KEY, self.client_secret)
        self._forget_access()

    def start(self) -> str:
        if not (self.client_id and self.client_secret):
            raise CalendarError("Add the Google client ID and secret first.")
        self._sign_in = start_sign_in(self.client_id, self.client_secret, self._port)
        return self._sign_in.url

    def finish(self, returned: str) -> None:
        if self._sign_in is None:
            raise CalendarError("Press Connect first.")
        self.refresh_token = self._sign_in.finish(returned, self._fetch)
        self._sign_in = None
        set_env_value(self._env, REFRESH_TOKEN_KEY, self.refresh_token)

    def disconnect(self) -> None:
        if self.refresh_token:
            try:
                revoke(self.refresh_token, self._fetch)
            except HttpError as exc:
                logger.warning("Couldn't revoke Google access, removing it anyway: %s", exc)
        self._forget_access()

    def _forget_access(self) -> None:
        self.refresh_token = None
        set_env_value(self._env, REFRESH_TOKEN_KEY, None)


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
