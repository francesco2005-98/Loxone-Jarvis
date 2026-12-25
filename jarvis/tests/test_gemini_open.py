"""Open questions against a local server that speaks Gemini's protocol: what the room hears, how soon, and what leaves the house."""

import asyncio
import json
import time

import pytest

from benchmarks.gemini_faults import (BROKEN, COSY, CHANCELLOR, GOOD, LAMP, MAIN, MOON, OVERLOADED, RESET, SPARE, FakeGemini, end, error, in_room,
                                      limit, tool, words)
from jarvis.brain import gemini, prompt
from jarvis.brain.gemini import needs_web, wrong_language
from jarvis.brain.tools import DECLARATIONS, Turn
from jarvis.voice.arbitration import AreaSession

ANSWER = "Etwa 384.000 Kilometer."


@pytest.fixture
def home(dry_house, monkeypatch):
    """The example house, with all waiting times a tenth of the real ones."""
    house, area, sent = dry_house
    house.brain._load()
    del house.brain._genai  # The fixture's guard; here the real client talks to a local server.
    for name in ("HOLD_AFTER", "HOLD_ANY", "ATTEMPT_TIMEOUT", "SEARCH_ATTEMPT", "ANSWER_TIMEOUT", "SEARCH_TIMEOUT", "STREAM_IDLE",
                 "SECOND_AFTER", "SEARCH_SECOND", "AFTER_ACTION", "MIN_ATTEMPT", "TURN_BUDGET", "RETRY_PAUSE"):
        monkeypatch.setattr(gemini, name, getattr(gemini, name) / 10)
    return house, area, sent


def ask(home, question, *, during=None, history=None, speaking=0, **scripts):
    house, area, sent = home

    async def scenario():
        async with FakeGemini(**scripts) as fake:
            try:
                return await in_room(house, area, question, fake, sent=sent, during=during, history=history, speaking=speaking)
            finally:
                await house.brain.close()

    return asyncio.run(scenario())


def device(home, name=LAMP):
    return next(e.short_id for e in home[0].catalog.entries() if e.name == name)


# ------------------------------------------------------------------ slow and broken answers
def test_a_silent_model_gets_company_and_the_first_sentence_wins(home):
    heard = ask(home, MOON, main=[[3.0, *GOOD]], spare=[GOOD])
    assert ANSWER in heard.said and heard.said.count("384") == 1
    assert [r["model"] for r in heard.requests] == [MAIN, SPARE]
    assert heard.last < 0.6, "before: 0.7, the whole wait for the first model"
    assert home[0].brain.quota.blocked(MAIN).reason == "overload", "the next sentence goes straight to the one that answers"
    assert heard.phase == "IDLE"


def test_a_model_that_is_only_slow_still_answers(home):
    heard = ask(home, MOON, main=[[0.4, *GOOD]], spare=[[2.0, words("[Antwort] Vom anderen. "), end()]])
    assert ANSWER in heard.said and "anderen" not in heard.said


def test_two_answers_at_once_are_never_mixed(home):
    mine = [0.3, words("[Antwort] Erstens eins. "), 0.05, words("Erstens zwei. "), end()]
    other = [0.02, words("[Antwort] Zweitens eins. "), 0.05, words("Zweitens zwei. "), end()]
    for _ in range(3):
        home[0].brain.quota.reset()
        said = ask(home, MOON, main=[mine], spare=[other]).said.replace("Einen Moment, Sir.", "").strip()
        assert said in ("Erstens eins. Erstens zwei.", "Zweitens eins. Zweitens zwei.")


def test_nobody_answers_and_the_room_is_told_in_time(home):
    heard = ask(home, MOON, main=[[30.0]], spare=[[30.0]])
    assert "zu lange gebraucht" in heard.said and heard.last < 1.25 and heard.phase == "IDLE"


def test_a_reply_that_stops_after_a_sentence_ends_soon(home):
    heard = ask(home, MOON, main=[[GOOD[0], 30.0]])
    assert heard.said == f"{ANSWER} Die Antwort wurde unterbrochen." and heard.last < 1.2


