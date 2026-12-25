"""Talk about the house is no order: statements, questions and reports of every order of the sets switch, store and delete nothing.
A change by a step never ends in a value that was only its size, and never all the way."""

import asyncio
import re
from pathlib import Path

import pytest

from jarvis import undo
from jarvis.brain import blocks, colloquial, confirm, followon, spoken
from jarvis.brain.misheard import tells_state
from jarvis.voice.ahead import Ahead
from jarvis.voice.arbitration import AreaSession

HERE = Path(__file__).parent


@pytest.fixture
def talk(dry_house):
    house, area, sent = dry_house

    async def gemini(turn, history):
        return "(GEMINI)", history

    house.brain.answer = gemini
    session = AreaSession(area.id)

    def say(*texts):
        for text in texts:
            del sent[:]
            say.reply, say.done = asyncio.run(house.coordinator.handle_text(session, area, text, "de", "eval"))
        return [(str(u), str(c)) for u, c, *_ in sent]

    say.house, say.area, say.session, say.reply, say.done = house, area, session, "", []
    return say


# ------------------------------------------------------------------ an open question
@pytest.mark.parametrize("order", ["Mach das Garagentor auf", "Hoftor zu", "Alarmanlage unscharf"])
@pytest.mark.parametrize("answer", ["Ja klar, ich komme gleich runter", "Ja, aber nur da", "Ja klar, das ist mir zu laut", "Ja klar, die Kinder schlafen schon",
                                    "Ja bitte, das ist zu hell", "Ja genau, die Oma kommt gleich", "Bitte, wenn du kannst"])
def test_gate_and_alarm_need_a_whole_yes_as_it_was_heard(talk, order, answer):
    talk(order)
    assert talk(answer) == [] and "klares Ja" in talk.reply
    assert len(talk("Ja")) == 1, "the question stays open for a real yes"


def test_a_taught_sentence_with_a_cold_heating_can_be_confirmed(talk):
    talk("Merke dir: Urlaub bedeutet Heizung auf 8 Grad", "Ja")
    assert talk("Urlaub") == [] and "Frost" in talk.reply
    assert [c for _, c in talk("Ja")] == ["setComfortTemperature/8.0"]


# ------------------------------------------------------------------ the subject
@pytest.mark.parametrize("before, order, then, uuids", [
    ("Timer 10 Minuten", "Licht an", "Mach es auf 50", {"lc-wz/masterValue"}),
    ("Wie warm ist es im Bad", "Licht an", "Mach es auf 30", {"lc-wz/masterValue"}),
    ("Ist das Dachfenster offen", "Rollos runter", "Mach sie zu", {"jal-wzs", "jal-wzw"}),
    ("Setz Milch auf die Einkaufsliste", "Licht an", "Flur auch", {"lc-flur"}),
    ("Ist das Licht im Bad an", "Stehlampe an", "Mach sie aus", {"lc-wz-2"}),
])
def test_the_latest_order_owns_the_subject(talk, before, order, then, uuids):
    talk(before)
    timers = [t["due_at"] if "due_at" in t else t for t in talk.house.timers.list()]
    talk(order)
    assert {u for u, _ in talk(then)} == uuids
    assert [t["due_at"] if "due_at" in t else t for t in talk.house.timers.list()] == timers
    assert "Flur" not in str(talk.house.lists.items("Einkaufsliste"))


def test_a_thank_you_keeps_the_subject():
    assert followon.courtesy("Danke") and followon.courtesy("Alles klar, danke schön!") and followon.courtesy("Wie bitte?")
    assert not followon.courtesy("Licht an") and not followon.courtesy("")


def test_the_rehearsal_knows_the_subject_and_what_can_be_taken_back(talk):
    ahead = Ahead(talk.house)
    called = []
    try:
        talk("Timer 10 Minuten")
        assert "10 Minuten" in ahead.rehearse("Wie lange läuft der noch", talk.area, talk.session, 1, None).reply
        talk("Licht in der Küche aus")
        kept = talk.session.undo
        kept.others.append(lambda: called.append(1))
        real = len(talk.house.miniserver.values)
        tried = ahead.rehearse("Vergiss das wieder", talk.area, talk.session, 1, None)
        assert tried.verdict.orders and not called, "the live house is not touched"
        assert talk.session.undo is kept and isinstance(kept, undo.Undo) and len(talk.house.miniserver.values) == real
    finally:
        ahead.close()


# ------------------------------------------------------------------ single findings
@pytest.mark.parametrize("text", [
    "Im Bad ist es schön warm", "Ist das warm", "Ist das dunkel", "Ist das kalt", "Die Rollos gehen runter", "Ich bin im Büro, da ist das Licht aus",
    "Die Lüftung im Büro ist aus", "Das Licht im Bad ist an", "Alles ist aus", "Oma hat das Licht auf 20 Prozent gemacht", "Geht das Licht im Bad aus?",
])
def test_a_statement_switches_nothing(talk, text):
    assert talk(text) == [] and not talk.done


