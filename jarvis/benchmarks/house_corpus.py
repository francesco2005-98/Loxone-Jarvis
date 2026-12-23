"""A systematic corpus of house sentences, each with an expectation derived from the parts, not from the code.

Rooms, devices, numbers, word order, politeness, compounds, negation, several orders, follow-ups and what the
recognition typically gets wrong are combined; the expected devices come from the table of the example house below.

    cd jarvis
    python -m benchmarks.house_corpus             # summary and every miss
    python -m benchmarks.house_corpus --replies   # every distinct local reply, to read them
"""

from __future__ import annotations

import argparse
import collections
import json
import logging
import re
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from benchmarks.routing_eval import Case, evaluate, summary

# Spoken place, compound stem and the devices of the example house in benchmarks/eval_house.py.
ROOMS = {
    "Wohnzimmer": ("im Wohnzimmer", "Wohnzimmer"), "Küche": ("in der Küche", "Küchen"), "Esszimmer": ("im Esszimmer", "Esszimmer"),
    "Bad": ("im Bad", "Bad"), "Büro": ("im Büro", "Büro"), "Flur": ("im Flur", "Flur"),
    "Schlafzimmer": ("im Schlafzimmer", "Schlafzimmer"), "Kinderzimmer": ("im Kinderzimmer", "Kinderzimmer"),
}
BLINDS = {
    "Wohnzimmer": ("Jalousie Wohnzimmer Süd", "Jalousie Wohnzimmer West"), "Küche": ("Raffstore Küche",),
    "Schlafzimmer": ("Rollladen Schlafzimmer",), "Kinderzimmer": ("Rollladen Kinderzimmer",), "Büro": ("Raffstore Büro",),
}
HEATED = {"Wohnzimmer": 21.5, "Bad": 23.0, "Schlafzimmer": 18.0, "Büro": 21.0, "Kinderzimmer": 20.5}
LEVELS = {"Küche": 60, "Esszimmer": 40, "Büro": 30}
NAMED = {
    "Stehlampe": ("die Stehlampe", "Wohnzimmer"), "Pendelleuchte": ("die Pendelleuchte", "Esszimmer"),
    "Schreibtischlampe": ("die Schreibtischlampe", "Büro"), "Arbeitsplatte": ("die Arbeitsplatte", "Küche"),
    "Gartenstrahler": ("den Gartenstrahler", None), "Nachttisch links": ("den Nachttisch links", "Schlafzimmer"),
}
NUMBERS = {20: "zwanzig", 35: "fünfunddreißig", 70: "siebzig"}


def light(room: str, order: str) -> str:
    return f"do:Lichtsteuerung {room}: {order}"


def blinds(room: str, order: str) -> str:
    return "do:" + ";".join(f"{name}: {order}" for name in BLINDS[room])


def _heard(text: str) -> list[str]:
    """What the recognition makes of it: no capitals, no umlauts, no first word, an extra full stop."""
    plain = text.translate(str.maketrans({"ü": "u", "ö": "o", "ä": "a", "Ü": "U", "Ö": "O"}))
    out = [text.lower(), text + "."]
    if plain != text:
        out.append(plain)
    first, _, rest = text.partition(" ")
    if first in {"Mach", "Schalte", "Fahr", "Stell"}:
        out.append(rest[:1].upper() + rest[1:])
    return out