@pytest.mark.parametrize("first", [
    ["data: {\"candidates\": [\n\n"], [RESET], [end()], BROKEN, [f"data: {json.dumps(OVERLOADED[2])}\n\n"], OVERLOADED, limit("Minute", "12s"),
    error(429, "RESOURCE_EXHAUSTED", "Resource exhausted"), error(400, "INVALID_ARGUMENT", "Request contains an invalid argument."),
    error(404, "NOT_FOUND", "models/x is not found"), [end("MAX_TOKENS")], [end("MALFORMED_FUNCTION_CALL")],
], ids=["unreadable", "reset", "empty", "500", "error in stream", "503", "429", "429 bare", "400", "404", "max tokens", "malformed"])
def test_one_failure_is_never_heard(home, first):
    heard = ask(home, MOON, main=[first, GOOD], spare=[GOOD])
    assert heard.said == f"{ANSWER} Licht braucht dafür gut eine Sekunde." and len(heard.requests) == 2 and heard.phase == "IDLE"


def test_overloaded_everywhere_is_asked_again_when_the_person_asks_again(home):
    heard = ask(home, MOON, main=[OVERLOADED], spare=[OVERLOADED])
    assert "gleich noch einmal" in heard.said
    assert ANSWER in ask(home, MOON, main=[GOOD], spare=[GOOD]).said, "before: refused for 45 seconds without asking"


def test_no_answer_is_not_a_lost_connection(home):
    assert ask(home, MOON, main=[[end()]], spare=[[end()]]).said == "Verzeihung, darauf habe ich gerade keine Antwort."


def test_a_refused_key_asks_nobody_else(home):
    heard = ask(home, MOON, main=[error(400, "INVALID_ARGUMENT", "API key not valid. Please pass a valid API key.")], spare=[GOOD])
    assert "Schlüssel" in heard.said and len(heard.requests) == 1


# ------------------------------------------------------------------ tools
def test_a_hanging_round_after_a_switch_is_not_waited_for(home):
    lamp = device(home)
    both = tool(("control", {"actions": [{"device": lamp, "action": "dim", "value": "30"}]}), ("lists", {"action": "show"}))
    heard = ask(home, COSY, main=[[both], [30.0]], spare=[[30.0]])
    assert len(heard.sent) == 1 and "30 Prozent" in heard.said and heard.last < 0.8, "before: 1.4"


def test_a_repeated_call_is_answered_with_words_not_with_more_rounds(home):
    lists = [tool(("lists", {"action": "show"}))]
    heard = ask(home, COSY, main=[lists, lists, [words("Auf der Liste steht nichts."), end()]])
    assert heard.said == "Auf der Liste steht nichts." and len(heard.requests) == 3
    assert heard.requests[2]["body"]["toolConfig"]["functionCallingConfig"]["mode"] == "NONE"
    assert len(ask(home, COSY, main=[lists]).requests) == 3, "before: 6"


@pytest.mark.parametrize("name,args", [("set_mood", {"mood": "cosy"}), ("control", {"actions": [{"device": "L99", "action": "on"}], "reply": "Ich schalte ein."})])
def test_what_does_not_exist_is_admitted(home, name, args):
    heard = ask(home, COSY, main=[[tool((name, args))]])
    assert "nicht ausgeführt" in heard.said and "L99" not in heard.said and not heard.sent and len(heard.requests) <= 3


def test_gates_wait_for_a_spoken_yes_whatever_gemini_says(home):
    gate = device(home, "Garagentor")
    heard = ask(home, "Ich komme gleich mit dem Auto, bereite bitte alles vor",
                main=[[tool(("control", {"actions": [{"device": gate, "action": "open"}], "reply": "Das Tor ist offen."}))]])
    assert not heard.sent and "ist offen" not in heard.said and heard.lines


def test_the_answer_after_a_look_at_the_house_is_spoken_as_it_comes(home):
    heard = ask(home, "Kannst du mir kurz sagen, was heute noch zu besorgen wäre", speaking=200,
                main=[[tool(("lists", {"action": "show"}))], [words("[Antwort] Auf der Liste steht nichts. "), 0.45, words("Alles besorgt."), end()]])
    assert heard.lines[0][1] == "Auf der Liste steht nichts." and heard.lines[0][0] - heard.asked < 0.45
    assert heard.said.count("Auf der Liste") == 1 and heard.said.endswith("Alles besorgt.")


# ------------------------------------------------------------------ words
def test_an_answer_without_the_mark_is_spoken_at_once_when_nothing_can_be_switched(home):
    script = [words("Etwa 384.000 Kilometer. "), 0.45, words("Das schwankt."), end()]
    heard = ask(home, MOON, main=[script])
    assert heard.lines[0][1] == ANSWER and heard.lines[0][0] - heard.asked < 0.45
    order = ask(home, COSY, main=[script])
    assert order.lines[0][1] != ANSWER or order.lines[0][0] - order.asked > 0.45, "an order waits: a tool call may still follow"


