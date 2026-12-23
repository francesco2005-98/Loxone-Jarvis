"""What Jarvis did and why, what the meter counted, and answers instead of orders that make no sense."""

import asyncio
import time
from datetime import datetime, timedelta

import pytest

from jarvis.voice.arbitration import AreaSession


@pytest.fixture
def home(dry_house):
    house, area, sent = dry_house
    session = AreaSession(area.id)

    def say(text):
        return asyncio.run(house.coordinator.handle_text(session, area, text, "de", None))[0]

    return house, area, sent, say


def test_what_and_why_name_the_order(home):
    _, _, _, say = home
    say("Licht im Bad aus")
    assert say("Was hast du gerade gemacht?") == "Gerade eben habe ich das Licht im Bad ausgeschaltet."
    for question in ("Warum hast du das Licht ausgemacht?", "Wer hat das Licht im Bad ausgemacht?", "Warum ist das Licht im Bad aus?"):
        assert say(question).endswith("Der Auftrag lautete: „Licht im Bad aus“."), question


def test_everything_one_sentence_did_belongs_together(home):
    _, _, _, say = home
    say("Licht im Flur an")
    say("Licht in Küche und Bad aus und die Rollos im Büro runter")
    said = say("Was hast du gerade gemacht?")
    assert "Küche" in said and "Bad" in said and "Raffstore im Büro heruntergefahren" in said and "Flur" not in said


def test_a_rule_is_named_as_the_cause(home):
    house, area, _, say = home
    entry = next(e for e in house.catalog.entries() if e.name == "Lichtsteuerung Bad")
    rule = house.agenda.add(area=area.id, trigger={"kind": "time", "at": "22:00", "days": list(range(7))},
                            actions=[{"uuid": entry.uuid, "action": "off", "value": None, "value2": None}], say="", once=False)
    asyncio.run(house.agenda._carry_out(rule))
    assert "Das war ein eingerichteter Ablauf" in say("Warum hast du das Licht im Bad ausgemacht?")


def test_what_somebody_else_switched_is_not_claimed(home):
    house, _, _, say = home
    assert say("Warum ist das Licht im Bad aus?").startswith("Das weiß ich nicht.")
    house.db.execute("INSERT INTO state_log(uuid, ts, value, number) VALUES('gate-hof', ?, 'open', NULL)", (time.time() - 900,))
    said = say("Warum ist das Hoftor offen?")
    assert said.startswith("Das war nicht ich.") and "seit 15 Minuten offen" in said and "erfahre ich nicht" in said


def test_consumption_comes_from_the_meter(home):
    house, _, _, say = home
    assert "erst seit Kurzem" in say("Wie viel Strom haben wir heute verbraucht?")
    midnight = datetime.now(house.settings.tz).replace(hour=0, minute=0, second=0, microsecond=0)
    counts = [(midnight - timedelta(days=1), 5100.0), (midnight - timedelta(hours=12), 5104.0), (midnight, 5110.5)]
    house.db.executemany("INSERT INTO state_log(uuid, ts, value, number) VALUES('met|total', ?, '', ?)", [(at.timestamp(), n) for at, n in counts])
    assert "Gestern waren es 10,5 Kilowattstunden." in say("Wie viel Strom haben wir gestern verbraucht?")
    assert "Heute bisher sind es 12,5 Kilowattstunden." in say("Wie viel Strom haben wir heute verbraucht?")
    said = say("Wie viel Strom haben wir in den letzten sieben Tagen verbraucht?")
    assert "23 Kilowattstunden" in said and "Aufzeichnung beginnt" in said


def test_an_exchanged_meter_never_counts_backwards(home):
    house, _, _, _ = home
    entry = house.catalog.find("met")
    now = time.time()
    house.db.executemany("INSERT INTO state_log(uuid, ts, value, number) VALUES('met|total', ?, '', ?)",
                         [(now - 90000, 5000.0), (now - 80000, 5004.0), (now - 70000, 1.0), (now - 60000, 3.0)])
    assert house.history.used(entry, now - 90000, now - 60000) == (6.0, None)


