"""Orders about more than one device: exceptions, floors, purposes, slow dimming, comfort, leaving and coming back."""

import asyncio
import json
import time

import pytest

from jarvis.brain import quick
from jarvis.brain.comfort import FADE
from jarvis.voice.arbitration import AreaSession

LIGHTS = {"lc-wz", "lc-kue", "lc-ess", "lc-bad", "lc-buero", "lc-flur", "lc-schlaf", "lc-kind", "sw-terr", "sw-garten"}
BLINDS = {"jal-wzs", "jal-wzw", "jal-kue", "jal-schlaf", "jal-kind", "jal-buero"}


@pytest.fixture
def talk(dry_house):
    house, area, sent = dry_house
    session = AreaSession(area.id)

    def say(text, person=None, talk=session):
        del sent[:]
        reply = asyncio.run(house.coordinator.handle_text(talk, area, text, "de", person))[0]
        return reply, sorted(set(sent))

    say.house, say.area, say.sent, say.session = house, area, sent, session
    return say


def off(uuids):
    return sorted((u, "off" if u.startswith("sw-") else "changeTo/778") for u in uuids)


def devices(sent):
    return {u.split("/")[0] for u, _ in sent}


# ------------------------------------------------------ groups and exceptions
@pytest.mark.parametrize("sentence, expected", [
    ("Alle Lichter außer im Flur aus", LIGHTS - {"lc-flur"}),
    ("Mach alle Lichter aus außer im Flur", LIGHTS - {"lc-flur"}),
    ("Alle Lichter bis auf Küche und Bad aus", LIGHTS - {"lc-kue", "lc-bad"}),
    ("Mach im ganzen Haus das Licht aus, nur nicht im Bad", LIGHTS - {"lc-bad"}),
    ("Alle Rollos außer im Büro runter", BLINDS - {"jal-buero"}),
    ("Alle Rollos außer im Büro und in der Küche hoch", BLINDS - {"jal-buero", "jal-kue"}),
    ("Alles aus außer der Musik", {"lc-wz"}),
    ("Rollos im ganzen Haus auf 50 Prozent", BLINDS),
])
def test_everything_but(talk, sentence, expected):
    reply, sent = talk(sentence)
    assert devices(sent) == expected, reply
    if "außer" in sentence and len(expected) > 1:
        assert "im ganzen Haus" not in reply


def test_an_unknown_exception_switches_nothing(talk):
    reply, sent = talk("Alle Lichter außer dem Kronleuchter aus")
    assert not sent and "noch nichts geschaltet" in reply


def test_one_lamp_of_a_controller_is_spared(talk):
    _, sent = talk("Mach alle Lichter aus außer der Stehlampe")
    assert not any("stehlampe" in u.lower() or u == "lc-wz" for u, _ in sent) and len(sent) == 2


@pytest.mark.parametrize("sentence", ["In zehn Minuten alle Rollos außer im Büro runter", "Um 22 Uhr alle Lichter außer im Flur aus",
                                      "Alle Lichter außer im Flur in einer halben Stunde aus"])
def test_an_exception_with_a_time_waits_for_it(talk, sentence):
    # The first of these moved the blinds at once.
    reply, sent = talk(sentence)
    rule, = talk.house.agenda.list()
    assert not sent and reply.startswith("Sehr wohl. Heute um") or "Morgen" in reply
    assert len(rule.actions) == (5 if "Rollos" in sentence else 9)


@pytest.mark.parametrize("sentence", ["Alle Tore außer dem Garagentor auf", "Mach alle Türen außer der Haustür auf", "Alles außer dem Hoftor zu",
                                      "Nur das Garagentor auf", "Alle Schlösser bis auf die Haustür auf"])
def test_no_group_ever_contains_a_gate(talk, sentence):
    assert not talk(sentence)[1] and not talk.house.agenda.list()


def test_floors_are_asked_once_and_remembered(talk):
    reply, sent = talk("Licht im Erdgeschoss aus")
    assert reply == "Welche Räume gehören zu „Erdgeschoss“?" and not sent
    reply, sent = talk("Wohnzimmer, Küche und Flur")
    assert devices(sent) == {"lc-wz", "lc-kue", "lc-flur"}
    assert devices(talk("Licht im Erdgeschoss aus")[1]) == {"lc-wz", "lc-kue", "lc-flur"}


def test_a_floor_is_taught_in_one_sentence(talk):
    assert talk("Zu oben gehören Schlafzimmer, Bad und Büro")[0] == "Gemerkt. Zu „oben“ gehören jetzt Schlafzimmer, Bad und Büro."
    assert devices(talk("Alle Rollos oben runter")[1]) == {"jal-schlaf", "jal-buero"}
    assert talk("Zu unten gehört der Weinkeller")[0].startswith("Einen solchen Raum kenne ich nicht")