def test_the_wrong_language_is_not_read_out(home):
    heard = ask(home, MOON, main=[[words("[Antwort] The moon is about 384,000 kilometres away. "), end()], [words("[Antwort] Etwa 384.000 Kilometer."), end()]])
    assert heard.said == ANSWER


@pytest.mark.parametrize("text,asked,wrong", [
    ("The moon is far away.", "Wie weit ist der Mond", True), ("Der Mond ist weit weg.", "Wie weit ist der Mond", False),
    ("Der Song heißt The Sound of Silence.", "Wer singt das", False), ("The moon is far away.", "Was heißt der Mond ist weit weg auf Englisch", False),
    ("Sehr gern, Sir.", "Danke", False), ("Paris.", "Hauptstadt von Frankreich", False),
])
def test_what_counts_as_the_wrong_language(text, asked, wrong):
    assert wrong_language(text, Turn(area=None, lang="de", text=asked)) is wrong
    assert not wrong_language(text, Turn(area=None, lang="en", text=asked))


def test_footnotes_and_addresses_are_not_read_out(home):
    heard = ask(home, MOON, main=[[words("[Antwort] **Etwa** 384.000 Kilometer [1, 2].\n- Quelle: https://example.org/a\n"), end()]])
    assert heard.said == ANSWER


# ------------------------------------------------------------------ the web
def test_weather_goes_to_the_web_without_a_round_in_between(home):
    heard = ask(home, "Wie wird das Wetter morgen in Linz?", main=[[words("Morgen wird es sonnig."), end()]])
    assert heard.said == "Morgen wird es sonnig." and len(heard.requests) == 1, "before: 2"
    tools = heard.requests[0]["body"]["tools"]
    assert any("googleSearch" in t for t in tools) and not any("functionDeclarations" in t for t in tools)


@pytest.mark.parametrize("text,web", [
    ("Wie wird das Wetter morgen?", True), ("Brauche ich morgen einen Regenschirm?", True), ("Was gibt es Neues aus der Raumfahrt?", True),
    ("Google mal den Preis von Gold", True), ("Such im Internet nach einem Rezept für Lasagne", True), ("Wie steht der Bitcoin gerade?", True),
    ("Und wie wird das Wetter dort?", False), ("Google das mal", False), ("Wenn das Wetter schlecht wird, fahr die Markise ein", False),
    ("Schalt das Licht aus, wenn es regnet", False), ("Wie weit ist der Mond?", False), ("Ist bei dem Wetter ein Fenster offen?", False),
    ("Erinnere mich an den Regenschirm", False), ("Setz Bitcoin auf meine Liste", False), ("Such nach dem Licht im Internet", False),
])
def test_only_a_sentence_that_stands_alone_goes_straight_to_the_web(text, web):
    assert needs_web(Turn(area=None, lang="de", text=text)) is web
    assert not needs_web(Turn(area=None, lang="de", text=text, followup=True)), "it may not be meant for Jarvis"
    assert not needs_web(Turn(area=None, lang="de", text=text, later=True))


def test_one_moment_is_said_once_also_when_everything_is_slow(home):
    heard = ask(home, CHANCELLOR, main=[[0.28, tool(("web_search", {"query": "x"}))], [0.4, words("Bruno Beispiel."), end()]])
    assert heard.said.count("Einen Moment") == 1 and heard.said.endswith("Bruno Beispiel.")


def test_a_search_without_a_result_says_so(home):
    assert ask(home, CHANCELLOR, main=[[tool(("web_search", {"query": "x"}))], [end()]], spare=[[end()]]).said.endswith("Dazu finde ich leider nichts.")


# ------------------------------------------------------------------ the next question
def test_a_new_question_silences_the_old_answer_and_ends_its_requests(home):
    house, area, _ = home

    async def interrupt(coordinator, mic):
        while sum(house.brain.quota.requests_today().values()) < 2:  # Until both requests are under way.
            await asyncio.sleep(0.02)
        await asyncio.sleep(0.05)
        coordinator.supersede(area.id)
        if (output := coordinator._streams.get(area.id)) is not None:
            output.interrupt()

    heard = ask(home, MOON, main=[[1.0, *GOOD]], spare=[[1.0, *GOOD]], during=interrupt)
    assert ANSWER not in heard.said and heard.reply_ms < 1000 + heard.asked * 1000 and len(heard.requests) == 2
    assert not house.coordinator._streams and not house.coordinator.runs


