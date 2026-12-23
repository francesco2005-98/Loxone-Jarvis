"""A realistic Loxone house for the routing evaluation. Dry run: no Miniserver, no Gemini, no network.

The names follow what Loxone projects usually contain, including abbreviations ("WZ Deckenlicht"),
compounds ("Pendelleuchte") and device names that are not room names ("Hoftor", "Dachfenster").
Replace it with your own structure by passing a LoxAPP3 export to routing_eval.py (--structure).
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

ROOMS = {
    "r-wz": "Wohnzimmer", "r-kue": "Küche", "r-ess": "Esszimmer", "r-bad": "Bad", "r-buero": "Büro", "r-flur": "Flur",
    "r-schlaf": "Schlafzimmer", "r-kind": "Kinderzimmer", "r-garage": "Garage", "r-terr": "Terrasse", "r-garten": "Garten",
    "r-aussen": "Außen",
}

MOODS = {
    "wz": ["Hell", "Kino", "Lesen", "Gemütlich"],
    "kue": ["Kochen", "Hell"],
    "ess": ["Essen", "Hell"],
    "bad": ["Hell", "Nacht"],
    "schlaf": ["Lesen", "Nacht"],
    "buero": ["Hell"],
    "flur": ["Hell"],
    "kind": ["Hell"],
}


def _lc(key: str, name: str, room: str, circuits: list[tuple[str, str]]) -> dict:
    subs = {f"{key}-{i}": {"name": circuit, "type": kind, "uuidAction": f"lc-{key}-{i}",
                           "states": {"position" if kind == "Dimmer" else "active": f"s-{key}-{i}"}}
            for i, (circuit, kind) in enumerate(circuits, start=1)}
    subs[f"{key}-m"] = {"name": "Master", "type": "Dimmer", "uuidAction": f"lc-{key}/masterValue",
                        "states": {"position": f"s-{key}-mv"}}
    return {"name": name, "type": "LightControllerV2", "uuidAction": f"lc-{key}", "room": room, "cat": "c-licht",
            "states": {"activeMoods": f"s-{key}-am", "moodList": f"s-{key}-ml"}, "subControls": subs}


def structure() -> dict:
    controls: dict[str, dict] = {
        "lc-wz": _lc("wz", "Lichtsteuerung Wohnzimmer", "r-wz",
                     [("WZ Deckenlicht", "Dimmer"), ("Stehlampe", "Switch"), ("LED Fernseher", "Switch")]),
        "lc-kue": _lc("kue", "Lichtsteuerung Küche", "r-kue", [("Arbeitsplatte", "Dimmer"), ("Küche Decke", "Dimmer")]),
        "lc-ess": _lc("ess", "Lichtsteuerung Esszimmer", "r-ess", [("Pendelleuchte", "Dimmer")]),
        "lc-bad": _lc("bad", "Lichtsteuerung Bad", "r-bad", [("Spiegel", "Switch"), ("Bad Decke", "Dimmer")]),
        "lc-buero": _lc("buero", "Lichtsteuerung Büro", "r-buero", [("Schreibtischlampe", "Dimmer")]),
        "lc-flur": _lc("flur", "Lichtsteuerung Flur", "r-flur", [("Spots Flur", "Dimmer")]),
        "lc-schlaf": _lc("schlaf", "Lichtsteuerung Schlafzimmer", "r-schlaf",
                         [("Nachttisch links", "Switch"), ("Nachttisch rechts", "Switch"), ("Schlafzimmer Decke", "Dimmer")]),
        "lc-kind": _lc("kind", "Lichtsteuerung Kinderzimmer", "r-kind", [("Kinderzimmer Decke", "Dimmer")]),
        "terr": {"name": "Außenlicht Terrasse", "type": "Switch", "uuidAction": "sw-terr", "room": "r-terr",
                 "states": {"active": "s-terr"}},
        "garten": {"name": "Gartenstrahler", "type": "Switch", "uuidAction": "sw-garten", "room": "r-garten",
                   "states": {"active": "s-garten"}},
    }
    for key, name, room in [("wzs", "Jalousie Wohnzimmer Süd", "r-wz"), ("wzw", "Jalousie Wohnzimmer West", "r-wz"),
                            ("kue", "Raffstore Küche", "r-kue"), ("schlaf", "Rollladen Schlafzimmer", "r-schlaf"),
                            ("kind", "Rollladen Kinderzimmer", "r-kind"), ("buero", "Raffstore Büro", "r-buero")]:
        controls[f"jal-{key}"] = {"name": name, "type": "Jalousie", "uuidAction": f"jal-{key}", "room": room,
                                  "details": {"animation": 1 if name.startswith("Rollladen") else 0},
                                  "states": {"position": f"s-jal-{key}", "shadePosition": f"s-jals-{key}"}}
    for key, room in [("wz", "r-wz"), ("bad", "r-bad"), ("schlaf", "r-schlaf"), ("buero", "r-buero"), ("kind", "r-kind")]:
        controls[f"irc-{key}"] = {"name": f"Raumregler {ROOMS[room]}", "type": "IRoomControllerV2", "uuidAction": f"irc-{key}",
                                  "room": room, "states": {"tempActual": f"s-irc-{key}-a", "tempTarget": f"s-irc-{key}-t",
                                                            "operatingMode": f"s-irc-{key}-m"}}
    controls.update({
        "gar": {"name": "Garagentor", "type": "Gate", "uuidAction": "gate-gar", "room": "r-garage", "states": {"position": "s-gar"}},
        "hof": {"name": "Hoftor", "type": "Gate", "uuidAction": "gate-hof", "room": "r-aussen", "states": {"position": "s-hof"}},
        "dach": {"name": "Dachfenster Bad", "type": "Window", "uuidAction": "win-dach", "room": "r-bad", "states": {"position": "s-dach"}},
        "wm": {"name": "Fenster und Türen", "type": "WindowMonitor", "uuidAction": "wm", "states": {
            "numOpen": "s-wm-o", "numTilted": "s-wm-t", "numClosed": "s-wm-c"}},
        "alarm": {"name": "Alarmanlage", "type": "Alarm", "uuidAction": "alarm", "states": {"armed": "s-alarm"}},
        "tout": {"name": "Außentemperatur", "type": "InfoOnlyAnalog", "uuidAction": "info-tout", "room": "r-aussen",
                 "states": {"value": "s-tout"}, "details": {"format": "%.1f°"}},
        "met": {"name": "Hausverbrauch", "type": "Meter", "uuidAction": "met", "states": {"actual": "s-met-a", "total": "s-met-t"},
                "details": {"actualFormat": "%.2fkW", "totalFormat": "%.0fkWh"}},
        "pres": {"name": "Präsenz Bad", "type": "PresenceDetector", "uuidAction": "pres-bad", "room": "r-bad",
                 "states": {"active": "s-pres"}},
        "lueft": {"name": "Lüftung Stufe", "type": "Slider", "uuidAction": "sld-lueft", "room": "r-buero",
                  "states": {"value": "s-lueft"}, "details": {"min": 0, "max": 3, "step": 1, "format": "%.0f"}},
        "zone": {"name": "Wohnzimmer Audio", "type": "AudioZoneV2", "uuidAction": "zone-wz", "room": "r-wz",
                 "details": {"playerid": 3, "server": "ms-audio"}, "states": {"volume": "s-zone-vol"}},
    })
    return {
        "lastModified": "2026-12-01 10:00:00",
        "msInfo": {"serialNr": "504F00000099", "msName": "Eval-Haus"},
        "rooms": {uuid: {"name": name} for uuid, name in ROOMS.items()},
        "cats": {"c-licht": {"name": "Beleuchtung", "type": "lights"}},
        "mediaServer": {"ms-audio": {"type": 2, "host": "192.168.1.40:7091"}},
        "controls": controls,
    }


def values() -> tuple[dict, dict]:
    numbers = {
        "s-wz-1": 0, "s-wz-2": 0, "s-wz-3": 0, "s-wz-mv": 0, "s-kue-1": 0, "s-kue-2": 60, "s-kue-mv": 60,
        "s-ess-1": 40, "s-ess-mv": 40, "s-bad-1": 0, "s-bad-2": 0, "s-bad-mv": 0, "s-buero-1": 30, "s-buero-mv": 30,
        "s-flur-1": 0, "s-flur-mv": 0, "s-schlaf-1": 0, "s-schlaf-2": 0, "s-schlaf-3": 0, "s-schlaf-mv": 0,
        "s-kind-1": 0, "s-kind-mv": 0, "s-terr": 0, "s-garten": 0,
        "s-jal-wzs": 0, "s-jal-wzw": 0, "s-jal-kue": 1, "s-jal-schlaf": 1, "s-jal-kind": 0, "s-jal-buero": 0.4,
        "s-irc-wz-a": 21.4, "s-irc-wz-t": 21.5, "s-irc-bad-a": 22.8, "s-irc-bad-t": 23.0, "s-irc-schlaf-a": 18.6,
        "s-irc-schlaf-t": 18.0, "s-irc-buero-a": 20.9, "s-irc-buero-t": 21.0, "s-irc-kind-a": 20.2, "s-irc-kind-t": 20.5,
        "s-gar": 0, "s-hof": 1, "s-dach": 0.3, "s-wm-o": 1, "s-wm-t": 1, "s-wm-c": 14, "s-alarm": 0, "s-tout": 4.5,
        "s-met-a": 1.82, "s-met-t": 5123, "s-pres": 1, "s-lueft": 1, "s-zone-vol": 30,
    }
    for key in ("wz", "kue", "ess", "bad", "buero", "flur", "schlaf", "kind"):
        numbers.setdefault(f"s-{key}-mv", 0)
    texts = {}
    for key, names in MOODS.items():
        moods = [{"id": i + 1, "name": name} for i, name in enumerate(names)] + [{"id": 778, "name": "Aus"}]
        texts[f"s-{key}-ml"] = json.dumps(moods)
        texts[f"s-{key}-am"] = "[778]"
    # Kitchen and dining room are lit (mood "Hell"), the rest is off: the states agree with the dimmer levels.
    texts["s-kue-am"] = texts["s-ess-am"] = "[2]"
    texts["s-buero-am"] = "[]"  # Set by hand to 30 percent: no mood is active, the light is on all the same.
    return numbers, texts


def _report(miniserver, uuid: str, cmd: str) -> None:
    """The state a real block reports after an order, so a question or "wieder aus" finds the house as it is now."""
    values, texts = miniserver.values, miniserver.texts
    control = miniserver.structure.controls.get(uuid)
    word, _, value = cmd.partition("/")
    if uuid.startswith("lc-") and uuid.endswith("/masterValue"):
        key = uuid[3:].split("/")[0]
        if value or cmd.replace(".", "", 1).isdigit():
            texts[f"s-{key}-am"] = "[]" if float(value or cmd) else "[778]"
    elif control is None:
        return
    elif control.type == "LightControllerV2":
        key = uuid[3:]
        if word == "changeTo":
            texts[f"s-{key}-am"] = f"[{value}]"
            values[f"s-{key}-mv"] = 0 if value == "778" else values.get(f"s-{key}-mv") or 100
        elif cmd in {"plus", "on"}:
            texts[f"s-{key}-am"] = "[1]"
        elif cmd == "off":
            texts[f"s-{key}-am"], values[f"s-{key}-mv"] = "[778]", 0
    elif control.type in {"Switch", "Dimmer"} and (state := control.states.get("active") or control.states.get("position")):
        if cmd in {"on", "off"} or cmd.replace(".", "", 1).isdigit():
            values[state] = {"on": 1 if control.type == "Switch" else 100, "off": 0}.get(cmd, float(cmd) if cmd[0].isdigit() else 0)
    elif control.type == "Jalousie" and (state := control.states.get("position")):
        if cmd in {"FullUp", "FullDown"}:
            values[state] = 0 if cmd == "FullUp" else 1
        elif word == "manualPosition":
            values[state] = float(value) / 100


def build(structure_file: str | None = None):
    """A House on a temporary data directory, wired to a recording fake Miniserver and a counting fake Gemini."""
    tmp = tempfile.mkdtemp(prefix="jarvis-eval-")
    os.environ.update(JARVIS_SECRET_KEY="eval-only-secret-key-0123456789abcdef", JARVIS_DATA_DIR=f"{tmp}/data",
                      JARVIS_MODELS_DIR=f"{tmp}/models")
    from jarvis.config import Config
    from jarvis.house import House
    from jarvis.loxone.protocol import Reply
    from jarvis.loxone.structure import parse

    data = json.loads(Path(structure_file).read_text("utf-8")) if structure_file else structure()
    house = House(Config.from_env())
    house.piper.prerender = lambda text, lang: None
    parsed = parse(data)
    house.miniserver.structure = parsed
    house.catalog.sync(parsed)
    for entry in house.catalog.entries():
        if entry.group == "sensor":
            continue
        try:
            house.catalog.update(entry.short_id, allowed=True)
        except Exception:  # noqa: BLE001  secured blocks stay locked, as in a real house
            pass
    numbers, texts = values()
    if not structure_file:
        house.miniserver.values.update(numbers)
        house.miniserver.texts.update(texts)
    house.miniserver.status = "verbunden"
    entries = {e.name: e for e in house.catalog.entries()}
    area = house.areas.create("Wohnzimmer")
    zone = next((z for z in house.catalog.zones()), None)
    main = entries.get("Lichtsteuerung Wohnzimmer")
    area = house.areas.update(area.id, rooms=["Wohnzimmer"], main_light=main.short_id if main else None,
                              zone_uuid=zone["uuid"] if zone else None)
    sent: list[tuple[str, str]] = []

    async def command(uuid, cmd):
        sent.append((uuid, cmd))
        # A room controller reports its new target, so "noch ein Grad wärmer" builds on the last order.
        if uuid.startswith("irc-") and cmd.startswith("setComfortTemperature/"):
            house.miniserver.values[f"s-{uuid}-t"] = float(cmd.split("/", 1)[1])
        # A dimmed light controller reports its new level, so a second "noch heller" builds on the first.
        if uuid.startswith("lc-") and uuid.endswith("/masterValue") and cmd.replace(".", "", 1).isdigit():
            house.miniserver.values[f"s-{uuid[3:].split('/')[0]}-mv"] = float(cmd)
        # A light controller that is switched on reports full brightness, so "etwas dunkler" has a level to start from.
        if uuid.startswith("lc-") and "/" not in uuid and cmd in {"plus", "on"} and not house.miniserver.values.get(f"s-{uuid[3:]}-mv"):
            house.miniserver.values[f"s-{uuid[3:]}-mv"] = 100
        _report(house.miniserver, uuid, cmd)
        return Reply("ok", "1", 200)

    house.miniserver.command = command
    house.secrets.set("gemini.api_key", "eval")
    return house, area, sent
