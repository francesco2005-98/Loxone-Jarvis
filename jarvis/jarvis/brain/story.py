"""Stories told aloud: "Erzähl mir eine Gute-Nacht-Geschichte für Kinder".

A story is a request of its own. The usual one brings the dry humour of the persona, three sentences at most and the
whole house with its open gates and alarm; a bedtime story came out short and eerie. Here the narrator is warm, knows
nothing about the house, and tells something scary only when exactly that was asked for.
"""

from __future__ import annotations

import random
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .tools import Turn

_KIND = r"(?:[\wäöüß]+-?)*?(?:geschichte|märchen|fabel)"
# "Eine Geschichte", "ein kurzes Märchen", "das Märchen von Rotkäppchen". "Die Geschichte Roms" is knowledge.
_WHAT = re.compile(
    rf"\b(?:(?:k?eine?|noch ne|ne|so eine?|unsere|meine) (?:[\wäöüß-]+,? ){{0,6}}?{_KIND}(?:lein|chen)?|(?:das|dem|ein) märchen|märchen"
    r"|(?:gute[ -]?nacht|einschlaf|kinder|tier|grusel|abenteuer|bett|traum|weihnachts)[ -]?geschichten?)\b", re.I)
_TELL = re.compile(r"\b(?:erzähl\w*|lies|lest|les|lese|vorlesen|erfinde?|denk dir|möchte|möchten|will|wollen|hätte|hätten|kennst|kannst|hast|bitte|sag)\b", re.I)
_BARE = re.compile(rf"^\W*(?:(?:jarvis|friday|und|noch|eine?|schöne|kurze|lange)\W+)*(?:gute[ -]?nacht[ -]?geschichte|geschichte|märchen)\W*(?:für\b.*|bitte\W*)?$", re.I)
_ABOUT_THE_PAST = re.compile(r"\b(?:über|von|aus|zu|zur|in) (?:die|der|deutsche\w*|unsere\w*) geschichte\b|\bgeschichte (?:der|des)\b", re.I)
_SWITCHES = re.compile(r"\b(?:mach|schalt|dimm|fahr|stell|dreh|lösch)\w*\b.*\b(?:licht\w*|lampen?|rollos?|rolläden|jalousien?|musik|heizung|fernseher)\b"
                       r"|\b(?:licht\w*|lampen?|rollos?|jalousien?|musik|heizung)\b.*\b(?:mach|schalt|dimm|fahr|stell|dreh|lösch)\w*\b"
                       r"|\b(?:licht|musik|rollos?) (?:an|aus|runter|hoch|zu)\b", re.I)
_ONWARD = re.compile(
    r"^\W*(?:(?:und|jarvis|friday|bitte|ja)\W+)*(?:erzähl\w*(?: bitte| mir| uns)* weiter|weiter(?:erzählen)?|(?:und )?(?:wie )?(?:geht|ging) (?:es|die geschichte|das) (?:dann )?weiter"
    r"|was (?:passiert|passierte|geschah) dann)\W*(?:bitte)?\W*$", re.I)
_ANOTHER = re.compile(
    r"^\W*(?:(?:und|jarvis|friday|bitte|nein|erzähl\w*|mir|uns|lieber)\W+)*(?:noch eine?|eine? (?:andere|neue|schönere|lustigere|kürzere|längere|nettere)\w*|(?:nicht so|weniger) gruselig)"
    r"(?:\W+(?:geschichte|märchen))?\W*(?:bitte)?\W*$", re.I)
_SCARY = re.compile(r"\b(?:grusel\w*|gruslig\w*|unheimlich\w*|horror\w*|schauer\w*|spuk\w*|gespenst\w*|geister\w*|halloween\w*)\b", re.I)
_NOT_SCARY = re.compile(r"\b(?:nicht|nichts|keine?|ohne|weniger|statt)\b[^.!?]{0,20}\b(?:grusel|gruslig|unheimlich|horror|schauer|spuk|gespenst|geister)", re.I)
_TOPIC = re.compile(r"\b(?:über|von|vom|mit|wo|in der|in dem|über'n)\b", re.I)
_SHORT, _LONG = re.compile(r"\bkurz\w*|\bkürzer\w*", re.I), re.compile(r"\blang\w*|\blänger\w*|\bausführlich\w*", re.I)

