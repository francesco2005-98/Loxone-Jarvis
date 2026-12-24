"""What reaches the speaker when Gemini breaks off, refuses, invents or claims something. All answers are scripted."""

import asyncio
import json
import sqlite3
import time
from types import SimpleNamespace

import pytest
from google.genai import types

from jarvis.brain import gemini as gemini_module
from jarvis.brain.gemini import BrainUnavailable, claims_action
from jarvis.brain.quota import Quota, rate_limit
from jarvis.brain.tools import Pending, Turn
from jarvis.loxone.protocol import Reply
from jarvis.mcp_client import _READ_PREFIX, ConfigMcp, McpTool
from jarvis.voice.arbitration import AreaSession
from jarvis.voice.sentence_output import SentenceOutput, current_output

from .test_brain_flow import FakeClient, call, run, setup, text  # noqa: F401  setup is a fixture


def calls(*items, spoken=""):
    parts = [types.Part.from_text(text=spoken)] if spoken else []
    parts += [types.Part(function_call=types.FunctionCall(name=name, args=args)) for name, args in items]
    return types.GenerateContentResponse(candidates=[types.Candidate(content=types.Content(role="model", parts=parts), finish_reason="STOP")])


def ask(house, area, client, question, session=None, person="test-person"):
    house.brain._genai = lambda: client
    session = session or AreaSession(area.id)
    reply, done = run(house.coordinator.handle_text(session, area, question, "de", person))
    return reply, done, session


FREE = "Kannst du bitte dafür sorgen, dass es hier etwas gemütlicher wird"


# ------------------------------------------------------------------ gates and their question
def test_the_gate_question_is_asked_at_once_and_never_left_to_a_second_round(setup):  # noqa: F811
    house, area, dimmer, gate, sent = setup
    client = FakeClient([call("control", actions=[{"device": gate.short_id, "action": "open"}])])
    reply, _, session = ask(house, area, client, "Ich komme gleich mit dem Auto, bereite bitte alles vor")
    assert "Garagentor öffnen" in reply and reply.endswith("?") and gate.short_id not in reply
    assert len(client.models.calls) == 1, "no second round that could fail after the yes is armed"
    assert session.pending.actions[0][0].uuid == gate.uuid and sent == []


def test_two_calls_with_a_gate_each_are_one_question(setup):  # noqa: F811
    house, area, dimmer, gate, sent = setup
    alarm = next(e for e in house.catalog.entries() if e.name == "Alarmanlage")
    house.catalog.get = (lambda get: lambda key: SimpleNamespace(**{**vars(get(key)), "allowed": True}) if key == alarm.short_id else get(key))(
        house.catalog.get)
    turn = Turn(area=area, lang="de", text="", person_id="p")
    runner = house.brain.runner
    run(runner.run("control", {"actions": [{"device": gate.short_id, "action": "close"}]}, turn))
    run(runner.run("control", {"actions": [{"device": alarm.short_id, "action": "arm"}, {"device": gate.short_id, "action": "close"}]}, turn))
    assert [entry.name for entry, *_ in turn.pending.actions] == ["Garagentor", "Alarmanlage"]
    assert "Garagentor schließen und Alarmanlage scharf schalten" in turn.pending.question
    assert sent == []


# ------------------------------------------------------------------ claims and inventions
@pytest.mark.parametrize("said,asked,claim", [
    ("Ich schalte das Licht aus.", "", True), ("Sehr wohl, Sir.", "Mach es dunkel", True), ("Sehr wohl, Sir.", "Danke, das war alles", False), ("Sehr wohl. Ich dimme auf 30 Prozent.", "", True),
    ("Gern, ich starte die Musik.", "", True), ("Ich habe das Licht ausgeschaltet.", "Mach es dunkel", True),
    ("Ich habe das Licht ausgeschaltet.", "Hast du das Licht ausgeschaltet?", False),
    ("Ich stelle mir das gemütlich vor.", "", False), ("Das Licht ist an.", "", False), ("Der Mond ist weit weg.", "", False),
    ("Sehr wohl eine berechtigte Frage.", "", False), ("Welches Licht meinen Sie?", "", False),
])
def test_what_counts_as_claiming_an_action(said, asked, claim):
    assert claims_action(said, asked) is claim


