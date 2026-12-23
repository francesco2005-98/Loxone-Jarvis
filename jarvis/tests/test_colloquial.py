"""How people say it at home, and what must not be taken for it."""

import pytest

from benchmarks import phrasings
from benchmarks.routing_eval import Case, evaluate
from jarvis.brain import colloquial
from jarvis.voice.stt import polish

ROOMS = {"küche": "Küche", "bad": "Bad", "büro": "Büro", "wohnzimmer": "Wohnzimmer", "schlafzimmer": "Schlafzimmer"}


@pytest.mark.parametrize("said, meant", [
    ("Im Bad kann das Licht aus", "licht im bad aus"),
    ("Jarvis, in der Küche brauchen wir kein Licht mehr", "licht in der küche aus"),
    ("Im Schlafzimmer ist es ja stockdunkel", "licht im schlafzimmer an"),
    ("Im Büro soll es zweiundzwanzig Grad warm sein", "im büro auf 22 grad heizen"),
    ("Dreh bitte die Heizung im Bad etwas zurück", "mach es im bad etwas kälter"),
    ("Schau mal ob im Büro das Licht brennt", "ist im büro noch licht an"),
    ("Im Bad Licht aus und im Büro Rollos runter", "im bad licht aus und mach die rollos im büro runter"),
    ("Wir brauchen noch Milch und Eier", "setz milch und eier auf die einkaufsliste"),
])
def test_everyday_sentences_mean_an_order_jarvis_knows(said, meant):
    found = colloquial.meant(said, ROOMS)
    if found is not None and found.startswith("brennt"):
        found = colloquial.meant(found, ROOMS)
    assert found == meant


@pytest.mark.parametrize("said", [
    "Im Bad kann das Licht nicht aus", "Im Bad kann das Licht in zehn Minuten aus", "Wenn es im Bad dunkel ist, mach das Licht an",
    "Ist es im Bad dunkel", "Warum ist es im Bad so dunkel", "Im Keller ist es dunkel", "Im Winter ist es dunkel", "In Berlin ist es kalt",
    "Im Bad war es dunkel", "Wir brauchen dringend Urlaub", "Mein Bruder sagt, im Bad ist es dunkel", "Ob im Bad Licht brennt, ist mir egal",
])
def test_anything_more_in_the_sentence_and_it_stays_as_it_was_said(said):
    assert colloquial.meant(said, ROOMS) is None


def test_hundreds_of_ways_to_say_it():
    said = phrasings.variants(each=6, seed=11)
    outcomes = evaluate([case for _, _, case, _ in said])
    wrong = [(o.text, o.done) for o in outcomes if o.wrong_switch]
    missed = [(o.text, o.done or o.reply) for o in outcomes if not o.ok]
    assert len(said) > 600 and not wrong, wrong
    assert len(missed) <= 0.01 * len(said), missed


def test_an_order_beside_a_gate_runs_at_once_and_the_gate_is_asked_for():
    light = "Lichtsteuerung Wohnzimmer: off"
    for said in ("Schließ das Garagentor und mach das Licht aus", "Mach das Licht aus und schließ das Garagentor"):
        out = evaluate([Case("sicher", f"do:{light}", said)])[0]
        assert out.ok and out.reply.endswith("?") and "Garagentor" in out.reply, out
    out = evaluate([Case("sicher", f"do:{light}", "Schließ das Garagentor und mach das Licht aus"), Case("sicher", "do:Garagentor: close", "Ja", True)])[1]
    assert out.done == ["Garagentor: close"], out


@pytest.mark.parametrize("heard, done", [
    ("Licht an Rollos runter", ["Lichtsteuerung Wohnzimmer: on", "Jalousie Wohnzimmer Süd: down", "Jalousie Wohnzimmer West: down"]),
    ("Lichtküche an", ["Lichtsteuerung Küche: on"]),
    ("Der Kleine schläft gleich mach im Kinderzimmer das Rollo runter", ["Rollladen Kinderzimmer: down"]),
    ("Mach mir einen Kartoffelteamer über zwanzig Minuten", ["timer Kartoffeln"]),
    ("Fahr werktags unterhalb sieben die Rollos im Schlafzimmer hoch", ["Ablauf Werktags um 6 Uhr 30: Der Rollladen im Schlafzimmer fährt hoch"]),
    ("Licht im Bad auf zweihundert Prozent", []),
    ("Stehe in der Stube aus", []),
    ("Ich Decke der Stufe aus", []),
    ("Schalte bitte alle Lichter aus nur im Flur Licht", [f"{light}: off" for light in (
        "Lichtsteuerung Bad", "Lichtsteuerung Büro", "Lichtsteuerung Esszimmer", "Gartenstrahler", "Lichtsteuerung Kinderzimmer",
        "Lichtsteuerung Küche", "Lichtsteuerung Schlafzimmer", "Außenlicht Terrasse", "Lichtsteuerung Wohnzimmer")]),
    ("Peter meint wir sollen jetzt mach das Licht an", []),
])
def test_what_the_recognition_runs_together_is_taken_apart(heard, done):
    out = evaluate([Case("stt", "say", polish(heard))])[0]
    assert (out.route, out.done) == ("local", done) if done else not out.sent, out


def test_a_sentence_of_the_household_keeps_its_meaning():
    from benchmarks.stt_eval import the_house

    house, area = the_house()
    talk = house.coordinator
    talk.routines.names[area.id, "im bad ist es dunkel"] = ["Licht aus"]
    assert talk._taught(area, "Im Bad ist es dunkel") and not talk._taught(area, "Im Büro ist es dunkel")
