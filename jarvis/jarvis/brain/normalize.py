"""One normal form for a spoken order, before Jarvis tries to understand it.

"Jarvis, könntest du bitte mal das Küchenlicht auf zwanzig Prozent dimmen, danke"
-> "das licht in der küche auf 20 prozent dimmen"

Only words that never change the meaning are removed. The original sentence still goes to Gemini.
"""

from __future__ import annotations

import re

from ..voice.wake import FRIDAY_WORD
from .when import word_number

WAKE = r"(?:hey |hallo |ok |okay )?(?:jarvis|jarviz|jarwis|javis|jervis|dschawis|dschavis|" + FRIDAY_WORD + r")"
# Polite or filling words anywhere in an order. "nicht", "kein" and every content word stay.
_FILLERS = r"bitte|danke|dankeschön|mal|doch|eben|kurz|schnell|einfach|gerade mal|einmal|ruhig|halt|bitteschön|äh|ähm|ehm|hm|öh"
_LEADS = (
    r"(?:ich möchte|ich will|ich hätte gerne?|ich hätte|ich brauche|wir brauchen|ich wünsche mir|"
    r"kannst du|könntest du|würdest du|magst du|kann ich|sei so gut und|sei so nett und|wärst du so nett und|"
    r"tu mir einen gefallen und|(?:mach|schalt|schalte|stell|fahr|dimm|dreh)st du|schaltest du|"
    r"jetzt|so|also|ok|okay|ja|na|tja|ach|nun|dann|du)(?: (?:mir|uns|bitte))*"
)
# "Ich möchte, dass du das Licht im Bad anmachst", "Das Licht im Bad soll ausgehen": the order inside.
_WANT = re.compile(r"^(?:ich (?:möchte|will|hätte gerne?)(?: gerne?)?|es wäre (?:schön|nett|gut)|sorge? (?:dafür|bitte dafür)) (?:dass|wenn) (?:du )?(?P<order>.+?)(?: (?:würdest|könntest|sollst))?$")
_INFLECTED = re.compile(r"\b(?P<part>an|aus|ein|auf|zu|ab|hoch|runter|herunter)?(?P<stem>mach|schalte|schalt|stell|fahr|dreh|dimm|zieh|lass|fähr)(?:st|t|est)$")
_INFINITIVE = {"mach": "machen", "schalte": "schalten", "schalt": "schalten", "stell": "stellen", "fahr": "fahren", "fähr": "fahren",
               "dreh": "drehen", "dimm": "dimmen", "zieh": "ziehen", "lass": "lassen"}
_SHOULD = re.compile(r"^(?P<what>(?:das|die|der|den|alle) .+?) (?:soll|sollen|sollte|sollten|kann|können|könnte|könnten|darf|dürfen)(?: (?:jetzt|wieder|dann|langsam))*(?P<rest> .+?)?$")
_GOES = re.compile(r"\b(?P<part>an|aus|hoch|runter|herunter|auf|zu)(?:gehen|geht|fahren|sein|geschaltet werden|gemacht werden|gefahren werden)?$")
# Number words only where they are clearly a value, so "ein Licht" keeps its article.
_ARTICLE_LIKE = {"ein", "eine", "einen", "einer", "eines", "einem"}
# English words in the shared number table; in German "an" is a preposition or "on".
_NOT_NUMBERS = {"a", "an", "one"}
_WISH = re.compile(r"^(?:ich hätte gerne?|ich möchte gerne?|ich brauche|wir brauchen|ich will|ich wünsche mir|mach mir|mach uns|mach) "
                   r"(?:(?:mal|bitte|etwas|ein bisschen|noch) )*licht\b(?P<rest>.*)$")
_ACTION_WORD = re.compile(r"\b(?:an|ein|aus|auf|zu|hoch|runter|heller|dunkler|einschalten|ausschalten|anmachen|ausmachen)\b")
_UNIT = r"(?:prozent|%|grad|°|minuten?|stunden?|sekunden?|uhr|stufe)"


def numbers(text: str) -> str:
    words = text.split(" ")
    out: list[str] = []
    for index, word in enumerate(words):
        value = word_number(word) if not word.isdigit() else None
        after = words[index + 1] if index + 1 < len(words) else ""
        before = words[index - 1] if index else ""
        if value is not None and word not in _NOT_NUMBERS and not re.fullmatch(r"\d+(?:\.\d+)?", word):
            # At the end of the sentence "ein" belongs to the verb: "Stelle das Licht auf die höchste Stufe ein".
            clear = word not in _ARTICLE_LIKE or re.fullmatch(_UNIT, after) or before in {"auf", "stufe"} and (word != "ein" or after)
            # "halb" stays: "auf halb" and "halb sieben" have their own handling.
            if clear and word not in {"halb", "halbe", "halben"}:
                out.append(f"{value:g}")
                continue
        out.append(word)
    text = " ".join(out)
    # "21 komma 5" -> "21.5"
    return re.sub(r"\b(\d+) komma (\d)\b", r"\1.\2", text)


