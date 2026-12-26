"""Spoken sentences for instant answers, in Jarvis' personality.

Instant answers skip Gemini, so their wording comes from a phrase book. Gemini
writes that book once from the configured personality and Jarvis picks a
different variant each time. Until it exists, or without Gemini, a built-in
butler-style book is used.

Placeholders: {raum} (e.g. "im Esszimmer", may be empty), {, anrede}
(", Sir" or empty), {wert}, {uhrzeit}, {datum}.
"""

from __future__ import annotations

import hashlib
import json
import logging
import random
import re
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import persona

if TYPE_CHECKING:
    from .gemini import Brain

log = logging.getLogger(__name__)

INTENTS = (
    "light_on", "light_off", "dim", "scene", "shade_up", "shade_down", "shade_stop", "shade_set",
    "state", "window", "slat", "climate", "color", "music", "confirm_ask",
    "time", "date", "temperature", "failed", "offline",
    "offer_done", "offer_declined",
    "timer_set", "reminder_set", "timer_left", "timer_none", "timer_cancel", "timer_due", "timer_due_plain", "reminder_due",
)
REQUIRED = {
    "light_on": "{raum}", "light_off": "{raum}", "shade_up": "{raum}", "shade_down": "{raum}", "shade_stop": "{raum}",
    "dim": "{wert}", "scene": "{wert}", "shade_set": "{wert}", "state": "{wert}", "window": "{wert}",
    "slat": "{wert}", "climate": "{wert}", "color": "{wert}", "music": "{wert}", "confirm_ask": "{wert}",
    "temperature": "{wert}", "time": "{uhrzeit}", "date": "{datum}",
    "timer_set": "{wert}", "reminder_set": "{wert}", "timer_left": "{wert}", "timer_due": "{wert}", "reminder_due": "{wert}",
}
PLACEHOLDERS = ("{raum}", "{, anrede}", "{wert}", "{uhrzeit}", "{datum}")
MIN_VARIANTS = 2
BOOK_VERSION = 2

