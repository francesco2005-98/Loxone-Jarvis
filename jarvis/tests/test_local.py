"""What runs at once in the house, without Gemini."""

import asyncio
import time
from datetime import datetime

import pytest

from jarvis.brain import quick, when
from jarvis.loxone.protocol import Reply
from jarvis.loxone.structure import parse
from jarvis.voice.arbitration import AreaSession

from .test_devices import STRUCTURE

VALUES = {
    "s-jp": 0.4, "s-js": 0.5, "s-wp": 0.3, "s-gp": 1.0, "s-dp": 0, "s-sa": 1, "s-lv": 2,
    "s-ta": 22.34, "s-tt": 21.5, "s-om": 0, "s-tv": 21.47, "s-to": 7.2, "s-rain": 1,
    "s-ma": 1.237, "s-mt": 4321.4, "s-no": 2, "s-nt": 1, "s-nc": 9, "s-pa": 0, "s-ar": 0,
}


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


@pytest.fixture
def home(house):
    structure = parse(STRUCTURE)
    house.miniserver.structure = structure
    house.catalog.sync(structure)
    for entry in house.catalog.entries():
        if entry.group != "sensor":
            house.catalog.update(entry.short_id, allowed=True)
    house.miniserver.values.update(VALUES)
    entries = {e.name: e for e in house.catalog.entries()}
    area = house.areas.create("Wohnbereich")
    area = house.areas.update(area.id, rooms=["Wohnzimmer"], main_light=entries["Spots"].short_id)
    sent = []

    async def command(uuid, cmd):
        sent.append((uuid, cmd))
        return Reply("ok", "1", 200)

    house.miniserver.command = command
    house.brain._genai = lambda: (_ for _ in ()).throw(AssertionError("Gemini must not be asked"))
    session = AreaSession(area.id)

    def say(sentence, person=None):
        return run(house.coordinator.handle_text(session, area, sentence, "de", person))[0]

    return house, say, sent, entries, area


def test_questions_about_the_house_are_read_locally(home):
    house, say, sent, entries, area = home
    reply = say("Welche Fenster sind offen?")
    assert "Dachfenster im Bad" in reply and "2 offen" in reply
    house.miniserver.values.update({"s-wp": 0, "s-no": 0, "s-nt": 0})
    assert "alle Fenster sind zu" in say("Sind alle Fenster zu?").replace("Alle", "alle")
    assert "Hoftor ist offen" in say("Ist das Tor offen?")
    assert "Alarmanlage ist unscharf" in say("Ist die Alarmanlage scharf?")
    assert "steht auf 21,5 Grad" in say("Auf wie viel Grad steht die Heizung im Bad?")
    assert "Hausverbrauch" in say("Wie viel Strom verbrauchen wir gerade?")
    warm = say("Wie ist die Temperatur im Wohnzimmer?")
    assert "21,5 Grad" in warm and "Wohnzimmer" in warm
    assert sent == [], "a question never switches anything"


def test_brightness_without_a_number(home):
    house, say, sent, entries, area = home
    spots = entries["Spots"].uuid
    say("Mehr Licht")
    assert sent[-1] == (spots, "on"), "nothing to brighten yet, so the light comes on"
    house.miniserver.values["s-dp"] = 40
    say("Es ist zu dunkel")
    assert sent[-1] == (spots, "55")
    say("Zu hell")
    assert sent[-1] == (spots, "25")
    say("Dimm das Licht etwas")
    assert sent[-1] == (spots, "25")
    say("Viel dunkler")
    assert sent[-1] == (spots, "5"), "40 points down, but dunkler never switches off"
    say("Viel heller")
    assert sent[-1] == (spots, "80")
    say("Licht auf Maximum")
    assert sent[-1] == (spots, "100")
    assert quick.parse("Dimm das Licht im Wohnzimmer auf 30 Prozent").value == 30
    assert quick.parse("Mir ist zu hell") is None


def test_blinds_move_a_bit_and_everywhere(home):
    house, say, sent, entries, area = home
    assert "Das Rollo Süd fährt auf 60 Prozent" in say("Mach die Rollos ein Stück runter")
    assert sent[-1] == ("jal", "manualPosition/60")
    say("Rollos ein bisschen hoch")
    assert sent[-1] == ("jal", "manualPosition/20")
    say("Rollos halb")
    assert sent[-1] == ("jal", "manualPosition/50")
    say("Alle Rollos im ganzen Haus hoch")
    assert sent[-1] == ("jal", "FullUp")
    assert "Die Rollos im ganzen Haus fahren herunter" in say("Mach überall die Rollos runter")
    assert sent[-1] == ("jal", "FullDown")
    assert quick.parse("Mach überall die Rollos runter").scope == "house"


def test_heating_goes_up_by_degrees(home):
    house, say, sent, entries, area = home
    assert "Ich stelle die Heizung im Bad auf 22,5 Grad" in say("Heizung im Bad wärmer")
    assert "Ich stelle die Heizung im Bad auf 19,5 Grad" in say("Mach die Heizung im Bad zwei Grad kälter")
    assert [uuid for uuid, _ in sent] == ["irc", "irc"]
    assert quick.parse("Stell die Heizung auf 21,5 Grad").value == 21.5


