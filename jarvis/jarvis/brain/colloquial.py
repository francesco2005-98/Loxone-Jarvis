"""How it is said at home, turned into how Jarvis knows it: "Im Bad kann das Licht aus" -> "licht im bad aus".

Every rule describes a whole sentence, or a whole part before or after "und". Anything more in it, a "nicht", a time
or a condition, and no rule applies; the sentence then takes its usual way as it was said.
"""

from __future__ import annotations

import re
from functools import lru_cache

from . import normalize

_PREP = r"(?:im|in|in der|in dem|in den|auf der|auf dem|am|an der|bei der|beim)"
_BLIND = r"(?:rollos?|rollläden|rolläden|rollladen|rolladen|jalousien?|raffstores?|storen|beschattung|verschattung)"
_LIGHT = r"(?:licht|lichter|beleuchtung|lampen?|deckenlicht)"
_A_BIT = r"(?:etwas|ein bisschen|bisschen|ein wenig|ein klein wenig|ein stück|noch etwas|noch ein bisschen)"
_VERY = r"(?:so|viel zu|viel|zu|echt|aber|ja|ganz schön|ziemlich|richtig|total|ganz|sehr|recht|wirklich|schon|langsam|mir|uns|hier|einfach|bisschen|ein|etwas)"
_ASK = r"(?:kannst du|könntest du|würdest du|magst du)"
_NEED = r"(?:brauche ich|brauch ich|brauchen wir|ist|gibt es)"
_N = r"(?P<n>\d+(?:\.\d+)?)"
_GROCERIES = (r"(?:milch|butter|brot|brötchen|toast|eier|käse|wurst|schinken|joghurt|quark|sahne|kaffee|tee|zucker|mehl|salz|pfeffer|öl|essig|nudeln|reis|kartoffeln|"
              r"tomaten|gurken?|paprika|zwiebeln|knoblauch|salat|möhren|karotten|äpfel|bananen|zitronen|orangen|beeren|obst|gemüse|fleisch|hackfleisch|hähnchen|fisch|"
              r"wasser|saft|bier|wein|cola|limo|chips|schokolade|kekse|müsli|haferflocken|marmelade|honig|toilettenpapier|klopapier|küchenrolle|taschentücher|müllbeutel|"
              r"spülmittel|spülmaschinentabs|waschmittel|seife|shampoo|duschgel|zahnpasta|windeln|batterien|katzenfutter|hundefutter|backpulver|hefe)")

