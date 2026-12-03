"""Normalisation, slot understanding, routing and error messages of the local path."""

import asyncio
from pathlib import Path

import pytest

from jarvis.brain import normalize, saying, slots
from jarvis.brain.aliases import Aliases
from jarvis.loxone.client import NotConnected
from jarvis.voice.arbitration import AreaSession


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


@pytest.fixture(scope="module")
def eval_house():
    from benchmarks.eval_house import build

    house, area, sent = build()
    house.brain._genai = lambda: (_ for _ in ()).throw(AssertionError("Gemini must not be asked"))
    yield house, area, sent
    run(house.brain.close())


ROOMS = {"küche": "Küche", "wohnzimmer": "Wohnzimmer", "bad": "Bad", "esszimmer": "Esszimmer", "büro": "Büro",
         "schlafzimmer": "Schlafzimmer"}


def norm(text):
    return normalize.rooms(normalize.basic(text), ROOMS, saying.room_phrase)


# --------------------------------------------------------------- normalisation
def test_filler_words_wake_word_and_numbers():
    assert norm("Jarvis, könntest du bitte mal das Küchenlicht auf zwanzig Prozent dimmen, danke") == \
        "das licht in der küche auf 20 prozent dimmen"
    assert norm("Mach bitte das Licht im Büro aus, ja") == "mach das licht im büro aus"
    assert norm("Heizung im Bad auf einundzwanzig komma fünf Grad") == "heizung im bad auf 21.5 grad"
    assert norm("Licht auf 20 %") == "licht auf 20 prozent"


def test_words_that_look_like_numbers_stay_words():
    assert norm("Mach ein Licht an") == "mach ein licht an", "an is not the English 'an' = 1, ein stays an article"
    assert norm("Schließ das Fenster") == "schließ das fenster", "ß survives"
    assert norm("Rollo auf halb") == "rollo auf halb"


def test_rooms_in_compounds_and_without_preposition():
    assert norm("Küchenlicht aus") == "licht in der küche aus"
    assert norm("Badlicht an") == "licht im bad an"
    assert norm("Küche Licht aus") == "licht in der küche aus"
    assert norm("Licht Küche an") == "licht in der küche an"
    assert norm("Esszimmer Licht auf fünfzig") == "licht im esszimmer auf 50"
    assert norm("Wie heißt die Küche in Italien") == "wie heißt die küche in italien", "no room phrase inside a question"


def test_a_wish_for_light_means_on():
    assert norm("Ich hätte gern Licht im Esszimmer") == "licht im esszimmer an"
    assert norm("Mach mal Licht in der Küche") == "licht in der küche an"
    assert norm("Bitte in der Küche Licht machen") == "licht in der küche an"
    assert norm("Mach mir einen Vorschlag fürs Abendessen") == "mach mir einen vorschlag fürs abendessen"


# --------------------------------------------------------------- aliases
def test_aliases_from_the_data_volume_win_and_reload(tmp_path):
    aliases = Aliases(tmp_path)
    assert aliases.room_names(["Wohnzimmer"])["stube"] == "Wohnzimmer"
    assert aliases.floor("unten") is None
    (tmp_path / "aliases.yaml").write_text("rooms:\n  Wohnzimmer: [Salon]\nfloors:\n  unten: [Wohnzimmer, Küche]\n", "utf-8")
    assert aliases.room_names(["Wohnzimmer"])["salon"] == "Wohnzimmer"
    assert aliases.floor("Unten") == ["Wohnzimmer", "Küche"]
    (tmp_path / "aliases.yaml").write_text("rooms: [kaputt", "utf-8")
    assert "wohnzimmer" in aliases.room_names(["Wohnzimmer"]), "a broken file never stops the assistant"


def test_a_room_alias_switches_the_real_room(eval_house):
    house, area, sent = eval_house
    reply, done = run(house.coordinator.handle_text(AreaSession(area.id), area, "Licht in der Stube aus", "de", "eval"))
    assert done == ["Lichtsteuerung Wohnzimmer: off"]
    reply, done = run(house.coordinator.handle_text(AreaSession(area.id), area, "Licht im Arbeitszimmer aus", "de", "eval"))
    assert done == ["Lichtsteuerung Büro: off"]


# --------------------------------------------------------------- slots
@pytest.mark.parametrize("question", [
    "wie funktioniert eine wärmepumpe", "was bedeutet licht an der ampel bei gelb", "wie öffnet man ein garagentor bei stromausfall",
    "warum geht das licht in meinem auto nicht aus", "schalte einen gang runter", "welche fenster lassen am meisten wärme durch",
    "ist es gesund bei offenem fenster zu schlafen", "wie stelle ich eine heizung richtig ein", "wie kalt ist es am nordpol",
    "sind raffstores besser als rollläden", "mach dir keine sorgen", "wie viel energie spart ein raffstore",
])
def test_open_questions_are_never_orders(eval_house, question):
    house, area, sent = eval_house
    assert slots.understand(question, house, area, house.coordinator.room_names()) is None


