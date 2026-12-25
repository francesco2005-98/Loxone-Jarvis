"""Spoken German turned into written German before any pattern looks at it.

"Mach's Licht aus", "Kannste mal", "Is das Hoftor zu", "auf 22, nein, 23 Grad", "Schalt das Licht in der Küche ab, da ist
keiner mehr": the household says it like that, the patterns know the written form. Nothing here decides about a device.
A rule may only change how something is said, never what: no word of refusal, time or condition is ever dropped.
"""

from __future__ import annotations

import re
from functools import lru_cache

from .normalize import numbers
from .tools import FROST_C
from .when import word_number

_I = re.IGNORECASE
_VERB = r"mach|schalt|stell|dreh|fahr|dimm|zieh|lass|setz|heiz|spiel|hab|gib|schreib|hol"
_LIGHT = r"(?:licht|lichter|lampen?|beleuchtung)"
_NOUN = rf"(?:{_LIGHT}|rollos?|rol{{1,2}}[aä]den|jalousien?|raffstores?|heizung|musik|radio|fenster)"
_SPLIT_STATE = r"an|aus|ein|ab|auf|zu|hoch|rauf|runter|herunter"
_NUMBER = r"(?:\d+(?:[.,]\d+)?|[a-zäöüß]+)"
# "Nein", "ach was", "ich meine" between two versions of the same thing: only the second one counts.
_MARK = r"(?:(?:äh|ach|oh|halt|nein|nee|nö|quatsch|ach was|ach nein|sorry|moment|ich meine|ich meinte|besser|lieber|oder nein|doch|doch lieber)[ ,.]+)+"
_SURE_MARK = re.compile(r"\b(?:nein|nee|nö|quatsch|ach was|sorry|ich meine|ich meinte)\b", _I)
_WEEKDAY = r"(?:montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag)"
_PREP = r"(?:im|in der|in dem|auf der|auf dem|am|beim)"

