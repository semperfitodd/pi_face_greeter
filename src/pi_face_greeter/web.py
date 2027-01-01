"""FastAPI app: the robot face page, the PIN-protected admin pages, and their JSON API."""

import asyncio
import hashlib
import hmac
import logging
import re
import secrets
import signal
import threading
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any, Literal

import uvicorn
from fastapi import Cookie, Depends, FastAPI, HTTPException, Request, Response, WebSocket
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.websockets import WebSocketDisconnect

from pi_face_greeter.audio_in import Microphone
from pi_face_greeter.camera import Camera, CameraError, encode_jpeg
from pi_face_greeter.config import ENV_FILENAME, Config, StreetAddress, WebConfig
from pi_face_greeter.enrollment import Enroller, photo_path
from pi_face_greeter.events import EventBus
from pi_face_greeter.fetch import HttpError
from pi_face_greeter.gcal import CalendarError, GoogleLink
from pi_face_greeter.geocode import AddressNotFoundError, Place, locate
from pi_face_greeter.keys import (
    ANTHROPIC_KEY,
    CLAUDE_KEYS_URL,
    PIN_KEY,
    PIN_LENGTHS,
    EnvFile,
    KeyProblem,
    check_claude_key,
    check_pin,
)
from pi_face_greeter.settings import SettingsError, SettingsFile
from pi_face_greeter.store import DuplicateNameError, Person, Store, UnknownPersonError
from pi_face_greeter.system import SystemMonitor, recent_logs, restart_service
from pi_face_greeter.vision import EMBEDDING_MODEL_ID
from pi_face_greeter.volume import Volume, VolumeError

logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).parent / "static"
SESSION_COOKIE = "pgf_session"
SESSION_SECONDS = 12 * 3600
MAX_LOGIN_FAILURES = 5
LOCKOUT_SECONDS = 60.0
PREVIEW_FPS = 6
SHUTDOWN_SIGNALS = (signal.SIGINT, signal.SIGTERM)


class Sessions:
    """In-memory admin sessions; a restart logs everyone out."""

    def __init__(self, pin: str | None) -> None:
        self._pin = pin
        self._sessions: dict[str, float] = {}
        self._failures = 0
        self._locked_until = 0.0
        self._lock = threading.Lock()

    @property
    def enabled(self) -> bool:
        return bool(self._pin)

    def _check(self, pin: str, now: float) -> bool:
        """Compares in constant time; too many wrong PINs lock everyone out for a minute."""
        if not self._pin or now < self._locked_until:
            return False
        if not hmac.compare_digest(pin.encode(), self._pin.encode()):
            self._failures += 1
            if self._failures >= MAX_LOGIN_FAILURES:
                self._failures = 0
                self._locked_until = now + LOCKOUT_SECONDS
            return False
        self._failures = 0
        return True

    def login(self, pin: str, now: float | None = None) -> str | None:
        now = time.monotonic() if now is None else now
        with self._lock:
            if not self._check(pin, now):
                return None
            token = secrets.token_urlsafe(32)
            self._sessions[token] = now + SESSION_SECONDS
            return token

    def change_pin(
        self, current: str, new: str, keep: str | None, now: float | None = None
    ) -> bool:
        """Every other session is logged out, so an old PIN's sessions can't linger."""
        now = time.monotonic() if now is None else now
        with self._lock:
            if not self._check(current, now):
                return False
            self._pin = new
            self._sessions = {t: e for t, e in self._sessions.items() if t == keep}
            return True

    def valid(self, token: str | None, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        with self._lock:
            expires = self._sessions.get(token or "")
            if expires is None:
                return False
            if expires < now:
                del self._sessions[token or ""]
                return False
            return True

    def logout(self, token: str | None) -> None:
        with self._lock:
            self._sessions.pop(token or "", None)


@dataclass
class Services:
    config: Config
    store: Store
    bus: EventBus
    camera: Camera | None = None
    microphone: Microphone | None = None
    enroller: Enroller | None = None
    on_talk: Callable[[], None] | None = None
    on_people_changed: Callable[[], None] = field(default=lambda: None)
    volume: Volume | None = None
    locate: Callable[[StreetAddress], Place] = locate
    check_claude_key: Callable[[str], str] = check_claude_key
    google: GoogleLink | None = None
    """Built from the config's .env when not given."""


class VolumeLevel(BaseModel):
    percent: int = Field(ge=0, le=100)


class SettingsChange(BaseModel):
    changes: dict[str, str | float | bool | None]


class OwnerChoice(BaseModel):
    person_id: int | None
    """None means nobody owns the office."""


class OfficeAddress(BaseModel):
    address: StreetAddress | None
    """None clears the office location."""


class GoogleClient(BaseModel):
    client_id: str = Field(min_length=10, max_length=300)
    client_secret: str = Field(min_length=5, max_length=300)


class ClaudeKey(BaseModel):
    key: str = Field(min_length=1, max_length=300)


class PinChange(BaseModel):
    current: str = Field(max_length=64)
    new: str = Field(max_length=64)


class ReturnedAddress(BaseModel):
    url: str = Field(min_length=1, max_length=4000)
    """The address Google sent the browser back to after allowing access."""


class Login(BaseModel):
    pin: str = Field(max_length=64)


class PersonUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=60)
    status: Literal["active", "pending"] | None = None
    greeting: str | None = Field(None, max_length=200)
    """An empty string clears the custom greeting."""


