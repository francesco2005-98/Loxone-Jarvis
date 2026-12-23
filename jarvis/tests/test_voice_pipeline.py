"""From the wake word to an answer or an audible explanation: what used to end in silence, or never."""

import asyncio
import time
from types import SimpleNamespace

import pytest

from jarvis.voice import coordinator as coordinator_module
from jarvis.voice import live as live_module
from jarvis.voice import mics as mics_module
from jarvis.voice.arbitration import Phase
from jarvis.voice.coordinator import EnrollJob, Run
from jarvis.voice.live import LiveSession
from jarvis.voice.sentence_output import SentenceOutput
from jarvis.voice.stt import Transcript
from jarvis.voice.vad import Endpointer
from .test_room_mics import board, record_events, tone
from .test_voice_robust import Client, _paired

SENTENCE = (tone(0.3, 30), tone(0.8, 9000), tone(1.0, 20))


@pytest.fixture
def room(house):
    """One Bereich with two boards; what was recognised, handled and said is under the test's control."""
    area = house.areas.create("Wohnen")
    space = SimpleNamespace(house=house, co=house.coordinator, area=area, handled=[], said=[], listens=[], words="Licht an",
                            first=board(house, area.id, "m1"), second=board(house, area.id, "m2"), reply="Erledigt.")
    space.events = record_events(house)
    space.session = house.coordinator.session(area.id)

    async def transcribe(audio, area_id=None):
        return audio, Transcript(space.words, "de", 0.0, 0.0)

    async def handle_text(session, area_, text, lang, person, origin="", followup=False, hold=None):
        space.handled.append((text, followup))
        return space.reply, []

    async def say(text, *args, **kwargs):
        space.said.append(text)
        return True

    async def listen(mic):
        space.listens.append(mic.id)
        return True

    space.co._transcribe, space.co.handle_text = transcribe, handle_text
    house.speech.say, house.mics.listen = say, listen
    return space


async def speak(room, mic, wake="jarvis", audio=SENTENCE):
    port = await room.co.on_start(mic, "conv", wake)
    if port is None:
        return None
    if mic.id in room.co.runs and room.co.runs[mic.id].state == "collecting":
        room.co._decide(room.area.id)
    for part in audio:
        room.co.on_audio(mic, part)
    await asyncio.sleep(0.05)
    return port


def test_an_order_that_repeats_his_last_answer_is_carried_out(room):
    """"Licht aus" right after "Ich schalte das Licht aus" counted as his own echo and vanished without a word."""
    room.second.connected = False
    room.words = "Licht aus"
    room.co._note_said(room.area.id, "Ich schalte das Licht aus, Sir.")
    asyncio.run(speak(room, room.first))
    assert room.handled == [("Licht aus", False)]


def test_a_late_answer_in_the_window_is_not_an_echo(room):
    room.words = "Das Licht aus"
    room.session.woke()
    room.session.open_followup("m1", 8)
    room.co._note_said(room.area.id, "Soll ich das Licht aus machen?")
    asyncio.run(speak(room, room.first, None, (tone(2.0, 30), tone(0.8, 9000), tone(1.0, 20))))
    assert [text for text, _ in room.handled] == ["Das Licht aus"]


def test_jarvis_at_another_board_takes_over_from_one_that_hears_nothing(room, monkeypatch):
    async def go():
        assert await room.co.on_start(room.first, "c", "jarvis") == 0
        room.co._decide(room.area.id)
        room.co.on_audio(room.first, tone(0.5, 30))
        assert await room.co.on_start(room.second, "c", "jarvis") is None, "the same word, heard late"
        room.co.runs["m1"].started -= 3
        assert await speak(room, room.second) == 0
        assert room.events.count("RUN_END") == 2 and room.handled == [("Licht an", False)]

    asyncio.run(go())