DEFAULT: dict[str, dict[str, list[str]]] = {
    "de": {
        # Spoken while the device has not reported its new state yet: the order is taken, no state is claimed.
        "switch_ack": [
            "Sehr wohl{, anrede}.",
            "Wird gemacht{, anrede}.",
            "Sofort{, anrede}.",
            "Gern{, anrede}.",
            "Selbstverständlich{, anrede}.",
            "Wie Sie wünschen{, anrede}.",
            "Kommt sofort{, anrede}.",
            "Mit Vergnügen{, anrede}.",
            "Natürlich{, anrede}.",
            "Ich kümmere mich darum{, anrede}.",
            "Ist veranlasst{, anrede}.",
            "Zu Ihren Diensten{, anrede}.",
        ],
        "light_on": [
            "Sehr wohl{, anrede}. Das Licht {raum} ist an.",
            "Erledigt{, anrede}. Licht {raum} ist an.",
            "Wie gewünscht{, anrede}, es ist hell {raum}.",
            "Selbstverständlich{, anrede}. Das Licht {raum} ist eingeschaltet.",
            "Das Licht {raum} leuchtet{, anrede}.",
            "Gern{, anrede}. Ich habe das Licht {raum} eingeschaltet.",
            "Schon geschehen{, anrede}. Das Licht {raum} brennt.",
            "Licht {raum} an{, anrede}.",
            "Natürlich{, anrede}. Jetzt ist es hell {raum}.",
            "Mit Vergnügen{, anrede}. Die Beleuchtung {raum} ist an.",
            "Die Lampen {raum} sind an{, anrede}.",
            "Wie Sie wünschen{, anrede}. Die Beleuchtung {raum} ist eingeschaltet.",
            "Es werde Licht {raum}{, anrede}.",
            "Ist erledigt{, anrede}. Die Lampen {raum} leuchten.",
        ],
        "light_off": [
            "Sehr wohl{, anrede}. Das Licht {raum} ist aus.",
            "Erledigt{, anrede}. Licht {raum} ist aus.",
            "Wie gewünscht{, anrede}, es ist dunkel {raum}.",
            "Selbstverständlich{, anrede}. Das Licht {raum} ist ausgeschaltet.",
            "Das Licht {raum} ist gelöscht{, anrede}.",
            "Gern{, anrede}. Ich habe das Licht {raum} ausgeschaltet.",
            "Schon geschehen{, anrede}. Die Lampen {raum} sind aus.",
            "Licht {raum} aus{, anrede}.",
            "Natürlich{, anrede}. Jetzt ist es dunkel {raum}.",
            "Mit Vergnügen{, anrede}. Die Beleuchtung {raum} ist aus.",
            "Die Beleuchtung {raum} ist ausgeschaltet{, anrede}.",
            "Wie Sie wünschen{, anrede}. Das Licht {raum} bleibt aus.",
            "Ist erledigt{, anrede}. Kein Licht mehr {raum}.",
        ],
        "dim": [
            "Das Licht {raum} steht auf {wert} Prozent{, anrede}.",
            "Sehr wohl{, anrede}. {wert} Prozent {raum}.",
            "Gedimmt auf {wert} Prozent {raum}{, anrede}.",
            "Wie gewünscht{, anrede}, {wert} Prozent {raum}.",
            "Erledigt{, anrede}. Licht {raum} auf {wert} Prozent.",
            "Selbstverständlich{, anrede}. Das Licht {raum} ist auf {wert} Prozent.",
        ],
        "scene": [
            "Sehr wohl{, anrede}. Stimmung {wert} {raum}.",
            "Stimmung {wert} {raum} ist aktiv{, anrede}.",
            "Wie gewünscht{, anrede}, Stimmung {wert} {raum}.",
            "Gern{, anrede}. {wert} {raum} ist eingestellt.",
            "Erledigt{, anrede}. {wert} {raum} läuft.",
            "Selbstverständlich{, anrede}. Stimmung {wert}.",
        ],
        "shade_up": [
            "Die Rollos {raum} fahren hoch{, anrede}.",
            "Sehr wohl{, anrede}. Die Rollos {raum} fahren hoch.",
            "Gern{, anrede}. Die Rollos {raum} öffnen sich.",
            "Wie gewünscht{, anrede}, die Rollos {raum} gehen auf.",
            "Selbstverständlich{, anrede}. Rollos {raum} fahren hoch.",
            "Etwas Tageslicht {raum}{, anrede}, kommt sofort.",
        ],
        "shade_down": [
            "Die Rollos {raum} fahren runter{, anrede}.",
            "Sehr wohl{, anrede}. Die Rollos {raum} fahren runter.",
            "Gern{, anrede}. Die Rollos {raum} schließen sich.",
            "Wie gewünscht{, anrede}, die Rollos {raum} gehen zu.",
            "Selbstverständlich{, anrede}. Rollos {raum} fahren runter.",
            "Die Rollos {raum} sind unterwegs nach unten{, anrede}.",
        ],
        "shade_stop": [
            "Die Rollos {raum} halten an{, anrede}.",
            "Sehr wohl{, anrede}. Die Rollos {raum} bleiben stehen.",
            "Angehalten {raum}{, anrede}.",
            "Die Rollos {raum} bleiben, wo sie sind{, anrede}.",
        ],
        "shade_set": [
            "Die Rollos {raum} fahren auf {wert} Prozent{, anrede}.",
            "Sehr wohl{, anrede}. Rollos {raum} auf {wert} Prozent.",
            "Wie gewünscht{, anrede}, {wert} Prozent {raum}.",
            "Gern{, anrede}. Die Rollos {raum} gehen auf {wert} Prozent.",
        ],
        "time": [
            "Es ist {uhrzeit}{, anrede}.",
            "Wir haben {uhrzeit}{, anrede}.",
            "Gerade ist es {uhrzeit}{, anrede}.",
            "{uhrzeit}{, anrede}.",
            "Es ist jetzt {uhrzeit}{, anrede}.",
        ],
        "date": [
            "Heute ist {datum}{, anrede}.",
            "Es ist {datum}{, anrede}.",
            "{datum}{, anrede}.",
        ],
        "temperature": [
            "Es sind {wert} {raum}{, anrede}.",
            "Gerade sind es {wert} {raum}{, anrede}.",
            "Aktuell {wert} {raum}{, anrede}.",
            "Ich messe {wert} {raum}{, anrede}.",
            "Die Temperatur {raum} liegt bei {wert}{, anrede}.",
            "{wert} {raum}{, anrede}.",
        ],
        "failed": [
            "Verzeihung{, anrede}, das hat nicht geklappt.",
            "Das ließ sich leider nicht ausführen{, anrede}.",
            "Ich bedaure{, anrede}, das ist mir nicht gelungen.",
        ],
        "offline": [
            "Verzeihung{, anrede}, meine Verbindung nach draußen ist gerade unterbrochen. Licht und Rollos schalte ich weiterhin.",
            "Ich bedaure{, anrede}, darauf habe ich im Moment keinen Zugriff. Licht und Rollos funktionieren weiter.",
        ],
        "offer_done": [
            "Sehr wohl{, anrede}.",
            "Erledigt{, anrede}.",
            "Wie Sie wünschen{, anrede}.",
            "Ist veranlasst{, anrede}.",
        ],
        "offer_declined": [
            "Sehr wohl{, anrede}.",
            "Wie Sie meinen{, anrede}.",
            "Dann lasse ich es so{, anrede}.",
        ],
        "timer_set": [
            "Sehr wohl{, anrede}. Der Timer läuft, {wert}.",
            "Timer auf {wert} gestellt{, anrede}.",
            "In {wert} melde ich mich{, anrede}.",
        ],
        "reminder_set": [
            "Sehr wohl{, anrede}, ich erinnere Sie {wert}.",
            "Notiert{, anrede}. Ich melde mich {wert}.",
            "Ich denke daran{, anrede}, {wert}.",
        ],
        "timer_left": [
            "Noch {wert}{, anrede}.",
            "Der Timer läuft noch {wert}{, anrede}.",
            "Es bleiben {wert}{, anrede}.",
        ],
        "timer_none": [
            "Es läuft gerade kein Timer{, anrede}.",
            "Derzeit ist kein Timer gestellt{, anrede}.",
        ],
        "timer_cancel": [
            "Der Timer ist gestoppt{, anrede}.",
            "Erledigt{, anrede}, der Timer ist abgebrochen.",
        ],
        "timer_due": [
            "Verzeihung{, anrede}, die Zeit für {wert} ist um.",
            "Ihr Timer für {wert} ist abgelaufen{, anrede}.",
        ],
        "timer_due_plain": [
            "Verzeihung{, anrede}, Ihr Timer ist abgelaufen.",
            "Die Zeit ist um{, anrede}.",
        ],
        "reminder_due": [
            "Eine Erinnerung{, anrede}: {wert}.",
            "Sie wollten daran denken{, anrede}: {wert}.",
        ],
        "state": [
            "{wert}{, anrede}.",
            "Derzeit gilt{, anrede}: {wert}.",
            "Soweit ich sehe{, anrede}: {wert}.",
            "Im Moment{, anrede}: {wert}.",
            "Aktuell{, anrede}: {wert}.",
        ],
        "window": [
            "Das Fenster {raum} fährt {wert}{, anrede}.",
            "Sehr wohl{, anrede}. Fenster {raum} {wert}.",
            "Wie gewünscht{, anrede}, Fenster {raum} {wert}.",
            "Gern{, anrede}. Das Fenster {raum} geht {wert}.",
        ],
        "slat": [
            "Die Lamellen {raum} stehen auf {wert} Prozent{, anrede}.",
            "Sehr wohl{, anrede}. Lamellen {raum} auf {wert} Prozent.",
            "Wie gewünscht{, anrede}, Lamellen {raum} auf {wert} Prozent.",
            "Gern{, anrede}. Ich stelle die Lamellen {raum} auf {wert} Prozent.",
        ],
        "climate": [
            "Die Heizung {raum} steht auf {wert}{, anrede}.",
            "Sehr wohl{, anrede}. Heizung {raum} auf {wert}.",
            "Wie gewünscht{, anrede}, {wert} {raum}.",
            "Gern{, anrede}. Die Heizung {raum} ist auf {wert} gestellt.",
            "Selbstverständlich{, anrede}. {wert} {raum}.",
            "Erledigt{, anrede}. Heizung {raum}: {wert}.",
        ],
        "color": [
            "Das Licht {raum} wird {wert}{, anrede}.",
            "Sehr wohl{, anrede}. {wert} {raum}.",
            "Wie gewünscht{, anrede}, {wert} {raum}.",
            "Gern{, anrede}. Das Licht {raum} leuchtet {wert}.",
        ],
        "music": [
            "Sehr wohl{, anrede}. {wert}.",
            "Wie gewünscht{, anrede}, {wert}.",
            "Selbstverständlich{, anrede}. {wert}.",
            "Gern{, anrede}. {wert}.",
            "Kommt sofort{, anrede}: {wert}.",
            "Erledigt{, anrede}. {wert}.",
        ],
        "confirm_ask": [
            "Soll ich {wert}{, anrede}?",
            "Darf ich {wert}{, anrede}?",
            "Zur Sicherheit{, anrede}: Soll ich {wert}?",
            "Ich würde {wert}{, anrede}. Einverstanden?",
        ],
        # The next four are always spoken from here; Gemini does not rewrite them.
        "action_set": [
            "Sehr wohl{, anrede}, {wert}.",
            "Wird gemacht{, anrede}, {wert}.",
            "Notiert{, anrede}, {wert} erledige ich das.",
            "Gern{, anrede}, {wert} kümmere ich mich darum.",
        ],
        "wake_set": [
            "Sehr wohl{, anrede}, ich wecke Sie {wert}.",
            "Der Wecker steht{, anrede}, {wert}.",
            "Notiert{, anrede}. Ich melde mich {wert}.",
        ],
        "action_failed": [
            "Verzeihung{, anrede}, das Vorgemerkte ließ sich nicht ausführen: {wert}.",
        ],
        "no_response": [
            "Verzeihung{, anrede}, {wert} hat nicht reagiert.",
            "{wert} hat leider nicht reagiert{, anrede}.",
        ],
        "no_response_many": [
            "Verzeihung{, anrede}, {wert} haben nicht reagiert.",
        ],
    },
    "en": {
        "switch_ack": [
            "Very good{, anrede}.", "Right away{, anrede}.", "Certainly{, anrede}.", "Of course{, anrede}.",
            "As you wish{, anrede}.", "With pleasure{, anrede}.", "Consider it done{, anrede}.",
        ],
        "light_on": [
            "Very good{, anrede}. The lights {raum} are on.",
            "The lights {raum} are on{, anrede}.",
            "Done{, anrede}. Lights {raum} on.",
            "Certainly{, anrede}. The lights {raum} are lit.",
            "As you wish{, anrede}. The lights {raum} are on.",
            "Of course{, anrede}. It is bright {raum}.",
        ],
        "light_off": [
            "Very good{, anrede}. The lights {raum} are off.",
            "The lights {raum} are off{, anrede}.",
            "Done{, anrede}. Lights {raum} off.",
            "Certainly{, anrede}. The lights {raum} are out.",
            "As you wish{, anrede}. The lights {raum} are off.",
            "Of course{, anrede}. It is dark {raum}.",
        ],
        "dim": ["Lights {raum} at {wert} percent{, anrede}.", "Dimmed to {wert} percent {raum}{, anrede}.", "Very good{, anrede}. {wert} percent {raum}."],
        "shade_up": ["Raising the blinds {raum}{, anrede}.", "The blinds {raum} are going up{, anrede}.", "Very good{, anrede}. Opening the blinds {raum}."],
        "shade_down": ["Lowering the blinds {raum}{, anrede}.", "The blinds {raum} are going down{, anrede}.", "Very good{, anrede}. Closing the blinds {raum}."],
        "shade_stop": ["Stopping the blinds {raum}{, anrede}.", "The blinds {raum} have stopped{, anrede}."],
        "shade_set": ["Blinds {raum} to {wert} percent{, anrede}.", "Very good{, anrede}. {wert} percent {raum}."],
        "time": ["It is {uhrzeit}{, anrede}.", "The time is {uhrzeit}{, anrede}."],
        "date": ["Today is {datum}{, anrede}.", "It is {datum}{, anrede}."],
        "temperature": ["It is {wert} {raum}{, anrede}.", "Currently {wert} {raum}{, anrede}."],
        "failed": ["My apologies{, anrede}, that did not work.", "I'm afraid that failed{, anrede}."],
        "offline": ["My apologies{, anrede}, my outside connection is down at the moment. Lights and blinds still work."],
        "scene": ["Mood {wert} {raum}{, anrede}.", "Very good{, anrede}. {wert} is set."],
        "offer_done": ["Very good{, anrede}.", "Done{, anrede}.", "As you wish{, anrede}."],
        "offer_declined": ["Very well{, anrede}.", "As you wish{, anrede}.", "I'll leave it then{, anrede}."],
        "timer_set": ["Very good{, anrede}. Timer set for {wert}.", "I'll let you know in {wert}{, anrede}."],
        "reminder_set": ["Very good{, anrede}, I'll remind you {wert}.", "Noted{, anrede}. I'll remind you {wert}."],
        "timer_left": ["{wert} to go{, anrede}.", "The timer has {wert} left{, anrede}."],
        "timer_none": ["No timer is running{, anrede}.", "There is no timer set{, anrede}."],
        "timer_cancel": ["Timer cancelled{, anrede}.", "Done{, anrede}, the timer is off."],
        "timer_due": ["Pardon me{, anrede}, time is up for {wert}.", "Your {wert} timer is done{, anrede}."],
        "timer_due_plain": ["Pardon me{, anrede}, your timer is done.", "Time is up{, anrede}."],
        "reminder_due": ["A reminder{, anrede}: {wert}.", "You wanted me to remind you{, anrede}: {wert}."],
        "state": [
            "{wert}{, anrede}.",
            "Right now{, anrede}: {wert}.",
            "At the moment{, anrede}: {wert}.",
            "As far as I can see{, anrede}: {wert}.",
        ],
        "window": ["The window {raum} is going {wert}{, anrede}.", "Very good{, anrede}. Window {raum} {wert}."],
        "slat": ["Slats {raum} at {wert} percent{, anrede}.", "Very good{, anrede}. Slats at {wert} percent."],
        "climate": ["Heating {raum} set to {wert}{, anrede}.", "Very good{, anrede}. {wert} {raum}."],
        "color": ["The light {raum} turns {wert}{, anrede}.", "Very good{, anrede}. {wert} {raum}."],
        "music": ["Very good{, anrede}. {wert}.", "Certainly{, anrede}. {wert}."],
        "confirm_ask": ["Shall I {wert}{, anrede}?", "May I {wert}{, anrede}?"],
        "action_set": ["Very good{, anrede}, {wert}.", "Noted{, anrede}, {wert}."],
        "wake_set": ["Very good{, anrede}, I'll wake you {wert}."],
        "action_failed": ["My apologies{, anrede}, the planned action could not be carried out: {wert}."],
        "no_response": ["My apologies{, anrede}, {wert} did not respond."],
        "no_response_many": ["My apologies{, anrede}, {wert} did not respond."],
    },
}

