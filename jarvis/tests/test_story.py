"""Stories: told whole, away from the house and the butler's humour, and exactly as the people here want them."""

import asyncio

import pytest

from jarvis.brain import story
from jarvis.brain.tools import Turn
from jarvis.voice.arbitration import AreaSession
from jarvis.voice.sentence_output import MAX_PIECE, SentenceOutput

from .test_brain_flow import FakeClient, run, setup, text  # noqa: F401

ASKED = "Erzähl mir eine schöne gute-Nacht-Geschichte für Kinder."
TALE = " ".join(f"Der kleine Igel fand Blatt Nummer {word}." for word in "eins zwei drei vier fünf sechs sieben acht neun zehn elf zwölf".split())


@pytest.mark.parametrize("sentence", [
    ASKED, "Erzähl mir eine gute Nacht Geschichte", "Erzähle uns bitte eine Gutenachtgeschichte", "Lies den Kindern ein Märchen vor",
    "Erzähl eine Geschichte über einen Hund, der gerne spielt", "Kannst du uns eine kurze, lustige Geschichte erzählen?", "Gute-Nacht-Geschichte bitte",
    "Erzähl das Märchen von Rotkäppchen", "Zähl mir eine Geschichte.", "Erzähl mir eine Geschichte, kein Grusel", "Erzähl eine Gruselgeschichte", "Jarvis, erzähl eine Einschlafgeschichte",
])
def test_these_ask_for_a_story(sentence):
    assert story.wanted(sentence) == "new"


@pytest.mark.parametrize("sentence", [
    "Gute Nacht", "Erzähl mir etwas über die Geschichte der Stadt Linz", "Erzähl mir einen Witz", "Erzähl mir die Geschichte des Römischen Reichs",
    "Was ist in der deutschen Geschichte 1848 passiert?", "Mach das Licht aus und erzähl eine Geschichte", "Erzähl weiter", "Noch eine",
    "Wer schrieb die unendliche Geschichte?", "Mach das Licht im Bad an",
])
def test_these_do_not(sentence):
    assert story.wanted(sentence) == ""


def test_a_story_goes_on_only_after_a_story():
    assert story.wanted("Erzähl weiter", (ASKED,)) == "onward" == story.wanted("Und wie geht es weiter?", (ASKED, "Erzähl weiter"))
    assert story.wanted("Noch eine bitte", (ASKED,)) == "another"
    assert story.wanted("Erzähl weiter", (ASKED, "Wie hoch ist der Eiffelturm?")) == ""


@pytest.mark.parametrize("wish", ["Kein Grusel!", "Nein, kein Grusel bitte", "Ich habe gesagt, kein Grusel", "Das ist zu gruselig", "Nicht so gruselig bitte",
                                  "Nein, was Lustiges", "Lieber eine mit einem Hund", "Ohne Gespenster", "Das war zu traurig",
                                  "Nein, ich wollte keine Gruselgeschichte", "Ich möchte was Lustiges", "Das soll nicht gruselig sein"])
def test_a_wish_after_a_story_tells_it_anew(wish):
    assert story.wanted(wish, (ASKED,)) in ("changed", "another") and story.wanted(wish) == ""
    assert story.wanted(wish, (ASKED, "Wie hoch ist der Eiffelturm?")) == ""
    assert story.wanted(wish, (ASKED, "Kein Grusel")), "a second correction counts as well"


@pytest.mark.parametrize("sentence", ["Nein danke", "Danke, das reicht", "Keine Geschichte mehr", "Stopp", "Das ist schön, gute Nacht", "Ist das eine wahre Geschichte?", "Wie warm ist es draußen",
                                      "Das war schön", "Das war eine schöne Geschichte", "Ich will jetzt schlafen", "Nein, wie wird das Wetter", "Nein, lass mal",
                                      "Ich möchte Musik hören", "Ich möchte keine Gruselgeschichten mehr hören"])
def test_not_every_word_after_a_story_wants_another(sentence):
    assert story.wanted(sentence, (ASKED,)) == ""


def test_the_wish_decides_and_nothing_is_forbidden(setup):  # noqa: F811
    area = setup[1]
    tell = lambda said, kind="new", **more: story.instruction(Turn(area=area, lang="de", text=said), kind, **more)  # noqa: E731
    scary = tell("Erzähl uns eine Gruselgeschichte")
    assert "Verboten" not in scary and "Halte dich genau daran" in scary and "kommt gar nicht vor" in scary
    assert "fünfzehn bis zwanzig" in tell(ASKED) and "sechs bis acht" in tell("Erzähl eine kurze Geschichte") and "dreißig" in tell("Erzähl eine lange Geschichte")
    assert "Falls kein Thema" in tell(ASKED) and "Falls kein Thema" not in tell("Erzähl eine Geschichte über einen Hund")
    assert len({tell(ASKED) for _ in range(40)}) > 5, "not the same story every evening"
    assert story.notes(["WLAN steht im Keller", "Keine Gruselgeschichten", "Anna hat Angst vor Hunden"]) == ["Keine Gruselgeschichten", "Anna hat Angst vor Hunden"]