def test_jarvis_heard_next_door_marks_the_open_follow_up_as_his(room):
    """The board with the open window does not report wake words. Its sentence was taken for room talk."""
    async def go():
        room.session.woke()
        room.session.open_followup("m1", 8)
        assert await room.co.on_start(room.first, "c", None) == 0
        room.co.on_audio(room.first, tone(0.3, 30) + tone(0.3, 9000))
        assert await room.co.on_start(room.second, "c", "jarvis") is None
        room.co.on_audio(room.first, tone(0.5, 9000) + tone(1.0, 20))
        await asyncio.sleep(0.05)

    asyncio.run(go())
    assert room.handled == [("Licht an", False)]


def test_the_board_that_lost_the_comparison_can_be_used_right_away(room, monkeypatch):
    """The watchdog of the lost run ended the next run at the same board after half a second of audio."""
    monkeypatch.setattr(coordinator_module, "STALL_S", 0.2)

    async def go():
        await room.co.on_start(room.first, "c", "jarvis")
        await room.co.on_start(room.second, "c", "jarvis")
        room.co.on_audio(room.second, tone(0.3, 9000))
        room.co._decide(room.area.id)
        await room.co.on_stop(room.second, True)
        await room.co.on_start(room.first, "c", "jarvis")
        for _ in range(8):
            room.co.on_audio(room.first, tone(0.05, 30))
            await asyncio.sleep(0.05)
        assert room.co.runs["m1"].state == "listening"

    asyncio.run(go())


def test_an_offline_second_board_costs_no_arbitration(room):
    room.second.connected = False

    async def go():
        await room.co.on_start(room.first, "c", "jarvis")
        return room.co.runs["m1"].state

    assert asyncio.run(go()) == "listening"


def test_the_timer_of_an_old_wake_does_not_decide_the_new_one(room, monkeypatch):
    monkeypatch.setattr(coordinator_module, "ARBITRATION_WINDOW", 0.2)

    async def go():
        await room.co.on_start(room.first, "c", "jarvis")
        await room.co.on_stop(room.first, True)
        await asyncio.sleep(0.12)
        await room.co.on_start(room.second, "c", "jarvis")
        await asyncio.sleep(0.12)
        assert room.session.phase == Phase.COLLECTING, "only 0.12 of 0.2 s are over"
        await asyncio.sleep(0.12)
        assert room.session.phase == Phase.LISTENING

    asyncio.run(go())


def test_a_link_lost_in_mid_sentence_is_explained(room):
    async def go():
        await speak(room, room.first, audio=(tone(0.3, 30), tone(0.8, 9000)))
        await room.co.drop_mic(room.first)
        await asyncio.sleep(0.05)
        assert room.handled == [] and "Verbindung zum Mikrofon" in room.said[0]
        assert room.session.phase == Phase.IDLE and not room.co.runs
        # After the last word the sentence is complete enough.
        await speak(room, room.first, audio=(tone(0.3, 30), tone(0.8, 9000), tone(0.35, 20)))
        await room.co.drop_mic(room.first)
        await asyncio.sleep(0.05)
        assert room.handled == [("Licht an", False)]

    asyncio.run(go())


def test_a_board_without_sound_says_so_once(room, monkeypatch):
    monkeypatch.setattr(coordinator_module, "STALL_S", 0.1)

    async def go():
        for _ in range(2):
            await speak(room, room.first, audio=())
            await asyncio.sleep(0.25)

    asyncio.run(go())
    assert [line for line in room.said if "kein Ton" in line] == room.said and len(room.said) == 1
    assert room.session.phase == Phase.IDLE


def test_a_soft_order_below_the_voice_level_counts(room):
    """At 9 dB over the room's noise the level alone found no voice in half of the sentences; recognition did."""
    room.words = "Licht aus"
    asyncio.run(speak(room, room.first, audio=(tone(5.1, 30),)))
    assert room.handled == [("Licht aus", False)]
    for noise in ("", "Na dann gehen wir mal"):
        room.words = noise
        asyncio.run(speak(room, room.first, audio=(tone(5.1, 30),)))
    assert len(room.handled) == 1 and room.said == ["Erledigt."] and room.session.phase == Phase.IDLE


