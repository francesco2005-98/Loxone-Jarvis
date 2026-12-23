"""Login limit, session life, live channels and settings that must not be wiped."""

import asyncio
import time

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from jarvis.brain.tools import Pending, Turn
from jarvis.security import SESSION_COOKIE, SESSION_TTL, LanOnlyMiddleware, _token_hash

from .test_api import H, client, login  # noqa: F401


def test_login_limit_holds_against_forged_addresses(client, monkeypatch):
    from jarvis import api

    async def no_wait(seconds): ...

    login(client)
    monkeypatch.setattr(api.asyncio, "sleep", no_wait)
    client.post("/api/logout", headers=H)
    codes = [
        client.post("/api/login", json={"password": "falsch-falsch"}, headers={**H, "X-Forwarded-For": f"192.168.7.{n}"}).status_code
        for n in range(1, 30)
    ]
    assert 429 in codes
    assert codes[-1] == 429


def test_session_in_use_does_not_expire(house):
    house.auth.set_password("langes-passwort")
    token = house.auth.create_session("x")
    soon = time.time() + 3600
    house.db.execute("UPDATE sessions SET expires_at = ? WHERE token_hash = ?", (soon, _token_hash(token)))
    assert house.auth.session_valid(token)
    assert house.db.one("SELECT expires_at FROM sessions")["expires_at"] > soon + SESSION_TTL / 2
    house.db.execute("UPDATE sessions SET expires_at = ?", (time.time() - 1,))
    assert not house.auth.session_valid(token)


@pytest.mark.parametrize("path", ["/api/live", "/api/live/voice"])
def test_logout_closes_open_live_channels(house, path):
    from jarvis.main import create_app

    with TestClient(create_app(house), client=("192.168.1.5", 50000), base_url="https://jarvis.local") as c:
        login(c)
        cookie = {"cookie": f"{SESSION_COOKIE}={c.cookies[SESSION_COOKIE]}", "origin": "https://jarvis.local", "host": "jarvis.local"}
        with c.websocket_connect(path, headers=cookie) as ws:
            if path.endswith("live"):
                ws.receive_json()
            c.post("/api/logout", headers=H)
            with pytest.raises(WebSocketDisconnect):
                for _ in range(20):
                    ws.receive_json()


def test_wiped_fields_are_refused_and_named(client, house):
    login(client)
    for key in ("gemini.model", "voice.de", "voice.en"):
        res = client.put("/api/settings", json={"values": {key: ""}}, headers=H)
        assert res.status_code == 400 and key in res.json()["fields"]
        assert house.settings.get(key)


def test_values_wiped_by_an_older_version_heal(house):
    from jarvis.settings import Settings

    house.settings._store("gemini.model", "")
    assert Settings(house.db).get("gemini.model")


def test_forged_host_header_stays_out_of_the_certificate(client, house):
    seen = []
    house.certs.observe = seen.append
    client.get("/api/session", headers={"host": "boese.example"})
    assert not seen
    login(client)
    client.get("/api/session", headers={"host": "jarvis.local"})
    assert seen == ["jarvis.local"]


def test_narrow_networks_keep_the_health_check():
    import ipaddress

    async def app(scope, receive, send): ...

    guard = LanOnlyMiddleware(app, (ipaddress.ip_network("192.168.5.0/24"),))
    assert any(ipaddress.ip_address("127.0.0.1") in n for n in guard.networks)


def test_too_short_initial_password_does_not_stop_the_house(house):
    import dataclasses

    house.config = dataclasses.replace(house.config, initial_password="kurz")
    house._use_initial_password()
    assert not house.auth.has_password()
    house.config = dataclasses.replace(house.config, initial_password="lang-genug-1")
    house._use_initial_password()
    assert house.auth.check_password("lang-genug-1")


def test_config_agent_keeps_the_answers_before_a_confirmation(house):
    types = pytest.importorskip("google.genai").types
    from types import SimpleNamespace as NS

    from jarvis.brain.config_agent import ConfigAgent

    tool = NS(gemini_name="lesen", name="lesen", description="", schema={}, read_only=True, saves_to_miniserver=False)

    async def tools():
        return [tool]

    async def call(name, args):
        return {"value": 42}

    house.mcp.tools, house.mcp.call = tools, call
    calls = [types.FunctionCall(name="lesen", args={}), types.FunctionCall(name="ask_confirmation", args={"summary": "Ich ändere X."})]
    content = types.Content(role="model", parts=[types.Part(function_call=c) for c in calls])
    seen = []

    async def generate(contents, config):
        seen.append(list(contents))
        if len(seen) == 1:
            return NS(candidates=[NS(content=content)], function_calls=calls, text="")
        return NS(candidates=[NS(content=types.Content(role="model", parts=[types.Part.from_text(text="Fertig.")]))], function_calls=[], text="Fertig.")

    brain = NS(_config=lambda *a: None, generate=generate)
    agent = ConfigAgent(house, brain)
    turn = Turn.__new__(Turn)
    turn.lang, turn.person_id, turn.pending = "de", None, None

    async def talk():
        result = await agent.run("X", turn)
        assert result["status"] == "needs_confirmation" and isinstance(turn.pending, Pending)
        assert await agent.resume(turn.pending, turn) == "Fertig."

    asyncio.run(talk())
    answers = [p.function_response.name for p in seen[1][-1].parts]
    assert answers == ["lesen", "ask_confirmation"]
