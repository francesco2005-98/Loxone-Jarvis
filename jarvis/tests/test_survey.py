"""Questions about the whole house, answered from the states of the example house. Nothing may ever be switched."""

import asyncio

import pytest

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