def _friday_book() -> dict[str, dict[str, list[str]]]:
    """Friday's built-in book: the same facts in her words. Two butler's phrases may turn into the same one."""
    book = {lang: {intent: list(dict.fromkeys(persona.hers(line) for line in lines)) for intent, lines in section.items()}
            for lang, section in DEFAULT.items()}
    for lang, section in FRIDAY_OWN.items():
        for intent, lines in section.items():
            book[lang][intent] = list(lines)
    return book


# Where turning the butler's words around is not enough.
FRIDAY_OWN: dict[str, dict[str, list[str]]] = {
    "de": {
        "switch_ack": [
            "Alles klar{, anrede}.", "Geht klar{, anrede}.", "Mach ich{, anrede}.", "Bin dran{, anrede}.", "Schon dabei{, anrede}.",
            "Verstanden{, anrede}.", "Kommt sofort{, anrede}.", "Läuft{, anrede}.", "Ist unterwegs{, anrede}.", "Übernehme ich{, anrede}.",
        ],
        "offline": [
            "Sorry{, anrede}, ich komme gerade nicht ins Netz. Licht und Rollos schalte ich trotzdem.",
            "Meine Leitung nach draußen ist weg{, anrede}. Das Haus habe ich weiter im Griff.",
        ],
        "failed": [
            "Sorry{, anrede}, das hat nicht geklappt.", "Das ging schief{, anrede}.", "Kein Glück{, anrede}, das ließ sich nicht ausführen.",
        ],
        "offer_done": ["Alles klar{, anrede}.", "Erledigt{, anrede}.", "Geht klar{, anrede}.", "Schon passiert{, anrede}."],
        "offer_declined": ["Alles klar{, anrede}.", "Auch gut{, anrede}.", "Dann lasse ich es so{, anrede}."],
        "timer_due": ["Hey{, anrede}, die Zeit für {wert} ist um.", "Ihr Timer für {wert} ist durch{, anrede}."],
        "timer_due_plain": ["Hey{, anrede}, Ihr Timer ist durch.", "Die Zeit ist um{, anrede}."],
        "reminder_due": ["Kurze Erinnerung{, anrede}: {wert}.", "Sie wollten daran denken{, anrede}: {wert}."],
        "state": ["{wert}{, anrede}.", "Aktueller Stand{, anrede}: {wert}.", "Das zeigt mir das Haus{, anrede}: {wert}.", "Im Moment{, anrede}: {wert}."],
        "confirm_ask": ["Soll ich {wert}{, anrede}?", "Nur zur Sicherheit{, anrede}: Soll ich {wert}?", "Ich würde {wert}{, anrede}. In Ordnung?"],
    },
}

