"""Named and parallel timers, moving and deleting them, listing reminders, snoozing."""

import asyncio
import time
from datetime import datetime

import pytest

from jarvis.brain.tools import Turn
from jarvis.voice.arbitration import AreaSession


@pytest.fixture
def talk(dry_house):
    house, area, sent = dry_house
    session = AreaSession(area.id)

    def say(text):
        reply = asyncio.run(house.coordinator.handle_text(session, area, text, "de", None))[0]
        assert not sent, "a timer sentence must never switch anything"
        return reply

    say.house, say.area, say.session = house, area, session
    return say


def rows(talk):
    return {t["label"]: round((t["due_at"] - time.time()) / 60) for t in talk.house.timers.list()}


@pytest.mark.parametrize("sentence, label, minutes", [
    ("Nudel-Timer 8 Minuten", "Nudeln", 8), ("Nudeltimer acht Minuten", "Nudeln", 8), ("Eiertimer fünf Minuten", "Eier", 5),
    ("Stell einen Nudeltimer auf acht Minuten", "Nudeln", 8), ("Stell einen Timer für die Pizza auf 12 Minuten", "Pizza", 12),
    ("Stell den Brot-Timer auf eine Stunde", "Brot", 60), ("Mach bitte einen Tee-Timer von drei Minuten", "Tee", 3),
    ("Timer Kuchen 45 Minuten", "Kuchen", 45),
])
def test_a_timer_gets_its_name(talk, sentence, label, minutes):
    assert talk(sentence).startswith(f"Der Timer für {label} läuft")
    assert rows(talk) == {label: minutes}


def test_a_timer_without_a_name_stays_a_plain_one(talk):
    for sentence in ("Stell einen Timer auf zehn Minuten", "Timer zehn Minuten", "Zehn Minuten Timer", "Stell noch einen Timer auf 10 Minuten",
                     "Stell einen neuen Timer auf zehn Minuten"):
        talk(sentence)
        assert rows(talk) == {"Timer": 10}, sentence
        talk("Stopp den Timer")


def test_several_at_once_are_told_apart(talk):
    talk("Nudel-Timer 8 Minuten")
    talk("Stell einen Timer für die Pizza auf 12 Minuten")
    assert talk("Wie lange noch bei den Nudeln?") == "Nudeln: noch 8 Minuten."
    assert talk("Wie lange braucht die Pizza noch?") == "Pizza: noch 12 Minuten."
    assert talk("Welche Timer laufen?") == "Es laufen 2 Timer: Nudeln noch 8 Minuten und Pizza noch 12 Minuten."
    assert talk("Verlänger den Pizza-Timer um drei Minuten") == "Pizza: noch 15 Minuten."
    assert talk("Stopp den Nudel-Timer") == "Der Timer für Nudeln ist gestoppt."
    assert rows(talk) == {"Pizza": 15}
    talk("Mach das rückgängig")
    assert rows(talk) == {"Pizza": 15, "Nudeln": 8}


def test_which_timer_is_asked_and_the_answer_counts(talk):
    talk("Nudel-Timer 8 Minuten")
    talk("Eiertimer fünf Minuten")
    assert talk("Stopp den Timer") == "Es laufen 2 Timer: Eier und Nudeln. Welchen meinen Sie?"
    assert rows(talk) == {"Nudeln": 8, "Eier": 5}
    assert talk("Den Nudeltimer") == "Der Timer für Nudeln ist gestoppt."
    assert rows(talk) == {"Eier": 5}


def test_stopping_the_timer_keeps_the_alarm_clock_and_the_reminder(talk):
    # Before, "Stopp den Timer" deleted all of them.
    talk("Weck mich um halb sieben")
    talk("Erinnere mich in zwei Stunden an die Wäsche")
    talk("Timer fünf Minuten")
    talk("Stopp den Timer")
    assert set(rows(talk)) == {"Wecker", "Wäsche"}
    assert talk("Stopp den Timer") == "Es läuft gerade kein Timer."
    assert talk("Lösch den Wecker") == "Der Wecker ist gelöscht."
    assert set(rows(talk)) == {"Wäsche"}


def test_a_name_nobody_used_is_said_so(talk):
    talk("Nudel-Timer 8 Minuten")
    assert talk("Stopp den Kuchen-Timer") == "Einen Timer für „Kuchen“ gibt es nicht. Es läuft: Nudeln."
    assert rows(talk) == {"Nudeln": 8}


def test_how_long_and_longer_without_a_name(talk):
    talk("Timer zehn Minuten")
    assert talk("Wie lange noch?") == "Noch 10 Minuten."
    assert talk("Mach den Timer zwei Minuten länger") == "Noch 12 Minuten."


