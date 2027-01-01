import asyncio
import re
import urllib.parse
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from pi_face_greeter.config import Secrets, StreetAddress, load_config
from pi_face_greeter.enrollment import photo_path
from pi_face_greeter.events import EventBus
from pi_face_greeter.gcal import TOKEN_URL, GoogleLink
from pi_face_greeter.geocode import AddressNotFoundError, Place
from pi_face_greeter.keys import EnvFile, KeyProblem
from pi_face_greeter.store import Store
from pi_face_greeter.web import MAX_LOGIN_FAILURES, Services, Sessions, create_app

PIN = "4321"


@pytest.fixture
def services(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Services]:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("ADMIN_PIN", PIN)
    config = load_config(tmp_path)
    with Store.open(tmp_path / "pgf.db") as store:
        yield Services(config=config, store=store, bus=EventBus())


@pytest.fixture
def client(services: Services) -> Iterator[TestClient]:
    with TestClient(create_app(services)) as test_client:
        yield test_client


def login(client: TestClient) -> None:
    assert client.post("/api/login", json={"pin": PIN}).status_code == 204


def test_pages_are_served(client: TestClient) -> None:
    assert "Robot face" in client.get("/").text
    assert "admin" in client.get("/admin").text
    assert client.get("/static/face.js").status_code == 200


def test_admin_api_requires_login(client: TestClient) -> None:
    assert client.get("/api/people").status_code == 401
    assert client.post("/api/login", json={"pin": "0000"}).status_code == 401
    assert client.get("/api/session").json() == {"enabled": True, "logged_in": False}
    login(client)
    assert client.get("/api/session").json()["logged_in"] is True
    assert client.get("/api/people").json() == []
    client.post("/api/logout")
    assert client.get("/api/people").status_code == 401


def test_admin_disabled_without_pin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ADMIN_PIN", raising=False)
    with Store.open(tmp_path / "pgf.db") as store:
        services = Services(config=load_config(tmp_path), store=store, bus=EventBus())
        with TestClient(create_app(services)) as client:
            assert client.get("/api/session").json()["enabled"] is False
            assert client.post("/api/login", json={"pin": ""}).status_code == 503


def test_sessions_lock_out_after_failures() -> None:
    sessions = Sessions(PIN)
    for _ in range(MAX_LOGIN_FAILURES):
        assert sessions.login("bad", now=0.0) is None
    assert sessions.login(PIN, now=1.0) is None
    token = sessions.login(PIN, now=100.0)
    assert token and sessions.valid(token, now=101.0)
    assert not sessions.valid(token, now=100.0 + 13 * 3600)


def test_people_crud(client: TestClient, services: Services) -> None:
    changes: list[str] = []
    services.on_people_changed = lambda: changes.append("changed")
    ava = services.store.add_person("Ava", status="pending")
    services.store.add_embedding(ava.id, "sface-2021dec", np.ones(128, dtype=np.float32))
    login(client)

    [person] = client.get("/api/people").json()
    assert person["name"] == "Ava"
    assert person["status"] == "pending"
    assert person["samples"] == 1

    updated = client.patch(
        f"/api/people/{ava.id}", json={"status": "active", "greeting": "Hey Ava!", "name": "Ava B"}
    ).json()
    assert (updated["status"], updated["greeting"], updated["name"]) == (
        "active",
        "Hey Ava!",
        "Ava B",
    )
    assert client.patch(f"/api/people/{ava.id}", json={"greeting": ""}).json()["greeting"] is None

    services.store.add_person("Ben")
    assert client.patch(f"/api/people/{ava.id}", json={"name": "ben"}).status_code == 409
    assert client.patch("/api/people/999", json={"name": "X"}).status_code == 404

    photo = photo_path(services.config.data_path, ava.id)
    photo.parent.mkdir(parents=True)
    photo.write_bytes(b"jpeg")
    assert client.get(f"/api/people/{ava.id}/photo").content == b"jpeg"
    assert client.delete(f"/api/people/{ava.id}").status_code == 204
    assert not photo.exists()
    assert [p["name"] for p in client.get("/api/people").json()] == ["Ben"]
    assert changes == ["changed"] * 3


def test_facts_and_visits(client: TestClient, services: Services) -> None:
    ava = services.store.add_person("Ava")
    services.store.record_visit(ava.id, greeted=True)
    login(client)
    assert client.post(f"/api/people/{ava.id}/facts", json={"text": "Plays hockey."}).json() == {
        "added": True
    }
    [fact] = client.get(f"/api/people/{ava.id}/facts").json()
    assert fact["text"] == "Plays hockey."
    assert client.delete(f"/api/facts/{fact['id']}").status_code == 204
    assert client.get(f"/api/people/{ava.id}/facts").json() == []
    [visit] = client.get("/api/visits").json()
    assert (visit["name"], visit["greeted"]) == ("Ava", True)


def test_enroll_and_camera_need_a_camera(client: TestClient) -> None:
    login(client)
    assert client.post("/api/enroll", json={"name": "Ava"}).status_code == 503
    assert client.get("/api/enroll").json() is None
    assert client.get("/api/camera.mjpg").status_code == 503


