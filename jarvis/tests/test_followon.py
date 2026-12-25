"""Short sentences right after another one, and everyday ways to say an order: what they lean on, and when they do not."""

import asyncio
from datetime import datetime

import pytest

from jarvis.brain import colloquial, dialog, followon, spoken, when
from jarvis.voice.arbitration import AreaSession

ROOMS = {"bad": "Bad", "küche": "Küche", "büro": "Büro", "flur": "Flur", "esszimmer": "Esszimmer"}


@pytest.fixture
def house_talk(dry_house):
    house, area, sent = dry_house

    async def gemini(turn, history):
        return "(GEMINI)", history

    house.brain.answer = gemini
    session = AreaSession(area.id)

    def say(text, person="eval"):
        del sent[:]
        reply, _ = asyncio.run(house.coordinator.handle_text(session, area, text, "de", person))
        return reply, list(sent)

    say.house, say.area, say.session = house, area, session
    return say


def test_a_timer_stays_the_subject(house_talk):
    house_talk("Timer 5 Minuten")
    assert "noch 5 Minuten" in house_talk("Wie lange läuft der noch")[0].replace("Noch", "noch")
    assert "12 Minuten" in house_talk("Mach zwölf draus")[0]
    assert len(house_talk.house.timers.list()) == 1, "the same timer, no second one"
    house_talk("Vergiss das wieder")
    assert "5 Minuten" in house_talk("Wie lange noch")[0]


def test_the_list_stays_the_subject(house_talk):
    house_talk("Tomaten auf die Einkaufsliste")
    house_talk("Käse auch noch")
    reply = house_talk("Was fehlt noch")[0]
    assert "Tomaten" in reply and "Käse" in reply
    house_talk("Streich das Brot wieder")
    house_talk("Streich die Tomaten wieder")
    assert "Tomaten" not in house_talk("Was steht noch drauf")[0]


def test_a_device_or_talk_is_no_item_for_the_list(house_talk):
    house_talk("Tomaten auf die Einkaufsliste")
    before = house_talk.house.db.all("SELECT * FROM list_items")
    for text in ("Das Licht im Flur auch noch", "Die Musik noch", "Ich komme auch", "Das ist auch noch"):
        house_talk(text)
        assert house_talk.house.db.all("SELECT * FROM list_items") == before, text


def test_the_room_of_the_question_and_of_the_order_carry_over(house_talk):
    house_talk("Wie warm ist es im Büro?")
    assert house_talk("Stell auf 23")[1] == [("irc-buero", "setComfortTemperature/23.0")]
    house_talk("Licht im Bad an")
    assert house_talk("Und die Heizung auf 24")[1] == [("irc-bad", "setComfortTemperature/24.0")]
    house_talk("Licht im Bad an")
    assert {u for u, _ in house_talk("Und die Rollos runter")[1]} == {"jal-wzs", "jal-wzw"}, "no blinds in the bath: the ones here"


def test_a_gate_asked_about_is_still_only_moved_after_a_yes(house_talk):
    house_talk("Ist das Hoftor offen?")
    reply, sent = house_talk("Dann mach es zu")
    assert not sent and "Hoftor" in reply
    assert house_talk("Ja")[1] == [("gate-hof", "close")]


def test_one_word_changes_what_was_just_moved(house_talk):
    house_talk("Rollo im Schlafzimmer hoch")
    assert house_talk("Nur halb")[1] == [("jal-schlaf", "manualPosition/50")]
    assert house_talk("Ach, mach doch wieder zu")[1] == [("jal-schlaf", "FullDown")]
    house_talk("Licht an")
    assert house_talk("Aus")[1] == [("lc-wz", "changeTo/778")]


def test_one_word_alone_switches_nothing(house_talk):
    for text in ("Aus", "An", "Zu", "Nur halb", "Mach zwölf draus", "Stell auf 23", "Käse auch noch", "Mach an", "Und kühler"):
        house_talk.session.reset()
        house_talk.session.last_order = house_talk.session.topic = None
        assert not house_talk(text)[1], text