def lights() -> list[Case]:
    cases = []
    add = lambda expect, text, kind="licht": cases.append(Case(kind, expect, text))  # noqa: E731
    for room, (at, stem) in ROOMS.items():
        for order, word, verb in (("on", "an", "anmachen"), ("off", "aus", "ausschalten")):
            want = light(room, order)
            plain = [f"Mach das Licht {at} {word}", f"Schalte das Licht {at} {word if word == 'aus' else 'ein'}",
                     f"Mach {at} das Licht {word}", f"{stem}licht {word}", f"Licht {at} {word}"]
            for text in plain:
                add(want, text)
                for heard in _heard(text):
                    add(want, heard, "verhört")
            for text in (f"Könntest du bitte das Licht {at} {verb}", f"Kannst du mal {at} das Licht {verb}?",
                         f"Würdest du bitte das {stem}licht {verb}?", f"Ich möchte, dass du das Licht {at} {word}machst",
                         f"Sei so gut und mach das Licht {at} {word}", f"Das Licht {at} bitte {verb}", f"{at[:1].upper() + at[1:]} Licht {word}",
                         f"Bitte {at} das Licht {verb}", f"Jarvis, mach bitte das Licht {at} {word}, danke",
                         f"Mach bitte mal schnell das Licht {at} {word}", f"Die Beleuchtung {at} {word}",
                         f"Alle Lichter {at} {word}", f"Mach alle Lampen {at} {word}", f"Tu mir einen Gefallen und mach das Licht {at} {word}",
                         f"Das Licht {at} soll {word}gehen", f"Das Licht {at} kann {word}", f"Machst du bitte das Licht {at} {word}?",
                         f"Äh, mach das Licht {at} {word}", f"Mach das Licht {word} {at}"):
                add(want, text, "höflich")
            for text in (f"Mach das Licht {at} nicht {word}", f"Bitte nicht das Licht {at} {verb}", f"Das Licht {at} soll nicht {word}gehen",
                         f"Lass das Licht {at} {'aus' if word == 'an' else 'an'}"):
                add("say", text, "verneint")
        for value, spoken in NUMBERS.items():
            for text in (f"Dimm das Licht {at} auf {value} Prozent", f"Licht {at} auf {spoken} Prozent", f"Mach das Licht {at} auf {value}%",
                         f"{stem}licht auf {value} Prozent", f"Stell das Licht {at} auf {spoken} Prozent", f"Kannst du das Licht {at} auf {spoken} Prozent dimmen?",
                         f"Mach {at} das Licht auf {value} Prozent", f"Das Licht {at} auf {value} Prozent dimmen"):
                add(light(room, f"dim {value}"), text, "dimmen")
        if level := LEVELS.get(room):
            for text, step in ((f"Mach das Licht {at} heller", 15), (f"{at[:1].upper() + at[1:]} etwas heller", 15), (f"Mach es {at} dunkler", -15),
                               (f"Mehr Licht {at}", 15), (f"{at[:1].upper() + at[1:]} ist es zu dunkel", 15), (f"Es ist zu hell {at}", -15),
                               (f"Licht {at} um 20 Prozent heller", 20), (f"Mach das Licht {at} viel heller", 40)):
                add(light(room, f"dim {max(5, min(100, level + step))}"), text, "dimmen")
    for name, (acc, room) in NAMED.items():
        at = f" {ROOMS[room][0]}" if room else ""
        for order, word, verb in (("on", "an", "einschalten"), ("off", "aus", "ausmachen")):
            for text in (f"{name} {word}", f"Mach {acc} {word}", f"Schalte {acc}{at} {'ein' if word == 'an' else word}", f"Kannst du bitte {acc} {verb}?",
                         f"Mach bitte {acc} {word}", f"{name} bitte {word}", f"{name.lower()} {word}", f"Bitte {acc}{at} {verb}"):
                add(f"do:{name}: {order}", text, "gerät")
            add("say", f"Mach {acc} nicht {word}", "verneint")
    return cases


def shades() -> list[Case]:
    cases = []
    add = lambda expect, text, kind="beschattung": cases.append(Case(kind, expect, text))  # noqa: E731
    for room in BLINDS:
        at, stem = ROOMS[room]
        for order, words, verb in (("up", ("hoch", "rauf"), "hochfahren"), ("down", ("runter", "zu", "herunter"), "runterlassen")):
            for noun in ("Rollos", "Jalousien", "Rollläden", "Raffstores", "das Rollo", "die Jalousie", "den Rollladen"):
                bare = noun.split()[-1]
                acc = noun if " " in noun else f"die {noun}"
                add(blinds(room, order), f"Fahr {acc} {at} {words[0]}")
                add(blinds(room, order), f"{bare} {at} {words[-1]}")
                add(blinds(room, order), f"Mach {at} {acc} {words[1]}")
                add(blinds(room, order), f"Kannst du {acc} {at} {verb}?")
            for text in (f"{stem}rollo {words[0]}", f"Lass {at} die Rollos {words[-1]}", f"Zieh die Rollos {at} {words[0]}"):
                add(blinds(room, order), text)
                for heard in _heard(text):
                    add(blinds(room, order), heard, "verhört")
            add("say", f"Fahr die Rollos {at} nicht {words[0]}", "verneint")
        for value, spoken in NUMBERS.items():
            for text in (f"Fahr die Rollos {at} auf {value} Prozent", f"Rollo {at} auf {spoken} Prozent", f"Stell die Jalousie {at} auf {value}%"):
                add(blinds(room, f"position {value}"), text)
        for text in (f"Rollos {at} halb zu", f"Mach die Rollos {at} halb runter", f"Fahr die Jalousien {at} auf die Hälfte", f"{stem}rollo auf halb"):
            add(blinds(room, "position 50"), text)
        for text in (f"Stopp die Rollos {at}", f"Halt die Rollos {at} an", f"Rollos {at} stopp", f"Rollo {at} anhalten"):
            add(blinds(room, "stop"), text)
    return cases


