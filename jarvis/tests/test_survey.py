"""Questions about the whole house, answered from the states of the example house. Nothing may ever be switched."""

import asyncio
import time

import pytest

from jarvis.brain.tools import Turn
from jarvis.voice.arbitration import AreaSession


@pytest.fixture
def talk(dry_house):
    house, area, sent = dry_house
    session = AreaSession(area.id)

    def say(text, person=None, room=area, talk=session):
        del sent[:]
        reply, done = asyncio.run(house.coordinator.handle_text(talk, room, text, "de", person))
        return reply, list(done), list(sent)

    say.house, say.session, say.area = house, session, area
    return say


@pytest.mark.parametrize("question, answer", [
    ("Wie viele Fenster sind offen?", "Zwei Fenster oder Türen sind offen, darunter das Dachfenster im Bad."),
    ("Wie viele Fenster sind gerade noch offen?", "Zwei Fenster oder Türen sind offen, darunter das Dachfenster im Bad."),
    ("Wie viele Fenster sind im Bad offen?", "Ein Fenster im Bad ist offen: das Dachfenster."),
    ("Wie viele Fenster sind zu?", "14 Fenster oder Türen sind zu."),
    ("Wie viele Tore sind offen?", "Ein Tor ist offen: das Hoftor."),
    ("Wie viele Rollos sind unten?", "Zwei Rollos sind ganz unten: der Raffstore in der Küche und der Rollladen im Schlafzimmer."),
    ("Wie viele Rollos sind im Wohnzimmer unten?", "Kein Rollo im Wohnzimmer ist ganz unten."),
])
def test_how_many_are_open_is_counted_here(talk, question, answer):
    talk.house.brain._genai = lambda: pytest.fail("no Gemini for a question about the house")
    reply, done, sent = talk(question)
    assert reply == answer and not done and not sent


def test_nothing_open_is_said_as_it_is(talk):
    talk.house.miniserver.values.update({"s-dach": 0, "s-wm-o": 0, "s-wm-t": 0, "s-hof": 0})
    assert talk("Wie viele Fenster sind offen?")[0] == "Kein Fenster ist offen."
    assert talk("Wie viele Türen sind offen?")[0] == "Keine Tür ist offen."
    assert talk("Wie viele Tore sind offen?")[0] == "Kein Tor ist offen."


@pytest.mark.parametrize("question, answer", [
    ("Welcher Raum ist am wärmsten?", "Am wärmsten ist es im Bad mit 22,8 Grad, am kältesten im Schlafzimmer mit 18,6 Grad."),
    ("Wo ist es am kältesten?", "Am kältesten ist es im Schlafzimmer mit 18,6 Grad, am wärmsten im Bad mit 22,8 Grad."),
    ("Wie warm ist es in allen Räumen?", "Im Bad 22,8 Grad, im Wohnzimmer 21,4 Grad, im Büro 20,9 Grad, im Kinderzimmer 20,2 Grad und im Schlafzimmer 18,6 Grad."),
    ("Ist es im Bad wärmer als im Büro?", "Ja: im Bad sind es 22,8 Grad, im Büro 20,9 Grad."),
    ("Ist es draußen wärmer als drinnen?", "Nein: draußen sind es 4,5 Grad, im Wohnzimmer 21,4 Grad."),
    ("Was ist die Außentemperatur?", "Draußen sind es 4,5 Grad."),
    ("Sag mir die Temperatur im Bad", "Im Bad sind es 22,8 Grad."),
    ("Welche Räume sind unter 20 Grad?", "Unter dem Wert liegt es im Schlafzimmer mit 18,6 Grad."),
    ("Welche Räume sind zu kalt?", "Kein Raum ist deutlich kälter als eingestellt."),
    ("Welche Lichter sind an?", "Licht brennt im Büro auf 30 Prozent, im Esszimmer auf 40 Prozent und in der Küche auf 60 Prozent."),
    ("Wo brennt noch Licht?", "Licht brennt im Büro auf 30 Prozent, im Esszimmer auf 40 Prozent und in der Küche auf 60 Prozent."),
    ("Welche Rollos sind unten?", "Unten sind der Raffstore in der Küche und der Rollladen im Schlafzimmer. Dazu der Raffstore im Büro zu 40 Prozent."),
    ("Welche Stimmungen gibt es?", "Im Wohnzimmer gibt es Hell, Kino, Lesen und Gemütlich."),
    ("Welche Geräte gibt es im Bad?", "Im Bad gibt es das Dachfenster, das Licht mit Decke und Spiegel und die Heizung."),
    ("Ist jemand zu Hause?", "Ein Präsenzmelder erkennt jemanden im Bad."),
])
def test_questions_about_the_whole_house(talk, question, answer):
    reply, done, sent = talk(question)
    assert reply == answer and not done and not sent


