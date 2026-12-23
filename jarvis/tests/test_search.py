"""The search over the sound model, the wording of the house and the rehearsal, all without a model on disk."""

import threading

import numpy as np
import pytest

from jarvis.voice import wording
from jarvis.voice.judge import Judge
from jarvis.voice.kroko import BOLD, CAREFUL, Kroko, Lean, features

LETTERS = ["", "", "", " licht", " nicht", " an", " aus", " die"]


def fake(steps: list[dict[int, float]]) -> tuple[Kroko, np.ndarray]:
    """A Kroko whose networks are a table: for every frame the chances of the tokens, the rest is silence."""
    kroko = object.__new__(Kroko)
    kroko.tokens = [t.replace(" ", "▁") for t in LETTERS]
    kroko.letters = LETTERS
    kroko.size = len(LETTERS)
    kroko._lock = threading.Lock()

    def chances(frame, contexts):
        row = np.full(len(LETTERS), 1e-9)
        for token, chance in steps[int(frame[0, 0])].items():
            row[token] = chance
        row[0] = max(1e-9, 1 - row[1:].sum())
        return np.log(np.stack([row] * len(contexts)))

    kroko.chances = chances
    kroko.habit = lambda context: np.full(len(LETTERS), np.log(1 / len(LETTERS)))
    return kroko, np.arange(len(steps), dtype=np.float32)[:, None, None]


@pytest.fixture
def eval_house():
    from benchmarks.stt_eval import the_house

    house, area = the_house()
    yield house, area
    house.judge.close()


@pytest.fixture(autouse=True)
def few_tokens(monkeypatch):
    monkeypatch.setattr("jarvis.voice.kroko._MOST", len(LETTERS) - 1)


HOUSE = wording.Wording(["licht an", "licht aus", "die licht an"] * 5)


def test_plain_search_returns_what_the_sounds_say_and_the_runner_up():
    kroko, sound = fake([{3: 0.4, 4: 0.55}, {}, {5: 0.9}])
    readings = kroko.listen(sound)
    assert readings[0].text == "nicht an"
    assert "licht an" in [r.text for r in readings]
    assert readings[0].score > next(r.score for r in readings if r.text == "licht an")


@pytest.mark.parametrize("lean", [CAREFUL, BOLD])
def test_the_house_tips_a_close_call(lean):
    kroko, sound = fake([{3: 0.4, 4: 0.55}, {}, {5: 0.9}])
    best = kroko.listen(sound, HOUSE, lean=lean)[0]
    assert best.text == "licht an"
    assert best.score == pytest.approx(np.log(0.4 * 0.9), abs=0.2), "the score is that of the sounds alone"


def test_what_was_clearly_said_stays():
    kroko, sound = fake([{3: 1e-6, 4: 0.99}, {}, {5: 0.9}])
    assert kroko.listen(sound, HOUSE, lean=CAREFUL)[0].text == "nicht an"


def test_an_unlikely_wording_costs_a_limited_amount():
    lean = Lean(0.7, 0.8)
    assert lean._worth(-100.0) == pytest.approx(0.7 * np.log(0.2))
    assert lean._worth(5.0) > 0 > lean._worth(-1.0)
    assert np.isfinite(lean._worth(1e6))


def test_silence_and_an_empty_recording():
    kroko, sound = fake([{}, {}])
    assert kroko.listen(sound)[0].text == ""
    assert kroko.listen(sound[:0], HOUSE, lean=BOLD)[0].text == ""


def test_features_have_one_row_per_ten_milliseconds():
    tone = np.sin(np.arange(16000) * 2 * np.pi * 440 / 16000).astype(np.float32)
    rows = features(tone)
    assert rows.shape == (100, 80) and np.isfinite(rows).all()
    assert abs(int(rows[50].argmax()) - 13) <= 3, "440 Hz belong into the lower bands"
    assert np.isfinite(features(np.zeros(1600, np.float32))).all()


# ------------------------------------------------------------------------------ wording
@pytest.mark.parametrize("said, written", [
    ("Heizung auf 22,5 Grad!", "heizung auf zweiundzwanzig komma fünf grad"),
    ("Weck mich um 7:30", "weck mich um sieben uhr dreißig"),
    ("Rollo auf 40%", "rollo auf vierzig prozent"),
    ("", ""),
])
def test_plain_writes_numbers_as_words(said, written):
    assert wording.plain(said) == written


@pytest.mark.parametrize("n, said", [(1, "ein"), (100, "hundert"), (250, "zweihundertfünfzig"), (1000, "tausend"), (2026, "zweitausendsechsundzwanzig")])
def test_numbers(n, said):
    assert wording.number(n) == said


def test_chances_add_up_and_follow_what_was_seen():
    signs = "abcdefghijklmnopqrstuvwxyzäöüß $"
    assert sum(HOUSE.chance("^licht a", s) for s in signs) <= 1.0 + 1e-9
    assert HOUSE.chance("^licht a", "n") > 0.3 > HOUSE.chance("^licht a", "x") > 0


def test_house_wording_knows_its_rooms_and_devices(eval_house):
    house, _ = eval_house
    words = wording.build(house)
    assert words.of("Licht in der Küche aus") > words.of("Licht in der Kirche aus") + 3
    assert words.of("Stehlampe an") > words.of("Gehlampe an") + 3
    assert not any("{" in s for s in words.sentences)


def test_wording_is_kept_until_the_house_changes(eval_house):
    house, _ = eval_house
    first = wording.of(house)
    assert wording.of(house) is first


# ------------------------------------------------------------------------------ judge
def test_judge_rehearses_without_touching_the_house(eval_house):
    house, area = eval_house
    sent = []
    house.miniserver.send = lambda *a, **k: sent.append(a)
    judge = Judge(house)
    try:
        light, nonsense, gate, question = judge.ask(
            ["Licht in der Küche an", "Blubber Kirsche dings", "Garagentor auf", "Warum ist der Himmel blau"], area)
    finally:
        judge.close()
    assert light.knows and light.orders and not light.critical
    assert not nonsense.knows and not nonsense.orders
    assert gate.critical and not gate.orders
    assert question.open and not question.knows
    assert not sent


def test_judge_makes_a_new_copy_when_the_house_changes_and_cleans_up(eval_house):
    house, _ = eval_house
    judge = Judge(house)
    judge.prepare()
    folder, shadow = judge._folder, judge._shadow
    judge.prepare()
    assert judge._shadow is shadow
    judge._key = None
    judge.prepare()
    assert judge._shadow is not shadow and not folder.exists()
    last = judge._folder
    judge.close()
    assert not last.exists()
