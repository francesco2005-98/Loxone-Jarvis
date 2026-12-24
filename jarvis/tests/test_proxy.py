"""Behind a reverse proxy: Host rewritten, or no WebSocket at all."""

import time

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from jarvis import api
from jarvis.security import SESSION_COOKIE, live_ticket, own_page

H = {"X-Jarvis": "1"}


@pytest.fixture
def client(house):
    from jarvis.main import create_app

    house.auth.set_password("langes-passwort")
    with TestClient(create_app(house), client=("172.18.0.2", 50000), base_url="https://jarvis.example") as c:
        assert c.post("/api/login", json={"password": "langes-passwort"}, headers=H).status_code == 200
        yield c


@pytest.mark.parametrize("headers, allowed", [
    ({"host": "jarvis.example", "origin": "https://jarvis.example"}, True),
    ({"host": "Jarvis.Example:443", "origin": "https://jarvis.example"}, True),
    ({"host": "jarvis:8510", "x-forwarded-host": "jarvis.example", "origin": "https://jarvis.example"}, True),
    ({"host": "192.168.1.10:8510", "origin": "http://192.168.1.10:8510"}, True),
    ({"host": "jarvis:8510", "origin": "https://jarvis.example"}, False),
    ({"host": "jarvis:8510", "x-forwarded-host": "jarvis.example", "sec-fetch-site": "cross-site", "origin": "https://boese.example"}, False),
    ({"host": "jarvis.example", "sec-fetch-site": "same-site", "origin": "https://andere.example"}, False),
    ({"host": "jarvis.example", "origin": "null"}, False),
    ({"host": "jarvis.example:8443", "origin": "https://jarvis.example"}, False),
])
def test_only_own_pages_open_the_live_channel(headers, allowed):
    assert own_page(headers) is allowed


def test_the_channel_opens_behind_a_proxy_that_rewrites_the_host(client):
    headers = {"cookie": f"{SESSION_COOKIE}={client.cookies[SESSION_COOKIE]}", "origin": "https://jarvis.example", "host": "jarvis:8510",
               "x-forwarded-host": "jarvis.example", "x-forwarded-for": "192.168.1.7"}
    with client.websocket_connect("/api/live", headers=headers) as ws:
        assert ws.receive_json()["type"] == "hello"


@pytest.mark.parametrize("path", ["/api/live", "/api/live/voice"])
def test_a_proxy_that_hides_the_name_needs_the_ticket(client, path):
    headers = {"cookie": f"{SESSION_COOKIE}={client.cookies[SESSION_COOKIE]}", "origin": "https://jarvis.example", "host": "jarvis:8510"}
    ticket = client.get("/api/live/ticket").json()["ticket"]
    with client.websocket_connect(f"{path}?ticket={ticket}", headers=headers) as ws:
        assert ws.receive_json()["type"] in ("hello", "state")
    for wrong in ("", "?ticket=", f"?ticket={ticket[:-1]}", "?ticket=ä"):
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect(path + wrong, headers=headers):
                pass
    stranger = {**headers, "cookie": f"{SESSION_COOKIE}=falsch"}
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(f"{path}?ticket={live_ticket('falsch')}", headers=stranger):
            pass


def test_speaking_works_without_websocket(client, house):
    line = "/api/live/voice/" + client.post("/api/live/voice", headers=H).json()["id"]
    assert client.get(line).json()["messages"][0] == {"type": "state", "phase": "idle"}
    session = next(iter(house.live_sessions))
    heard = []
    session.feed = heard.append
    client.post(line, content=b"\1\0" * 1600, headers={**H, "Content-Type": "application/octet-stream"})
    assert heard == [b"\1\0" * 1600]
    client.post(line, json={"type": "hello", "area": ""}, headers=H)
    assert client.get(line).json()["messages"][0]["type"] == "ready"
    assert client.post(line, content=b"{", headers={**H, "Content-Type": "application/json"}).status_code == 400
    assert client.post(line, json={"type": "bye"}, headers=H).status_code == 200
    for _ in range(50):
        if not house.live_sessions:
            break
        time.sleep(0.02)
    assert not house.live_sessions and client.get(line).status_code == 404


def test_a_closed_tab_is_forgotten_and_nobody_else_listens(client, house, monkeypatch):
    line = "/api/live/voice/" + client.post("/api/live/voice", headers=H).json()["id"]
    mine = client.cookies[SESSION_COOKIE]
    client.post("/api/login", json={"password": "langes-passwort"}, headers=H)
    assert client.cookies[SESSION_COOKIE] != mine and client.get(line).status_code == 404
    monkeypatch.setattr(api, "VOICE_FORGET_S", 0.0)
    for _ in range(60):
        if not house.live_sessions:
            break
        time.sleep(0.05)
    assert not house.live_sessions


def test_messages_arrive_without_websocket(client, house, monkeypatch):
    first = client.get("/api/live/poll").json()
    assert first["messages"][0]["type"] == "hello" and "status" in first["messages"][0]
    house.events.publish({"type": "phase", "n": 1})
    house.events.publish({"type": "phase", "n": 2})
    second = client.get("/api/live/poll", params={"id": first["id"]}).json()
    assert [m["n"] for m in second["messages"]] == [1, 2] and second["id"] == first["id"]
    monkeypatch.setattr(api, "POLL_WAIT_S", 0.01)
    assert client.get("/api/live/poll", params={"id": first["id"]}).json()["messages"][0]["type"] == "status"


def test_a_browser_that_fell_behind_starts_over_and_nobody_reads_along(client, house):
    first = client.get("/api/live/poll").json()["id"]
    for number in range(600):
        house.events.publish({"type": "phase", "n": number})
    assert client.get("/api/live/poll", params={"id": first}).json() == {"id": "", "messages": []}
    mine = client.get("/api/live/poll").json()["id"]
    client.post("/api/login", json={"password": "langes-passwort"}, headers=H)  # another session
    assert client.get("/api/live/poll", params={"id": mine}).json()["id"] != mine
    client.cookies.clear()
    assert client.get("/api/live/poll", params={"id": mine}).status_code == 401


def test_forgotten_browsers_leave_nothing_behind(client, house, monkeypatch):
    before = len(house.events._subscribers)
    for _ in range(api.POLL_MAX + 5):
        client.get("/api/live/poll")
    assert len(house.events._subscribers) - before <= api.POLL_MAX
    monkeypatch.setattr(api, "POLL_FORGET_S", -1)
    client.get("/api/live/poll")
    assert len(house.events._subscribers) - before == 1