GENERATE = """Formuliere Bestätigungssätze für einen Sprachassistenten, genau in deinem Stil und deiner Persönlichkeit.
Jede Situation bekommt 8 kurze Sätze (höchstens 12 Wörter), die gesprochen werden.
Die 8 Sätze einer Situation müssen sich in der Satzform unterscheiden. Nicht denselben Kernsatz mit anderem Vorspann wiederholen, also nicht mehrfach „Das Licht ist an“ oder „Sehr wohl, das Licht ist an“.
Kein Satz beginnt mit „Ja“, „Okay“ oder „Klar“, und jeder nennt, worum es geht (Licht, Rollos, Heizung, Uhrzeit …).
Es sind vollständige, grammatisch richtige Sätze, wie man sie im Raum laut sagen würde: schlicht, höflich, ohne Technikwörter (Auftrag, Befehl, Steuerung, Server), ohne Klammern und ohne Wortspiele, die missverständlich klingen („es brennt“). Jeder Satz muss auch dann stimmen, wenn {raum} oder {, anrede} leer bleibt.
Platzhalter exakt so übernehmen:
- {raum}: Ortsangabe wie "im Esszimmer" oder leer. Muss in light_on, light_off, shade_up, shade_down vorkommen.
- {, anrede}: wird zu ", Sir" oder entfällt. Nur dort, wo eine Anrede mit Komma natürlich klingt.
- {wert}: Prozentzahl in dim, Name der Stimmung in scene, Temperatur in temperature; dort Pflicht. {uhrzeit}: Uhrzeit, Pflicht in time. {datum}: Datum, Pflicht in date.
Situationen: light_on (Licht an), light_off (Licht aus), dim (Licht gedimmt), scene (Lichtstimmung {wert} aktiv),
shade_up (Rollos hoch), shade_down (Rollos runter), shade_stop (Rollos angehalten, {raum} Pflicht),
shade_set (Rollos auf {wert} Prozent, {wert} und {raum} Pflicht),
state (Zustand vorlesen, {wert} ist der ganze Stand), window (Fenster, {wert} ist auf, zu oder eine Stellung),
slat (Lamellen auf {wert} Prozent), climate (Heizung auf {wert}), color (Lichtfarbe {wert}),
music ({wert} ist pausiert, der Titel oder lauter), confirm_ask (Ja/Nein-Frage, {wert} ist die Handlung),
time (Uhrzeit nennen), date (Datum nennen),
temperature (Temperatur {wert} nennen, {raum} wie "im Bad" oder "draußen"),
failed (Aktion fehlgeschlagen), offline (KI nicht erreichbar, Licht und Rollos funktionieren weiter),
offer_done (dein eigener Vorschlag wurde nach einem Ja ausgeführt, sehr kurz),
offer_declined (dein Vorschlag wurde abgelehnt, kurz und gelassen),
timer_set (Timer gestellt, {wert} = Dauer wie "eine Stunde"), reminder_set (Erinnerung notiert, {wert} = "in 20 Minuten" oder "um 18 Uhr"),
timer_left (Restzeit {wert} wie "42 Minuten für Essen"), timer_none (kein Timer läuft), timer_cancel (Timer gestoppt),
timer_due (Timer abgelaufen, {wert} = Name wie "Essen"), timer_due_plain (Timer abgelaufen, ohne Namen),
reminder_due (Erinnerung fällig, {wert} = Inhalt wie "die Wäsche").
Antworte nur mit JSON: {"de": {"light_on": [...], ...}, "en": {"light_on": [...], ...}}. "en" auf Englisch."""