def wake(talk):
    return datetime.fromtimestamp(next(t["due_at"] for t in talk.house.timers.list() if t["label"] == "Wecker"), talk.house.settings.tz).strftime("%H:%M")


def test_the_alarm_clock_moves(talk):
    talk("Weck mich morgen um halb sieben")  # today half an hour earlier may be over
    assert "Der Wecker klingelt morgen" in talk("Verschieb den Wecker auf acht") and wake(talk) == "08:00"
    talk("Stell den Wecker eine halbe Stunde früher")
    assert wake(talk) == "07:30"
    talk("Mach das rückgängig")
    assert wake(talk) == "08:00"


def test_a_returning_alarm_clock_keeps_its_days(talk):
    assert talk("Weck mich werktags um halb sieben") == "Sehr wohl. Werktags um 6 Uhr 30 wecke ich Sie."
    assert talk("Verschieb den Wecker auf sieben").endswith("Der Wecker klingelt werktags um 7 Uhr.")
    rule, = talk.house.agenda.list()
    assert rule.trigger["at"] == "07:00" and rule.trigger["days"] == [0, 1, 2, 3, 4]
    talk("Mach das rückgängig")
    assert [r.trigger["at"] for r in talk.house.agenda.list()] == ["06:30"]


def test_without_an_alarm_clock_nothing_is_moved(talk):
    assert talk("Verschieb den Wecker auf acht") == "Es ist kein Wecker gestellt."


def test_reminders_are_listed_moved_and_deleted(talk):
    assert talk("Welche Erinnerungen habe ich?") == "Es ist keine Erinnerung vorgemerkt."
    talk("Erinnere mich morgen um 9 Uhr an die Mülltonne")
    talk("Erinnere mich jeden Dienstag um acht an den Müll")
    assert talk("Welche Erinnerungen habe ich?") == "2 Erinnerungen. Morgen um 9 Uhr: die Mülltonne. Jeden Dienstag um 8 Uhr: den Müll."
    assert talk("Verschieb die Erinnerung an die Mülltonne auf zehn Uhr").endswith("Ich erinnere Sie morgen um 10 Uhr.")
    assert talk("Verschieb die Erinnerung an die Mülltonne um eine halbe Stunde nach hinten").endswith("Ich erinnere Sie morgen um 10 Uhr 30.")
    assert talk("Lösch die Erinnerung an die Mülltonne") == "Die Erinnerung ist gelöscht."
    assert "Mülltonne" not in talk("Welche Erinnerungen habe ich?")


def test_an_unclear_deletion_asks(talk):
    talk("Erinnere mich morgen um 9 Uhr an die Mülltonne")
    talk("Erinnere mich morgen um 10 Uhr an den Friseur")
    assert "Welche soll ich löschen?" in talk("Lösch die Erinnerung")
    assert len(rows(talk)) == 2
    assert talk("Lösch alle Erinnerungen") == "2 Erinnerungen sind gelöscht."


# -------------------------------------------------------------------- snooze
def rung(talk, ago=20.0):
    talk.house.timers.last_rung = {"kind": "timer", "label": "Wecker", "text": "", "bereich_id": talk.area.id, "rang_at": time.time() - ago}


@pytest.mark.parametrize("sentence, minutes", [("Noch fünf Minuten", 5), ("Snooze", 5), ("Schlummern", 5), ("Weck mich in zehn Minuten nochmal", 10),
                                               ("Nochmal in zehn Minuten", 10)])
def test_snooze_after_it_rang(talk, sentence, minutes):
    rung(talk)
    assert "melde ich mich noch einmal" in talk(sentence)
    assert rows(talk) == {"Wecker": minutes}


def test_nobody_snoozes_what_rang_long_ago_or_elsewhere(talk):
    ask = lambda: asyncio.run(talk.house.coordinator.timekeeping.handle(  # noqa: E731
        Turn(area=talk.area, lang="de", text="Noch fünf Minuten", session=talk.session)))
    assert ask() is None
    rung(talk, ago=3600)
    assert ask() is None
    rung(talk)
    talk.house.timers.last_rung["bereich_id"] = "woanders"
    assert ask() is None and not rows(talk)


def test_a_timer_that_rings_can_be_snoozed(talk, monkeypatch):
    async def quiet(timer):
        return None

    monkeypatch.setattr(talk.house.timers, "_fire", quiet)
    timer = talk.house.timers.add(kind="timer", due_at=time.time() + 60, label="Nudeln", text="Nudeln", bereich_id=talk.area.id, lang="de", origin="")
    asyncio.run(talk.house.timers._ring(timer))
    assert talk.house.timers.last_rung["label"] == "Nudeln"