# (what is heard, what is written). Applied in this order.
_WRITTEN: tuple[tuple[re.Pattern, str], ...] = tuple((re.compile(pattern, _I), said) for pattern, said in (
    (r"[’`´]", "'"),
    (r",?\s*\b(?:ä+h+m*|ä+hm|ö+hm?|hm+)\b,?", ""),
    (r"\b(am|bis|ab|jeden|nächsten|kommenden) friday\b", r"\1 Freitag"),  # Behind these words it is the day, not the name.
    # ---- words that run together
    (r"\b(?:isses|is es|is's|ist's)\b", "ist es"),
    (r"\bis(?= (?:das|der|die|den|noch|im|in|was|alles|mir|da|heute|denn|hier|jemand|schon|irgendwo|überall)\b)", "ist"),
    (r"\b(kannst|könntest|würdest|machst|schaltest|hast|willst|magst|stellst|drehst|dimmst|weißt)e\b", r"\1 du"),
    (rf"\b(?:({_VERB})e?'?s|(mach|tu) ma's) (?=(?:{_LIGHT}|rollo|radio|fenster)\b)", lambda m: f"{m[1] or m[2]} das "),
    (rf"\b({_VERB})(?:e)?'s\b", r"\1 es"),
    (r"\b(mach|schalt|stell|dreh)s(?= )", r"\1 es"),
    (r"\b(wir|ich)'s\b", r"\1 es"),
    (rf"(?<= )'?s (?={_LIGHT}\b)", "das "),
    (r"\büberm\b", "über dem"),
    (r"\bhinterm\b", "hinter dem"),
    (r"\bnen\b", "einen"),
    (r"\b'?n (?=(?:bisschen|bissl|bissel|wenig|stück|timer|wecker)\b)", "ein "),
    # ---- how it is said in the south, in the north and at the kitchen table
    (r"\b(?:amal|amol|ämol)\b", "mal"),
    (rf"\b({_VERB}|tu)(e?) ma (?=\w)", r"\1\2 mal "),
    (r"\b(?:bissl|bissel|bisserl|bissle|bisken)\b", "bisschen"),
    (r"(?<!ein )(?<!kein )(?<!nur )\bbisschen\b", "ein bisschen"),
    (r"\brunner\b", "runter"),
    (r"\bnauf\b", "hoch"),
    (r"\bmucke\b", "Musik"),
    (r",? (?:ge|gell|gelle|gä|nä|woll)[?!.]*$", ""),
    (r"^(?:(?:jo|hey|boah|puh|oh|uff|br+|mensch|mei|menno|naja|also|hach)\b[,!. ]+)+(?=\S+ \S)", ""),
    (rf"^(?:geh|komm|los)[,! ]+(?=(?:{_VERB})e?\b)", ""),
    (r"^(?:is|ist) mir (.+[^?])$", r"mir ist \1"),
    (r"^(?:kannst|könntest|würdest) (?=(?:das|die|den|im|in|mal|bitte|hier)\b)", "kannst du "),
    (r"^(?:kannst|könntest|würdest) du (?:bitte |mal )*so (?:nett|lieb|gut|freundlich) sein und ", "kannst du "),
    (r"\bdraußen (?=(?:auf|im|am) )", ""),
    (r"^((?:wie|was|wo|wann|ist|sind|läuft|brennt)\b.+?) (?:denn|eigentlich)([?.!]*)$", r"\1\2"),
    (rf"^((?:das |die |der |den |alle )?[\wäöüß -]{{3,40}}?) (?:kannst|könntest|darfst) du (?:bitte |mal |jetzt |ruhig |wieder )*(an|aus)(?:machen|schalten|knipsen)([.!?]*)$", r"\1 \2\3"),
    (rf"^(?:{_VERB})e?st du (?!mir )(.*\b{_NOUN}\b.*) (?:ab|aus)([.!?]*)$", r"mach \1 aus\2"),
    (r"\b(?:bis )?zur hälfte(?: (?:runter|herunter|zu|hoch|rauf|auf))?\b", "auf 50 Prozent"),
    (r"\b(?:ein )?halbes grad\b", "0.5 Grad"),
    (r"\b(?:komplett|vollständig)(?:e[nrs]?)? (?=(?:öffnen|schließen|auf|zu|hoch|runter|aus|an)\b)", ""),
    (r"\bgedämpfter\b", "dunkler"),
    (r"\bnicht (?:mehr )?(?:ganz )?so hell\b", "etwas dunkler"),
    (r"\bnicht (?:mehr )?(?:ganz )?so dunkel\b", "etwas heller"),
    (r"\b(?:die |der |eine |einer )?eieruhr\b", "den Timer"),
    # ---- "tu ... an", "tust du ... ausmachen"
    (rf"^tu(?:e|st du)?(?! mir einen)((?: (?:mal|bitte|doch|eben|mir|uns))*) ((?:.+ )?{_NOUN}(?: .+)? (?:{_SPLIT_STATE}))([.!?]*)$", r"mach\1 \2\3"),
    (r"^tust du (?!mir )(.+(?:machen|schalten|dimmen|stellen|fahren|lassen|drehen)[.!?]*)$", r"kannst du \1"),
    # ---- an order wrapped in a subordinate clause
    (r"^(?:es )?wäre (?:schön|nett|gut|super|toll),? wenn du (.+?) (an|aus|ein|auf|zu|hoch|runter)(?:machst|schaltest|knipst|fährst|lässt|stellst)([.!?]*)$", r"mach \1 \2\3"),
    (r"^(?:mir wäre (?:es )?lieber|(?:es )?wäre (?:mir )?(?:schön|nett|gut|lieb|lieber)|ich (?:fände|hätte) es (?:schön|gut|besser|lieber|gern|gerne)),? wenn (?=[^,]+ (?:an|aus|hoch|runter|oben|unten|auf|zu|offen|geschlossen) wären?[.!]*$)(.+?) (an|aus|hoch|runter|oben|unten|auf|zu) wären?[.!]*$", r"mach \1 \2"),
    (r"^(?:bitte )?sorge?(?: bitte)?(?: mal)? (?:bitte )?dafür,? dass (.+?) (an|aus|hoch|runter|auf|zu)(?:geht|gehen|fährt|fahren| ist| sind)[.!]*$", r"mach \1 \2"),
    (r"^ich (?:will|möchte|hätte gerne?),? dass (.+?) (an|aus|hoch|runter|auf|zu)(?:geht|gehen|fährt|fahren)([.!?]*)$", r"mach \1 \2\3"),
    (r"^(?:(?:wärst|wärest) du so (?:gut|nett|lieb)(?: und)?|(?:bitte )?vergiss (?:bitte )?nicht),? (.+?) (an|aus|ein|auf|zu|hoch|runter|ab)zu(machen|schalten|stellen|fahren|lassen|knipsen|drehen)([.!?]*)$", r"kannst du \1 \2\3\4"),
    (r"^sei so (?:gut|lieb|nett),? und (?=\w)", ""),
    # "Mach im Schlafzimmer Licht an, aber nur da": the order says it already.
    (r",? (?:aber )?(?:bitte )?nur (?:da|dort|hier)([.!?]*)$", r"\1"),
    # ---- the switch at another place of the sentence
    (rf"^((?:schalte?|drehe?|stelle?) (?!.*\b(?:alarm\w*|timer|wecker)\b)(?:.+ )?{_NOUN}(?: .+?)?(?: bitte)?) ab([.!]*)$", r"\1 aus\2"),
    (rf"^((?:mach|fahr|schalt)?e? ?(?:alle|sämtliche) {_NOUN}) ({_SPLIT_STATE}) (im (?:ganzen )?haus|überall)([.!]*)$", r"\1 \3 \2\4"),
    (rf"^aus(?: bitte)? ({_PREP} .+?),? (das licht|die lichter)([.!]*)$", r"\2 \1 aus\3"),
    (rf"^das licht,? das ({_PREP} [a-zäöüß]+),? ", r"das Licht \1 "),
    (r"\bbeide (\w*(?:lampen|leuchten|lichter|rollos|jalousien|rollläden|fenster))\b", r"beide \1"),
    (r"^licht bitte([.!]*)$", r"Licht an\1"),
    (r", (?:aber )?dafür (?=(?:das|die|den) )", " und "),
    # "Bad auf 23 und Wohnzimmer auf 21 Grad": the unit at the end counts for both.
    (r"\bauf (\d+(?:[.,]\d+)?|[a-zäöüß]+) (und (?:[a-zäöüß]+ ){1,5}auf (?:\d+(?:[.,]\d+)?|[a-zäöüß]+) ?(grad|prozent)\b)", lambda m: f"auf {m[1]} {m[3]} {m[2]}" if _number(m[1]) else m[0]),
    # ---- alarm clock, timer and reminder with the reason in front
    (r"\bdreiviertel (?=(?:ein|eins|zwei|drei|vier|fünf|sechs|sieben|acht|neun|zehn|elf|zwölf|\d{1,2})\b(?! stunden?))", "viertel vor "),
    (r"^(?:(?:stelle?|mach) )?(?:mir |uns )?(?:(?:den|einen) )?wecker (?:auf|um|für) (.+)$", r"Weck mich um \1"),
    (rf"^(?:stelle?|mach) (?:mir |uns )?für ((?:über)?morgen|{_WEEKDAY})( früh)? (?:einen|den) wecker (?:auf|um|für) (.+)$", r"Weck mich \1\2 um \3"),
    (r"^(?:ich muss|wir müssen) (.+?) (?:raus|aufstehen|hoch|los),? (?:also |bitte )?weck (mich|uns)(?: bitte)?[.!]*$", r"Weck \2 \1"),
    (rf"^((?:am {_WEEKDAY}|heute|morgen|übermorgen)(?: früh| abend| nachmittag)? um .+?) (?:hab|habe|haben) (?:ich|wir) (.+?)[,.]? (?:und |also )?erinner[en]? mich (?:bitte )?(?:dran|daran)[.!]*$", r"Erinnere mich \1 an \2"),
    (r"^(die|der|das) (\w+) (?:braucht|muss|dauert) (.+? (?:sekunden?|minuten?|stunden?|viertelstunde))(?: in den ofen| kochen| backen| ziehen)?,? (?:also )?(?:stelle?|mach) (?:mir |bitte |mal |dafür )*einen timer[.!]*$", r"Stell einen Timer für \1 \2 auf \3"),
    (r"^(?:gib (?:mir |uns )?laut|melde? dich|sag was),? (?=(?:wenn|sobald) )", "Sag mir Bescheid, "),
    # "wenn es im Bad 24 Grad hat" means reaching it. Only for a message: it switches nothing, and the answer says which way.
    (r"^(sag\b[\w ,]*bescheid,? (?:wenn|sobald) es (?:im|in der) \w+) ([\wäöüß]+ grad) (?:warm )?(?:hat|ist|sind|wird|erreicht)$", r"\1 über \2 ist"),
    (r"^((?:wenn|sobald) es (?:im|in der) \w+) ([\wäöüß]+ grad) (?:warm )?(?:hat|ist|sind|wird|erreicht)(?=,? sag\b[\w ]*bescheid$)", r"\1 über \2 ist"),
    (r"\b(wenn|sobald|falls) die garage (?=auf|zu|offen|geöffnet|geschlossen)", r"\1 das Garagentor "),
    (r"^(?:schreibe?|setze?|notiere?|pack)(?: bitte| mal)? auf (die|meine|unsere) ([\w -]*liste),? dass (?:ich|wir) (?:noch )?(.+?) (?:muss|müssen|soll|sollen)[.!]*$", r"Setz \3 auf \1 \2"),
    (rf"^((?:{_NUMBER} (?:sekunden?|minuten?|stunden?)|(?:eine )?(?:viertel|dreiviertel|halbe) ?stunde)) (?:timer |lang )?für (die|den|das) (\w+)[.!]*$", r"Stell einen Timer für \2 \3 auf \1"),
    (r"^timer (?:auf )?dreiviertel stunde[.!]*$", "Timer auf 45 Minuten"),
    (rf"^in ({_NUMBER} (?:minuten?|stunden?)) (?:bitte )?erinnern?,? (?:an )?(.+?)[.!]*$", r"Erinnere mich in \1 an \2"),
    (r"^(einkaufsliste|to-?do-?liste): ?(.+)$", r"Setz \2 auf die \1"),
    # ---- compass points and sides
    (r"\b(nord|süd|ost|west)(jalousie|rollladen|rollo|raffstore)n?\b", lambda m: f"{m[2].capitalize()} {m[1].capitalize()}"),
    (r"\b(nörd|süd|öst|west)liche[nr]? (jalousie|rollladen|rollo|raffstore)\b", lambda m: f"{m[2].capitalize()} {m[1].capitalize().replace('Ö', 'O').replace('Nörd', 'Nord')}"),
    # ---- fractions and halves
    (r"\bauf (?:drei viertel|dreiviertel)(?=[.!?]*$| (?:runter|hoch|zu|auf|stellen|dimmen|fahren)\b)", "auf 75 Prozent"),
    (r"\bauf (?:ein(?:en?)? )(viertel|drittel)(?! stunde)(?= |[.!?]*$)", lambda m: f"auf {'25' if m[1].lower() == 'viertel' else '33'} Prozent"),
    (r"\bauf die hälfte\b(?! der)", "auf 50 Prozent"),
))
# "Wenn ich Schmökerzeit sage, aktiviere Szene Lesen" teaches a word. It is no condition and never an order for now.
_LESSON = re.compile(r"^(?:immer )?wenn ich (?P<name>.{2,60}?) sage[,: ]+(?:dann )?(?:(?:aktiviere?|starte?|mache?|schalte?|stelle?) (?=(?:die )?(?:szene|stimmung)\b))?(?P<what>.+?)[.!]*$", _I)
_THERE = re.compile(r"\b(?:dort|da drüben|da)\b", _I)