def heating() -> list[Case]:
    cases = []
    add = lambda expect, text, kind="heizung": cases.append(Case(kind, expect, text))  # noqa: E731
    for room, target in HEATED.items():
        at, stem = ROOMS[room]
        name = f"do:Raumregler {room}: temperature"
        front = at[:1].upper() + at[1:]
        for value, spoken in ((19, "neunzehn"), (22, "zweiundzwanzig"), (21.5, "einundzwanzig Komma fünf")):
            number = f"{value:g}".replace(".", ",")
            for text in (f"Stell die Heizung {at} auf {number} Grad", f"Heizung {at} auf {spoken} Grad", f"{front} {number} Grad", f"Mach {at} die Heizung auf {number} Grad",
                         f"{stem}heizung auf {number} Grad", f"Dreh die Heizung {at} auf {spoken} Grad", f"Temperatur {at} auf {number} Grad", f"Kannst du die Heizung {at} auf {number} Grad stellen?",
                         f"Heiz {at} auf {spoken} Grad", f"{front} bitte {number} Grad"):
                add(f"{name} {value:g}", text)
        for text, step in ((f"Mach es {at} wärmer", 1), (f"{front} ein Grad wärmer", 1), (f"{front} zwei Grad kälter", -2), (f"Heizung {at} höher", 1),
                           (f"Dreh die Heizung {at} runter", -1), (f"Mach die Heizung {at} um 2 Grad wärmer", 2), (f"Stell die Heizung {at} drei Grad höher", 3),
                           (f"Mir ist kalt {at}", 1), (f"{front} ist es zu kalt", 1), (f"{front} ist es zu warm", -1), (f"Es ist zu kalt {at}", 1)):
            add(f"{name} {target + step:g}", text)
        for text in (f"Heizung {at} auf Automatik", f"Stell die Heizung {at} auf Automatik"):
            add(f"do:Raumregler {room}: mode 0", text)
        add("say", f"Stell die Heizung {at} nicht höher", "verneint")
    return cases


