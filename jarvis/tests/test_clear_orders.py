"""What must never move by accident, and what must not get lost: findings of the independent tester, on the example house."""

import asyncio

import pytest

from jarvis.brain import confirm, emergency, later, misheard
from jarvis.voice.arbitration import AreaSession


@pytest.fixture
def talk(dry_house):
    house, area, sent = dry_house

    async def gemini(turn, history):
        return "(GEMINI)", history

    house.brain.answer = gemini
    session = AreaSession(area.id)

    def say(*sentences, person="eval"):
        """The last reply and everything sent for a fresh conversation."""
        talk = AreaSession(area.id)
        del sent[:]
        for text in sentences:
            reply, _ = asyncio.run(house.coordinator.handle_text(talk, area, text, "de", person))
        say.session = talk
        return reply, list(sent)

    say.house, say.area, say.session = house, area, session
    return say


# ------------------------------------------------------------------ the yes
def test_what_is_a_clear_yes():
    for text in ("Ja", "Ja bitte", "Ja, mach das", "Ja, macht das.", "Bestätigt", "Ja genau", "Ja klar", "Ja ja", "Jawohl, Sir", "Einverstanden"):
        assert confirm.classify(text) == confirm.Answer.YES, text
    for text in ("Mach das", "Mach es", "Mach das bitte", "Ok, mach das", "Do it", "Okay", "Bitte", "Ja dann", "Ja, aber später", "Ja und dann",
                 "Klar war das gut", "Ja, mach das Licht aus"):
        assert confirm.classify(text) == confirm.Answer.UNCLEAR, text
    assert confirm.classify("Ja nicht") == confirm.Answer.NO


def test_small_talk_with_a_friendly_first_word_agrees_to_nothing():
    for text in ("Gerne, mach das", "Klar, bitte", "Okay", "Mach das", "Ja klar", "Gern"):
        assert confirm.agrees(text), text
    for text in ("Klar war das gut", "Gerne noch ein Bier", "Sicher ist sicher", "Unbedingt anschauen", "Bitte Licht an"):
        assert not confirm.agrees(text), text


@pytest.mark.parametrize("order", ["Mach das Garagentor auf", "Alarmanlage ausschalten", "Mach das Hoftor zu", "Stell die Heizung auf 5 Grad"])
@pytest.mark.parametrize("answer", ["Mach das", "Ok, mach das", "Mach es bitte", "Okay"])
def test_mach_das_confirms_nothing_that_matters(talk, order, answer):
    reply, sent = talk(order, answer)
    assert not sent and "klares Ja" in reply
    assert talk(order, answer, "Ja")[1], "the question is still open for a clear yes"


def test_mach_das_opens_no_lock(talk):
    entry = next(e for e in talk.house.catalog.entries() if e.name == "Stehlampe")
    talk.house.catalog.update(entry.short_id, critical=True)
    reply, sent = talk("Mach die Stehlampe an", "Mach das")
    assert not sent


@pytest.mark.parametrize("name, text", [("Stehlampe", "Mach die Stehlampe an"), ("Schreibtischlampe", "Schreibtischlampe auf 40 Prozent"),
                                        ("Schreibtischlampe", "Schreibtischlampe heller"), ("Lüftung Stufe", "Lüftung auf 2"), ("Dachfenster Bad", "Dachfenster auf")])
def test_a_device_marked_for_confirmation_asks_however_it_was_found(talk, name, text):
    """The door opener on a relay: the name alone used to switch it at once."""
    entry = next(e for e in talk.house.catalog.entries() if e.name == name)
    talk.house.catalog.update(entry.short_id, critical=True)
    reply, sent = talk(text)
    assert not sent and talk.session.pending.kind == "control", reply
    assert not talk(text, "Mach das")[1]
    assert len(talk(text, "Ja")[1]) == 1


def test_mach_das_deletes_and_stores_nothing(talk):
    talk("Setz Milch auf die Einkaufsliste")
    before = talk.house.db.all("SELECT * FROM list_items")
    talk("Lösch die Einkaufsliste", "Mach das")
    assert talk.house.db.all("SELECT * FROM list_items") == before
    talk("Mach jeden Tag um neun das Licht im Flur an")
    talk("Lösche alle Regeln", "Mach das")
    assert talk.house.agenda.list()
    talk("Merke dir: Schmökerzeit bedeutet Szene Lesen", "Mach das")
    talk("Merke dir: Kino bedeutet Rollos runter und Licht aus", "Klar war das gut")
    assert not talk.house.coordinator.scene_names.names and not talk.house.coordinator.routines.names


def test_a_harmless_offer_still_takes_mach_das_but_no_small_talk(talk):
    assert talk("Heizung aus", "Gerne, mach das")[1] == [("irc-wz", "setComfortTemperature/16.0")]
    assert talk("Heizung aus", "Mach das")[1]
    for text in ("Klar war das gut", "Gerne noch ein Bier", "Sicher ist sicher", "Unbedingt anschauen"):
        assert not talk("Heizung aus", text)[1], text
        assert not talk("Ich gehe ins Bett", text)[1], text


