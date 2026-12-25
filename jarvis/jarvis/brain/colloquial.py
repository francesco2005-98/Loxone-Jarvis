"""How it is said at home, turned into how Jarvis knows it: "Im Bad kann das Licht aus" -> "licht im bad aus".

Every rule describes a whole sentence, or a whole part before or after "und". Anything more in it, a "nicht", a time
or a condition, and no rule applies; the sentence then takes its usual way as it was said.
"""

from __future__ import annotations

import re
from functools import lru_cache

from . import normalize, saying

_PREP = r"(?:im|in|in der|in dem|in den|auf der|auf dem|am|an der|bei der|beim)"
_BLIND = r"(?:rollos?|rollläden|rolläden|rollladen|rolladen|jalousien?|raffstores?|storen|beschattung|verschattung)"
_LIGHT = r"(?:licht|lichter|beleuchtung|lampen?|deckenlicht)"
_A_BIT = r"(?:etwas|ein bisschen|bisschen|ein wenig|ein klein wenig|ein stück|noch etwas|noch ein bisschen)"
_VERY = r"(?:so|schön|viel zu|viel|zu|echt|aber|ja|ganz schön|ziemlich|richtig|total|ganz|sehr|recht|wirklich|schon|langsam|mir|uns|hier|einfach|bisschen|ein|etwas)"
_FINE = r"(?!.*(?<!ganz )\bschön\b)"  # "Mir ist schön warm" is content, "mir ist ganz schön warm" is not.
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
    (r"(?:ich|wir) (?:möchten?|will|wollen|brauch(?:e|en)?|hätten? gern|hätten? gerne) {in} (?:das )?licht(?: haben| an)?", "licht {in} an"),
    (r"(?:es ist )?{in}(?: ist es)?(?: {very})* zu (?:dunkel|finster|düster)", "{in} ist es zu dunkel"),
    (r"(?:es ist )?{in}(?: ist es)?(?: {very})* (?:dunkel|finster|düster|zappenduster|stockdunkel)", "~licht {in} an"),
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
    (r"{in} ist es(?: {very})* (?P<k>kalt|kühl|frisch|eisig|eiskalt|arschkalt|saukalt)", "~{in} ist es zu kalt"),
    (r"{in} ist es(?: {very})* (?P<k>warm|heiß|stickig warm)", "~{in} ist es zu warm"),
    (r"(?:dreh|drehe|mach|mache|stell|stelle) die heizung {in}(?: (?P<a>{bit}))? (?:hoch|höher|rauf|stärker|wärmer)", "mach es {in} {a} wärmer"),
    (r"(?:dreh|drehe) die heizung {in}(?: (?P<a>{bit}))? auf", "mach es {in} {a} wärmer"),  # "Stell die Heizung im Bad auf" is half a sentence.
    (r"(?:dreh|drehe|mach|mache|stell|stelle) die heizung {in}(?: (?P<a>{bit}))? (?:runter|herunter|zurück|niedriger|tiefer|schwächer|kälter)", "mach es {in} {a} kälter"),
    (r"(?:(?:mach|mache) )?(?:es )?{in}(?: es)? (?P<a>{bit}) (?P<s>wärmer|kälter|kühler)", "mach es {in} {a} {s}"),
    (r"{in} (?:könnte|dürfte|sollte|darf|kann|soll) es(?: ruhig| gern| gerne)*(?: (?P<a>{bit}))? (?P<s>wärmer|kälter|kühler|heller|dunkler) (?:sein|werden)", "mach es {in} {a} {s}"),
    # ---- questions
    (r"(?:ist|brennt) {in}(?: noch| eigentlich| gerade)*(?: das)? licht(?: an)?", "ist {in} noch licht an"),
    (r"hab(?:e)? ich(?: {in})? das licht(?: {in})? (?:an|aus|brennen)(?: ?gelassen| ?gemacht| ?geschaltet)", "ist das licht {in} an"),
    (r"hab(?:e)? ich (?P<g>(?:das|die|der) [a-zäöüß]+)(?: {in})? (?:zu|auf|offen)(?: ?gelassen| ?gemacht)", "ist {g} {in} zu"),
    (r"wo (?:ist|brennt)(?: denn| überall| eigentlich| noch)* licht(?: an)?", "wo ist noch licht an"),
    (r"(?:{ask} |kannst du )(?:nachsehen|nachschauen|gucken|schauen|prüfen|nachgucken) ob (?P<what>.+) (?P<v>ist|sind|läuft|laufen|brennt|steht|stehen)", "{v} {what}"),
    (r"(?:schau|guck|sieh|prüf|prüfe|check|schau nach|sieh nach|guck nach|sag mir|weißt du)(?: mal)?(?: bitte)?(?: nach)? ob (?P<what>.+) (?P<v>ist|sind|läuft|laufen|brennt|steht|stehen)", "{v} {what}"),
    (r"(?:sag|sage|verrat)(?: mir| uns)? (?P<how>wie (?:warm|kalt|spät|hell)) es(?P<rest>.*?) ist", "{how} ist es {rest}"),
    (r"(?:welche|was für eine) temperatur (?:hat es|haben wir|ist es|ist|herrscht|hat es gerade|haben wir gerade) {in}(?: gerade)?", "wie warm ist es {in}"),
    (r"wie stehen die (?P<b>{b}) {in}|(?:wie ist|was ist) der stand der (?P<b2>{b}) {in}", "sind die rollos {in} offen"),
    (r"(?:sag|sage|nenn|nenne)(?: mir| uns)? die (?:uhrzeit|zeit)|(?:wie viel|wieviel) uhr haben wir(?: es)?(?: gerade| denn)?|wie spät haben wir(?: es)?(?: gerade| denn)?", "wie spät ist es"),
    (r"wie lange (?:geht|dauert|braucht)(?: denn)? der timer(?: denn)?(?: noch)?", "wie lange läuft der timer noch"),
    (r"wie viel strom (?:brauchen wir|brauche ich|verbrauchen wir|verbraucht das haus|braucht das haus|zieht das haus|ziehen wir)(?: gerade| im moment| momentan| aktuell| jetzt)?", "wie viel strom verbrauchen wir gerade"),
    (r"wie viel(?: strom)? (?:produziert|liefert|bringt|erzeugt|macht)(?: gerade)? (?:die|unsere) (?:solaranlage|photovoltaik|photovoltaikanlage|pv|pv anlage|solar)(?: gerade| im moment| aktuell| momentan)?", "wie viel strom produzieren wir gerade"),
    # ---- two orders in one breath
    (r"(?P<x>(?:mach |mache |schalt |schalte )?(?:das |die )?(?:{l}|{b})(?: {in})? (?:an|aus|hoch|runter|auf|zu))[ ,]+(?P<y>(?:mach |fahr )?(?:das |die )?(?:{l}|{b})(?: {in})? (?:an|aus|hoch|runter|auf|zu))", "{x} und {y}"),
    # ---- light, said without its verb or with another one
    (r"{l}(?: {in})? weg", "licht {in} aus"),
    (r"(?:ist|wird) das (?:{very} )*(?:dunkel|finster|düster)(?: hier)?(?: drin| drinnen)?", "!licht an"),
    (r"(?:dimm|dimme) auf {n}(?: prozent)?", "=licht auf {n} prozent"),
    (r"(?:mach )?halbes licht(?: {in})?", "licht {in} auf 50 prozent"),
    (r"{room} (?:volle helligkeit|volles licht|ganz hell)", "licht {in} auf 100 prozent"),
    (r"(?:ich|wir) seh(?:e|en)? {in}(?: ja| gar| fast| überhaupt)* (?:nichts|nix|kaum was|kaum etwas)(?: mehr)? (?:mach|dreh) (?:es |das licht )?(?:{bit} )?heller", "mach es {in} heller"),
    # ---- moods named by a word for the night or the cinema
    (r"(?:mach |stell )?(?:{room}|{in}) auf (?P<x>kino|lesen|nacht|gemütlich|kochen|fernsehen|party)", "=szene {x} {in}"),
    (r"mach auf (?P<x>kino|lesen|nacht|gemütlich|kochen|fernsehen|party)", "=szene {x}"),
    (r"(?:mach )?(?:das )?nachtlicht(?: {in})?(?: an)?", "szene nacht {in}"),
    (r"(?:(?:mach|mache|schalte?) )?{room} (?P<s>an|aus)|{room2} (?:kannst du|könntest du|darfst du) (?P<s2>an|aus)(?:machen|schalten)", "=licht {in} {s}"),
    (r"(?:mach|mache) (?:mir |uns )?{room}(?: schön| richtig| ganz)? hell", "licht {in} an"),
    (r"(?:also )?{in}(?: (?:da|dort))? (?:bräuchte|brauche|brauch|bräuchten|brauchen) (?:ich|wir)(?: noch| etwas| ein bisschen)? licht", "licht {in} an"),
    (r"(?:{ask} )?{in}(?: noch| etwas| ein bisschen)? licht(?: machen)?|{ask} licht {in2} machen", "=licht {in} an"),
    (r"(?:mach|mache) (?:mir|uns) {in} licht(?: an)?", "licht {in} an"),
    (r"(?:das |die )?{l}(?: {in})? (?:(?:brauchen wir|brauche ich|brauch ich) nicht|braucht (?:da |dort |hier )?(?:keiner|niemand)) mehr(?: mach (?:es |sie )?aus)?", "licht {in} aus"),
    (r"(?:mach )?(?:volle beleuchtung|volle helligkeit|volles licht)(?: {in})?|{in2} volle (?:beleuchtung|helligkeit)", "licht {in} auf 100 prozent"),
    (r"(?:nur )?(?:ganz |sehr )?wenig licht {in} (?:so |etwa )?(?:auf )?{n} prozent", "licht {in} auf {n} prozent"),
    (r"{n} prozent (?P<more>mehr|weniger) licht(?: {in})?", "licht {in} um {n} prozent {more}"),
    (r"(?P<raise>erhöhe?|steigere?|senke?|verringere?|reduzier|reduziere) (?:die helligkeit|das {l})(?: {in})?(?: um {n} prozent| {bit})?(?: {in2})?", "licht {in} {n} {raise}"),
    (r"{in} (?:deutlich|viel|wesentlich|merklich) (?P<s>heller|dunkler)", "mach es {in} viel {s}"),
    (r"(?:mach |stell )?(?:das |die )?{l}(?: {in})? auf {n} prozent (?:runter|hoch|herunter)(?:dimmen|drehen|stellen|fahren)?", "licht {in} auf {n} prozent"),
    (r"(?:mach|mache) {in} alles (?:dunkel|finster)", "licht {in} aus"),
    (r"nur(?: noch)? halb so (?:viel licht|hell) {in}|{in2} nur(?: noch)? halb so (?:viel licht|hell)", "mach es {in} halb so hell"),
    (r"{room} dunkel machen", "=licht {in} aus"),
    (r"{room} hell machen", "=licht {in} an"),
    (r"(?:gib|gebt)(?: mir| uns)? (?:etwas |ein bisschen )?licht {in}", "licht {in} an"),
    (r"(?:ich |wir )?{in} (?:brauche|brauch|brauchen|bräuchte|hätte|will|möchte) (?:ich |wir )?(?:gern |gerne )?(?:etwas |ein bisschen )?mehr licht", "mach es {in} heller"),
    (r"(?:mach |stell |dimm )?(?:das |die )?{l} {in} auf (?:halbe (?:kraft|helligkeit|stärke)|die hälfte)", "licht {in} auf 50 prozent"),
    (r"(?:dimm|dimme) {room}(?: runter| hoch)? auf {n}(?: prozent)?(?: runter| hoch)?", "licht {in} auf {n} prozent"),
    (r"(?:dreh|drehe|regel|regle|dimm|dimme) (?:das |die )?{l} {in} (?P<a>{bit}) (?:runter|herunter|zurück)", "mach es {in} {a} dunkler"),
    (r"(?:dreh|drehe|regel|regle|dimm|dimme) (?:das |die )?{l} {in} (?P<a>{bit}) (?:hoch|rauf|auf)", "mach es {in} {a} heller"),
    (r"{in} blendet(?: mich| uns)?(?: das| die)? {l}|(?:das |die )?{l} {in2} blendet(?: mich| uns)?", "mach es {in} dunkler"),
    # ---- moods by the purpose of the light
    (r"(?:(?:ich|wir) (?:gucken?|schauen?|sehen?|machen?)(?: \w+){1,3} )?(?:mach )?(?:das )?kinolicht(?: {in})?(?: an)?", "stimmung kino {in}"),
    (r"(?:mach )?(?:{in} )?(?:das |mein )?leselicht(?: {in2})?(?: an)?", "stimmung lesen {in}"),
    (r"(?:mach )?(?:{in} )?(?:das )?kochlicht(?: {in2})?(?: an)?", "stimmung kochen {in}"),
    (r"(?:ich|wir) (?:möchten?|will|wollen) (?:hier )?(?P<x>lesen|essen|kochen|arbeiten|putzen|fernsehen) mach (?:mir |uns )?(?:das |ein )?(?:passende[s]?|richtige[s]?) licht(?: an)?", "stimmung {x}"),
    (r"(?:mach |stell )?(?:die )?lichtszene (?P<x>[a-zäöüß]+)(?: {in})?(?: an| ein)?", "szene {x} {in}"),
    (r"(?:{ask} |mach )?es(?: {in})?(?: {bit})? gemütlicher(?: machen)?", "mach es {in} gemütlich"),
    (r"(?:mach|mache|schalte?)(?: hier)? (?P<s>an|aus)", "=mach es {s}"),
    # ---- blinds
    (r"(?:die )?(?P<b>{b})(?: {in})? (?:wieder|nochmal|alle) (?P<s>hoch|rauf|runter|herunter|auf|zu)", "{blind} {in} {s}"),
    (r"{ask} {in}(?: die| das| den)? (?P<b>{b}) (?P<s>hoch|rauf|runter|herunter|auf|zu)(?:machen|fahren|lassen|ziehen)", "{blind} {in} {s}"),
    (r"(?:mach )?(?:die )?{b}(?: {in})? dicht(?: machen)?|(?:mach|mache) (?:{in2} dicht|dicht {in3})", "rollos {in} runter"),
    (r"(?:verdunkel|verdunkle) {room}|{room2} (?:verdunkeln|abdunkeln)", "rollos {in} runter"),
    (r"(?:lass|lasse)(?: etwas| ein bisschen)? licht (?:rein|herein)(?: {in})?(?: (?:mach )?(?:die |das |den )?{b} (?:hoch|auf))?", "rollos {in} hoch"),
    (r"(?:lass|lasse)(?: etwas| ein bisschen)? (?:sonne|sonnenlicht|tageslicht|licht)(?: rein| herein)? (?:ins|in die|in den) {room}(?: rein| herein)?", "rollos {in} hoch"),
    (r"(?:mich|uns) blendet(?: hier)? die sonne(?: (?:mach|tu) (?:was|etwas))?", "die sonne blendet"),
    (r"{ask}(?: {in})?(?: die| das| den)? (?P<b>{b})(?: {in2})? (?P<s>hoch|rauf|runter|herunter|auf|zu)(?:machen|fahren|lassen|ziehen)", "{blind} {in} {s}"),
    # ---- heating
    (r"(?:{in}|{room}) auf {n} grad (?:stellen|heizen|machen|drehen|setzen)", "heizung {in} auf {n} grad"),
    (r"(?:{in}|{room})(?: um)? (?:ein|1) grad (?P<more>mehr|weniger|wärmer|kälter|kühler|runter|hoch|rauf|höher)", "heizung {in} um 1 grad {more}"),
    (r"(?:{in}|{room})(?: um)? {n} grad (?P<more>mehr|weniger|wärmer|kälter|kühler|runter|hoch|rauf|höher)", "heizung {in} um {n} grad {more}"),
    (r"(?:{in}|{room}) (?:soll|sollte|kann|bitte) auf {n} grad(?: (?:runter|hoch|rauf|gehen))?", "heizung {in} auf {n} grad"),
    (r"{n} grad (?:reichen|reicht|genügen|sind genug)(?: (?:mir|uns))?(?: {in})?|{in2} (?:reichen|genügen)(?: mir| uns)? {n2} grad", "heizung {in} auf {n} grad"),
    (r"bei (?:mir|uns) {in} ist es(?: {very})* (?:kalt|kühl|frisch|eisig|eiskalt|saukalt)", "~{in} ist es zu kalt"),
    (r"bei (?:mir|uns) {in} ist es(?: {very})* (?:warm|heiß)", "~{in} ist es zu warm"),
    (r"{fine}(?:{in} ist(?: es)? (?:mir|uns)|(?:mir|uns) ist(?: es)? {in2})(?: {very})* (?:kalt|kühl|frisch)(?: (?:zum|um zu) \w+)?", "{in} ist es zu kalt"),
    (r"{fine}(?:{in} ist(?: es)? (?:mir|uns)|(?:mir|uns) ist(?: es)? {in2})(?: {very})* (?:warm|heiß)(?: (?:zum|um zu) \w+)?", "{in} ist es zu warm"),
    (r"(?:heiz|heize) (?:{in}|{room}) auf {n}(?: grad)?(?: hoch| vor| auf)?|(?:{ask} )?(?:{in2}|{room2}) auf {n2}(?: grad)? (?:hochheizen|vorheizen|aufheizen)", "{in} auf {n} grad heizen"),
    (r"(?:{room}|{in})(?: es)? (?:könnte|dürfte|sollte)(?: es)?(?: ruhig| gern| gerne| schon)*(?: (?P<a>{bit}))? (?P<s>wärmer|kälter|kühler|heller|dunkler) (?:sein|werden)", "mach es {in} {a} {s}"),
    (r"(?:{ask} |sorg |sorge )?{in} für (?:(?P<a>{bit}) )?mehr (?P<w>wärme|licht)(?: sorgen)?", "mach es {in} {a} {w}"),
    (r"(?:mach|mache|heiz|heize) (?:{in}|{room})(?: {very})* warm|(?:heiz|heize) {in2} ein", "mach es {in} wärmer"),
    (r"{in} ist es(?: {very})* (?P<k>kalt|kühl|frisch|eisig|warm|heiß) (?:zum|um zu) \w+", "~{in} ist es zu {k}"),
    (r"{fine}(?!.*\b(?:viel|sehr|total|richtig)\b)(?:mir|uns) ist(?: es)?(?: hier)?(?: {very})* (?:kalt|kühl|frisch|eisig|eiskalt)(?: hier)?(?: drin| drinnen)?", "mir ist kalt"),
    (r"{fine}(?!.*\b(?:viel|sehr|total|richtig)\b)(?:mir|uns) ist(?: es)?(?: hier)?(?: {very})* (?:warm|heiß)(?: hier)?(?: drin| drinnen)?", "mir ist zu warm"),
    (r"(?:ist|wird) das (?:{very} )*(?:kalt|kühl|frisch|eisig|eiskalt)(?: hier)?(?: drin| drinnen)?", "!mir ist kalt"),
    (r"(?:ist|wird) das (?:{very} )*(?:warm|heiß)(?: hier)?(?: drin| drinnen)?", "!mir ist zu warm"),
    (r"ich habe? (?:es )?(?:{very} )*(?P<k>kalt|warm)", "mir ist {k}"),
    (r"(?:ich|wir) hätten? es(?: gerne?)?(?: {in})?(?: gerne?)? {n} grad(?: warm)?(?: {in2})?(?: gerne?)?", "heizung {in} auf {n} grad"),
    (r"(?:dreh|drehe) die heizung(?: (?P<a>{bit}))? (?:auf|hoch|höher)", "heizung {a} wärmer"),
    (r"(?P<raise>erhöhe?|steigere?|senke?|verringere?|reduzier|reduziere) (?:die )?(?:temperatur|heizung)(?: {in})?(?: um {n} grad| {bit})?(?: {in2})?", "heizung {in} {n} {raise}"),
    (r"(?:die |mach die |stell die )?(?P<x>\w*lüftung) (?:auf )?(?:volle pulle|volle kraft|voll|maximal|ganz hoch|höchste stufe|die höchste stufe)", "{x} auf maximum"),
    (r"(?:die |mach die |stell die )?(?P<x>\w*lüftung) (?:auf )?(?:minimal|minimum|niedrigste stufe|die niedrigste stufe|kleinste stufe|die kleinste stufe)", "{x} auf minimum"),
    # ---- questions
    (r"wo (?:steht|stehen)(?: denn)? (?:der|die|das) {b} {in}", "sind die rollos {in} offen"),
    (r"(?:die )?temperatur (?:{in}|{room})", "wie warm ist es {in}"),
    (r"was (?:sagt|zeigt) das thermometer(?P<x> draußen| außen)?(?: an)?", "wie warm ist es{x}"),
    (r"wie viel zeit (?:ist|bleibt|hat)(?: denn)?(?: noch)? (?:auf dem|auf meinem|der) timer(?: noch)?", "wie lange läuft der timer noch"),
    (r"was haben wir(?: denn| gerade)?(?: {in})?(?: denn| gerade)? für (?:eine )?temperatur(?:en)?", "wie warm ist es {in}"),
    (r"(?:auf was|worauf) (?:steht|ist)(?: denn)? die heizung(?: {in})?(?: eingestellt| gestellt)?", "auf wie viel grad steht die heizung {in}"),
    (r"(?:wie|auf was) läuft(?: denn)? die lüftung(?: gerade)?", "auf welcher stufe läuft die lüftung"),
    (r"(?:habe?|haben) (?:ich|wir) (?:auch |schon )?alles (?:zu|dicht)(?:gemacht)?|ist (?:noch |hier |irgendwo )*(?:irgendwas|irgend was|irgendetwas|was|etwas) (?:offen|auf)|steht (?:noch |irgendwo )*(?:was|etwas) (?:offen|auf)", "ist alles zu"),
    (r"was (?:verbrauchen|verbraten|ziehen) wir(?: denn)?(?: gerade| im moment| momentan| aktuell| so)*(?: an)? strom(?: gerade| im moment)?", "wie viel strom verbrauchen wir gerade"),
    (r"was steht(?: denn| so| noch| alles| schon| da)* auf der (?P<x>[a-zäöüß]*liste)", "was steht auf der {x}"),
    # ---- lists and music
    (r"(?:(?:der|die|das|unsere?) )?(?P<w>{g}(?:(?: und)? {g})*) (?:ist|sind|geht|gehen)(?: bald| fast| schon| auch)? (?:alle|leer|aus|aufgebraucht)(?: schreib (?:es|sie|das|ihn) auf(?: die (?:einkaufs)?liste)?)?", "setz {w} auf die einkaufsliste"),
    (r"wir haben (?:gar |fast |auch )*keine?n? (?P<w>{g}(?:(?: und)? {g})*) mehr", "setz {w} auf die einkaufsliste"),
    (r"(?:(?:die|das) )?(?:musik|radio) (?:pausieren|anhalten|stoppen)", "musik pause"),
    (r"(?:(?:das|dieses) )?(?:lied|stück|titel) (?:überspringen|weiterschalten)|(?:überspring|überspringe) (?:das|dieses) (?:lied|stück)", "nächstes lied"),
    (r"(?:dreh|drehe|mach|mache|stell|stelle) (?:die musik|das radio) {bit} (?:runter|herunter|zurück)", "etwas leiser"),
    (r"(?:dreh|drehe|mach|mache|stell|stelle) (?:die musik|das radio) {bit} (?:hoch|rauf|auf)", "etwas lauter"),
    (r"(?:die musik|das radio) ist (?:viel |etwas |ein bisschen )?zu laut", "musik leiser"),
    (r"(?:die musik|das radio) ist (?:viel |etwas |ein bisschen )?zu leise", "musik lauter"),
    (r"(?:mach )?weiter mit (?:der musik|dem radio)|(?:mach |lass )?(?:die )?musik weiter(?:laufen|spielen)?", "musik weiter"),
    (r"(?:mach |schalte? )?(?:das )?radio (?P<s>an|aus|leiser|lauter)", "musik {s}"),
    (r"(?:die musik |das radio )?{bit} (?P<s>leiser|lauter)(?: die musik| das radio)?", "etwas {s}"),
    # ---- the rest
    (r"wie lang läuft(?: denn)? der timer(?: denn)?(?: noch)?", "wie lange läuft der timer noch"),
    (r"(?:ich|wir) (?:brauche?|brauchen|bräuchten?|möchten?|will|wollen) (?:noch )?(?:einen|nen) timer (?P<t>.*\b(?:minuten?|stunden?|sekunden?))", "stell einen timer {t}"),
    (r"(?:weck|wecke) mich früh um (?P<t>.+)", "weck mich morgen früh um {t}"),
    # The place at the end, as the zone patterns want it. _orders() tries every place the sentence can put it.
    (r"(?:mach |dreh |stell |schalte? )?(?:(?:die )?musik|(?:das )?radio) {in} (?:{bit} )?(?P<s>an|aus|lauter|leiser|weiter)", "musik {s} {in}"),
    (r"(?:(?:die )?musik|(?:das )?radio) {in} (?:pausieren|anhalten|stoppen|pause|stopp)", "musik pause {in}"),
    (r"(?:pausiere?|halte?|stoppe?) (?:die musik|das radio)(?: {in})?(?: an)?", "musik pause {in}"),
    (r"(?:mach |dreh |stell )?(?:(?:die )?musik|(?:das )?radio|(?:die )?lautstärke) {in} auf {n}(?: prozent)?", "musik auf {n} prozent {in}"),
    (r"(?:spiele? )?(?:das |den )?(?P<x>nächste|nächster|nächstes|vorheriges|vorheriger|letztes) (?:lied|titel|song|stück) {in}", "{x} lied {in}"),
    (r"(?:gib|gebe)(?: mir| uns)? die (?:uhrzeit|zeit)", "wie spät ist es"),
    (r"(?:wir brauchen|ich brauche|es fehlt|es fehlen|uns fehlt|uns fehlen)(?: noch| wieder| auch| neue| neuen| frische| frisches| mehr)* (?P<w>{g}(?:(?: und)? {g})*)", "setz {w} auf die einkaufsliste"),
)
_FILL = {"fine": _FINE, "l": _LIGHT, "b": _BLIND, "very": _VERY, "bit": _A_BIT, "ask": _ASK, "need": _NEED, "n": _N, "g": _GROCERIES}


