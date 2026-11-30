import asyncio
import time

import pytest

from jarvis.brain import quick
from jarvis.brain.tools import Turn
from jarvis.loxone.client import NotConnected
from jarvis.loxone.protocol import Reply
from jarvis.loxone.structure import parse

STRUCTURE = {
    "rooms": {"r-wohn": {"name": "Wohnzimmer"}, "r-bad": {"name": "Bad"}, "r-out": {"name": "Außen"}},
    "controls": {
        "jal": {"name": "Rollo Süd", "type": "Jalousie", "uuidAction": "jal", "room": "r-wohn", "states": {"position": "s-jp", "shadePosition": "s-js"}},
        "win": {"name": "Dachfenster", "type": "Window", "uuidAction": "win", "room": "r-bad", "states": {"position": "s-wp"}},
        "gate": {"name": "Hoftor", "type": "Gate", "uuidAction": "gate", "states": {"position": "s-gp"}},
        "dim": {"name": "Spots", "type": "Dimmer", "uuidAction": "dim", "room": "r-wohn", "cat": "c-l", "states": {"position": "s-dp"}},
        "sw": {"name": "Steckdose Lampe", "type": "Switch", "uuidAction": "sw", "room": "r-wohn", "states": {"active": "s-sa"}},
        "sld": {"name": "Lüftung Stufe", "type": "Slider", "uuidAction": "sld", "details": {"min": 0, "max": 4, "format": "%.0f Stufe"}, "states": {"value": "s-lv"}},
        "irc": {"name": "Raumregler Bad", "type": "IRoomControllerV2", "uuidAction": "irc", "room": "r-bad", "states": {"tempActual": "s-ta", "tempTarget": "s-tt", "operatingMode": "s-om"}},
        "tin": {"name": "Temperatur Wohnzimmer", "type": "InfoOnlyAnalog", "uuidAction": "tin", "room": "r-wohn", "details": {"format": "%.1f°C"}, "states": {"value": "s-tv"}},
        "tout": {"name": "Außentemperatur", "type": "InfoOnlyAnalog", "uuidAction": "tout", "room": "r-out", "details": {"format": "%.1f°C"}, "states": {"value": "s-to"}},
        "dig": {"name": "Regen", "type": "InfoOnlyDigital", "uuidAction": "dig", "details": {"text": {"on": "Es regnet", "off": "trocken"}}, "states": {"active": "s-rain"}},
        "met": {"name": "Hausverbrauch", "type": "Meter", "uuidAction": "met", "details": {"actualFormat": "%.2fkW", "totalFormat": "%.0fkWh"}, "states": {"actual": "s-ma", "total": "s-mt"}},
        "wm": {"name": "Fensterüberwachung", "type": "WindowMonitor", "uuidAction": "wm", "states": {"numOpen": "s-no", "numTilted": "s-nt", "numClosed": "s-nc"}},
        "pd": {"name": "Präsenz Bad", "type": "PresenceDetector", "uuidAction": "pd", "room": "r-bad", "states": {"active": "s-pa"}},
        "alarm": {"name": "Alarmanlage", "type": "Alarm", "uuidAction": "alarm", "states": {"armed": "s-ar"}},
    },
    "cats": {"c-l": {"name": "Beleuchtung", "type": "lights"}},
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
    house.miniserver.values.update(
        {
            "s-jp": 0.4, "s-js": 0.5, "s-wp": 0.3, "s-gp": 1.0, "s-dp": 0, "s-sa": 1, "s-lv": 2,
            "s-ta": 22.34, "s-tt": 21.5, "s-om": 0, "s-tv": 21.47, "s-to": 7.2, "s-rain": 1,
            "s-ma": 1.237, "s-mt": 4321.4, "s-no": 2, "s-nt": 1, "s-nc": 9, "s-pa": 0, "s-ar": 0,
        }
    )
    area = house.areas.create("Wohnbereich")
    area = house.areas.update(area.id, rooms=["Wohnzimmer"])
    entries = {e.name: e for e in house.catalog.entries()}
    return house, area, entries


def cmds(house, entry, action, value=None, value2=None):
    return house.catalog.commands(entry, action, value, value2, house.miniserver.state)


def test_action_words_are_normalized_per_block(home):
    house, _, e = home
    assert cmds(house, e["Rollo Süd"], "open") == [("jal", "FullUp")]
    assert cmds(house, e["Rollo Süd"], "close") == [("jal", "FullDown")]
    assert cmds(house, e["Rollo Süd"], "set", "40") == [("jal", "manualPosition/40")]
    assert cmds(house, e["Rollo Süd"], "lamellen", 30) == [("jal", "manualLamelle/30")]
    assert cmds(house, e["Hoftor"], "auf") == [("gate", "open")]
    assert cmds(house, e["Spots"], "set", "40") == [("dim", "40")]
    assert cmds(house, e["Spots"], "dim", "0") == [("dim", "off")]
    assert cmds(house, e["Spots"], "on", "55") == [("dim", "55")]
    assert cmds(house, e["Lüftung Stufe"], "dim", 9) == [("sld", "4")], "clamped to the slider range"
    assert cmds(house, e["Raumregler Bad"], "set", "21") == [("irc", "setComfortTemperature/21.0")]
    assert cmds(house, e["Alarmanlage"], "on") == [("alarm", "on/1")]
    assert cmds(house, e["Steckdose Lampe"], "toggle") == [("sw", "off")], "toggle reads the current state"


def test_window_block(home):
    house, _, e = home
    window = e["Dachfenster"]
    assert window.group == "window" and window.short_id.startswith("F")
    assert cmds(house, window, "open") == [("win", "fullopen")]
    assert cmds(house, window, "zu") == [("win", "fullclose")]
    assert cmds(house, window, "position", 25) == [("win", "moveToPosition/25")]
    assert house.catalog.describe_state(window, house.miniserver.state) == "30 % offen"


def test_states_read_like_a_person_would_say_them(home):
    house, _, e = home
    describe = lambda name: house.catalog.describe_state(e[name], house.miniserver.state)  # noqa: E731
    assert describe("Rollo Süd") == "40 % geschlossen, Lamellen 50 %"
    assert describe("Temperatur Wohnzimmer") == "21.5°C"
    assert describe("Regen") == "Es regnet"
    assert describe("Hausverbrauch") == "aktuell 1.24kW, gesamt 4321kWh"
    assert describe("Fensterüberwachung") == "2 offen, 1 gekippt, 9 zu"
    assert describe("Präsenz Bad") == "niemand erkannt"
    assert describe("Raumregler Bad") == "ist 22.3 °C, Soll 21.5 °C, Automatik"
    assert describe("Lüftung Stufe") == "2 Stufe"


def test_sensors_are_readable_but_never_switch(home):
    house, area, e = home
    sensor = e["Außentemperatur"]
    assert sensor.group == "sensor" and sensor.allowed, "reading is harmless, so sensors start enabled"
    with pytest.raises(Exception, match="nur zum Ablesen"):
        cmds(house, sensor, "on")
    system = house.brain.system_for(Turn(area=area, lang="de", text=""), False)
    assert f"{sensor.short_id}: 7.2°C" in system
    assert "Sensor/InfoOnlyAnalog" in system and "nur zum Ablesen" in system
    rollo_line = next(l for l in system.splitlines() if l.startswith(e["Rollo Süd"].short_id + " |"))
    assert "slat = Lamellen" in rollo_line


def test_temperature_questions_are_answered_locally(home):
    house, area, e = home
    house.settings.update({"house.default_anrede": ""})
    turn = Turn(area=area, lang="de", text="Wie warm ist es im Bad?")
    reply = run(house.coordinator._quick(turn))
    assert "22,3 Grad" in reply and "Bad" in reply
    reply = run(house.coordinator._quick(Turn(area=area, lang="de", text="Wie warm ist es draußen?")))
    assert "7,2 Grad" in reply and "draußen" in reply
    reply = run(house.coordinator._quick(Turn(area=area, lang="de", text="Wie warm ist es?")))
    assert "21,5 Grad" in reply, "without a room: the sensor of the Bereich"
    assert quick.parse("Wie warm wird es morgen?") is None


def test_command_is_retried_after_a_short_reconnect(home):
    house, area, e = home
    calls = []

    async def command(uuid, cmd):
        calls.append(cmd)
        if len(calls) == 1:
            house.miniserver.connected_flag = True
            raise NotConnected("weg")
        return Reply("ok", "1", 200)

    house.miniserver.command = command
    cls = type(house.miniserver)
    original = cls.__dict__["connected"]
    cls.connected = property(lambda self: getattr(self, "connected_flag", False))
    try:
        result = run(house.brain.runner.execute(e["Spots"], "on", None, None, None))
    finally:
        cls.connected = original
    assert result["ok"] and calls == ["on", "on"]


def test_offer_accepts_natural_action_words(home):
    house, area, e = home
    turn = Turn(area=area, lang="de", text="")
    offer = house.brain.runner.offer({"question": "Rollos zu?", "actions": [{"device": e["Rollo Süd"].short_id, "action": "close"}]}, turn)
    assert offer is not None and offer.actions[0][1] == "down"


def test_blinds_up_and_down_are_not_confused():
    from jarvis.brain import quick

    assert quick.parse("Fahr die Rollos im Wohnzimmer auf").action == "up"
    assert quick.parse("Fahr die Rollos im Wohnzimmer ganz auf").action == "up"
    assert quick.parse("Fahr die Rollos im Wohnzimmer ganz auf").room == "wohnzimmer"
    assert quick.parse("Mach die Rollos im Wohnzimmer zu").action == "down"
    assert quick.parse("Fahr die Rollos im Wohnzimmer ganz zu").room == "wohnzimmer"


def test_decomposed_house_names_still_match(home):
    import unicodedata

    from jarvis.voice.correct import correct

    house, area, _ = home
    house.areas.update(area.id, rooms=[unicodedata.normalize("NFD", "Küche"), "Esszimmer"])
    assert correct("Licht in der Kueche an", house) == "Licht in der Küche an"
    assert correct(unicodedata.normalize("NFD", "Licht in der Küche an"), house) == "Licht in der Küche an"


def test_kroko_wording_is_understood():
    assert quick.parse("Dimm das Licht in der Küche auf dreißig Prozent.").value == 30
    assert quick.parse("dimm das licht auf fünfundsiebzig prozent").value == 75
    assert quick.parse("Dimm das Licht auf hundert Prozent").value == 100
    assert quick.parse("Dimm das Licht auf 40 %").value == 40
    assert quick.parse("schaltet das Licht im Schlafzimmer aus.").action == "off"
    assert quick.parse("macht die Rollos im Wohnzimmer runter").action == "down"
    assert quick.parse("Javas, mach das Licht im Esszimmer an").room == "esszimmer"
    assert quick.parse("Erinnere mich um achtzehn Uhr daran, den Müll rauszubringen").clock == "achtzehn uhr"
    assert quick.parse("Stell mir einen Timer in einer Stunde, da ist das Essen fertig").value == 3600
    assert quick.parse("Bimm das Licht in der Küche auf dreißig Prozent").value == 30
    assert quick.parse("Fahrdi Rollos im Wohnzimmer runter").action == "down"
    assert quick.parse("die Rolllos im Wohnzimmer runter").action == "down"
    assert quick.parse("Ja, wis macht das Licht im Esszimmer an").room == "esszimmer"
    assert quick.parse("Kannst du hier mal das Licht anmachen").action == "on"
    assert quick.parse("Würdest du bitte das Licht im Bad ausschalten").action == "off"
    assert quick.parse("Mach es dunkel").action == "off"
    assert quick.parse("Alle Lichter aus").scope == "all"
    assert quick.parse("Licht überall an").scope == "house"
    assert quick.parse("Dimm das Licht auf die Hälfte").value == 50
    assert quick.parse("Mach das Licht etwas dunkler").action == "rel" and quick.parse("Mach das Licht etwas dunkler").value == -12
    assert quick.parse("Mach das Licht deutlich heller").value == 25
    assert quick.parse("Halt die Rollos im Wohnzimmer").action == "stop"
    assert quick.parse("Fahr die Rollos auf 40 Prozent").action == "position" and quick.parse("Fahr die Rollos auf 40 Prozent").value == 40
    assert quick.parse("Rollos halb zu").value == 50
    assert quick.parse("Mach das Licht im Esszimmer gemütlich") is None
    assert quick.parse("Mach die Steckdose an").kind == "named"
    assert quick.parse("Ist das Licht im Bad an").kind == "status" and quick.parse("Ist das Licht im Bad an").device == "light"
    assert quick.parse("Sind die Fenster offen").device == "window"
    assert quick.parse("Wie viel Strom verbrauchen wir").device == "power"
    assert quick.parse("Ist jemand im Wohnzimmer").device == "presence"
    assert quick.parse("Stell die Heizung im Bad auf 21 Grad").action == "temperature" and quick.parse("Stell die Heizung im Bad auf 21 Grad").value == 21
    assert quick.parse("Stell die Heizung auf Heizen").action == "mode"
    assert quick.parse("Mach das Fenster im Schlafzimmer auf").action == "open"
    assert quick.parse("Schließ das Fenster").action == "close"
    assert quick.parse("Fahr die Lamellen auf 30 Prozent").action == "slat" and quick.parse("Fahr die Lamellen auf 30 Prozent").value == 30
    assert quick.parse("Mach das Licht blau").action == "color" and quick.parse("Mach das Licht blau").scene == "blau"
    assert quick.parse("Mach das Licht warmweiß").action == "white"
    assert quick.parse("Mach das Garagentor auf").kind == "gate" and quick.parse("Mach das Garagentor auf").action == "open"
    assert quick.parse("Alarm scharf").action == "arm"
    assert quick.parse("Musik aus").action == "pause"
    assert quick.parse("Lauter").action == "louder"
    assert quick.parse("Spiel Jazz im Wohnzimmer").action == "search" and quick.parse("Spiel Jazz im Wohnzimmer").scene == "jazz"
    assert quick.parse("Spiel den Favoriten Abend").action == "favorite"
    assert quick.parse("Gute Nacht").kind == "mood" and quick.parse("Gute Nacht").scene == "gute nacht"
    assert quick.parse("Mach gemütlich im Wohnzimmer").scene == "gemütlich"
    for sentence in (
        "Heizung auf Automatik",
        "Stelle die Heizung auf Automatisch um",
        "Kannst du die Heizung auf Automatik stellen",
        "Schalt die Heizung in den Automatikmodus",
        "Wechsel die Heizung bitte auf Heizen",
        "Ich möchte die Heizung auf Kühlen umstellen",
    ):
        cmd = quick.parse(sentence)
        assert cmd is not None and cmd.kind == "climate" and cmd.action == "mode", sentence
    assert quick.parse("Stelle die Heizung im Bad auf 21 Grad ein").action == "temperature"
    assert quick.parse("Kannst du das Licht anmachen").action == "on"
    assert quick.parse("Würdest du bitte das Licht ausschalten").action == "off"
    assert quick.parse("Lass die Rollos runterfahren").action == "down"
    assert quick.parse("Zieh die Rollos hoch").action == "up"
    assert quick.parse("Dreh die Musik lauter").action == "louder"
    assert quick.parse("Brennt das Licht im Bad").kind == "status"
    assert quick.parse("Ist die Heizung eingeschaltet").device == "climate"
    assert quick.parse("Mach das Garagentor zu").action == "close"
    assert quick.parse("Stelle die Heizung im Bad auf 21 Grad ein").value == 21
    assert quick.parse("21 Grad im Bad").action == "temperature" and quick.parse("21 Grad im Bad").room == "bad"
    assert quick.parse("Kannst du das Fenster zumachen").action == "close"
    assert quick.parse("Kipp das Fenster im Bad").scene == "gekippt"
    assert quick.parse("Garagentor aufmachen").action == "open"
    assert quick.parse("Rollos zumachen").action == "down"
    assert quick.parse("Zieh die Jalousien hoch").action == "up"
    assert quick.parse("Stell das Licht auf Blau").scene == "blau"
    assert quick.parse("Licht auf 40 Prozent dimmen").value == 40
    assert quick.parse("Kannst du das Licht etwas heller machen").value == 12
    assert quick.parse("Halt die Musik an").action == "pause"
    assert quick.parse("Spiel weiter").action == "play"
    assert quick.parse("Mach lauter").action == "louder"
    assert quick.parse("Dreh die Musik auf 30 Prozent").action == "volume" and quick.parse("Dreh die Musik auf 30 Prozent").value == 30
    assert quick.parse("Alarm scharf schalten").action == "arm"
    assert quick.parse("Leuchtet das Licht").device == "light"
    assert quick.parse("Sind die Rollos unten").device == "shade"
    assert quick.parse("Ist es dunkel im Wohnzimmer").device == "light"
    assert quick.parse("Haben wir das Licht an").device == "light"
    assert quick.parse("Mach das Licht im Esszimmer an und die Rollos runter") is None
    assert quick.parse("Schalt die Heizung in den Automatikmodus").room is None
    assert quick.parse("Stell den Heizkörper auf Automatik").scene == "automatik"
    assert quick.parse("Dreh die Heizung auf 21").value == 21
    assert quick.parse("Mach überall das Licht an").scope == "house"
    assert quick.parse("Halt die Beschattung an").action == "stop"
    assert quick.parse("Mach die Rolläden zu").action == "down"
    assert quick.parse("Lamellen auf").value == 0
    assert quick.parse("Garagentor auf").action == "open"
    assert quick.parse("Alarm aus").action == "disarm"
    assert quick.parse("Schalt auf Heizen").scene == "heizen"
    assert quick.parse("Kühlmodus").scene == "kühlen"
    assert quick.parse("Auf Automatik stellen die Heizung").action == "mode"
    assert quick.parse("Bitte das Licht im Flur dimmen auf 30 Prozent").room == "flur"
    assert quick.parse("Bitte das Licht im Flur dimmen auf 30 Prozent").value == 30
    assert quick.parse("Stell die Farbe auf Grün").scene == "grün"
    assert quick.parse("Haben wir die Heizung an").device == "climate"
    assert quick.parse("Spiel das nächste Lied").action == "next"
    assert quick.parse("Favorit Abend").action == "favorite" and quick.parse("Favorit Abend").scene == "abend"
    assert quick.parse("Mach es gemütlich").scene == "gemütlich"
    assert quick.parse("21,5 Grad im Bad").value == 21.5
    assert quick.parse("Mach die Heizung aus") is None
    assert quick.parse("Klimaanlage aus") is None


def test_rgb_scene_state_is_shown(home):
    house, _, e = home
    rgb = next(iter(e.values()))
    house.catalog.structure.controls["rgb"] = type(house.catalog.structure.controls["jal"])(
        uuid="rgb", name="Farblicht", type="LightsceneRGB", room="Wohnzimmer", room_uuid="r-wohn",
        category=None, cat_type=None, parent=None, states={"activeScene": "s-rgb"}, details={"sceneList": {"1": "Abend"}},
    )
    house.catalog.sync(house.catalog.structure)
    house.miniserver.values["s-rgb"] = 1
    entry = next(x for x in house.catalog.entries() if x.name == "Farblicht")
    assert house.catalog.describe_state(entry, house.miniserver.state) == "Szene Abend"


def test_a_critical_question_survives_an_unclear_answer(home):
    house, area, e = home
    from jarvis.brain.tools import Pending
    from jarvis.voice.arbitration import AreaSession

    session = AreaSession(area.id)
    gate = e["Hoftor"]
    session.pending = Pending("control", "Tor öffnen?", [(gate, "open", None, None)])
    reply, _ = run(house.coordinator.handle_text(session, area, "Wie meinst du das?", "de", None))
    assert session.pending is not None and session.pending.kind == "control", "the question stays open"
    run(house.coordinator.handle_text(session, area, "Ja", "de", None))
    assert session.pending is None, "the yes was taken and the question is closed"


def test_misheard_room_names_are_corrected(home):
    house, area, _ = home
    house.areas.update(area.id, rooms=["Schlafzimmer", "Esszimmer", "Wohnzimmer", "Küche", "Büro"])
    from jarvis.voice.correct import correct

    assert correct("Mach das Licht im Cafzimmer an", house) == "Mach das Licht im Schlafzimmer an"
    assert correct("Licht im Esszimma aus", house) == "Licht im Esszimmer aus"
    assert correct("im Schlafzimmer", house) == "im Schlafzimmer", "a correct name stays"
    assert correct("im Bad", house) == "im Bad", "short unknown words stay"
    assert correct("Mach das Licht im Keller an", house) == "Mach das Licht im Keller an", "a real other room is not rewritten"
    assert correct("Mach das Licht im Wohn Zimmer an", house) == "Mach das Licht im Wohnzimmer an"
    assert correct("Licht in der Kueche an", house) == "Licht in der Küche an"
    assert correct("Licht im Buro aus", house) == "Licht im Büro aus"
    assert correct("Fahr die Rollos im Wohnzimmer runter", house) == "Fahr die Rollos im Wohnzimmer runter"
    assert correct("das Licht nicht im Keller", house) == "das Licht nicht im Keller"
    assert correct("Jarwis, spiel Spotifi", house) == "Jarvis, spiel Spotify"


def test_local_room_context_and_reading_permissions(home):
    from jarvis.voice.arbitration import AreaSession

    house, area, entries = home
    session = AreaSession(area.id)
    def ask(text):
        return run(house.coordinator.handle_text(session, area, text, "de", None))[0]
    assert "22,3" in ask("Wie warm ist es im Bad?")
    assert "22,3" in ask("Wie warm ist es dort?")
    assert "21,5" in ask("Und im Wohnzimmer auch?")
    assert "1.24" in ask("Was meldet der Hausverbrauch?")
    house.catalog.update(entries["Hausverbrauch"].short_id, allowed=False)
    assert "1.24" not in ask("Was meldet der Hausverbrauch?")
    house.miniserver.disconnected_at = time.time() - 10
    assert "ohne Verbindung" in ask("Wie warm ist es im Bad?")


def test_rain_notice_per_area_only_after_positive_sensor(home):
    house, area, entries = home
    house.miniserver.status = "verbunden"
    house.settings.update({"house.rain_contact": entries["Regen"].short_id})
    house.areas.update(area.id, zone_uuid="audio", rooms=[entries["Dachfenster"].room])
    spoken = []
    async def say(text, lang, targets):
        spoken.append(text)
        return True
    house.speech.say = say
    run(house.rain.check())
    run(house.rain.check())
    assert len(spoken) == 1 and "Dachfenster" in spoken[0]
    house.miniserver.values["s-rain"] = 0
    run(house.rain.check())
    house.miniserver.values["s-rain"] = 1
    run(house.rain.check())
    assert len(spoken) == 2


def test_feedback_waits_for_reported_position(home):
    house, _, entries = home
    house.miniserver.status = "verbunden"
    async def scenario():
        rollo = entries["Rollo Süd"]
        house.feedback.accepted(rollo, "down", None, time.monotonic())
        assert rollo.uuid in house.feedback.pending
        house.miniserver._apply(values={"s-jp": 0.6})
        assert rollo.uuid in house.feedback.pending
        house.miniserver._apply(values={"s-jp": 1.0})
        assert rollo.uuid not in house.feedback.pending
        assert house.events.recent()[0]["kind"] == "feedback"
    run(scenario())
