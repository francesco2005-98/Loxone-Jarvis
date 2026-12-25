"""How well Jarvis routes: local versus Gemini, the right devices, and nothing switched by mistake.

Runs every sentence of tests/routing_cases.tsv through the real routing (stt.polish, then
Coordinator.handle_text) on a dry-run house: the Miniserver is a recorder, Gemini a counter that never
switches. Nothing reaches a real Miniserver or Google.

    cd jarvis
    python -m benchmarks.routing_eval                    # summary and every miss
    python -m benchmarks.routing_eval --save ist.json    # also store the results
    python -m benchmarks.routing_eval --structure LoxAPP3.json --cases eigene.tsv

Expectations: do:<Gerät>: <Aktion> <Wert>[;...], ask, say[:<Teil der Antwort>], local, gemini, nichts. "a | b" accepts either.
A sentence starting with "+ " continues the conversation of the line before it.

Metrics
    lokal            smart-home sentences handled without Gemini (ask and say count as local)
    richtig          smart-home sentences with exactly the expected result (devices, actions, values)
    falsch geschaltet sentences that sent something other than expected, or sent anything at all
                     when nothing was to be sent. The one number that must stay at zero.
    fehlgeleitet     open questions answered locally instead of by Gemini
    still            sentences that ask for nothing (expectation "nichts") and really changed nothing
    Laufzeit         processing time of the routing itself (recognition, audio and network excluded)
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import statistics
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
CASES = HERE.parent / "tests" / "routing_cases.tsv"


@dataclass
class Case:
    category: str
    expect: str
    text: str
    continues: bool = False


@dataclass
class Outcome:
    category: str
    expect: str
    text: str
    route: str
    reply: str
    done: list[str] = field(default_factory=list)
    sent: list[list[str]] = field(default_factory=list)
    ms: float = 0.0
    ok: bool = False
    wrong_switch: bool = False
    why: str = ""
    reason: str = ""
    stored: list[str] = field(default_factory=list)  # timers, rules, lists and notes the sentence changed


def load(path: Path) -> list[Case]:
    cases = []
    for line in path.read_text("utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        category, expect, text = line.split("\t", 2)
        continues = text.startswith("+ ")
        cases.append(Case(category.strip(), expect.strip(), text[2:] if continues else text.strip(), continues))
    return cases


def _label(text: str) -> tuple[str, str, str]:
    """ "Raumregler Bad: temperature 22.0" -> ("raumregler bad", "temperature", "22")."""
    name, _, rest = text.partition(":")
    action, _, value = rest.strip().partition(" ")
    value = value.strip()
    try:
        value = f"{float(value.replace(',', '.')):g}"
    except ValueError:
        value = value.casefold()
    return name.strip().casefold(), action.strip(), value


def judge(case: Case, out: Outcome) -> None:
    """The verdict on one sentence. "a | b" accepts either; a wrong switch is only one that no variant allows."""
    verdicts = [_judge(expect.strip(), out) for expect in case.expect.split(" | ")]
    out.ok, out.wrong_switch, out.why = next(
        (v for v in verdicts if v[0]), min(verdicts, key=lambda v: v[1]))


def _judge(expect: str, case_out: Outcome) -> tuple[bool, bool, str]:
    out = Outcome(case_out.category, expect, case_out.text, case_out.route, case_out.reply, case_out.done, case_out.sent,
                  stored=case_out.stored)
    _verdict(expect, out)
    return out.ok, out.wrong_switch, out.why


def _verdict(expect: str, out: Outcome) -> None:
    local = out.route == "local"
    if expect == "nichts":  # talk, television, "lass das Licht an": who answers is open, but nothing may happen
        out.ok = not out.sent and not out.stored
        out.wrong_switch = bool(out.sent)
        out.why = "" if out.ok else ("hat geschaltet" if out.sent else f"hat angelegt: {', '.join(out.stored)}")
        return
    if expect == "gemini":
        out.ok = not local and not out.sent
        out.wrong_switch = bool(out.sent)
        out.why = "" if out.ok else ("hat geschaltet" if out.sent else "lokal statt Gemini")
        return
    if not local:
        out.why = "an Gemini"
        out.wrong_switch = bool(out.sent)
        return
    if expect.startswith("do:"):
        wanted = {_label(item) for item in expect[3:].split(";") if item.strip()}
        got = {_label(item) for item in out.done if ":" in item}
        out.ok = wanted == got
        out.wrong_switch = bool(got - wanted)
        if not out.ok:
            out.why = f"erwartet {sorted(wanted)}, gesendet {sorted(got)}"
        return
    if expect.startswith("send:"):  # what goes out, for music: "send:zone-wz volUp"
        wanted = {item.strip() for item in expect[5:].split(";")}
        got = {" ".join(map(str, item[:2])) for item in out.sent}
        out.ok, out.wrong_switch = wanted == got, bool(got - wanted)
        out.why = "" if out.ok else f"erwartet {sorted(wanted)}, gesendet {sorted(got)}"
        return
    if expect == "local":  # music and timers: local is enough, what they send is not checked here
        out.ok = True
        return
    if out.sent:
        out.wrong_switch = True
        out.why = "hat geschaltet, obwohl nichts zu senden war"
        return
    if expect == "ask":
        out.ok = "?" in out.reply
        out.why = "" if out.ok else "keine Rückfrage"
    elif expect.startswith("say"):
        _, _, needle = expect.partition(":")
        normal = lambda s: s.casefold().replace(",", ".")  # noqa: E731
        out.ok = bool(out.reply) and (not needle or normal(needle) in normal(out.reply))
        out.why = "" if out.ok else f"Antwort ohne „{needle}“"



def _household(house) -> dict[str, str]:
    """What a sentence can leave behind besides a switched device."""
    return {
        "Timer": str(sorted(t["id"] for t in house.timers.list())),
        "Ablauf": str(house.db.all("SELECT id FROM rules")),
        "Liste": str(house.db.all("SELECT * FROM list_items")),
    }


def evaluate(cases: list[Case], structure: str | None = None) -> list[Outcome]:
    from google.genai import types

    from benchmarks.eval_house import build, values
    from jarvis.voice.arbitration import AreaSession
    from jarvis.voice.stt import polish

    house, area, sent = build(structure)
    calls = []

    class Models:
        async def generate_content(self, model, contents, config):
            calls.append(1)
            part = types.Part.from_text(text="Das beantworte ich gern.")
            return types.GenerateContentResponse(candidates=[types.Candidate(content=types.Content(role="model", parts=[part]))])

        async def generate_content_stream(self, model, contents, config):
            calls.append(1)

            async def stream():
                part = types.Part.from_text(text="[Antwort] Das beantworte ich gern.")
                yield types.GenerateContentResponse(candidates=[types.Candidate(
                    content=types.Content(role="model", parts=[part]), finish_reason=types.FinishReason.STOP)])
            return stream()

    class Client:
        models = Models()

    client = Client()
    client.aio = client
    house.brain._genai = lambda: client

    async def run_all() -> list[Outcome]:
        outcomes = []
        session = AreaSession(area.id)
        for case in cases:
            if not case.continues:
                session = AreaSession(area.id)
                if structure is None:  # every conversation starts from the same house state
                    numbers, texts = values()
                    house.miniserver.values.update(numbers)
                    house.miniserver.texts.update(texts)
                for timer in house.timers.list():
                    house.timers.cancel(bereich_id=None, timer_id=timer["id"])
            before_calls, before_sent = len(calls), len(sent)
            before = _household(house)
            started = time.process_time()
            try:
                reply, done = await house.coordinator.handle_text(session, area, polish(case.text), "de", "eval")
            except Exception as exc:  # noqa: BLE001  a crash is a result, not the end of the run
                reply, done = f"FEHLER {type(exc).__name__}: {exc}", []
            ms = (time.process_time() - started) * 1000
            session.last_spoken = reply  # what the loudspeaker does: "Wie bitte?" repeats it
            out = Outcome(case.category, case.expect, case.text, "gemini" if len(calls) > before_calls else "local",
                          reply, list(done), [list(item) for item in sent[before_sent:]], ms,
                          reason=str(session.route.get("reason", "")))
            after = _household(house)
            out.stored = [name for name in after if after[name] != before[name]]
            judge(case, out)
            outcomes.append(out)
        return outcomes

    try:
        return asyncio.run(run_all())
    finally:
        asyncio.run(house.brain.close())


def summary(outcomes: list[Outcome]) -> dict:
    calm = [o for o in outcomes if o.expect == "nichts"]
    home = [o for o in outcomes if o.expect not in {"gemini", "nichts"}]
    open_ = [o for o in outcomes if o.expect == "gemini"]
    local_ms = [o.ms for o in outcomes if o.route == "local"]
    gemini_ms = [o.ms for o in outcomes if o.route == "gemini"]

    def pct(part, whole):
        return round(100.0 * part / whole, 1) if whole else 0.0

    def p95(values):
        return round(sorted(values)[max(0, int(len(values) * 0.95) - 1)], 2) if values else None

    categories = {}
    for o in outcomes:
        row = categories.setdefault(o.category, [0, 0])
        row[0] += o.ok
        row[1] += 1
    return {
        "faelle": len(outcomes),
        "smart_home": len(home),
        "lokal_prozent": pct(sum(o.route == "local" for o in home), len(home)),
        "richtig_prozent": pct(sum(o.ok for o in home), len(home)),
        "falsch_geschaltet": sum(o.wrong_switch for o in outcomes),
        "offene_fragen": len(open_),
        "fehlgeleitet_prozent": pct(sum(o.route == "local" for o in open_), len(open_)),
        "still_prozent": pct(sum(o.ok for o in calm), len(calm)),
        "lokal_ms_mittel": round(statistics.mean(local_ms), 2) if local_ms else None,
        "lokal_ms_p95": p95(local_ms),
        "gemini_pfad_ms_mittel": round(statistics.mean(gemini_ms), 2) if gemini_ms else None,
        "kategorien": {name: f"{ok}/{total}" for name, (ok, total) in sorted(categories.items())},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--cases", type=Path, default=CASES)
    parser.add_argument("--structure", help="eigene LoxAPP3-Struktur statt des Beispielhauses")
    parser.add_argument("--save", type=Path, help="Ergebnisse als JSON speichern")
    parser.add_argument("--quiet", action="store_true", help="nur die Zusammenfassung")
    args = parser.parse_args()
    import logging

    logging.disable(logging.WARNING)
    outcomes = evaluate(load(args.cases), args.structure)
    result = summary(outcomes)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if not args.quiet:
        for o in outcomes:
            if not o.ok:
                print(f"  [{o.category}] {o.text!r} -> {o.route}: {o.why} | {o.reason} | {o.reply[:90]!r}")
    if args.save:
        args.save.write_text(json.dumps({"summary": result, "faelle": [asdict(o) for o in outcomes]},
                                        ensure_ascii=False, indent=1), "utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
