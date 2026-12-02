"""What Jarvis says: spoken sentences, not receipts from the control system."""

import re

from google.genai import types

from jarvis.brain import quick, saying
from jarvis.brain.gemini import _whole
from jarvis.brain.phrases import DEFAULT, fill
from jarvis.brain.tools import Turn, spoken_action
from jarvis.voice.arbitration import AreaSession

from .test_brain_flow import FakeClient, call, run, setup, text  # noqa: F401

TECHNICAL = re.compile(r"miniserver|auftrag|befehl|steuerung|übermittelt|empfang|[()%°]", re.I)


def test_no_built_in_sentence_sounds_like_a_log_line():
    for lang in ("de", "en"):
        for intent, variants in DEFAULT[lang].items():
            for template in variants:
                for anrede in ("Sir", None):
                    for raum in ("im Wohnzimmer", ""):
                        said = fill(template, anrede=anrede, raum=raum, wert="30", uhrzeit="12 Uhr", datum="Montag, der 1. Mai")
                        assert not re.search(r"[()%]|\s[.,!?]|\.\s+[a-zäöü]", said), (intent, said)
                        if lang == "de":
                            assert not re.search(r"miniserver|auftrag|befehl|steuerung", said, re.I), (intent, said)


def test_switches_are_acknowledged_like_a_butler(setup):
    house, area, dimmer, gate, sent = setup
    house.brain._genai = lambda: (_ for _ in ()).throw(AssertionError("Gemini must not be asked"))
    for entry in house.catalog.entries():
        if entry.name in ("Rollo Terrasse", "Raumregler Wohnzimmer"):
            house.catalog.update(entry.short_id, allowed=True)
    session = AreaSession(area.id)
    replies = {}
    for sentence in (
        "Licht an", "Mach das Licht im Wohnzimmer aus", "Dimm das Licht auf 30 Prozent", "Fahr die Rollos runter",
        "Rollos im Wohnzimmer auf 40 Prozent", "Stell die Heizung auf 21,5 Grad", "Heizung im Wohnzimmer auf Automatik",
    ):
        replies[sentence], done = run(house.coordinator.handle_text(session, area, sentence, "de", None))
        assert done, sentence
        assert not TECHNICAL.search(replies[sentence]), replies[sentence]
        assert "Sir" in replies[sentence]
    assert "Ich schalte das Deckenlicht ein" in replies["Licht an"]
    assert "Ich schalte das Deckenlicht im Wohnzimmer aus" in replies["Mach das Licht im Wohnzimmer aus"]
    assert "Ich dimme das Deckenlicht auf 30 Prozent" in replies["Dimm das Licht auf 30 Prozent"]
    assert "Das Rollo Terrasse im Wohnzimmer fährt auf 40 Prozent" in replies["Rollos im Wohnzimmer auf 40 Prozent"]
    assert "Ich stelle die Heizung auf 21,5 Grad" in replies["Stell die Heizung auf 21,5 Grad"]
    assert "Ich stelle die Heizung im Wohnzimmer auf Automatik" in replies["Heizung im Wohnzimmer auf Automatik"]
    for reply in replies.values():
        assert re.fullmatch(r"[A-ZÄÖÜ][^()%]+[.]", reply), reply
        assert not re.search(r"(?:^|\. )(?:Im|In der|Auf) [A-ZÄÖÜ]\w+\.$", reply), f"no sentence fragment: {reply}"
    house.settings.update({"brain.confirm_style": "kurz"})
    short, _ = run(house.coordinator.handle_text(session, area, "Licht aus", "de", None))
    assert short in [fill(t, anrede="Sir") for t in saying.LEADS["de"]]


def test_everyday_sentences_reach_the_right_handler():
    whole_house = quick.parse("Mach alle Lichter im ganzen Haus aus")
    assert (whole_house.scope, whole_house.room, whole_house.action) == ("house", None, "off")
    named = quick.parse("Dimm das Deckenlicht im Wohnzimmer auf 50 Prozent")
    assert (named.kind, named.device, named.room, named.value) == ("named", "deckenlicht", "wohnzimmer", 50)
    assert quick.parse("Dimm das Deckenlicht auf 30 Prozent").room is None
    # A remark is for Gemini to interpret, not the name of a device to switch off.
    assert quick.parse("Mir ist kalt") is None and quick.parse("Mir ist zu hell") is None
    assert quick.parse("Mach die Stehlampe an").device == "stehlampe"
    assert quick.parse("Schalte die Alarmanlage scharf").kind == "alarm"
    assert quick.parse("Alarmanlage aus").action == "disarm"


