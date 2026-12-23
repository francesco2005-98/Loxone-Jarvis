"""Corrections, repetitions elsewhere and answers other than yes or no, on the example house."""

import asyncio
import time

import pytest

from jarvis.brain import dialog
from jarvis.brain.gemini import BrainUnavailable
from jarvis.voice.arbitration import AreaSession


@pytest.fixture
def talk(dry_house):
    house, area, sent = dry_house
    session = AreaSession(area.id)

    def say(text, person=None, room=area, talk=session):
        del sent[:]
        reply, done = asyncio.run(house.coordinator.handle_text(talk, room, text, "de", person))
        return reply, list(done), list(sent)

    say.house, say.session, say.area = house, session, area
    return say


def test_the_wording_of_a_correction_is_told_from_a_sentence_of_its_own():
    kind = lambda text: (s := dialog.step(text)) and (s.kind, s.rest)  # noqa: E731
    assert kind("Nein, in der Küche") == ("instead", "in der küche")
    assert kind("Nicht im Bad, sondern im Flur") == ("instead", "im flur")
    assert kind("Die Stehlampe habe ich gemeint") == ("instead", "die stehlampe")
    assert kind("Und im Flur auch") == ("again", "im flur")
    assert kind("Doch nicht") == ("back", "") and kind("Das war falsch.") == ("back", "")
    for own in ("Mach das Licht an", "Wie spät ist es?", "Rollos im Bad runter"):
        assert dialog.step(own) is None, own


def test_a_wrong_room_is_taken_back_and_done_right(talk):
    talk("Mach das Licht im Büro an")
    reply, done, _ = talk("Nein, im Flur")
    assert done == ["Lichtsteuerung Büro: dim 30", "Lichtsteuerung Flur: on"]
    assert "Flur" in reply and "nehme ich zurück" in reply
    # "Rückgängig" now concerns the hall, not the misunderstanding before it.
    assert talk("Mach das rückgängig")[1] == ["Lichtsteuerung Flur: off"]


def test_an_unknown_target_changes_nothing(talk):
    talk("Fahr die Rollos im Büro runter")
    reply, done, sent = talk("Nein, im Bad")
    assert not done and not sent and "Im Bad finde ich dafür kein" in reply
    assert talk("Nein, in der Küche")[1] == ["Raffstore Büro: position 40", "Raffstore Küche: down"]


def test_another_value_or_the_opposite(talk):
    talk("Heizung im Bad auf 22 Grad")
    assert talk("Lieber 21,5")[1] == ["Raumregler Bad: temperature 21.5"]
    talk("Fahr die Rollos im Büro hoch")
    assert talk("Halt")[1] == ["Raffstore Büro: stop"]


def test_another_device(talk):
    talk("Stehlampe an")
    assert talk("Nein, die Pendelleuchte")[1] == ["Stehlampe: off", "Pendelleuchte: on"]
    assert talk("Den Gartenstrahler auch")[1] == ["Gartenstrahler: on"]


def test_a_voice_of_somebody_else_does_not_correct(talk):
    one, two = (talk.house.people.create(name, "sir", "")["id"] for name in ("Eins", "Zwei"))
    talk("Licht im Bad an", person=one)
    session = talk.session
    assert session.last_order.person_id == one
    assert not session.last_order.valid(two, talk.area.id) and session.last_order.valid(None, talk.area.id)


def test_an_old_order_is_not_corrected_any_more(talk):
    talk("Licht im Bad an")
    talk.session.last_order.at = time.monotonic() - dialog.VALID_S - 1
    assert dialog.stops("Stopp", talk.session.last_order) is False
    assert not talk.session.last_order.valid(None, talk.area.id)


def test_a_gate_is_never_moved_by_a_continuation(talk):
    one = talk.house.people.create("Eins", "sir", "")["id"]
    reply, done, sent = talk("Mach das Garagentor auf", person=one)
    assert "?" in reply and not sent
    for text in ("Nein, in der Garage", "Das Hoftor auch", "Nein, das Garagentor"):
        talk("Licht im Bad an", person=one)
        talk.house.brain._genai = lambda: (_ for _ in ()).throw(BrainUnavailable("offline"))
        _, _, sent = talk(text, person=one)
        assert not any(uuid.startswith("gate") for uuid, _ in sent), text


def test_answers_to_which_device(talk):
    for answer, want in (("Beide", 2), ("Das linke", 1), ("Das zweite", 1), ("Den rechten bitte", 1)):
        assert "?" in talk("Mach das Nachttischlicht an")[0]
        assert len(talk(answer)[1]) == want, answer
    talk("Mach das Nachttischlicht an")
    assert talk("Keins davon") == ("Abgebrochen.", [], [])


def test_a_missing_room_or_kind_completes_the_order(talk):
    assert "Keller" in talk("Mach das Licht im Keller an")[0]
    assert talk("Im Flur")[1] == ["Lichtsteuerung Flur: on"]
    assert "Licht oder die Beschattung" in talk("Küche auf 25 Prozent")[0]
    assert talk("Die Beschattung")[1] == ["Raffstore Küche: position 25"]
    talk("Mach das Licht im Keller an")
    assert talk("Vergiss es") == ("Abgebrochen.", [], [])


def test_a_question_is_followed_by_an_order_for_the_same_lights(talk):
    talk("Ist das Licht in der Küche an?")
    assert talk("Dann mach es aus")[1] == ["Lichtsteuerung Küche: off"]


def test_a_failed_order_leaves_a_clean_state(talk):
    good = talk.house.miniserver.command

    async def refused(uuid, cmd):
        raise RuntimeError("no connection")

    talk.house.miniserver.command = refused
    reply, done, _ = talk("Licht im Bad an")
    assert not done and reply
    talk.house.miniserver.command = good
    assert talk("Licht im Flur an")[1] == ["Lichtsteuerung Flur: on"]
    assert talk("Doch nicht")[1] == ["Lichtsteuerung Flur: off"]
