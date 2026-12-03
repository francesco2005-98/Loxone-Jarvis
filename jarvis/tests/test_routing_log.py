"""Every sentence records how it was routed and why, for the Logs page."""

from jarvis import voicelog
from jarvis.voice.arbitration import AreaSession

from .test_brain_flow import FakeClient, run, setup, text  # noqa: F401


def test_local_and_gemini_turns_say_why(setup):
    house, area, dimmer, gate, sent = setup
    session = AreaSession(area.id)
    run(house.coordinator.handle_text(session, area, "Licht an", "de", None))
    assert session.route["stage"] == "lokal" and session.route["intent"]["aktion"] == "on"
    house.brain._genai = lambda: FakeClient([text("Eine Wärmepumpe nutzt Umgebungswärme.")])
    run(house.coordinator.handle_text(session, area, "Wie funktioniert eine Wärmepumpe?", "de", None))
    assert session.route["stage"] == "gemini" and session.route["reason"] == "kein lokales Muster passt"
    entry = voicelog.build(source="Mikrofon", area="Wohnen", text="Wie funktioniert eine Wärmepumpe?", reply="…", actions=[],
                           pause_ms=700, stt_ms=40, to_audio_ms=900, answer_ms=700, voice={}, stats={}, route=session.route)
    assert entry["route"]["stage"] == "gemini" and "Weg: Gemini, weil kein lokales Muster passt" in entry["notes"]