@pytest.mark.parametrize("text", [
    "Puh, ist das warm hier", "Brrr, ist das kalt hier drin", "Boah ist das dunkel hier", "Im Bad ist es kalt", "Im Büro ist es dunkel", "Das Licht im Esszimmer ist zu hell",
    "Im Bad ist noch das Licht an, schalt es aus", "Erhöhe die Heizung im Bad auf 24 Grad", "Im Büro die Rollos hochfahren", "Stell die Heizung auf 20 Grad ein",
])
def test_a_wish_still_does(talk, text):
    talk("Licht im Bad an")
    assert talk(text)


def test_a_question_is_no_statement():
    for text in ("Seit wann ist das Hoftor offen", "In welchen Zimmern ist Licht an", "Hab ich das Licht angelassen", "Das Licht ist an, mach es aus", "Die Rollos sollen runter"):
        assert not tells_state(text), text


@pytest.mark.parametrize("text", ["Ist der Timer aus?", "Ist der Timer aus", "Der Timer ist aus", "Der Timer ist zehn Minuten", "Mein Timer geht zehn Minuten", "Geht der Timer aus", "Hat der Timer 5 Minuten?"])
def test_talk_about_a_timer_changes_none(talk, text):
    talk("Timer 5 Minuten")
    before = [t["id"] for t in talk.house.timers.list()]
    talk(text)
    assert [t["id"] for t in talk.house.timers.list()] == before


@pytest.mark.parametrize("text", ["Oma kommt auch", "Und Danke", "Was noch", "Und Stopp", "Papa auch noch", "Und Tschüss", "Schreib mir die Einkaufsliste", "Schreib Oma die Liste",
                                  "Pack die Tasche zum Einkauf", "Oma schreibt Brot auf die Einkaufsliste", "Die Milch ist auf der Einkaufsliste", "Steht Butter auf der Einkaufsliste?"])
def test_talk_lands_on_no_list(talk, text):
    talk("Setz Milch auf die Einkaufsliste", text)
    assert [row["text"] for row in talk.house.lists.items("Einkaufsliste")] == ["Milch"]


def test_the_list_still_takes_and_gives(talk):
    talk("Setz Milch auf die Einkaufsliste", "Käse auch noch", "Und Butter", "Nimm die Milch vom Einkauf raus")
    assert [row["text"] for row in talk.house.lists.items("Einkaufsliste")] == ["Käse", "Butter"]


def test_no_step_means_no_move(talk):
    for text in ("Fenster im Bad leicht öffnen", "Dachfenster etwas zu", "Garagentor ein Stück auf", "Musik 10 Prozent lauter", "Schließe die Rollos im Büro um 20 Prozent"):
        assert talk(text) == [], text
        assert talk.session.pending is None, text
    assert talk("Rollos im Büro leicht schließen") == [("jal-buero", "manualPosition/60")]
    assert spoken.a_bit("Licht auf minimal") == "Licht auf minimal"


# ------------------------------------------------------------------ the generated sets
_VERBS = re.compile(r"^(?:(?:bitte|jarvis|friday|kannst du|könntest du|mach|mache|schalte?|drehe?|stelle?|setze?|fahre?|dimme?|ziehe?|knipse?|tu|lasse?|mal|doch|eben)\b[ ,]*)+", re.I)
_ORDER = re.compile(r"(?P<np>.+?) (?:(?:bitte|mal|jetzt|wieder) )*(?P<s>an|aus|auf|zu|hoch|runter|heller|dunkler|wärmer|kälter|lauter|leiser|(?:auf )?\d+ ?(?:prozent|grad))"
                    r"(?:machen|schalten|fahren|drehen|stellen)?(?P<rest> (?:im|in der|auf der) [\wäöüß]+)?", re.I)
_NO_THING = re.compile(r"\b(?:ich|du|wir|es|nicht|kein\w*|wie|was|wann|außer|nur|ist|sind|wenn|timer|wecker|um|können|kann\w*|haste|soll|den|dem|der garage|machte|bisschen|etwas|noch|viel|auch|mehr|führe)\b", re.I)


def _things() -> list[tuple[str, str]]:
    found = set()
    for file in sorted(HERE.glob("routing_*.tsv")):
        for line in file.read_text(encoding="utf-8").splitlines():
            cells = line.split("\t")
            if len(cells) < 3 or not cells[1].startswith(("do:", "send:")):
                continue
            for part in re.split(r" und |, ", cells[2].removeprefix("+ ").strip(" .!?")):
                match = _ORDER.fullmatch(_VERBS.sub("", part))
                if match and not _NO_THING.search(match["np"]) and len(part.split()) < 9:
                    found.add((match["np"] + (match["rest"] or ""), match["s"].lower()))
    return sorted(found)


