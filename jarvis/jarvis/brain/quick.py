"""Instant handling of house sentences, without a round trip to Gemini.

Lights, shades, windows, heating, colour, music, readings, timers, time and
date. Garage and alarm ask for a spoken yes first. Only a sentence that matches
exactly and resolves to one clear device set is taken. Everything else, including
weather and open questions, still goes to Gemini.
"""

from __future__ import annotations

import re
from functools import lru_cache
from dataclasses import dataclass, replace
from datetime import datetime
from typing import TYPE_CHECKING

from ..loxone.catalog import ACTIONS
from ..voice.correct import closest
from ..voice.wake import WAKE_WORD
from .when import parse_duration, word_number

if TYPE_CHECKING:
    from ..areas import Area
    from .phrases import PhraseBook
    from ..house import House
    from ..loxone.catalog import Entry

_LIGHT = r"(?:das |die |den )?(?:licht|lichter|lampe|lampen|leuchte|leuchten|beleuchtung)"
_SHADE = r"(?:die |den |das )?(?:rollo|rollos|rolllo|rolllos|rollladen|rolladen|rollläden|rolläden|jalousie|jalousien|raffstore|raffstores|beschattung)"
# A misheard first word ("Bimm", "Fahrdi") is read as the command verb it sounds like.
_COMMAND_VERBS = ("schalte", "mach", "fahr", "dimm", "stell")
_PREP = r"(?P<prep>im|in der|in dem|in|auf der|auf dem|am|beim)"
_ROOM = r"(?P<room>[a-zäöüß][a-zäöüß0-9\- ]{1,40}?)"
# Recognition sometimes hears "macht" or "schaltet" for the spoken imperative.
_VERB = r"(?:mal )?(?:(?:schalte|schalt|schaltet|mach|mache|macht|stell|stelle|stellt|dreh|drehe)(?: mal)? )?(?:bitte )?(?:mal )?"
_MOVE = r"(?:mal )?(?:(?:fahr|fahre|fahrt|zieh|ziehe|mach|mache|macht|stell|stelle|lass|lasse)(?: mal)? )?(?:bitte )?(?:mal )?"
_DIMV = r"(?:mal )?(?:(?:dimm|dimme|dimmt|mach|mache|macht|stell|stelle|stellt|schalte|schaltet)(?: mal)? )?(?:bitte )?(?:mal )?"
_STATE = r"(?P<state>anschalten|einschalten|ausschalten|anmachen|ausmachen|an|ein|aus|hell|dunkel)"
_SHADE_STATE = r"(?P<state>hoch|rauf|ganz auf|ganz zu|auf|öffnen|runter|herunter|zu|schließen)(?: fahren)?"
# Digits from Whisper, words ("dreißig Prozent") from Kroko.
_VALUE = r"(?P<value>\d{1,3}|[a-zäöüß]+) ?(?:prozent|%)?"
_END = r"(?: bitte)?"
_DEVICE = r"(?P<device>(?:das |die |den |der )?[a-zäöüß][a-zäöüß0-9\- ]{2,60}?)"
_SPOT = r"(?: (?:am|an der|an dem|beim|bei der|über dem|über der|neben dem|neben der|hinter dem|hinter der) (?P<spot>[a-zäöüß0-9\- ]{2,30}?))?"
_SPOT_FIRST = r" (?:am|an der|an dem|beim|bei der|über dem|über der|neben dem|neben der|hinter dem|hinter der) (?P<spot>[a-zäöüß0-9\- ]{2,30}?)"
_KIND = r"(?:das |die )?(?P<kind>indirekte|indirektes|indirekten|direkte|direktes|direkten) (?:licht|beleuchtung)"
_MOOD = r"(?P<mood>[a-zäöüß][a-zäöüß0-9\- ]{2,30}?)"
_TIMER_VERB = r"(?:(?:stell|stelle|setz|setze|mach|mache|starte|start|leg|lege)(?: mir| uns)? )?(?:bitte )?(?:mal )?"
_TIMER_WORD = r"(?:einen |nen |den |ein )?(?:timer|wecker|kurzzeitwecker|eieruhr|countdown)"
_REASON = r"(?: (?P<reason>(?:da|dann|weil|denn|wegen|damit|für|bis|zum|zur|das) .+))?"
_REASON_WORDS = {"da", "dann", "weil", "denn", "wegen", "damit", "für", "bis"}

_COLORS = {
    "rot": 0, "orange": 30, "gelb": 60, "grün": 120, "gruen": 120, "türkis": 180, "tuerkis": 180,
    "blau": 240, "lila": 270, "violett": 270, "pink": 330, "rosa": 330,
}
_WHITES = {"warmweiß": 2700, "warmweiss": 2700, "kaltweiß": 6500, "kaltweiss": 6500, "neutralweiß": 4000, "neutralweiss": 4000}
_WINDOW = r"(?:das |die |den )?(?:fenster|fenstern)"
_GATE = r"(?:das |die |den )?(?P<device>garagentor|garage|tor|tore|einfahrt)"
_COLOR_WORD = "|".join(list(_COLORS) + list(_WHITES))