def test_a_faint_sentence_never_answers_an_open_question(room):
    """A gate waits for a spoken yes. What the recognition makes of a stream without a voice is not one."""
    for heard in ("Ja", "Ja, Licht aus"):
        room.session.woke()
        room.session.pending = object()
        room.words = heard
        asyncio.run(speak(room, room.first, audio=(tone(5.1, 30),)))
        assert room.handled == [] and room.session.pending is None


def test_a_false_wake_that_cut_an_answer_off_is_explained(room):
    waiting = asyncio.Event()

    async def slow(*args, **kwargs):
        waiting.set()
        await asyncio.sleep(0.3)
        return "Die Antwort.", []

    async def go():
        room.co.handle_text = slow
        task = asyncio.create_task(speak(room, room.first))
        await waiting.wait()
        await task
        room.words = ""
        await speak(room, room.first, audio=(tone(5.1, 30),))
        await asyncio.sleep(0.4)

    asyncio.run(go())
    assert room.said == ["Verzeihung, ich wurde unterbrochen. Bitte sagen Sie es noch einmal."]


def test_not_understood_is_said_after_jarvis_and_after_a_question_but_not_without_end(room):
    room.words = ""

    async def go():
        room.session.woke()
        room.session.awaiting_command = True
        room.session.open_followup("m1", 8)
        for _ in range(3):
            await speak(room, room.first, None)
            if room.session.phase == Phase.IDLE:
                break
        return list(room.said)

    said = asyncio.run(go())
    assert len(said) == 2 and "nicht verstanden" in said[0], "twice, then it was the television"
    room.said.clear()
    room.session.reset()
    room.session.pending = object()
    room.session.last_spoken, room.session.last_playback = "Soll ich das Garagentor öffnen?", "gehört"
    room.session.open_followup("m1", 8)
    asyncio.run(speak(room, room.first, None))
    assert len(room.said) == 1 and room.session.pending is not None, "the question stays open"


def test_silence_ends_an_open_question_but_not_the_dialogue(room):
    async def go():
        room.session.woke()
        room.session.history, room.session.pending = ["Licht an"], object()
        room.session.open_followup("m1", 8)
        await speak(room, room.first, None, (tone(8.2, 30),))

    asyncio.run(go())
    assert room.session.phase == Phase.IDLE and room.session.pending is None and room.session.history == ["Licht an"]


@pytest.mark.parametrize("stuck", ["speaker", "brain"])
def test_a_step_that_never_returns_does_not_hold_the_answer(room, monkeypatch, stuck):
    monkeypatch.setattr(coordinator_module, "SPEAKER_TIMEOUT", 0.05)
    monkeypatch.setattr(coordinator_module, "TURN_TIMEOUT", 0.05)

    async def forever(*args, **kwargs):
        await asyncio.sleep(60)

    if stuck == "speaker":
        room.co._identify = lambda pcm: time.sleep(0.3)
    else:
        room.co.handle_text = forever

    async def go():
        await speak(room, room.first)
        await asyncio.sleep(0.1)

    asyncio.run(go())
    assert room.said == (["Erledigt."] if stuck == "speaker" else ["Verzeihung, das hat zu lange gedauert. Ich habe abgebrochen."])
    assert room.session.phase == Phase.IDLE and not room.co.runs


def test_a_failure_line_does_not_reset_the_sentence_that_interrupted_it(room, monkeypatch):
    monkeypatch.setattr(coordinator_module, "STT_TIMEOUT", 0.05)
    hung = room.co._transcribe

    async def never(audio, area_id=None):
        await asyncio.sleep(60)

    async def say(text, *args, **kwargs):
        room.said.append(text)
        await room.co.on_start(room.first, "c", "jarvis")
        return True

    async def go():
        room.co._transcribe, room.house.speech.say = never, say
        await speak(room, room.first)
        await asyncio.sleep(0.1)
        room.co._transcribe = hung
        assert "Spracherkennung" in room.said[0] and room.session.phase in (Phase.COLLECTING, Phase.LISTENING)

    asyncio.run(go())