def test_a_claimed_action_without_a_tool_is_corrected(setup):  # noqa: F811
    house, area, dimmer, gate, sent = setup
    client = FakeClient([text("Sehr wohl, ich dimme das Licht."), call("control", actions=[{"device": dimmer.short_id, "action": "dim", "value": "30"}])])
    ask(house, area, client, FREE)
    assert sent == [(dimmer.uuid, "30")]
    assert "kein Werkzeug" in client.models.calls[1]["contents"][-1].parts[0].text


def test_a_claim_that_stays_a_claim_is_not_spoken(setup):  # noqa: F811
    house, area, dimmer, gate, sent = setup
    reply, done, _ = ask(house, area, FakeClient([text("Ich dimme das Licht."), text("Ich dimme das Licht.")]), FREE)
    assert "nicht ausgeführt" in reply and not done and not sent


def test_an_empty_order_is_not_confirmed(setup):  # noqa: F811
    house, area, dimmer, gate, sent = setup
    client = FakeClient([call("control", actions=[], reply="Ich schalte alles aus."), text("Dafür fehlt mir das Gerät.")])
    reply, done, _ = ask(house, area, client, FREE)
    assert reply == "Dafür fehlt mir das Gerät." and not done


@pytest.mark.parametrize("shape", ["dict", "json", "bare", "name", "junk"])
def test_orders_are_understood_in_the_shapes_models_write_them(setup, shape):  # noqa: F811
    house, area, dimmer, gate, sent = setup
    one = {"device": dimmer.short_id, "action": "on"}
    args = {"dict": {"actions": one}, "json": {"actions": json.dumps([one])}, "bare": one,
            "name": {"actions": [{"device": "deckenlicht", "action": "on"}]}, "junk": {"actions": ["Licht an", None, one]}}[shape]
    result = run(house.brain.runner.run("control", args, Turn(area=area, lang="de", text="")))
    assert result["results"][0]["ok"] and len(sent) == 1


def test_an_invented_device_is_not_named_to_the_speaker(setup):  # noqa: F811
    house, area, dimmer, gate, sent = setup
    client = FakeClient([
        calls(("control", {"actions": [{"device": "L99", "action": "on"}, {"device": dimmer.short_id, "action": "on"}]})),
        text("Das Deckenlicht geht an, mehr ist hier nicht freigegeben."),
    ])
    reply, _, _ = ask(house, area, client, FREE)
    assert "L99" not in reply and "reagiert nicht" not in reply and len(sent) == 1


def test_a_corrected_order_is_no_failure(setup):  # noqa: F811
    house, area, dimmer, gate, sent = setup
    client = FakeClient([call("control", actions=[{"device": dimmer.short_id, "action": "dim"}]),
                         call("control", actions=[{"device": dimmer.short_id, "action": "dim", "value": "30"}])])
    reply, _, _ = ask(house, area, client, FREE)
    assert "reagiert nicht" not in reply and "fehlt" not in reply and sent == [(dimmer.uuid, "30")]


def test_a_failed_switch_is_never_reported_as_success(setup):  # noqa: F811
    house, area, dimmer, gate, sent = setup

    async def refuse(uuid, cmd):
        return Reply("x", "", 500)

    house.miniserver.command = refuse
    client = FakeClient([call("control", actions=[{"device": dimmer.short_id, "action": "on"}], reply="Ich schalte das Licht ein."),
                         text("Ich schalte das Licht ein.")])
    reply, done, _ = ask(house, area, client, FREE)
    assert reply == "Deckenlicht reagiert nicht." and not done


def test_a_known_reason_is_said():
    turn = Turn(area=None, lang="de", text="", failed_devices=["Rollo", "Tor", "Lampe", "Tor"], reasons={"Tor": "Das Öffnen ist gesperrt."},
                done=["x"], said=["Licht an"])
    assert turn.completed_reply() == "Erledigt: Licht an. Rollo und Lampe reagieren nicht. Tor: Das Öffnen ist gesperrt."


def test_the_action_note_of_the_history_is_never_spoken(setup):  # noqa: F811
    house, area, dimmer, gate, sent = setup
    reply, _, session = ask(house, area, FakeClient([text("Draußen ist es kühl.\n[Ausgeführte Aktionen] Deckenlicht: on")]), "Wie fühlt es sich draußen an")
    assert reply == "Draußen ist es kühl."