PATTERNS: list[tuple[str, re.Pattern]] = [
    ("named_dim", re.compile(rf"^(?:dimm|dimme) {_DEVICE}(?: {_PREP} {_ROOM})? auf {_VALUE}{_END}$")),
    ("named_white", re.compile(rf"^(?:mach|mache|stell|stelle) {_DEVICE} (?:etwas |ein wenig |ein bisschen |noch )?(?P<tone>wärmer|kälter){_END}$")),
    ("read_device", re.compile(rf"^(?:welchen wert (?:hat|meldet)|was (?:meldet|zeigt)) {_DEVICE}{_END}$")),
    ("rel", re.compile(rf"^(?P<degree>deutlich |viel |etwas |ein bisschen |ein wenig |noch )?(?P<rel>mehr|weniger) licht(?: {_PREP} {_ROOM})?{_END}$")),
    ("rel", re.compile(rf"^(?:(?:es ist|hier ist es|das ist|das licht ist) )?(?P<degree>viel |etwas |ein bisschen )?zu (?P<rel>hell|dunkel)(?: hier| {_PREP} {_ROOM})?$")),
    ("dim_max", re.compile(rf"^{_DIMV}{_LIGHT}(?: {_PREP} {_ROOM})? (?:auf )?(?:maximum|max|volle helligkeit|ganz hell|voll|volle pulle|voll auf)(?: stellen)?{_END}$")),
    ("light", re.compile(rf"^{_VERB}(?P<all>alle |sämtliche )(?P<lightword>{_LIGHT})(?: {_PREP} {_ROOM})? (?:bitte )?{_STATE}{_END}$")),
    ("light", re.compile(rf"^{_VERB}(?P<lightword>{_LIGHT}) (?P<everywhere>überall|im ganzen haus) (?:bitte )?{_STATE}{_END}$")),
    ("light", re.compile(rf"^{_VERB}(?P<everywhere>überall|im ganzen haus) {_LIGHT} (?:bitte )?{_STATE}{_END}$")),
    ("light", re.compile(rf"^(?:mach|mache|macht)(?: es)? (?P<state>hell|dunkel)(?: {_PREP} {_ROOM})?{_END}$")),
    ("light", re.compile(rf"^{_VERB}(?P<lightword>{_LIGHT})(?: {_PREP} {_ROOM})?{_SPOT} (?:bitte )?{_STATE}{_END}$")),
    # "das Licht am Fernseher im Wohnzimmer an": the place first, then the room.
    ("light", re.compile(rf"^{_VERB}(?P<lightword>{_LIGHT}){_SPOT_FIRST} {_PREP} {_ROOM} (?:bitte )?{_STATE}{_END}$")),
    ("light", re.compile(rf"^{_VERB}{_PREP} {_ROOM} {_LIGHT} {_STATE}{_END}$")),
    ("kind", re.compile(rf"^{_VERB}{_KIND}(?: {_PREP} {_ROOM})?{_SPOT} (?:bitte )?{_STATE}{_END}$")),
    ("kind", re.compile(rf"^{_VERB}{_PREP} {_ROOM} {_KIND} {_STATE}{_END}$")),
    ("kind", re.compile(rf"^{_VERB}{_KIND}{_SPOT_FIRST} {_PREP} {_ROOM} (?:bitte )?{_STATE}{_END}$")),
    ("mood", re.compile(rf"^(?:(?:aktiviere|starte|wähle|mach|mache|schalte)(?: mal)? )?(?:bitte )?(?:die )?(?:stimmung|lichtstimmung|szene) {_MOOD}(?: {_PREP} {_ROOM})?(?: an| ein| aktivieren)?{_END}$")),
    ("rel", re.compile(rf"^{_DIMV}{_LIGHT}(?: {_PREP} {_ROOM})? (?P<degree>deutlich |viel |etwas |ein bisschen |ein wenig |noch |ein stück )?(?P<rel>heller|dunkler|hoch|rauf|runter){_END}$")),
    ("rel", re.compile(rf"^(?:mach|mache|macht)(?: es)? (?P<degree>deutlich |viel |etwas |ein bisschen |ein wenig |noch |ein stück )?(?P<rel>heller|dunkler)(?: {_PREP} {_ROOM})?{_END}$")),
    ("dim", re.compile(rf"^{_DIMV}{_LIGHT}(?: {_PREP} {_ROOM})? auf {_VALUE}{_END}$")),
    ("dim", re.compile(rf"^{_DIMV}{_PREP} {_ROOM} {_LIGHT} auf {_VALUE}{_END}$")),
    ("rel", re.compile(rf"^(?:dimm|dimme) {_LIGHT}(?: {_PREP} {_ROOM})?(?P<degree> deutlich| etwas| ein bisschen| ein wenig| ein stück)?(?P<rel>)$")),
    ("shade_pos", re.compile(rf"^{_MOVE}{_SHADE}(?: {_PREP} {_ROOM})? auf {_VALUE}{_END}$")),
    ("shade_pos", re.compile(rf"^{_MOVE}{_SHADE}(?: {_PREP} {_ROOM})? halb(?: (?:zu|runter|auf|hoch|offen))?{_END}$")),
    ("shade_rel", re.compile(rf"^{_MOVE}{_SHADE}(?: {_PREP} {_ROOM})? (?P<degree>ein stück|etwas|ein bisschen|ein wenig|ein stückchen|noch etwas|noch ein stück) (?:weiter )?(?P<rel>hoch|rauf|auf|runter|herunter|zu){_END}$")),
    ("shade", re.compile(rf"^{_MOVE}(?P<everywhere>überall|im ganzen haus) (?:alle |sämtliche )?{_SHADE} (?:bitte )?{_SHADE_STATE}{_END}$")),
    ("shade", re.compile(rf"^{_MOVE}(?:alle |sämtliche )?{_SHADE} (?P<everywhere>überall) (?:bitte )?{_SHADE_STATE}{_END}$")),
    ("shade_stop", re.compile(rf"^(?:halt|halte|stoppe|stopp|stop)(?: mal)? (?:bitte )?{_SHADE}(?: {_PREP} {_ROOM})?(?: an| ab)?{_END}$")),
    ("shade_stop", re.compile(rf"^{_MOVE}{_SHADE}(?: {_PREP} {_ROOM})? (?:anhalten|stopp|stop|halt){_END}$")),
    ("shade", re.compile(rf"^{_MOVE}(?:alle |sämtliche )?{_SHADE}(?: {_PREP} {_ROOM})? (?:bitte )?{_SHADE_STATE}{_END}$")),
    ("shade", re.compile(rf"^{_MOVE}{_PREP} {_ROOM} {_SHADE} {_SHADE_STATE}{_END}$")),
    ("light", re.compile(r"^(?:please )?turn (?P<state>on|off) (?:the )?lights?(?: in (?:the )?(?P<room>[a-z][a-z\- ]{1,40}?))?(?: please)?$")),
    ("light", re.compile(r"^(?:please )?turn (?:the )?lights?(?: in (?:the )?(?P<room>[a-z][a-z\- ]{1,40}?))? (?P<state>on|off)(?: please)?$")),
    ("status_all", re.compile(r"^(?:ist|sind|brennt|brennen|leuchtet|leuchten) (?:denn |gerade )?(?:noch )?(?:irgendwo |überall |alle |sämtliche )(?:noch )?(?:das |die )?(?:licht|lichter|lampen)(?: (?:im ganzen haus|im haus))?(?: noch)?(?: (?:an|aus|ein))?$")),
    ("status_all", re.compile(r"^(?:ist|sind|brennt|brennen) (?:noch )?(?:das |die )?(?:licht|lichter|lampen) (?:noch )?(?:irgendwo|überall|im ganzen haus|im haus)(?: noch)?(?: (?:an|aus|ein))?$")),
    ("status", re.compile(rf"^(?:ist|sind|brennt|leuchtet|läuft) {_LIGHT}(?: {_PREP} {_ROOM})?(?: (?:gerade )?(?P<state>an|aus|ein|eingeschaltet|ausgeschaltet|hell|dunkel))?$")),
    ("status", re.compile(rf"^(?:ist die |läuft die |ist |haben wir die |haben wir )heizung(?: {_PREP} (?P<room>[a-zäöüß0-9\-]+))?(?: (?:gerade )?(?P<state>an|aus|ein|eingeschaltet|ausgeschaltet))?$")),
    ("status", re.compile(rf"^(?:ist es|haben wir das licht) (?:gerade )?(?P<state>hell|dunkel|an|aus)(?: {_PREP} {_ROOM})?$")),
    ("status", re.compile(rf"^(?:haben wir) {_LIGHT}(?: {_PREP} {_ROOM})? (?:gerade )?(?P<state>an|aus|ein|eingeschaltet|ausgeschaltet)$")),
    ("status", re.compile(rf"^(?:ist|sind) {_WINDOW}(?: {_PREP} {_ROOM})? (?:gerade )?(?P<state>offen|auf|zu|geschlossen)$")),
    ("status_windows", re.compile(r"^(?:welche|welches) fenster (?:sind|ist|stehen|steht) (?:noch |gerade )?(?:offen|auf|gekippt)$")),
    ("status_windows", re.compile(r"^(?:ist|sind|steht|stehen) (?:noch |gerade |denn )?(?:alle |irgendein |irgendwo ein |ein |noch ein |irgendwelche |noch irgendwo )(?:noch )?fenster(?: noch)? (?:offen|auf|zu|geschlossen)$")),
    ("status_gate", re.compile(rf"^(?:ist|sind|steht) {_GATE} (?:noch |gerade )?(?:offen|auf|zu|geschlossen)$")),
    ("status_alarm", re.compile(r"^ist (?:die |der )?(?:alarmanlage|alarm) (?:noch |gerade )?(?:scharf|unscharf|an|aus|aktiv|eingeschaltet)$")),
    ("status_target", re.compile(rf"^auf (?:wie viel|wieviel) grad (?:steht|ist) (?:die )?heizung(?: {_PREP} {_ROOM})?(?: eingestellt)?$")),
    ("status_target", re.compile(rf"^(?:welche temperatur|wie warm|wie viel grad) soll (?:es |die heizung )?(?:denn )?{_PREP} {_ROOM} (?:haben|sein|werden|erreichen)$")),
    ("status_target", re.compile(rf"^(?:welche|was ist die|wie (?:hoch )?ist die) (?:soll|ziel|wunsch)temperatur (?:(?:ist|haben wir|gilt) )?{_PREP} {_ROOM}(?: eingestellt)?$")),
    ("status_target", re.compile(rf"^(?:auf (?:wie viel|wieviel) grad|worauf) ist (?:die temperatur {_PREP}|das|die|der) {_ROOM} (?:eingestellt|gestellt)$")),
    ("status_target", re.compile(rf"^(?:wie|worauf) (?:ist|steht) (?:die )?heizung(?: {_PREP} {_ROOM})?(?: eingestellt)?$")),
    ("status", re.compile(rf"^wie hell ist {_LIGHT}(?: {_PREP} {_ROOM})?$")),
    ("status", re.compile(rf"^(?:ist|sind) {_SHADE}(?: {_PREP} {_ROOM})? (?:gerade )?(?P<state>oben|unten|auf|zu|offen|geschlossen)$")),
    ("status", re.compile(rf"^(?:ist jemand|ist wer)(?: {_PREP} {_ROOM}| da| zuhause| zu hause)?$")),
    ("status", re.compile(r"^(?:wie viel|wieviel) (?:strom|verbrauch|energie)(?: verbrauchen wir| ziehen wir| haben wir)?(?: gerade| aktuell| momentan| im moment)?$")),
    ("status", re.compile(r"^(?:(?:wie hoch|was|wie) ist (?:der |unser )?(?:aktuelle |momentane |derzeitige )?(?:strom)?verbrauch|welchen (?:strom)?verbrauch haben wir|was verbrauchen wir)(?: gerade| aktuell| momentan| im moment)?$")),
    ("music", re.compile(r"^(?:dreh |drehe |mach |mache )?(?:die |das )?(?:musik )?(?:(?P<much>viel |deutlich )|etwas |ein bisschen |noch )?(?P<music>lauter|leiser)(?: machen)?$")),
    ("music", re.compile(rf"^(?:halt|halte|stoppe|stopp|stop)(?: mal)? (?:die |das )?musik(?: (?P<music>an|ab|aus))?(?: {_PREP} {_ROOM})?$")),
    ("music", re.compile(rf"^(?:dreh |drehe |mach |mache |schalte |schalt )?(?:die |das )?musik (?P<music>aus|an|pause|weiter|lauter|leiser|stopp|anhalten)(?: {_PREP} {_ROOM})?$")),
    ("music", re.compile(r"^(?:spiel |spiele )?(?:die musik )?(?P<music>pause|pausieren|weiter)$")),
    ("music", re.compile(rf"^(?:dreh |drehe |mach |stell |stelle )?(?:die |das )?(?:musik |lautstärke |musik lautstärke )auf {_VALUE}(?: {_PREP} {_ROOM})?$")),
    ("music", re.compile(rf"^(?:spiel |spiele )?(?:mal )?(?:das |den )?(?:nächste|nächstes|nächster) (?:lied|titel|song)(?: {_PREP} {_ROOM})?$")),
    ("music", re.compile(rf"^(?:vorheriges|vorheriger|letztes) (?:lied|titel|song)(?: {_PREP} {_ROOM})?$")),
    ("music", re.compile(rf"^(?:lautstärke|musik lautstärke) (?:auf )?{_VALUE}(?: {_PREP} {_ROOM})?$")),
    ("music", re.compile(rf"^(?:spiel |spiele )?(?:bitte )?(?:den |die )?(?:favoriten|favorit) (?P<fav>[a-zäöüß0-9][a-zäöüß0-9\- ]{{1,40}}?)(?: {_PREP} {_ROOM})?$")),
    ("music", re.compile(rf"^(?:spiel|spiele) (?:bitte )?(?:mal )?(?:etwas )?(?P<query>[a-zäöüß0-9][a-zäöüß0-9\- ]{{1,40}}?)(?: {_PREP} {_ROOM})?$")),
    ("alarm", re.compile(r"^(?:mach |schalte? |stelle? )?(?:bitte )?(?:den |die |das )?(?:alarm|alarmanlage) (?P<state>scharf|unscharf|an|aus|ein)(?: ?schalten| ?stellen| ?machen)?$")),
    ("named", re.compile(rf"^{_VERB}{_DEVICE}(?: {_PREP} {_ROOM})?{_SPOT} (?:bitte )?{_STATE}{_END}$")),
    ("named", re.compile(rf"^{_VERB}{_PREP} {_ROOM} {_DEVICE}{_SPOT} {_STATE}{_END}$")),
    ("temp", re.compile(rf"^(?:wie ist die temperatur|wie warm|wie kalt|welche temperatur|wie viel grad|wieviel grad)(?: ist es| hat es| haben wir| herrscht)?(?: {_PREP} {_ROOM}| (?P<outside>draußen|draussen|außen|aussen|im freien))?{_END}$")),
    ("temp", re.compile(rf"^(?:temperatur)(?: {_PREP} {_ROOM}| (?P<outside>draußen|draussen|außen|aussen))?{_END}$")),
    ("timer", re.compile(rf"^{_TIMER_VERB}(?:einen |den |nen |meinen )?(?P<wake>wecker) (?:auf|für|um) (?P<clock>.+?)$")),
    ("timer", re.compile(rf"^{_TIMER_VERB}{_TIMER_WORD}(?: (?:auf|für|in|von|über))? (?P<dur>.+?){_REASON}(?: an| ein| bitte)?$")),
    ("timer", re.compile(rf"^{_TIMER_VERB}(?:in|für) (?P<dur>.+?) (?:einen |nen )?(?:timer|wecker){_REASON}(?: bitte)?$")),
    ("timer", re.compile(r"^(?:set|start) (?:a )?timer (?:for )?(?P<dur>.+?)(?: (?P<reason>(?:for|because|when) .+))?$")),
    ("reminder", re.compile(r"^erinnere? mich(?: bitte)? (?:in (?P<dur>.+?)|um (?P<clock>.+?)) (?P<reason>(?:an|ans|daran|dass|das|zu|zum|zur) .+)$")),
    ("reminder", re.compile(r"^erinnere? mich(?: bitte)? (?P<reason>(?:an|ans|daran|dass) .+?) (?:in (?P<dur>.+)|um (?P<clock>.+))$")),
    ("timer_left", re.compile(r"^(?:wie lange|wieviel zeit|wie viel zeit)(?: noch)?(?: läuft| hat| dauert| braucht)?(?: der| mein| unser)? (?:timer|wecker)(?: noch)?$")),
    ("timer_cancel", re.compile(r"^(?:(?:stopp|stoppe|stop|lösch|lösche|beende|brich|cancel)(?: den| meinen| alle| die)? (?:timer|wecker)(?: ab)?|(?:timer|wecker) (?:aus|stopp|stoppen|abbrechen|löschen|beenden))$")),
    ("timer", re.compile(r"^(?P<wake>weck)e? (?:mich|uns)(?: bitte)? (?:um (?P<clock>.+?)|in (?P<dur>.+?))$")),
    ("timer_plain", re.compile(r"^(?P<dur>.+?) (?:timer|wecker)$")),
    ("timer_extend", re.compile(r"^(?:noch )?(?P<dur>.+?) (?:dazu|länger|drauf|mehr)$")),
    ("timer_extend", re.compile(r"^verlänger\w* (?:den |meinen )?(?:timer|wecker) um (?P<dur>.+)$")),
    ("time", re.compile(r"^(?:wie spät(?: ist es| haben wir(?: es)?)?|(?:wie viel|wieviel) uhr(?: ist es| haben wir)?|was ist die uhrzeit|uhrzeit)(?: bitte)?$")),
    ("sun", re.compile(r"^wann geht (?:heute )?die sonne (?:heute )?(?P<sun>auf|unter)$")),
    ("sun", re.compile(r"^wann (?:ist|haben wir) (?:heute )?sonnen(?P<sun>aufgang|untergang)(?: heute)?$")),
    ("sun", re.compile(r"^wann wird es (?:heute )?(?P<sun>dunkel|hell)(?: heute)?$")),
    ("time", re.compile(r"^(?:what time is it|what's the time|what is the time)(?: please)?$")),
    ("date", re.compile(r"^(?:welcher (?:wochen)?tag ist heute|welchen (?:wochen)?tag haben wir(?: heute)?|welches datum (?:haben wir(?: heute)?|ist heute)|der wievielte ist heute|den wievielten haben wir(?: heute)?|was ist heute für ein tag)$")),
    ("date", re.compile(r"^(?:what day is it|what's the date|what is the date)(?: today)?$")),
    ("climate_rel", re.compile(rf"^(?:(?:mach|mache|stell|stelle|dreh|drehe) )?(?:(?:die |das )?(?:heizung|temperatur)|es)(?: {_PREP} {_ROOM})? (?:um )?(?P<amount>ein grad |zwei grad |drei grad |ein halbes grad |einen halben grad |etwas |ein bisschen |ein wenig |noch )?(?P<dir>wärmer|kälter|kühler|höher|runter|hoch)(?: stellen| machen| drehen)?$")),
    ("climate_rel", re.compile(rf"^(?P<amount>ein grad |zwei grad |drei grad |ein halbes grad |einen halben grad |etwas |ein bisschen |ein wenig |noch )?(?P<dir>wärmer|kälter|kühler)(?: {_PREP} {_ROOM})?$")),
    ("climate", re.compile(rf"^(?:stell|stelle|setz|setze|mach|dreh|drehe|regel|regle|heiz|heize)? ?(?:die |das |den |der )?(?:heizung|temperatur)(?: {_PREP} {_ROOM})? auf (?P<value>\d{{1,2}}(?:[.,]\d)?) ?(?:grad|°)?{_END}$")),
    ("climate", re.compile(rf"^(?:heizung|temperatur)(?: {_PREP} {_ROOM})? auf (?P<value>\d{{1,2}}(?:[.,]\d)?) ?grad{_END}$")),
    ("climate", re.compile(rf"^(?:stell|stelle|setz|setze|dreh|drehe|mach) (?:sie |es )?auf (?P<value>\d{{1,2}}(?:[.,]\d)?) ?(?:grad|°)(?: {_PREP} {_ROOM})?{_END}$")),
    ("climate", re.compile(rf"^(?P<value>\d{{1,2}}(?:[.,]\d)?) ?(?:grad|°)(?: {_PREP} {_ROOM})?{_END}$")),
    ("climate", re.compile(rf"^(?:(?:stell|stelle|schalte|schalt|setze|setz|drehe|dreh|wechsel|wechsle|mach|mache|regel|regle) )?(?:die |das |den |der )?(?:heizung|temperatur)(?: {_PREP} {_ROOM})? (?:auf |in den |in |zum |zur )?(?P<mode>automatik|auto|heizen|kühlen|kuehlen|manuell)(?: modus| betrieb)?{_END}$")),
    ("climate", re.compile(rf"^(?:schalt|schalte|stell|stelle|wechsel|wechsle|setz|setze|mach|dreh|drehe) auf (?P<mode>automatik|auto|heizen|kühlen|kuehlen|manuell){_END}$")),
    ("window", re.compile(rf"^(?P<state>öffne|oeffne|schließe|schliesse|schließ|schliess|kipp|kippe)(?: mal)? (?:bitte )?(?:alle )?{_WINDOW}(?: {_PREP} {_ROOM})?{_END}$")),
    ("window", re.compile(rf"^(?:mach|mache|öffne|oeffne|schließe|schliesse|schließ|schliess|fahr|fahre|kipp|kippe)(?: mal)? (?:bitte )?(?:alle )?{_WINDOW}(?: {_PREP} {_ROOM})? (?P<state>auf|zu|öffnen|oeffnen|schließen|schliessen|stopp|anhalten|kipp|auf kipp){_END}$")),
    ("window", re.compile(rf"^(?:alle )?{_WINDOW}(?: {_PREP} {_ROOM})? (?P<state>auf|zu|öffnen|schließen|schliessen|stopp|anhalten|kippen|kipp|auf kipp){_END}$")),
    ("window", re.compile(rf"^(?:mach|fahr)(?: mal)? (?:bitte )?{_WINDOW}(?: {_PREP} {_ROOM})? auf {_VALUE}{_END}$")),
    ("window", re.compile(rf"^{_WINDOW}(?: {_PREP} {_ROOM})? auf {_VALUE}{_END}$")),
    ("slat", re.compile(rf"^(?:fahr|stell|mach)(?: mal)? (?:bitte )?(?:die )?lamellen(?: {_PREP} {_ROOM})? auf {_VALUE}{_END}$")),
    ("slat", re.compile(rf"^(?:fahr|stell|mach)(?: mal)? (?:bitte )?(?:die )?lamellen(?: {_PREP} {_ROOM})? (?P<state>auf|zu|offen){_END}$")),
    ("slat", re.compile(rf"^(?:die )?lamellen(?: {_PREP} {_ROOM})? (?P<state>auf|zu|offen|hoch|runter){_END}$")),
    ("color", re.compile(rf"^{_VERB}{_LIGHT}(?: {_PREP} {_ROOM})? (?:auf |in )?(?P<color>{_COLOR_WORD}){_END}$")),
    ("tone", re.compile(rf"^{_VERB}{_LIGHT}(?: {_PREP} {_ROOM})? (?:etwas |ein wenig |ein bisschen |noch )?(?P<tone>wärmer|kälter|kühler){_END}$")),
    ("color", re.compile(rf"^(?:stell |stelle |mach |mache |schalte |schalt )?{_VERB}(?:die |das )?farbe(?: {_PREP} {_ROOM})? (?:auf )?(?P<color>{_COLOR_WORD}){_END}$")),
    ("gate", re.compile(rf"^(?:mach|mache|öffne|oeffne|schließe|schliesse|schließ|schliess|fahr)(?: mal)? (?:bitte )?{_GATE} (?P<state>auf|zu|öffnen|oeffnen|schließen|schliessen|stopp){_END}$")),
    ("gate", re.compile(rf"^{_GATE} (?P<state>auf|zu|öffnen|oeffnen|schließen|schliessen|stopp){_END}$")),
]