# "Erhöhe" and "senke" say with a verb what "heller" and "wärmer" say for light and heating.
_UP = ("erhöh", "steiger")
_DONE = re.compile(r"\b(?:an|aus|ein|auf|zu|hoch|runter|heller|dunkler|wärmer|kälter|prozent|grad)$")
_WEAK_WORDS = re.compile(r"\b(?:schon mal|bitte|mal|doch|eben|kurz|danke|jetzt)\b")


# The rules know rooms only as a mark ("licht im zzab an"). So they are compiled once at the start, for every house.
_MARK = r"zz[a-z]{2}"


def _compile() -> list[tuple[re.Pattern, str]]:
    names = _MARK
    place = rf"(?:{_PREP} (?:{names})|hier(?: drin| drinnen)?)"
    out = []
    for rule, meaning in _RULES:
        seen: dict[str, int] = {}

        def slot(match: re.Match) -> str:
            kind = re.sub(r"\d$", "", match[1])
            if kind not in {"in", "room", "n"}:
                return _FILL[match[1]]
            seen[kind] = seen.get(kind, 0) + 1
            if kind == "n":
                return _N if seen[kind] == 1 else _N.replace("<n>", f"<n{seen[kind]}>")
            return f"(?P<in{seen[kind]}>{place})" if kind == "in" else rf"(?:(?:das|die|der|den) )?(?P<room{seen[kind]}>{names})"

        out.append((re.compile(re.sub(r"\{([a-z]+\d?)\}", slot, rule)), meaning))
    return out