# (whole sentence, what it means). {in} is a room with its little word, {l} a light, {b} blinds.
_RULES: tuple[tuple[str, str], ...] = (
    # ---- light
    (r"(?:schalt|schalte|dreh|knips|knipse) {in}(?: das| die)? {l}", "licht {in} an"),
    (r"(?:mach|mache)(?: es)? {in}(?: es)?(?: wieder)? hell", "licht {in} an"),
    (r"(?:mach|mache)(?: es)? {in}(?: es)?(?: wieder)? (?:dunkel|finster)", "licht {in} aus"),
    (r"(?:ich|wir) (?:möchten?|will|wollen|brauchen?|hätten? gern|hätten? gerne) {in} (?:das )?licht(?: haben| an)?", "licht {in} an"),
    (r"(?:es ist )?{in}(?: ist es)?(?: {very})* zu (?:dunkel|finster|düster)", "{in} ist es zu dunkel"),
    (r"(?:es ist )?{in}(?: ist es)?(?: {very})* (?:dunkel|finster|düster|zappenduster|stockdunkel)", "licht {in} an"),
    (r"ich seh(?:e)? {in}(?: ja| gar| fast| überhaupt)* (?:nichts|nix|kaum was|kaum etwas)(?: mehr)?", "licht {in} an"),
    (r"{in} (?:sieht man|sehe ich|seh ich|sehen wir)(?: ja| gar| fast| überhaupt)* (?:nichts|nix|kaum was|kaum etwas)(?: mehr)?", "licht {in} an"),
    (r"(?:lass|lasse) {in} das licht (?:an|angehen)", "licht {in} an"),
    (r"{in}(?: {need})? kein licht mehr(?: nötig)?", "licht {in} aus"),
    (r"(?:ich brauche|wir brauchen) {in} kein licht mehr", "licht {in} aus"),
    (r"(?:lösch|lösche|lösch bitte) (?:das|alle) {l}(?: {in})?", "licht {in} aus"),
    (r"{in} (?:kann|darf|soll|sollte|könnte)(?: jetzt| wieder| auch| dann)*(?: das| alles| die)? {l}(?: jetzt| wieder| dann)* (?P<s>an|aus)(?:gehen|sein|gemacht werden|geschaltet werden)?", "licht {in} {s}"),
    (r"(?:das|die) {l} {in} (?:kann|darf|soll|sollte|muss|könnte)(?: jetzt| wieder| auch| dann)* (?P<s>an|aus)(?:gehen|sein|gemacht werden|geschaltet werden)?", "licht {in} {s}"),
    (r"(?:dimm|dimme|stell|stelle|mach|setz|regel|regle) {in} das {l} auf {n} prozent(?: runter| hoch)?", "licht {in} auf {n} prozent"),
    (r"das {l} {in} (?:soll|sollte|kann|darf|bitte)(?: nur)? auf {n} prozent(?: gehen| leuchten)?", "licht {in} auf {n} prozent"),
    (r"{in} (?:reichen|genügen)(?: mir| uns)? {n} prozent(?: licht)?", "licht {in} auf {n} prozent"),
    # ---- blinds
    (r"(?:die|das|der|den) (?P<b>{b}) {in} (?:müssen|muss|sollen|soll|können|kann|dürfen|darf)(?: jetzt| wieder| auch| dann)* (?P<s>hoch|rauf|runter|herunter|auf|zu)(?:gehen|fahren|gefahren werden|gemacht werden|sein)?", "{blind} {in} {s}"),
    (r"(?:mach|mache|fahr|fahre|zieh|lass)? ?{in}(?: die| das| den)? (?P<b>{b})(?: wieder)? (?P<s>hoch|rauf|runter|herunter|auf|zu)", "mach die {blind} {in} {s}"),
    (r"(?:mach|mache|fahr|fahre|stell)? ?{in}(?: die| das| den)? (?P<b>{b}) auf {n} prozent", "{blind} {in} auf {n} prozent"),
    (r"(?:lass|lasse|fahr|fahre)(?: {in})? (?:die|das|den) (?P<b>{b})(?: {in})? nach unten", "{blind} {in} runter"),
    (r"(?:lass|lasse|fahr|fahre)(?: {in})? (?:die|das|den) (?P<b>{b})(?: {in})? nach oben", "{blind} {in} hoch"),
    (r"(?:schließ|schließe)(?: {in})? die (?P<b>{b})(?: {in})?(?: zu)?", "mach die {blind} {in} zu"),
    (r"(?:öffne|öffnen)(?: {in})? die (?P<b>{b})(?: {in})?(?: auf)?", "mach die {blind} {in} auf"),
    (r"(?:verdunkel|verdunkle|verdunkeln|abdunkeln) {in}|{in} (?:verdunkeln|abdunkeln)|(?:mach|mache) {in} die {b} dicht", "rollos {in} runter"),
    (r"{in} (?:blendet|scheint|knallt|brennt)(?: mir| uns)?(?: die)?(?: ganze)? sonne(?: so| voll)*(?: rein| herein)?(?: mir ins gesicht)? (?:mach|fahr|lass)(?: bitte)? (?:die|das|den) (?P<b>{b}) (?P<s>runter|zu)", "{blind} {in} {s}"),
    # ---- heating
    (r"{in} (?:soll|sollte|sollen)(?: es| er| sie)? {n} grad(?: warm)?(?: haben| sein| werden)?", "{in} auf {n} grad heizen"),
    (r"(?:{ask} )?(?:die heizung |die temperatur )?{in} auf {n} grad (?:stellen|heizen|machen|drehen|setzen)", "{in} auf {n} grad heizen"),
    (r"{in} ist es(?: {very})* (?P<k>kalt|kühl|frisch|eisig|eiskalt|arschkalt|saukalt)", "{in} ist es zu kalt"),
    (r"{in} ist es(?: {very})* (?P<k>warm|heiß|stickig warm)", "{in} ist es zu warm"),
    (r"(?:dreh|drehe|mach|mache|stell|stelle) die heizung {in}(?: (?P<a>{bit}))? (?:auf|hoch|höher|rauf|stärker|wärmer)", "mach es {in} {a} wärmer"),
    (r"(?:dreh|drehe|mach|mache|stell|stelle) die heizung {in}(?: (?P<a>{bit}))? (?:runter|herunter|zurück|niedriger|tiefer|schwächer|kälter)", "mach es {in} {a} kälter"),
    (r"(?:(?:mach|mache) )?(?:es )?{in}(?: es)? (?P<a>{bit}) (?P<s>wärmer|kälter|kühler)", "mach es {in} {a} {s}"),
    (r"{in} (?:könnte|dürfte|sollte|darf|kann|soll) es(?: ruhig| gern| gerne)*(?: (?P<a>{bit}))? (?P<s>wärmer|kälter|kühler|heller|dunkler) (?:sein|werden)", "mach es {in} {a} {s}"),
    # ---- questions
    (r"(?:ist|brennt) {in}(?: noch| eigentlich| gerade)*(?: das)? licht(?: an)?", "ist {in} noch licht an"),
    (r"hab(?:e)? ich(?: {in})? das licht(?: {in})? (?:an|aus|brennen)(?: ?gelassen| ?gemacht| ?geschaltet)", "ist das licht {in} an"),
    (r"hab(?:e)? ich (?P<g>(?:das|die|der) [a-zäöüß]+)(?: {in})? (?:zu|auf|offen)(?: ?gelassen| ?gemacht)", "ist {g} {in} zu"),
    (r"wo (?:ist|brennt)(?: denn| überall| eigentlich| noch)* licht(?: an)?", "wo ist noch licht an"),
    (r"(?:schau|guck|sieh|prüf|prüfe|check|schau nach|sieh nach|guck nach|sag mir|weißt du)(?: mal)?(?: bitte)?(?: nach)? ob (?P<what>.+) (?P<v>ist|sind|läuft|laufen|brennt|steht|stehen)", "{v} {what}"),
    (r"(?:sag|sage|verrat)(?: mir| uns) (?P<how>wie (?:warm|kalt|spät|hell)) es(?P<rest>.*?) ist", "{how} ist es {rest}"),
    (r"(?:welche|was für eine) temperatur (?:hat es|haben wir|ist es|ist|herrscht|hat es gerade|haben wir gerade) {in}(?: gerade)?", "wie warm ist es {in}"),
    (r"wie stehen die (?P<b>{b}) {in}|(?:wie ist|was ist) der stand der (?P<b2>{b}) {in}", "sind die rollos {in} offen"),
    (r"(?:sag|sage|nenn|nenne)(?: mir| uns)? die (?:uhrzeit|zeit)|(?:wie viel|wieviel) uhr haben wir(?: es)?(?: gerade| denn)?|wie spät haben wir(?: es)?(?: gerade| denn)?", "wie spät ist es"),
    (r"wie lange (?:geht|dauert|braucht)(?: denn)? der timer(?: denn)?(?: noch)?", "wie lange läuft der timer noch"),
    (r"wie viel strom (?:brauchen wir|brauche ich|verbrauchen wir|verbraucht das haus|braucht das haus|zieht das haus|ziehen wir)(?: gerade| im moment| momentan| aktuell| jetzt)?", "wie viel strom verbrauchen wir gerade"),
    (r"wie viel(?: strom)? (?:produziert|liefert|bringt|erzeugt|macht)(?: gerade)? (?:die|unsere) (?:solaranlage|photovoltaik|photovoltaikanlage|pv|pv anlage|solar)(?: gerade| im moment| aktuell| momentan)?", "wie viel strom produzieren wir gerade"),
    # ---- two orders in one breath
    (r"(?P<x>(?:mach |mache |schalt |schalte )?(?:das |die )?(?:{l}|{b})(?: {in})? (?:an|aus|hoch|runter|auf|zu))[ ,]+(?P<y>(?:mach |fahr )?(?:das |die )?(?:{l}|{b})(?: {in})? (?:an|aus|hoch|runter|auf|zu))", "{x} und {y}"),
    # ---- the rest
    (r"(?:weck|wecke) mich früh um (?P<t>.+)", "weck mich morgen früh um {t}"),
    (r"(?:pausiere|pausier|halte|halt) die musik(?: an)?", "musik pause"),
    (r"(?:wir brauchen|ich brauche|es fehlt|es fehlen|uns fehlt|uns fehlen)(?: noch| wieder| auch| neue| neuen| frische| frisches| mehr)* (?P<w>{g}(?:(?: und)? {g})*)", "setz {w} auf die einkaufsliste"),
)
_FILL = {"l": _LIGHT, "b": _BLIND, "very": _VERY, "bit": _A_BIT, "ask": _ASK, "need": _NEED, "n": _N, "g": _GROCERIES}