_WAKE = re.compile(rf"^(?:(?:hey|hallo|ok|okay) )?{WAKE_WORD}\b ?")
_ON = {"an", "ein", "anschalten", "einschalten", "anmachen", "hell", "on"}
_UP = {"hoch", "rauf", "auf", "ganz auf", "öffnen"}
_DEVICE_KINDS = {
    "light": "light",
    "dim": "light",
    "shade": "shading",
    "kind": "light",
    "named": "light",
    "mood": "light",
    "window": "window",
    "slat": "shading",
    "climate": "climate",
    "color": "light",
    "white": "light",
    "gate": "gate",
    "alarm": "alarm",
}
_CLIMATE_MODES = {"automatik": 0, "auto": 0, "heizen": 1, "kühlen": 2, "kuehlen": 2, "manuell": 3}
_TAIL = {
    "anmachen": ("mach", "an"), "anschalten": ("schalte", "an"), "anstellen": ("mach", "an"),
    "abschalten": ("schalte", "aus"), "ausknipsen": ("mach", "aus"), "anknipsen": ("mach", "an"),
    "ausmachen": ("mach", "aus"), "ausschalten": ("schalte", "aus"), "abstellen": ("mach", "aus"), "ausstellen": ("mach", "aus"),
    "einschalten": ("schalte", "ein"), "aufmachen": ("mach", "auf"), "zumachen": ("mach", "zu"),
    "umschalten": ("stell", ""),
    "runterlassen": ("fahr", "runter"), "runterfahren": ("fahr", "runter"), "absenken": ("fahr", "runter"),
    "hochfahren": ("fahr", "hoch"), "hochlassen": ("fahr", "hoch"), "aufziehen": ("fahr", "hoch"), "hochziehen": ("fahr", "hoch"),
    "zuziehen": ("fahr", "zu"), "runterziehen": ("fahr", "runter"),
    "stellen": ("stell", ""), "umstellen": ("stell", ""), "einstellen": ("stell", ""), "schalten": ("schalte", ""),
    "machen": ("mach", ""), "fahren": ("fahr", ""),
    "dimmen": ("dimm", ""), "drehen": ("dreh", ""), "aufdrehen": ("mach", "auf"), "zudrehen": ("mach", "zu"),
    "öffnen": ("mach", "auf"), "oeffnen": ("mach", "auf"), "schließen": ("mach", "zu"), "schliessen": ("mach", "zu"),
    "setzen": ("stell", ""), "regeln": ("stell", ""), "aktivieren": ("aktiviere", ""), "starten": ("starte", ""),
    "kippen": ("kipp", ""), "anheben": ("fahr", "hoch"), "löschen": ("mach", "aus"),
}
# "Heller" or "noch dunkler" changes the brightness by STEP percentage points, "viel heller" by BIG_STEP.
STEP = 15
BIG_STEP = 40
_WHOLE_HOUSE = {"ganzen haus", "gesamten haus", "haus", "ganzen gebäude"}
_REMARK = re.compile(
    r"^(?:(?:es|ich|wir|du|ihr|hier|da|mir|uns) (?:ist|bin|sind|bist|seid|war|wird|wurde)\b"
    # A question is never the name of a device to switch.
    r"|(?:ist|sind|war|waren|hat|haben|gibt|brennt|brennen|leuchtet|läuft|wer|was|wie|wo|warum|wieso|weshalb|welche[rsn]?)\b)")
_STOP = {"das", "die", "den", "der", "dem", "im", "in", "am", "an", "beim", "bei", "über", "neben", "hinter", "mal", "bitte"}
# "Stehe in der Stube aus" was "Licht in der Stube aus", and never the "Stehlampe".
_NO_NAME = re.compile(r"(?:ich|du|er|sie|wir|ihr|stehe|stehen|steht|geh|gehe|gehen|sitz|sitze|lieg|liege|komm|komme|sieh|siehe)\b", re.I)
_WEAK = {"licht", "lichter", "beleuchtung", "lampe", "lampen", "leuchte"}
_SYNONYMS = {"fernseher": "tv", "fernsehen": "tv", "fernseh": "tv", "glotze": "tv", "esstisch": "tisch", "couch": "sofa"}
WEEKDAYS = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")
MONTHS = ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember")


@dataclass
class QuickCommand:
    action: str  # on | off | dim | up | down | time | date
    room: str | None
    prep: str | None
    kind: str = "light"
    value: int | None = None
    device: str | None = None
    light_kind: str | None = None
    scene: str | None = None
    reason: str | None = None
    clock: str | None = None
    scope: str | None = None  # all = every light in the room, house = every light
    value2: int | None = None


def _norm(text: str) -> str:
    text = re.sub(r"(\d),(\d)", r"\1.\2", text.lower())
    text = re.sub(r"[!?;:„“\"',]", " ", text)
    text = re.sub(r"\.(?!\d)|(?<!\d)\.", " ", text)
    text = text.replace("oeffnen", "öffnen").replace("schliessen", "schließen")
    return re.sub(r"\s+", " ", text).strip()


# Match the entire device phrase so an adjective never becomes part of the room.
_LIGHT_TARGET = (r"(?:(?:alle|sämtliche) )?(?:(?:das|die|den) )?"
                 r"(?:(?:indirekte[sn]?|direkte[sn]?) (?:licht|beleuchtung)|"
                 r"hauptlicht|hauptlampe|hauptbeleuchtung|beleuchtung|licht(?:er)?|lampe[n]?|leuchte[n]?)")
_FRONT_ROOM = re.compile(
    rf"^(?:(?:mach|mache|schalt|schalte|dreh|drehe) )?{_PREP} {_ROOM} "
    rf"(?P<target>{_LIGHT_TARGET}) (?P<action>an|aus|ein)$"
)
_LIGHT_ACTION = re.compile(
    r"\b(?:aus|an|ein|auf|zu|hoch|rauf|runter|herunter|höher|tiefer|wärmer|kälter|kühler|heller|dunkler|lauter|leiser|öffne[n]?|schließ(?:e|en)|starte[n]?|stoppe[n]?|"
    r"(?:ein|an|aus|ab)(?:knipsen|schalten|machen|gehen)|(?:hoch|runter|herunter|zu|auf)(?:fahren|lassen|machen|ziehen|gehen))\b"
)
# "Lass das Licht im Flur an": it is to stay as it is, whatever it is. "Lass die Rollos runter" is an order.
_LEAVE = re.compile(r"^(?:bitte )?(?:lass|lasse|lasst) (?:.+ )?(?:an|aus|so|offen|oben|unten|eingeschaltet|ausgeschaltet|in ruhe|wie (?:es|sie|er) (?:ist|sind))$")
# A report that something does not work. It is neither an order nor a refusal.
COMPLAINT = re.compile(r"\b(?:geht|gehen|reagiert|reagieren|lässt sich|lassen sich|will|wollen|schaltet|schalten) (?:\w+ )?nicht\b|\b(?:geht|gehen) (?:immer )?noch nicht\b")
_RESTRICTION = re.compile(r"\b(?:nicht|nie|niemals|kein(?:e|en|em|er|es)?|außer|ausser|bis auf|ausgenommen|"
                          r"statt(?:dessen)?|oder|später|morgen|erst um|wenn|falls|sobald|sofern|nachdem|es sei denn)\b")