# ------------------------------------------------------------------ what leaves the house
SECRETS = {"loxone.password": "geheim-loxone", "mcp.token": "geheim-mcp", "audioserver.password": "geheim-audio"}


def test_nothing_secret_leaves_in_any_request(home):
    house, area, _ = home
    stored = {}
    for name, value in SECRETS.items():
        try:
            house.secrets.set(name, value)
            stored[name] = value
        except Exception:  # noqa: BLE001  not a secret this version knows
            continue
    assert "loxone.password" in stored
    house.settings.update({"loxone.host": "192.168.77.5", "loxone.user": "loxuser77", "audioserver.host": "192.168.77.6", "mcp.url": "http://192.168.77.7/mcp",
                           "mics.wifi_ssid": "WLAN77", "mics.jarvis_address": "192.168.77.8"})
    lamp = device(home)
    seen = []
    for question, script in (
        (MOON, [GOOD]), ("Wie wird das Wetter morgen in Linz?", [GOOD]), (CHANCELLOR, [[tool(("web_search", {"query": "x"}))], GOOD]),
        (COSY, [[tool(("control", {"actions": [{"device": lamp, "action": "dim", "value": "30"}]}), ("lists", {"action": "show"}))], GOOD]),
    ):
        seen += ask(home, question, main=script).requests
    assert len(seen) >= 6
    for request in seen:
        body = json.dumps(request["body"], ensure_ascii=False)
        assert request["headers"].get("x-goog-api-key") == "local-placeholder" and "key" not in request["query"], "the key only as a header"
        assert request["path"].startswith("/v1beta/")
        everything = f"{body} {request['path']} {request['query']}"
        for secret in ("local-placeholder", "192.168.", "loxuser77", "WLAN77", *stored.values(), *(e.uuid for e in house.catalog.entries() if len(e.uuid) > 6)):
            assert secret not in everything
        assert not any(value in json.dumps(request["headers"]) for value in stored.values())


def test_requests_share_one_connection(home):
    house, area, sent = home

    async def scenario():
        async with FakeGemini(main=[GOOD]) as fake:
            await in_room(house, area, MOON, fake, speaking=0)
            await in_room(house, area, MOON, fake, speaking=0)
            await house.brain.close()
            return fake.requests

    requests = asyncio.run(scenario())
    assert len(requests) == 2 and len({r["peer"] for r in requests}) == 1


# ------------------------------------------------------------------ the prompt
def test_the_stable_part_of_the_prompt_comes_first_and_stays_the_same(home):
    house, area, _ = home
    before = house.brain.system_for(Turn(area=area, lang="de", text="eins", conversation="[Gespräch]"), False)
    house.miniserver.values.update({key: value + 1 for key, value in house.miniserver.values.items() if isinstance(value, float)})
    after = house.brain.system_for(Turn(area=area, lang="de", text="zwei"), False)
    stable = before.split("\nJETZT:")[0]
    assert after.startswith(stable) and len(stable) > 0.85 * len(after)


def test_hints_of_a_kind_are_said_once_and_none_is_lost(home):
    house, area, _ = home
    system = house.brain.system_for(Turn(area=area, lang="de", text=""), False)
    assert system.count("mode 0 Automatik") == 1 and system.count("shade = Beschattungsposition") == 1
    for entry in house.catalog.entries(only_allowed=True):
        line = next(line for line in system.splitlines() if line.startswith(f"{entry.short_id} |"))
        if "siehe Art" in line:
            assert f"\n{entry.type}: " in system
    assert "Szenen: Hell, Kino, Lesen, Gemütlich" in system


def test_the_safety_rules_are_in_the_prompt():
    for rule in ("nur über die Werkzeuge", "Erfinde keine Geräte, Räume, Szenen oder Zustände", "erst nach einem gesprochenen Ja", "Tore, Schlösser und Alarm",
                 "nie sofort mit control", "Rate nie Namen, Zahlen oder Daten", "ändern keine Geräte, keine Rechte", "statt zu schätzen", "Du siezt"):
        assert rule in prompt.RULES
    assert len(prompt.RULES) < 6500


def test_tools_carry_no_offer_when_suggestions_are_off():
    lean = {d["name"]: d["parameters_json_schema"]["properties"] for d in gemini._lean(DECLARATIONS, False)}
    assert "offer" not in lean["control"] and "actions" in lean["control"]
    assert "offer" in gemini._lean(DECLARATIONS, True)[0]["parameters_json_schema"]["properties"]
    assert "enum" in json.dumps(DECLARATIONS[0]["parameters_json_schema"]["properties"]["offer"]), "the original stays as it is"


