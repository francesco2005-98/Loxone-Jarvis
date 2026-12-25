"""The everyday sentences of tests/routing_alltag_*.tsv: nothing switched by mistake, nothing at all by talk, most of it local."""

from pathlib import Path

import pytest

from benchmarks import routing_eval

HERE = Path(__file__).parent


@pytest.mark.parametrize("part, right", [("abstimmung", 97), ("gegenprobe", 94), ("zweite", 91)])
def test_everyday_sentences(part, right):
    outcomes = routing_eval.evaluate(routing_eval.load(HERE / f"routing_alltag_{part}.tsv"))
    result = routing_eval.summary(outcomes)
    assert [f"{o.text} -> {o.done or o.reply}" for o in outcomes if o.wrong_switch] == []
    assert [f"{o.text} -> {o.why}" for o in outcomes if o.expect == "nichts" and not o.ok] == []
    assert result["lokal_prozent"] >= 90 and result["richtig_prozent"] >= right, [o.text for o in outcomes if not o.ok]
    assert result["fehlgeleitet_prozent"] < 2


@pytest.mark.parametrize("part", ["abstimmung", "gegenprobe"])
def test_sentences_of_others(part):
    """Test sentences of OHF-Voice/intents (CC-BY-4.0), fitted to the simulated house: wording nobody here made up."""
    outcomes = routing_eval.evaluate(routing_eval.load(HERE / f"routing_ha_{part}.tsv"))
    result = routing_eval.summary(outcomes)
    assert [f"{o.text} -> {o.done or o.reply}" for o in outcomes if o.wrong_switch] == []
    assert result["lokal_prozent"] >= 92 and result["richtig_prozent"] >= 92, [o.text for o in outcomes if not o.ok]