def test_only_this_lamp(talk):
    reply, sent = talk("Nur die Pendelleuchte an")
    assert ("lc-ess", "changeTo/778") in sent and any(cmd == "on" for _, cmd in sent), reply


# --------------------------------------------------------------- levels, moods
@pytest.mark.parametrize("sentence, level", [("Mach das Licht in der Küche halb so hell", 30), ("Licht im Esszimmer doppelt so hell", 80),
                                             ("Licht im Büro halb so hell", 15), ("Mach das Licht in der Küche doppelt so hell", 100)])
def test_relative_brightness_starts_from_the_real_level(talk, sentence, level):
    assert [cmd for _, cmd in talk(sentence)[1]] == [str(level)]


def test_a_dark_lamp_has_no_half(talk):
    reply, sent = talk("Mach das Licht halb so hell")
    assert not sent and reply.endswith("Auf wie viel Prozent soll ich es stellen?")
    assert [cmd for _, cmd in talk("40 Prozent")[1]] == ["40"]


@pytest.mark.parametrize("sentence, expected", [
    ("Mach es gemütlich", ("lc-wz", "changeTo/4")), ("Licht zum Lesen im Schlafzimmer", ("lc-schlaf", None)),
    ("Ich möchte im Wohnzimmer lesen", ("lc-wz", "changeTo/3")), ("Wir schauen jetzt einen Film", ("lc-wz", "changeTo/2")),
])
def test_a_purpose_becomes_the_mood_of_the_room(talk, sentence, expected):
    (uuid, cmd), = talk(sentence)[1]
    assert uuid == expected[0] and cmd.startswith("changeTo/") and cmd == (expected[1] or cmd)


def test_white_that_the_lamp_cannot_do_is_said(talk):
    reply, sent = talk("Licht auf 30 Prozent und warmweiß")
    assert [cmd for _, cmd in sent] == ["30"] and reply.endswith("Die Lichtfarbe lässt sich dort nicht ändern.")


# --------------------------------------------------------------- slow dimming
def fades(house):
    return [t for t in house.timers.list() if t["text"].startswith(FADE)]


def step(talk, ago):
    """Run the waiting step as if it had been started so many seconds earlier."""
    timer, = fades(talk.house)
    talk.house.timers.cancel(bereich_id=None, timer_id=timer["id"])
    state = json.loads(timer["text"][len(FADE):])
    state["a"] = round(time.time() - ago)
    del talk.sent[:]
    asyncio.run(talk.house.coordinator.comfort.fade_step({**timer, "text": FADE + json.dumps(state)}))
    return list(talk.sent)


def test_a_light_goes_out_slowly(talk):
    reply, sent = talk("Dimm das Licht in der Küche in 10 Minuten langsam aus")
    assert not sent and "über 10 Minuten, bis es aus ist" in reply
    kitchen = talk.house.catalog.find("lc-kue")
    assert [cmd for _, cmd in step(talk, 300)] == ["30"] and quick.brightness(talk.house, kitchen) == 30
    assert step(talk, 601) == [("lc-kue", "changeTo/778")] or not quick.lit(talk.house, kitchen)
    assert not fades(talk.house)


def test_a_hand_on_the_switch_ends_it(talk):
    talk("Dimm das Licht in der Küche in 10 Minuten langsam aus")
    step(talk, 60)
    talk.house.miniserver.values["s-kue-mv"] = 100
    assert step(talk, 300) == [] and not fades(talk.house)


def test_undo_ends_it_too(talk):
    talk("Dimm das Licht in der Küche in 10 Minuten langsam aus")
    talk("Mach das rückgängig")
    assert not fades(talk.house)


def test_a_tampered_fade_never_reaches_a_gate(talk):
    gate = talk.house.catalog.find("gate-gar")
    state = {"t": "x", "a": time.time() - 5, "s": 10, "z": 0, "p": 0.0, "l": [[gate.short_id, 50]]}
    asyncio.run(talk.house.coordinator.comfort.fade_step({"text": FADE + json.dumps(state), "bereich_id": talk.area.id}))
    assert not talk.sent


# --------------------------------------------------------------------- blinds
@pytest.mark.parametrize("sentence, expected", [
    ("Lamellen im Büro waagerecht", [("jal-buero", "manualLamelle/0")]),
    ("Mach im Büro Schatten", [("jal-buero", "shade")]),
    ("Sichtschutz im Büro", [("jal-buero", "FullDown")]),
    ("Rollo im Büro einen Spalt auf", [("jal-buero", "manualPosition/90")]),
    ("Rollos im Schlafzimmer zu drei Vierteln runter", [("jal-schlaf", "manualPosition/75")]),
    ("Lamellen im Schlafzimmer waagerecht", []),
])
def test_blinds(talk, sentence, expected):
    assert talk(sentence)[1] == expected


