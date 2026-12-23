"""Announcements through the loudspeakers, thanks, a "Stopp" with nothing to stop, and "Spiel Musik"."""

import asyncio

import pytest

from jarvis.voice.arbitration import AreaSession


@pytest.fixture
def talk(dry_house):
    house, area, sent = dry_house
    kitchen = house.areas.create("Küche")
    house.areas.update(kitchen.id, rooms=["Küche"], zone_uuid="zone-kueche")
    spoken = []

    async def say_there(text, lang, areas, linger=True):
        spoken.append((text, [a.name for a in areas]))
        return True

    house.speech.say = say_there
    session = AreaSession(area.id)

    def say(text):
        del sent[:], spoken[:]

        async def go():
            reply = await house.coordinator.handle_text(session, area, text, "de", None)
            await asyncio.sleep(0)
            return reply

        return asyncio.run(go())[0]

    say.house, say.sent, say.spoken = house, sent, spoken
    return say


@pytest.mark.parametrize("sentence, message", [
    ("Sag im ganzen Haus: das Essen ist fertig", "Das Essen ist fertig."),
    ("Sag im ganzen Haus das Essen ist fertig", "Das Essen ist fertig."),
    ("Durchsage: Wir fahren los", "Wir fahren los."),
    ("Sag im ganzen Haus, dass das Essen fertig ist", "Ich soll ausrichten, dass das Essen fertig ist."),
])
def test_an_announcement_is_heard_everywhere_once(talk, sentence, message):
    # The room that is listening hears it as the answer, the others through their loudspeakers.
    assert talk(sentence) == message
    assert talk.spoken == [(message, ["Küche"])] and not talk.sent


def test_a_single_room(talk):
    assert talk("Sag in der Küche: Ich komme gleich") == "Ich sage es in der Küche."
    assert talk.spoken == [("Ich komme gleich.", ["Küche"])] and not talk.sent
    assert talk("Sag im Bad: Ich komme gleich") == "Im Bad habe ich keinen Lautsprecher."
    assert not talk.spoken


@pytest.mark.parametrize("sentence", ["Sag im ganzen Haus: Garagentor auf", "Durchsage: Alle Lichter aus", "Sag in der Küche: Alarmanlage aus"])
def test_an_announcement_never_switches(talk, sentence):
    talk(sentence)
    assert not talk.sent and talk.spoken


def test_calling_everyone_to_dinner(talk):
    assert talk("Ruf alle zum Essen") == "Das Essen ist fertig."
    assert talk.spoken == [("Das Essen ist fertig.", ["Küche"])]


def test_what_only_looks_like_an_announcement(talk):
    talk.house.brain._genai = None
    for sentence in ("Sag alle Zahlen von eins bis zehn", "Sag alle Lichter aus", "Sag im Haus Bescheid, wenn das Garagentor offen ist"):
        try:
            talk(sentence)
        except Exception:  # noqa: BLE001, S110  # There is no Gemini here; only what is spoken elsewhere counts.
            pass
        assert not talk.spoken, sentence


def test_let_me_know_when_stays_a_rule(talk):
    assert "sage ich Bescheid" in talk("Sag mir Bescheid, wenn das Garagentor offen ist")
    assert not talk.spoken


def test_thanks_and_a_stop_without_anything(talk):
    for sentence in ("Danke", "Vielen Dank, Jarvis", "Super, danke schön"):
        assert talk(sentence).startswith(("Gern geschehen", "Jederzeit", "Stets zu Diensten", "Sehr gern", "Es ist mir ein Vergnügen", "Keine Ursache")), sentence
    assert talk("Stopp").startswith("Gerade läuft nichts")
    assert not talk.sent


@pytest.mark.parametrize("sentence", ["Spiele Musik", "Spiel etwas Musik", "Spiel mal ein bisschen Musik", "Musik an"])
def test_any_music_just_plays(talk, sentence):
    reply = talk(sentence)
    assert talk.sent == [("zone-wz", "play")] and "ie Musik läuft" in reply
