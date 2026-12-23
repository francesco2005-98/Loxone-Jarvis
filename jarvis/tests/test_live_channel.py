"""The voice channel of a tablet stays open whatever a broken message or a failing recognition does."""

import pytest
from starlette.testclient import TestClient


@pytest.fixture
def voice(house):
    from jarvis.main import create_app

    house.auth.set_password("langes-passwort")
    with TestClient(create_app(house), client=("127.0.0.1", 1), base_url="http://localhost") as client:
        client.cookies.set("jarvis_session", house.auth.create_session("127.0.0.1"))
        with client.websocket_connect("/api/live/voice", headers={"origin": "http://localhost", "host": "localhost"}) as ws:
            assert ws.receive_json()["type"] == "state"
            yield ws


def still_there(ws) -> bool:
    ws.send_json({"type": "hello"})
    return ws.receive_json()["type"] == "ready"


@pytest.mark.parametrize("text", ["{kaputt", "[1, 2]", "null", '{"type": ["area"]}', '{"type": "area", "area": {"a": 1}}', "[" * 100_000])
def test_a_broken_message_does_not_close_the_channel(voice, text):
    voice.send_text(text)
    if '"area"' in text and text.startswith('{"type": "area"'):
        voice.receive_json()
    assert still_there(voice)


def test_a_failing_recognition_does_not_close_the_channel(voice, monkeypatch, caplog):
    from jarvis.voice.live import LiveSession

    def broken(self, data):
        raise RuntimeError("recognition failed")

    monkeypatch.setattr(LiveSession, "feed", broken)
    for _ in range(50):
        voice.send_bytes(b"\0" * 640)
    assert still_there(voice)
    assert sum("audio" in r.getMessage() for r in caplog.records) == 1  # Fifty packets a second must not fill the log.


def test_odd_packets_do_not_close_the_channel(voice):
    for size in (1, 3, 639, 641, 200_001):
        voice.send_bytes(b"\x7f" * size)
    assert still_there(voice)