# Asked without a subject, a model tells the same story every evening.
_HEROES = (
    "ein kleiner Igel, der einen warmen Schlafplatz sucht", "ein Mädchen, das die Sterne zählt", "eine Schnecke, die ans Meer möchte",
    "ein junger Bär, der noch gar nicht müde ist", "ein Boot aus Papier auf dem Dorfbach", "ein Leuchtkäfer, der anderen den Heimweg zeigt",
    "zwei Mäuse, die ein Bett aus Wolle bauen", "ein freundlicher Drache, der Suppe warm hält", "ein Junge und sein fliegender Teppich",
    "eine Eule, die Gutenachtlieder sammelt", "ein kleiner Zug, der die Träume bringt", "ein Hase, der dem Mond winkt",
    "eine Wolke, die sich ausruhen will", "ein Bäcker, der nachts Sternenkekse backt",
)
_dice = random.Random()  # Not the shared one: that is set to a fixed start for every sentence.


def wanted(text: str, before: tuple[str, ...] = ()) -> str:
    """ "new", "onward" (the last story goes on), "another", or "" when no story is asked for.

    before: what was said earlier in this conversation, oldest first.
    """
    text = text or ""
    if _SWITCHES.search(text) or _ABOUT_THE_PAST.search(text):
        return ""
    if _BARE.match(text) or (_WHAT.search(text) and _TELL.search(text)):
        return "new"
    kind = "onward" if _ONWARD.match(text) else "another" if _ANOTHER.match(text) else ""
    if not kind:
        return ""
    for index in range(len(before) - 1, -1, -1):
        earlier = wanted(before[index])
        if earlier:
            return kind
        if not (_ONWARD.match(before[index]) or _ANOTHER.match(before[index])):
            break
    return ""


def scary(text: str) -> bool:
    return bool(_SCARY.search(text)) and not _NOT_SCARY.search(text)


def instruction(turn: "Turn", kind: str) -> str:
    text = turn.text
    length = "sechs bis acht" if _SHORT.search(text) else "dreißig bis vierzig" if _LONG.search(text) else "fünfzehn bis zwanzig"
    mood = (
        "Es wurde ausdrücklich etwas Gruseliges gewünscht: Erzähle es mit wohligem Schauer, ohne Gewalt, Blut und Tod, und löse es am Ende "
        "gut und beruhigend auf."
        if scary(text) else
        "Die Geschichte ist warm, freundlich und geborgen. Verboten ist alles, was Angst machen kann: Gespenster, Monster, "
        "Dunkelheit als Bedrohung, seltsame Geräusche, Verfolgung, Verlassensein, Tod, Gewalt, Rätselhaft-Unheimliches und ein offenes oder "
        "doppeldeutiges Ende. Ein kleines Hindernis genügt, und jemand hilft. In einem bekannten Märchen lässt du die grausamen Stellen weg. "
        "Am Ende sind alle zufrieden, geborgen und werden müde."
    )
    start = "Setze die zuletzt erzählte Geschichte nahtlos fort und bring sie zu einem guten Ende." if kind == "onward" else (
        "Erzähle eine ganz andere Geschichte als zuvor." if kind == "another" else "")
    hero = "" if kind == "onward" or _TOPIC.search(text) or scary(text) else f"Falls nichts anderes gewünscht ist, handelt sie davon: {_dice.choice(_HEROES)}."
    return " ".join(filter(None, (
        "Du bist ein liebevoller Geschichtenerzähler für Kinder und Erwachsene. Du erzählst auf "
        + ("Deutsch" if turn.lang == "de" else "Englisch") + ".", start, mood, hero,
        f"Umfang: {length} kurze, einfache Sätze, die sich gut vorlesen lassen. Nur die Geschichte selbst, vom ersten bis zum letzten Satz. "
        "Keine Überschrift, keine Einleitung, keine Ironie, kein Kommentar, keine Frage am Schluss, kein Markdown und keine Emojis.",
    )))