def restricted_switch_reply(text: str) -> str | None:
    """An immediate switch must not discard a condition, exclusion or negation."""
    words = _WAKE.sub("", _norm(text)).strip()
    if _LEAVE.match(re.sub(r"\b(?:bitte|ruhig|einfach|doch|mal|noch|erstmal|erst mal|weiter|jetzt) ?", "", words + " ").strip()):
        return "Verstanden. Ich lasse alles, wie es ist."
    if not _RESTRICTION.search(text.casefold()) or COMPLAINT.search(words):
        return None
    if not _LIGHT_ACTION.search(words):
        return None
    # Leave information requests and explicit reminders to their normal handlers.
    if re.match(r"^(?:warum|wieso|weshalb|wie |was |ist |sind |erklär|erinner|stelle? (?:mir )?einen timer)", words):
        return None
    if not (re.search(r"\b(?:mach[e]?|schalte?|knips[e]?|dreh[e]?|stell[e]?|fahr[e]?|lass|soll|sollen|öffne|schließe|"
                      r"(?:an|aus|ein|ab)(?:knipsen|schalten|machen)|(?:hoch|runter|herunter)(?:fahren|lassen))\b", words)
            or re.search(rf"\b{_LIGHT_TARGET}\b", words)):
        return None
    if re.search(r"\boder\b", words):
        return "Was davon soll es sein? Ich habe noch nichts geschaltet."
    if re.search(r"\b(?:später|morgen|erst um)\b", words):
        return "Ich habe nichts geschaltet und nichts vorgemerkt. Nennen Sie mir bitte die Uhrzeit dazu."
    if re.search(r"\b(?:wenn|falls|sobald|sofern|nachdem|es sei denn)\b", words):
        return "Ich habe nichts geschaltet. Diese Bedingung kann ich an keinem freigegebenen Gerät ablesen."
    if re.search(r"\b(?:außer|ausser|bis auf|ausgenommen|statt(?:dessen)?)\b", words):
        return "Welche Geräte genau soll ich schalten? Bisher habe ich nichts geändert."
    return "Verstanden. Ich lasse alles, wie es ist."


def meant_for_later(text: str) -> bool:
    """A refused order that names a moment or a condition, and could therefore become a standing order."""
    return bool(re.search(r"\b(?:später|morgen|erst um|wenn|falls|sobald|sofern|nachdem)\b", text.casefold()))


def _loosen(sentence: str) -> str:
    """Fold polite wrappers, synonyms and a verb at the end into the shape the patterns know."""
    sentence = re.sub(
        r"^(?:ich möchte(?: dass du| gerne| gern)? |ich hätte gern(?:e)? |ich will |bitte |"
        r"sei so gut und |kannst du (?:mir |uns |bitte |mal )*|könntest du (?:mir |uns |bitte |mal )*|"
        r"würdest du (?:mir |uns |bitte |mal )*|magst du (?:mir |bitte |mal )*|"
        r"wärst du so (?:nett|gut|lieb) (?:und )?(?:würdest (?:du )?)?|sei so (?:nett|lieb) und )",
        "",
        sentence,
    )
    sentence = re.sub(r"\b(?:hier|doch|eben|schnell|kurz|bitte|mal|jetzt|gleich|einmal|ruhig|einfach)\b", " ", sentence)
    sentence = re.sub(r"^knipse? ", "mach ", sentence.strip())
    sentence = re.sub(r"\b(an|aus|ein) (machen|schalten|knipsen)\b", r"\1\2", sentence)
    for pattern, repl in (
        (r"\bautomatisch(?:e|en|er|em)?\b", "automatik"),
        (r"\bautomatikmodus\b", "automatik"),
        (r"\bautomodus\b", "automatik"),
        (r"\bheizbetrieb\b", "heizen"),
        (r"\bheizmodus\b", "heizen"),
        (r"\bkühlbetrieb\b", "kühlen"),
        (r"\bkuehlbetrieb\b", "kühlen"),
        (r"\bkühlmodus\b", "kühlen"),
        (r"\bheizkörper\b", "heizung"),
        (r"\bthermostat\b", "heizung"),
        (r"\braumregler\b", "heizung"),
        (r"\btemperaturregler\b", "heizung"),
        (r"\bklimaanlage\b", "heizung"),
        (r"\bjalousien\b", "jalousie"),
        (r"\brollläden\b", "rollladen"),
        (r"\brolllaeden\b", "rollladen"),
        (r"\bgaragentür\b", "garagentor"),
        (r"\brolläden\b", "rollladen"),
    ):
        sentence = re.sub(pattern, repl, sentence)
    sentence = re.sub(r"\b(?:in den|in dem|zum|zur) (automatik|heizen|kühlen|manuell)\b", r"auf \1", sentence)
    flipped = re.match(
        r"^auf (automatik|heizen|kühlen|manuell) (?:stellen|umstellen|schalten|machen|setzen) (?:die |das |den |der )?(heizung|temperatur)$",
        sentence,
    )
    if flipped:
        sentence = f"stell die {flipped.group(2)} auf {flipped.group(1)}"
    if sentence in {"automatik", "heizen", "kühlen", "manuell"}:
        sentence = f"heizung {sentence}"
    if "erinner" not in sentence:
        sentence = re.sub(r"\s+um$", "", sentence)
    sentence = re.sub(r"\s+", " ", sentence).strip()
    middle = re.match(r"^(?P<body>.+?) (?P<verb>dimmen|stellen|umstellen|fahren|machen|schalten|drehen|setzen|regeln) (?P<rest>auf .+)$", sentence)
    if middle and middle.group("verb") in _TAIL:
        front, particle = _TAIL[middle.group("verb")]
        body = middle.group("body")
        if particle and not body.endswith(" " + particle):
            body = f"{body} {particle}"
        sentence = f"{front} {body} {middle.group('rest')}".strip()
    tail = re.match(r"^(?P<body>.+?) (?P<verb>[a-zäöüß]+)$", sentence)
    if tail and tail.group("verb") in _TAIL:
        front, particle = _TAIL[tail.group("verb")]
        body = tail.group("body")
        first = body.split(" ", 1)[0]
        if particle and not body.endswith(" " + particle):
            body = f"{body} {particle}"
        if first not in {"mach", "mache", "fahr", "fahre", "stell", "stelle", "schalte", "schalt", "lass", "lasse", "dimm", "öffne", "schließ", "zieh", "ziehe"}:
            sentence = f"{front} {body}".strip()
        else:
            sentence = body
    sentence = re.sub(r"^(?:lass|lasse) ", "mach ", sentence)
    if (
        re.match(r"^(?:stell|stelle|setz|setze|regel|regle|dreh|drehe) ", sentence)
        and sentence.endswith(" ein")
        and re.search(r"\b(?:grad|prozent|%|automatik|heizen|kühlen|manuell)\b", sentence)
    ):
        sentence = sentence[:-4]
    return re.sub(r"\s+", " ", sentence).strip()


def parse(text: str) -> QuickCommand | None:
    command = _parse(text)
    return replace(command) if command else None


@lru_cache(maxsize=512)
def _parse(text: str) -> QuickCommand | None:
    if re.search(r"\b(?:nicht|nie|niemals|kein(?:e|en|em|er|es)?|außer|ausser|stattdessen|statt|doch nein|ach nein|except|instead)\b", text, re.I):
        return None
    spoken = _WAKE.sub("", _norm(text)).strip()
    spoken = re.sub(rf"(?: bitte)? {WAKE_WORD}$", "", spoken)  # "Mach das Licht an, bitte, Jarvis"
    departure = re.fullmatch(
        r"(?:wir gehen(?: jetzt)?|ich gehe(?: jetzt)?|wir verlassen das haus) "
        r"(?P<request>(?:bitte )?(?:(?:mach|schalte|schalt) )?(?:bitte )?(?:alle|sämtliche) "
        r"(?:lichter|lampen|leuchten) (?:aus|ausmachen|ausschalten|abschalten)(?: bitte)?)", spoken)
    if departure:
        return QuickCommand("off", None, None, "light", scope="house")
    sentence = _loosen(spoken)
    sentence = sentence.replace("auf die hälfte", "auf 50 prozent").replace("auf die haelfte", "auf 50 prozent")
    if not re.search(r"\bweck", sentence):  # "Wecker auf halb acht" is a time, not a half.
        sentence = sentence.replace("auf halb", "auf 50 prozent")
    sentence = re.sub(r"\s+", " ", sentence).strip()
    # Two actions in one sentence stay with Gemini. Timers may say "eine Stunde und 30 Minuten".
    if " und " in sentence and not re.search(r"\b(?:timer|wecker|erinner)", sentence):
        return None
    sentence = re.sub(rf"^({_LIGHT_TARGET}(?: (?:im|in der|in dem) [\w -]+?)?) kann (an|aus)$",
                      r"\1 \2", sentence)
    front = _FRONT_ROOM.fullmatch(sentence)
    if front:
        sentence = "{target} {prep} {room} {action}".format(**front.groupdict())
    found = _parse_sentence(sentence)
    if found is None:
        trailing_room = re.fullmatch(rf"(?P<body>.+) (?P<switch>aus|an|ein) {_PREP} {_ROOM}", sentence)
        if trailing_room:
            reordered = "{body} {prep} {room} {switch}".format(**trailing_room.groupdict())
            found = _parse_sentence(reordered)
    if found is None:
        mood = re.match(
            rf"^(?:mach |mache |schalte |starte )?(?:es |bitte |mal )*(?P<mood>gute nacht|gemütlich|fernsehen|entspannen|lesen|kino)(?: {_PREP} {_ROOM})?$",
            sentence,
        )
        if mood:
            found = QuickCommand("scene", (mood.groupdict().get("room") or "").strip() or None, mood.groupdict().get("prep"), "mood", scene=mood.group("mood"))
    if found is None:
        mode = re.match(r"^(?:mach |mache |schalte |starte |aktiviere )?(?:den |die )?(?P<mood>[a-zäöüß]{3,20}?) ?(?:modus|stimmung)(?: an| ein)?$", sentence)
        if mode:
            found = QuickCommand("scene", None, None, "mood", scene=mode.group("mood"))
    if found is None:
        first, _, rest = sentence.partition(" ")
        verb = closest(first, _COMMAND_VERBS) if rest else None
        if verb:
            found = _parse_sentence(f"{verb} {rest}")
    return found