_PATTERNS = _compile()


def _complains(text: str) -> bool:
    """ "Im Bad ist es viel zu warm" wants something, "Im Bad ist es schön warm" and "ist es warm" only tell. Dark and cold are complaints by themselves."""
    text = re.sub(r"\bbei (?:mir|uns)\b", "", text)
    if re.search(r"(?<!ganz )\bschön\b|\bangenehm", text):
        return False
    return bool(re.search(r"\b(?:zu|viel|sehr|mir|uns|so|ganz schön|heiß|stickig|finster|düster|dunkel|kalt|kühl|frisch|\w{3,}(?:kalt|dunkel|duster)|eisig)\b", text))


# "Ist das warm" may be a question. With a sigh, an exclamation mark or "so" it is none.
_MOANS = re.compile(r"^[^?]*!|^(?:p+u+h+|b+o+a+h*|b+r+|o+h+|a+h+|u+h+|h+u+|uff|mann|mensch|ey|man|junge|alter|gott|meine güte)\b[^?]*$|^[^?]*\bist das (?:so|echt|aber|viel zu|zu|sehr|ganz schön|richtig|total|ziemlich|schön)\b[^?]*$", re.I)


def _whole(text: str, rules: list[tuple[re.Pattern, str]], phrase, asked: bool = False, alone: bool = True) -> str | None:
    for pattern, meaning in rules:
        match = pattern.fullmatch(text)
        if match is None:
            continue
        if meaning.startswith("="):
            if not alone:
                continue
            meaning = meaning[1:]
        if meaning.startswith("~"):
            if not _complains(text):
                continue
            meaning = meaning[1:]
        if meaning.startswith("!"):
            if asked:
                continue  # "Ist das warm hier?" wants a number, "Puh, ist das warm hier" wants it cooler.
            meaning = meaning[1:]
        found = {name: value or "" for name, value in match.groupdict().items()}
        found["in"] = next((v for k, v in found.items() if re.fullmatch(r"in\d", k) and v), "") or \
            next((phrase(v) for k, v in found.items() if re.fullmatch(r"room\d", k) and v), "")
        found["blind"] = found.get("b") or found.get("b2") or "rollos"
        found["w"] = {"wärme": "wärmer", "licht": "heller"}.get(found.get("w", ""), found.get("w", ""))
        found["n"] = found.get("n") or found.get("n2") or ""
        found["s"] = found.get("s") or found.get("s2") or ""
        found.setdefault("a", "")
        if found.get("raise") or found.get("more"):
            unit, more, less = ("grad", "wärmer", "kälter") if meaning.startswith("heizung") else ("prozent", "heller", "dunkler")
            way = more if found.get("more") in {"mehr", "wärmer", "hoch", "rauf", "höher"} or found.get("raise", "").startswith(_UP) else less
            found["raise"] = found["more"] = way
            if meaning.endswith("{raise}"):
                found["n"] = f"um {found['n']} {unit}" if found["n"] else ""
        return " ".join(re.sub(r"\{(\w+)\}", lambda m: found[m[1]], meaning).split())
    return None


