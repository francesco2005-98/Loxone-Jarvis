"""The page "Was kann ich sagen?": every example works, and trying one out changes nothing."""

import asyncio
import socket

import pytest

from jarvis import examples, tryout


@pytest.fixture
def client(dry_house, monkeypatch):
    from starlette.testclient import TestClient

    from jarvis.main import create_app

    house, area, sent = dry_house
    house.auth.set_password("langes-passwort")
    with TestClient(create_app(house), client=("127.0.0.1", 1), headers={"X-Jarvis": "1"}) as session:
        session.cookies.set("jarvis_session", house.auth.create_session("127.0.0.1"))
        yield session


def everything(house) -> dict:
    """The stored house, without the log of the interface."""
    tables = [r["name"] for r in house.db.all("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite%'")]
    return {name: house.db.all(f"SELECT * FROM {name}") for name in tables}


CHANGING = (
    "Mach das Licht im Büro an", "Alle Rollos im ganzen Haus runter", "Öffne das Garagentor", "Setz Milch auf die Einkaufsliste",
    "Stell einen Timer auf zehn Minuten", "Mach werktags um 6:30 Uhr das Licht im Bad an", "Merk dir, dass die Tonne donnerstags kommt",
    "Merk dir: Feierabend bedeutet Licht aus und Rollos runter", "Lösch alle Abläufe", "Musik an", "Wie hoch ist der Eiffelturm?",
)


def test_trying_out_changes_nothing_and_reaches_nobody(dry_house, monkeypatch):
    house, area, sent = dry_house
    house.lists.add("Einkaufsliste", ["Brot"])
    before, states = everything(house), dict(house.miniserver.values)

    def no_network(*_, **__):
        raise AssertionError("the copy opened a connection")

    async def scene():
        monkeypatch.setattr(asyncio.get_running_loop(), "create_connection", no_network)
        monkeypatch.setattr(socket.socket, "connect", no_network)
        return [await tryout.understand(house, text, area) for text in CHANGING]

    results = asyncio.run(scene())
    assert all(r["path"] == "lokal" for r in results[:-1]), [(r["text"], r["path"]) for r in results]
    assert results[-1]["path"] == "gemini" and results[-1]["reply"] == ""
    assert sent == [] and house.miniserver.values == states
    assert everything(house) == before
    assert house.coordinator.sessions == {} or all(s.pending is None for s in house.coordinator.sessions.values())


def test_a_gate_only_shows_the_question(dry_house):
    house, area, sent = dry_house
    result = asyncio.run(tryout.understand(house, "Jarvis, öffne das Garagentor", area))
    assert result["asks"] and result["text"] == "öffne das Garagentor" and not result["done"] and sent == []


def test_the_copy_holds_no_access_data(dry_house, tmp_path):
    house, _, _ = dry_house
    house.auth.set_password("langes-passwort")
    house.settings.update({"loxone.host": "192.0.2.10", "loxone.user": "jarvis"})
    house.secrets.set("loxone.password", "geheim")
    shadow = tryout._copy(house, tmp_path)
    try:
        assert not shadow.auth.has_password() and shadow.settings.get("loxone.host") == ""
        assert [r["key"] for r in shadow.db.all("SELECT key FROM secrets")] == ["_check"] and shadow.db.all("SELECT * FROM sessions") == []
        assert shadow.db.all("SELECT * FROM people") == []
    finally:
        shadow.db.close()


def test_nothing_stays_behind(dry_house, tmp_path, monkeypatch):
    house, area, _ = dry_house
    monkeypatch.setattr(tryout.tempfile, "tempdir", str(tmp_path))
    asyncio.run(tryout.understand(house, "Licht an", area))
    assert list(tmp_path.glob("jarvis-probe-*")) == []


def test_every_example_is_understood_in_the_house(dry_house):
    house, area, sent = dry_house
    house.settings.update({"house.lat": 48.1, "house.lon": 11.6, "house.location": "München"})

    async def scene():
        wrong = []
        for topic in examples.for_house(house):
            for sentence in topic["sentences"]:
                result = await tryout.understand(house, sentence, area)
                if result["path"] != ("gemini" if topic["gemini"] else "lokal") or "habe nichts" in result["reply"]:
                    wrong.append((sentence, result["path"], result["reply"], result["reason"]))
        return wrong

    assert asyncio.run(scene()) == []


def test_examples_fit_the_house(house, dry_house):
    titles = [t["title"] for t in examples.for_house(house)]
    assert "Tore" in titles and "Musik" in titles  # Nothing connected yet: everything is shown.
    full, _, _ = dry_house
    for entry in full.catalog.entries():
        if entry.group == "shading":
            full.catalog.update(entry.short_id, allowed=False)
    titles = [t["title"] for t in examples.for_house(full)]
    assert "Rollos und Beschattung" not in titles and "Licht" in titles


def test_the_page_over_the_interface(client, dry_house):
    _, _, sent = dry_house
    assert client.get("/api/examples").json()["topics"][0]["title"] == "Licht"
    result = client.post("/api/understand", json={"text": "Licht an"}).json()
    assert result["path"] == "lokal" and result["devices"] and sent == []
    assert client.post("/api/understand", json={"text": "  "}).status_code == 400


def test_notes_are_managed_line_by_line(client, dry_house):
    house, _, _ = dry_house
    person = house.people.create("Alex", "name", "Mag Jazz")
    house.settings.update({"house.notes": "Wir essen um 19 Uhr\nDie Katze heißt Mila"})
    assert client.post("/api/notes", json={"text": "  Die Tonne   kommt donnerstags "}).status_code == 200
    assert client.request("DELETE", "/api/notes", json={"text": "Wir essen um 19 Uhr"}).status_code == 200
    assert client.request("DELETE", "/api/notes", json={"text": "gibt es nicht"}).status_code == 404
    assert client.post("/api/notes", json={"text": "Kein Koriander", "person": person["id"]}).status_code == 200
    assert client.request("DELETE", "/api/notes", json={"text": "Mag Jazz", "person": person["id"]}).status_code == 200
    house_notes, own = client.get("/api/notes").json()["notes"]
    assert house_notes["items"] == ["Die Katze heißt Mila", "Die Tonne kommt donnerstags"]
    assert own["items"] == ["Kein Koriander"] and own["name"] == "Alex"
    full = "x" * 299
    codes = [client.post("/api/notes", json={"text": f"{full[:-2]}{i:02}"}).status_code for i in range(20)]
    assert 400 in codes and "Die Katze heißt Mila" in house.settings.get("house.notes")  # Never cut off.