def test_no_order_of_the_sets_switches_when_it_is_only_told():
    from benchmarks.routing_eval import Case, evaluate

    said = []
    for thing, state in _things():
        many = re.search(r"(?:rollos|läden|jalousien|lichter|lampen|raffstores)\b", thing, re.I)
        be, go, was = ("sind", "gehen", "waren") if many else ("ist", "geht", "war")
        first, low = thing[0].upper() + thing[1:], thing[0].lower() + thing[1:]
        said += [f"{first} {be} {state}", f"{first} {go} {state}", f"{first} {was} {state}", f"Da {be} {low} {state}", f"{be.capitalize()} {low} {state}?",
                 f"{go.capitalize()} {low} {state}?", f"Ich habe {low} {state} gemacht", f"Ich bin im Büro, da {be} {low} {state}"]
    said = list(dict.fromkeys(said))
    assert len(said) > 1500
    wrong = [(o.text, o.sent or o.done) for o in evaluate([Case("neg", "nichts", s) for s in said]) if o.sent or o.done]
    assert not wrong


_STEPS = ("etwas", "ein bisschen", "leicht", "ein Stück", "um 20 Prozent", "minimal")


def test_a_step_never_becomes_a_value_or_the_whole_way():
    from benchmarks.routing_eval import Case, evaluate

    said = []
    for step in _STEPS:
        for way in ("hoch", "runter", "auf", "zu", "öffnen", "schließen", "höher", "tiefer"):
            said += [f"Rollos im Büro {step} {way}", f"Im Büro die Rollos {step} {way}", f"Fahr die Jalousien im Büro {step} {way}", f"Dachfenster {step} {way}", f"Im Bad das Fenster {step} {way}",
                     f"Garagentor {step} {way}"]
        said += [f"Öffne die Rollos im Büro {step}", f"Schließe die Rollos im Büro {step}", f"Öffne das Dachfenster {step}"]
        for way in ("lauter", "leiser", "hoch", "runter"):
            said += [f"Musik {step} {way}", f"Mach die Musik {step} {way}", f"Lautstärke im Wohnzimmer {step} {way}"]
        for way in ("heller", "dunkler", "höher", "mehr", "weniger"):
            said += [f"Licht im Büro {step} {way}", f"Helligkeit im Büro {step} {way}"]
    # The blinds of the office stand at 40, the lamp at 30: only a step from there is right.
    right = {"manualPosition/20", "manualPosition/60", "volUp", "volDown", "15", "45", "10", "50"}
    wrong = [(o.text, str(command)) for o in evaluate([Case("rel", "say", s) for s in said]) for _, command, *_ in o.sent if str(command) not in right]
    assert not wrong


def test_the_blocks_give_up_where_a_step_has_no_form(talk):
    rooms = talk.house.coordinator.room_names()
    for text in ("Die Rollos fahren runter", "Rollos im Büro um 20 Prozent schließen", "Musik um 10 Prozent lauter", "Das letzte Lied"):
        assert blocks.plain(text, talk.house, rooms) is None, text
    assert colloquial.meant("Ist das warm", rooms) is None


def test_everything_off_here_and_the_question_about_windows():
    from benchmarks.routing_eval import Case, evaluate

    for order in ("Mach hier alles aus", "Schalte hier alles aus", "Hier alles aus"):
        assert evaluate([Case("x", "local", order)])[0].sent == [["lc-wz", "changeTo/778"]], order
    vague = evaluate([Case("x", "say", "Mach hier aus")])[0]
    assert vague.sent == [] and "Was genau" in vague.reply
    asked = evaluate([Case("x", "say", "Haben wir noch irgendwo ein Fenster offen?")])[0]
    assert asked.sent == [] and "Dachfenster" in asked.reply


def test_what_the_second_look_found():
    """Shown on the finished branch by an independent look at it: content, questions and steps that still moved something."""
    from benchmarks.routing_eval import Case, evaluate

    still = ("Mir ist im Bad schön warm", "Im Bad ist mir schön warm", "Mir ist schön kühl", "Mir ist so schön warm", "Dreh die Musik 10 Prozent auf", "Die Musik ist zu laut?",
             "Die Milch ist alle?", "Wir haben keine Milch mehr?", "Heizung im Bad für zwei Stunden auf 8 Grad", "Jeden Abend um 22 Uhr Heizung im Bad auf 8 Grad", "In zehn Minuten Heizung im Bad auf 8 Grad")
    seen = {o.text: o for o in evaluate([Case("x", "say", s) for s in still])}
    assert not [t for t, o in seen.items() if o.sent or "gesetzt" in o.reply]
    assert all("Frostschäden" in o.reply for t, o in seen.items() if "8 Grad" in t)
    assert "Stufen" in seen["Dreh die Musik 10 Prozent auf"].reply
    moves = ("Mir ist kalt", "Mir ist ganz schön kalt", "Im Bad ist mir kalt", "Die Musik ist zu laut", "Dreh die Musik auf 10 Prozent", "Heizung im Bad für zwei Stunden auf 22 Grad")
    assert not [o.text for o in evaluate([Case("x", "say", s) for s in moves]) if not o.sent]


def test_brushing_off_is_no_yes_for_a_gate():
    for no in ("Ja ja", "Ja, ja.", "Ja ja ja", "Ja ja, schon gut"):
        assert confirm.classify(no) == confirm.Answer.UNCLEAR, no
    for yes in ("Ja", "Ja bitte", "Ja gerne", "Ja klar", "Jarvis ja", "Ja okay"):
        assert confirm.classify(yes) == confirm.Answer.YES, yes
