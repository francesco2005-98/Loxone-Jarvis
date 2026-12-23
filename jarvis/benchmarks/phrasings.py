"""How people say things at home, written down as patterns and spoken out in thousands of variants.

    cd jarvis
    python -m benchmarks.phrasings            # which variants does Jarvis not handle as meant?
    python -m benchmarks.phrasings --all      # every miss, not only a few per pattern

Each pattern carries what must happen, from the table of the example house, not from the code. The patterns also feed
the recognition (make_sentences.py). (a|b) is a choice, [a] may be left out, {in} a room: "in der Küche".
"""

from __future__ import annotations

import argparse
import collections
import logging
import random
import re
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from benchmarks.house_corpus import BLINDS, HEATED, LEVELS, ROOMS
from benchmarks.routing_eval import Case, evaluate

PLEASE = "[bitte|mal|mal bitte|bitte mal|doch mal|mal eben|mal kurz|jetzt]"
ASK = "(kannst du|könntest du|würdest du|kannst du bitte|könntest du bitte)"
NUM = {10: "zehn", 20: "zwanzig", 25: "fünfundzwanzig", 30: "dreißig", 40: "vierzig", 50: "fünfzig", 60: "sechzig", 70: "siebzig", 75: "fünfundsiebzig", 80: "achtzig"}
DEG = {18: "achtzehn", 19: "neunzehn", 20: "zwanzig", 21: "einundzwanzig", 22: "zweiundzwanzig", 23: "dreiundzwanzig"}