def test_clock_date_and_sun(home):
    house, say, sent, entries, area = home
    assert "Uhr" in say("Wie spät?") and "Uhr" in say("Wie viel Uhr haben wir?")
    assert quick.WEEKDAYS[datetime.now(house.settings.tz).weekday()] in say("Welcher Wochentag ist heute?")
    assert quick.parse("Wann geht die Sonne unter").kind == "sun"
    house.settings.update({"house.lat": 48.1, "house.lon": 11.6})
    assert say("Wann geht die Sonne unter?").startswith("Die Sonne ")


def test_wake_up_and_timer_words(home):
    house, say, sent, entries, area = home
    now = datetime.now(house.settings.tz)
    reply = say("Weck mich um 7 Uhr")
    assert "wecke" in reply or "Wecker" in reply or "melde" in reply
    wake = house.timers.list(area.id)[0]
    due = datetime.fromtimestamp(wake["due_at"], house.settings.tz)
    assert (due.hour, due.minute) == (7, 0) and due > now and wake["label"] == "Wecker"
    assert due.date() == now.date() or "morgen" in reply
    house.timers.cancel(bereich_id=area.id)
    say("Stell den Wecker auf halb acht")
    due = datetime.fromtimestamp(house.timers.list(area.id)[0]["due_at"], house.settings.tz)
    assert (due.hour, due.minute) == (7, 30)
    house.timers.cancel(bereich_id=area.id)
    assert "in einer Stunde" in say("Weck mich in einer Stunde")
    house.timers.cancel(bereich_id=area.id)
    say("10 Minuten Timer")
    assert "15 Minuten" in say("Noch 5 Minuten dazu")
    assert abs(house.timers.list(area.id)[0]["due_at"] - time.time() - 900) < 5
    assert when.in_duration(1800) == "in einer halben Stunde" and when.in_duration(60) == "in einer Minute"
    assert quick.parse("Lösch den Timer").kind == "timer_cancel" and quick.parse("Noch etwas dazu") is None


def test_small_wordings(home):
    assert quick.parse("Mach das Licht an bitte Jarvis").action == "on"
    assert quick.parse("Licht in Blau").kind == "color"
    assert quick.parse("Kinomodus").scene == "kino"
    assert quick.parse("Lautstärke 30").value == 30 and quick.parse("Viel lauter").value == 3
    assert quick.parse("Mach das Licht kälter").kind == "tone"
    assert quick.parse("Automatikmodus").kind == "climate"


def test_orders_with_a_comma_and_several_rooms(home):
    house, say, sent, entries, area = home
    say("Licht an, Rollos runter")
    assert sent == [("dim", "on"), ("jal", "FullDown")]
    assert quick.expand_rooms("Licht im Wohnzimmer und im Bad aus") == ["licht im wohnzimmer aus", "licht im bad aus"]
    assert quick.expand_rooms("Licht im Flur, in der Küche und im Bad aus")[1] == "licht in der küche aus"
    assert quick.expand_rooms("Licht im Wohnzimmer aus") is None
    del sent[:]
    say("Stell die Heizung im Bad auf 21,5 Grad")
    assert sent == [("irc", "setComfortTemperature/21.5")], "a decimal comma does not split the sentence"


def test_a_household_sentence_is_taught_and_runs_locally(home):
    house, say, sent, entries, area = home
    question = say("Merke dir: Guten Morgen bedeutet Rollos hoch und Licht an")
    assert "guten morgen" in question and "Rollo Süd fährt hoch" in question and "Spots an" in question
    assert sent == [], "teaching switches nothing"
    assert "gemerkt" in say("Ja")
    say("Jarvis, guten Morgen bitte")
    assert sent == [("jal", "FullUp"), ("dim", "on")]
    say("Wieder aus")
    assert sent[-1] == ("dim", "off"), "a follow-up reaches the devices of the sentence"
    # It survives a restart.
    from jarvis.brain.routines import Routines

    assert Routines(house).get(area.id, "Guten Morgen") == ["Rollos hoch", "Licht an"]
    assert "vergessen" in say("Vergiss den Satz Guten Morgen")
    assert Routines(house).get(area.id, "Guten Morgen") is None


def test_a_household_sentence_stays_within_safe_plain_commands(home):
    house, say, sent, entries, area = home
    assert "nicht merken" in say("Merke dir: Feierabend bedeutet Hoftor auf")
    assert "nicht merken" in say("Merke dir: Feierabend bedeutet Alarmanlage aus")
    assert "eigenen Satz" in say("Merke dir: Licht an bedeutet Rollos runter")
    assert "eigenen Satz" in say("Merke dir: Ja bedeutet Licht an")
    say("Merke dir: Filmabend bedeutet Licht auf 20 Prozent, Rollos runter")
    assert "Abgebrochen" in say("Nein")
    assert house.coordinator.routines.names == {} and sent == []
    say("Merke dir: Filmabend bedeutet Licht auf 20 Prozent, Rollos runter")
    say("Ja")
    house.catalog.update(entries["Rollo Süd"].short_id, allowed=False)
    reply = say("Filmabend")
    assert "nicht mehr freigegeben" in reply and sent == [], "a withdrawn device stops the whole sentence"