def basic(text: str) -> str:
    """Lower case, no punctuation, no wake word, no filler words, numbers as digits."""
    text = (text or "").lower()  # not casefold: that turns "ß" into "ss" and "schließen" stops matching
    text = re.sub(r"(\d),(\d)", r"\1.\2", text)
    text = text.replace("%", " prozent ").replace("°c", " grad ").replace("°", " grad ")
    text = re.sub(r"[!?;:„“\"',()\[\]]", " ", text)
    text = re.sub(r"\.(?!\d)|(?<!\d)\.", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(rf"^{WAKE}\b\s*", "", text)
    text = re.sub(rf"\s*\b{WAKE}$", "", text)
    plain = re.sub(r"\s+", " ", re.sub(rf"\b(?:{_FILLERS})\b ?", "", text)).strip()
    # "in der Küche Licht machen", "mach im Schlafzimmer Licht": light is wished for, that is "an".
    made = re.fullmatch(r"(?:(?:mach|mache)(?: mir| uns)? )?(?P<before>(?:(?:im|in der|in dem|auf der|auf dem) [a-zäöüß]+ )?)licht"
                        r"(?P<after>(?: (?:im|in der|in dem|auf der|auf dem) [a-zäöüß]+)?)(?: machen)?", plain)
    if made and (plain.startswith("mach") or plain.endswith("machen")):
        text = f"licht {made['before']}{made['after']} an".replace("  ", " ")
    wish = _WISH.match(plain)
    if wish and not _ACTION_WORD.search(wish["rest"]):
        # "Ich hätte gern Licht im Esszimmer", "Mach mal Licht in der Küche": a wish for light is "an".
        text = f"licht{wish['rest']} an"
    if (want := _WANT.match(re.sub(r"\s+", " ", text))) and (verb := _INFLECTED.search(want["order"])):
        text = want["order"][:verb.start()] + (verb["part"] or "") + _INFINITIVE[verb["stem"]]
    for _ in range(3):
        stripped = re.sub(rf"^{_LEADS}\b\s*", "", text)
        if stripped == text:
            break
        text = stripped
    text = re.sub(r"\bnach (oben|unten)\b", lambda m: "hoch" if m[1] == "oben" else "runter", text)
    # "Halt die Rollos an" is an order; in the middle of a sentence "halt" only fills.
    text = re.sub(rf"(?<!^)(?<!^bitte )\b(?:{_FILLERS})\b|^(?!halt\b)(?:{_FILLERS})\b", " ", text)
    if should := _SHOULD.match(re.sub(r"\s+", " ", text).strip()):
        said = f"{should['what']}{should['rest'] or ''}"
        if (goes := _GOES.search(said)) and not re.search(r"\b(?:nicht|nie|kein\w*|wann|warum)\b", said):
            text = said[:goes.start()] + goes["part"]
    if "markise" in text and not re.search(r"licht|lampe|leuchte|strahler|beleuchtung|heizung|musik|\b(?:schalt|stell)", text):
        # An awning goes out and in. For Loxone out is down, like a blind.
        text = re.sub(r"\b(?:ausfahren|rausfahren|herausfahren|raus|öffnen|auf|aus|runter|herunter)$", "runter", text)
        text = re.sub(r"\b(?:einfahren|reinfahren|hereinfahren|rein|schließen|zu|ein|hoch)$", "hoch", text)
        text = re.sub(r"^(?:öffne|fahre? aus) (.+)$", r"\1 runter", text)
        text = re.sub(r"^schließe? (.+)$", r"\1 hoch", text)
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"^((?:im|in der|auf der) [a-zäöüß]+) licht machen$", r"licht \1 an", text)  # "Kannst du im Flur Licht machen"
    # "Ganz schwach, so zehn Prozent", "fast zu, etwa 80 Prozent": the number is what counts. "Volles Licht" is one too.
    text = re.sub(r"\b(?:ganz |sehr |etwas |fast |ein bisschen )?(?:schwach|dunkel|hell|zu|offen|runter|unten)(?: auf)? (?:so|etwa|ungefähr|circa|ca|sagen wir)(?: auf| um)?(?: die)? (\S+ prozent)$", r"auf \1", text)
    text = re.sub(r"^((?:(?:mach|mache|stell) )?(?:(?:im|in der|auf der) \S+ )?)(?:volles|das volle|maximales) licht((?: (?:im|in der|auf der) \S+)?)(?: an| machen)?$", lambda m: re.sub(r"\s+", " ", f"{'mach ' if m[1].startswith('mach') else ''}licht {re.sub('^(?:mache?|stell) ?', '', m[1])}{m[2]} auf 100 prozent"), text)
    text = re.sub(r"^((?:im|in der|hier) ?\S*) (?:reichen|genügen)(?: uns| mir)? (\S+ grad)$", r"\1 auf \2", text)
    # "Haben wir irgendwo ein Fenster offen?"
    text = re.sub(r"^(?:haben wir|habe ich|gibt es)(?: (?:noch|irgendwo|gerade|denn|im haus))* (?:ein|irgendein|irgendwelche|noch) fenster (?:offen|auf)(?: gelassen)?$", "welche fenster sind offen", text)
    text = re.sub(r"^ist (?:gerade|noch|denn|schon|jetzt) jemand\b", "ist jemand", text)
    # Heard for "die Heizung im Schlafzimmer auf 19 Grad": "dir" and "ins" fit no order that names a state or a value.
    text = re.sub(r"^((?:stell|mach|fahr|schalt|dreh)e?) dir (?=(?:heizung|jalousien?|rollos|rol{2,3}[aä]den|lichter|lampen?|beleuchtung|beschattung|raffstores)\b)", r"\1 die ", text)
    text = re.sub(r"\b(licht|heizung|temperatur|rollos?|rol{2,3}[aä]den|jalousien?|raffstores?) ins (?=[a-zäöüß]+ (?:auf \S+ (?:grad|prozent)|an|aus|ein|hoch|runter|zu)$)", r"\1 im ", text)
    text = re.sub(r"^((?:welche|sind|ist|wie viele)\b.*) offener$", r"\1 offen", text)
    text = re.sub(r"\s+(?:ja|okay|ok|gell|ne|oder)$", "", re.sub(r"\s+", " ", text).strip())
    text = numbers(re.sub(r"\s+", " ", text).strip())
    return re.sub(r"\s+", " ", text).strip()