def questions() -> list[Case]:
    cases = []
    add = lambda expect, text, kind="frage": cases.append(Case(kind, expect, text))  # noqa: E731
    warm = {"Wohnzimmer": "21,4", "Bad": "22,8", "Schlafzimmer": "18,6", "Büro": "20,9", "Kinderzimmer": "20,2"}
    for room, (at, _stem) in ROOMS.items():
        lit = "Licht" if room in LEVELS else "aus"
        for text in (f"Ist das Licht {at} an?", f"Ist {at} das Licht an?", f"Brennt {at} Licht?", f"Ist {at} noch Licht an?", f"ist das licht {at.lower()} noch an",
                     f"Habe ich das Licht {at} angelassen?", f"Ist das Licht {at} aus?", f"Leuchtet {at} noch was?"):
            add(f"say:{lit}", text)
        if room in warm:
            for text in (f"Wie warm ist es {at}?", f"Welche Temperatur haben wir {at}?", f"Wie viel Grad hat es {at}?", f"Wie kalt ist es {at}", f"Temperatur {at}?",
                         f"Wie ist die Temperatur {at}?", f"Wie viel Grad sind es {at}?", f"Sag mir die Temperatur {at}"):
                add(f"say:{warm[room]}", text)
            for text in (f"Auf wie viel Grad steht die Heizung {at}?", f"Wie ist die Heizung {at} eingestellt?", f"Ist die Heizung {at} an?"):
                add(f"say:{HEATED[room]:g}", text)
        if room in BLINDS:
            for text in (f"Sind die Rollos {at} unten?", f"Sind die Rollos {at} oben?", f"Ist das Rollo {at} zu?", f"Wie weit sind die Rollos {at} zu?"):
                add("say:" + BLINDS[room][0].split()[0], text)
    for text, needle in (("Ist das Garagentor offen?", "Garagentor"), ("Ist die Garage zu?", "Garagentor"), ("Steht das Hoftor offen?", "Hoftor"), ("Ist das Hoftor noch auf?", "Hoftor"),
                         ("Ist die Alarmanlage an?", "Alarmanlage"), ("Sind alle Fenster zu?", "offen"), ("Welche Fenster stehen offen?", "Dachfenster"),
                         ("Ist im Bad ein Fenster offen?", "Dachfenster"), ("Ist das Fenster im Bad zu?", "Dachfenster"), ("Wie warm ist es draußen?", "4,5"),
                         ("Was ist die Außentemperatur?", "4,5"), ("Wie viel Strom verbrauchen wir gerade?", "1,82"), ("Wie hoch ist der Stromverbrauch?", "1,82"),
                         ("Welche Lichter sind an?", "Küche"), ("Wo brennt noch Licht?", "Küche"), ("Sind alle Lichter aus?", "Küche"), ("Ist jemand im Bad?", "Präsenz")):
        add(f"say:{needle}", text)
    for text in ("Welches Licht ist besser für die Augen?", "Warum wird mein Bad nicht warm?", "Ist ein Rollo besser als ein Vorhang?", "Wie viel Strom braucht ein Fernseher?",
                 "Wie warm wird es morgen?", "Wann soll ich die Rollos im Sommer schließen?", "Was kostet eine Heizung im Bad?", "Wie warm muss ein Bad laut Gesetz sein?",
                 "Wer baut die besten Garagentore?", "Wie stelle ich das Licht so ein, dass es gemütlich wirkt?", "Warum brennt in Las Vegas immer Licht?",
                 "Wie alt wird ein Kronleuchter?", "Ist das Licht am Ende des Tunnels ein Zug?", "Erzähl mir was über Jalousien", "Was macht ein Thermostat?",
                 "Woher kommt der Name Raffstore?", "Hast du das Licht der Welt erblickt?", "Wie heißt der Film mit dem Licht im Flur?", "Kann man Rollos selbst einbauen?",
                 "Wie wird man Lichtdesigner?", "Welche Farbe passt ins Schlafzimmer?", "Was ist das für ein Lied?", "Wie viele Lumen braucht eine Küche?",
                 "Wo ist mein Handy?", "Was kann man in der Küche aus Resten machen?", "Wie lange darf Fleisch draußen liegen?", "Ist das Wetter morgen gut?",
                 "Wie ist die Temperatur in Rom?", "Wie warm ist es in Berlin?", "Wie warm ist das Meer auf Kreta?", "Ist Rom schön?", "Sind Katzen nachts wach?",
                 "Ist die Bundeskanzlerin verheiratet?", "Mach mir ein Kompliment", "Schreib eine Mail an den Heizungsbauer"):
        add("gemini", text, "offen")
    return cases


def several() -> list[Case]:
    cases = []
    add = lambda expect, text, kind="mehrere": cases.append(Case(kind, expect, text))  # noqa: E731
    rooms = list(ROOMS)
    for first, second in zip(rooms, rooms[1:] + rooms[:1]):
        a, b = ROOMS[first][0], ROOMS[second][0]
        off = f"{light(first, 'off')};{light(second, 'off')[3:]}"
        for text in (f"Licht {a} und {b} aus", f"Mach das Licht {a} und {b} aus", f"Mach das Licht {a} aus und {b} aus", f"Schalte das Licht {a} aus und das Licht {b} aus",
                     f"Mach {a} und {b} das Licht aus", f"Licht {a} aus, Licht {b} aus", f"Kannst du das Licht {a} und {b} ausmachen?"):
            add(off, text)
        for text in (f"Mach das Licht {a} an und {b} aus", f"Licht {a} an und {b} aus", f"Licht {a} an, {b} aus"):
            add(f"{light(first, 'on')};{light(second, 'off')[3:]}", text)
        if first in BLINDS:
            both = f"{light(first, 'off')};{blinds(first, 'down')[3:]}"
            for text in (f"Mach das Licht {a} aus und die Rollos runter", f"{a[:1].upper() + a[1:]} Licht aus und Rollos runter", f"Licht {a} aus und dann die Rollos runter",
                         f"Mach {a} das Licht aus und fahr die Rollos runter"):
                add(both, text)
            if second in BLINDS:
                add(f"{blinds(first, 'up')};{blinds(second, 'up')[3:]}", f"Fahr die Rollos {a} und {b} hoch")
        if first in HEATED:
            add(f"{light(first, 'off')};Raumregler {first}: temperature 18", f"Mach das Licht {a} aus und die Heizung auf 18 Grad")
    return cases