def _parse_sentence(sentence: str) -> QuickCommand | None:
    for kind, pattern in PATTERNS:
        match = pattern.match(sentence)
        if not match:
            continue
        groups = match.groupdict()
        room = (groups.get("room") or "").strip() or None
        if kind == "status_all":
            return QuickCommand("read", None, None, "status", device="light", scope="house")
        if kind == "status_windows":
            return QuickCommand("read", None, None, "status", device="window", scope="house")
        if kind == "status_gate":
            return QuickCommand("read", None, None, "status", device="gate", scene=groups.get("device"))
        if kind == "status_alarm":
            return QuickCommand("read", None, None, "status", device="alarm")
        if kind == "status_target":
            return QuickCommand("read", room, groups.get("prep"), "status", device="target")
        if kind == "sun":
            return QuickCommand("sun", None, None, "sun", scene="up" if groups["sun"] in {"auf", "aufgang", "hell"} else "down")
        if kind == "dim_max":
            return QuickCommand("dim", room, groups.get("prep"), "dim", 100)
        if kind == "tone":
            return QuickCommand("white", room, groups.get("prep"), "tone", value=-300 if groups["tone"] == "wärmer" else 300)
        if kind == "climate_rel":
            amount = {"ein grad": 1.0, "zwei grad": 2.0, "drei grad": 3.0, "ein halbes grad": 0.5, "einen halben grad": 0.5,
                      "etwas": 0.5, "ein bisschen": 0.5, "ein wenig": 0.5}.get((groups.get("amount") or "").strip(), 1.0)
            up = groups["dir"] in {"wärmer", "höher", "hoch"}
            return QuickCommand("warmer", room, groups.get("prep"), "climate", value=amount if up else -amount)
        if kind == "shade_rel":
            down = groups["rel"] in {"runter", "herunter", "zu"}
            return QuickCommand("rel", room, groups.get("prep"), "shade", 20 if down else -20)
        if kind in ("timer_plain", "timer_extend"):
            seconds = parse_duration(groups.get("dur") or "")
            if seconds is None:
                continue
            return QuickCommand("timer", None, None, "timer" if kind == "timer_plain" else kind, value=seconds)
        if kind in ("time", "date", "timer_left", "timer_cancel"):
            return QuickCommand(kind, None, None, kind)
        if kind in ("timer", "reminder"):
            reason = (groups.get("reason") or "").strip() or None
            wake = "Wecker" if groups.get("wake") else None
            if groups.get("clock"):
                return QuickCommand(kind, None, None, kind, reason=reason, clock=groups["clock"].strip(), scene=wake)
            seconds = parse_duration(groups.get("dur") or "")
            if seconds is None:
                return None
            return QuickCommand(kind, None, None, kind, value=seconds, reason=reason, scene=wake)
        if room and kind in {"light", "named", "kind", "dim", "shade", "rel"} and re.search(
                r"\b(?:im|in der|in dem|am|an der|beim|auf der|auf dem|neben|über|hinter)\b", room):
            # "Fernseher im Wohnzimmer" is a place and a room, not the name of one room. Try the next pattern.
            continue
        if kind in {"named_dim", "named_white", "read_device"}:
            device = re.sub(r"^(?:das|die|den|der) ", "", groups["device"])
            if device in {"licht", "beleuchtung", "lampe", "heizung", "temperatur"} or " im " in device:
                continue
            if kind == "read_device":
                return QuickCommand("read", None, None, kind, device=device)
            if kind == "named_white":
                return QuickCommand("white", None, None, "named", device=device, value=-300 if groups["tone"] == "wärmer" else 300)
            number = word_number(groups["value"])
            if number is not None and 0 <= number <= 100:
                return QuickCommand("dim", room, groups.get("prep") if room else None, "named", device=device, value=int(number))
            continue
        if kind == "temp":
            return QuickCommand("temp", room, groups.get("prep"), "temp", device="outside" if groups.get("outside") else None)
        if kind == "rel":
            degree = (groups.get("degree") or "").strip()
            delta = BIG_STEP if degree in {"deutlich", "viel"} else STEP
            # "Dimm das Licht" and "zu hell" ask for less, "zu dunkel" and "mehr Licht" for more.
            if groups["rel"] in {"dunkler", "runter", "weniger", "hell", ""}:
                delta = -delta
            return QuickCommand("rel", room, groups.get("prep"), "dim", delta)
        if kind == "shade_stop":
            return QuickCommand("stop", room, groups.get("prep"), "shade")
        if kind == "shade_pos":
            raw = groups.get("value")
            if raw:
                number = word_number(raw)
                if number is None or number != int(number) or not 0 <= int(number) <= 100:
                    return None
                value = int(number)
            else:
                value = 50
            return QuickCommand("position", room, groups.get("prep"), "shade", value)
        if kind == "climate":
            if groups.get("mode"):
                return QuickCommand("mode", room, groups.get("prep"), "climate", _CLIMATE_MODES[groups["mode"]], scene=groups["mode"])
            number = word_number(groups["value"].replace(",", "."))
            if number is None:
                return None
            return QuickCommand("temperature", room, groups.get("prep"), "climate", value=number)
        if kind == "window":
            state = groups.get("state") or ""
            if groups.get("value"):
                number = word_number(groups["value"])
                if number is None or not 0 <= int(number) <= 100:
                    return None
                return QuickCommand("position", room, groups.get("prep"), "window", int(number))
            if state in {"kippen", "kipp", "auf kipp"} or sentence.startswith(("kipp ", "kippe ")):
                return QuickCommand("position", room, groups.get("prep"), "window", 12, scene="gekippt")
            if state in {"zu", "schließen", "schliessen"} or state.startswith("schließ") or state.startswith("schlies"):
                return QuickCommand("close", room, groups.get("prep"), "window")
            if state in {"stopp", "anhalten"}:
                return QuickCommand("stop", room, groups.get("prep"), "window")
            return QuickCommand("open", room, groups.get("prep"), "window")
        if kind == "slat":
            if groups.get("value"):
                number = word_number(groups["value"])
                if number is None or not 0 <= int(number) <= 100:
                    return None
                value = int(number)
            else:
                value = 0 if groups.get("state") in {"auf", "offen", "hoch"} else 100
            return QuickCommand("slat", room, groups.get("prep"), "slat", value)
        if kind == "color":
            color = groups["color"]
            if color in _WHITES:
                return QuickCommand("white", room, groups.get("prep"), "white", _WHITES[color], scene=color)
            return QuickCommand("color", room, groups.get("prep"), "color", _COLORS[color], scene=color)
        if kind == "gate":
            state = groups["state"]
            action = "close" if state in {"zu", "schließen", "schliessen"} else "stop" if state == "stopp" else "open"
            return QuickCommand(action, room, groups.get("prep"), "gate", device=groups.get("device"))
        if kind == "alarm":
            state = groups["state"]
            return QuickCommand("disarm" if state in {"aus", "unscharf"} else "arm", None, None, "alarm")
        if kind == "status":
            if groups.get("state") and "fenster" in sentence:
                topic = "window"
            elif groups.get("state") and re.search(r"rollo|jalousie|beschattung|raffstore", sentence):
                topic = "shade"
            elif "heizung" in sentence:
                topic = "climate"
            elif "jemand" in sentence or "wer" in sentence:
                topic = "presence"
            elif "strom" in sentence or "verbrauch" in sentence or "energie" in sentence:
                topic = "power"
            else:
                topic = "light"
            return QuickCommand("read", room, groups.get("prep"), "status", device=topic)
        if kind == "music":
            if groups.get("value"):
                number = word_number(groups["value"])
                if number is None or not 0 <= int(number) <= 100:
                    return None
                return QuickCommand("volume", room, groups.get("prep"), "music", int(number))
            if groups.get("fav"):
                return QuickCommand("favorite", room, groups.get("prep"), "music", scene=groups["fav"].strip())
            if groups.get("query"):
                query = re.sub(r"^musik von ", "", groups["query"].strip())
                if _ANY_MUSIC.fullmatch(query):
                    return QuickCommand("play", room, groups.get("prep"), "music")  # "Spiel etwas Musik" is no title.
                if re.search(r"\b(?:licht|lampe|rollo|fenster|tor|heizung|alarm)\b", query):
                    return None
                return QuickCommand("search", room, groups.get("prep"), "music", scene=query)
            word = (groups.get("music") or "").strip()
            if sentence.startswith(("halt ", "halte ", "stopp", "stoppe ", "stop ")) and "musik" in sentence:
                word = "aus"
            if not word and "nächst" in sentence:
                word = "next"
            if not word and "vorher" in sentence or sentence.startswith("letztes"):
                word = "previous"
            mapping = {
                "aus": "pause", "pause": "pause", "pausieren": "pause", "stopp": "pause",
                "an": "play", "weiter": "play", "lauter": "louder", "leiser": "quieter",
                "next": "next", "previous": "previous",
            }
            action = mapping.get(word)
            if action is None:
                return None
            return QuickCommand(action, room, groups.get("prep"), "music", value=3 if groups.get("much") else None)
        if kind == "dim":
            number = word_number(groups["value"])
            if number is None or number != int(number):
                continue
            value = int(number)
            if value > 100:
                return None
            return QuickCommand("dim", room, groups.get("prep"), "dim", value)
        if kind == "shade":
            room = re.sub(r"\s+ganz$", "", room) if room else None
            scope = "house" if groups.get("everywhere") or room in _WHOLE_HOUSE else None
            if scope:
                room = None
            return QuickCommand("up" if groups["state"] in _UP else "down", room, groups.get("prep") if room else None, "shade", scope=scope)
        if kind == "mood":
            return QuickCommand("scene", room, groups.get("prep"), "mood", scene=groups["mood"].strip())
        action = "on" if groups["state"] in _ON else "off"
        spot = (groups.get("spot") or "").strip()
        if spot and kind in ("light", "kind"):
            words = groups.get("lightword") or f"{groups['kind']} beleuchtung"
            return QuickCommand(action, room, groups.get("prep"), "named", device=f"{words} {spot}")
        if kind == "kind":
            wanted = "indirect" if groups["kind"].startswith("indirekt") else "direct"
            return QuickCommand(action, room, groups.get("prep"), "kind", light_kind=wanted)
        if kind == "named":
            device = " ".join(filter(None, [groups["device"], groups.get("spot")]))
            device = re.sub(r"^(?:das|die|den|der) ", "", device)
            if re.search(r"\b(?:heizung|temperatur)\b", device):
                continue
            if re.fullmatch(rf"{_SHADE}|{_WINDOW}", device):
                continue  # "Rollos an" is not a device called "Rollos".
            if groups["state"] in {"hell", "dunkel"} or _REMARK.match(device):
                # "Es ist zu dunkel" is a remark for Gemini, not a device called "es ist zu".
                continue
            return QuickCommand(action, room, groups.get("prep"), "named", device=device)
        scope = "house" if groups.get("everywhere") else ("all" if (groups.get("all") or "").strip() else None)
        if room in _WHOLE_HOUSE:
            # "Alle Lichter im ganzen Haus aus": the house, not a room of that name.
            room, scope = None, "house"
        return QuickCommand("on" if groups["state"] in _ON else "off", room, groups.get("prep") if room else None, "light", scope=scope)
    return None


_FOLLOW_FILL = re.compile(r"\b(?:bitte|mal|doch|jetzt|dann|gleich|lieber|auch|nur|ganz)\b|(?<=\bsie )alle\b|(?<=\bdie )alle\b|(?<=\balle )beide\b")
_PRONOUN = r"(?:(?P<pro>es|das|sie|ihn|die|den|diese|alle|beide|alles davon) )?"
_AGAIN = r"(?:(?P<again>wieder|nochmal|noch mal) )?"
_FOLLOW_SWITCH = re.compile(rf"^(?:(?:mach|mache|schalte|schalt) )?{_PRONOUN}{_AGAIN}(?P<state>an|aus|ein)(?:schalten|machen)?$")
_FOLLOW_MOVE = re.compile(rf"^(?:(?:mach|mache|fahr|fahre) )?{_PRONOUN}{_AGAIN}(?P<state>hoch|rauf|auf|runter|zu|stopp|anhalten)(?:fahren|machen)?$")
_FOLLOW_REL = re.compile(r"^(?:(?:mach|mache|dimm|dimme) )?(?:(?:es|das|sie|ihn|diese|alle|beide) )?(?:noch )?(?P<degree>deutlich |viel |etwas |ein bisschen |ein wenig |ein stück )?(?P<rel>heller|dunkler)$")
_FOLLOW_LEVEL = re.compile(r"^(?:(?:mach|mache|stell|stelle|dimm|dimme|fahr|fahre) )?(?:(?:es|das|sie|ihn|diese|alle|beide) )?auf (?P<value>\d{1,3}|[a-zäöüß]+) ?(?:prozent|%)?$")
_FOLLOW_TEMP = re.compile(r"^(?:(?:mach|mache|stell|stelle|dreh|drehe) )?(?:(?:es|sie|das) )?(?:noch )?(?P<amount>ein grad |zwei grad |drei grad |etwas |ein bisschen |ein wenig )?(?P<dir>wärmer|kälter|kühler|mehr|weniger|höher|niedriger)$")


def followup(text: str, groups: set[str]) -> QuickCommand | None:
    """A sentence that only names the change ("wieder aus", "noch etwas heller", "auf 40 Prozent").

    groups are the device groups of the last action; the caller applies the command to exactly those devices.
    A climate command carries the change in degrees as value and the action "warmer".
    """
    if re.search(r"\b(?:nicht|nie|kein\w*|außer|ausser|oder)\b", text, re.I):
        return None
    words = _WAKE.sub("", _norm(text)).strip()
    words = re.sub(r"^(?:und|aber|ach|okay|ok) ", "", words)
    words = re.sub(r"\s+", " ", _FOLLOW_FILL.sub(" ", words)).strip()
    match = _FOLLOW_SWITCH.match(words)
    if match and "light" in groups and (match["pro"] or match["again"] or words in {match["state"], f"{match['state']}machen", f"{match['state']}schalten"}):
        return QuickCommand("on" if match["state"] in _ON else "off", None, None, "light")
    match = _FOLLOW_MOVE.match(words)
    if match and "shading" in groups and "light" not in groups and (match["pro"] or match["again"] or words == match["state"]):
        state = match["state"]
        return QuickCommand("stop" if state in {"stopp", "anhalten"} else "up" if state in _UP else "down", None, None, "shade")
    match = _FOLLOW_REL.match(words)
    if match and "light" in groups:
        delta = BIG_STEP if (match["degree"] or "").strip() in {"deutlich", "viel"} else STEP
        return QuickCommand("rel", None, None, "dim", -delta if match["rel"] == "dunkler" else delta)
    if re.fullmatch(r"(?:(?:mach|fahr) (?:es |sie |das |ihn )?)?(?:auf |bis )?(?:halb|(?:zur |bis zur |auf die )?hälfte)(?: (?:zu|auf|runter|hoch))?", words):
        words = "auf 50"
    match = _FOLLOW_LEVEL.match(words)
    if match and len(groups & {"light", "shading"}) == 1:
        number = word_number(match["value"])
        if number is None or number != int(number) or not 0 <= number <= 100:
            return None
        if "light" in groups:
            return QuickCommand("dim", None, None, "dim", int(number))
        return QuickCommand("position", None, None, "shade", int(number))
    match = _FOLLOW_TEMP.match(words)
    if match and "climate" in groups and "light" not in groups:
        amount = {"ein grad": 1.0, "zwei grad": 2.0, "drei grad": 3.0}.get((match["amount"] or "").strip(), 0.5 if match["amount"] else 1.0)
        return QuickCommand("warmer", None, None, "climate", value=amount if match["dir"] in {"wärmer", "mehr", "höher"} else -amount)
    return None