# what must happen -> how it is said. {in}/{stem}: a room with a light, a blind or a heating, depending on the group.
PATTERNS: dict[str, list[str]] = {
    "light on": [
        f"(mach|schalt|schalte|knips|dreh) {PLEASE} das licht {{in}} (an|ein)", f"(mach|schalt|schalte) {PLEASE} {{in}} {PLEASE} (das licht|die beleuchtung|die lampen) (an|ein)",
        "(mach|schalte) {in} licht", "mach {in} hell", f"{ASK} {{in}} [mal] [das] licht (anmachen|einschalten|anschalten)", f"{ASK} das licht {{in}} [bitte] (anmachen|einschalten|anschalten)",
        "(ich brauche|ich hätte gern|ich möchte|ich will|wir brauchen) {in} [mehr] licht", "{in} [bitte] licht an", "licht {in} [bitte] (an|ein|anmachen|einschalten)",
        "{stem}licht [bitte] (an|ein|einschalten|anmachen)", "(mach|schalte) das {stem}licht (an|ein)", "{in} ist es [viel zu|so|zu] (dunkel|finster)",
        "das licht {in} soll an", "das licht {in} [bitte] einschalten", "ich sehe {in} nichts", "{in} (sieht man|sehe ich) [ja] nichts", "lass {in} das licht an(|gehen)",
    ],
    "light off": [
        f"(mach|schalt|schalte|knips|dreh) {PLEASE} das licht {{in}} [wieder] aus", f"(mach|schalt|schalte) {PLEASE} {{in}} {PLEASE} (das licht|die beleuchtung|die lampen) [wieder] aus",
        f"{ASK} {{in}} [mal] das licht (ausmachen|ausschalten)", f"{ASK} das licht {{in}} [bitte] [wieder] (ausmachen|ausschalten)", "{in} [bitte] licht aus",
        "licht {in} [bitte] (aus|ausmachen|ausschalten)", "{stem}licht [bitte] (aus|ausschalten|ausmachen)", "(mach|schalte) das {stem}licht aus",
        "{in} [brauchen wir|brauche ich] kein licht mehr", "das licht {in} (kann|darf|soll) aus", "das licht {in} (kann|darf) [jetzt] ausgehen", "mach {in} [bitte] (dunkel|finster)",
        "das licht {in} brennt noch mach [es|das] [bitte] aus", "{in} kann das licht aus", "{in} bitte alles licht aus", "lösch das licht {in}",
    ],
    "light percent": [
        f"(dimm|dimme|stell|stelle|mach|setz|regel) {PLEASE} das licht {{in}} auf {{percent}} prozent", "(dimm|dimme) {in} [bitte] das licht auf {percent} prozent",
        "licht {in} [bitte] auf {percent} prozent [dimmen|stellen]", "{stem}licht [bitte] auf {percent} prozent", f"{ASK} das licht {{in}} auf {{percent}} prozent (dimmen|stellen|machen)",
        "das licht {in} (soll|bitte) auf {percent} prozent", "{in} [das] licht auf {percent} prozent", "{in} reichen {percent} prozent licht",
    ],
    "all off": ["(mach|schalte) [bitte] überall das licht aus", "überall [bitte] [das] licht aus", "(mach|schalte) im ganzen haus (das licht|alle lichter|die lichter) aus", "das licht im ganzen haus [bitte] aus",
                f"{ASK} (überall das licht|im ganzen haus das licht) (ausmachen|ausschalten)", "alle lichter im [ganzen] haus [bitte] aus"],
    "blind down": [
        f"(fahr|fahre|mach|lass) {PLEASE} (die rollos|die rollläden|die jalousien|das rollo|den rollladen) {{in}} (runter|herunter|nach unten)", f"(mach|schließ|schließe) {PLEASE} (die rollos|die rollläden|die jalousien) {{in}} zu",
        "(rollos|rollläden|jalousien|rollo|jalousie) {in} [bitte] (runter|zu|schließen|runterfahren|zumachen)", "{in} [bitte] [die] (rollos|jalousien|rollläden) (runter|zu)",
        f"{ASK} {{in}} (die rollos|die jalousien|die rollläden) (runterfahren|zumachen|schließen|runterlassen|herunterfahren)", f"{ASK} (die rollos|die jalousien) {{in}} [bitte] (runterfahren|zumachen|schließen)",
        "{in} blendet die sonne", "{in} (blendet|scheint) die sonne mach die rollos runter", "(schließ|schließe) [bitte] {in} (die rollos|die jalousien|die rollläden)", "(die rollos|die jalousien) {in} (sollen|können|müssen) (runter|zu)",
        "(mach|fahr) {in} [bitte] (die rollos|die rollläden|die jalousien) (runter|zu)", "{in} verdunkeln", "zieh {in} [bitte] die rollos (runter|zu)",
    ],
    "blind up": [
        f"(fahr|fahre|mach|zieh) {PLEASE} (die rollos|die rollläden|die jalousien|das rollo|den rollladen) {{in}} (hoch|rauf|nach oben)", f"(mach|öffne) {PLEASE} (die rollos|die rollläden|die jalousien) {{in}} auf",
        "(rollos|rollläden|jalousien|rollo|jalousie) {in} [bitte] (hoch|auf|öffnen|hochfahren|aufmachen)", "{in} [bitte] [die] (rollos|jalousien|rollläden) (hoch|auf)",
        f"{ASK} {{in}} (die rollos|die jalousien|die rollläden) (hochfahren|aufmachen|öffnen|hochziehen)", "(öffne) [bitte] {in} (die rollos|die jalousien|die rollläden)",
        "(die rollos|die jalousien) {in} (sollen|können|dürfen) [wieder] (hoch|auf)", "(mach|fahr) {in} [bitte] (die rollos|die rollläden|die jalousien) [wieder] (hoch|auf)",
    ],
    "blind percent": ["(rollos|jalousien|rollo) {in} [bitte] auf {percent} prozent", f"(fahr|stell|mach) {PLEASE} (die rollos|die jalousien) {{in}} auf {{percent}} prozent", "{in} (die rollos|die jalousien) auf {percent} prozent"],
    "heat": [
        f"(stell|stelle|dreh|mach|setz) {PLEASE} die heizung {{in}} auf {{degrees}} grad", "(heizung|temperatur) {in} [bitte] auf {degrees} grad [stellen]", "{in} [bitte] [die] (heizung|temperatur) auf {degrees} grad",
        "(heiz|heize) {in} [bitte] auf {degrees} grad", "{in} [bitte] {degrees} grad", "(mach|stell) {in} [bitte] {degrees} grad", "{in} soll es {degrees} grad (haben|sein|warm sein|warm werden)",
        "ich (möchte|will|hätte gern) {in} {degrees} grad", f"{ASK} [die heizung] {{in}} auf {{degrees}} grad (stellen|heizen)", "{room} [bitte] auf {degrees} grad",
    ],
    "warmer": ["(mach|mache) [es] {in} [bitte] [etwas|ein bisschen|ein wenig] wärmer", "{in} [bitte] [etwas|ein bisschen] wärmer", "{in} ist es [mir] [zu|viel zu|so] kalt", "(mir ist|uns ist) {in} [zu] kalt", "dreh [bitte] die heizung {in} [etwas|ein bisschen] (hoch|höher|auf)",
               "(ich friere|wir frieren) {in}", "{in} könnte es [etwas|ein bisschen] wärmer sein"],
    "cooler": ["(mach|mache) [es] {in} [bitte] [etwas|ein bisschen|ein wenig] kälter", "{in} ist es [mir] [zu|viel zu|so] (warm|heiß)", "(mir ist|uns ist) {in} zu (warm|heiß)", "dreh [bitte] die heizung {in} [etwas|ein bisschen] (runter|herunter|zurück)", "ich schwitze {in}"],
    "ask light": ["(ist|brennt) {in} [noch|eigentlich noch] [das] licht [an]", "ist das licht {in} [noch|schon] (an|aus)", "habe ich {in} das licht (angelassen|ausgemacht)", "brennt [irgendwo|{in}] noch licht", "wo (ist|brennt) [überall] noch licht [an]", "welche (lichter|lampen) sind [noch|gerade] an",
                  "(schau|guck) mal ob {in} [das] licht (an ist|brennt)"],
    "ask heat": ["wie (warm|kalt) ist es [gerade|jetzt] {in}", "wie (warm|kalt) ist es {in} [gerade|jetzt]", "wie viel grad (sind es|hat es|haben wir) {in}", "(welche|was für eine) temperatur (hat es|haben wir|ist) {in}", "was ist die temperatur {in}", "auf wie viel grad (steht|ist) die heizung {in}",
                 "wie ist die temperatur {in}", "sag mir [mal] wie warm es {in} ist"],
    "ask blind": ["sind (die rollos|die jalousien|die rollläden) {in} [noch] (oben|unten|offen|zu|geschlossen)", "ist das rollo {in} [noch] (oben|unten|offen|zu)", "welche rollos sind [noch] (oben|unten|offen)", "wie stehen die rollos {in}"],
    "say": [
        "(wie spät ist es|wie viel uhr ist es|wie viel uhr haben wir|sag mir die uhrzeit|was ist die uhrzeit) [gerade|jetzt|bitte]", "(welchen tag haben wir|welcher tag ist|was für ein tag ist|welches datum haben wir|der wievielte ist) heute",
        "(sind|stehen) [noch|irgendwo] (fenster|die fenster) [im haus|irgendwo] offen", "welche fenster sind [noch|gerade] (offen|auf|gekippt)", "sind alle fenster (zu|geschlossen)", "ist das garagentor [noch] (offen|zu|auf|geschlossen)", "habe ich das garagentor (zugemacht|offen gelassen)",
        "was steht auf der einkaufsliste", "lies [mir] [bitte] die einkaufsliste vor", "was (muss|müssen) (ich|wir) [noch] einkaufen", "(welche|was für) timer (laufen|habe ich) [gerade]", "wie lange (läuft|dauert|geht) der timer noch",
        "welche wecker (sind gestellt|habe ich)", "wie viel strom (verbrauchen wir|brauchen wir|verbraucht das haus) [gerade|im moment]", "wie lange noch bis (weihnachten|silvester|ostern)", "(was kannst du|was kannst du alles)",
        "wie viele tage [sind es] [noch] bis weihnachten", "was ist {percent} plus {degrees}", "was sind {percent} prozent von zweihundert",
    ],
    "local": [
        "(stell|stelle|mach|setz|starte) [mir] [bitte] einen timer (auf|für|über) {count} minuten", "[einen] timer [auf|für|über] {count} minuten [bitte]", "(weck|wecke) mich [bitte] [morgen] [früh] um {hour} [uhr]", "(stell|stelle) [mir] [bitte] [den|einen] wecker auf {hour} uhr",
        "erinnere mich [bitte] in {count} minuten an (die wäsche|den kuchen|das essen|die pizza)", "erinnere mich [bitte] [morgen] um {hour} uhr (an die wäsche|daran den müll rauszubringen|an den termin)", "sag mir [bitte] in {count} minuten bescheid",
        "(setz|schreib|pack|tu) [bitte] [noch] (milch|butter|brot|eier|käse|kaffee|äpfel|toilettenpapier|nudeln|tomaten) auf die (einkaufsliste|liste)", "(milch|butter|brot|eier|kaffee) auf die einkaufsliste", "wir brauchen [noch] (milch|butter|brot|eier|kaffee)",
        "(streich|nimm|lösch) [bitte] (die milch|die butter|das brot) von der (einkaufsliste|liste)", "(stopp|stoppe|lösch|beende) [bitte] (den timer|alle timer|den wecker)", "(mach|schalte) [bitte] [die] musik (an|aus|lauter|leiser)", "spiel [bitte] [etwas|ein bisschen|mal] musik",
        "(etwas|ein bisschen|bitte|viel|noch) (lauter|leiser)", "(nächstes|nächster) (lied|titel|song)", "(stopp|pausiere|stoppe) [bitte] die musik", "musik (an|aus|weiter|stopp|lauter|leiser)",
    ],
    "two": ["(mach|schalte) das licht {in} aus und [mach] die rollos {in2} (runter|zu)", "licht {in} aus und rollos {in2} runter", "(mach|fahr) die rollos {in2} runter und [mach] das licht {in} aus", "{in} licht aus und {in2} rollos runter"],
}
LIT = [r for r in ROOMS]
ALL_OFF = "do:" + ";".join(f"{name}: off" for name in (*(f"Lichtsteuerung {r}" for r in ROOMS), "Außenlicht Terrasse", "Gartenstrahler"))
_BLIND_ROOMS, _HEAT_ROOMS = list(BLINDS), list(HEATED)


