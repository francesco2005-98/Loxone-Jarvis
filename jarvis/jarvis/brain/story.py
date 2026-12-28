"""Stories told aloud: "Erzähl mir eine Gute-Nacht-Geschichte, aber kein Grusel".

A story is a request of its own. The usual one brings the dry humour of the persona, three sentences at most and the
whole house with its open gates and alarm. The narrator here knows nothing about the house. Nothing is forbidden or
prescribed: what the people here asked for and what they ruled out decides, also when they said it earlier in the
conversation, after the story, or left it as a note.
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
_TELL = re.compile(r"\b(?:erzähl\w*|zähl\w*|lies|lest|les|lese|vorlesen|erfinde?|denk dir|möchte|möchten|will|wollen|hätte|hätten|kennst|kannst|hast|bitte|sag)\b", re.I)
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
# After a story: what was wrong with it, or how the next one should be. "Kein Grusel!", "Das ist zu gruselig", "Was Lustiges".
_WISH = re.compile(
    r"^\W*(?:(?:und|aber|nein|nee|halt|jarvis|friday|bitte|doch|lieber)\W+)*(?:keine?\b|nicht so\b|nichts\b|ohne\b|weniger\b|mehr \w+|zu \w+"
    r"|(?:ich|wir) habe?n? (?:doch |dir |ihnen )*gesagt\b|(?:ich|wir) (?:wollten?|will|wollen|möchten?) (?:aber |doch |lieber )*(?:keine?|nichts|eine|(?:et)?was \w+es)\b"
    r"|(?:das|die|sie|es) (?:ist|war|klingt|soll)\b.*\b(?:zu|nicht|keine?|gruselig|gruslig|unheimlich|traurig|langweilig|\w+er (?:sein|werden))\b"
    r"|(?:et)?was \w+es\b|eine? (?:\w+ )?(?:mit|über|ohne|wo)\b|(?:mit|über|für) \w+)", re.I)
_LEAD = re.compile(r"^\W*(?:nein|nee|lieber)\W+(?!(?:wie|was ist|wann|wer|wo|warum|mach|schalt|ich|wir|das)\b)\w", re.I)
_ENOUGH = re.compile(r"\?|\b(?:danke|genug|lass|nicht mehr|schlafen|reicht|aufhören|hör auf|stopp?|schluss|fertig|keine?(?: \w+)? mehr|nichts mehr|gute nacht)\b", re.I)
_NO_MORE = re.compile(r"\bkeine?\b[^,;.]*\bmehr\b", re.I)
_NOTE = re.compile(r"geschicht|märchen|erzähl|vorles|grus|gruslig|unheimlich|angst|fürchte|kinder|einschlaf|schlafen", re.I)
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
    """ "new", "onward" (the last story goes on), "another", "changed" (told anew as wished), or "" for no story.

    before: what was said earlier in this conversation, oldest first.
    """
    text = text or ""
    if _NO_MORE.search(text) or _SWITCHES.search(text) or _ABOUT_THE_PAST.search(text):
        return ""
    if _BARE.match(text) or (_WHAT.search(text) and _TELL.search(text)):
        return "new"
    kind = "onward" if _ONWARD.match(text) else "another" if _ANOTHER.match(text) else ""
    if not kind and len(text.split()) <= 14 and not _ENOUGH.search(text) and (_WISH.match(text) or _LEAD.match(text)):
        kind = "changed"
    if not kind:
        return ""
    return kind if before and wanted(before[-1], before[:-1]) else ""


def about_it(text: str) -> bool:
    """The complaint names what stories are blamed for, so it is about the story and not a line from the television."""
    return bool(_NOTE.search(text) or re.search(r"traurig|lustig|langweilig|spannend|gespenst|monster", text, re.I))


def request(text: str, before: tuple[str, ...]) -> str:
    """The sentence, with what was said before it: a wish from a moment ago still counts. The old story is left out."""
    if not before:
        return text
    return "Vorher in diesem Gespräch gesagt: " + " ".join(f"„{said}“" for said in before) + f"\nJetzt gesagt: „{text}“"


def notes(lines: list[str]) -> list[str]:
    """The notes of the household that have to do with stories. Everything else stays out."""
    return [line for line in lines if _NOTE.search(line)][:8]


def instruction(turn: "Turn", kind: str, noted: list[str] | None = None, before: tuple[str, ...] = ()) -> str:
    text = turn.text
    length = "sechs bis acht" if _SHORT.search(text) else "dreißig bis vierzig" if _LONG.search(text) else "fünfzehn bis zwanzig"
    start = {
        "onward": "Setze die zuletzt erzählte Geschichte nahtlos fort und bring sie zu einem guten Schluss.",
        "another": "Erzähle eine ganz andere Geschichte als zuvor.",
        "changed": "Die letzte Geschichte war nicht, was gewünscht war. Erzähle eine neue, die genau das erfüllt, was jetzt gesagt wurde.",
    }.get(kind, "")
    free = kind in ("new", "another") and not _TOPIC.search(" ".join((*before, text)))
    return " ".join(filter(None, (
        "Du bist ein guter Geschichtenerzähler. Du erzählst auf " + ("Deutsch" if turn.lang == "de" else "Englisch") + ".", start,
        "Das Wichtigste ist, was gewünscht wurde: Thema, Stimmung, Länge und für wen die Geschichte ist. Halte dich genau daran und deute nichts um. "
        "Was jemand ausschließt („kein“, „ohne“, „nicht“, „zu gruselig“), kommt gar nicht vor, auch nicht angedeutet, als Wendung oder als Scherz. "
        "Widersprechen sich Wünsche, gilt der letzte. "
        "Ist keine Stimmung genannt, wähle eine, die zum Anlass passt: vor dem Schlafen ruhig und geborgen, für Kinder kindgerecht.",
        f"Dauerhafte Wünsche aus den Notizen des Haushalts, ein jetzt geäußerter Wunsch geht vor: {'; '.join(noted)}." if noted else "",
        f"Falls kein Thema gewünscht ist: {_dice.choice(_HEROES)}." if free else "",
        f"Umfang: {length} kurze, einfache Sätze, die sich gut vorlesen lassen. Nur die Geschichte selbst, vom ersten bis zum letzten Satz. "
        "Keine Überschrift, keine Einleitung, kein Kommentar, keine Frage am Schluss, kein Markdown und keine Emojis.",
    )))
