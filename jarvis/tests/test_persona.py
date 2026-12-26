"""Jarvis or Friday: name, wake word, voice, manner and colour change together, and Jarvis stays exactly what he was."""

import asyncio
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from jarvis import persona
from jarvis.brain import phrases, prompt, saying, tools
from jarvis.brain.skills import talk
from jarvis.brain.tools import Turn
from jarvis.settings import SettingsError
from jarvis.voice.arbitration import AreaSession
from jarvis.voice.mics import Mic
from jarvis.voice.wake import says_name, split_wake, without_name

H = {"X-Jarvis": "1"}
HIS = re.compile(r"jarvis|butler|sehr wohl|zu diensten|verzeihung|wie sie wünschen|\bsir\b|ma'am|britisch|my apologies|very good", re.I)


def texts(thing):
    if isinstance(thing, str):
        yield thing
    elif isinstance(thing, dict):
        for value in thing.values():
            yield from texts(value)
    elif isinstance(thing, (list, tuple)):
        for value in thing:
            yield from texts(value)


def friday(house):
    house.settings.update({"assistant.persona": "friday"})


# ------------------------------------------------------------------ settings
def test_each_has_an_own_voice_and_prompt(house):
    his = {key: house.settings.get(key) for key in ("voice.de", "voice.en", "voice.speed", "gemini.system_prompt")}
    friday(house)
    assert persona.is_friday()
    assert house.settings.get("voice.de") == "de_DE-supertonic_f4-high"
    assert house.settings.get("gemini.system_prompt") == persona.FRIDAY_PROMPT
    house.settings.update({"voice.speed": 1.2, "gemini.system_prompt": "Du bist Friday und kurz angebunden."})
    house.settings.update({"assistant.persona": "jarvis"})
    assert {key: house.settings.get(key) for key in his} == his
    friday(house)
    assert house.settings.get("voice.speed") == 1.2
    assert house.settings.get("gemini.system_prompt").endswith("angebunden.")


def test_only_the_two_are_known(house):
    with pytest.raises(SettingsError):
        house.settings.update({"assistant.persona": "ultron"})
    assert persona.active() == "jarvis"


def test_the_choice_survives_a_restart(house):
    friday(house)
    persona.use("jarvis")
    house.settings._listeners.clear()

    async def scenario():
        await house.start()
        try:
            assert persona.is_friday()
        finally:
            await house.stop()

    asyncio.run(scenario())


def test_switching_clears_the_conversation_and_tells_the_pages(house):
    seen = []
    house.events.publish = lambda message: seen.append(message)
    session = AreaSession("a")
    session.history = [{"role": "user", "text": "Hallo"}]
    house.coordinator.sessions["a"] = session
    friday(house)
    assert session.history == []
    assert {"type": "persona", "persona": "friday"} in seen


# ----------------------------------------------------------------- wake word
@pytest.mark.parametrize("text", ["Friday, mach das Licht an", "Hey Friday, Licht an", "Fridi, wie spät ist es", "Feidi Licht aus", "Fraidei, stopp"])
def test_friday_hears_her_name(text):
    assert not split_wake(text)[0]
    persona.use("friday")
    woke, rest = split_wake(text)
    assert woke and "f" not in rest[:1].casefold()


@pytest.mark.parametrize("text", ["Freitag ist Müllabfuhr", "Freitags mach das Licht an", "Heute ist Freitag", "Freude am Kochen", "Frieda kommt heute",
                                  "Beide Lichter an", "Frei die Bahn", "Jarvis, mach das Licht an", "Weil die Sonne scheint", "Friseur am Montag", "Feinde überall"])
def test_what_is_not_her_name(text):
    persona.use("friday")
    assert not split_wake(text)[0]
    assert not says_name(text)


def test_jarvis_does_not_answer_to_friday():
    assert split_wake("Jarvis, Licht an") == (True, "Licht an")
    assert not says_name("Friday, Licht an")
    assert without_name("Jarvis Licht an").strip() == "Licht an"


