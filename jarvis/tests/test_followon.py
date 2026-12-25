"""Short sentences right after another one, and everyday ways to say an order: what they lean on, and when they do not."""

import asyncio
import re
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


def test_more_everyday_orders(house_talk):
    for said, sent in (("Schalt den Alarm scharf", None), ("Schalt die Alarmanlage unscharf", None), ("Stehlampe und LED Fernseher an", {"lc-wz-2", "lc-wz-3"}),
                       ("Ein Grad mehr im Bad", {"irc-bad"}), ("Wir wollen essen, mach mal Licht im Esszimmer", {"lc-ess"}), ("Könntest du so nett sein und im Bad das Licht anmachen", {"lc-bad"}),
                       ("Garagentor und Stehlampe an", set()), ("Ich sagte, mach das Licht aus", set())):
        reply, done = house_talk(said)
        if sent is None:
            assert not done and house_talk.session.pending.kind == "control", f"{said}: {reply}"
        else:
            assert {uuid for uuid, _ in done} == sent, f"{said}: {reply}"
    assert not house_talk("Ein Grad")[1]


def test_going_on_after_the_heating_and_the_alarm_clock(house_talk):
    house_talk("Heizung im Bad auf 24 Grad")
    assert house_talk("Ach nee, 23 reichen")[1] == [("irc-bad", "setComfortTemperature/23.0")]
    assert house_talk("Doch ein Grad mehr")[1] == [("irc-bad", "setComfortTemperature/24.0")]
    house_talk("Weck mich morgen um sieben")
    assert "7 Uhr 30" in house_talk("Doch erst um halb acht")[0]
    assert len(house_talk.house.timers.list()) == 1


def test_the_name_as_an_address_is_no_part_of_the_order(house_talk):
    from jarvis import persona

    for key, name in ((persona.JARVIS, "Jarvis"), (persona.FRIDAY, "Friday")):
        persona.use(key)
        try:
            for text, sent in ((f"Mach bitte, {name}, das Licht aus", "changeTo/778"), (f"Mach bitte {name} das Licht aus", "changeTo/778"),
                               (f"Guten Morgen {name}, Licht an", "plus"), (f"Guten Morgen, {name}, mach das Licht an", "plus"), (f"Licht aus, {name}", "changeTo/778")):
                reply, done = house_talk(text)
                assert done == [("lc-wz", sent)], f"{text}: {reply}"
            assert {u for u, _ in house_talk(f"Licht an, {name}, Rollos runter")[1]} == {"lc-wz", "jal-wzs", "jal-wzw"}
            assert not house_talk(f"Mach bitte, {name}, das Garagentor auf")[1]
        finally:
            persona.use(persona.JARVIS)


def test_friday_may_be_the_day():
    from jarvis.voice.wake import FRIDAY_WORD

    for text in ("Stell einen Wecker für morgen, Friday, um sieben", "Mach das Licht, Friday, um acht an", "Mach am Montag, Friday, das Licht an", "Mach Friday um acht das Licht an",
                 "Mach Freitag, das Licht an", "Mach am Freitag, bitte, das Licht an"):
        assert spoken.without_name(text, FRIDAY_WORD) == text
    assert "am Freitag um acht" in spoken.written("Mach das Licht am Friday um acht an", ROOMS)


@pytest.mark.parametrize("question", ["Mach den Quirl aus", "Licht am Quirl aus"])
def test_a_question_for_a_device_is_not_answered_by_any_sentence_with_a_room(house_talk, question):
    """ "Rollos im Bad hoch" and "Danke" used to switch the light off as the answer to "Welches Licht meinen Sie?"."""
    for text in ("Rollos im Bad hoch", "Wir sind im Bad", "Danke", "Ist im Bad noch wer", "Musik im Bad an", "Die Heizung im Bad", "Ich komme gleich", "Nee, lass mal", "Das Licht im"):
        house_talk(question)
        assert not house_talk(text)[1], text
    house_talk(question)
    assert house_talk("Ein Grad mehr im Bad")[1] == [("irc-bad", "setComfortTemperature/24.0")]
    house_talk(question)
    assert house_talk("Die Stehlampe")[1] == [("lc-wz-2", "off")]


def test_every_question_waits_for_its_answer(house_talk):
    assert house_talk("Stimmung Disco")[0].endswith("Welche soll es sein?")
    assert house_talk("Kino")[1], "the name alone is the answer"
    house_talk("Esszimmer etwas heller")
    assert house_talk("Noch ein bisschen")[1] and house_talk("Nein, auf zehn")[1] == [("lc-ess/masterValue", "10")]
    house_talk("Wie warm ist es im Schlafzimmer")
    assert house_talk("Mach mal 20 Grad")[1] == [("irc-schlaf", "setComfortTemperature/20.0")]


