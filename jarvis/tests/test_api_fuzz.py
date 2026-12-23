"""Every route of the interface: guarded by the login, and never a server error, whatever is sent."""

import itertools
import json
import re

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from .test_api import H, login

# Reachable without a session on purpose: the login itself and the USB helper, which carries its own ticket.
OPEN = {("GET", "/api/session"), ("POST", "/api/setup"), ("POST", "/api/login"), ("POST", "/api/logout"),
        ("GET", "/api/mics/pair/helper/{token}"), ("POST", "/api/mics/pair/helper/{token}")}
PUBLIC_FILES = {"/", "/manifest.webmanifest", "/sw.js", "/jarvis-ca.crt", "/health"}

NASTY = [None, True, -1, 0, 1.5, 10**30, -(10**30), 1e308, float("nan"), float("inf"), "", " ", "x" * 100_000, "Küche 🏠", "\x00", "\ud800", "‮abc",
         "' OR 1=1 --", "<script>alert(1)</script>", "../../etc/passwd", [], [None], ["\ud800"], [["x"]], {}, {"a": {"b": []}}, {"": None}]
PATHS = ["x", "0", "-1", str(10**30), "a" * 3000, "%00", "%ED%A0%80", "%F0%9F%8F%A0", "..%2F..%2Fsecret.salt", "%27", "nan"]


def routes(app):
    """All routes of the app, included routers unfolded."""
    for route in app.routes:
        inner = getattr(route, "original_router", None)
        if inner is not None:
            yield from inner.routes
        else:
            yield route


def model_of(route):
    params = route.dependant.body_params
    return params[0].field_info.annotation if params else None


@pytest.fixture
def fuzz(dry_house, monkeypatch):
    from argon2 import PasswordHasher

    from jarvis import location, security
    from jarvis.brain.gemini import BrainUnavailable
    from jarvis.main import create_app
    from jarvis.voice.mics import PairError

    house, area, sent = dry_house

    def fails(error):
        async def call(*args, **kwargs):
            raise error
        return call

    async def nothing(*args, **kwargs):
        return False

    # Nothing here may leave the test: no map service, no voice, no board, no model, no audio server.
    monkeypatch.setattr(location, "_get", fails(location.LocationError("Kartendienst nicht erreichbar")))
    for name in ("models", "test"):
        monkeypatch.setattr(house.brain, name, fails(BrainUnavailable("Gemini nicht erreichbar")))
    for name in ("voices", "synthesize"):
        monkeypatch.setattr(house.piper, name, fails(RuntimeError("Piper nicht erreichbar")))
    monkeypatch.setattr(house.mics, "pair", fails(PairError("Board antwortet nicht")))
    monkeypatch.setattr(house.mcp, "test", fails(OSError("nicht erreichbar")))
    monkeypatch.setattr(house.audioserver, "test", nothing)
    monkeypatch.setattr(house.speech, "say", nothing)
    monkeypatch.setattr(house, "refresh_phrases", nothing)
    for part in (house.miniserver, house.audioserver):
        monkeypatch.setattr(part, "reconnect", lambda: None)
    monkeypatch.setattr(security, "_hasher", PasswordHasher(time_cost=1, memory_cost=8, parallelism=1))
    app = create_app(house)
    with TestClient(app, client=("192.168.1.5", 50000), base_url="https://jarvis.local", raise_server_exceptions=False) as client:
        yield client, app, house, area


def test_every_route_needs_a_session(fuzz):
    client, app, house, _ = fuzz
    house.auth.set_password("langes-passwort")
    seen = 0
    for route in routes(app):
        path = re.sub(r"\{\w+\}", "1", route.path)
        methods = getattr(route, "methods", None)
        if route.path.startswith("/static"):
            continue
        if methods is None:  # a live channel
            with pytest.raises(WebSocketDisconnect) as closed:
                with client.websocket_connect(path):
                    pass
            assert closed.value.code == 1008, path
            seen += 1
            continue
        for method in methods - {"HEAD", "OPTIONS"}:
            if (method, route.path) in OPEN or route.path in PUBLIC_FILES:
                continue
            answer = client.request(method, path, headers=H, json={} if method in ("POST", "PUT") else None)
            assert answer.status_code == 401, f"{method} {route.path} antwortet ohne Anmeldung mit {answer.status_code}"
            seen += 1
    assert seen > 55


def test_every_change_needs_the_custom_header(fuzz):
    client, app, _, _ = fuzz
    login(client)
    for route in routes(app):
        for method in (getattr(route, "methods", None) or set()) - {"GET", "HEAD", "OPTIONS"}:
            answer = client.request(method, re.sub(r"\{\w+\}", "1", route.path), json={})
            assert answer.status_code == 403, f"{method} {route.path}"


def test_a_foreign_page_cannot_open_the_live_channel(fuzz):
    client, *_ = fuzz
    login(client)
    cookie = f"jarvis_session={client.cookies['jarvis_session']}"
    for origin in ("https://boese.example", "https://jarvis.local.boese.example", "null"):
        for path in ("/api/live", "/api/live/voice"):
            with pytest.raises(WebSocketDisconnect):
                with client.websocket_connect(path, headers={"cookie": cookie, "origin": origin, "host": "jarvis.local"}):
                    pass