def test_an_old_board_says_the_other_name():
    persona.use("friday")
    assert split_wake("Jarvis, setz Milch auf die Einkaufsliste", either=True) == (True, "setz Milch auf die Einkaufsliste")
    assert split_wake("Freitag ist Müllabfuhr", either=True) == (False, "")


def test_both_wake_models_are_there():
    for folder in ("jarvis/voice/models", "../firmware/models"):
        root = Path(__file__).parents[1] / folder
        for name in persona.NAMES:
            assert (root / f"{name}.tflite").stat().st_size > 10_000
            manifest = json.loads((root / f"{name}.json").read_text())
            assert manifest["model"] == f"{name}.tflite" and manifest["wake_word"].casefold() == name


def test_the_server_listens_with_her_model(house, tmp_path):
    assert house._wake_model().name == "jarvis.json"
    friday(house)
    assert house._wake_model().name == "friday.json"


@pytest.mark.parametrize(("heard", "after", "woke"), [
    ("Heute ist Freitag und wir kochen", "und wir kochen", False),  # The model takes the weekday for her name.
    ("Fahrdi mach das Licht an", "mach das Licht an", True),        # Kroko misspells the name, the model knew it.
    ("Freitag mach das Licht an", "mach das Licht an", True),
])
def test_live_tells_the_weekday_from_the_name(house, heard, after, woke):
    from jarvis.voice.live import LiveSession
    from jarvis.voice.stt import Transcript

    persona.use("friday")
    live = LiveSession.__new__(LiveSession)
    live.house = house
    house.wake_detector = SimpleNamespace(available=True, locate=lambda pcm: 16000)
    answers = iter([Transcript(heard, "de", 0.0, 0.0), Transcript(after, "de", 0.0, 0.0)])

    async def transcribe(pcm):
        return next(answers)

    live._transcribe = transcribe
    _, was, rest = asyncio.run(live._addressed(bytes(64000)))
    assert was is woke and rest == (after if woke else "")


# -------------------------------------------------------------------- boards
class Board:
    def __init__(self, *known, silent=False):
        self.known, self.silent, self.chosen, self.asked = known, silent, [], 0

    async def get_voice_assistant_configuration(self, timeout):
        self.asked += 1
        if self.silent:
            raise TimeoutError
        return SimpleNamespace(available_wake_words=[SimpleNamespace(id=k) for k in self.known], active_wake_words=list(self.known[:1]))

    async def set_voice_assistant_configuration(self, words):
        self.chosen.append(words)


def board(house, client):
    mic = Mic("m1", "jarvis-mic-a", "Küche", "aa", None, None, None, None)
    mic.client, mic.connected = client, True
    house.mics.mics["m1"] = mic
    return mic


def test_a_board_is_told_which_name_to_wait_for(house):
    client = Board("jarvis", "friday")
    mic = board(house, client)

    async def scenario():
        for key in ("friday", "jarvis"):
            house.settings.update({"assistant.persona": key})
            await asyncio.sleep(0.01)

    asyncio.run(scenario())
    assert client.chosen == [["friday"], ["jarvis"]]
    assert client.asked == 1
    assert mic.public()["knows_name"] is True


def test_an_old_board_keeps_its_name_and_says_so(house):
    client = Board("jarvis")
    mic = board(house, client)

    async def scenario():
        friday(house)
        await asyncio.sleep(0.01)

    asyncio.run(scenario())
    assert client.chosen == []  # An empty choice would leave the board deaf.
    assert mic.public()["knows_name"] is False


def test_a_board_that_does_not_answer_harms_nobody(house):
    mic = board(house, Board(silent=True))

    async def scenario():
        house.mics.apply_wake_word()
        await asyncio.sleep(0.01)

    asyncio.run(scenario())
    assert mic.public()["knows_name"] is True