class NewFact(BaseModel):
    text: str = Field(min_length=1, max_length=200)


class EnrollRequest(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    replace: bool = False


def person_json(store: Store, data_path: Path, person: Person) -> dict[str, Any]:
    last = store.last_visit(person.id)
    return {
        "id": person.id,
        "name": person.name,
        "status": person.status,
        "owner": person.owner,
        "greeting": person.greeting,
        "samples": store.count_embeddings(person.id, EMBEDDING_MODEL_ID),
        "facts": len(store.list_facts(person.id)),
        "last_seen": last.seen_at.isoformat() if last else None,
        "has_photo": photo_path(data_path, person.id).exists(),
    }


async def mjpeg(camera: Camera) -> AsyncIterator[bytes]:
    seq = -1
    while True:
        try:
            frame = await asyncio.to_thread(camera.wait_for_frame, seq)
        except CameraError:
            return
        seq = frame.seq
        jpeg = await asyncio.to_thread(encode_jpeg, frame.image, 70)
        yield (
            b"--frame\r\nContent-Type: image/jpeg\r\n"
            + f"Content-Length: {len(jpeg)}\r\n\r\n".encode()
            + jpeg
            + b"\r\n"
        )
        await asyncio.sleep(1 / PREVIEW_FPS)


STATIC_LINK = re.compile(r'"/static/([\w.-]+\.(?:css|js))"')


def page(name: str) -> str:
    """The page with each stylesheet and script link tagged by its content.

    A browser that cached an old copy then has to fetch the new one after an update.
    """

    def tagged(match: re.Match[str]) -> str:
        digest = hashlib.sha256((STATIC_DIR / match[1]).read_bytes()).hexdigest()[:12]
        return f'"/static/{match[1]}?v={digest}"'

    return STATIC_LINK.sub(tagged, (STATIC_DIR / name).read_text(encoding="utf-8"))


def create_app(services: Services) -> FastAPI:
    pin = services.config.secrets.admin_pin
    sessions = Sessions(pin.get_secret_value() if pin else None)
    store, data_path = services.store, services.config.data_path
    google = services.google or GoogleLink(
        EnvFile(services.config.root / ENV_FILENAME, services.config.secrets),
        services.config.calendar.auth_port,
    )
    env = google.env

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        services.bus.bind(asyncio.get_running_loop())
        yield

    app = FastAPI(title="Pi Face Greeter", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.middleware("http")
    async def revalidate(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        """The kiosk browser checks for changed pages and scripts after every update."""
        response = await call_next(request)
        response.headers.setdefault("Cache-Control", "no-cache")
        return response

    def admin(pgf_session: Annotated[str | None, Cookie()] = None) -> None:
        if not sessions.valid(pgf_session):
            raise HTTPException(401, "Log in first")

    Admin = Depends(admin)

    def person_or_404(person_id: int) -> Person:
        try:
            return store.get_person(person_id)
        except UnknownPersonError as exc:
            raise HTTPException(404, str(exc)) from exc

    @app.get("/", include_in_schema=False)
    def face_page() -> HTMLResponse:
        return HTMLResponse(page("face.html"))

    @app.get("/admin", include_in_schema=False)
    def admin_page() -> HTMLResponse:
        return HTMLResponse(page("admin.html"))

    @app.websocket("/ws")
    async def events(socket: WebSocket) -> None:
        await socket.accept()
        async with services.bus.subscribe() as queue:
            try:
                while True:
                    await socket.send_json(await queue.get())
            except (WebSocketDisconnect, RuntimeError):
                return

    @app.post("/api/talk", status_code=204)
    def talk() -> None:
        if services.on_talk is None:
            raise HTTPException(503, "Conversation is not running")
        services.on_talk()

    @app.get("/api/session")
    def session(pgf_session: Annotated[str | None, Cookie()] = None) -> dict[str, bool]:
        return {"enabled": sessions.enabled, "logged_in": sessions.valid(pgf_session)}

    @app.post("/api/login", status_code=204)
    def login(body: Login, response: Response) -> None:
        if not sessions.enabled:
            raise HTTPException(503, "Run `pgf setup` on the Pi to create an admin PIN")
        token = sessions.login(body.pin)
        if token is None:
            raise HTTPException(401, "Wrong PIN (or too many tries; wait a minute)")
        response.set_cookie(
            SESSION_COOKIE, token, max_age=SESSION_SECONDS, httponly=True, samesite="strict"
        )

    @app.post("/api/logout", status_code=204)
    def logout(response: Response, pgf_session: Annotated[str | None, Cookie()] = None) -> None:
        sessions.logout(pgf_session)
        response.delete_cookie(SESSION_COOKIE)

    monitor = SystemMonitor(data_path)

    @app.get("/api/system", dependencies=[Admin])
    def system() -> dict[str, Any]:
        return monitor.stats()

    @app.get("/api/robot", dependencies=[Admin])
    def robot() -> dict[str, Any]:
        config, secrets = services.config, services.config.secrets
        return {
            "assistant": config.brain.assistant_name,
            "owner": owner.name if (owner := store.owner()) else None,
            "claude_model": config.brain.model,
            "claude_key": secrets.anthropic_api_key is not None,
            "voice": config.audio_out.voice,
            "speech_model": config.audio_in.stt_model,
            "wake_word": config.wake.model,
            "wake_threshold": config.wake.threshold,
            "weather": config.office.located,
            "calendar": google.connected,
            "camera": services.camera is not None,
            "microphone": services.microphone is not None and services.microphone.connected,
        }

    settings_file = SettingsFile(services.config)

    @app.get("/api/settings", dependencies=[Admin])
    def settings() -> dict[str, Any]:
        try:
            return settings_file.describe()
        except SettingsError as exc:
            raise HTTPException(500, str(exc)) from exc

    @app.put("/api/settings", dependencies=[Admin])
    def change_settings(body: SettingsChange) -> dict[str, Any]:
        try:
            return settings_file.update(body.changes)
        except SettingsError as exc:
            raise HTTPException(422, str(exc)) from exc

    def calendar_json() -> dict[str, Any]:
        if not google.has_client:
            setup, detail = "client", "Needs a Google sign-in client first. Press Set up."
        elif not google.connected:
            setup, detail = "connect", "Ready. Press Connect and sign in with Google."
        else:
            setup, detail = "connected", "Read-only. Only while the camera recognizes the owner."
        return {
            "id": "calendar",
            "name": "Google Calendar",
            "connected": google.connected,
            "private": True,
            "setup": setup,
            "detail": detail,
        }

    def owner_json() -> dict[str, Any]:
        owner = store.owner()
        office = settings_file.effective().office
        return {
            "person": person_json(store, data_path, owner) if owner else None,
            "office": office.model_dump(),
            "connectors": [
                {
                    "id": "weather",
                    "name": "Weather",
                    "connected": office.located,
                    "private": False,
                    "detail": "Forecasts for the office address. Anyone can ask."
                    if office.located
                    else "Add the office address to turn it on.",
                },
                calendar_json(),
            ],
            "restart_needed": restart_needed(),
        }

    @app.get("/api/owner", dependencies=[Admin])
    def owner() -> dict[str, Any]:
        return owner_json()

    @app.put("/api/owner", dependencies=[Admin])
    def choose_owner(body: OwnerChoice) -> dict[str, Any]:
        if body.person_id is not None:
            person_or_404(body.person_id)
        store.set_owner(body.person_id)
        services.on_people_changed()
        return owner_json()

    @app.put("/api/owner/office", dependencies=[Admin])
    def set_office(body: OfficeAddress) -> dict[str, Any]:
        address, place = body.address, None
        if address:
            try:
                place = services.locate(address)
            except AddressNotFoundError as exc:
                raise HTTPException(422, f"Couldn't find that address. {exc}") from exc
            except HttpError as exc:
                raise HTTPException(502, f"The address lookup failed: {exc}") from exc
        settings_file.set_office(address, place)
        return owner_json()

    def restart_needed() -> bool:
        return bool(settings_file.describe()["restart_needed"] or env.changed)

    def keys_json() -> dict[str, Any]:
        return {
            "claude": {
                "set": bool(env.get(ANTHROPIC_KEY)),
                "last_four": env.last_four(ANTHROPIC_KEY),
            },
            "claude_keys_url": CLAUDE_KEYS_URL,
            "pin_lengths": [PIN_LENGTHS.start, PIN_LENGTHS.stop - 1],
            "restart_needed": restart_needed(),
        }

    @app.get("/api/keys", dependencies=[Admin])
    def keys() -> dict[str, Any]:
        return keys_json()

    @app.put("/api/keys/claude", dependencies=[Admin])
    def set_claude_key(body: ClaudeKey) -> dict[str, Any]:
        try:
            env.set(ANTHROPIC_KEY, services.check_claude_key(body.key))
        except KeyProblem as exc:
            raise HTTPException(422, str(exc)) from exc
        return keys_json()

    @app.delete("/api/keys/claude", dependencies=[Admin])
    def remove_claude_key() -> dict[str, Any]:
        env.set(ANTHROPIC_KEY, None)
        return keys_json()

    @app.put("/api/keys/pin")
    def change_pin(
        body: PinChange, pgf_session: Annotated[str | None, Cookie()] = None
    ) -> dict[str, Any]:
        if not sessions.valid(pgf_session):
            raise HTTPException(401, "Log in first")
        try:
            new = check_pin(body.new)
        except KeyProblem as exc:
            raise HTTPException(422, str(exc)) from exc
        if not sessions.change_pin(body.current, new, keep=pgf_session):
            raise HTTPException(403, "That isn't the current PIN")
        env.set(PIN_KEY, new)
        return keys_json()

    @app.get("/api/setup", dependencies=[Admin])
    def setup() -> list[dict[str, Any]]:
        office = settings_file.effective().office
        people = store.list_people()
        return [
            {
                "id": "claude",
                "optional": False,
                "label": "Add your Claude API key",
                "why": "She needs it to hold conversations.",
                "href": "#settings",
                "done": bool(env.get(ANTHROPIC_KEY)),
            },
            {
                "id": "owner",
                "optional": False,
                "label": "Tell her who owns the office",
                "why": "The owner's face unlocks private things like the calendar.",
                "href": "#owner",
                "done": store.owner() is not None,
            },
            {
                "id": "office",
                "optional": False,
                "label": "Add the office address",
                "why": "For local weather and the right time.",
                "href": "#owner",
                "done": office.located,
            },
            {
                "id": "calendar",
                "optional": True,
                "label": "Connect Google Calendar",
                "why": "So she can tell the owner what's next.",
                "href": "#owner",
                "done": google.connected,
            },
            {
                "id": "people",
                "optional": True,
                "label": "Add family and friends",
                "why": "So she greets them by name.",
                "href": "#people",
                "done": any(not p.owner for p in people),
            },
        ]

    @app.put("/api/calendar/client", dependencies=[Admin])
    def set_google_client(body: GoogleClient) -> dict[str, Any]:
        google.set_client(body.client_id, body.client_secret)
        return owner_json()

    @app.post("/api/calendar/connect", dependencies=[Admin])
    def connect_calendar() -> dict[str, str]:
        try:
            return {"url": google.start()}
        except CalendarError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/api/calendar/finish", dependencies=[Admin])
    def finish_calendar(body: ReturnedAddress) -> dict[str, Any]:
        try:
            google.finish(body.url)
        except CalendarError as exc:
            raise HTTPException(422, str(exc)) from exc
        except HttpError as exc:
            raise HTTPException(502, f"Google didn't accept the sign-in: {exc}") from exc
        return owner_json()

    @app.delete("/api/calendar", dependencies=[Admin])
    def disconnect_calendar() -> dict[str, Any]:
        google.disconnect()
        return owner_json()

    @app.post("/api/restart", status_code=202, dependencies=[Admin])
    def restart() -> None:
        if not restart_service():
            raise HTTPException(503, "The robot isn't running as a service, so restart it by hand")

    @app.get("/api/logs", dependencies=[Admin])
    def logs() -> list[str]:
        return recent_logs()

    def volume_control() -> Volume:
        if services.volume is None:
            raise HTTPException(503, "Volume control needs PipeWire (wpctl)")
        return services.volume

    @app.get("/api/volume", dependencies=[Admin])
    def volume() -> VolumeLevel:
        try:
            return VolumeLevel(percent=min(volume_control().get(), 100))
        except VolumeError as exc:
            raise HTTPException(503, str(exc)) from exc

    @app.put("/api/volume", dependencies=[Admin])
    def set_volume(body: VolumeLevel) -> VolumeLevel:
        try:
            volume_control().set(body.percent)
        except VolumeError as exc:
            raise HTTPException(503, str(exc)) from exc
        return body

    @app.get("/api/people", dependencies=[Admin])
    def people() -> list[dict[str, Any]]:
        return [person_json(store, data_path, p) for p in store.list_people()]

    @app.patch("/api/people/{person_id}", dependencies=[Admin])
    def update_person(person_id: int, body: PersonUpdate) -> dict[str, Any]:
        person_or_404(person_id)
        try:
            person = store.update_person(
                person_id,
                name=body.name,
                status=body.status,
                greeting=body.greeting or None,
                clear_greeting=body.greeting == "",
            )
        except DuplicateNameError as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        services.on_people_changed()
        return person_json(store, data_path, person)

    @app.delete("/api/people/{person_id}", status_code=204, dependencies=[Admin])
    def delete_person(person_id: int) -> None:
        person_or_404(person_id)
        store.delete_person(person_id)
        photo_path(data_path, person_id).unlink(missing_ok=True)
        services.on_people_changed()

    @app.get("/api/people/{person_id}/photo", dependencies=[Admin])
    def photo(person_id: int) -> FileResponse:
        path = photo_path(data_path, person_id)
        if not path.exists():
            raise HTTPException(404, "No photo")
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.get("/api/people/{person_id}/facts", dependencies=[Admin])
    def facts(person_id: int) -> list[dict[str, Any]]:
        person_or_404(person_id)
        return [{"id": f.id, "text": f.text} for f in store.list_facts(person_id)]

    @app.post("/api/people/{person_id}/facts", status_code=201, dependencies=[Admin])
    def add_fact(person_id: int, body: NewFact) -> dict[str, bool]:
        person_or_404(person_id)
        return {"added": store.add_fact(person_id, body.text)}

    @app.delete("/api/facts/{fact_id}", status_code=204, dependencies=[Admin])
    def delete_fact(fact_id: int) -> None:
        store.delete_fact(fact_id)

    @app.get("/api/visits", dependencies=[Admin])
    def visits() -> list[dict[str, Any]]:
        names = {p.id: p.name for p in store.list_people()}
        return [
            {
                "name": names.get(v.person_id, "?"),
                "seen_at": v.seen_at.isoformat(),
                "greeted": v.greeted,
            }
            for v in store.recent_visits()
        ]

    @app.post("/api/enroll", status_code=202, dependencies=[Admin])
    def start_enroll(body: EnrollRequest) -> None:
        if services.enroller is None:
            raise HTTPException(503, "No camera available for enrollment")
        if not services.enroller.start(body.name, replace=body.replace):
            raise HTTPException(409, "An enrollment is already running")

    @app.get("/api/enroll", dependencies=[Admin])
    def enroll_status() -> dict[str, Any] | None:
        status = services.enroller.status if services.enroller else None
        if status is None:
            return None
        return {
            "name": status.name,
            "running": status.running,
            "captured": status.progress.captured,
            "target": status.progress.target,
            "message": status.progress.message,
            "error": status.error,
            "saved": status.saved,
        }

    @app.get("/api/camera.mjpg", dependencies=[Admin])
    def camera_preview() -> StreamingResponse:
        if services.camera is None:
            raise HTTPException(503, "No camera")
        return StreamingResponse(
            mjpeg(services.camera), media_type="multipart/x-mixed-replace; boundary=frame"
        )

    return app


class Server(uvicorn.Server):
    """Stops on SIGINT/SIGTERM without re-raising them afterwards, so callers can clean up."""

    @contextmanager
    def capture_signals(self) -> Iterator[None]:
        loop = asyncio.get_running_loop()
        for sig in SHUTDOWN_SIGNALS:
            loop.add_signal_handler(sig, self.handle_exit, sig, None)
        try:
            yield
        finally:
            for sig in SHUTDOWN_SIGNALS:
                loop.remove_signal_handler(sig)


async def serve(app: FastAPI, config: WebConfig) -> None:
    server = Server(uvicorn.Config(app, host=config.host, port=config.port, log_level="warning"))
    await server.serve()
