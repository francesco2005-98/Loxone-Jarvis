"""Lists, notes, undo, repeat, history and the report on the house. All local, nothing is sent to a real Miniserver."""

import asyncio
import time

import pytest
from fastapi.testclient import TestClient

from jarvis import overview
from jarvis.brain.tools import Turn
from jarvis.voice.arbitration import AreaSession


@pytest.fixture
def home(dry_house):
    house, area, sent = dry_house
    session = AreaSession(area.id)

    def say(text, person=None):
        reply, _ = asyncio.run(house.coordinator.handle_text(session, area, text, "de", person))
        house.coordinator.note_playback(session, reply, True)
        return reply

    return house, area, sent, say


def add_control(house, key, control, **values):
    house.miniserver.structure.controls[control["uuidAction"]] = type(next(iter(house.miniserver.structure.controls.values())))(
        uuid=control["uuidAction"], name=control["name"], type=control["type"], room=control.get("room"), category=None, room_uuid=None, cat_type=None,
        states=control["states"], details=control.get("details", {}), parent=None)
    house.catalog.sync(house.miniserver.structure)
    entry = house.catalog.find(control["uuidAction"])
    house.catalog.update(entry.short_id, allowed=True)
    house.miniserver.values.update(values)
    return house.catalog.find(control["uuidAction"])


# ----------------------------------------------------------------------- lists
def test_shopping_list_by_voice(home):
    house, _, sent, say = home
    assert say("Setz Milch, Brot und Salz auf die Einkaufsliste") == "Auf die Einkaufsliste gesetzt: Milch, Brot und Salz."
    assert "schon" in say("Milch auf die Einkaufsliste")
    say("Schreib noch zwei Liter Orangensaft auf den Einkaufszettel")
    assert say("Was steht auf der Einkaufsliste?").endswith("Milch, Brot, Salz und Zwei Liter Orangensaft.")
    assert say("Steht Butter auf der Einkaufsliste?").startswith("Nein")
    say("Streich den Orangensaft von der Einkaufsliste")
    assert [i["text"] for i in house.lists.items("Einkaufsliste")] == ["Milch", "Brot", "Salz"]
    say("Kannst du bitte Klopapier auf die Einkaufsliste schreiben?")
    assert house.lists.items("Einkaufsliste")[-1]["text"] == "Klopapier"
    assert not sent


def test_a_list_is_only_emptied_after_a_yes(home):
    house, _, _, say = home
    say("Setz Milch auf die Einkaufsliste")
    assert say("Lösch die Einkaufsliste").endswith("darauf.")
    say("Nein")
    assert house.lists.items("Einkaufsliste")
    say("Lösch die Einkaufsliste")
    say("Ja")
    assert not house.lists.items("Einkaufsliste")


# ----------------------------------------------------------------------- notes
def test_notes_are_kept_read_and_forgotten(home):
    house, _, _, say = home
    assert say("Merk dir, dass die Mülltonne donnerstags geholt wird") == "Ich merke mir, dass die Mülltonne donnerstags geholt wird."
    say("Merk dir, wir essen sonntags um zwölf")
    assert "Mülltonne donnerstags" in say("Was hast du dir gemerkt?")
    assert say("Vergiss, dass die Mülltonne donnerstags geholt wird").startswith("Vergessen")
    assert house.settings.get("house.notes") == "Wir essen sonntags um zwölf"


def test_full_notes_never_push_out_old_ones(home):
    house, _, _, say = home
    old = "\n".join(f"Notiz {i} {'x' * 90}" for i in range(39))
    house.settings.update({"house.notes": old})
    assert "voll" in say("Merk dir, dass " + "wir im Sommer sehr gern draußen auf der Terrasse essen und dafür Kerzen brauchen " * 2)
    assert house.settings.get("house.notes") == old