def _clean(text: str) -> str:
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"\s+([.,!?])", r"\1", text)
    text = re.sub(r"^([.,]\s*)+", "", text).strip()
    return text[:1].upper() + text[1:] if text else text


def fill(template: str, *, raum: str = "", anrede: str | None = None, wert: Any = "", uhrzeit: str = "", datum: str = "") -> str:
    out = (
        template.replace("{, anrede}", f", {anrede}" if anrede else "")
        .replace("{raum}", raum)
        .replace("{wert}", str(wert))
        .replace("{uhrzeit}", uhrzeit)
        .replace("{datum}", datum)
    )
    return _clean(out)


# What the written variants of an intent must be about. A model wrote "Ja, {raum}." for "light on".
_SUBJECT = {
    "light_on": r"licht|lamp|leucht|beleucht|hell|light|lamp",
    "light_off": r"licht|lamp|leucht|beleucht|dunkel|light|lamp|dark",
    "shade_up": r"rollo|jalousie|beschatt|rolll|raffstore|blind|shade|tageslicht|daylight",
    "shade_down": r"rollo|jalousie|beschatt|rolll|raffstore|blind|shade|schatten",
    "shade_stop": r"rollo|jalousie|beschatt|rolll|raffstore|blind|shade|halt|stopp|stop",
    "climate": r"heiz|regler|temperatur|grad|heating|\{wert\}",
}
# Also what nobody wants to hear from an assistant, in books written earlier too.
_TECHNICAL = re.compile(r"\bboss\b|auftrag|befehl|miniserver|steuerung|übermittel|empfang|request|command", re.I)
_BARE_LEAD = re.compile(r"^\s*(?:ja|jo|okay|ok|klar|yes|yeah)\b", re.I)