def test_an_error_in_the_audio_path_frees_the_board(house, monkeypatch, room):
    """Every further packet failed the same way: the board streamed for good and never heard "Jarvis" again."""
    handlers = {}

    class Connected(Client):
        async def device_info_and_list_entities(self):
            return SimpleNamespace(project_version="1", esphome_version="1"), [], []

        def subscribe_voice_assistant(self, **given):
            handlers.update(given)

    def broken(run):
        raise ValueError("kaputt")

    async def go():
        room.first.client = Connected()
        await house.mics._on_connect(room.first)
        await handlers["handle_start"]("c", 0, None, "jarvis")
        room.co._decide(room.area.id)
        room.co._speculate = broken
        await handlers["handle_audio"](tone(0.3, 9000))
        await asyncio.sleep(0.05)

    asyncio.run(go())
    assert room.events[-1] == "RUN_END" and not room.co.runs and room.session.phase == Phase.IDLE
    assert room.said == ["Verzeihung, das hat gerade nicht geklappt."]


def test_an_announcement_waits_for_the_sentence_being_spoken(room):
    async def go():
        await room.co.on_start(room.first, "c", "jarvis")
        room.co._decide(room.area.id)

        async def announce():
            await room.co.clear_to_speak([room.area])
            await room.house.speech.say("Der Timer ist um.")

        task = asyncio.create_task(announce())
        await asyncio.sleep(0.05)
        assert room.said == []
        for part in SENTENCE:
            room.co.on_audio(room.first, part)
        await asyncio.wait_for(task, 2)

    asyncio.run(go())
    assert room.said == ["Erledigt.", "Der Timer ist um."]


def test_a_wake_at_the_second_board_after_a_barge_in_is_compared_not_dropped(room):
    async def go():
        room.co.set_speaking(room.area.id, True, "Eine lange Antwort.")
        room.session.phase = Phase.SPEAKING
        assert await room.co.on_start(room.first, "c", "jarvis") == 0
        room.co.set_speaking(room.area.id, False)  # the interrupted announcement ends now
        assert await room.co.on_start(room.second, "c", "jarvis") == 0
        assert set(room.session.candidates) == {"m1", "m2"} and not room.co.runs["m2"].echo

    asyncio.run(go())


# ------------------------------------------------------------ voice profiles
def test_an_enrolment_that_broke_off_gives_the_board_back(room):
    """The next follow-up used to be recorded as a sample of someone's voice, and the board kept listening for more."""
    async def go():
        room.co.enroll["m1"] = EnrollJob("p1", "m1")
        assert await room.co.on_start(room.first, "c", None) == 0
        await room.co.drop_mic(room.first)
        assert not room.co.enroll
        room.co.enroll["m1"] = EnrollJob("p1", "m1", touched=time.monotonic() - 100)
        room.session.woke()
        room.session.open_followup("m1", 8)
        await room.co.on_start(room.first, "c", None)
        assert room.co.runs["m1"].kind == "followup" and not room.co.enroll

    asyncio.run(go())


def test_an_enrolment_that_fails_tells_the_page(room):
    def broken(audio):
        raise RuntimeError("Sprechermodell ungültig")

    room.house.speaker.embed = broken
    states = []
    room.house.events.publish = lambda message: states.append(message.get("state"))
    room.co.enroll["m1"] = EnrollJob("p1", "m1")
    run = Run(room.first, None, "enroll", Endpointer())
    asyncio.run(room.co._enroll_step(run, bytes(64000), "end"))
    assert states[-1] == "failed" and not room.co.enroll