# ------------------------------------------------------------------------ undo
def test_undo_restores_what_the_house_reported_before(home):
    house, _, sent, say = home
    assert house.miniserver.state("jal-schlaf", "position") == 1
    say("Fahr die Rollos im Schlafzimmer hoch")
    say("Mach das rückgängig")
    assert sent == [("jal-schlaf", "FullUp"), ("jal-schlaf", "manualPosition/100")]


def test_undo_only_covers_the_last_order_and_not_a_question(home):
    house, _, sent, say = home
    say("Mach das Licht in der Küche aus")
    say("Wie spät ist es?")
    sent.clear()
    say("Mach das bitte rückgängig")
    assert len(sent) == 1 and sent[0][0] == "lc-kue"


def test_undo_never_moves_a_gate(home):
    house, area, sent, say = home
    house.people.create("Test", "name", "")
    person = house.people.list()[0]["id"]
    say("Mach das Hoftor zu", person)
    say("Ja", person)
    sent.clear()
    say("Mach das rückgängig", person)
    assert not sent


def test_undo_takes_back_what_was_planned(home):
    house, area, _, say = home
    for text in ("Mach jeden Tag um neun das Licht im Flur an", "Mach das Licht im Flur in zehn Minuten aus", "Erinnere mich morgen um 8 an den Arzt"):
        say(text)
        assert house.agenda.list() or house.timers.list(area.id), text
        assert "gestrichen" in say("Rückgängig")
        assert not house.agenda.list() and not house.timers.list(area.id)


# ---------------------------------------------------------------------- repeat
def test_repeat_keeps_an_open_question_open(home):
    house, _, _, say = home
    say("Setz Milch auf die Einkaufsliste")
    question = say("Lösch die Einkaufsliste")
    assert say("Wie bitte?") == question
    assert say("Ja") == "Die Einkaufsliste ist leer."


# --------------------------------------------------------------------- history
def test_history_answers_when_and_how_long(home):
    house, _, _, say = home
    now = time.time()
    rows = [("gate-gar", now - 7200, "open", None), ("gate-gar", now - 3000, "closed", None), ("gate-hof", now - 900, "open", None)]
    house.db.executemany("INSERT INTO state_log(uuid, ts, value, number) VALUES(?,?,?,?)", rows)
    assert say("Wann wurde das Garagentor zuletzt geschlossen?") == "Das Garagentor wurde zuletzt vor 50 Minuten geschlossen."
    assert "seit 15 Minuten offen" in say("Seit wann ist das Hoftor offen?")
    assert "noch keine Aufzeichnung" in say("Wann wurde das Dachfenster zuletzt geöffnet?")


def test_history_records_changes_and_marks_what_it_did_not_see(home):
    house, _, _, _ = home
    values, note = house.miniserver.values, house.history.changed
    house.miniserver.last_sync = 1.0
    values["s-gar"] = 0
    note({"s-gar"})
    values["s-gar"] = 1
    note({"s-gar"})
    note({"s-gar"})
    house.miniserver.last_sync = 2.0  # The connection was gone in between.
    values["s-gar"] = 0
    note({"s-gar"})
    assert [(c.value, c.late) for c in house.history.changes("gate-gar")] == [("closed", True), ("open", False), ("closed", True)]


def test_readings_are_thinned_and_old_rows_removed(home):
    house, _, _, _ = home
    house.db.execute("INSERT INTO state_log(uuid, ts, value, number) VALUES('info-tout', ?, '', 3.0)", (time.time() - 20 * 86400,))
    for value in (1.0, 2.0, 3.0):
        house.miniserver.values["s-tout"] = value
        house.history.changed({"s-tout"})
    assert [c.number for c in house.history.changes("info-tout")] == [1.0]


# ---------------------------------------------------------------------- report
def test_what_is_open_is_named(home):
    house, _, _, say = home
    reply = say("Ist alles zu?")
    assert reply.startswith("Noch nicht ganz") and "das Hoftor" in reply and "das Dachfenster im Bad" in reply
    house.miniserver.values.update({"s-dach": 0, "s-hof": 0, "s-gar": 0, "s-wm-o": 0, "s-wm-t": 0})
    assert say("Ist alles zu?") == "Ja, alles ist zu."