def test_a_wish_said_before_after_or_noted_reaches_the_narrator(setup):  # noqa: F811
    house, area, *_ = setup
    client = FakeClient([text("In Ordnung."), text("Um Mitternacht knarrte die Tür."), text(TALE), text(TALE)])
    house.brain._genai = lambda: client
    session = AreaSession(area.id)

    def say(sentence):
        return run(house.coordinator.handle_text(session, area, sentence, "de", None))[0]

    say("Heute bitte kein Grusel, ja")
    say("Erzähl eine Geschichte")
    assert "kein Grusel" in client.models.calls[1]["contents"][0].parts[0].text, "said a moment before"
    assert say("Ich habe gesagt, kein Grusel") == TALE
    asked = client.models.calls[2]
    said = asked["contents"][0].parts[0].text
    assert "Jetzt gesagt: „Ich habe gesagt, kein Grusel“" in said and "Mitternacht" not in said and "nicht, was gewünscht war" in asked["config"].system_instruction
    session = AreaSession(area.id)
    house.settings.update({"house.notes": "Keine Gruselgeschichten\nDer Tresorschlüssel liegt im Keller"})
    say("Erzähl eine Geschichte")
    system = client.models.calls[3]["config"].system_instruction
    assert "Keine Gruselgeschichten" in system and "Tresor" not in system


@pytest.mark.parametrize("heard, meant", [
    ("Erzähl mir bitte keine große Geschichte, sondern eine schöne Geschichte.", "Erzähl mir bitte keine Gruselgeschichte, sondern eine schöne Geschichte."),
    ("Ich möchte keine große Geschichte.", "Ich möchte keine Gruselgeschichte."), ("Kein Gruse.", "Kein Grusel."),
    ("Erzähl eine Geschichte ohne Kose.", "Erzähl eine Geschichte ohne Grusel."),
    ("Erzähl mir eine große Geschichte.", "Erzähl mir eine große Geschichte."), ("Das ist kein großes Haus.", "Das ist kein großes Haus."),
])
def test_grusel_is_heard_as_grusel(heard, meant):
    from jarvis.voice.stt import polish

    assert polish(heard).casefold() == meant.casefold()


def test_the_story_is_told_whole_and_without_the_house(setup):  # noqa: F811
    house, area, dimmer, _, sent = setup
    house.settings.update({"house.notes": "Der Tresorschlüssel liegt im Keller"})
    client = FakeClient([text("Um Mitternacht knarrte die Tür."), text(TALE), text("Und dann schlief er ein.")])
    house.brain._genai = lambda: client
    session = AreaSession(area.id)
    run(house.coordinator.handle_text(session, area, "Erzähl uns eine Gruselgeschichte", "de", None))
    reply, done = run(house.coordinator.handle_text(session, area, ASKED, "de", None))
    assert reply == TALE and not done and not sent, "all twelve sentences, not three"
    _, asked = client.models.calls
    system = asked["config"].system_instruction
    assert "Geschichtenerzähler" in system and "Butler" not in system and dimmer.name not in system and "Tresor" not in system
    assert not asked["config"].tools and len(asked["contents"]) == 1, "the scary one before does not colour it"
    reply, _ = run(house.coordinator.handle_text(session, area, "Erzähl weiter", "de", None))
    assert reply == "Und dann schlief er ein." and TALE in client.models.calls[2]["contents"][-2].parts[0].text
    assert "nahtlos" in client.models.calls[2]["config"].system_instruction


def test_a_long_answer_is_played_in_pieces():
    async def scenario():
        played, gate = [], asyncio.Event()

        async def play(piece):
            played.append(piece.count("."))
            await gate.wait()
            return True

        async with SentenceOutput(play, lambda: True, merge=True) as output:
            for index in range(20):
                output.put(f"Satz {'x' * (index + 1)}.")
                await asyncio.sleep(0)
            gate.set()
        return played

    played = asyncio.run(scenario())
    assert sum(played) == 20 and max(played) <= MAX_PIECE


def test_a_streamed_story_is_spoken_without_the_mark_and_past_three_sentences(setup):  # noqa: F811
    from google.genai import types

    house, area, *_ = setup
    client, heard = FakeClient([]), []
    house.brain._genai = lambda: client

    async def generate_content_stream(**request):
        async def stream():
            for start in range(0, len(TALE), 40):
                yield text(TALE[start:start + 40])
            yield types.GenerateContentResponse(candidates=[types.Candidate(finish_reason="STOP")])

        return stream()

    client.models.generate_content_stream = generate_content_stream

    async def play(sentence):
        heard.append(sentence)
        return True

    async def scenario():
        async with SentenceOutput(play, lambda: True) as output:
            reply, _ = await house.coordinator.handle_text(AreaSession(area.id), area, ASKED, "de", None)
            assert not output.remainder(reply), "nothing is said twice"
        return reply

    assert run(scenario()) == TALE == " ".join(heard)