def speak(pattern: str, dice: random.Random) -> str:
    """One way through a pattern. The slots stay."""
    while (m := re.search(r"\[([^\[\]()]*)\]|\(([^\[\]()]*)\)", pattern)):
        ways = (m[1] if m[1] is not None else m[2]).split("|")
        said = dice.choice(ways) if m[1] is None or dice.random() < 0.4 else ""
        pattern = pattern[: m.start()] + said + pattern[m.end():]
    return " ".join(pattern.split())


def _blinds(room: str, order: str) -> str:
    return "do:" + ";".join(f"{name}: {order}" for name in BLINDS.get(room, ()))


def expected(kind: str, said: str, room: str, room2: str, number: int, degrees: int) -> str:
    warm = HEATED.get(room, 0.0)
    match kind:
        case "light on" | "light off":
            brighter = re.search(r"mehr licht|zu (?:dunkel|finster)", said) and LEVELS.get(room)
            return f"do:Lichtsteuerung {room}: {f'dim {brighter + 15}' if brighter else kind[6:]}"
        case "light percent":
            return f"do:Lichtsteuerung {room}: dim {number}"
        case "blind down" | "blind up":
            return _blinds(room, "shade" if said.endswith("sonne") else kind[6:])
        case "blind percent":
            return _blinds(room, f"position {number}")
        case "two":
            return f"do:Lichtsteuerung {room}: off;" + _blinds(room2, "down")[3:]
        case "heat":
            return f"do:Raumregler {room}: temperature {degrees}"
        case "warmer" | "cooler":
            step = 0.5 if re.search(r"etwas|bisschen|wenig", said) else 1
            return f"do:Raumregler {room}: temperature {warm + (step if kind == 'warmer' else -step):g}"
        case "all off":
            return ALL_OFF
    return "local" if kind == "local" else "say"