def test_window_monitor_names_its_windows(home):
    house, _, _, say = home
    control = house.miniserver.structure.controls["wm"]
    control.details["windows"] = [{"name": "Küchenfenster", "room": "r-kue"}, {"name": "Terrassentür", "room": "r-wz"}, {"name": "Balkontür", "room": "r-schlaf"}]
    control.states["windowStates"] = "s-wm-s"
    house.miniserver.values.update({"s-wm-s": "4,2,1", "s-dach": 0})
    entry = house.catalog.find("wm")
    assert [(n, how) for n, _, how in overview.windows_of(house, entry)] == [("Küchenfenster", "offen"), ("Terrassentür", "gekippt")]
    assert "Küchenfenster" in say("Welche Fenster sind offen?")
    assert overview.open_things(house, ["Küche"], gates=False)[0] == ["Küchenfenster"]


def test_triggered_alarm_is_not_reported_as_merely_armed(home):
    house, _, _, say = home
    house.miniserver.structure.controls["alarm"].states["level"] = "s-alarm-level"
    house.miniserver.values.update({"s-alarm": 1, "s-alarm-level": 2})
    assert "ausgelöst" in say("Ist die Alarmanlage scharf?")


# -------------------------------------------------------------------- awnings
@pytest.mark.parametrize("text, command", [
    ("Fahr die Markise aus", "FullDown"), ("Markise ausfahren", "FullDown"), ("Mach die Markise auf", "FullDown"),
    ("Markise einfahren", "FullUp"), ("Fahr die Markise ein", "FullUp"), ("Mach die Markise zu", "FullUp"),
])
def test_awning_goes_out_and_in(home, text, command):
    house, _, sent, say = home
    add_control(house, "mark", {"name": "Markise", "type": "Jalousie", "uuidAction": "mark", "room": "Terrasse",
                                "states": {"position": "s-mark", "safetyActive": "s-mark-w"}, "details": {"animation": 6}}, **{"s-mark": 0.5})
    say(text)
    assert sent == [("mark", command)]


def test_awning_stays_out_of_all_blinds_and_respects_the_wind(home):
    house, _, sent, say = home
    add_control(house, "mark", {"name": "Markise", "type": "Jalousie", "uuidAction": "mark", "room": "Terrasse",
                                "states": {"position": "s-mark", "safetyActive": "s-mark-w"}, "details": {"animation": 6}}, **{"s-mark": 0, "s-mark-w": 1})
    say("Fahr alle Rollos im Haus runter")
    assert len(sent) == 6 and all(uuid != "mark" for uuid, _ in sent)
    sent.clear()
    assert "Windschutz" in say("Markise ausfahren") and not sent


# --------------------------------------------------------------- tools and API
def test_tools_for_gemini(home):
    house, area, sent, _ = home
    turn = Turn(area=area, lang="de", text="x")
    run = lambda name, **args: asyncio.run(house.brain.runner.run(name, args, turn))  # noqa: E731
    assert run("lists", action="add", items=["Mehl", "Eier"])["added"] == ["Mehl", "Eier"]
    assert run("lists", action="remove", items=["Mehl"])["removed"] == ["Mehl"]
    assert run("lists", action="show")["items"] == ["Eier"]
    house.db.execute("INSERT INTO state_log(uuid, ts, value, number) VALUES('gate-gar', ?, 'open', NULL)", (time.time() - 60,))
    gate = house.catalog.find("gate-gar").short_id
    assert run("history", device=gate, hours=2)["count"] == 1
    assert "error" in run("history", device="L999")
    assert run("remember", scope="household", note="Kater heißt Mio")["ok"]
    assert run("remember", scope="household", note="Kater Mio", forget=True)["forgotten"] == "Kater heißt Mio"