def test_a_device_marked_for_confirmation_is_never_switched_by_a_group_a_scene_or_a_routine(house_talk):
    for entry in house_talk.house.catalog.entries(only_allowed=True):
        if entry.group in ("light", "shading", "window", "climate"):
            house_talk.house.catalog.update(entry.short_id, critical=True)
    for text in ("Alle Lichter im Haus aus", "Licht im Bad und im Flur an", "Kinostimmung", "Mir ist kalt", "Rollos runter und Licht aus", "Küche und Bad Licht aus",
                 "Heizung auf 22 Grad", "Dachfenster auf", "Das Licht blendet", "Alles aus"):
        assert not house_talk(text)[1], text
        house_talk.session.pending = None


def test_a_new_name_for_a_room_is_known_at_once(house_talk):
    house, area = house_talk.house, house_talk.area
    before = house.coordinator.room_names()
    assert "lesehöhle" not in before
    before["zzz"] = "Bad"  # The kept list is not the caller's to change.
    assert "zzz" not in house.coordinator.room_names()
    own = house.aliases.files[-1]
    own.write_text("rooms:\n  Bad: [Lesehöhle]\n", "utf-8")
    assert house.coordinator.room_names()["lesehöhle"] == "Bad"
    house.areas.update(area.id, rooms=[*area.rooms, "Turmzimmer"])
    assert "turmzimmer" in house.coordinator.room_names()


@pytest.mark.parametrize("text, inside", [
    ("Sag mir Bescheid, wenn es im Bad 24 Grad hat", "über 24 Grad"),
    ("Welche Temperatur soll es im Bad haben?", "steht auf 23 Grad"),
    ("Auf wie viel Grad ist das Bad eingestellt", "steht auf 23 Grad"),
    ("Welche Temperatur hat das Bad", "22,8 Grad"),
    ("Streich die Milch von der Liste", "Auf der Einkaufsliste finde ich nichts mit Milch."),
    ("Haben wir Milch auf der Einkaufsliste?", "Nein, Milch steht nicht auf der Einkaufsliste."),
    ("Butter und Käse müssen auf die Einkaufsliste", "Butter und Käse."),
    ("Was kann ich im Büro alles steuern", "gibt es das Licht mit Schreibtischlampe, die Lüftung Stufe, den Raffstore"),
])
def test_answers_fit_the_question(house_talk, text, inside):
    reply, sent = house_talk(text)
    assert inside in reply and not sent


def test_which_of_two_gates(house_talk):
    reply, sent = house_talk("Mach das Tor zu")
    assert reply.startswith("Welches Tor meinen Sie") and not sent
    reply, sent = house_talk("Ja")
    assert not sent, "a yes does not choose a gate"
    house_talk("Mach das Tor zu")
    reply, sent = house_talk("Das Garagentor")
    assert "Garagentor" in reply and reply.endswith("?") and not sent
    assert house_talk("Ja")[1]


def test_longer_timer_says_that_it_got_longer(house_talk):
    house_talk("Timer 10 Minuten")
    assert "Verlängert" in (reply := house_talk("Noch eine Minute dazu")[0]) and "11 Minuten" in reply
    assert "12 Minuten" in house_talk("Eine Minute mehr")[0]


def test_a_reminder_for_a_time_gone_by_says_tomorrow(house_talk):
    now = datetime.now(house_talk.house.settings.tz)
    reply = house_talk("Erinnere mich um 0 Uhr 1 ans Essen")[0]
    assert ("morgen" in reply) == ((now.hour, now.minute) >= (0, 1)), reply


def test_heating_turned_up_a_little(house_talk):
    assert house_talk("Dreh bitte die Heizung im Bad etwas auf")[1] == [("irc-bad", "setComfortTemperature/23.5")]


@pytest.mark.parametrize("text, uuid", [
    ("Es ist dunkel im Flur", "lc-flur"),
    ("Kein Licht mehr in der Küche bitte", "lc-kue"),
    ("Mir wäre es lieber, wenn das Licht im Esszimmer aus wäre", "lc-ess"),
    ("Sorg bitte dafür, dass im Bad das Licht ausgeht", "lc-bad"),
    ("Es zieht, mach das Dachfenster zu", "win-dach"),
    ("Kannst du im Wohnzimmer für etwas mehr Wärme sorgen", "irc-wz"),
    ("Dreh das Licht im Esszimmer mal ein Stück runter", "lc-ess/masterValue"),
    ("Lass etwas Sonne ins Büro", "jal-buero"),
])
def test_the_place_may_stand_anywhere(house_talk, text, uuid):
    assert [u for u, _ in house_talk(text)[1]] == [uuid]