def test_what_was_asked_about_can_be_switched_next(talk):
    talk("Welche Rollos sind unten?")
    assert sorted(talk("Mach sie hoch")[2]) == [("jal-kue", "FullUp"), ("jal-schlaf", "FullUp")]
    talk("Welche Lichter sind an?")
    assert {u for u, _ in talk("Mach sie aus")[2]} == {"lc-kue", "lc-ess", "lc-buero"}


def changes(house, values):
    now = time.time()
    house.history.changes = lambda uuid, since, *a, **k: [Change(now + ago * 3600, value) for ago, value in values if now + ago * 3600 >= since]


class Change:
    def __init__(self, ts, number):
        self.ts, self.number = ts, number


def test_averages_and_comparisons_over_time(talk):
    changes(talk.house, [(-24, 20.0), (-2, 21.0), (-1, 22.0)])
    assert talk("Ist es im Bad wärmer als gestern?")[0] == "Ja. Im Bad sind es 22,8 Grad, gestern um diese Zeit waren es 20 Grad."
    assert talk("Wie warm war es in den letzten 3 Stunden im Schnitt im Bad?")[0].startswith("In den letzten 3 Stunden waren es im Bad im Schnitt 21")
    assert "höchstens 22 Grad" in talk("Was war in den letzten 3 Stunden die höchste Temperatur im Bad?")[0]
    assert talk("Wird es im Bad wärmer?")[0].startswith("Es wird wärmer. Im Bad sind es 22,8 Grad")
    changes(talk.house, [])
    assert "noch keine Werte" in talk("Wie warm war es gestern im Durchschnitt im Bad?")[0]


def test_status_answers_are_proper_german(talk):
    assert talk("Ist das Hoftor offen?")[0].endswith("as Hoftor ist offen.")
    assert "as Licht im Bad ist aus" in talk("Ist das Licht im Bad an?")[0]
    reply = talk("Wie viel Strom verbrauchen wir gerade?")[0]
    assert "1,82 Kilowatt" in reply and "kW" not in reply
    assert "in der Küche" in talk("Brennt noch irgendwo Licht?")[0]


@pytest.mark.parametrize("topic", ["Licht", "den Rollos", "der Heizung", "dem Timer", "der Musik"])
def test_help_by_topic(talk, topic):
    reply, done, sent = talk(f"Was kannst du mit {topic}?" if topic != "Licht" else "Was kannst du mit dem Licht?")
    assert reply.startswith("Das geht zum Beispiel.") and "„" in reply and not done and not sent


@pytest.mark.parametrize("question", ["Wie warm ist es in Rom?", "Wird es wärmer?", "Wo ist es am wärmsten in Europa?", "Welche Lichter sind am sparsamsten?",
                                      "Wie viele Fenster hat ein Hochhaus?", "Welche Geräte gibt es für die Küche zu kaufen?", "Was kannst du mir empfehlen?"])
def test_open_questions_are_not_swallowed(talk, question):
    turn = Turn(area=talk.area, lang="de", text=question, session=talk.session)
    assert asyncio.run(talk.house.coordinator.survey.handle(turn)) is None