def test_orders_in_any_word_order(eval_house):
    house, area, sent = eval_house
    names = house.coordinator.room_names()
    got = slots.understand("mach im bad die heizung auf 23 grad", house, area, names)
    assert (got.command.kind, got.command.action, got.command.value, got.command.room) == ("climate", "temperature", 23.0, "Bad")
    got = slots.understand("pendelleuchte auf 70 prozent", house, area, names)
    assert [e.name for e in got.entries] == ["Pendelleuchte"] and got.command.value == 70
    got = slots.understand("im schlafzimmer 1 grad kälter", house, area, names)
    assert (got.command.action, got.command.value) == ("warmer", -1.0), "the heating, though no device was named"
    got = slots.understand("lamellen im büro auf 30 prozent", house, area, names)
    assert got.command.kind == "slat" and [e.name for e in got.entries] == ["Raffstore Büro"]


def test_status_questions(eval_house):
    house, area, sent = eval_house
    names = house.coordinator.room_names()
    assert slots.understand("brennt in der küche noch licht", house, area, names).command.device == "light"
    assert slots.understand("ist das dachfenster offen", house, area, names).command.device == "Dachfenster Bad"
    assert slots.understand("ist es im bad warm genug", house, area, names).command.kind == "temp"
    assert slots.understand("wie warm ist es in rom", house, area, names) is None, "Rom is no room of the house"


@pytest.mark.parametrize("sentence, part", [
    ("mach das licht im keller an", "Keller"), ("schalte die kaffeemaschine ein", "Kaffeemaschine"),
    ("mach das nachttischlicht an", "Nachttisch"), ("mach unten alle lichter aus", "unten"),
    ("wandstrahler wieder aus", "wand"), ("stimmung disco", "Disco"), ("küche auf 25 prozent", "Beschattung"),
])
def test_about_the_house_but_unclear_gets_a_question(eval_house, sentence, part):
    house, area, sent = eval_house
    got = slots.understand(sentence, house, area, house.coordinator.room_names())
    assert got is not None and got.question and got.question.endswith("?") and part.casefold() in got.question.casefold()


def test_several_equal_devices_are_offered_and_the_answer_switches(eval_house):
    house, area, sent = eval_house
    session = AreaSession(area.id)
    reply, done = run(house.coordinator.handle_text(session, area, "Mach das Nachttischlicht an", "de", "eval"))
    assert "Nachttisch links" in reply and "Nachttisch rechts" in reply and not done
    reply, done = run(house.coordinator.handle_text(session, area, "Nachttisch rechts", "de", "eval"))
    assert done == ["Nachttisch rechts: on"]


# --------------------------------------------------------------- errors stay local and are explained
def test_a_miniserver_problem_is_explained_not_sent_to_gemini(eval_house):
    house, area, sent = eval_house
    original = house.miniserver.command

    async def offline(uuid, cmd):
        raise NotConnected("Miniserver gerade nicht verbunden")

    house.miniserver.command = offline
    try:
        reply, done = run(house.coordinator.handle_text(AreaSession(area.id), area, "Licht in der Küche an", "de", "eval"))
    finally:
        house.miniserver.command = original
    assert "nicht erreichbar" in reply and not done


def test_music_without_an_audio_zone_says_so(eval_house):
    house, area, sent = eval_house
    zone = area.zone_uuid
    house.areas.update(area.id, zone_uuid=None)
    try:
        here = house.areas.get(area.id)
        reply, _ = run(house.coordinator.handle_text(AreaSession(area.id), here, "Mach die Musik leiser", "de", "eval"))
    finally:
        house.areas.update(area.id, zone_uuid=zone)
    assert "keine Audio-Zone" in reply


def test_darker_with_an_unknown_level_asks_for_a_value(eval_house):
    house, area, sent = eval_house
    key = "s-buero-mv"
    level = house.miniserver.values.pop(key)
    try:
        reply, done = run(house.coordinator.handle_text(AreaSession(area.id), area, "Mach das Licht im Büro dunkler", "de", "eval"))
    finally:
        house.miniserver.values[key] = level
    assert reply.endswith("?") and "Prozent" in reply and not done


# --------------------------------------------------------------- targets on the test sets
@pytest.mark.parametrize("cases", ["routing_cases.tsv", "routing_holdout.tsv"])
def test_routing_targets_hold(cases):
    from benchmarks.routing_eval import evaluate, load, summary

    result = summary(evaluate(load(Path(__file__).parent / cases)))
    assert result["lokal_prozent"] >= 90
    assert result["falsch_geschaltet"] == 0, "a wrongly switched device is worse than a detour via Gemini"
    assert result["fehlgeleitet_prozent"] < 2
