"""Where a streamed answer is cut into sentences. Each piece is spoken on its own, a wrong cut is an audible break."""

import pytest

from jarvis.voice.sentence_output import split_sentences


def streamed(text):
    """The answer arrives letter by letter, the least favourable case."""
    out, pending = [], ""
    for letter in text:
        ready, pending = split_sentences(pending + letter)
        out += ready
    ready, pending = split_sentences(pending + " ")
    return out + ready + ([pending.strip()] if pending.strip() else [])


@pytest.mark.parametrize("text", [
    "Ludwig XIV. regierte 72 Jahre.",
    "Im XIV. Jahrhundert kam die Pest.",
    "Karl V. war Kaiser.",
    "Das liegt in St. Pölten in Österreich.",
    "Das hat Hr. Müller gesagt.",
    "Es kostet 20 Euro inkl. Versand.",
    "Rund 5 Mio. Euro kostet das.",
    "Rom fiel um 476 n. Chr. an Odoaker.",
])
def test_an_abbreviation_does_not_end_the_sentence(text):
    assert streamed(text) == [text]
    assert streamed(text + " Das war alles.") == [text, "Das war alles."]


@pytest.mark.parametrize("sentences", [
    ["Das war Ludwig XIV.", "Er regierte lange."],
    ["Das kostet 20 Euro inkl.", "Dazu kommt der Versand."],
    ["Das kostet 3 Mio.", "Die Summe ist hoch."],
    ["Das ist eine CD.", "Musik ist darauf."],
    ["Dabei hilft Vitamin C.", "Zitronen haben viel davon."],
    ["Es war Ludwig XIV."],
])
def test_a_real_end_after_such_a_word_still_splits(sentences):
    assert streamed(" ".join(sentences)) == sentences


def test_an_ordinary_sentence_does_not_wait_for_the_next_word():
    assert split_sentences("Das Licht ist an. ") == (["Das Licht ist an."], "")