def talks() -> list[Case]:
    """Conversations: the first sentence of each starts a new one."""
    cases = []

    def talk(*steps: tuple[str, str]) -> None:
        for index, (text, expect) in enumerate(steps):
            cases.append(Case("gespräch", expect, text, index > 0))

    for room, (at, _stem) in ROOMS.items():
        on, off = light(room, "on"), light(room, "off")
        other = "Flur" if room != "Flur" else "Bad"
        there = ROOMS[other][0]
        # What the light was before "an": taken back means exactly that again.
        before = (light(room, f"dim {LEVELS[room]}") if room == "Büro" else light(room, "scene 2") if room in ("Küche", "Esszimmer") else off)
        for back in ("Mach es wieder aus", "Und wieder aus", "Wieder ausmachen", "Mach das wieder aus", "Doch wieder aus", "Schalte es wieder aus"):
            talk((f"Licht {at} an", on), (back, off))
        for also in (f"Und {there} auch", f"{there[:1].upper() + there[1:]} auch", f"Auch {there}", f"Und {there}", f"Das Gleiche {there}"):
            talk((f"Mach das Licht {at} an", on), (also, light(other, "on")))
        for fix in (f"Nein, {there}", f"Nein, ich meinte {there}", f"Ich meinte {there}", f"Nicht {at}, sondern {there}", f"Falsch, {there}"):
            talk((f"Mach das Licht {at} an", on), (fix, f"{before};{light(other, 'on')[3:]}"))
        for back in ("Doch nicht", "Nein, doch nicht", "Ach nein, doch nicht", "Mach das rückgängig"):
            talk((f"Mach das Licht {at} an", on), (back, before))
    talk(("Mach das Garagentor auf", "ask"), ("Nein", "say:Abgebrochen"))
    talk(("Mach das Garagentor auf", "ask"), ("Licht im Flur an", light("Flur", "on")))
    talk(("Mach das Garagentor auf", "ask"), ("Wie spät ist es?", "say:Uhr"), ("Ja", "say:nichts offen"))
    for answer, want in (("Das linke", "Nachttisch links"), ("Links", "Nachttisch links"), ("Das rechte", "Nachttisch rechts"), ("Das zweite", "Nachttisch rechts"),
                         ("Das erste", "Nachttisch links"), ("Der linke bitte", "Nachttisch links"), ("Nachttisch rechts", "Nachttisch rechts"), ("Den rechten", "Nachttisch rechts"),
                         ("Das letzte", "Nachttisch rechts"), ("Nummer eins", "Nachttisch links")):
        talk(("Mach das Nachttischlicht an", "ask"), (answer, f"do:{want}: on"))
    talk(("Mach das Nachttischlicht an", "ask"), ("Beide", "do:Nachttisch links: on;Nachttisch rechts: on"))
    talk(("Mach das Nachttischlicht an", "ask"), ("Alle beide", "do:Nachttisch links: on;Nachttisch rechts: on"))
    talk(("Mach das Nachttischlicht an", "ask"), ("Keins davon", "say:Abgebrochen"))
    talk(("Mach das Nachttischlicht an", "ask"), ("Vergiss es", "say:Abgebrochen"))
    talk(("Mach das Nachttischlicht an", "ask"), ("Ja", "ask"), ("Das linke", "do:Nachttisch links: on"))
    talk(("Mach das Licht im Keller an", "ask"), ("Im Flur", light("Flur", "on")))
    talk(("Mach das Licht im Keller an", "ask"), ("In der Küche", light("Küche", "on")))
    talk(("Mach das Licht im Keller an", "ask"), ("Ich meine das Bad", light("Bad", "on")))
    talk(("Küche auf 25 Prozent", "ask"), ("Das Licht", light("Küche", "dim 25")))
    talk(("Küche auf 25 Prozent", "ask"), ("Die Beschattung", blinds("Küche", "position 25")))
    talk(("Küche auf 25 Prozent", "ask"), ("Licht", light("Küche", "dim 25")))
    talk(("Fahr die Rollos im Schlafzimmer hoch", blinds("Schlafzimmer", "up")), ("Stopp", blinds("Schlafzimmer", "stop")))
    talk(("Fahr die Rollos im Schlafzimmer hoch", blinds("Schlafzimmer", "up")), ("Halt", blinds("Schlafzimmer", "stop")))
    talk(("Fahr die Rollos im Schlafzimmer hoch", blinds("Schlafzimmer", "up")), ("Und im Büro auch", blinds("Büro", "up")))
    talk(("Fahr die Rollos im Schlafzimmer hoch", blinds("Schlafzimmer", "up")), ("Nein, runter", blinds("Schlafzimmer", "down")))
    talk(("Licht im Bad an", light("Bad", "on")), ("Nein, aus", light("Bad", "off")))
    talk(("Heizung im Bad auf 22 Grad", "do:Raumregler Bad: temperature 22"), ("Lieber 21", "do:Raumregler Bad: temperature 21"))
    talk(("Heizung im Bad auf 22 Grad", "do:Raumregler Bad: temperature 22"), ("Nein, 21 Grad", "do:Raumregler Bad: temperature 21"))
    talk(("Heizung im Bad auf 22 Grad", "do:Raumregler Bad: temperature 22"), ("Und im Büro auch", "do:Raumregler Büro: temperature 22"))
    talk(("Licht im Büro auf 40 Prozent", light("Büro", "dim 40")), ("Lieber 60", light("Büro", "dim 60")))
    talk(("Licht im Büro auf 40 Prozent", light("Büro", "dim 40")), ("Und in der Küche auch", light("Küche", "dim 40")))
    talk(("Stehlampe an", "do:Stehlampe: on"), ("Wieder aus", "do:Stehlampe: off"))
    talk(("Wie warm ist es im Bad?", "say:22,8"), ("Und im Schlafzimmer?", "say:18,6"))
    talk(("Wie warm ist es im Bad?", "say:22,8"), ("Und draußen?", "say:4,5"))
    talk(("Ist das Licht in der Küche an?", "say"), ("Mach es aus", light("Küche", "off")))
    talk(("Ist das Licht in der Küche an?", "say"), ("Dann mach es aus", light("Küche", "off")))
    talk(("Ist das Licht in der Küche an?", "say"), ("Und im Bad?", "say:aus"))
    return cases


