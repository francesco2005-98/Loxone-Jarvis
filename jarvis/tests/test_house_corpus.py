"""The systematic corpus of house sentences (benchmarks/house_corpus.py): about 2400 sentences in a few seconds."""

from benchmarks.house_corpus import build_cases
from benchmarks.routing_eval import evaluate


def test_every_corpus_sentence_does_what_its_parts_say(env):
    cases = build_cases()
    assert len(cases) > 2000 and len({c.text for c in cases}) > 1500
    outcomes = evaluate(cases)
    wrong = [f"{o.text!r}: {o.why}" for o in outcomes if o.wrong_switch]
    assert not wrong, wrong[:10]
    missed = [f"{o.text!r}: {o.why} | {o.reply[:80]}" for o in outcomes if not o.ok]
    assert not missed, f"{len(missed)} of {len(cases)}: {missed[:10]}"