# -------------------------------------------------------------------- links
def test_a_new_address_during_a_retry_opens_one_link(house, monkeypatch):
    """Two connections to one board: the board gives its microphone to one, and the server listened to the other."""
    import aioesphomeapi

    opened = []

    class Slow(Client):
        def __init__(self, host):
            super().__init__()
            self.host, self.live = host, True
            opened.append(self)

        async def disconnect(self, force=False):
            await asyncio.sleep(0.05)
            self.live = False

    mic, _ = _paired(house, monkeypatch, None)
    monkeypatch.setattr(aioesphomeapi, "APIClient", lambda host, *a, **k: Slow(host))

    async def go():
        await house.mics._connect(mic)
        await asyncio.gather(house.mics._start_over(mic, mic.client, TimeoutError()),
                             house.mics.hello(mic.name, "192.168.1.77", None))

    asyncio.run(go())
    assert [c.host for c in opened if c.live] == ["192.168.1.77"] and opened[-1] is mic.client


def test_a_board_that_refused_the_subscription_is_asked_again(house, monkeypatch):
    """After a dropout the board still held the dead link and refused the new one: connected, and deaf for good."""
    from aioesphomeapi.api_pb2 import SubscribeVoiceAssistantRequest

    monkeypatch.setattr(mics_module, "RESUBSCRIBE_S", (0.02, 0.04, 0.3))
    asked = []

    class Connected(Client):
        async def device_info_and_list_entities(self):
            return SimpleNamespace(project_version="1", esphome_version="1"), [], []

        def subscribe_voice_assistant(self, **handlers):
            pass

        def _get_connection(self):
            return SimpleNamespace(send_message=asked.append)

    mic = board(house, house.areas.create("Wohnen").id)
    mic.client = Connected()

    async def go():
        await house.mics._on_connect(mic)
        await asyncio.sleep(0.1)
        assert len(asked) == 2 and all(isinstance(m, SubscribeVoiceAssistantRequest) and m.subscribe and m.flags == 4 for m in asked)
        mic.client = None
        await asyncio.sleep(0.3)
        assert len(asked) == 2, "not on a link that is gone"

    asyncio.run(go())


def test_a_board_that_missed_the_end_of_its_run_is_told_again(room, monkeypatch):
    monkeypatch.setattr(coordinator_module, "STRAY_S", 0.1)

    async def go():
        await speak(room, room.first)
        assert room.events.count("RUN_END") == 1
        for _ in range(12):
            room.co.on_audio(room.first, tone(0.02, 30))
            await asyncio.sleep(0.02)
        assert 2 <= room.events.count("RUN_END") <= 3

    asyncio.run(go())


def test_the_end_of_a_replaced_link_does_not_touch_the_new_one(house, monkeypatch):
    mic, calls = _paired(house, monkeypatch, Client())

    async def go():
        await house.mics._connect(mic)
        late = calls["on_disconnect"]
        mic.client = object()  # dialled again meanwhile
        mic.connected = True
        await late(False)

    asyncio.run(go())
    assert mic.connected


def test_a_board_that_never_gets_ready_is_dialled_with_pauses(house, monkeypatch):
    mic, calls = _paired(house, monkeypatch, Client())
    waits = []
    real = asyncio.sleep

    async def sleep(seconds):
        waits.append(seconds)
        await real(0)

    async def go():
        await house.mics._connect(mic)
        monkeypatch.setattr(mics_module.asyncio, "sleep", sleep)
        for _ in range(6):
            await house.mics._start_over(mic, mic.client, RuntimeError("x"))

    asyncio.run(go())
    assert waits == [0.0, 5.0, 10.0, 20.0, 40.0, 60.0]


def test_a_board_with_a_broken_key_does_not_stop_the_others(house, monkeypatch):
    mic, _ = _paired(house, monkeypatch, Client())
    other = board(house, mic.area_id, "m2")
    dialled = []

    async def dial(target):
        if target is mic:
            raise ValueError("Schlüssel nicht lesbar")
        dialled.append(target.id)

    house.mics.load, house.mics._dial = lambda: None, dial
    asyncio.run(house.mics.start())
    assert dialled == [other.id]