def test_the_yes_of_somebody_else_is_told_so(talk):
    talk("Mach das Garagentor auf", person="anna")
    reply, done = asyncio.run(talk.house.coordinator.handle_text(talk.session, talk.area, "Ja", "de", "ben"))
    assert "jemand anderen" in reply and not done
    # The question is over: nobody opens the gate with a late yes.
    assert not asyncio.run(talk.house.coordinator.handle_text(talk.session, talk.area, "Ja", "de", "anna"))[1]


def test_an_order_after_the_no_is_carried_out(talk):
    assert talk("Mach das Garagentor auf", "Nein, mach lieber das Licht an")[1] == [("lc-wz", "plus")]
    assert talk("Mach das Garagentor auf", "Nein, die Stehlampe an")[1] == [("lc-wz-2", "on")]
    for refused in ("Nein", "Nein, nicht aufmachen", "Nein, lass es zu", "Nein, mach es aus"):
        assert not talk("Mach das Garagentor auf", refused)[1], refused
    reply, sent = talk("Mach das Hoftor auf", "Nein, das Garagentor")
    assert "Garagentor" in reply and reply.endswith("?") or "Einverstanden" in reply
    assert not sent
    assert talk("Heizung im Bad auf 11 Grad", "Nein, auf 20 Grad")[1] == [("irc-bad", "setComfortTemperature/20.0")]


# ------------------------------------------------------------------ names
@pytest.mark.parametrize("text", ["Klimaanlage einschalten", "Klimaanlage aus", "Gartentor auf", "Gartentor einschalten", "Scheunentor zu", "Gartenpumpe an",
                                  "Waschanlage an", "büroheizt an", "Ostjalousie runter", "Jalousie Nord runter", "Dachrollo runter", "Markise ausfahren", "Markise rein",
                                  "Mach das Licht am Hoftor an", "Licht am Garagentor aus", "Hoftorlicht an", "Mach das Licht an der Alarmanlage an"])
def test_a_device_the_house_does_not_have_moves_nothing_and_asks_for_no_gate(talk, text):
    reply, sent = talk(text)
    assert not sent, reply
    assert talk.session.pending is None or talk.session.pending.kind != "control", reply
    assert not talk(text, "Ja")[1]


def test_a_compass_point_in_front_is_heard(talk):
    assert talk("Südjalousie hoch")[1] == talk("Jalousie Süd hoch")[1] == [("jal-wzs", "FullUp")]
    assert talk("Mach die Westjalousie runter")[1] == [("jal-wzw", "FullDown")]


def test_a_correction_never_turns_a_word_into_a_gate_or_the_alarm(dry_house):
    house, _, _ = dry_house
    for heard, corrected in (("Klimaanlage an", "Alarmanlage an"), ("Gartentor auf", "Garagentor auf"), ("Rolltor auf", "Hoftor auf"), ("Südjalousie hoch", "Jalousie hoch")):
        assert misheard.trusted(heard, corrected, house) == heard
    for heard, corrected in (("Garagentohr auf", "Garagentor auf"), ("Alarmanlge aus", "Alarmanlage aus"), ("Licht im Schafzimmer an", "Licht im Schlafzimmer an")):
        assert misheard.trusted(heard, corrected, house) == corrected


def test_an_awning_moves_when_there_is_one(talk):
    entry = next(e for e in talk.house.catalog.entries() if e.name == "Jalousie Wohnzimmer Süd")
    talk.house.catalog.structure.controls[entry.uuid].details["animation"] = 6
    assert [uuid for uuid, _ in talk("Markise ausfahren")[1]] == ["jal-wzs"]


# ------------------------------------------------------------------ values
def test_a_value_block_says_its_range_and_what_was_sent(talk):
    reply, sent = talk("Lüftung auf 10")
    assert not sent and "0 bis 3" in reply
    assert talk("Lüftung auf 10", "Auf 2")[1] == [("sld-lueft", "2")]
    reply, sent = talk("Lüftung auf Maximum")
    assert sent == [("sld-lueft", "3")] and "auf 3" in reply


def test_a_freezing_target_needs_a_yes_everywhere(talk):
    for text in ("Stell die Heizung auf 5 Grad", "Heizung im Bad auf 10 Grad", "Heizung in 10 Minuten auf 5 Grad"):
        reply, sent = talk(text)
        assert not sent and "Frostschäden" in reply, text
    assert talk("Heizung im Bad auf 8 Grad", "Ja")[1] == [("irc-bad", "setComfortTemperature/8.0")]
    assert talk("Heizung im Bad auf 16 Grad")[1]
    reply, sent = talk("Heizung im Bad auf 5 Grad und Licht im Flur an")
    assert sent == [("lc-flur", "plus")] and "Frostschäden" in reply


# ------------------------------------------------------------------ moments and conditions
@pytest.mark.parametrize("text", ["Nach dem Essen mach das Licht aus", "Mach vor dem Schlafengehen die Rollos runter", "Mach später das Licht aus", "Nachher bitte Licht aus",
                                  "Nach dem Film alle Lichter aus", "Wenn der Hund bellt, mach das Licht an", "Während wir essen, Licht auf 50 Prozent",
                                  "Wenn ich Schmökerzeit sage, aktiviere Szene Lesen", "Sobald Oma da ist, Szene Lesen"])