def bodies(model, house, area):
    """Valid-looking bodies with one wrong field at a time."""
    good = {"text": "Milch", "area": area.id, "area_id": area.id, "list": "Einkaufsliste", "enabled": True, "name": "Test", "ip": "192.168.1.9",
            "values": {}, "key": "loxone.password", "value": "x", "query": "Berlin", "lat": 1.0, "lon": 1.0, "source": "esp", "group": "light",
            "allowed": True, "mic_id": "m", "current": "langes-passwort", "password": "langes-passwort"}
    fields = list(model.model_fields)
    base = {f: good[f] for f in fields if f in good and model.model_fields[f].is_required()}
    yield {}
    for name, value in itertools.product(fields, NASTY):
        yield {**base, name: value}


def answered(response, what):
    """No server error, and a refusal is one plain German sentence."""
    assert response.status_code < 500 or response.status_code == 502, f"{what} -> {response.status_code} {response.text[:200]}"
    if response.status_code >= 400:
        data = response.json()
        message = data.get("detail") or data.get("error")
        assert isinstance(message, str) and message, f"{what} -> {response.text[:200]}"
        shown = " ".join([message, *map(str, (data.get("fields") or {}).values())])
        assert not re.search(r"\b(?:invalid|should|value|must|input|not found|could not|field|required|surrogates?|too (?:large|long)|codec|convert)\b", shown, re.I), \
            f"{what} -> {shown[:200]}"


def send(client, method, path, body):
    # json.dumps writes NaN, Infinity and lone surrogates the way a broken client would.
    return client.request(method, path, headers={**H, "Content-Type": "application/json"}, content=json.dumps(body).encode())


def test_wrong_input_is_never_a_server_error(fuzz):
    client, app, house, area = fuzz
    login(client)
    for route in routes(app):
        if route.path in ("/api/logout", "/api/login", "/api/password", "/api/setup") or not getattr(route, "methods", None):
            continue
        for method in route.methods - {"HEAD", "OPTIONS"}:
            what = f"{method} {route.path}"
            if not route.path.startswith("/api"):
                continue
            model = model_of(route)
            paths = [re.sub(r"\{\w+\}", p, route.path) for p in PATHS] if "{" in route.path else [route.path]
            for path in paths:
                answered(send(client, method, path, {}) if method != "GET" else client.get(path), f"{what} {path[:80]}")
            if model is None:
                continue
            target = {"/api/areas/{area_id}": f"/api/areas/{area.id}",
                      "/api/loxone/controls/{short_id}": f"/api/loxone/controls/{house.catalog.entries()[0].short_id}"}.get(route.path, paths[0])
            for raw in (b"", b"{", b"[]", b"null", b'"x"', b"\xff\xfe", b"[" * 5000):
                answered(client.request(method, target, headers={**H, "Content-Type": "application/json"}, content=raw), f"{what} {raw[:10]!r}")
            for body in bodies(model, house, area):
                answered(send(client, method, target, body), f"{what} {str(body)[:160]!a}")
    # The house still answers everything after all that.
    for route in routes(app):
        if "GET" in (getattr(route, "methods", None) or ()) and "{" not in route.path and route.path.startswith("/api"):
            assert client.get(route.path).status_code in (200, 404, 502), route.path


def test_wrong_settings_are_named_in_german(fuzz):
    from jarvis.settings import FIELDS, SECRET_KEYS

    client, _, house, _ = fuzz
    login(client)
    for key in FIELDS:
        for value in NASTY:
            answered(send(client, "PUT", "/api/settings", {"values": {key: value}}), f"{key} = {str(value)[:60]!a}")
            house.settings.get(key)
    for key, value in itertools.product(SECRET_KEYS, ("\ud800", "\x00", "x" * 501)):
        answered(send(client, "PUT", "/api/secrets", {"key": key, "value": value}), f"{key} = {value[:20]!a}")
    assert client.get("/api/settings").status_code == 200


def test_wrong_passwords_and_queries(fuzz, monkeypatch):
    from jarvis import api

    client, _, house, _ = fuzz
    real = api.asyncio.sleep
    monkeypatch.setattr(api.asyncio, "sleep", lambda seconds: real(0))
    login(client)
    for value in NASTY:
        for path, body in (("/api/login", {"password": value}), ("/api/password", {"current": value, "password": "langes-passwort"}),
                           ("/api/password", {"current": "langes-passwort", "password": value}), ("/api/setup", {"password": value})):
            house.auth.set_password("langes-passwort")
            token = house.auth.create_session("x")
            client.cookies.set("jarvis_session", token, domain="jarvis.local", path="/")
            answered(send(client, "POST", path, body), f"{path} {str(value)[:40]!a}")
    for query in ("limit=x", f"limit={10**30}", "limit=-5", "limit=", "before=nan", "before=inf", "before=x", "before=-1", "kind=%00", "kind=%ED%A0%80", "x[]=1"):
        for path in ("/api/logs", "/api/voice/traces"):
            token = house.auth.create_session("x")
            client.cookies.set("jarvis_session", token, domain="jarvis.local", path="/")
            answered(client.get(f"{path}?{query}"), f"{path}?{query}")