def _number(word: str) -> bool:
    return word_number(word.lower()) is not None


def _corrected(text: str, places: str) -> str:
    """ "In der Küche, nein, im Bad", "auf 22, nein, 23 Grad": what was meant, in the place of the slip."""
    if not _SURE_MARK.search(text):
        return text
    value = re.search(rf"\bauf (?P<old>{_NUMBER})(?P<unit> ?(?:grad|prozent|%))?[ ,.]+(?P<mark>{_MARK})(?:auf )?(?P<new>{_NUMBER})(?= ?(?:grad|prozent|%)|[.!]*$)", text, _I)
    if value and _number(value["old"]) and _number(value["new"]) and _SURE_MARK.search(value["mark"]):
        rest = text[value.end():]
        unit = "" if re.match(r" ?(?:grad|prozent|%)", rest, _I) else value["unit"] or ""
        return f"{text[:value.start()]}auf {value['new']}{unit}{rest}"
    if places:
        place = re.search(rf"(?P<old>{places})(?P<state> (?:{_SPLIT_STATE}))?[ ,.]+(?P<mark>{_MARK})(?P<new>{places})", text, _I)
        # Without a word before it, this is an answer to somebody ("im Bad, nein, in der Küche").
        if place and place.start() > 0 and _SURE_MARK.search(place["mark"]):
            rest = text[place.end():]
            state = "" if re.match(rf" (?:{_SPLIT_STATE})\b", rest, _I) else place["state"] or ""
            return f"{text[:place.start()]}{place['new']}{state}{rest}"
    return text


