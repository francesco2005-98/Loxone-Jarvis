"""Orders taken apart into their building blocks (brain/blocks.py), all in the simulated house."""

import asyncio

import pytest

from benchmarks.eval_house import build
from jarvis.voice.arbitration import AreaSession


@pytest.fixture(scope="module")
def built():
    house, area, sent = build(None)

    async def answer(turn, history):
        return "An Gemini.", history
    house.brain.answer = answer
    return house, area, sent


def _talk(built, *sentences):
    house, area, sent = built
    session, out = AreaSession(area.id), []
    before = len(sent)

    async def run():
        for sentence in sentences:
            out.append((await house.coordinator.handle_text(session, area, sentence, "de", None))[0])
    asyncio.run(run())
    return out, {(item[0], str(item[1])) for item in sent[before:]}


@pytest.mark.parametrize("sentence, wanted", [
    ("Küche auf 30 % und Esszimmer auf 60 %", {("lc-kue/masterValue", "30"), ("lc-ess/masterValue", "60")}),
    ("Rollos auf, aber nur halb", {("jal-wzs", "manualPosition/50"), ("jal-wzw", "manualPosition/50")}),
    ("Mach im Schlafzimmer alles zu", {("jal-schlaf", "FullDown")}),
    ("Mach draußen alles aus", {("sw-garten", "off"), ("sw-terr", "off")}),
    ("Licht auf Minimum", {("lc-wz/masterValue", "5")}),
    ("Stelle die Helligkeit Bad auf die maximale Stufe ein", {("lc-bad/masterValue", "100")}),  # was 1 percent: "Stufe ein"
    ("Im Bad 23 und im Büro 20 Grad", {("irc-bad", "setComfortTemperature/23.0"), ("irc-buero", "setComfortTemperature/20.0")}),
    ("Licht im Bad 50, Flur 20", {("lc-bad/masterValue", "50"), ("lc-flur/masterValue", "20")}),  # the second half was dropped
    ("Licht im Bad an, im Flur auch, und in der Küche aus", {("lc-bad", "plus"), ("lc-flur", "plus"), ("lc-kue", "changeTo/778")}),
    ("Rollos im Büro ganz runter und im Schlafzimmer nur halb", {("jal-buero", "FullDown"), ("jal-schlaf", "manualPosition/50")}),
    ("Dreh die Heizung im Bad etwas zu", {("irc-bad", "setComfortTemperature/22.5")}),
    ("Die Jalousien herunterfahren", {("jal-wzs", "FullDown"), ("jal-wzw", "FullDown")}),
    ("Lauter im Wohnzimmer", {("zone-wz", "volUp")}),
    ("Spiele das nächste Stück", {("zone-wz", "next")}),
])
def test_blocks_in_any_order(built, sentence, wanted):
    for uuid in ("lc-bad", "lc-flur"):
        built[0].miniserver.texts.pop(uuid, None)
    assert _talk(built, sentence)[1] == wanted


def test_exceptions(built):
    everywhere = _talk(built, "Alle Lichter im ganzen Haus aus")[1]
    assert _talk(built, "Licht überall aus, aber lass es im Kinderzimmer an")[1] == everywhere - {("lc-kind", "changeTo/778")}
    assert ("jal-buero", "FullDown") not in _talk(built, "Alle Rollos runter, aber lass sie im Büro oben")[1]


@pytest.mark.parametrize("sentence", [
    # cut off: the value, the time or the room is missing
    "Stell die Heizung im Bad auf", "Stell die Lautstärke auf", "Fahr die Jalousien auf die", "Dreh das Licht in der", "Licht im Bad ab 20 Uhr",
    # told, not ordered. The ones with a number used to be switched.
    "Im Bad ist das Licht auf 50 Prozent", "Die Rollos im Büro stehen auf 50 Prozent", "Im Büro sind es 20 Grad", "Im Büro steht die Heizung auf 20 Grad",
    "Das Licht im Bad war an", "Die Rollos im Büro sind unten", "Ich habe das Licht im Flur ausgemacht", "Oma macht das Licht im Bad an",
    "Die Helligkeit der Sterne nimmt ab", "Die Temperatur steigt auf 30 Grad", "Wir gehen ins Kino", "Kino ist heute Abend an",
    # left as it is
    "Halte die Heizung im Bad auf 25 Grad", "Aber das Licht in der Küche auf 50 Prozent", "Lass das Licht im Bad ruhig an", "Lass die Rollos im Büro oben", "Mach das Licht im Bad nicht heller", "Licht im Flur schon aus?",
    # too much, or a gate: never without its own name and a yes
    "Alles auf", "Mach draußen alles auf", "Mach alle Fenster und Tore auf", "Garagentor und Hoftor auf", "Hoftor aufmachen", "Tore auf",
    "Dreh das Garagentor auf", "Mach draußen das Tor auf", "Schalt die Alarmanlage im Haus aus", "Alarmanlage deaktivieren",
])
def test_nothing_moves(built, sentence):
    assert _talk(built, sentence)[1] == set()


def test_timer_in_other_words(built):
    said, _ = _talk(built, "Einen Timer auf eine viertel Stunde", "5 Minuten weniger", "wie lange", "stoppe unseren Timer")
    assert "15" in said[0] and "10" in said[1] and "10" in said[2] and "gestoppt" in said[3]


def test_gemini_hears_the_original_words(built, monkeypatch):
    house, area, _ = built
    heard = []

    async def answer(turn, history):
        heard.append(turn.text)
        return "Gern.", history
    monkeypatch.setattr(house.brain, "answer", answer)
    monkeypatch.setattr("jarvis.voice.coordinator.blocks.plain", lambda *_: "blubb im bad")
    asyncio.run(house.coordinator.handle_text(AreaSession(area.id), area, "Was hältst du von Hamburg", "de", None))
    assert heard == ["Was hältst du von Hamburg"]