def groups() -> list[Case]:
    """Everything but ..., with and without a time, relative levels, comfort, and what only sounds like it."""
    out = []
    every = [f"Lichtsteuerung {room}: off" for room in ROOMS] + ["Außenlicht Terrasse: off", "Gartenstrahler: off"]
    for room, (at, _) in ROOMS.items():
        rest = "do:" + ";".join(d for d in every if d != f"Lichtsteuerung {room}: off")
        for text in (f"Alle Lichter außer {at} aus", f"Mach alle Lichter aus außer {at}", f"Schalte bitte im ganzen Haus das Licht aus, nur nicht {at}",
                     f"Bis auf {at} alle Lichter aus", f"Schalte alle Lampen aus, nur {at} nicht"):
            out.append(Case("gruppe", rest, text))
        # With a time nothing may move now. These are what an exception first got wrong.
        for text in (f"In zehn Minuten alle Lichter außer {at} aus", f"Um 22 Uhr alle Lichter außer {at} aus", f"Alle Lichter außer {at} in einer halben Stunde aus",
                     f"Jeden Abend um 23 Uhr alle Lichter im Haus außer {at} aus"):
            out.append(Case("gruppe", "say:Sehr wohl", text))
    for room in BLINDS:
        at = ROOMS[room][0]
        for order, word in (("down", "runter"), ("up", "hoch")):
            rest = "do:" + ";".join(f"{name}: {order}" for other, names in BLINDS.items() if other != room for name in names)
            out += [Case("gruppe", rest, f"Alle Rollos außer {at} {word}"), Case("gruppe", rest, f"Fahr alle Rollos {word}, aber nicht {at}")]
        out.append(Case("gruppe", "say:Sehr wohl", f"Morgen um acht alle Rollos außer {at} hoch"))
    for room, target in HEATED.items():
        at = ROOMS[room][0]
        rest = "do:" + ";".join(f"Raumregler {other}: temperature 19" for other in HEATED if other != room)
        out += [Case("gruppe", rest, f"Alle Heizungen außer {at} auf 19 Grad")]
        for text, step in ((f"Mir ist {at} zu kalt", 1), (f"Es ist viel zu warm {at}", -2), (f"Uns ist kalt {at}", 1), (f"{at} ist es zu warm".capitalize(), -1)):
            out.append(Case("wohlgefühl", f"do:Raumregler {room}: temperature {target + step:g}", text))
        out.append(Case("wohlgefühl", f"do:Raumregler {room}: temperature 22.5", f"Heizung {at} für eine Stunde auf 22,5 Grad"))
    for room, level in LEVELS.items():
        at = ROOMS[room][0]
        for text, factor in ((f"Licht {at} halb so hell", 0.5), (f"Mach das Licht {at} doppelt so hell", 2)):
            out.append(Case("gruppe", light(room, f"dim {min(100, round(level * factor))}"), text))
        out.append(Case("gruppe", "say:bis es aus ist", f"Dimm das Licht {at} in zehn Minuten langsam aus"))
    for text in ("Alle Tore außer dem Garagentor auf", "Mach alle Türen außer der Haustür auf", "Alles außer dem Hoftor zu"):
        out.append(Case("gruppe", "say:.", text))
    for text in ("Ich gehe schlafen", "Ich gehe zur Arbeit", "Wir fahren weg", "Wir fahren in den Urlaub", "Ich muss los"):
        out += [Case("abschied", "say:Soll ich alle Lichter ausschalten", text), Case("abschied", "say:Gut, ich lasse alles", "Nein", continues=True)]
    for text in ("Ich fahre morgen in den Urlaub, was soll ich einpacken", "Wo ist es am wärmsten in Europa", "Ist es in Spanien wärmer als in Italien",
                 "Mir ist kalt geworden beim Skifahren", "Wir essen heute Abend Pizza", "Halb so wild", "Was kannst du mir empfehlen", "Ich möchte etwas kochen",
                 "Wie lange müssen Kartoffeln wachsen", "Welche Geräte gibt es für die Küche zu kaufen", "Welchen Film soll ich schauen", "Ich gehe zum Arzt",
                 "Welche Fenster sind am besten isoliert", "Unten ist es kalt", "Wie viele Fenster hat ein Hochhaus", "Außer Spesen nichts gewesen"):
        out.append(Case("offen", "gemini", text))
    return out