@lru_cache(maxsize=8)
def _places(rooms: tuple[str, ...]) -> str:
    names = "|".join(re.escape(r) for r in sorted(rooms, key=len, reverse=True))
    return rf"\b{_PREP} (?:{names})\b" if names else ""


@lru_cache(maxsize=512)
def _written(text: str, rooms: tuple[str, ...], here: str, children: str) -> str:
    if lesson := _LESSON.match(text):
        name = lesson["name"].strip(" „“\"'")
        what = re.sub(r"^((?:die )?(?:szene|stimmung) .+?) (?:an|ein)$", r"\1", lesson["what"], flags=_I)
        return f"Merke dir: {name} bedeutet {what}"
    for pattern, said in _WRITTEN:
        text = pattern.sub(said, text)
    places = _places(rooms)
    if places:
        # "In der, im Flur": the first article was a slip.
        text = re.sub(rf"\b{_PREP},? (?={places})", "", text, flags=_I)
        text = _corrected(text, places)
        # "Alles Licht aus, nur der Flur bleibt an" is an exception like "außer im Flur".
        text = re.sub(rf"^(?P<all>.*\b(?:alle|alles|überall|ganzen haus)\b.*?\b(?:aus|an|zu|hoch|runter)),? (?:(?:und|aber) )?(?:nur )?(?:lass (?:es |das |sie )?(?P<in>{places})(?: \w+)?"
                      rf"|(?:der|die|das) (?P<name>{'|'.join(re.escape(r) for r in sorted(rooms, key=len, reverse=True))}) (?:bleibt|soll)) (?:an|aus|offen|oben|zu|hell)(?:lassen|bleiben)?(?P<end>[.!]*)$",
                      lambda m: f"{m['all']} außer {m['in'] or 'im ' + m['name']}{m['end']}", text, flags=_I)
        # "Mach das Licht im Wohnzimmer aus, aber nicht im Bad": the order names its room, so the rest is said already.
        apart = re.match(rf"^(?P<order>.*?(?P<one>{places}).*?),? (?:und |aber |nur )+(?:bitte )?nicht (?:das (?:licht )?)?(?P<two>{places})[.!]*$", text, _I)
        if apart and apart["one"].lower() != apart["two"].lower() and not re.search(r"\b(?:alle|alles|überall|haus|nicht|kein\w*)\b", apart["order"], _I):
            text = apart["order"]
        # "... aus, aber nicht die Stehlampe" is the exception "alle Lichter ... außer der Stehlampe".
        text = re.sub(rf"^(?:mache?|schalte?) (?:bitte |mal )*(?:das licht|die lichter)(?P<where> {places})? (?P<state>an|aus),? aber (?:bitte )?nicht (?P<art>das|die|den) (?P<what>[\wäöüß -]+?)[.!]*$",
                      lambda m: f"alle Lichter{m['where'] or (' ' + here if here else '')} {m['state']} außer {'der' if m['art'].lower() == 'die' else 'dem'} {m['what']}", text, flags=_I)
        # "Licht aus in Küche, Esszimmer und Büro": the switch belongs behind the last room, or only the first one gets it.
        names = "|".join(re.escape(r) for r in sorted(rooms, key=len, reverse=True))
        text = re.sub(rf"^(?P<head>.*{_NOUN}) (?P<state>{_SPLIT_STATE}) (?P<list>(?:im|in(?: der)?) (?:{names})(?:(?:, | und )(?:(?:im|in(?: der)?|auf der) )?(?:{names}))+)[.!]*$", r"\g<head> \g<list> \g<state>", text, flags=_I)
        if here:
            text = re.sub(rf"\bhier(?= und (?:auch )?{places})|(?<= und )hier(?= (?:{_SPLIT_STATE})\b)", here, text, flags=_I)
    if children:
        text = re.sub(r"\bbei den kindern\b|\bbeim kind\b", children, text, flags=_I)
    return re.sub(r"\s+", " ", text).strip()