def _good(intent: str, text: str) -> bool:
    """A variant that a listener understands without having seen the order."""
    if _TECHNICAL.search(text) or _BARE_LEAD.match(text):
        return False
    words = re.sub(r"\{[^}]*\}", " ", text).split()
    if len(words) < 2:
        return False
    subject = _SUBJECT.get(intent)
    return subject is None or re.search(subject, text, re.I) is not None


FRIDAY_DEFAULT = _friday_book()


def validate(data: Any, base: dict[str, dict[str, list[str]]] = DEFAULT) -> dict[str, dict[str, list[str]]]:
    """Keep only well-formed variants; an intent with too few falls back to the defaults."""
    book: dict[str, dict[str, list[str]]] = {}
    for lang in ("de", "en"):
        section = data.get(lang) if isinstance(data, dict) else None
        book[lang] = {}
        for intent in INTENTS:
            variants = section.get(intent) if isinstance(section, dict) else None
            good = []
            for text in variants if isinstance(variants, list) else []:
                if not isinstance(text, str) or not 3 <= len(text) <= 160:
                    continue
                if REQUIRED.get(intent) and REQUIRED[intent] not in text:
                    continue
                stray = re.findall(r"\{[^}]*\}", text)
                if any(token not in PLACEHOLDERS for token in stray):
                    continue
                if not _good(intent, text):
                    continue
                good.append(text.strip())
            book[lang][intent] = good if len(good) >= MIN_VARIANTS else list(base[lang][intent])
    return book