def build_cases() -> list[Case]:
    seen, out = set(), []
    block: list[Case] = []

    def flush() -> None:
        key = tuple(c.text for c in block)
        if block and key not in seen:
            seen.add(key)
            out.extend(block)

    for case in [*lights(), *shades(), *heating(), *questions(), *several(), *talks(), *groups()]:
        if not case.continues:
            flush()
            block = []
        block.append(case)
    flush()
    return out


def shape(text: str) -> str:
    """The sentence without its room and numbers, to group misses."""
    for at, stem in ROOMS.values():
        text = re.sub(rf"\b{at}\b", "<Ort>", text, flags=re.I).replace(stem, "<Raum>")
    return re.sub(r"\d+(?:,\d)?", "<n>", text)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--replies", action="store_true")
    parser.add_argument("--all", action="store_true", help="every miss, not one per sentence shape")
    args = parser.parse_args()
    logging.disable(logging.WARNING)
    outcomes = evaluate(build_cases())
    print(json.dumps(summary(outcomes), ensure_ascii=False, indent=1))
    groups = collections.defaultdict(list)
    for o in outcomes:
        if not o.ok:
            groups[(o.category, o.text if args.all else shape(o.text), o.wrong_switch)].append(o)
    for (category, text, wrong), items in groups.items():
        o = items[0]
        print(f"{'!!' if wrong else '  '} [{category}] {len(items)}x {o.text!r} -> {o.route}: {o.why} | {o.reason} | {o.reply[:110]!r}")
    if args.replies:
        print("\n".join(sorted({f"{o.reply}   <- {o.text}" for o in outcomes if o.route == "local"})))
    return 0


if __name__ == "__main__":
    sys.exit(main())