def written(text: str, room_names: dict[str, str], here: str = "", children: str = "") -> str:
    """The sentence as it would be written down. here is "im Wohnzimmer", children the phrase for the only children's room."""
    return _written(text, tuple(sorted(room_names)), here, children) if text else text


# What people add to a finished order to say why. None of it refuses, delays or limits the order.
_WHY = tuple(re.compile(p, _I) for p in (
    r"(?:da|dort|hier|es|drin) (?:ist|sind) (?:ja |eh |jetzt |gerade |doch )*(?:keiner|niemand|kein mensch)(?: mehr)?(?: drin| da)?",
    r"(?:das|es|hier|die|der) (?:\w+ )?(?:ist|sind) (?:mir |uns |hier |einfach |so |echt |viel |etwas |ein bisschen |ganz schön )*(?:zu )?(?:grell|hell|dunkel|warm|kalt|laut|stickig|heiß|finster)(?: hier)?",
    r"(?:ich|wir) (?:komm|komme|kommen|geh|gehe|gehen|fahr|fahre|fahren|muss|müssen) (?:gleich |jetzt |kurz |mal |da |eben |dann )*(?:runter|hoch|rauf|raus|rein|heim|los|ins? \w+|in (?:die|den|das) \w+)",
    r"(?:ich|wir) (?:bin|sind) (?:da |hier |jetzt |dort |dann |schon |gleich )*(?:fertig|weg|durch|da)",
    r"(?:ich|wir) (?:seh|sehe|sehen) (?:hier |ja |da |so |fast )*(?:nichts|nix|kaum (?:was|etwas))(?: mehr)?",
    r"(?:die|der|das|unsere?|mein|meine) [a-zäöüß]+ (?:schläft|schlafen|gucken|schauen|beschweren sich|beschwert sich|blendet|warten|wartet|stört|kommt|kommen)(?: (?:schon|so|gleich|gerade|immer|wieder|rein|herein|uns|mich|mir|hier))*",
))
# "Ich geh ins Bad, mach mir da Licht an": the remark names the room the order calls "da".
_GO = re.compile(r"(?:ich|wir) (?:geh|gehe|gehen|bin|sind|komm|komme|kommen|muss|müssen) (?:jetzt |gleich |mal |kurz |schon )*(?:im|ins|in|in der|in die|in den|auf die|auf der|zum|zur) (?P<room>[a-zäöüß -]+?)(?: fertig| rüber| hoch| runter| durch| weg)?", _I)