# Device words that end a compound with a room in front: "Küchen|licht", "Kinderzimmer|rollo".
_DEVICE_TAILS = ("beleuchtung", "lichter", "licht", "lampen", "lampe", "leuchte", "rollläden", "rollladen", "rolläden",
                 "rolladen", "rollos", "rollo", "jalousien", "jalousie", "raffstores", "raffstore", "heizung", "fenster")


def fold(word: str) -> str:
    """ "küche" and the "kuche" of a recognition that lost the dots are the same word."""
    return word.replace("ä", "a").replace("ö", "o").replace("ü", "u")


def _stems(room: str) -> set[str]:
    room = fold(room.lower())
    stems = {room, room + "s", room + "n", room.replace(" ", "")}
    if room.endswith("e"):
        stems |= {room + "n", room[:-1]}
    return stems


_DEVICE_WORDS = set(_DEVICE_TAILS) | {"lamellen", "spots", "strahler", "heizen"}
_PREPS = {"im", "in", "der", "dem", "den", "am", "auf", "beim", "ins", "zum", "zur", "vom", "aus"}
_NEXT_OK = re.compile(r"^(?:an|aus|ein|auf|zu|hoch|runter|herunter|rauf|stopp|heller|dunkler|wärmer|kälter|\d+(?:\.\d+)?|halb)$")


def rooms(text: str, room_names: dict[str, str], phrase, keep: frozenset[str] = frozenset()) -> str:
    """ "küchenlicht aus" and "küche licht aus" -> "licht in der küche aus". room_names maps spoken names to rooms.
    keep holds words that are a device of their own, like "außenlicht" where the room "Außen" has no light."""
    text = _compounds(text, room_names, phrase, keep)
    words = text.split(" ")
    single = {spoken: room for spoken, room in room_names.items() if " " not in spoken}
    for index, word in enumerate(words):
        room = single.get(word)
        if room is None or (index and words[index - 1] in _PREPS):
            continue
        after = words[index + 1] if index + 1 < len(words) else ""
        before = words[index - 1] if index else ""
        if after in _DEVICE_WORDS and (index + 2 >= len(words) or _NEXT_OK.match(words[index + 2])):
            # "küche licht aus" -> "licht in der küche aus"
            words[index], words[index + 1] = after, phrase(room).lower()
            break
        if before in _DEVICE_WORDS and (not after or _NEXT_OK.match(after)):
            # "licht küche an" -> "licht in der küche an"
            words[index] = phrase(room).lower()
            break
        if index == 0 and (not after or _NEXT_OK.match(after) or after in {"1", "ein"}):
            # "büro auf 21.5 grad", "schlafzimmer 1 grad kälter": the room in front, the order after it.
            words[index] = phrase(room).lower()
            break
    return " ".join(words)


def _compounds(text: str, room_names: dict[str, str], phrase, keep: frozenset[str]) -> str:
    words = text.split(" ")
    for index, word in enumerate(words):
        if word in keep:
            continue
        for tail in _DEVICE_TAILS:
            if not word.endswith(tail) or len(word) <= len(tail) + 1:
                continue
            head = word[: -len(tail)]
            for spoken, room in room_names.items():
                if " " not in spoken and fold(head) in _stems(spoken):
                    words[index] = f"{tail} {phrase(room).lower()}"
                    break
            else:
                continue
            break
    return " ".join(words)