def test_a_subject_expires_with_time_person_and_room(house_talk):
    house_talk("Wie warm ist es im Büro?", person="anna")
    assert not house_talk("Stell auf 23", person="ben")[1], "somebody else did not ask"
    house_talk("Wie warm ist es im Büro?", person="anna")
    house_talk.session.topic.at -= dialog.VALID_S + 1
    house_talk.session.last_order.at -= dialog.VALID_S + 1
    assert not house_talk("Stell auf 23", person="anna")[1], "two minutes later"
    topic = followon.Topic("Timer 5 Minuten", "anna", "a")
    assert topic.valid("anna", "a") and topic.valid(None, "a")
    assert not topic.valid("ben", "a") and not topic.valid("anna", "b")


def test_an_open_question_is_not_answered_after_half_a_minute(house_talk):
    house_talk("Mach das Garagentor auf")
    house_talk.session.pending.created -= 31
    assert not house_talk("Ja")[1]


def test_an_interruption_ends_the_question_for_the_gate(house_talk):
    house_talk("Mach das Garagentor auf")
    house_talk("Wie spät ist es?")
    assert not house_talk("Ja")[1]
    house_talk("Mach das Garagentor auf")
    house_talk("Licht im Flur an")
    assert not house_talk("Ja")[1]


@pytest.mark.parametrize("said, sent", [
    ("Bad auf 23 und Wohnzimmer auf 21 Grad", {("irc-bad", "setComfortTemperature/23.0"), ("irc-wz", "setComfortTemperature/21.0")}),
    ("Heiz mal im Bad auf 24 hoch", {("irc-bad", "setComfortTemperature/24.0")}),
    ("Licht aus in Küche, Esszimmer und Büro", {("lc-kue", "changeTo/778"), ("lc-ess", "changeTo/778"), ("lc-buero", "changeTo/778")}),
    ("Mach die Küche aus und den Flur an", {("lc-kue", "changeTo/778"), ("lc-flur", "plus")}),
    ("Licht in Bad und Flur an", {("lc-bad", "plus"), ("lc-flur", "plus")}),
    ("Das Küchenlicht brauchen wir nicht mehr", {("lc-kue", "changeTo/778")}),
    ("Kannst du im Schlafzimmer die Rollos runtermachen", {("jal-schlaf", "FullDown")}),
    ("Lüftung volle Pulle", {("sld-lueft", "3")}),
    ("Mir ist ein bisschen frisch", {("irc-wz", "setComfortTemperature/22.5")}),
])
def test_everyday_orders(house_talk, said, sent):
    assert set(house_talk(said)[1]) == sent


def test_an_appliance_is_not_the_light_behind_it(house_talk):
    assert not house_talk("Mach den Fernseher an")[1]
    assert house_talk("LED Fernseher an")[1]


def test_bad_auf_23_may_be_heating_or_light(house_talk):
    reply, sent = house_talk("Bad auf 23")
    assert not sent and reply.endswith("?")
    assert house_talk("Die Heizung")[1] == [("irc-bad", "setComfortTemperature/23.0")]


def test_part_of_a_room_list_is_no_order_of_its_own():
    assert colloquial.meant("Licht in Küche, Bad und Flur aus", ROOMS) is None
    assert colloquial.meant("Ist das warm hier?", ROOMS) is None
    assert colloquial.meant("Puh, ist das warm hier", ROOMS) in (None, "mir ist zu warm")


def test_clock_times_as_they_are_said():
    now = datetime(2026, 1, 5, 12, 0)
    for text, wanted in (("viertel vor sieben", "18:45"), ("dreiviertel sieben", "18:45"), ("viertel nach acht", "20:15"), ("fünf vor halb acht", "19:25"),
                         ("zehn nach drei", "15:10"), ("viertel vor eins", "12:45"), ("halb acht", "19:30")):
        assert f"{when.parse_clock(text, now):%H:%M}" == wanted, text
    assert when.word_number("einundzwanzigeinhalb") == 21.5
    assert when.parse_clock("viertel vor dem Haus", now) is None


def test_written_keeps_what_it_does_not_know():
    for text in ("Licht im Bad an", "Mach das Licht aus", "Wie spät ist es?", "Erzähl mir etwas über Zeppeline", "Stell einen Timer auf 5 Minuten"):
        assert spoken.written(text, ROOMS, "im Wohnzimmer", "") == text