def test_glare_with_the_light_off_offers_the_blinds(talk):
    reply, sent = talk("Es ist zu hell")
    assert reply == "Das Licht ist schon aus. Soll ich beschatten?" and not sent
    assert talk("Ja")[1] == [("jal-wzs", "shade"), ("jal-wzw", "shade")]


# -------------------------------------------------------------------- heating
@pytest.mark.parametrize("sentence, uuid, target", [
    ("Mir ist kalt", "irc-wz", 22.5), ("Mir ist viel zu kalt", "irc-wz", 23.5), ("Mir ist im Bad zu warm", "irc-bad", 22.0), ("Es ist viel zu warm im Bad", "irc-bad", 21.0),
])
def test_feeling_cold_or_warm(talk, sentence, uuid, target):
    (sent_to, cmd), = talk(sentence)[1]
    assert sent_to == uuid and f"{target:g}" in cmd


def test_heating_off_is_lowered_after_a_question(talk):
    reply, sent = talk("Heizung aus im Bad")
    assert "16 Grad" in reply and not sent
    assert [u for u, _ in talk("Ja")[1]] == ["irc-bad"]
    assert not talk("Heizung aus im Bad")[1] and not talk("Nein")[1]


def test_all_heatings(talk):
    assert {u for u, _ in talk("Alle Heizungen auf 18 Grad")[1]} == {"irc-wz", "irc-bad", "irc-schlaf", "irc-buero", "irc-kind"}
    assert {u for u, _ in talk("Alle Heizungen außer im Bad ein Grad kälter")[1]} == {"irc-wz", "irc-schlaf", "irc-buero", "irc-kind"}


# ---------------------------------------------------------- coming and going
def test_leaving_names_what_is_open_and_waits(talk):
    reply, sent = talk("Ich gehe zur Arbeit")
    assert "Hoftor" in reply and reply.endswith("Soll ich alle Lichter ausschalten?") and not sent
    assert talk("Nein") == ("Gut, ich lasse alles, wie es ist.", [])
    talk("Ich gehe zur Arbeit")
    assert devices(talk("Ja")[1]) == {"lc-kue", "lc-ess", "lc-buero"}


def test_a_holiday_lowers_the_heating_and_puts_it_back(talk):
    house = talk.house
    before = house.miniserver.values["s-irc-bad-t"]
    reply, sent = talk("Wir fahren in den Urlaub")
    assert "Heizung auf 17 Grad" in reply and not sent
    sent = talk("Ja")[1]
    assert {u for u in devices(sent) if u.startswith("irc")} == {"irc-wz", "irc-bad", "irc-schlaf", "irc-buero", "irc-kind"}
    assert not any(u.startswith(("gate", "alarm", "win")) for u, _ in sent)
    house.miniserver.values["s-irc-bad-t"] = 17
    reply, sent = talk("Wir sind wieder da")
    assert reply.startswith("Willkommen zurück") and not sent
    assert any(u == "irc-bad" and f"{before:g}" in cmd for u, cmd in talk("Ja")[1])
    assert "Heizung" not in talk("Ich bin wieder da")[0]


def test_a_device_locked_meanwhile_is_left_out(talk):
    talk("Ich gehe schlafen")
    kitchen = talk.house.catalog.find("lc-kue")
    talk.house.catalog.update(kitchen.short_id, allowed=False)
    assert "lc-kue" not in devices(talk("Ja bitte")[1])


def test_somebody_else_does_not_answer_for_the_speaker(talk):
    talk("Heizung aus im Bad", person="anna")
    state = talk.session.pending
    assert state is not None and state.person_id == "anna"


@pytest.mark.parametrize("sentence", ["Ich fahre morgen in den Urlaub", "Wohin soll ich in den Urlaub fahren?", "Ich gehe zum Arzt", "Wir essen heute Abend Pizza",
                                      "Mir ist langweilig", "Halb so wild", "Unten ist es kalt", "Ich verlasse mich auf dich"])
def test_what_only_sounds_like_the_house_stays_a_conversation(talk, sentence):
    from jarvis.brain.tools import Turn

    turn = Turn(area=talk.area, lang="de", text=sentence, session=talk.session)
    assert asyncio.run(talk.house.coordinator.comfort.handle(turn)) is None and not talk.sent