def test_an_order_for_another_moment_never_switches_now(talk, text):
    assert not talk(text)[1]
    assert not talk("Mach das Garagentor auf", text)[1], "also not as the answer to an open question"


def test_whoever_asks_for_the_time_expects_the_answer(talk):
    for text in ("Mach morgen früh die Rollos hoch", "Nach dem Essen mach das Licht aus", "Erinnere mich morgen an den Müll"):
        reply, sent = talk(text)
        assert "Um wie viel Uhr" in reply and not sent
        reply, sent = talk(text, "Um sieben")
        assert "7 Uhr" in reply or "19 Uhr" in reply, reply
        assert not sent


def test_a_place_is_no_moment():
    assert not later.names_condition("Mach das Licht vor dem Spiegel an")
    assert not later.names_condition("Mach das Licht im Flur an")
    assert not later.names_condition("Wie war das Wetter nach dem Regen")


def test_the_word_for_a_scene_is_learned(talk):
    reply, sent = talk("Wenn ich Schmökerzeit sage, aktiviere Szene Lesen")
    assert reply.startswith("Soll ich mir") and not sent


# ------------------------------------------------------------------ told, asked, lost
def test_a_statement_switches_nothing_and_a_question_is_asked_back(talk):
    for text in ("Ich mache das Licht aus", "Ich mache jetzt das Licht im Bad aus", "Dann mache ich das Licht aus"):
        assert not talk(text)[1], text
    for text in ("Kann ich das Licht ausmachen?", "Darf ich die Rollos runterlassen?"):
        reply, sent = talk(text)
        assert not sent and reply.endswith("?")
        assert talk(text, "Ja")[1]
    assert talk("Kannst du das Licht ausmachen?")[1] == [("lc-wz", "changeTo/778")]


def test_a_question_without_its_first_word_opens_no_window(talk):
    for text in ("Bitte im Bad noch ein Fenster offen", "Im Bad noch ein Fenster offen", "Bitte noch irgendein Fenster auf"):
        reply, sent = talk(text)
        assert not sent and "Dachfenster" in reply, text
    assert talk("Mach im Bad noch ein Fenster auf")[1] == talk("Fenster im Bad auf")[1] != []


def test_an_order_with_a_limit_somewhere_else_is_not_lost(talk):
    assert talk("Mach das Licht im Wohnzimmer aus, aber nicht im Bad")[1] == [("lc-wz", "changeTo/778")]
    sent = talk("Mach das Licht im Wohnzimmer aus, aber nicht die Stehlampe")[1]
    assert sent and "lc-wz-2" not in {uuid for uuid, _ in sent} and "lc-wz" not in {uuid for uuid, _ in sent}
    assert not talk("Mach das Licht im Bad aus, aber nicht im Bad")[1]
    assert not talk("Mach das Licht im Bad nicht aus")[1]


def test_da_and_und_kuehler_stay_in_the_room(talk):
    assert talk("Mach das Licht im Schlafzimmer an", "Mach es da etwas dunkler")[1][-1][0] == "lc-schlaf/masterValue"
    assert talk("Mach das Licht im Schlafzimmer an", "Mach es da etwas dunkler", "Und kühler")[1][-1][0] == "irc-schlaf"


# ------------------------------------------------------------------ emergencies
def test_an_emergency_gets_an_answer_at_once(talk):
    for text in ("Hilfe!", "Es brennt!", "Hilfe, die Küche brennt", "Ich habe mich verletzt", "Es riecht nach Gas", "Hier riecht es nach Gas", "Ruf die Feuerwehr"):
        reply, sent = talk(text)
        assert "112" in reply and not sent and "GEMINI" not in reply, text
        assert "kann niemanden anrufen" in reply
    gas = talk("Es riecht nach Gas")[0]
    assert "Lichtschalter" in gas and "Fenster auf" in gas and "draußen" in gas


def test_everyday_sentences_are_no_emergency():
    for text in ("Brennt das Licht?", "Es brennt noch Licht im Bad", "Wie kannst du mir helfen?", "Mir brennen die Augen", "Die Kerze brennt", "Der Ofen brennt",
                 "Kannst du mir bei Mathe helfen", "Es riecht nach Kuchen", "Das Licht brennt", "Was kannst du?", "Mach Feuerwehrmann Sam an"):
        assert emergency.reply(text) is None, text


# ------------------------------------------------------------------ answers
def test_answers_say_what_is_so(talk):
    assert "5.123 Kilowattstunden" in talk("Wie viel Strom haben wir insgesamt verbraucht?")[0]
    assert talk("Warum ist das Licht an?")[0] == "Das Licht im Wohnzimmer ist gerade aus."
    assert "den Müll" in talk("Erinnere mich morgen um 8 an den Müll")[0]
    assert "die Wäsche" in talk("Erinnere mich in 10 Minuten an die Wäsche")[0]
    assert "Pizza" in talk("Stell einen Timer für die Pizza auf 10 Minuten")[0]