def test_lists_in_the_interface(home):
    from jarvis.main import create_app

    from .test_api import H, login

    house, *_ = home
    client = TestClient(create_app(house), client=("192.168.1.5", 50000), base_url="https://jarvis.local")
    assert client.get("/api/lists").status_code == 401
    login(client)
    assert client.post("/api/lists", json={"list": "Einkaufsliste", "text": "Milch"}, headers=H).json()["added"] == ["Milch"]
    item = client.get("/api/lists").json()["lists"][0]["items"][0]
    assert client.delete(f"/api/lists/{item['id']}", headers=H).status_code == 200
    assert client.delete(f"/api/lists/{item['id']}", headers=H).status_code == 404


# ------------------------------------------------- moments that must not be carried out at once
def test_on_for_a_while_switches_now_and_back_later(home):
    house, _, sent, say = home
    reply = say("Mach das Licht im Flur für zehn Minuten an")
    assert sent == [("lc-flur", "plus")] and "In 10 Minuten geht es wieder aus" in reply
    rule = house.agenda.list()[0]
    assert rule.once and rule.actions[0]["uuid"] == "lc-flur" and rule.actions[0]["action"] == "off"
    assert abs(rule.trigger["ts"] - time.time() - 600) < 5


def test_several_orders_for_one_moment_all_wait(home):
    house, _, sent, say = home
    say("Mach in fünf Minuten das Licht im Bad aus und fahr die Rollos im Schlafzimmer runter")
    assert not sent
    assert {a["uuid"] for a in house.agenda.list()[0].actions} == {"lc-bad", "jal-schlaf"}


@pytest.mark.parametrize("text", [
    "Spiel jeden Morgen um 7 Radio", "Schalte die Heizung im Bad werktags von 6 bis 8 Uhr auf 23 Grad",
    "Fahr am Montag um 8 die Rollos hoch und am Dienstag um 9", "Mach das Licht in der Küche um acht an und um neun wieder aus",
    "Mach das Garagentor in zehn Minuten zu", "Mach das Garagentor für zehn Minuten auf",
])
def test_a_moment_that_is_not_understood_never_switches_at_once(home, text):
    house, _, sent, say = home

    async def planning(turn, history):
        assert turn.later  # Gemini may only plan here, the tools refuse to switch at once.
        return "Vorgemerkt.", history

    house.brain.answer = planning
    reply = say(text)
    assert not sent and "finde ich nicht" not in reply


@pytest.mark.parametrize("text", ["Guten Morgen, mach das Licht im Flur an", "Mach heute mal das Licht im Flur an", "Mach das Licht im Flur an, wenn du kannst"])
def test_politeness_is_not_a_condition(home, text):
    *_, sent, say = home
    say(text)
    assert sent == [("lc-flur", "plus")]


def test_returning_alarm_clock(home):
    house, _, _, say = home
    say("Stell einen Wecker für werktags 6 Uhr 30")
    assert say("Welche Wecker sind gestellt?") == "Gestellt ist ein Wecker: Werktags um 6 Uhr 30."
    assert say("Lösch den Wecker") == "Der Wecker ist gelöscht." and not house.agenda.list()


@pytest.mark.parametrize("sentence, note", [
    ("Merk dir, dass Ben am 24. Dezember Geburtstag hat", "Dass Ben am 24. Dezember Geburtstag hat"),
    ("Merk dir, dass die 2. Mülltonne bei Frau Maier steht", "Dass die 2. Mülltonne bei Frau Maier steht"),
    ("Merk dir, dass Oma am 3.5. Geburtstag hat", "Dass Oma am 3.5. Geburtstag hat"),
    ("Merk dir, dass Lena 1,5 Liter Milch trinkt", "Dass Lena 1,5 Liter Milch trinkt"),
    ("Merk dir: Der Handwerker kommt um 18:30 Uhr, Tel. 0170 & klingelt bei Frau Maier", "Der Handwerker kommt um 18:30 Uhr Tel 0170 & klingelt bei Frau Maier"),
])
def test_a_note_keeps_capitals_dates_and_decimals(home, sentence, note):
    house, _, _, say = home
    say(sentence)
    assert house.settings.get("house.notes").splitlines()[-1] == note