@pytest.mark.parametrize(("at_work", "heard", "taken"), [("friday", "Friday", True), ("friday", "jarvis", True), ("jarvis", "friday", True), ("friday", "alexa", False)])
def test_a_wake_up_is_never_lost_to_the_wrong_name(house, at_work, heard, taken):
    persona.use(at_work)
    area = house.areas.create("Küche") if hasattr(house.areas, "create") else None
    mic = board(house, Board("jarvis", "friday"))
    mic.area_id = area.id if area else None
    reasons = []
    house.coordinator._nothing = lambda mic, reason, *a, **k: reasons.append(reason)
    house.mics.send = lambda *a, **k: None

    async def scenario():
        await house.coordinator.on_start(mic, "c", heard)
        await asyncio.sleep(0.01)
        for run in list(house.coordinator.runs.values()):
            house.coordinator._replace_run(run.mic.id)

    asyncio.run(scenario())
    assert any("unbekanntes Weckwort" in r for r in reasons) is not taken


# --------------------------------------------------------------- what she says
def test_nothing_of_the_butler_is_left_in_what_gemini_gets(house, monkeypatch):
    friday(house)
    for text in (house.settings.get("gemini.system_prompt"), persona.instructed(prompt.RULES), persona.instructed(phrases.GENERATE)):
        assert not HIS.search(text), HIS.findall(text)
    assert not [t for t in texts(house.brain.runner.declarations(True)) if HIS.search(t)]
    assert "FRIDAY" in house.settings.get("gemini.system_prompt") and "Iron-Man" in house.settings.get("gemini.system_prompt")


def test_the_whole_system_instruction_is_hers(dry_house):
    house, area, _ = dry_house
    turn = Turn(area=area, lang="de", text="Wer hat die Glühbirne erfunden?", person_id=None, session=AreaSession(area.id))
    assert "Butler" in house.brain.system_for(turn, True)
    friday(house)
    text = house.brain.system_for(turn, True)
    assert text.startswith("Du bist F.R.I.D.A.Y.")
    assert not HIS.search(text), HIS.findall(text)


def test_her_instant_answers(house):
    friday(house)
    for lines in texts(phrases.FRIDAY_DEFAULT):
        assert not HIS.search(lines), lines
    assert set(phrases.FRIDAY_DEFAULT["de"]) == set(phrases.DEFAULT["de"])
    said = {house.phrases.pick("switch_ack", "de", anrede=persona.address("sir")) for _ in range(30)}
    assert "Alles klar." in said and len(said) >= 8
    assert house.phrases.path.name == "phrases-friday.json"


def test_leads_and_address(house):
    assert saying.leads("de") is saying.LEADS["de"] and saying.lead() == "Sehr wohl."
    assert persona.address("sir") == "Sir" and persona.address("mam") == "Ma'am"
    friday(house)
    assert not [lead for lang in ("de", "en") for lead in saying.leads(lang) if HIS.search(lead)]
    assert saying.lead() == "Alles klar."
    assert persona.address("sir") == persona.address("mam") == persona.address("") is None


def test_friday_calls_nobody_boss(dry_house):
    house, area, _ = dry_house
    sir, named = (house.people.create(name, anrede, "Mag es warm.")["id"] for name, anrede in (("Tom", "sir"), ("Lea", "name")))
    assert house.people.address(sir)[0] == "Sir" and house.people.address(named)[0] == "Lea"
    friday(house)
    assert house.people.address(sir) == (None, "Tom", "Mag es warm.") and house.people.address(named)[0] == "Lea"
    for person in (None, sir, named):
        turn = Turn(area=area, lang="de", text="Wer bist du?", person_id=person, session=AreaSession(area.id))
        text = house.brain.system_for(turn, True)
        assert "Nenne niemanden „Boss“" in text and 'mit "Boss"' not in text
        assert person is None or "Mag es warm." in text
    assert "Boss" not in persona.instructed(phrases.GENERATE)