# "Die Milch ist alle?" asks, "Die Milch ist alle" wants it on the list.
_WONDERS = re.compile(r"\W*(?:die|der|das|unsere?|(?:wir|ich) (?:haben?|brauchen?))\b(?!.*\bbitte\b).*\?\W*$", re.I)

_ONE_PLACE = re.compile(rf"\b{_PREP} {_MARK}\b")
_GOVERNED = re.compile(r"\b(?:viel zu|nicht|kein\w*|nur|außer|bloß|ohne|von|bis|und|oder|aber|sondern)\b")

_FIXED = re.compile(r"(?:lass\w*|ist|sind|war|waren|hat|haben|habe|hab|brennt|brennen|läuft|steht|stehen|gibt|wird|kann|soll|muss|wie|was|wo|wer|wann|warum|wieso|welche\w*)\b")


def _orders(words: str) -> list[str]:
    """The sentence and the same words with the room at the front, behind the verb and at the end.

    German puts "im Flur" nearly anywhere: "es ist dunkel im Flur", "im Flur ist es dunkel". A room next to "nicht" or
    "außer" belongs to that word and stays where it is, and "viel zu warm im Bad" is known to comfort.py as it is. Questions keep their order: "ist es im Büro kalt" is not "im Büro
    ist es kalt". So does "lass": "lass das Licht im Flur an" leaves it on, "lass im Flur das Licht an" switches it on.
    """
    if len(places := _ONE_PLACE.findall(words)) != 1 or len(words.split()) > 14 or _GOVERNED.search(words.replace("kein licht mehr", "")) or _FIXED.match(words):
        return [words]
    rest = " ".join(words.replace(places[0], " ", 1).split())
    first, _, others = rest.partition(" ")
    front = re.sub(r"^es (ist|wird) ", r"\1 es ", rest)
    return list(dict.fromkeys((words, f"{places[0]} {front}", f"{first} {places[0]} {others}".strip(), f"{rest} {places[0]}")))