@pytest.mark.parametrize("text", [
    "Lass das Licht im Flur an", "Ist es im Büro kalt", "Es ist nicht dunkel im Flur", "Es war dunkel im Flur", "Im Flur ist kein Licht",
    "Das Licht im Esszimmer blendet nicht", "Sorg dafür, dass das Licht im Bad nicht ausgeht", "Mir wäre lieber, wenn das Licht nicht aus wäre",
    "Sorg dafür, dass das Hoftor aufgeht", "Ich hätte es lieber, wenn das Garagentor auf wäre", "Mach mal die Garage auf, ich fahr los",
])
def test_the_place_may_not_change_the_meaning(house_talk, text):
    assert not house_talk(text)[1]


def test_a_little_word_is_no_device_to_ask_for(house_talk):
    assert "Gerät" not in house_talk("Im Bad wäre mehr Licht schön gewesen")[0]
    assert "Spülmaschine" in house_talk("Schalt die Spülmaschine ein")[0]


@pytest.mark.parametrize("text, uuid", [
    ("Mach alles dunkel im Schlafzimmer", "lc-schlaf"),
    ("Bei mir im Büro ist es eiskalt", "irc-buero"),
    ("Dreh mal die Musik ein bisschen runter", "zone-wz"),
    ("Dimme die Küche runter auf dreißig", "lc-kue/masterValue"),
    ("Nur noch halb so viel Licht im Esszimmer", "lc-ess/masterValue"),
])
def test_more_everyday_frames(house_talk, text, uuid):
    assert [u for u, _ in house_talk(text)[1]] == [uuid]


def test_taking_something_off_the_list_again(house_talk):
    house_talk("Setz Kaffee auf die Liste")
    assert house_talk("Nimm Kaffee wieder von der Liste")[0] == "Von der Einkaufsliste gestrichen: Kaffee."


@pytest.mark.parametrize("text, sent", [
    ("Musik im Wohnzimmer lauter", [("zone-wz", "volUp")]),
    ("Musik im Wohnzimmer pausieren", [("zone-wz", "pause")]),
    ("Nächstes Lied im Wohnzimmer", [("zone-wz", "next")]),
    ("Musik im Bad lauter", []),
    ("Mach die Musik im Wohnzimmer nicht lauter", []),
    ("Weiter im Text", []),
    ("Welche Musik läuft im Wohnzimmer", []),
])
def test_music_with_a_room(house_talk, text, sent):
    assert house_talk(text)[1] == sent


def test_a_timer_is_shortened_and_asked_for_its_end(house_talk):
    assert "kein Timer" in house_talk("Pausiere den Timer")[0]
    house_talk("Timer 10 Minuten")
    assert re.search(r"Der Timer endet (morgen )?um .+, also in 10 Minuten\.", house_talk("Wann endet der Timer")[0])
    assert "7 Minuten" in house_talk("Verkürze den Timer um 3 Minuten")[0]
    assert house_talk("Verkürze den Timer")[0].startswith("Um wie viel")
    assert "5 Minuten" in house_talk("2 Minuten")[0]
    assert "nicht mehr übrig" in house_talk("Verkürze den Timer um eine Stunde")[0]
    assert "läuft noch 5 Minuten" in house_talk("Pausiere den Timer")[0], "it says that it runs on"
    assert "läuft noch 5 Minuten" in house_talk("Timer fortsetzen")[0]
    assert house_talk("Wann endet die Schule")[0] == "(GEMINI)"


@pytest.mark.parametrize("no", ["Abbruch", "Doch nicht", "Abbruch!"])
def test_abort_declines_and_never_confirms(house_talk, no):
    assert "nichts offen" in house_talk(no)[0]
    house_talk("Mach das Garagentor auf")
    assert house_talk(no) == ("Abgebrochen.", [])
    assert not house_talk("Ja")[1]
    house_talk("Ich geh schlafen")
    assert not house_talk(no)[1], "an offer is declined as well"
    assert not house_talk("Ja")[1]


def test_much_too_warm_is_two_degrees_wherever_the_room_stands(house_talk):
    assert house_talk("Es ist viel zu warm im Bad")[1] == [("irc-bad", "setComfortTemperature/21.0")]
    assert house_talk("Es ist sehr kalt im Bad")[1][0][0] == "irc-bad"


def test_emptying_the_list_is_no_entry_called_list(house_talk):
    house_talk("Setz Eier auf die Einkaufsliste")
    assert "wirklich leeren" in house_talk("Lösch die Einkaufsliste")[0]
