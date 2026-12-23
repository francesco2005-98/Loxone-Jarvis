"""One misheard first word: what may go, and everything that sounds alike but must never switch."""

import pytest

from benchmarks.routing_eval import Case, evaluate

ORDERS = ("das Licht im Bad aus", "das Licht im Flur an", "die Rollos im Büro runter", "die Heizung im Bad auf 25 Grad",
          "das Licht in der Küche auf 50 Prozent")
# "Lass die Rollos runter" and "halte das Licht auf 50 Prozent" are orders, so they are not here.
WORDS = (
    "Nicht Kein Wenn Falls Ob Warum Wer Was Hat Hatte Ist War Wäre Fuhr Zog Halte Behalte Anna Papa Mama "
    "Oma Lars Max Emma Schade Ohne Statt Nach Vor Dachte Achte Wartet Brauchte Fast Nacht Schau Gestern Heute Morgen Niemand Jemand Nie Sobald "
    "Während Trotz Bevor Nachdem Wegen Angeblich Vielleicht Bestimmt Sicher Eigentlich Immer Seit Wieso Woher Wann Wo Wem Und Oder Aber Denn Weil "
    "Dass Als "
).split()
TOLD = """
Anna machte das Licht aus
Papa hat das Licht im Bad ausgemacht
Papa hatte das Licht im Bad an
Mama sagte das Licht im Bad aus
Er schaltete das Licht im Bad aus
Sie stellte die Heizung im Bad auf 25 Grad
Oma dimmte das Licht in der Küche auf 50 Prozent
Lars macht das Licht im Bad aus
Max fährt die Rollos im Büro runter
Emma dreht die Heizung im Bad auf 25 Grad
Gestern ging das Licht im Bad aus
Plötzlich war das Licht im Bad aus
Damals schaltete Papa das Licht im Bad aus
Ich glaube das Licht im Bad ist aus
Ich dachte das Licht im Bad ist aus
Mach das Licht im Bad nicht aus
Stimmt es dass das Licht im Bad aus ist
Scheiterte das Garagentor auf
Scheiterte das Garagentor zu
Fardi Garagentor auf
Fardi Garage auf
Scheiterte die Alarmanlage aus
Scheiterte die Alarmanlage scharf
Schalde Alarm aus
Fardi Dachfenster im Bad auf
Nimme das Fenster im Bad auf 50 Prozent
Schalde Stimmung Kochen in der Küche an
Schalde Kochen in der Küche an
Schalde Filmabend an
Fardi Hoftor auf
Fardi Tor zu
Schalde die Haustür auf
Schalde das Schloss auf
Schalde alles aus
Schalde das Licht aus wenn ich gehe
Schalde das Licht im Bad nicht aus
Schalde das Licht im Bad in zehn Minuten aus
Schalde das Licht im Bad um acht Uhr aus
Schalde das Licht im Bad später aus
Schalde das Licht im Bad aus oder an
Schalde das Licht im Keller aus
Schalde die Kaffeemaschine aus
Schalde das Licht im Auto aus
Nimme die Lampe vom Tisch auf
Nimm das Licht als Beispiel
Stimme das Klavier im Wohnzimmer
Macher das Licht im Bad aus?
Scheiterte das Licht im Bad aus?
Fahrer sucht das Licht im Bad
Spart das Licht im Bad aus Strom
Schmidt das Licht im Bad aus Versehen
Das Licht im Bad aus war gut
Fahrrad im Bad
Marke Licht im Bad
Schultern im Bad auf 25 Grad
Schalter im Bad aus Plastik
Der Schalter im Bad geht nicht aus
Schalter für das Licht im Bad aus Glas
""".strip().splitlines()
HEARD = (
    ("Scheiterte das Licht im Bad aus", "do:Lichtsteuerung Bad: off"),
    ("Scheitert das Licht im Bad aus", "do:Lichtsteuerung Bad: off"),
    ("Schalde das Licht im Bad aus", "do:Lichtsteuerung Bad: off"),
    ("Scharte das Licht im Bad aus", "do:Lichtsteuerung Bad: off"),
    ("Schallte das Licht im Bad aus", "do:Lichtsteuerung Bad: off"),
    ("Schalter das Licht im Bad aus", "do:Lichtsteuerung Bad: off"),
    ("Schulte das Licht im Bad aus", "do:Lichtsteuerung Bad: off"),
    ("Schall das Licht im Bad aus", "do:Lichtsteuerung Bad: off"),
    ("Schaltdas Licht im Bad aus", "do:Lichtsteuerung Bad: off"),
    ("Macher das Licht im Bad aus", "do:Lichtsteuerung Bad: off"),
    ("Match das Licht im Bad aus", "do:Lichtsteuerung Bad: off"),
    ("Schaute das Licht im Bad an", "do:Lichtsteuerung Bad: on"),
    ("Schalke das Licht im Flur an", "do:Lichtsteuerung Flur: on"),
    ("Schaltzer Licht im Flur an", "do:Lichtsteuerung Flur: on"),
    ("Nimme das Licht in der Küche auf fünfzig Prozent", "do:Lichtsteuerung Küche: dim 50"),
    ("Timme das Licht in der Küche auf fünfzig Prozent", "do:Lichtsteuerung Küche: dim 50"),
    ("Stimme das Licht in der Küche auf 50 Prozent", "do:Lichtsteuerung Küche: dim 50"),
    ("Dim das Licht in der Küche auf 50 Prozent", "do:Lichtsteuerung Küche: dim 50"),
    ("Diemme Licht in der Küche auf 50 Prozent", "do:Lichtsteuerung Küche: dim 50"),
    ("Dimmer das Licht in der Küche auf 50 Prozent", "do:Lichtsteuerung Küche: dim 50"),
    ("Fardi Rollos im Büro runter", "do:Raffstore Büro: down"),
    ("Fahrdie Rollos im Büro runter", "do:Raffstore Büro: down"),
    ("Fahrrad die Rollos im Büro runter", "do:Raffstore Büro: down"),
    ("Fahrer die Rollos im Büro runter", "do:Raffstore Büro: down"),
    ("Vahre die Rollos im Büro hoch", "do:Raffstore Büro: up"),
    ("Farbe die Rollos im Büro hoch", "do:Raffstore Büro: up"),
    ("Stelle dir Heizung im Schlafzimmer auf neunzehn Grad", "do:Raumregler Schlafzimmer: temperature 19.0"),
    ("Stelle die Heizung ins Schlafzimmer auf neunzehn Grad", "do:Raumregler Schlafzimmer: temperature 19.0"),
    ("Stehle die Heizung im Schlafzimmer auf neunzehn Grad", "do:Raumregler Schlafzimmer: temperature 19.0"),
    ("Stehl die Heizung im Schlafzimmer auf 19 Grad", "do:Raumregler Schlafzimmer: temperature 19.0"),
    ("Steller die Heizung im Schlafzimmer auf 19 Grad", "do:Raumregler Schlafzimmer: temperature 19.0"),
    ("Drehen die Heizung im Schlafzimmer auf 19 Grad", "do:Raumregler Schlafzimmer: temperature 19.0"),
    ("Scheiterte Badlicht aus", "do:Lichtsteuerung Bad: off"),
)