def test_talk(client: TestClient, services: Services) -> None:
    assert client.post("/api/talk").status_code == 503
    taps: list[bool] = []
    services.on_talk = lambda: taps.append(True)
    assert client.post("/api/talk").status_code == 204
    assert taps == [True]


def test_websocket_gets_sticky_and_live_events(client: TestClient, services: Services) -> None:
    services.bus.publish("state", state="idle")
    services.bus.publish("mouth", level=0.5)
    with client.websocket_connect("/ws") as socket:
        assert socket.receive_json() == {"type": "state", "state": "idle"}
        services.bus.publish("mouth", level=0.7)
        assert socket.receive_json() == {"type": "mouth", "level": 0.7}


async def test_bus_drops_oldest_when_full() -> None:
    bus = EventBus()
    bus.bind(asyncio.get_running_loop())
    async with bus.subscribe() as queue:
        for level in range(300):
            bus.publish("mouth", level=level)
        await asyncio.sleep(0)
        assert queue.qsize() == 256
        assert (await queue.get())["level"] == 44


def test_pages_and_scripts_are_revalidated(client: TestClient) -> None:
    assert client.get("/").headers["cache-control"] == "no-cache"
    assert client.get("/static/face.css").headers["cache-control"] == "no-cache"


def test_face_page_scripts_all_load(client: TestClient) -> None:
    scripts = re.findall(r'src="(/static/[^"]+)"', client.get("/").text)
    for name in ("dreams.js", "chat.js"):
        assert any(f"/{name}" in script for script in scripts), name
    for script in scripts:
        assert client.get(script).status_code == 200, script


def test_page_links_change_when_the_files_do(client: TestClient) -> None:
    html = client.get("/").text
    assert re.search(r'href="/static/face\.css\?v=[0-9a-f]{12}"', html)
    assert re.search(r'src="/static/face\.js\?v=[0-9a-f]{12}"', html)
    assert re.search(r'/static/admin\.css\?v=[0-9a-f]{12}"', client.get("/admin").text)


class FakeVolume:
    def __init__(self) -> None:
        self.percent = 10

    def get(self) -> int:
        return self.percent

    def set(self, percent: int) -> None:
        self.percent = percent


def test_admin_reads_and_sets_the_volume(services: Services, client: TestClient) -> None:
    assert client.get("/api/volume").status_code == 401
    login(client)
    assert client.get("/api/volume").status_code == 503, "no volume control off the Pi"
    services.volume = FakeVolume()  # type: ignore[assignment]
    assert client.get("/api/volume").json() == {"percent": 10}
    assert client.put("/api/volume", json={"percent": 60}).json() == {"percent": 60}
    assert services.volume.percent == 60  # type: ignore[union-attr]
    assert client.put("/api/volume", json={"percent": 101}).status_code == 422


def test_admin_sees_system_health_robot_settings_and_logs(client: TestClient) -> None:
    for path in ("/api/system", "/api/robot", "/api/logs"):
        assert client.get(path).status_code == 401
    login(client)
    stats = client.get("/api/system").json()
    assert stats["disk"]["total"] > 0 and stats["cores"] >= 1
    assert {"temperature_c", "throttling", "memory", "app"} <= set(stats)
    robot = client.get("/api/robot").json()
    assert robot["assistant"] == "Freyja" and robot["claude_key"] is False
    assert robot["microphone"] is False
    assert isinstance(client.get("/api/logs").json(), list)