class PhraseBook:
    def __init__(self, path: Path, base: dict[str, dict[str, list[str]]] = DEFAULT):
        self.path = path
        self.base = base
        self._book = base
        self.persona_hash: str | None = None
        self.generated_at: float | None = None
        self._recent: dict[tuple[str, str], list[str]] = {}
        self._load()

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text("utf-8"))
        except (OSError, ValueError):
            return
        self._book = validate(data.get("book"), self.base)
        self.persona_hash = data.get("persona_hash")
        self.generated_at = data.get("generated_at")

    @staticmethod
    def hash_of(prompt: str) -> str:
        # The version changes with GENERATE, so a book written from older instructions is rewritten once.
        return hashlib.sha256(f"{BOOK_VERSION}\n{prompt.strip()}".encode("utf-8")).hexdigest()[:16]

    def variants(self, intent: str, lang: str) -> list[str]:
        lang_key = "en" if lang == "en" else "de"
        if intent == "switch_ack":
            return self.base[lang_key][intent]  # Receipt wording also applies to previously generated books.
        active = self._book.get(lang_key, {}).get(intent) or []
        base = self.base[lang_key].get(intent) or self.base["de"][intent]
        return list(dict.fromkeys([*active, *base]))

    def pick(self, intent: str, lang: str, **values: Any) -> str:
        variants = self.variants(intent, lang)
        key = (lang, intent)
        recent = self._recent.setdefault(key, [])
        choices = [v for v in variants if v not in recent] or variants
        template = random.choice(choices)
        recent.append(template)
        del recent[: max(0, len(recent) - max(1, len(variants) - 1))]
        return fill(template, **values)

    def examples(self, lang: str = "de") -> list[str]:
        book = self._book.get(lang, {})
        address = persona.address("sir")
        return [
            fill(book["light_on"][0], raum="im Esszimmer", anrede=address),
            fill(book["shade_down"][0], raum="im Wohnzimmer", anrede=address),
            fill(book["time"][0], uhrzeit="10 Uhr 30", anrede=address),
        ]

    def current_for(self, prompt: str) -> bool:
        return self.persona_hash == self.hash_of(prompt)

    async def generate(self, brain: "Brain", prompt: str) -> None:
        from google.genai import types

        config = types.GenerateContentConfig(
            system_instruction=prompt,
            response_mime_type="application/json",
            thinking_config=brain._thinking(),
            max_output_tokens=brain.tokens(8192),
        )
        response = await brain.generate(
            [types.Content(role="user", parts=[types.Part.from_text(text=persona.instructed(GENERATE))])], config
        )
        data = json.loads(response.text or "{}")
        self._book = validate(data, self.base)
        self.persona_hash = self.hash_of(prompt)
        self.generated_at = time.time()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(
                {"book": self._book, "persona_hash": self.persona_hash, "generated_at": self.generated_at},
                ensure_ascii=False,
                indent=1,
            ),
            "utf-8",
        )
        log.info("Sofortantworten aus der Persönlichkeit neu formuliert")