def test_small_talk_of_friday():
    persona.use("friday")
    for key, value in talk._FRIDAY.items():
        assert key in talk._TALK, key
        assert not re.search(r"butler|\bSir\b|zu Diensten", " ".join(value), re.I)


@pytest.fixture
def home(dry_house):
    house, area, sent = dry_house
    session = AreaSession(area.id)

    def say(text):
        reply, _ = asyncio.run(house.coordinator.handle_text(session, area, text, "de", None))
        house.coordinator.note_playback(session, reply, True)
        return reply

    return SimpleNamespace(house=house, say=say, sent=sent)


ORDERS = ["Friday, mach das Licht im Wohnzimmer an", "Wer bist du?", "Danke, Friday", "Mach das Licht im Bad aus", "Wie warm ist es im Wohnzimmer?",
          "Stell einen Timer auf fünf Minuten", "Mach werktags um 6:30 Uhr das Licht im Bad an", "Guten Morgen", "Gute Nacht, Friday", "Was kannst du?",
          "Setz Milch auf die Einkaufsliste", "Rückgängig", "Mach das Licht im Weltraum an", "Stell die Heizung im Bad auf hundert Grad",
          "Du bist blöd", "Erzähl mir einen Witz", "Wie heißt du?", "Kennst du Alexa?", "Weck mich morgen um sieben"]


def test_a_day_with_friday(home):
    friday(home.house)
    for text in ORDERS:
        reply = home.say(text)
        assert reply, text
        assert not re.search(r"Butler|Sehr wohl|Verzeihung|\bSir\b|Ma'am|zu Diensten|\bBoss\b", reply), (text, reply)
        assert "Jarvis" not in reply or "Jarvis hat das Haus vor mir" in reply, (text, reply)
    assert "Friday" in home.say("Wie ist dein Name?")
    assert home.sent, "her orders switch the (simulated) house"


def test_a_day_with_jarvis_has_no_friday(home):
    for text in ORDERS:
        reply = home.say(text.replace("Friday", "Jarvis"))
        assert reply and not re.search(r"Friday|\bBoss\b", reply), (text, reply)


def test_reasons_in_the_logs_carry_the_right_name(house):
    from jarvis import voicelog

    persona.use("friday")
    entry = voicelog.dropped(source="Live", area="Bad", reason="Wieder kein verwertbarer Satz, Jarvis fragt nicht weiter nach")
    assert entry["notes"][0].endswith("Friday fragt nicht weiter nach")


# ----------------------------------------------------------------- interface
@pytest.fixture
def client(house):
    from fastapi.testclient import TestClient
    from jarvis.main import create_app

    return TestClient(create_app(house), client=("192.168.1.5", 50000))


def test_the_pages_come_in_her_name_and_colour(client, house):
    page = client.get("/").text
    assert page == (Path(__file__).parents[1] / "jarvis/static/index.html").read_text("utf-8")
    assert client.get("/api/session").json()["persona"] == "jarvis"
    assert client.post("/api/setup", json={"password": "langes-passwort"}, headers=H).status_code == 200
    assert client.put("/api/settings", json={"values": {"assistant.persona": "friday"}}, headers=H).status_code == 200
    page = client.get("/").text
    assert 'data-persona="friday"' in page and "<title>Friday" in page and "Jarvis" not in page and "#f2c21b" not in page
    manifest = client.get("/manifest.webmanifest").json()
    assert manifest["name"] == "Friday"
    for path in [icon["src"] for icon in manifest["icons"]] + re.findall(r'href="(/static/img/[^"]+)"', page):
        assert "friday" in path and client.get(path).status_code == 200, path
    offline = client.get("/sw.js").text
    assert "FRIDAY IST NICHT ERREICHBAR" in offline and "Jarvis" not in offline
    assert client.get("/api/session").json()["persona"] == "friday"
    assert client.get("/api/settings").json()["values"]["assistant.persona"] == "friday"
    assert not [s for s in client.get("/api/people").json()["sentences"] if "Jarvis" in s]