# ----------------------------------------------------------------- playback
def test_an_interrupted_answer_that_ends_in_a_number_is_not_repeated():
    async def go():
        spoken = []

        async def play(text):
            spoken.append(text)
            return True

        async with SentenceOutput(play, lambda: True) as output:
            output.put("Es sind 21.")
            reply = output.interrupted_reply("de")
        assert output.remainder(reply) == "" and output.remainder(reply + " Soll ich lüften?") != ""
        return spoken

    assert asyncio.run(go()) == ["Es sind 21.", "Die Antwort wurde unterbrochen."]


# --------------------------------------------------------------------- Live
@pytest.fixture
def tablet(house):
    sent = []

    async def send(message):
        sent.append(message)

    session = LiveSession(house, send)
    session.area = house.areas.create("Wohnen")
    house.wake_detector = SimpleNamespace(available=False)

    async def render(text, lang):
        return None, 0.0

    session._render = render
    session.lines = lambda: [m["text"] for m in sent if m["type"] == "reply"]
    return session


def test_a_stuck_recognition_does_not_silence_the_tablet(house, tablet, monkeypatch):
    monkeypatch.setattr(live_module, "STT_TIMEOUT", 0.05)
    house.stt = SimpleNamespace(transcribe=lambda *a, **k: time.sleep(0.4))

    async def go():
        worker = asyncio.create_task(tablet.run())
        await tablet._state("listening", time.monotonic() + 8)
        tablet.queue.put_nowait((bytes(32000), (1, 0)))
        await asyncio.sleep(0.4)
        assert tablet._job.done() and tablet.phase == "idle"
        worker.cancel()

    asyncio.run(go())
    assert tablet.lines() == [coordinator_module.NO_RECOGNITION]


def test_an_unknown_voice_model_error_does_not_cost_the_sentence(house, tablet):
    def broken(pcm):
        raise RuntimeError("Sprechermodell ungültig")

    async def handle_text(*args, **kwargs):
        return "Erledigt.", []

    house.coordinator._identify, house.coordinator.handle_text = broken, handle_text
    asyncio.run(tablet._handle("Licht an", "de", bytes(32000)))
    assert tablet.lines() == ["Erledigt."]


def test_the_television_does_not_keep_the_tablet_apologising(house, tablet):
    async def transcribe(pcm):
        return Transcript("", "de", -9.0, 1.0)

    tablet._transcribe = transcribe

    async def go():
        await tablet._state("listening", time.monotonic() + 8)
        for _ in range(5):
            if tablet.phase == "listening":
                await tablet._segment(bytes(32000))

    asyncio.run(go())
    assert len(tablet.lines()) == 2 and tablet.phase == "idle"


def test_jarvis_during_an_answer_restarts_the_conversation(tablet):
    async def addressed(pcm, speculative=None):
        return Transcript("Jarvis", "de", 0.0, 0.0), True, ""

    async def go():
        tablet.session.woke()
        tablet.session.woke_at -= 500
        tablet._addressed = addressed
        tablet.phase = "speaking"
        await tablet._preempt(bytes(32000), (1, 0))

    asyncio.run(go())
    assert tablet.phase == "listening" and tablet.session.keep_talking(60)


def test_an_announcement_waits_until_the_speaker_has_finished(dry_house):
    house, area, _ = dry_house
    session = house.coordinator.session(area.id)
    said = []

    async def say(message, lang, areas):
        said.append((message, session.busy))

    async def scene():
        house.speech.say = say
        session.phase = Phase.THINKING
        task = asyncio.create_task(house.tell(area.id, "Der Timer ist abgelaufen."))
        await asyncio.sleep(0.3)
        assert session.busy and not said
        session.phase = Phase.IDLE
        await asyncio.wait_for(task, 2)

    asyncio.run(scene())
    assert said == [("Der Timer ist abgelaufen.", False)]