def without_reason(text: str) -> str | None:
    """ "Mach das Licht aus, da ist keiner mehr" -> "Mach das Licht aus". None when the sentence holds no such reason."""
    head, comma, tail = text.strip(" .!").rpartition(", ")
    if not comma or len(head.split()) < 2 or "?" in head:
        return None
    return head if any(why.fullmatch(tail.strip()) for why in _WHY) else None


# "Wir wollen essen, mach Licht im Esszimmer": what the speaker is about to do, in front of a finished order.
_ABOUT_US = re.compile(r"es (?:zieht|regnet|gewittert|stürmt|schneit|tropft|donnert)(?: [\wäöüß]+){0,3}|(?:ich|wir) (?:will|wollen|möchten?|muss|müssen|fang\w*|gehe?n?|komme?n?|essen|kochen?|schauen?|gucken?|sehen?|esse|lese|lesen|arbeite\w*|bin|sind|dusche\w*|backe\w*)(?: [\wäöüß]+){0,6}", _I)


def after_remark(text: str, means_more: re.Pattern) -> str | None:
    """The order behind such a remark, None when the remark could change it ("Ich sagte, mach …", "Wir wollten nicht, …")."""
    remark, comma, order = text.strip(" .!").partition(", ")
    if not comma or "?" in text or "," in order or not re.match(rf"(?:{_VERB})e?\b", order, _I) or not _ABOUT_US.fullmatch(remark):
        return None
    said = re.sub(r"^(?:ich|wir) (?:will|wollen|möchten?|muss|müssen) ", "", remark, flags=_I)
    return None if means_more.search(said) or re.search(rf"{_NOUN}", remark, _I) else order