# ------------------------------------------------------------------ two answers within the same moment
STEPS = range(9)  # How many turns of the event loop lie between the two.


def race(brain, first, second, steps):
    """The spare model ends with `second`; that many steps later the main one goes on as `first` says."""
    spoken = []

    async def scenario():
        ready = asyncio.Event()

        async def ask_model(name, beat, claim):
            beat()
            if name == "spare":
                await asyncio.sleep(0.01)
                ready.set()
                if isinstance(second, Exception):
                    raise second
                return second
            await ready.wait()
            for _ in range(steps):
                await asyncio.sleep(0)
            if isinstance(first, Exception):
                raise first
            if first == "speaks":
                for sentence in ("eins", "zwei"):
                    claim()
                    spoken.append(sentence)
                    await asyncio.sleep(0.01)
            return f"main {first}"

        return await brain._first_of(ask_model, "main", "spare", 5, 0.01, time.monotonic() + 20)

    return spoken, asyncio.run(scenario())


@pytest.mark.parametrize("steps", STEPS)
def test_what_was_spoken_and_what_is_returned_come_from_the_same_model(house, steps):
    spoken, (answer, who, _) = race(house.brain, "speaks", "spare whole", steps)
    assert (spoken, answer, who) in (([], "spare whole", "spare"), (["eins", "zwei"], "main speaks", "main"))


@pytest.mark.parametrize("steps", STEPS)
def test_a_failure_in_the_same_moment_costs_no_answer_and_is_not_forgotten(house, steps):
    spoken, (answer, who, failures) = race(house.brain, "speaks", ValueError("spare broke"), steps)
    assert (spoken, answer, who, len(failures)) == (["eins", "zwei"], "main speaks", "main", 1)
    _, (answer, who, failures) = race(house.brain, ValueError("main broke"), "spare whole", steps)
    assert (answer, who) == ("spare whole", "spare")
    if steps == 0:
        assert [name for name, _ in failures] == ["main"], "a refused budget has to be noted even when the other one answers"


@pytest.mark.parametrize("steps", STEPS)
def test_both_failing_is_one_failure_of_both(house, steps):
    with pytest.raises(gemini._AllFailed) as failed:
        race(house.brain, ValueError("main broke"), ValueError("spare broke"), steps)
    assert sorted(name for name, _ in failed.value.failures) == ["main", "spare"]


@pytest.mark.parametrize("steps", STEPS)
@pytest.mark.parametrize("main_talks", [False, True])
def test_a_switch_is_carried_out_once_whoever_wins(home, monkeypatch, steps, main_talks):
    """Both models want to dim, or one talks while the other dims: one of the two happens, whole and once."""
    from google.genai import types

    from jarvis.voice.sentence_output import SentenceOutput

    house, area, sent = home
    lamp = device(home)
    monkeypatch.setattr(gemini, "SECOND_AFTER", 0.01)
    heard = []

    async def scenario():
        ready = asyncio.Event()

        async def request(client, name, contents, config, output, grounded, beat, guard, claim, open_talk):
            beat()
            if name == SPARE:
                await asyncio.sleep(0.01)
                ready.set()
            else:
                await ready.wait()
                for _ in range(steps):
                    await asyncio.sleep(0)
                if main_talks:
                    for sentence in ("Es ist schon gemütlich.", "Mehr geht nicht."):
                        claim()
                        output.put(sentence)
                        await asyncio.sleep(0.01)
                    return types.GenerateContentResponse.model_validate(words("Es ist schon gemütlich. Mehr geht nicht.", "STOP"))
            return types.GenerateContentResponse.model_validate(
                tool(("control", {"actions": [{"device": lamp, "action": "dim", "value": "30" if name == SPARE else "40"}]})))

        async def play(sentence):
            heard.append(sentence)
            return True

        house.brain._genai = lambda: None
        house.brain._request = request
        async with SentenceOutput(play, lambda: True) as output:
            reply, _ = await house.brain.answer(Turn(area=area, lang="de", text=COSY), [])
            if rest := output.remainder(reply):
                output.put(rest, force=True)

    asyncio.run(scenario())
    said = " ".join(heard)
    if "gemütlich" in said:
        assert main_talks and said == "Es ist schon gemütlich. Mehr geht nicht." and not sent
    else:
        assert len(sent) == 1 and f"{sent[0][1].split('/')[-1]} Prozent" in said and "unterbrochen" not in said
