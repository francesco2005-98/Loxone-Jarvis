import numpy as np

from jarvis.brain import confirm, fallback
from jarvis.voice.arbitration import ARBITRATION_WINDOW, AreaSession, Offer, Phase
from jarvis.voice.speaker import identify, profile_from
from jarvis.voice.vad import Endpointer, VadConfig


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def tone(seconds, amplitude):
    t = np.arange(int(16000 * seconds)) / 16000
    return (np.sin(2 * np.pi * 220 * t) * amplitude).astype("<i2").tobytes()


def test_loudest_board_wins_and_others_are_rejected():
    clock = Clock()
    session = AreaSession("wohn", clock=clock)
    assert session.offer("near", True) == Offer.ACCEPT
    assert session.offer("far", True) == Offer.ACCEPT
    session.feed("near", tone(0.2, 8000))
    session.feed("far", tone(0.2, 1500))
    clock.t += ARBITRATION_WINDOW + 0.01
    assert session.window_elapsed()
    winner, losers = session.decide()
    assert winner == "near" and losers == ["far"]
    assert session.phase == Phase.LISTENING
    assert session.buffered_audio()
    assert session.offer("third", True) == Offer.REJECT


def test_late_board_after_window_is_rejected():
    clock = Clock()
    session = AreaSession("wohn", clock=clock)
    session.offer("a", True)
    clock.t += ARBITRATION_WINDOW + 0.1
    assert session.offer("b", True) == Offer.REJECT


def test_followup_only_for_same_board_and_window():
    clock = Clock()
    session = AreaSession("wohn", clock=clock)
    session.offer("a", True)
    session.decide()
    session.start_thinking()
    session.start_speaking()
    session.open_followup("a")
    assert session.offer("b", False) == Offer.REJECT
    assert session.offer("a", False) == Offer.FOLLOWUP
    session.start_thinking()
    session.open_followup("a")
    clock.t += 9
    assert session.offer("a", False) == Offer.REJECT
    assert session.followup_expired()


def test_wake_word_inside_followup_starts_new_run_and_keeps_history():
    clock = Clock()
    session = AreaSession("wohn", clock=clock)
    session.offer("a", True)
    session.decide()
    session.history = ["x"]
    session.open_followup("a")
    assert session.offer("b", True) == Offer.ACCEPT
    assert session.phase == Phase.COLLECTING and session.history == ["x"]


def test_conversation_needs_the_wake_word_again_after_the_limit():
    clock = Clock()
    session = AreaSession("wohn", clock=clock)
    session.offer("a", True)
    assert session.keep_talking(60)
    clock.t += 61
    assert not session.keep_talking(60)
    session.pending = object()
    assert session.keep_talking(60), "an open question may still be answered"
    session.pending = None
    session.open_followup("a")
    assert session.offer("a", True) == Offer.ACCEPT
    assert session.keep_talking(60), "saying Jarvis again restarts the conversation"


def test_two_areas_are_independent():
    a, b = AreaSession("schlaf"), AreaSession("wohn")
    assert a.offer("m1", True) == Offer.ACCEPT
    assert b.offer("m2", True) == Offer.ACCEPT


def test_endpointer_detects_end_and_timeout():
    ep = Endpointer(VadConfig())
    assert ep.feed(tone(0.3, 30)) == "continue"
    assert ep.feed(tone(0.8, 9000)) == "continue"
    assert ep.feed(tone(1.0, 20)) == "end"
    quiet = Endpointer(VadConfig(no_speech_timeout_ms=1000))
    assert quiet.feed(tone(1.2, 20)) == "timeout"


def test_one_loud_frame_does_not_hold_the_microphone_open():
    ep = Endpointer(VadConfig(end_silence_ms=550))
    assert ep.feed(tone(0.30, 30)) == "continue"
    assert ep.feed(tone(0.39, 9000)) == "continue"
    assert ep.feed(tone(0.39, 20)) == "continue"
    assert ep.feed(tone(0.03, 9000)) == "continue"
    assert ep.feed(tone(0.21, 20)) == "end"


def test_a_second_word_restarts_the_pause():
    ep = Endpointer(VadConfig(end_silence_ms=550))
    ep.feed(tone(0.30, 30))
    ep.feed(tone(0.39, 9000))
    ep.feed(tone(0.39, 20))
    ep.feed(tone(0.06, 9000))
    assert ep.feed(tone(0.39, 20)) == "continue"
    assert ep.feed(tone(0.21, 20)) == "end"