_DELAY_IN = re.compile(r"\b(?:erst )?in ((?:[\wäöüß.]+ ){0,3}?(?:sekunden?|minuten?|stunden?|viertelstunde|dreiviertelstunde))\b")
_DELAY_AT = re.compile(
    r"\b(?:erst )?um ((?:halb|viertel (?:nach|vor)) [a-zäöüß]+|\d{1,2}(?! ?(?:(?:minuten )?(?:vor|nach) |grad|prozent|%|°|minute|stunde|sekunde|stufe|punkte?\b|höher|tiefer|wärmer|kälter|kühler|heller|dunkler|lauter|leiser|\d))(?:[:.]\d{2})?(?: uhr(?: \d{1,2})?)?|mitternacht|[a-zäöüß]+ uhr(?: (?:fünf|zehn|fünfzehn|zwanzig|dreißig|vierzig|fünfundvierzig|fünfzig))?)(?= |$)")
SCHEDULABLE = {"light", "dim", "shade", "kind", "named", "mood", "climate", "slat", "color", "white"}


# A place is one or two words; the second is never the switching word ("im Flur an, in der Küche aus").
_PLACE = (r"(?:in der|in dem|im|in|auf der|auf dem|am|beim) (?!und\b)[a-zäöüß0-9\-]+"
          r"(?: (?!(?:und|an|aus|ein|auf|zu|hoch|rauf|runter|herunter|heller|dunkler|wärmer|kälter|halb)\b)[a-zäöüß0-9\-]+)?")
_ROOM_LIST = re.compile(rf"^(?P<head>.*?)\s*(?P<places>{_PLACE}(?:(?:,? und |, ){_PLACE})+) (?P<tail>[^,]+)$")


def expand_rooms(text: str) -> list[str] | None:
    """ "Licht im Flur und in der Küche aus" -> one plain command per room, or None when that is not what was said."""
    words = re.sub(r"\s+", " ", re.sub(r"[.!?;:]", " ", (text or "").lower())).strip()
    match = _ROOM_LIST.match(words)
    if not match:
        return None
    places = re.split(r",? und |, ", match["places"])
    sentences = [" ".join(filter(None, [match["head"].strip(), place, match["tail"].strip()])) for place in places]
    commands = [parse(sentence) for sentence in sentences]
    if len(sentences) < 2 or not all(c is not None and c.room for c in commands):
        return None
    return sentences


_PART = re.compile(r"\s*,\s*(?:und )?(?:dann )?|\s+und(?: dann)?\s+", re.I)
_PART_STATE = (r"(?:an|aus|ein|auf|zu|hoch|rauf|runter|herunter|heller|dunkler|wärmer|kälter|auf [\wäöüß.,]+(?: ?(?:prozent|%|grad))?|"
               r"(?:an|aus|ein)(?:schalten|machen)|(?:hoch|runter)(?:fahren|lassen|machen))")
_PLACE_ONLY = re.compile(rf"(?:auch )?(?P<place>{_PLACE}) (?P<state>{_PART_STATE})", re.I)
_PART_NOUN = re.compile(rf"\b(?:{_LIGHT}|{_SHADE}|(?:die )?heizung)\b", re.I)


def carry_noun(text: str) -> str:
    """ "Licht im Bad an, in der Küche aus": the second part is about the light too. Otherwise the text as it was."""
    parts = [p for p in _PART.split(text.strip(" .!?")) if p]
    if len(parts) < 2 or not re.search(rf"\b{_PART_STATE}$", parts[0], re.I) or not (noun := _PART_NOUN.search(parts[0])):
        return text
    said, changed = [parts[0]], False
    for part in parts[1:]:
        if match := _PLACE_ONLY.fullmatch(part):
            said.append(f"{noun[0]} {match['place']} {match['state']}")
            changed = True
        elif re.search(rf"\b{_PART_STATE}$", part, re.I):
            noun = _PART_NOUN.search(part) or noun
            said.append(part)
        else:
            return text
    return " und ".join(said) if changed else text


_ANY_MUSIC = re.compile(r"(?:(?:ein bisschen|bisschen|ein wenig|etwas|irgendwelche|irgendeine|gute|schöne|die|mal|uns|mir) )*(?:musik|irgendwas|irgendetwas|was)")
_SPARING = re.compile(r"\b(?:außer|ausser|bis auf|ausgenommen)\b")


def split_delay(text: str, exceptions: bool = False) -> tuple[str, int | None, str | None] | None:
    """ "Mach das Licht in fünf Minuten aus" -> ("mach das licht aus", 300, None). Timers and reminders are not meant."""
    spoken = _WAKE.sub("", _norm(text)).strip()
    if re.search(r"\b(?:timer|wecker|erinner\w*|countdown|eieruhr)\b", spoken):
        return None
    match = _DELAY_IN.search(spoken)
    seconds = clock = None
    if match:
        seconds = parse_duration(match.group(1))
        if not seconds:
            return None
    else:
        match = _DELAY_AT.search(spoken)
        if not match:
            return None
        clock = match.group(1)
    rest = re.sub(r"\s+", " ", spoken[:match.start()] + " " + spoken[match.end():]).strip()
    if not rest or _RESTRICTION.search(_SPARING.sub(" ", rest) if exceptions else rest):
        return None
    return rest, seconds, clock


def _room_tokens(house: "House") -> set[str]:
    names = list(getattr(house.catalog.structure, "rooms", {}).values())
    for area in house.areas.list():
        names += [area.name, *area.rooms]
    return set(_tokens(" ".join(n for n in names if n)))


def _room_key(name: str) -> str:
    return re.sub(r"[^a-zäöüß0-9]", "", name.lower())


# The last part of a compound name says what the device is: "Wand|leuchte", "LED|streifen", "Fernseh|licht".
_HEADS = ("beleuchtung", "leuchten", "leuchte", "lampen", "lampe", "lichter", "licht", "strahler", "streifen", "steckdose")
# All words for "a light" count as the same weak word, so "Wandlampe" finds "Wandleuchte".
_LIGHT_SAME = {"lampe": "licht", "lampen": "licht", "leuchte": "licht", "leuchten": "licht", "beleuchtung": "licht",
               "lichter": "licht"}


def _split(word: str) -> list[str]:
    for head in _HEADS:
        if word.endswith(head) and len(word) - len(head) >= 3:
            return [word[: -len(head)], head]
    return [word]


def _tokens(text: str) -> list[str]:
    out = []
    for raw in re.findall(r"[a-zäöüß0-9]+", text.lower()):
        if raw in _STOP:
            continue
        for word in _split(raw):
            word = _LIGHT_SAME.get(word, word)
            word = _SYNONYMS.get(word, word)
            for suffix in ("es", "en", "er", "e", "s"):
                if len(word) > 5 and word.endswith(suffix):
                    word = word[: -len(suffix)]
                    break
            out.append(word)
    return out


def _match(said: str, name: str) -> bool:
    """ "Dach" is enough for "Dachfenster". But "Gartenpumpe" is not "Garten": what is left over names something else."""
    if said == name:
        return True
    if min(len(said), len(name)) < 4:
        return False
    return name.startswith(said) or (said.startswith(name) and len(said) - len(name) <= 2)


def names_of(entry: "Entry", house: "House | None" = None) -> list[str]:
    """A device's Loxone name, its aliases from the interface and those from aliases.yaml."""
    extra = house.aliases.device_aliases(entry.name) if house is not None and hasattr(house, "aliases") else []
    return [entry.name, *entry.aliases, *extra]


def _words_of(entry: "Entry", house: "House | None" = None) -> list[str]:
    words = _tokens(" ".join(names_of(entry, house)))
    if entry.kind == "indirect":
        words.append("indirekt")
    elif entry.kind == "direct":
        words.append("direkt")
    return words


def _score(query: list[str], entry: "Entry", house: "House | None" = None) -> float:
    """How well the spoken words cover a device: strong words count 1, generic light words 0.3."""
    words = _words_of(entry, house)
    score = 0.0
    for token in query:
        if any(_match(token, w) for w in words):
            score += 0.3 if token in _WEAK else 1.0
        elif token not in _WEAK:
            score -= 0.5
    return score


_APPLIANCES = set(_tokens("fernseher tv herd ofen backofen kühlschrank waschmaschine trockner spülmaschine geschirrspüler kamin grill computer drucker kaffeemaschine"))


def _clear_match(query: list[str], entry: "Entry", rooms: set[str] = frozenset(), house: "House | None" = None) -> bool:
    """Every spoken word fits, and the sentence names a light, a distinctive part of the name, or all of it.

    "Stehlampe" for "Stehlampe Ecke" and "Spot" for "Spots Küche" are enough. A room word alone is not:
    "Küche" must not switch "Spots Küche".
    """
    words = _words_of(entry, house)
    strong = [t for t in query if t not in _WEAK]
    if not all(any(_match(t, w) for w in words) for t in strong):
        return False
    if any(t in _WEAK or t in ("indirekt", "direkt") for t in query):
        return True
    if getattr(entry, "group", "") == "light" and set(strong) <= _APPLIANCES:
        return False  # "Mach den Fernseher an" is not the light behind it.
    if any(t not in rooms for t in strong):
        return True
    names = [w for w in _tokens(" ".join(names_of(entry, house))) if w not in _WEAK]
    return all(any(_match(t, w) for t in strong) for w in names)


def _pick_named(house: "House", device: str, query: list[str], pool: list["Entry"]) -> tuple[list["Entry"], list["Entry"]]:
    """(the device, []) for a clear match, ([], candidates) when several fit equally, ([], []) for none."""
    exact = [e for e in pool if any(name.casefold() == device.casefold() for name in names_of(e, house))]
    if len(exact) == 1:
        return exact, []
    ranked = sorted(((_score(query, e, house), e) for e in pool), key=lambda pair: pair[0], reverse=True)
    if not ranked or ranked[0][0] < 1.0:
        return [], []
    if len(ranked) > 1 and ranked[0][0] - ranked[1][0] < 1.0:
        return [], [e for score, e in ranked if ranked[0][0] - score < 1.0]
    best = ranked[0][1]
    if not _clear_match(query, best, _room_tokens(house), house):
        return [], []
    return [best], []


def _safety_targets(house: "House", area: "Area", command: QuickCommand, group: str) -> tuple[list["Entry"], str | None]:
    """Garage, gate and alarm stay out of the normal light filter. They still need a spoken yes."""
    pool = [
        e
        for e in house.catalog.entries(only_allowed=True)
        if e.group == group and command.action in ACTIONS.get(e.type, ())
    ]
    if command.device:
        query = _tokens(command.device)
        pool = [e for e in pool if _score(query, e) >= 1.0]
    if command.room is not None:
        pool, _, resolved = _in_room(house, area, command, pool)
        if not resolved:
            pool = []
    else:
        local = [e for e in pool if e.room in area.rooms]
        pool = local or (pool if len(pool) == 1 else [])
    return (pool, pool[0].room if pool else None)


def _in_room(house: "House", area: "Area", command: QuickCommand, candidates: list["Entry"]) -> tuple[list["Entry"], str | None, bool]:
    """Candidates in the named room (or the Bereich), the room label and whether a room was resolved."""
    if command.room is None:
        return [e for e in candidates if e.room in area.rooms], None, True
    key = _room_key(command.room)
    hits = [e for e in candidates if e.room and _room_key(e.room) == key]
    if hits:
        return hits, hits[0].room, True
    named = house.areas.find(command.room, exact=True)
    if named is not None:
        return [e for e in candidates if e.room in named.rooms], named.name, True
    return [], None, False