def test_the_meter_is_written_down_once_an_hour(home):
    house, _, _, _ = home
    for total in (5123, 5124, 5125):
        house.miniserver.values["s-met-t"] = total
        house.history.changed({"s-met-t"})
    assert [c.number for c in house.history.changes("met|total")] == [5123.0]
    at, day = house.history._counted["met"]
    house.history._counted["met"] = (at - 3700, day)
    house.history.changed({"s-met-t"})
    assert [c.number for c in house.history.changes("met|total")] == [5123.0, 5125.0]


@pytest.mark.parametrize("sentence, reason", [
    ("Stell die Temperatur im Bad auf hundert Grad", "Die Heizung lässt sich zwischen 5 und 30 Grad einstellen. Ich habe nichts geschaltet."),
    ("Heizung im Bad und im Büro auf 50 Grad", "Die Heizung lässt sich zwischen 5 und 30 Grad einstellen. Ich habe nichts geschaltet."),
    ("Stell morgen um sieben die Heizung im Bad auf hundert Grad", "Die Heizung lässt sich zwischen 5 und 30 Grad einstellen. Ich habe nichts vorgemerkt."),
    ("Licht im Bad auf 200 Prozent", "Mehr als 100 Prozent geht nicht. Ich habe nichts geschaltet."),
])
def test_a_refusal_says_what_is_possible(home, sentence, reason):
    _, _, sent, say = home
    assert say(sentence) == reason and not sent


def test_reasons_are_sentences_for_the_ear():
    from jarvis.voice.coordinator import _explain, _reason

    assert _reason("Szene nicht gefunden. Vorhanden: Hell, Aus") == "Diese Stimmung gibt es hier nicht. Vorhanden sind: Hell, Aus."
    assert _reason("Lüftung kann 'dim' nicht. Möglich: on, off") == "Lüftung kann das nicht."
    assert _reason("Das Öffnen ist in Loxone gerade gesperrt.") == "Das Öffnen ist in Loxone gerade gesperrt."
    for note in ("nicht unterstützt", "Temperatur fehlt", "Ungültige Sequenz.", "Diese Sprachzuordnung hat sich geändert."):
        assert _reason(note) is None, note
    assert _explain("KeyError").startswith("Verzeihung")


def test_darker_never_switches_a_light_that_is_off(home):
    _, _, sent, say = home
    say("Licht in der Küche aus")
    sent.clear()
    for sentence in ("Küche dunkler", "noch dunkler", "viel dunkler", "Mach das Licht in der Küche etwas dunkler"):
        assert say(sentence) == "Das Licht in der Küche ist schon aus.", sentence
    assert not sent
    say("Licht in der Küche auf 100 Prozent")
    sent.clear()
    assert "voller Helligkeit" in say("Mach das Licht in der Küche heller") and not sent


def test_a_pronoun_needs_something_to_stand_for(home):
    house, _, sent, say = home
    for sentence in ("Mach sie aus", "Fahr sie runter", "Mach ihn an", "Schalte diese aus", "Stell sie auf 50 Prozent"):
        assert say(sentence) == "Was genau meinen Sie?", sentence
        house.coordinator.sessions.clear()
        say("Nein")
    assert not sent


def test_on_and_off_again_keeps_both_halves(home):
    _, _, sent, say = home
    assert "geht es wieder aus" in say("Mach das Licht im Bad an, in fünf Minuten wieder aus")
    assert [cmd for uuid, cmd in sent if uuid.startswith("lc-bad")] and "changeTo/778" not in str(sent)


@pytest.mark.parametrize("sentence", [
    "Mach das Licht im Bad aus, und die Musik", "Er rief, mach das Licht im Bad aus", "Papa meinte, mach das Licht im Bad aus",
    "Das Lied heißt, mach das Licht im Bad aus", "Ich weiß nicht, mach das Licht im Bad an", "Hat jemand gerufen, mach das Licht im Bad an",
    "In zehn Minuten kommen Gäste, mach das Licht im Flur an", "Mach das Licht im Bad aus, wenn ich schlafe",
])
def test_a_remark_that_changes_the_order_stops_it(home, sentence):
    house, area, _, _ = home
    assert house.coordinator._main_clause(area, sentence) is None


def test_missing_things_go_on_the_list(home):
    _, _, _, say = home
    assert "Butter" in say("Butter ist alle, setz sie auf die Einkaufsliste")
    assert "Milch." in say("Wir haben keine Milch mehr, schreib sie bitte auf die Einkaufsliste")
    assert "Butter und Milch" in say("Was müssen wir noch einkaufen?")