def variants(each: int = 12, seed: int = 7) -> list[tuple[str, str, Case, str]]:
    """(kind, pattern, case, shape) for a sample of every pattern."""
    dice = random.Random(seed)
    out, seen = [], set()
    for kind, patterns in PATTERNS.items():
        rooms = _BLIND_ROOMS if kind.startswith(("blind", "ask blind")) else _HEAT_ROOMS if kind in ("heat", "warmer", "cooler", "ask heat") else LIT
        for pattern in patterns:
            for _ in range(each):
                shape = speak(pattern, dice)
                room, room2, number, degrees = dice.choice(rooms), dice.choice(_BLIND_ROOMS), dice.choice(list(NUM)), dice.choice(list(DEG))
                said = shape.replace("{in2}", ROOMS[room2][0]).replace("{in}", ROOMS[room][0]).replace("{room}", room).replace("{stem}", ROOMS[room][1])
                said = said.replace("{percent}", NUM[number]).replace("{degrees}", DEG[degrees]).replace("{count}", dice.choice(("fünf", "zehn", "zwölf", "zwanzig"))).replace("{hour}", dice.choice(("sechs", "sieben", "acht")))
                if said not in seen:
                    seen.add(said)
                    out.append((kind, pattern, Case(kind, expected(kind, said, room, room2, number, degrees), said[0].upper() + said[1:]), shape.replace("{in2}", "{in}")))
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--each", type=int, default=12)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--all", action="store_true")
    args = parser.parse_args()
    logging.disable(logging.WARNING)
    said = variants(args.each, args.seed)
    outcomes = evaluate([case for _, _, case, _ in said])
    misses = collections.defaultdict(list)
    for (kind, pattern, _, _), out in zip(said, outcomes, strict=True):
        if not out.ok:
            misses[kind, pattern].append(out)
    for (kind, pattern), found in misses.items():
        print(f"\n[{kind}] {pattern}")
        for out in found if args.all else found[:3]:
            print(f"   {'FALSCH ' if out.wrong_switch else ''}{out.text}  ->  {out.done or out.reply}"[:230])
    wrong = sum(o.wrong_switch for o in outcomes)
    print(f"\n{len(said)} Sätze, {100 * sum(o.ok for o in outcomes) / len(said):.1f} % wie gemeint, {wrong} Fehlschaltungen")
    return 0


if __name__ == "__main__":
    sys.exit(main())