def targets(house: "House", area: "Area", command: QuickCommand, *, choices: list["Entry"] | None = None) -> tuple[list["Entry"], str | None]:
    """Devices to switch and the room name to say, or ([], None) when Gemini should decide."""
    group = _DEVICE_KINDS.get(command.kind)
    if group is None:
        return [], None
    if command.kind in ("gate", "alarm"):
        return _safety_targets(house, area, command, group)
    action = ("position" if command.kind == "shade" else "dim") if command.action == "rel" else command.action
    pool = (house.catalog.allowed_in(command.room, group)
            if command.room and command.scope != "house" and house.catalog.has_room(command.room)
            else house.catalog.entries(only_allowed=True))
    candidates = [
        e
        for e in pool
        if e.group == group and not e.critical and action in ACTIONS.get(e.type, ())
        and not (command.kind == "shade" and house.catalog.is_awning(e))
    ]
    if command.scope == "house" and group == "shading":
        return [e for e in candidates if not e.type.startswith("Central")], None
    if command.scope == "house" and group == "light":
        controllers = {e.uuid for e in candidates if e.type == "LightControllerV2"}
        chosen = [e for e in candidates if e.parent not in controllers]
        return (chosen, None) if chosen else ([], None)
    if command.scope == "all" and group == "light":
        pool, room_label, resolved = _in_room(house, area, command, candidates)
        if command.room is None and not pool:
            pool = [e for e in candidates if e.room in area.rooms]
        controllers = {e.uuid for e in pool if e.type == "LightControllerV2"}
        chosen = [e for e in pool if e.parent not in controllers]
        return (chosen, room_label) if resolved and chosen else ([], None)
    if command.kind == "named":
        if group == "light" and command.action in ("on", "off"):
            candidates = candidates + [
                e
                for e in house.catalog.entries(only_allowed=True)
                if e.group == "other"
                and e.type in ("Switch", "TimedSwitch", "Pushbutton")
                and not e.critical
                and command.action in ACTIONS.get(e.type, ())
            ]
        query = _tokens(command.device or "")
        if not any(t not in _WEAK for t in query) or _NO_NAME.match(command.device or ""):
            return [], None
        pool, room_label, resolved = _in_room(house, area, command, candidates)
        if not resolved:
            return [], None
        if command.device in {"hauptlicht", "hauptbeleuchtung", "hauptlampe"}:
            local_areas = [area] if not command.room else [
                a for a in house.areas.list()
                if _room_key(a.name) == _room_key(command.room)
                or any(_room_key(r) == _room_key(command.room) for r in a.rooms)]
            configured = {a.main_light for a in local_areas if a.main_light}
            mains = [e for e in pool if e.group == "light" and e.short_id in configured]
            if len(mains) == 1:
                return mains, room_label
            if len(mains) > 1:
                if choices is not None:
                    choices.extend(mains)
                return [], room_label
            pool = [e for e in pool if e.group == "light" and any(
                n.casefold() == command.device for n in (e.name, *e.aliases))]
            if len(pool) > 1 and choices is not None:
                choices.extend(pool)
            return (pool if len(pool) == 1 else []), room_label
        found, ambiguous = _pick_named(house, command.device or "", query, pool)
        if not found and not ambiguous and command.room is None and pool != candidates:
            # Nothing of that name in this room: the device may be anywhere in the house ("Arbeitsplatte an").
            found, ambiguous = _pick_named(house, command.device or "", query, candidates)
        if ambiguous:
            if choices is not None:
                choices.extend(ambiguous)
            return [], None
        if not found:
            return [], None
        return found, room_label or (found[0].room if command.room or found[0].room not in area.rooms else None)
    if command.kind == "kind":
        pool, room_label, resolved = _in_room(house, area, command, candidates)
        chosen = [e for e in pool if e.kind == command.light_kind and e.type != "LightControllerV2"]
        return (chosen, room_label) if resolved and chosen else ([], None)
    if command.kind == "mood":
        pool, room_label, resolved = _in_room(house, area, command, candidates)
        wanted = _tokens(command.scene or "")
        found = []
        for entry in pool:
            if entry.type != "LightControllerV2":
                continue
            for mood in house.catalog.moods(entry.uuid, house.miniserver.state):
                name = str(mood.get("name") or "")
                if wanted and all(any(_match(t, w) for w in _tokens(name)) for t in wanted):
                    found.append((entry, name))
                    break
        if resolved and not found and command.room is None:
            # A mood that exists in exactly one other room is meant there ("Szene Kochen").
            for entry in candidates:
                if entry.type != "LightControllerV2" or entry in pool:
                    continue
                for mood in house.catalog.moods(entry.uuid, house.miniserver.state):
                    name = str(mood.get("name") or "")
                    if wanted and all(any(_match(t, w) for w in _tokens(name)) for t in wanted):
                        found.append((entry, name))
                        break
        if not resolved or len(found) != 1:
            return [], None
        command.scene = found[0][1]
        return [found[0][0]], room_label or found[0][0].room
    if command.room is None:
        main = house.catalog.get(area.main_light) if group == "light" and area.main_light else None
        if main is not None and main in candidates:
            return [main], None
        hits = [e for e in candidates if e.room in area.rooms]
        room_label = None
    else:
        key = _room_key(command.room)
        hits = [e for e in candidates if e.room and _room_key(e.room) == key]
        room_label = hits[0].room if hits else None
        if not hits:
            named = house.areas.find(command.room, exact=True)
            if named is not None:
                main = house.catalog.get(named.main_light) if group == "light" and named.main_light else None
                hits = [main] if main is not None and main in candidates else [e for e in candidates if e.room in named.rooms]
                room_label = named.name
    if group in ("shading", "window", "climate"):
        return hits, room_label
    controllers = [e for e in hits if e.type == "LightControllerV2"]
    chosen = controllers or hits
    if command.room is None and len(chosen) > 1 and not controllers:
        if choices is not None:
            choices.extend(chosen)
        return [], None
    return chosen, room_label


def brightness(house: "House", entry: "Entry") -> int | None:
    """Current level in percent, if this device has one. None lets the sentence go to Gemini."""
    state = house.miniserver.state
    raw = None
    if entry.type in ("Dimmer", "EIBDimmer"):
        raw = state(entry.uuid, "position")
    elif entry.type == "LightControllerV2":
        master = house.miniserver.structure.child(entry.uuid, "/masterValue")
        raw = state(master.uuid, "position") if master is not None else None
    try:
        number = float(raw)
    except (TypeError, ValueError):
        return None
    if 0.0 <= number <= 1.0:
        number *= 100.0
    return max(0, min(100, int(round(number))))


def lit(house: "House", entry: "Entry") -> bool | None:
    """Whether a light is on, None when it does not say. A level set by hand counts: no mood is active then."""
    level = brightness(house, entry)
    if level is not None:
        return level > 0
    told = house.catalog.describe_state(entry, house.miniserver.state)
    return None if not told or told == "unbekannt" else told.casefold() not in {"aus", "0 %"}


def shade_position(house: "House", entry: "Entry") -> int | None:
    """How far a blind is closed, in percent."""
    raw = house.miniserver.state(entry.uuid, "position")
    if not isinstance(raw, (int, float)):
        return None
    return max(0, min(100, int(round(float(raw) * 100))))


def original_words(original: str, reason: str | None) -> str:
    """The reason as the speaker said it, with capitals, e.g. 'da ist das Essen fertig'."""
    if not reason:
        return ""
    # "24. Dezember" and "18:30" keep their marks: without them the date is lost, and nothing would match below.
    words = re.findall(r"\d+(?:[.,:]\d+)*\.(?=\s+\w)|\d+(?:[.,:]\d+)+|[\wäöüßÄÖÜ'-]+", original)
    bare = lambda w: w.lower().rstrip(".")  # noqa: E731
    lower, wanted = [bare(w) for w in words], [bare(w) for w in reason.split()]
    for i in range(len(lower) - len(wanted) + 1):
        if lower[i : i + len(wanted)] == wanted:
            return " ".join(words[i : i + len(wanted)])
    # A word in between was dropped or written differently: the capitals of all the others still count.
    said, start = [], 0
    for word in reason.split():
        at = next((i for i in range(start, len(lower)) if lower[i] == bare(word)), None)
        said.append(word if at is None else words[at])
        start = start if at is None else at + 1
    return " ".join(said)


_LABEL_SKIP = {"jarvis", "friday", "boss", "timer", "wecker", "stunde", "stunden", "minute", "minuten", "sekunden", "sir", "uhr", "erinnerung"}


def timer_label(original: str, reason: str | None) -> str | None:
    """A short name for the timer: the first noun of the reason ('Essen'), else its last word."""
    said = original_words(original, reason)
    if not said:
        return None
    words = said.split()
    nouns = [w for w in words[1:] if w[:1].isupper() and w.lower() not in _LABEL_SKIP]
    if nouns:
        return nouns[0][:40]
    rest = [w for w in words if w.lower() not in _REASON_WORDS | {"das", "die", "der", "den", "an", "ans", "daran", "dass", "zu", "zum", "zur"}]
    return rest[-1][:40].capitalize() if rest else None


def reminder_text(original: str, reason: str | None) -> str:
    said = original_words(original, reason)
    words = said.split()
    while words and words[0].lower() in ("an", "ans", "daran", "zu"):
        words = words[1:]
    return " ".join(words)


def naming(reply: str, text: str, lang: str) -> str:
    """The confirmation with what it is about, so that a mishearing is noticed: "Ich denke daran, morgen um 8 Uhr: den Müll." """
    if lang != "de" or not text:
        return reply
    what = re.sub(r"^(?:für|wegen|zum|zur|an|ans) ", "", text.strip(" .!?"), flags=re.I)
    if re.match(r"(?:dass|damit|weil|da|dann|denn)\b", what, re.I) or re.search(r"\b(?:ich|mir|mich|mein\w*|wir|uns)\b", what, re.I):
        what = timer_label(text, text) or ""  # "dass ich die Oma anrufe" cannot be repeated as it was said.
    return f"{reply.rstrip(' .')}: {what}." if what and what.casefold() not in reply.casefold() else reply


def _anrede_and_place(command: QuickCommand, room_label: str | None, lang: str) -> str:
    if command.scope == "house":
        return "throughout the house" if lang == "en" else "im ganzen Haus"
    if not room_label:
        return ""
    return f"in the {room_label}" if lang == "en" else f"{command.prep or 'im'} {room_label}"


_OUTSIDE = re.compile(r"au(ß|ss)en|outdoor|outside|garten|terrasse|wetter", re.I)
_TEMP_WORDS = re.compile(r"temp", re.I)


def temperature_reply(house: "House", area: "Area", command: QuickCommand, lang: str, anrede: str | None, book: "PhraseBook") -> str | None:
    """Room temperature from the room controller, outside temperature from a sensor. None lets Gemini answer."""
    state = house.miniserver.state
    entries = house.catalog.entries(only_allowed=True)
    value = None
    label = None
    if command.device == "outside":
        for e in entries:
            if e.type == "InfoOnlyAnalog" and _OUTSIDE.search(e.name) and _TEMP_WORDS.search(e.name):
                value = state(e.uuid, "value")
                label = "draußen" if lang != "en" else "outside"
                break
    else:
        controllers = [e for e in entries if e.type == "IRoomControllerV2"]
        sensors = [e for e in entries if e.type == "InfoOnlyAnalog" and _TEMP_WORDS.search(e.name) and not _OUTSIDE.search(e.name)]
        if command.room is not None:
            key = _room_key(command.room)
            pick = lambda pool: [e for e in pool if e.room and _room_key(e.room) == key]  # noqa: E731
            found = pick(controllers) or pick(sensors)
        else:
            found = [e for e in controllers if e.room in area.rooms] or [e for e in sensors if e.room in area.rooms]
        if len(found) == 1:
            e = found[0]
            value = state(e.uuid, "tempActual" if e.type == "IRoomControllerV2" else "value")
            label = _anrede_and_place(command, e.room, lang) if command.room else ""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    wert = f"{number:.1f}".replace(".", ",") + " Grad" if lang != "en" else f"{number:.1f} degrees"
    return book.pick("temperature", lang, raum=label or "", anrede=anrede, wert=wert)


def _reading(name: str, text: str) -> str:
    """One device as a spoken fragment: "Deckenlicht ist aus", "Rollo steht auf 40 Prozent", "Zähler: aktuell 2 kW"."""
    shown = (text or "unbekannt").strip()
    label = name.strip()
    spoken = re.sub(r" ?%", " Prozent", shown)
    spoken = re.sub(r"(?<=\d)\.(?=\d)", ",", spoken)
    for unit, word in _UNIT_WORDS.items():
        spoken = re.sub(rf"(?<=\d) ?{unit}(?!\w)", f" {word}", spoken)
    if _LEVEL.fullmatch(shown):
        return f"{label} steht auf {spoken}"
    if _PREDICATE.match(shown):
        return f"{label} ist {spoken}"
    # Counts, meter values and texts do not follow "ist".
    return f"{label}: {spoken}"


_UNIT_WORDS = {"kWh": "Kilowattstunden", "kW": "Kilowatt", "W": "Watt", "°C": "Grad", "°": "Grad", "lx": "Lux", "m³": "Kubikmeter"}