def test_whole_house_lights_switch_without_gemini(setup):
    house, area, dimmer, gate, sent = setup
    house.brain._genai = lambda: (_ for _ in ()).throw(AssertionError("Gemini must not be asked"))
    reply, done = run(house.coordinator.handle_text(AreaSession(area.id), area, "Mach alle Lichter im ganzen Haus aus", "de", None))
    assert done and sent == [(dimmer.uuid, "off")]
    assert "Ich schalte das Licht im ganzen Haus aus" in reply


def test_readings_are_sentences():
    assert quick._reading("Deckenlicht", "aus") == "Deckenlicht ist aus"
    assert quick._reading("Deckenlicht", "40 %") == "Deckenlicht steht auf 40 Prozent"
    assert quick._reading("Rollo", "40 % geschlossen") == "Rollo ist 40 Prozent geschlossen"
    assert quick._reading("Fenster", "2 offen, 1 gekippt") == "Fenster: 2 offen, 1 gekippt"


def test_outside_temperature_without_a_sensor_goes_to_gemini(setup):
    house, area, *_ = setup
    client = FakeClient([call("web_search", query="Wetter jetzt"), text("Draußen sind es vier Grad.")])
    house.brain._genai = lambda: client
    reply, _ = run(house.coordinator.handle_text(AreaSession(area.id), area, "Wie kalt ist es draußen?", "de", None))
    assert reply == "Draußen sind es vier Grad."


def test_done_actions_are_worded_for_the_loudspeaker(setup):
    house, area, dimmer, gate, sent = setup
    assert spoken_action("Deckenlicht", "dim", "30", "de") == "Deckenlicht auf 30 Prozent"
    assert spoken_action("Rollo", "down", None, "de") == "Rollo fährt runter"
    assert spoken_action("Regler", "temperature", 21.5, "de") == "Regler auf 21,5 Grad"
    assert spoken_action("Wallbox", "limit", 7, "de") == "Wallbox"
    turn = Turn(area=area, lang="de", text="")
    run(house.brain.runner.execute(dimmer, "dim", "30", None, turn))
    assert turn.completed_reply() == "Erledigt: Deckenlicht auf 30 Prozent."
    turn.failed_devices.append("Stehlampe")
    assert turn.completed_reply() == "Erledigt: Deckenlicht auf 30 Prozent. Stehlampe reagiert nicht."


def test_thinking_gets_its_own_room_in_the_output_limit(house):
    house.settings.update({"gemini.model": "gemini-3.8-flash", "brain.thinking": "auto"})
    short = house.brain.reply_tokens()
    house.settings.update({"brain.thinking": "high"})
    assert house.brain.reply_tokens() > short + 2000, "a higher thinking level must not eat the spoken answer"
    house.settings.update({"gemini.model": "gemini-3.8-pro", "brain.thinking": "auto"})
    assert house.brain.reply_tokens() > short
    house.settings.update({"gemini.model": "gemini-2.5-flash"})
    assert house.brain.reply_tokens() == 220


def test_a_sentence_cut_off_by_the_limit_is_not_spoken(setup):
    def cut(value):
        return types.GenerateContentResponse(candidates=[types.Candidate(
            finish_reason=types.FinishReason.MAX_TOKENS,
            content=types.Content(role="model", parts=[types.Part.from_text(text=value)]))])

    assert _whole(cut("Fenster beschlagen, weil warme Luft abkühlt. Das passiert vor all"), "Fenster beschlagen, weil warme Luft abkühlt. Das passiert vor all") == "Fenster beschlagen, weil warme Luft abkühlt."
    assert _whole(cut("Das passiert vor all"), "Das passiert vor all") == "Das passiert vor all"
    assert _whole(text("Ganz. Und noch ein Stück"), "Ganz. Und noch ein Stück") == "Ganz. Und noch ein Stück"
    house, area, *_ = setup
    client = FakeClient([cut("Weil warme Luft an der kalten Scheibe abkühlt. Dabei entsteht Kondens")])
    house.brain._genai = lambda: client
    reply, _ = run(house.coordinator.handle_text(AreaSession(area.id), area, "Warum beschlagen Fenster?", "de", None))
    assert reply == "Weil warme Luft an der kalten Scheibe abkühlt."