_BIT = r"(?:nur )?(?:noch )?(?:etwas|ein bisschen|ein bissl|bisschen|ein wenig|ein klein wenig|ein stück(?:chen)?|ein kleines stück|einen tick|einen spalt|ein klein bisschen|leicht|minimal)"
_AWAY = r"(?:weiter )?(?:hoch|rauf|runter|herunter|auf|zu|höher|tiefer|heller|dunkler|lauter|leiser|wärmer|kälter|mehr|weniger|dimmen|öffnen|schließen|(?:hoch|runter|herunter|auf|zu)(?:fahren|machen|drehen|dimmen|ziehen))"
_RARE_BIT = re.compile(rf"(?<!auf )\b(?:leicht|minimal|ein klein wenig|ein klein bisschen|ein kleines stück|einen tick)(?= {_AWAY}\b)", _I)
_BLIND_BIT = re.compile(rf"(?:bitte )?(?P<verb>öffne|schließe?) (?P<blind>(?:[a-zäöüß]+ ){{0,2}}(?:\w*rollos?|\w*roll[lo]?äden|\w*rolll?aden|jalousien?|raffstores?)(?: [a-zäöüß]+){{0,3}}?) {_BIT}", _I)
_WHOLE_WAY = re.compile(rf"(?=.*(?:fenster|tor|garage|tür|luke|kuppel)(?:s|en)?\b)(?:.* )?{_BIT} {_AWAY}|(?:öffne|schließe?) [^,]*(?:fenster|tor|garage|tür|luke|kuppel)\b[^,]* {_BIT}", _I)
_LOUDER_BY = re.compile(r"(?!.*\bauf \S+ (?:%|prozent))(?=.*\b(?:musik|lautstärke|radio)\b).*\b(?:\d+|[a-zäöüß]+) ?(?:%|prozent)(?: (?:im|in der|auf der) \w+)? (?:lauter|leiser|hoch|rauf|runter|höher|tiefer|mehr|weniger|erhöhen|verringern|senken|auf|zurück)", _I)
_COLD = re.compile(r"(?=.*\bheizung)(?=.*\b(?:um \d+(?: uhr|:\d+)|(?:in|für) \d+ (?:minuten?|stunden?|tagen?)|jeden|täglich|morgens?|abends?|nachts?|heute|übermorgen)\b).*\bauf (?P<n>\d+(?:[.,]\d+)?) ?(?:°|grad).*", _I)


def a_bit(text: str) -> str:
    """The rarer ways of saying "etwas", and "Öffne die Rollos etwas" with the way at its end: the forms that move one step."""
    text = _RARE_BIT.sub("etwas", text)
    match = _BLIND_BIT.fullmatch(text.strip(" .!"))
    return f"{match['blind']} etwas {'hoch' if match['verb'].lower() == 'öffne' else 'runter'}" if match else text