def test_confirmation_words():
    assert confirm.classify("Ja") == confirm.Answer.YES
    assert confirm.classify("Ja, bitte.") == confirm.Answer.YES
    assert confirm.classify("Ja, aber später") == confirm.Answer.UNCLEAR
    assert confirm.classify("Mach das") == confirm.Answer.UNCLEAR
    assert confirm.classify("Yes") == confirm.Answer.YES
    assert confirm.classify("Nein") == confirm.Answer.NO
    assert confirm.classify("Ja, aber nicht jetzt") == confirm.Answer.NO
    assert confirm.classify("Mach das Licht im Bad an") == confirm.Answer.UNCLEAR
    assert confirm.classify("") == confirm.Answer.UNCLEAR


def test_offline_sentences():
    assert fallback.parse("Licht an") == fallback.FallbackCommand("light", "on")
    assert fallback.parse("Jarvis, mach das Licht aus") == fallback.FallbackCommand("light", "off")
    assert fallback.parse("Rollo zu") == fallback.FallbackCommand("shade", "down")
    assert fallback.parse("Rollläden hoch") == fallback.FallbackCommand("shade", "up")
    assert fallback.parse("lights on") == fallback.FallbackCommand("light", "on")
    assert fallback.parse("Wie wird das Wetter") is None
    assert fallback.parse("Ist das Licht an?") is None
    assert fallback.parse("Mach das Licht bitte nicht an") is None
    assert fallback.parse("Mach das Licht im Büro an") is None


def test_speaker_identification_is_conservative():
    rng = np.random.default_rng(1)
    base = rng.normal(size=256)
    other = rng.normal(size=256)
    norm = lambda v: v / np.linalg.norm(v)  # noqa: E731
    luca = profile_from([norm(base + rng.normal(scale=0.3, size=256)) for _ in range(3)])
    anna = profile_from([norm(other + rng.normal(scale=0.3, size=256)) for _ in range(3)])
    profiles = {"luca": luca, "anna": anna}
    assert identify(norm(base + rng.normal(scale=0.3, size=256)), profiles).person_id == "luca"
    stranger = norm(rng.normal(size=256))
    assert identify(stranger, profiles).person_id is None


def _mic(mic_id, area_id):
    from jarvis.voice.mics import Mic

    return Mic(mic_id, f"jarvis-mic-{mic_id}", "Mikrofon", "aa:bb:cc:dd:ee:ff", None, area_id, None, None)


def test_one_microphone_starts_listening_immediately(house):
    import asyncio

    area = house.areas.create("Wohnen")
    mic = _mic("m1", area.id)
    house.mics.mics[mic.id] = mic
    asyncio.run(house.coordinator.on_start(mic, "conv", "jarvis"))
    assert house.coordinator.runs["m1"].state == "listening"


def test_two_microphones_still_compare_for_a_moment(house):
    import asyncio

    area = house.areas.create("Wohnen")
    first, second = _mic("m1", area.id), _mic("m2", area.id)
    first.connected = second.connected = True
    house.mics.mics[first.id] = first
    house.mics.mics[second.id] = second

    async def go():
        await house.coordinator.on_start(first, "conv", "jarvis")
        assert house.coordinator.runs["m1"].state == "collecting"
        await asyncio.sleep(ARBITRATION_WINDOW + 0.05)
        assert house.coordinator.runs["m1"].state == "listening"

    asyncio.run(go())


def test_wait_for_name_preserves_recent_context_but_never_pending_actions():
    now = [100.0]
    session = AreaSession("office", clock=lambda: now[0])
    session.woke()
    session.history = ["earlier"]
    session.pending = object()
    session.wait_for_name(60)
    assert session.offer("mic", False) == Offer.REJECT
    assert session.pending is None
    now[0] += 2
    assert session.offer("mic", True) == Offer.ACCEPT and session.history == ["earlier"]
    session.wait_for_name(60)
    now[0] += 61
    session.offer("mic", True)
    assert session.history == []


def test_steady_noise_allows_speech_and_a_timely_end():
    rng = np.random.default_rng(42)
    for snr in (20, 30, 40):
        speech = np.frombuffer(tone(.9, 9000), dtype="<i2").astype(float)
        # Background is present from the very first frame.
        audio = np.pad(speech, (9600, 19200))
        audio += rng.normal(0, np.sqrt(np.mean(speech**2)) / 10**(snr/20), audio.size)
        ep = Endpointer(VadConfig.for_noise_filter(2, end_silence_ms=700))
        frames = audio.astype("<i2").reshape(-1, 480)
        finished_ms = None
        for i, frame in enumerate(frames):
            result = ep.feed(frame.tobytes())
            if i < 20:
                assert not ep.speech_started
            if result == "end":
                finished_ms = (i + 1) * 30
                break
        assert finished_ms is not None and 2190 <= finished_ms <= 2280