def meant(text: str, rooms: dict[str, str], keep: frozenset[str] = frozenset(), heard: str = "") -> str | None:
    """The sentence as Jarvis knows it, or None when it is not one of these. heard: with the "Puh" that text may have lost."""
    if _WONDERS.match(text):
        return None
    return _meant(text, tuple(sorted(rooms.items())), keep, _MOANS.search(heard or text) is not None)


@lru_cache(maxsize=512)
def _meant(text: str, named: tuple[tuple[str, str], ...], keep: frozenset[str], sighed: bool) -> str | None:
    rooms = dict(named)
    rules, spoken = _PATTERNS, sorted(rooms, key=len, reverse=True)
    marks = {name: f"zz{chr(97 + i // 26 % 26)}{chr(97 + i % 26)}" for i, name in enumerate(spoken)}
    rooms_in = re.compile(rf"\b(?:{'|'.join(map(re.escape, spoken)) or '(?!)'})\b")

    def marked(words: str) -> str:
        return rooms_in.sub(lambda m: marks[m[0]], words)

    def named_again(words: str) -> str:
        return re.sub(rf"\b{_MARK}\b", lambda m: next((n for n, mark in marks.items() if mark == m[0]), m[0]), words)

    def phrase(spoken: str) -> str:
        return saying.room_phrase(rooms[named_again(spoken)]).lower()

    # "Lichtküche an", "Das Lichtesszimmer": two words the recognition wrote as one.
    apart = re.sub(rf"\b(licht|beleuchtung|rollos?|heizung)({'|'.join(re.escape(r) for r in rooms if len(r) > 2) or '(?!)'})\b", r"\1 \2", text, flags=re.I)
    # As it was said first: the normal form drops "wir brauchen" and "kannst du", which decide some of the rules.
    # Last with the room taken out of its compound: "Das Küchenlicht brauchen wir nicht mehr".
    said = normalize.numbers(" ".join(re.findall(r"[a-zäöüß]+|\d+(?:[.,]\d+)?", apart.lower().replace("%", " prozent ").replace("°", " grad "))))
    basic = normalize.basic(apart)
    for form in dict.fromkeys((said, basic, normalize._compounds(said, rooms, saying.room_phrase, keep))):
        form = re.sub(rf"^{normalize.WAKE}\b\s*|\s*\b{normalize.WAKE}$", "", form)
        words = marked(" ".join(_WEAK_WORDS.sub(" ", form).split()))
        for order in _orders(words):
            if (whole := _whole(order, rules, phrase, not sighed)) is not None:
                return named_again(whole)
    if apart != text:
        return apart
    parts = re.split(r" und (?:dann )?", marked(" ".join(_WEAK_WORDS.sub(" ", basic).split())))
    if not 1 < len(parts) < 4:
        return None
    # "Licht in Küche, Bad und Flur aus": "Flur aus" is an order of its own only when the part before it is complete.
    found = [_whole(part, rules, phrase, alone=all(_DONE.search(p) for p in parts[:i])) for i, part in enumerate(parts)]
    return named_again(" und ".join(new or part for new, part in zip(found, parts, strict=True))) if any(found) else None