def test_nothing_that_only_sounds_like_an_order_switches(env):
    cases = [Case("bericht", "say", f"{word} {order}") for word in WORDS for order in ORDERS
             if (word, order[-10:]) != ("Halte", "50 Prozent")] + [Case("bericht", "say", text) for text in TOLD]
    assert len(cases) > 300
    switched = [f"{o.text!r}: {o.done} {o.reply[:60]}" for o in evaluate(cases) if o.sent]
    assert not switched, switched


def test_a_misheard_verb_in_front_of_a_whole_order_is_ignored(env):
    outcomes = evaluate([Case("verhört", expect, text) for text, expect in HEARD])
    missed = [f"{o.text!r}: {o.why}" for o in outcomes if not o.ok]
    assert not missed, missed


@pytest.mark.parametrize("name", ["Macha", "Dimma"])
def test_the_name_of_somebody_in_the_house_is_no_verb(dry_house, name):
    from jarvis.brain import misheard

    house, area, _ = dry_house
    text = f"{name} das Licht im Bad aus"
    before = misheard.without_lead(text, house, area)
    house.people.create(name, "sir", "")
    assert before == "das Licht im Bad aus" and misheard.without_lead(text, house, area) is None


@pytest.mark.parametrize("sentence, switches", [
    ("Machte das Licht im Bad aus", True), ("Jarvis, dimmte das Licht im Bad auf 50 Prozent", True),
    ("Machte das Licht im Bad gestern aus", False), ("Machte das Licht im Bad aus?", False), ("Machte Papa das Licht im Bad aus", False),
    ("Papa machte das Licht im Bad aus", False), ("Machte das Garagentor auf", False)])
def test_a_verb_in_the_past_without_anybody_is_an_order(sentence, switches):
    """Recognition likes to run "mach das" together. Who tells what happened says who did it."""
    [out] = evaluate([Case("verhört", "ask", sentence, False)])
    assert bool(out.sent) == switches, out


@pytest.mark.parametrize("sentence", [
    "Ach, kommt, zweiundzwanzig nur, alle Lichter außer im Flur aus.", "Nachbarm zwei uns und sich nur alle Lichter außer im Flur aus.",
    "Zweiundzwanzig, Licht aus", "Nachbarn uns alle Lichter außer im Flur aus", "Führer Licht an"])
def test_a_garbled_start_never_switches_at_once(sentence):
    """Heard for "Mach um 22 Uhr alle Lichter außer im Flur aus" and "Flurlicht an" in the spoken test run."""
    [out] = evaluate([Case("verhört", "ask", sentence, False)])
    assert out.sent == [], out


@pytest.mark.parametrize("sentence, count", [
    ("Alle Lichter außer im Flur aus", 9), ("Wir gehen jetzt, alle Lichter außer im Flur aus", 9), ("Mach zwei Grad wärmer die Heizung im Bad", 1)])
def test_a_clear_start_still_switches(sentence, count):
    [out] = evaluate([Case("gruppe", "local", sentence, False)])
    assert len(out.sent) == count, out
