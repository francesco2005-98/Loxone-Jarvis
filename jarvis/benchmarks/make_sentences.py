"""Writes jarvis/voice/sentences.txt: the shapes of sentences the recognition leans on (voice/wording.py).

    cd jarvis
    python -m benchmarks.make_sentences

Sources are the sentences Jarvis is known to understand: tests/routing_cases.tsv, tests/routing_skills.tsv, the house
corpus, the patterns of phrasings.py, the examples of the web page and EXTRA below. tests/routing_holdout.tsv is left out on purpose, it measures
the recognition (stt_eval.py). Names of the example house become slots, the real names are filled in at run time.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from benchmarks.house_corpus import build_cases
from benchmarks.phrasings import variants
from benchmarks.routing_eval import load
from jarvis.brain.saying import room_phrase
from jarvis.examples import TOPICS
from jarvis.voice.wording import SHAPES, plain

HERE = Path(__file__).resolve().parent
ROOMS = "wohnzimmer küche esszimmer bad büro flur schlafzimmer kinderzimmer garage terrasse garten".split()
DEVICES = ("stehlampe", "pendelleuchte", "schreibtischlampe", "arbeitsplatte", "gartenstrahler", "nachttisch links", "nachttisch rechts", "kaffeemaschine")
_NUMBER = (r"(?:null|eins?|eine|zwei|drei|vier|fünf|sechs|sieben|acht|neun|zehn|elf|zwölf|\w+zehn|\w*zwanzig|\w*dreißig|\w*vierzig|\w*fünfzig|"
           r"\w*sechzig|\w*siebzig|\w*achtzig|\w*neunzig|hundert)")

# Everyday sentences worth knowing beyond the test material.
EXTRA = """
licht an | licht aus | mach licht | mach das licht an | mach das licht aus | mach mal das licht an | mach bitte das licht aus
licht {in} an | licht {in} aus | mach das licht {in} an | mach das licht {in} aus | mach {in} das licht an | mach {in} das licht aus
schalte das licht {in} ein | schalte das licht {in} aus | schalt das licht {in} an | schalt das licht {in} aus
{stem}licht an | {stem}licht aus | {stem}licht ein | {room} licht an | {room} licht aus | {in} licht an | {in} licht aus
kannst du {in} das licht anmachen | kannst du {in} das licht ausmachen | kannst du das licht {in} anmachen | kannst du das licht {in} ausmachen
licht auf {percent} prozent | licht {in} auf {percent} prozent | dimm das licht auf {percent} prozent | dimm das licht {in} auf {percent} prozent
{stem}licht auf {percent} prozent | mach das licht heller | mach das licht dunkler | heller | dunkler | noch heller | noch dunkler
viel heller | viel dunkler | etwas heller | etwas dunkler | ein bisschen heller | ein bisschen dunkler | mach es heller | mach es dunkler
{device} an | {device} aus | mach die {device} an | mach die {device} aus | mach den {device} an | mach den {device} aus | mach das {device} an
schalte die {device} ein | schalte die {device} aus | schalte den {device} ein | schalte den {device} aus | {device} auf {percent} prozent
rollos hoch | rollos runter | rollladen hoch | rollladen runter | jalousie hoch | jalousie runter | jalousien hoch | jalousien runter
rollo {in} hoch | rollo {in} runter | rollos {in} hoch | rollos {in} runter | rollladen {in} hoch | rollladen {in} runter
rollo {in} auf | rollo {in} zu | rollos {in} zu | jalousie {in} auf | jalousie {in} zu | jalousie {in} hoch | jalousie {in} runter
fahr die rollos {in} hoch | fahr die rollos {in} runter | mach die rollos {in} zu | mach die rollos {in} auf | mach das rollo {in} zu
fahr die jalousien {in} hoch | fahr die jalousien {in} runter | rollo {in} auf {percent} prozent | jalousie {in} auf {percent} prozent
alle rollos hoch | alle rollos runter | alle lichter aus | alle lichter an | mach alle lichter aus | mach überall das licht aus
{cover} hoch | {cover} runter | {cover} auf | {cover} zu | {cover} auf {percent} prozent | stopp | stopp die rollos
heizung {in} auf {degrees} grad | stell die heizung {in} auf {degrees} grad | {room} auf {degrees} grad | mach es {in} wärmer | mach es {in} kälter
{opening} auf | {opening} zu | mach das {opening} auf | mach das {opening} zu | öffne das {opening} | schließ das {opening} | ist das {opening} zu | ist das {opening} offen
stimmung {mood} | stimmung {mood} {in} | szene {mood} | szene {mood} {in} | aktiviere {mood} | aktiviere {mood} {in}
wie warm ist es | wie warm ist es {in} | wie kalt ist es draußen | wie warm ist es draußen | ist {in} noch licht an | brennt {in} licht
wie spät ist es | wie viel uhr ist es | welcher tag ist heute | welches datum haben wir
timer auf {count} minuten | stell einen timer auf {count} minuten | timer {count} minuten | stell den wecker auf {hour} uhr | wecker auf {hour} uhr
weck mich um {hour} uhr | weck mich morgen um {hour} uhr | erinnere mich in {count} minuten an | erinnere mich um {hour} uhr an
mach das licht in {count} minuten aus | mach in {count} minuten das licht aus | mach um {hour} uhr das licht {in} aus | mach um {hour} uhr das licht {in} an
musik an | musik aus | spiel musik | mach die musik lauter | mach die musik leiser | lauter | leiser | pause | weiter | nächstes lied
ja | ja bitte | nein | nein danke | danke | abbrechen | mach das rückgängig | guten morgen | gute nacht | hallo
"""


def shape(text: str) -> str:
    said = " ".join(re.sub(r"^jarvis\b", "", plain(text)).split())
    for room in ROOMS:
        said = re.sub(rf"\b{re.escape(room_phrase(room.capitalize()).lower())}\b", "{in}", said)
        said = re.sub(rf"\b{room}n?(?=licht|lampe|rollo|rollladen|jalousie|raffstore|heizung|fenster|tür|temperatur)", "{stem}", said)
        said = re.sub(rf"\b{room}\b", "{room}", said)
    for device in DEVICES:
        said = re.sub(rf"\b{device}\b", "{device}", said)
    said = re.sub(rf"\b{_NUMBER} prozent\b", "{percent} prozent", said)
    said = re.sub(r"\b(?:fünfzehn|sechzehn|siebzehn|achtzehn|neunzehn|\w*zwanzig) grad\b", "{degrees} grad", said)
    said = re.sub(rf"\b(?!ein|eine){_NUMBER} (?=minuten|stunden|sekunden|tagen?\b)", "{count} ", said)
    said = re.sub(rf"\bum {_NUMBER}\b", "um {hour}", said)
    return re.sub(r"\b(stimmung|szene) (?:kino|lesen|gemütlich|kochen|essen|nacht|hell)\b", r"\1 {mood}", said)


def main() -> int:
    tests = HERE.parent / "tests"
    said = [c.text for name in ("routing_cases.tsv", "routing_skills.tsv") for c in load(tests / name) if c.expect != "gemini" and c.category != "stt"]
    garbled = re.compile(r"verh|hör|stt|erkenn", re.I)
    said += [c.text for c in build_cases() if c.expect != "gemini" and not garbled.search(c.category)]
    said += [re.sub(r"\{\w+\}", "im Wohnzimmer", s) for topic in TOPICS if not topic.gemini for s in topic.sentences]
    said += [text for text in (case.text for _, _, case, _ in variants(each=14, seed=1))]
    shapes = {shape(s) for s in said} | {s.strip() for line in EXTRA.splitlines() for s in line.split("|")}
    lines = sorted(s for s in shapes if s)
    SHAPES.write_text("# Written by benchmarks/make_sentences.py. Shapes of sentences, see voice/wording.py.\n" + "\n".join(lines) + "\n", encoding="utf-8")
    print(len(lines), "Satzformen")
    return 0


if __name__ == "__main__":
    sys.exit(main())