def no_step(text: str) -> str | None:
    """What to answer where nothing can move by a step. "Fenster etwas öffnen" must not open it all the way."""
    said = text.strip(" .!?")
    if _WHOLE_WAY.fullmatch(said):
        return "Nur ein Stück weit geht das nicht. Nennen Sie mir bitte eine Prozentzahl. Ich habe nichts bewegt."
    if _LOUDER_BY.fullmatch(said):
        return "Lauter und leiser geht nur in festen Stufen. Sagen Sie zum Beispiel: Musik etwas lauter, oder Musik auf 20 Prozent."
    if (cold := _COLD.fullmatch(numbers(said.lower()))) and 5 <= float(cold["n"].replace(",", ".")) < FROST_C:
        return f"Bei {cold['n'].replace('.', ',')} Grad drohen Frostschäden. Das stelle ich nur ein, wenn Sie es ohne Uhrzeit und Dauer sagen und bestätigen."
    return None


def over_there(text: str, room_names: dict[str, str], phrase) -> str | None:
    """ "Ich bin im Büro fertig, da kann das Licht aus" -> "im Büro kann das Licht aus"."""
    remark, comma, order = text.strip(" .!").partition(", ")
    if not comma or not (gone := _GO.fullmatch(remark.strip())) or not _THERE.search(order) or re.search(r"\b(?:ist|sind|war|waren|brennt|läuft|steht|stehen|geht|gehen)\b", order, _I):
        return None
    room = room_names.get(re.sub(r"^(?:der|die|das|den) ", "", gone["room"].lower()))
    return _THERE.sub(phrase(room), order, count=1) if room else None


# "Am Friday", "Friday um acht": then the name of Friday may be the day.
_DAY_BEFORE = re.compile(r"\b(?:am|bis|ab|jeden|nächste[nr]?|kommende[nr]?|diesen|heute|morgen|übermorgen|und|oder|\w+tag|mittwoch)[ ,]*$", _I)
_DAY_AFTER = re.compile(r"[ ,]*(?:um|ab|gegen|früh|morgens?|mittags?|nachmittags?|abends?|nachts?)\b", _I)
_HELLO = re.compile(r"\W*(?:guten (?:morgen|tag|abend)|danke|bitte)[ ,]*", _I)  # "Hallo Jarvis" is the wake word itself.


_BEGUN = re.compile(rf"\W*(?:{_VERB})e?(?: bitte| mal| doch)*", _I)


def without_name(text: str, name: str) -> str:
    """ "Mach bitte, Jarvis, das Licht aus": the name set off as an address is no part of the order. name is a pattern."""
    for match in re.finditer(rf"(?P<lead>^|,)?\s*\b(?:{name})\b\s*(?P<tail>[,.!])\s*(?=\w)", text, _I):
        before, after = text[:match.start()], text[match.end():]
        greeted = _HELLO.fullmatch(before) is not None
        if not greeted and (match["lead"] != "," or _DAY_BEFORE.search(before) or _DAY_AFTER.match(after)):
            continue
        complete = greeted or re.search(rf"\b(?:{_SPLIT_STATE})$", before.strip(), _I)
        return f"{before.strip(' ,')}{',' if complete else ''} {after}"
    # The recognition does not write every comma: "Mach bitte Jarvis das Licht aus".
    if (match := re.search(rf"\s\b(?:{name})\b,?\s+(?=\w)", text, _I)) and _BEGUN.fullmatch(text[:match.start()]) and not _DAY_AFTER.match(text[match.end():]):
        return f"{text[:match.start()]} {text[match.end():]}"
    return text


def in_room(text: str, place: str) -> str | None:
    """The sentence with "dort" or "da" spelt out. "Da" counts only where it stands for a place inside an order."""
    changed = re.sub(r"\b(?:dort|da drüben|da)\b(?! (?:ist|sind|war|hat|kommt|geht|steht|wird|muss|kann man)\b)", place, text, count=1, flags=_I)
    return changed if changed != text else None