def test_the_conversation_starts_with_the_speaker(setup):  # noqa: F811
    house, area, dimmer, gate, sent = setup
    session = AreaSession(area.id)
    turn_of = lambda role, said: types.Content(role=role, parts=[types.Part.from_text(text=said)])  # noqa: E731
    session.history = [turn_of("user", "a"), turn_of("model", "b")] * 3 + [turn_of("user", "c")]
    client = FakeClient([text("Gut.")])
    house.brain._genai = lambda: client
    run(house.brain.answer(Turn(area=area, lang="de", text="Und jetzt?"), session.history))
    roles = [content.role for content in client.models.calls[0]["contents"]]
    assert roles[0] == "user" and len(roles) <= gemini_module.HISTORY_ITEMS + 1


# ------------------------------------------------------------------ streaming
class Stream:
    """A client whose answers are streamed: each script entry is a list of chunks and pauses."""

    def __init__(self, *scripts):
        self.scripts = list(scripts)
        self.contents = []
        self.aio = self.models = self

    async def generate_content_stream(self, model, contents, config):
        self.contents.append(list(contents))
        script = self.scripts.pop(0)

        async def stream():
            for step in script:
                if isinstance(step, (int, float)):
                    await asyncio.sleep(step)
                elif isinstance(step, BaseException):
                    raise step
                else:
                    yield step
        return stream()

    async def generate_content(self, model, contents, config):
        self.contents.append(list(contents))
        return self.scripts.pop(0)


END = types.GenerateContentResponse(candidates=[types.Candidate(finish_reason="STOP")])


def streamed(house, area, client, question, **turn):
    house.brain._genai = lambda: client
    heard = []

    async def scenario():
        async def play(sentence):
            heard.append(sentence)
            return True

        async with SentenceOutput(play, lambda: True) as output:
            said = Turn(area=area, lang="de", text=question, **turn)
            reply, _ = await house.brain.answer(said, [])
            if (rest := output.remainder(reply)):
                output.put(rest, force=True)
        return reply

    assert current_output.get() is None
    return asyncio.run(scenario()), heard


def test_a_long_explanation_is_not_cut_off_by_the_wait_for_its_first_word(setup, monkeypatch):  # noqa: F811
    house, area, *_ = setup
    monkeypatch.setattr(gemini_module, "ATTEMPT_TIMEOUT", 0.3)
    monkeypatch.setattr(gemini_module, "STREAM_IDLE", 0.3)
    parts = [step for index in range(6) for step in (text(f"{'[Antwort] ' if not index else ''}Satz {index} ist da. "), 0.12)]
    reply, heard = streamed(house, area, Stream([*parts, END]), "Erklär mir das ausführlich", detailed=True)
    assert "Satz 5 ist da." in reply and " ".join(heard).count("Satz") == 6


def test_an_answer_that_falls_silent_is_given_up(setup, monkeypatch):  # noqa: F811
    house, area, *_ = setup
    monkeypatch.setattr(gemini_module, "ATTEMPT_TIMEOUT", 0.2)
    monkeypatch.setattr(gemini_module, "STREAM_IDLE", 0.2)
    started = time.monotonic()
    with pytest.raises(BrainUnavailable, match="Timeout"):
        streamed(house, area, Stream([text("[Antwort] Der Anfang ist da. "), 30, END]), "Wie weit ist der Mond")
    assert time.monotonic() - started < 3 and house.brain.last_error


def test_a_streamed_refusal_is_final_and_said_as_such(setup):  # noqa: F811
    house, area, *_ = setup
    blocked = types.GenerateContentResponse(prompt_feedback=types.GenerateContentResponsePromptFeedback(block_reason="SAFETY"))
    client = Stream([blocked], [blocked], [blocked])
    with pytest.raises(BrainUnavailable, match="SAFETY"):
        streamed(house, area, client, "Eine unpassende Frage")
    assert len(client.contents) == 1, "asking again only costs budget"