@lru_cache(maxsize=4)
def _compiled(rooms: tuple[str, ...]) -> list[tuple[re.Pattern, str]]:
    names = "|".join(re.escape(r) for r in sorted(rooms, key=len, reverse=True)) or r"(?!)"
    place = rf"(?:{_PREP} (?:{names})|hier(?: drin| drinnen)?)"
    out = []
    for rule, meaning in _RULES:
        count = 0

        def slot(match: re.Match) -> str:
            nonlocal count
            if match[1] != "in":
                return _FILL[match[1]]
            count += 1
            return f"(?P<in{count}>{place})"

        out.append((re.compile(re.sub(r"\{(\w+)\}", slot, rule)), meaning))
    return out


def _whole(text: str, rules: list[tuple[re.Pattern, str]]) -> str | None:
    for pattern, meaning in rules:
        match = pattern.fullmatch(text)
        if match is None:
            continue
        found = {name: value or "" for name, value in match.groupdict().items()}
        found["in"] = next((v for k, v in found.items() if re.fullmatch(r"in\d", k) and v), "")
        found["blind"] = found.get("b") or found.get("b2") or "rollos"
        for name in ("a", "s", "n"):
            found.setdefault(name, "")
        return " ".join(re.sub(r"\{(\w+)\}", lambda m: found[m[1]], meaning).split())
    return None