def test_admin_edits_settings_and_restart_needs_a_service(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("INVOCATION_ID", raising=False)
    assert client.get("/api/settings").status_code == 401
    login(client)
    described = client.get("/api/settings").json()
    assert {s["key"] for s in described["settings"]} >= {"wake.threshold", "audio_out.voice"}
    changed = client.put("/api/settings", json={"changes": {"wake.patience": 4}}).json()
    assert changed["values"]["wake.patience"] == 4 and changed["restart_needed"]
    bad = client.put("/api/settings", json={"changes": {"wake.patience": 0}})
    assert bad.status_code == 422
    assert client.post("/api/restart").status_code == 503


def test_admin_sets_the_owner_and_locates_the_office(
    client: TestClient, services: Services
) -> None:
    def locate(address: StreetAddress) -> Place:
        if address.street == "nowhere":
            raise AddressNotFoundError("no match")
        return Place(38.9, -77.0, "area", "America/New_York")

    services.locate = locate
    assert client.get("/api/owner").status_code == 401
    login(client)
    empty = client.get("/api/owner").json()
    assert empty["person"] is None and empty["office"]["address"] is None
    assert [c["id"] for c in empty["connectors"]] == ["weather", "calendar"]

    todd = services.store.add_person("Todd")
    chosen = client.put("/api/owner", json={"person_id": todd.id}).json()
    assert chosen["person"]["name"] == "Todd" and chosen["person"]["owner"]
    assert client.put("/api/owner", json={"person_id": 999}).status_code == 404

    office = {"street": " 1 Main St ", "city": "Springfield", "state": "IL", "zip_code": "62701"}
    located = client.put("/api/owner/office", json={"address": office}).json()
    assert located["office"] == {
        "address": {**office, "street": "1 Main St"},
        "latitude": 38.9,
        "longitude": -77.0,
        "precision": "area",
        "timezone": "America/New_York",
    }
    assert located["connectors"][0]["connected"] and located["restart_needed"]
    nowhere = {**office, "street": "nowhere"}
    assert client.put("/api/owner/office", json={"address": nowhere}).status_code == 422
    blank_city = {**office, "city": " "}
    assert client.put("/api/owner/office", json={"address": blank_city}).status_code == 422
    cleared = client.put("/api/owner/office", json={"address": None}).json()
    assert cleared["office"]["latitude"] is None


def test_admin_connects_google_calendar(
    client: TestClient, services: Services, tmp_path: Path
) -> None:
    services.google = GoogleLink(
        EnvFile(tmp_path / ".env", Secrets()),
        8765,
        lambda url, **_: {"refresh_token": "r"} if url == TOKEN_URL else {},
    )
    with TestClient(create_app(services)) as app:
        assert app.post("/api/calendar/connect").status_code == 401
        login(app)
        calendar = app.get("/api/owner").json()["connectors"][1]
        assert calendar["setup"] == "client" and not calendar["connected"]
        assert app.post("/api/calendar/connect").status_code == 409

        client_keys = {"client_id": "id.apps.googleusercontent.com", "client_secret": "secret"}
        assert (
            app.put("/api/calendar/client", json=client_keys).json()["connectors"][1]["setup"]
            == "connect"
        )
        url = app.post("/api/calendar/connect").json()["url"]
        state = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))["state"]
        pasted = f"http://127.0.0.1:8765/?code=abc&state={state}"
        assert app.post("/api/calendar/finish", json={"url": "nonsense"}).status_code == 422
        connected = app.post("/api/calendar/finish", json={"url": pasted}).json()
        assert connected["connectors"][1]["setup"] == "connected" and connected["restart_needed"]
        assert app.get("/api/robot").json()["calendar"] is True
        assert app.delete("/api/calendar").json()["connectors"][1]["setup"] == "connect"


def test_changing_the_pin_logs_out_every_other_session() -> None:
    sessions = Sessions(PIN)
    mine, other = sessions.login(PIN, now=0.0), sessions.login(PIN, now=0.0)
    assert not sessions.change_pin("wrong", "246810", keep=mine, now=1.0)
    assert sessions.change_pin(PIN, "246810", keep=mine, now=1.0)
    assert sessions.valid(mine, now=2.0) and not sessions.valid(other, now=2.0)
    assert sessions.login(PIN, now=3.0) is None and sessions.login("246810", now=3.0)


def test_admin_manages_the_claude_key_and_pin(client: TestClient, services: Services) -> None:
    good = "sk-ant-api03-good-key-1234"

    def check(key: str) -> str:
        if key.strip() != good:
            raise KeyProblem("Anthropic didn't accept that key.")
        return key.strip()

    services.check_claude_key = check
    with TestClient(create_app(services)) as app:
        assert app.get("/api/keys").status_code == 401
        assert app.put("/api/keys/pin", json={"current": PIN, "new": "246810"}).status_code == 401
        login(app)
        assert app.get("/api/keys").json()["claude"] == {"set": False, "last_four": None}
        bad = app.put("/api/keys/claude", json={"key": "sk-ant-nope"})
        assert bad.status_code == 422 and "didn't accept" in bad.json()["detail"]
        saved = app.put("/api/keys/claude", json={"key": good}).json()
        assert saved["claude"] == {"set": True, "last_four": "1234"} and saved["restart_needed"]
        assert good not in app.get("/api/keys").text, "the key never goes back to the browser"
        assert app.delete("/api/keys/claude").json()["claude"]["set"] is False

        weak = app.put("/api/keys/pin", json={"current": PIN, "new": "12"})
        assert weak.status_code == 422
        wrong = app.put("/api/keys/pin", json={"current": "0000", "new": "246810"})
        assert wrong.status_code == 403
        assert app.put("/api/keys/pin", json={"current": PIN, "new": "246810"}).status_code == 200
        assert app.get("/api/keys").status_code == 200, "this session stays logged in"
        assert app.post("/api/login", json={"pin": PIN}).status_code == 401
        assert app.post("/api/login", json={"pin": "246810"}).status_code == 204


def test_setup_checklist(client: TestClient, services: Services) -> None:
    login(client)
    items = {item["id"]: item["done"] for item in client.get("/api/setup").json()}
    assert items == {
        "claude": False,
        "owner": False,
        "office": False,
        "calendar": False,
        "people": False,
    }
    services.store.set_owner(services.store.add_person("Todd").id)
    services.store.add_person("Kai")
    items = {item["id"]: item["done"] for item in client.get("/api/setup").json()}
    assert items["owner"] and items["people"] and not items["claude"]