def test_a_search_after_the_first_sentence_is_still_spoken(setup):  # noqa: F811
    house, area, *_ = setup

    async def search(query, turn):
        return "Es regnet morgen."

    house.brain.runner.search = search
    client = Stream([text("[Antwort] Ich sehe kurz nach. "), calls(("web_search", {"query": "Wetter"}))])
    reply, heard = streamed(house, area, client, "Und wie wird das Wetter morgen")
    assert " ".join(heard) == "Ich sehe kurz nach. Es regnet morgen." and "unterbrochen" not in reply


def test_a_switch_after_the_first_sentence_is_still_refused(setup):  # noqa: F811
    house, area, dimmer, gate, sent = setup
    client = Stream([text("[Antwort] Das Wetter ist schön. "), calls(("control", {"actions": [{"device": dimmer.short_id, "action": "on"}]}))])
    streamed(house, area, client, "Wie ist das Wetter")
    assert sent == []


def test_a_streamed_claim_is_held_back(setup):  # noqa: F811
    house, area, dimmer, gate, sent = setup
    client = Stream([text("[Antwort] Ich schalte "), text("das Licht ein. "), END],
                    call("control", actions=[{"device": dimmer.short_id, "action": "on"}]))
    reply, heard = streamed(house, area, client, FREE)
    assert len(sent) == 1 and len(heard) == 1 and len(client.contents) == 2


# ------------------------------------------------------------------ budget and models
def test_a_token_limit_is_not_called_requests():
    detail = {"error": {"details": [{"violations": [{"quotaId": "GenerateContentInputTokensPerModelPerMinute-FreeTier", "quotaValue": "250000"}]}]}}
    assert rate_limit(detail)[2] == "Limit 250000 Token pro Minute"


def test_a_new_key_starts_with_its_own_budget(house):
    house.secrets.set("gemini.api_key", "alt")
    house.brain._genai()
    house.brain.quota.rate_limited(house.brain.model, {}, "per day")
    house.secrets.set("gemini.api_key", "neu")
    house.brain._genai()
    assert house.brain.quota.blocked(house.brain.model) is None
    assert Quota().requests_today() == {}


def test_a_failed_model_list_is_not_remembered(house):
    class Broken:
        aio = models = None

        async def list(self):
            raise OSError("no network")

    client = Broken()
    client.aio = client.models = client
    house.brain._genai = lambda: client
    assert asyncio.run(house.brain.models()) == [house.brain.model]
    assert house.brain._models == [] and house.brain.fallback_model()
    assert house.brain.models_error == "keine Verbindung", "the settings page says why the list is short"


def test_the_library_is_asked_for_the_interface_that_knows_the_latest_names(house):
    house.secrets.set("gemini.api_key", "x" * 39)
    assert house.brain._genai()._api_client._http_options.api_version == "v1beta"


def test_newest_models_come_first():
    names = ["gemini-3.1-pro-preview", "gemini-3.8-flash", "gemini-flash-latest", "gemini-4-argon", "gemini-3.5-flash-lite"]
    assert sorted(names, key=gemini_module._newest_first) == [
        "gemini-flash-latest", "gemini-4-argon", "gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-3.1-pro-preview"]


# ------------------------------------------------------------------ other tools
def test_timer_and_music_arguments(setup):  # noqa: F811
    house, area, dimmer, gate, sent = setup
    turn = Turn(area=area, lang="de", text="")
    runner = house.brain.runner
    assert run(runner.run("timer", {"action": "set", "seconds": "300.0"}, turn))["ok"]
    assert "Vergangenheit" in run(runner.run("timer", {"action": "set", "seconds": -5}, turn))["error"]
    assert "vorbei" in run(runner.run("timer", {"action": "set", "at": "2020-01-01T08:00"}, turn))["error"]
    turn.done.clear()
    assert run(runner.run("timer", {"action": "cancel"}, turn))["cancelled"] == 1 and turn.done

    zones = {"a": SimpleNamespace(uuid="z1"), "b": SimpleNamespace(uuid="z2")}
    runner._target_areas = lambda names, turn: [SimpleNamespace(name="a"), SimpleNamespace(name="b")]
    house.zone_of = lambda area: zones[area.name]

    async def command(uuid, cmd):
        sent.append((uuid, cmd))
        if uuid == "z1":
            raise RuntimeError("Empfang unbestätigt.")
        return Reply("ok", "1", 200)

    house.miniserver.command = command
    result = run(runner.run("music", {"action": "volume", "value": "50%"}, turn))
    assert sent == [("z1", "volume/50"), ("z2", "volume/50")]
    assert [bool(item.get("ok")) for item in result["results"]] == [False, True]