def meant(text: str, rooms) -> str | None:
    """The sentence as Jarvis knows it, or None when it is not one of these."""
    rules = _compiled(tuple(sorted(rooms)))
    # "Lichtküche an", "Das Lichtesszimmer": two words the recognition wrote as one.
    apart = re.sub(rf"\b(licht|beleuchtung|rollos?|heizung)({'|'.join(re.escape(r) for r in rooms if len(r) > 2) or '(?!)'})\b", r"\1 \2", text, flags=re.I)
    # As it was said first: the normal form drops "wir brauchen" and "kannst du", which decide some of the rules.
    said = normalize.numbers(" ".join(re.findall(r"[a-zäöüß]+|\d+(?:[.,]\d+)?", apart.lower().replace("%", " prozent ").replace("°", " grad "))))
    for form in (said, normalize.basic(apart)):
        form = re.sub(rf"^{normalize.WAKE}\b\s*|\s*\b{normalize.WAKE}$", "", form)
        said = " ".join(re.sub(r"\b(?:bitte|mal|doch|eben|kurz|danke|jetzt)\b", " ", form).split())
        if (whole := _whole(said, rules)) is not None:
            return whole
    if apart != text:
        return apart
    parts = re.split(r" und (?:dann )?", said)
    if not 1 < len(parts) < 4:
        return None
    found = [_whole(part, rules) for part in parts]
    return " und ".join(new or part for new, part in zip(found, parts, strict=True)) if any(found) else None