def spoken_state(house: "House", entry: "Entry", where: bool = True) -> str | None:
    """ "das Licht im Flur ist aus", "der Raffstore im Büro ist zu 40 Prozent geschlossen". None when it reports nothing."""
    from . import saying  # Late: saying is built on the names of this package.

    told = house.catalog.describe_state(entry, house.miniserver.state)
    state = house.miniserver.state
    name = saying.thing(entry, "nom")
    if where and entry.room and entry.room.casefold() not in name.casefold() and entry.room.casefold() not in {"außen", "aussen"}:
        name = f"{name} {saying.room_phrase(entry.room)}"
    verb = "sind" if saying._plural(entry) else "ist"
    if entry.group == "light":
        on, level = lit(house, entry), brightness(house, entry)
        if on is None:
            return None
        mood = re.match(r"Szene (.+)", told or "")
        if not on:
            return f"{name} {verb} aus"
        return (f"{name} {verb} an" + (f", auf {level} Prozent" if level and level < 100 else "")
                + (f", Stimmung {mood[1]}" if mood and "," not in mood[1] else ""))
    if entry.type == "Jalousie":
        level = shade_position(house, entry)
        if level is None or house.catalog.is_awning(entry):
            return _reading(name, told) if told else None
        return f"{name} {verb} {'ganz oben' if level <= 1 else 'ganz unten' if level >= 99 else f'zu {level} Prozent geschlossen'}"
    if entry.type == "IRoomControllerV2":
        now, target = state(entry.uuid, "tempActual"), state(entry.uuid, "tempTarget")
        if not isinstance(now, (int, float)):
            return None
        place = saying.room_phrase(entry.room) if entry.room else "dort"
        return f"{place} sind es {_number(round(now, 1), 'de')} Grad" + (
            f", eingestellt sind {_number(round(target, 1), 'de')}" if isinstance(target, (int, float)) else "")
    return _reading(name if _PREDICATE.match(told) else entry.name, told) if told else None


_PREDICATE = re.compile(r"(?:an|aus|zu|offen|geschlossen|scharf|unscharf|ganz offen|ganz zu|unbekannt|\d+ ?% (?:offen|geschlossen))\b", re.I)
_LEVEL = re.compile(r"\d+(?:[.,]\d+)? ?%")


def _room_phrase(room: str | None, lang: str) -> str:
    if not room:
        return ""
    from .saying import room_phrase

    return room_phrase(room, lang)


def status_reply(house: "House", area: "Area", command: QuickCommand, lang: str, anrede: str | None, book: "PhraseBook") -> str | None:
    """A reading from the Miniserver. None when the house has no such device."""
    from . import saying
    from ..overview import windows_of  # Late: overview reads the wording helpers of this package.

    catalog = house.catalog
    state = house.miniserver.state
    topic = command.device

    def told(e: "Entry") -> str:
        said = spoken_state(house, e) if lang != "en" else None
        return said or _reading(e.name, catalog.describe_state(e, state))

    def place(pool: list["Entry"]) -> list["Entry"]:
        if command.room is not None:
            found, _, resolved = _in_room(house, area, command, pool)
            return found if resolved else []
        local = [e for e in pool if e.room in area.rooms]
        return local or pool

    if topic == "power":
        meters = place([e for e in catalog.entries(only_allowed=True) if e.type == "Meter"])
        parts = [_reading(e.name, catalog.describe_state(e, state)) for e in meters if catalog.describe_state(e, state)]
        if not parts:
            return None
        wert = "; ".join(parts)
    elif topic == "climate":
        rooms = place([e for e in catalog.entries(only_allowed=True) if e.type == "IRoomControllerV2"])
        if not rooms:
            return None
        wert = ", ".join(told(e) for e in rooms)
    elif topic == "presence":
        people = place([e for e in catalog.entries(only_allowed=True) if e.type == "PresenceDetector"])
        if not people:
            return None
        wert = ", ".join(_reading(e.name, catalog.describe_state(e, state)) for e in people)
    elif topic == "window" and command.scope != "house":
        monitors = place([e for e in catalog.entries(only_allowed=True) if e.type == "WindowMonitor"])
        windows = place([e for e in catalog.entries(only_allowed=True) if e.type == "Window"])
        chosen = monitors or windows
        if not chosen:
            return None
        wert = ", ".join(told(e) for e in chosen)
    elif topic == "window" and command.scope == "house":
        entries = catalog.entries(only_allowed=True)
        windows = [(e, catalog.describe_state(e, state)) for e in entries if e.type == "Window"]
        monitors = [e for e in entries if e.type == "WindowMonitor"]
        if not windows and not monitors:
            return None
        parts = [f"{e.name} {_room_phrase(e.room, lang)}".strip() for e, text in windows if text and text != "zu"]
        counted = []
        for e in monitors:
            if named := windows_of(house, e):
                # The monitor knows each window by name: say which, not how many.
                parts += [f"{name} {_room_phrase(room, lang)}".strip() + (" (gekippt)" if how == "gekippt" and lang != "en" else "")
                          for name, room, how in named if not any(name.casefold() in p.casefold() for p in parts)]
                continue
            if any((state(e.uuid, key) or 0) > 0 for key in ("numOpen", "numTilted")):
                counted.append(_reading(e.name, catalog.describe_state(e, state)))
        if not parts and not counted:
            wert = "all windows are closed" if lang == "en" else "alle Fenster sind zu"
        else:
            said = []
            if parts:
                said.append(("open: " if lang == "en" else f"offen {'ist' if len(parts) == 1 else 'sind'}: ") + ", ".join(parts))
            wert = "; ".join(said + counted)
        return book.pick("state", lang, anrede=anrede, wert=wert, raum="")
    elif topic in ("gate", "alarm"):
        kinds = {"gate": ("Gate",), "alarm": ("Alarm",)}[topic]
        found = [e for e in catalog.entries(only_allowed=True) if e.type in kinds]
        if topic == "gate" and len(found) > 1 and command.scene:
            query = _tokens(command.scene)
            named = [e for e in found if _score(query, e) >= 1.0]
            found = named or found
        parts = [told(e) for e in found if catalog.describe_state(e, state)]
        if not parts:
            return None
        wert = ", ".join(parts)
    elif topic == "target":
        rooms = place([e for e in catalog.entries(only_allowed=True) if e.type == "IRoomControllerV2"])
        parts = []
        for e in rooms:
            target = state(e.uuid, "tempTarget")
            if isinstance(target, (int, float)):
                degrees = _number(round(float(target), 1), lang)
                where = _room_phrase(e.room, lang)
                parts.append(f"the heating {where} is set to {degrees} degrees".replace("  ", " ") if lang == "en"
                             else f"die Heizung {where} steht auf {degrees} Grad".replace("  ", " "))
        if not parts:
            return None
        wert = ", ".join(parts)
    elif topic == "light" and command.scope == "house":
        lights = [e for e in catalog.entries(only_allowed=True) if e.group == "light" and "off" in ACTIONS.get(e.type, ())]
        read = {e.uuid: {True: "an", False: "aus", None: ""}[lit(house, e)] for e in lights}
        # A light controller speaks for its circuits. Where it reports nothing, the circuits speak for themselves.
        known = [(e, read[e.uuid]) for e in lights if read[e.uuid] and not (e.parent and read.get(e.parent))]
        if not known:
            return None
        burning = [(f"{e.name} {_room_phrase(e.room, lang)}".strip() if lang == "en" else saying.room_phrase(e.room) if e.room and e.type == "LightControllerV2"
                    else f"{saying.thing(e, 'nom')} {_room_phrase(e.room, lang)}".strip()) for e, text in known if text != "aus"]
        if not burning:
            wert = "all lights are off" if lang == "en" else "alle Lichter sind aus"
        else:
            more = len(burning) - 4
            names = ", ".join(burning[:4]) + ((f" and {more} more" if lang == "en" else f" und {more} weitere") if more > 0 else "")
            wert = (f"still on: {names}" if lang == "en" else f"Licht brennt noch {names}")
        return book.pick("state", lang, anrede=anrede, wert=wert, raum="")
    else:
        probe = QuickCommand("up" if topic == "shade" else "on", command.room, command.prep, "shade" if topic == "shade" else "light")
        found, _ = targets(house, area, probe)
        if not found:
            return None
        wert = ", ".join(told(e) for e in found)
    return book.pick("state", lang, anrede=anrede, wert=wert, raum="")


def clock_reply(command: QuickCommand, now: datetime, lang: str, anrede: str | None, book: "PhraseBook") -> str:
    if lang == "en":
        uhrzeit = f"{now:%H:%M}"
        datum = f"{now:%A, %B} {now.day}"
    else:
        uhrzeit = f"{now.hour} Uhr {now.minute:02d}" if now.minute else f"{now.hour} Uhr"
        datum = f"{WEEKDAYS[now.weekday()]}, der {now.day}. {MONTHS[now.month - 1]}"
    return book.pick(command.kind, lang, anrede=anrede, uhrzeit=uhrzeit, datum=datum)


INTENT = {
    ("light", "on"): "light_on",
    ("light", "off"): "light_off",
    ("named", "on"): "light_on",
    ("named", "off"): "light_off",
    ("kind", "on"): "light_on",
    ("kind", "off"): "light_off",
    ("mood", "scene"): "scene",
    ("dim", "dim"): "dim",
    ("shade", "up"): "shade_up",
    ("shade", "down"): "shade_down",
    ("shade", "stop"): "shade_stop",
    ("shade", "position"): "shade_set",
    ("window", "open"): "window",
    ("window", "close"): "window",
    ("window", "stop"): "window",
    ("window", "position"): "window",
    ("slat", "slat"): "slat",
    ("climate", "temperature"): "climate",
    ("climate", "mode"): "climate",
    ("color", "color"): "color",
    ("white", "white"): "color",
}


_CLIMATE_LABELS = {"automatik": "Automatik", "auto": "Automatik", "heizen": "Heizen", "kühlen": "Kühlen", "kuehlen": "Kühlen", "manuell": "Manuell"}
_UNITS = {
    "de": {"dim": "Prozent", "position": "Prozent", "slat": "Prozent", "temperature": "Grad", "white": "Kelvin"},
    "en": {"dim": "percent", "position": "percent", "slat": "percent", "temperature": "degrees", "white": "kelvin"},
}


def _number(value, lang: str) -> str:
    text = f"{float(value):g}"
    return text if lang == "en" else text.replace(".", ",")


def receipt(command, room, lang, anrede, book):
    """The order is taken, the device has not reported yet: a butler's acknowledgement plus what was understood."""
    line = book.pick("switch_ack", lang, anrede=anrede)
    details = []
    if command.room or command.scope == "house":
        details.append(_anrede_and_place(command, room, lang))
    key = "en" if lang == "en" else "de"
    if command.kind == "climate" and command.action == "mode":
        details.append(("to " if lang == "en" else "auf ") + _CLIMATE_LABELS.get(command.scene or "", command.scene or ""))
    elif command.scene:
        details.append(command.scene)
    elif isinstance(command.value, (float, int)) and command.action in _UNITS[key]:
        target = "to" if lang == "en" else "auf"
        details.append(f"{target} {_number(command.value, lang)} {_UNITS[key][command.action]}")
    return format_receipt(line, details)


def format_receipt(line, details):
    """ "Sehr wohl, Sir." or "Sehr wohl, Sir. Im Wohnzimmer auf 30 Prozent." Spoken, so no brackets and no symbols."""
    said = " ".join(d for d in details if d).strip()
    return line if not said else f"{line} {said[:1].upper()}{said[1:]}."


def reply(command: QuickCommand, room_label: str | None, lang: str, anrede: str | None, ok: bool, book: "PhraseBook") -> str:
    if not ok:
        return book.pick("failed", lang, anrede=anrede)
    if lang == "de" and command.kind in {"kind", "named"} and command.action in {"on", "off"}:
        return book.pick("switch_ack", lang, anrede=anrede)
    intent = INTENT[(command.kind, command.action)]
    if command.kind == "mood":
        wert = command.scene or ""
    elif command.kind == "climate" and command.action == "temperature":
        wert = f"{_number(command.value, lang)} {_UNITS['en' if lang == 'en' else 'de']['temperature']}"
    elif command.kind == "climate":
        wert = _CLIMATE_LABELS.get(command.scene or "", command.scene or "")
    elif command.kind == "window" and command.action == "open":
        wert = "auf"
    elif command.kind == "window" and command.action == "close":
        wert = "zu"
    elif command.kind == "window" and command.action == "stop":
        wert = "an"
    elif command.kind in ("color", "white"):
        wert = command.scene or command.value or ""
    else:
        wert = command.scene if command.scene else (command.value or "")
    return book.pick(intent, lang, raum=_anrede_and_place(command, room_label, lang), anrede=anrede, wert=wert)
