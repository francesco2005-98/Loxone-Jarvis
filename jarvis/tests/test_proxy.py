"""Behind a reverse proxy: Host rewritten, or no WebSocket at all."""

import pytest
from fastapi.testclient import TestClient

from jarvis import api
from jarvis.security import SESSION_COOKIE, own_page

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
    ({"host": "jarvis:8500", "x-forwarded-host": "jarvis.example", "origin": "https://jarvis.example"}, True),
    ({"host": "jarvis:8500", "sec-fetch-site": "same-origin", "origin": "https://jarvis.example"}, True),
    ({"host": "192.168.1.10:8500", "origin": "http://192.168.1.10:8500"}, True),
    ({"host": "jarvis:8500", "origin": "https://jarvis.example"}, False),
    ({"host": "jarvis:8500", "x-forwarded-host": "jarvis.example", "sec-fetch-site": "cross-site", "origin": "https://boese.example"}, False),
    ({"host": "jarvis.example", "sec-fetch-site": "same-site", "origin": "https://andere.example"}, False),
    ({"host": "jarvis.example", "origin": "null"}, False),
    ({"host": "jarvis.example:8443", "origin": "https://jarvis.example"}, False),
])
def test_only_own_pages_open_the_live_channel(headers, allowed):
    assert own_page(headers) is allowed


def test_the_channel_opens_behind_a_proxy_that_rewrites_the_host(client):
    headers = {"cookie": f"{SESSION_COOKIE}={client.cookies[SESSION_COOKIE]}", "origin": "https://jarvis.example", "host": "jarvis:8500",
               "x-forwarded-host": "jarvis.example", "x-forwarded-for": "192.168.1.7"}
    with client.websocket_connect("/api/live", headers=headers) as ws:
        assert ws.receive_json()["type"] == "hello"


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