# ------------------------------------------------------------------ Loxone Config
@pytest.mark.parametrize("name,reads", [("get_page", True), ("listBlocks", True), ("Search-Items", True), ("status", True),
                                        ("checkout_project", False), ("readdress", False), ("showcase", False), ("set_value", False)])
def test_only_reading_names_count_as_reading(name, reads):
    assert bool(_READ_PREFIX.match(name)) is reads


def config_house(house, results):
    done = []

    class Mcp(ConfigMcp):
        configured = True

        async def tools(self, refresh=False):
            return [McpTool("get_page", "get_page", "", {"type": "object", "properties": {}}, True),
                    McpTool("add_block", "add_block", "", {"type": "object", "properties": {}}, False)]

        async def call(self, name, arguments):
            done.append((name, arguments))
            return results.pop(0) if results else {"content": "ok"}

    house.mcp = Mcp(house.settings)
    return done


def test_a_config_change_asks_again_for_something_else_and_says_what_is_half_done(setup):  # noqa: F811
    house, area, *_ = setup
    done = config_house(house, [])
    client = FakeClient([
        call("add_block", kind="Und"), call("ask_confirmation", summary="Ich füge einen Und-Baustein ein."),
        call("ask_confirmation", summary="Ich füge einen Und-Baustein ein."), call("add_block", kind="Und"),
        call("ask_confirmation", summary="Ich lösche außerdem die Seite Garten."),
        lambda contents: (_ for _ in ()).throw(BrainUnavailable("weg")),
    ])
    house.brain._genai = lambda: client
    turn = Turn(area=area, lang="de", text="Baue etwas", person_id="p")
    run(house.config_agent.run("Baue etwas", turn))
    assert done == [] and turn.pending.question == "Ich füge einen Und-Baustein ein. Soll ich das so umsetzen?"
    second = Turn(area=area, lang="de", text="ja", person_id="p")
    said = run(house.config_agent.resume(turn.pending, second))
    assert done == [("add_block", {"kind": "Und"})]
    assert said == second.pending.question and "lösche außerdem" in said
    third = Turn(area=area, lang="de", text="ja", person_id="p")
    house.brain.generate = lambda *a, **k: _fail()
    assert "nur teilweise" in run(house.config_agent.resume(second.pending, third))


async def _fail():
    raise BrainUnavailable("weg")


def test_a_silent_config_is_said(setup):  # noqa: F811
    house, area, *_ = setup
    config_house(house, [])

    async def gone(refresh=False):
        raise ConnectionError("refused")

    house.mcp.tools = gone
    turn = Turn(area=area, lang="de", text="Baue etwas")
    assert "antwortet nicht" in run(house.config_agent.run("Baue etwas", turn))["error"]
    pending = Pending("config", "x", state={"task": "t", "contents": [], "confirmed": False})
    assert "nichts geändert" in run(house.config_agent.resume(pending, turn))


# ------------------------------------------------------------------ bookkeeping
def test_a_full_disk_does_not_cost_the_answer(setup, caplog):  # noqa: F811
    house, area, dimmer, gate, sent = setup

    def full(**counts):
        raise sqlite3.OperationalError("database or disk is full")

    house.usage.record = full
    reply, _, _ = ask(house, area, FakeClient([text("Etwa 384.000 Kilometer.")]), "Wie weit ist der Mond von der Erde weg")
    assert "384" in reply
    _, heard = streamed(house, area, Stream([text("Der Anfang ist da. "), text("Und hier kommt der Rest."), END]),
                        "Erklär mir das ausführlich", detailed=True)
    assert "Rest" in " ".join(heard)
    client = FakeClient([call("control", actions=[{"device": dimmer.short_id, "action": "dim", "value": "30"}])])
    _, done, _ = ask(house, area, client, FREE)
    assert done and sent == [(dimmer.uuid, "30")]
    assert "disk is full" in caplog.text, "the reason stays visible in the container log"
