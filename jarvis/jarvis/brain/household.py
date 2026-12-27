"""What a household asks for besides switching, answered in the house: lists, notes, undo, repeat, history, reports.

"Setz Milch und Brot auf die Einkaufsliste", "Merk dir, dass die Tonne donnerstags kommt", "Mach das rückgängig",
"Was hast du gesagt?", "Wann wurde das Garagentor zuletzt geöffnet?", "Ist alles zu und aus?".
"""

from __future__ import annotations

import re
import time
from dataclasses import replace
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from .. import overview, undo
from ..agenda import DAYS, MONTHS, date_text, holds
from ..lists import SHOPPING, list_name
from . import quick, saying, when
from .daily import Daily
from .orders import words_of
from .routines import SPLIT
from .tools import Pending, Turn

if TYPE_CHECKING:
    from ..house import House

NOTES_LIMIT = 4000

_LIST = r"(?P<list>(?:[\wäöüß]+[ -]?)?liste|einkaufszettel|to[ -]?do[ -]?liste)"
_ARTICLE = r"(?:die|der|den|dem|unsere|unserer|meine|meiner|unseren|meinen)"
_LIST_ADD = (
    re.compile(rf"^(?:setze?|schreibe?|packe?|notiere?|tue?|nimm|füge?|mache?|leg)(?: mir| uns| mal| noch| auch)* (?P<items>.+?) (?:noch |mit |auch )*(?:auf|zu|zur|in) (?:{_ARTICLE} )?{_LIST}(?: (?:hinzu|dazu|rauf|drauf|auf|mit auf))?$"),
    re.compile(rf"^(?P<items>(?!was |wie |welche |steht |ist |sind |habe |hab ).+?) (?:(?:muss|müssen|kommt|kommen|gehört|gehören|soll|sollen) )?(?:noch |mit |auch )*(?:auf|zu|zur) (?:{_ARTICLE} )?{_LIST}(?: (?:setzen|schreiben|hinzufügen|packen|notieren|hinzu|dazu|bitte))?$"),
    re.compile(rf"^(?:auf|zu|zur) (?:{_ARTICLE} )?{_LIST} (?:kommt|kommen|gehört|gehören|muss|müssen|soll|sollen)(?: noch| auch)* (?P<items>.+?)$"),
)
# "Butter ist alle, setz sie auf die Einkaufsliste", "Wir haben keine Milch mehr, schreib sie auf die Liste".
_LIST_GONE = re.compile(rf"^(?:(?:die |der |das |unsere? )?(?P<items>[\wäöüß -]+?) (?:ist|sind|geht|gehen)(?: \w+)? (?:alle|leer|aus|aufgebraucht|zu ende)|wir (?:haben|brauchen)(?: (?:keine?n?|noch|kaum noch|neue[nrs]?))* (?P<items2>[\wäöüß -]+?)(?: mehr)?)"
                        rf"(?:,| und)? (?P<rest>(?:setze?|schreibe?|packe?|notiere?|tue?)(?: (?:bitte|mal|noch|gleich))*) (?:sie|es|das|ihn|die|den|welche[ns]?|neue[ns]?)(?: (?:bitte|mal|noch|gleich))* auf (?P<where>(?:{_ARTICLE} )?{_LIST})$")
_LIST_SHOW = re.compile(
    rf"^(?:was (?:steht|ist|haben wir|fehlt|fehlt uns|brauchen wir)(?: alles| noch| gerade| denn)* (?:auf|von) |(?:lies|lese|zeig|zeige|sag|nenn)(?: mir| uns)*(?: mal)? |wie (?:lang|voll) ist )?"
    rf"(?:{_ARTICLE} )?{_LIST}(?: drauf| stehen| vor| auf| an| vorlesen)?$")
_SHOPPING_SHOW = re.compile(r"^was (?:müssen|sollen|muss|soll|brauchen|brauche) (?:wir|ich)(?: noch| alles| denn| heute)*(?: (?:einkaufen|kaufen|besorgen|vom (?:einkaufen|supermarkt|laden)))$|^was fehlt(?: uns| noch| alles)* (?:vom einkauf|zum einkaufen|beim einkauf)$")
_LIST_HAS = re.compile(rf"^(?:steht|stehen|ist|sind|haben wir|brauchen wir)(?: noch| schon)* (?P<items>.+?)(?: noch| schon)* auf (?:{_ARTICLE} )?{_LIST}$")
_LIST_REMOVE = re.compile(
    rf"^(?:streiche?|nimm|lösche?|entferne?|hake?)(?: mal)? (?P<items>.+?)(?: (?:wieder|bitte|doch))* (?:von|aus|auf(?= (?:der|dem|meiner|unserer) )) (?:{_ARTICLE} )?{_LIST}(?: (?:runter|herunter|raus|weg|ab))?$")
_LIST_CLEAR = re.compile(rf"^(?:lösche?|leere?|streiche?)(?: bitte| mal)? (?:{_ARTICLE} |die ganze |die komplette )?{_LIST}(?: (?:leeren|komplett|ganz))?$|^(?:{_ARTICLE} )?(?P<list2>\w*liste) (?:leeren|löschen)$")

REPEAT = re.compile(
    r"^(?:(?:was|wie) (?:hast du|hattest du|haben sie)(?: gerade| eben| da)? gesagt|wie|was|was war das|hä|(?:sag|wiederhole?|wiederhol) (?:das |es )?(?:bitte )?(?:noch ?mal|noch einmal|nochmals)"
    r"|(?:noch ?mal|noch einmal) bitte|wiederhole?(?: das| dich)?|(?:ich habe? )?(?:das |dich )(?:akustisch )?nicht verstanden|kannst du das (?:bitte )?(?:wiederholen|noch ?mal sagen))$")
UNDO = re.compile(
    r"^(?:(?:mach|mache|macht|nimm|war|kannst du)(?: bitte)? (?:das|es|das letzte|alles|die letzte änderung|den letzten befehl)(?: bitte| mal| wieder)* (?:rückgängig|zurück|ungeschehen)(?: machen)?|rückgängig(?: machen)?|vergiss (?:das|es) wieder"
    r"|(?:das )?(?:war|ist) (?:doch )?(?:falsch|nicht (?:richtig|gemeint)) (?:mach|nimm) (?:das|es) (?:wieder )?(?:rückgängig|zurück)|(?:stelle?|mache?) (?:das |alles |es |die |den )?(?:licht |rollos |rollo |heizung |lichter )?(?:wieder )?(?:so )?(?:her )?wie (?:vorher|es war|zuvor))$")

_NOTE = re.compile(r"^(?:merke?|notiere?) dir (?:mal |doch )?(?:dass |folgendes )?(?P<note>.{4,})$")
_NOTES_SHOW = re.compile(r"^(?:was (?:hast du dir|hast du|weißt du)(?: alles| so| noch)* (?:gemerkt|über (?:mich|uns)|notiert)|(?:welche notizen|was für notizen)(?: \w+){1,3}|(?:lies|zeig)(?: mir)? (?:deine|die) notizen(?: vor)?)$")
_NOTE_FORGET = re.compile(r"^(?:vergiss|vergesse|lösche?|streiche?)(?: bitte)? (?:wieder )?(?:dass |die notiz |das mit |die notizen? (?:über|zu|zum|zur|mit) |was ich über )(?P<note>.{3,})$")

_REPORT = re.compile(
    r"^(?:(?:gib|gebe|sag)(?: mir| uns)?(?: mal)? )?(?:einen |den |der )?(?:kurzen )?(?:statusbericht|hausbericht|lagebericht|hausstatus|status(?:bericht)? (?:vom|des|im) haus(?:es)?|lage im haus)$"
    r"|^(?:wie (?:ist|sieht)(?: es)?(?: gerade)?(?: der| die)? ?(?:stand|lage|status)?(?: der dinge)? (?:im|zu) haus(?:e)?(?: aus)?|was ist (?:gerade )?(?:im haus|zu hause)(?: so)? los|ist (?:im haus|zu hause) alles (?:in ordnung|okay|ok|gut)|ist alles in ordnung(?: im haus| zu hause)?)$")
_ALL = re.compile(
    r"^(?:ist|sind)(?: (?:im haus|zu hause|überall|denn|schon|auch))* (?:alles|alle fenster und türen|alle türen und fenster|alle türen|das haus)(?: (?:im haus|zu hause|schon|jetzt|auch))*"
    r" (?P<what>zu|geschlossen|dicht|aus|ausgeschaltet|zu und aus|aus und zu|dunkel|abgeschlossen)$")

_VERBS = {
    "open": r"geöffnet|aufgemacht|aufgegangen|aufgefahren|offen|auf",
    "closed": r"geschlossen|zugemacht|zugegangen|zugefahren|zu",
    "on": r"eingeschaltet|angeschaltet|angegangen|angemacht|gelaufen|angesprungen|an",
    "off": r"ausgeschaltet|ausgegangen|ausgemacht|fertig|aus",
}
_VERB = "|".join(f"(?P<{what}>{words})" for what, words in _VERBS.items())
_WHEN_LAST = re.compile(rf"^wann (?:wurden?|war|waren|ist|sind|ging|gingen|hat|habe ich|haben wir)(?P<sub>(?: [\wäöüß-]+?)+?) (?:{_VERB})(?: worden| gewesen)?$")
_WHO_LAST = re.compile(r"^wann war (?:das letzte mal |zuletzt )?(?:jemand|wer) (?:das letzte mal |zuletzt )?(?P<sub>(?:im|in der|in dem|auf der|auf dem) .+?)(?: zuletzt)?$")
_SINCE = re.compile(rf"^(?:seit wann|wie lange|wie lang) (?:ist|sind|steht|stehen|brennt|brennen|läuft|laufen)(?P<sub>(?: [\wäöüß-]+?)+?)(?: (?:{_VERB}))?$")
_HOW_OFTEN = re.compile(rf"^wie oft (?:wurde|war|ist|ging)(?P<sub>(?: [\wäöüß-]+?)+?) (?:{_VERB})(?: worden)?$")
_WAS_WARM = re.compile(r"^wie (?P<kind>warm|kalt|heiß) (?:(?:war|wurde) es (?P<sub>.+?)(?: geworden| gewesen)?|ist es (?P<sub2>.+?) (?:geworden|gewesen))$")
_FILLER = re.compile(r"\b(?:zuletzt|das letzte mal|letztes mal|schon|eigentlich|denn|jetzt|gerade|noch|heute|gestern|wieder|heute nacht|letzte nacht|in der nacht)\b")


def past_text(ts: float, now: datetime) -> str:
    """ "vor fünf Minuten", "heute um 14 Uhr", "gestern um 8 Uhr 15", "am Montag um 9 Uhr"."""
    moment = datetime.fromtimestamp(ts, now.tzinfo)
    seconds = (now - moment).total_seconds()
    if seconds < 90:
        return "gerade eben"
    if seconds < 3600:
        minutes = round(seconds / 60)
        return f"vor {minutes} Minuten"
    clock = f"um {when.human_clock(moment)}"
    days = (now.date() - moment.date()).days
    if days <= 2:
        return f"{('heute', 'gestern', 'vorgestern')[max(0, days)]} {clock}"
    if days < 7:
        return f"am {DAYS[moment.weekday()]} {clock}"
    return f"am {moment.day}. {MONTHS[moment.month - 1]} {clock}"


def _as_said(sentence: str, words: str) -> str:
    """The words with the capitals and the decimal comma of the sentence."""
    said = quick.original_words(re.sub(r"(?<=\d),(?=\d)", ".", sentence), words)
    for number in re.findall(r"\d+,\d+", sentence):
        said = said.replace(number.replace(",", "."), number)  # Only what had a comma: "am 3.5." is a date.
    return said


def _items(text: str) -> list[str]:
    parts = [re.sub(r"^(?:noch|auch|bitte|und|etwas|ein paar)\s+(?=\S)", "", p.strip()) for p in SPLIT.split(text) if p and p.strip()]
    return [p for p in parts if p]


class Household:
    def __init__(self, house: "House"):
        self.house = house
        self.daily = Daily(house)

    async def handle(self, turn: Turn) -> str | None:
        said = turn.text
        if re.search(r"liste\b|zettel\b", said, re.I):
            said = re.sub(r",(?:\s*und\b)?(?!\d)", " und ", said)  # The commas separate the entries.
        text = re.sub(r"^(?:(?:kannst|könntest|würdest|magst) du |ich möchte |wir brauchen )(?:(?:bitte|mal|mir|uns|noch) )*", "", words_of(said))
        if turn.lang != "de" or len(text) < 5:
            return None
        if re.match(r"(?:wer|was für|warum|wieso|weshalb|woher|wozu)\b", text):
            return None
        if UNDO.match(text):
            return await self.undo(turn)
        for part in (self._lists, self._notes, self._today, self._report, self._past):
            if (reply := part(text, turn)) is not None:
                return reply
        return None

    # ---------------------------------------------------------------- lists
    def _lists(self, text: str, turn: Turn) -> str | None:
        if _SHOPPING_SHOW.match(text):
            return self.read_list(SHOPPING)
        if "liste" not in text and "zettel" not in text:
            return None
        if gone := _LIST_GONE.match(text):
            text = f"setz {gone['items'] or gone['items2']} auf {gone['where']}"
        lists = self.house.lists
        said = lambda items: [_as_said(turn.text, i) for i in items]  # noqa: E731
        ours = lambda name: name in lists.names()  # noqa: E731  "Schindlers Liste" is not a list of this household.
        if match := _LIST_CLEAR.match(text):
            name = list_name(match["list"] or match["list2"])
            if not ours(name):
                return None
            count = len(lists.items(name))
            if not count:
                return f"Die {name} ist schon leer."
            question = f"Soll ich die {name} wirklich leeren? Es {'steht' if count == 1 else 'stehen'} {count} {'Eintrag' if count == 1 else 'Einträge'} darauf."
            turn.pending = Pending("clear_list", question, state={"list": name}, person_id=turn.person_id)
            return question
        if (match := _LIST_SHOW.match(text)) and ours(list_name(match["list"])):
            return self.read_list(list_name(match["list"]))
        if (match := _LIST_HAS.match(text)) and ours(list_name(match["list"])):
            name = list_name(match["list"])
            wanted = said(_items(match["items"]))
            missing = [w for w in wanted if lists.find(name, w) is None]
            if not missing:
                return f"Ja, auf der {name}: {overview.joined(wanted, 9)}."
            return f"Nein, {overview.joined(missing, 9)} {'steht' if len(missing) == 1 else 'stehen'} nicht auf der {name}."
        if (match := _LIST_REMOVE.match(text)) and ours(list_name(match["list"])):
            name = list_name(match["list"])
            gone, missing = [], []
            for wanted in said(_items(match["items"])):
                row = lists.find(name, re.sub(r"^(?:das|die|den|der) ", "", wanted, flags=re.I))
                if row is None:
                    missing.append(wanted)
                else:
                    lists.remove(row["id"])
                    undo.also(turn, lambda text=row["text"]: lists.add(name, [text]))
                    gone.append(row["text"])
            self._changed(turn, f"{name}: {', '.join(gone)} gestrichen" if gone else "")
            if not gone:
                return f"Auf der {name} finde ich nichts mit {overview.joined([re.sub(r'^(?:das|die|den|der) ', '', w, flags=re.I) for w in missing], 9)}."
            return f"Von der {name} gestrichen: {overview.joined(gone, 9)}."
        for pattern in _LIST_ADD:
            if match := pattern.match(text):
                if re.search(r"\b(?:nicht|kein\w*|wenn|warum|wieso|welche\w*|ich|du|er|wir|mich|dich|uns|ihn|stehe|steht|stehen|ist|sind|war|hat|habe|hast|haben|wer|schreibt|setzt|packt|legt)\b", match["items"]):
                    return None
                if re.search(r"(?:^|\bund )(?:setz|schreib|pack|notier|mach|schalt|stell|fahr|spiel|dreh|dimm|öffne|schließ|erinner|streich|lösch)\w*\b", match["items"]):
                    return None  # Two orders in one sentence.
                if pattern is not _LIST_ADD[0] and list_name(match["list"]) not in lists.names():
                    return None  # "Der Film auf der Bestenliste" is not an entry.
                return self.add_items(turn, list_name(match["list"]), said(_items(match["items"])))
        return None

    def add_items(self, turn: Turn, name: str, items: list[str]) -> str | None:
        items = [i[:1].upper() + i[1:] for i in items]
        lists = self.house.lists
        added, known = lists.add(name, items)
        for text in added:
            undo.also(turn, lambda text=text: (row := lists.find(name, text)) is not None and lists.remove(row["id"]))
        if not added and not known:
            return None
        self._changed(turn, f"{name}: {', '.join(added)}" if added else "")
        if not added:
            return f"Das steht schon auf der {name}: {overview.joined(known, 9)}."
        return f"Auf die {name} gesetzt: {overview.joined(added, 9)}."

    def read_list(self, name: str) -> str:
        items = [row["text"] for row in self.house.lists.items(name)]
        if not items:
            return f"Die {name} ist leer."
        return f"Auf der {name} {'steht' if len(items) == 1 else 'stehen'} {overview.joined(items, 20)}."

    def _changed(self, turn: Turn, label: str) -> None:
        if label:
            turn.done.append(label)
            self.house.events.publish({"type": "lists"})

    def confirm(self, state: dict, turn: Turn) -> str:
        lists, name = self.house.lists, state["list"]
        texts = [row["text"] for row in lists.items(name)]
        lists.clear(name)
        undo.also(turn, lambda: lists.add(name, texts))
        turn.done.append(f"{name} geleert")
        self.house.events.publish({"type": "lists"})
        return f"Die {state['list']} ist leer."

    # ---------------------------------------------------------------- notes
    def _notes(self, text: str, turn: Turn) -> str | None:
        if _NOTES_SHOW.match(text):
            lines = self.note_lines(turn)
            if not lines:
                return "Ich habe mir noch nichts notiert."
            more = f" Dazu {len(lines) - 6} weitere Notizen, alle stehen auf der KI-Seite." if len(lines) > 6 else ""
            return "Ich habe mir gemerkt: " + ". ".join(line.rstrip(".") for line in lines[-6:]) + "." + more
        if match := _NOTE_FORGET.match(text):
            gone = self.forget(turn, match["note"])
            if gone is None:
                return None  # "Vergiss das mit dem Licht" need not be about a note.
            turn.done.append(f"Notiz gelöscht: {gone}")
            return f"Vergessen: {gone.rstrip('.')}."
        if match := _NOTE.match(text):
            note = ("dass " if re.match(r"^\S+ dir (?:mal |doch )?dass ", text) else "") + match["note"]
            if re.search(r"\b(?:bedeutet|heißt|soll heißen)\b|^(?:den|das|die) (?:satz|befehl)\b", note):
                return None  # A name or a sentence of their own is taught elsewhere.
            note = _as_said(turn.text, note)
            stored = self.remember(turn, note[:1].upper() + note[1:], personal=bool(re.match(r"(?:ich|mein\w*|mir|mich)\b", note, re.I)))
            if not stored:
                return "Mein Notizbuch ist voll. Bitte löschen Sie erst alte Notizen auf der KI-Seite."
            turn.done.append(f"Notiz: {note}")
            return f"Ich merke mir, {note.rstrip('.')}." if note.startswith("dass ") else "Das habe ich mir notiert."
        return None

    def note_lines(self, turn: Turn) -> list[str]:
        lines = self.house.settings.get("house.notes").splitlines()
        if turn.person_id:
            lines += self.house.people.address(turn.person_id)[2].splitlines()
        return [line.strip() for line in lines if line.strip()]

    def remember(self, turn: Turn, note: str, *, personal: bool = False) -> bool:
        """False when there is no room left. Older notes are never dropped for a new one."""
        note = re.sub(r"\s+", " ", note).strip()[:300]
        if personal and turn.person_id:
            before = self.house.people.address(turn.person_id)[2]
            stored = self.house.people.append_note(turn.person_id, note)
            if stored and self.house.people.address(turn.person_id)[2] != before:
                undo.also(turn, lambda: self._drop("person", turn.person_id, note))
            return stored
        old = self.house.settings.get("house.notes")
        if note.casefold() in (line.strip().casefold() for line in old.splitlines()):
            return True
        new = f"{old}\n{note}".strip()
        if len(new) > NOTES_LIMIT:
            return False
        self.house.settings.update({"house.notes": new})
        undo.also(turn, lambda: self._drop("house", None, note))
        return True

    def _drop(self, where: str, person_id: str | None, line: str) -> bool:
        """Take one line out of the notes. False when it is no longer there."""
        if where == "person":
            person = self.house.people.get(person_id)
            notes = self.house.people.address(person_id)[2] if person else ""
            if line not in notes.splitlines():
                return False
            self.house.people.update(person_id, person["name"], person["anrede"], _without(notes, line))
        else:
            notes = self.house.settings.get("house.notes")
            if line not in notes.splitlines():
                return False
            self.house.settings.update({"house.notes": _without(notes, line)})
        return True

    def forget(self, turn: Turn, about: str) -> str | None:
        """Removes the one note these words fit best and returns it."""
        words = {w for w in re.findall(r"[\wäöüß]{3,}", about.casefold())} - {"dass", "das", "die", "der", "den", "dem", "ich", "wir", "ist", "und", "mit"}
        if not words:
            return None
        own = self.house.people.address(turn.person_id)[2] if turn.person_id else ""
        best: list[tuple[float, str, str]] = []
        for where, notes in (("person", own), ("house", self.house.settings.get("house.notes"))):
            for line in filter(str.strip, notes.splitlines()):
                there = set(re.findall(r"[\wäöüß]{3,}", line.casefold()))
                hits = sum(any(w == t or (len(w) > 4 and (w in t or t in w)) for t in there) for w in words)
                best.append((hits / len(words), where, line))
        best.sort(key=lambda item: -item[0])
        if not best or best[0][0] < 0.6 or (len(best) > 1 and best[1][0] == best[0][0]):
            return None
        _, where, gone = best[0]
        self._drop(where, turn.person_id, gone)
        silent = replace(turn, session=None)  # Bringing it back is not a new change to take back.
        undo.also(turn, lambda: self.remember(silent, gone, personal=where == "person"))
        return gone.strip()

    # ----------------------------------------------------------------- undo
    async def undo(self, turn: Turn) -> str:
        house = self.house
        last = turn.session.undo if turn.session is not None else None
        if last is None or not last.valid or not (last.devices or last.rules or last.timers or last.others):
            return "Es gibt gerade nichts, was ich zurücknehmen könnte."
        turn.session.undo = None
        gone = sum(house.agenda.remove(r) for r in last.rules) + sum(house.timers.cancel(bereich_id=None, timer_id=t) for t in last.timers)
        others = sum(bool(back()) for back in reversed(last.others))
        if last.others:
            house.events.publish({"type": "lists"})
        orders, stuck = [], []
        for (short_id, uuid), order in reversed(last.devices.items()):
            entry = house.catalog.get(short_id)
            if entry is None or entry.uuid != uuid or not entry.allowed or order is None:
                stuck.append(entry.name if entry else short_id)
            else:
                orders.append((entry, *order))
        failed = []
        if orders:
            results = await house.brain.runner.execute_all(orders, turn)
            failed = [entry.name for (entry, *_), result in zip(orders, results) if not result.get("ok")]
        if failed and len(failed) == len(orders):
            return "Das ließ sich nicht zurücknehmen, der Miniserver hat es nicht angenommen."
        said = []
        if orders:
            said.append("Ich stelle den vorherigen Zustand wieder her.")
            if any(op == "position" and entry.type == "Jalousie" and house.catalog.has_slats(entry) for entry, op, *_ in orders):
                said.append("Nur die Lamellen lasse ich, wie sie sind.")
        if others:
            said.append("Die letzte Änderung ist zurückgenommen.")
        if gone:
            said.append("Das Vorgemerkte ist wieder gestrichen.")
        if stuck or failed:
            names = overview.joined(list(dict.fromkeys(stuck + failed)))
            said.append(f"{'Nur ' if said else ''}{names} kann ich nicht zurücksetzen, der vorherige Zustand ist nicht bekannt.")
        return " ".join(said) or "Das ist schon ausgeführt und lässt sich so nicht mehr zurücknehmen."

    # --------------------------------------------------------------- report
    def _report(self, text: str, turn: Turn) -> str | None:
        house = self.house
        qualify = lambda reply: house.miniserver.qualify_reading(reply, "de")  # noqa: E731
        if match := _ALL.match(text):
            what = match["what"]
            reply = overview.closed_reply(house, doors=what not in ("aus", "ausgeschaltet", "dunkel"),
                                          lights="aus" in what or what == "dunkel")
            return qualify(reply) if reply else "Dafür ist kein Fenster, Tor oder Licht freigegeben, das seinen Zustand meldet."
        if not _REPORT.match(text):
            return None
        reply = overview.closed_reply(house, lights=True) or ""
        parts = [reply.replace("Noch nicht ganz. ", "").replace("Ja, alles", "Alles")] if reply else []
        catalog, state = house.catalog, house.miniserver.state
        for entry in catalog.entries(only_allowed=True):
            if entry.type == "Alarm" and (told := catalog.describe_state(entry, state)):
                parts.append(f"Die Alarmanlage ist {told}.")
        if outside := self.outside():
            parts.append(outside)
        now = datetime.now(house.settings.tz)
        planned = [t for t in house.timers.list(turn.area.id) if t["kind"] != "timer"][:1]
        if planned:
            parts.append(f"Vorgemerkt ist {date_text(datetime.fromtimestamp(planned[0]['due_at'], now.tzinfo), now)}: {planned[0]['label']}.")
        return qualify(" ".join(parts)) if parts else "Es ist noch kein Gerät freigegeben, das etwas melden könnte."

    def outside(self) -> str:
        """ "Draußen sind es 4 Grad." or nothing when no sensor reports it."""
        house = self.house
        sensor = next((e for e in house.catalog.entries(only_allowed=True) if e.type == "InfoOnlyAnalog"
                       and re.search(r"außentemp|temperatur (?:außen|draußen)", e.name.lower())), None)
        value = house.miniserver.state(sensor.uuid, "value") if sensor else None
        return f"Draußen sind es {round(value)} Grad." if isinstance(value, (int, float)) else ""

    def _today(self, text: str, turn: Turn) -> str | None:
        reply = self.daily.reply(text, turn)
        return self.house.miniserver.qualify_reading(reply, "de") if reply else None

    # -------------------------------------------------------------- history
    def _past(self, text: str, turn: Turn) -> str | None:
        house = self.house
        now = datetime.now(house.settings.tz)
        if match := _WAS_WARM.match(text):
            return self._was_warm(match, turn, now)
        what = None
        if match := _WHO_LAST.match(text):
            entry, what = house.orders._watchable(match["sub"], "on", turn.area, {"PresenceDetector"}), "on"
            return None if entry is None else self._last(entry, what, now, "Zuletzt war dort {when} jemand.", "Dort ist gerade jemand.")
        for pattern in (_WHEN_LAST, _SINCE, _HOW_OFTEN):
            if match := pattern.match(text):
                break
        else:
            return None
        what = next((w for w in _VERBS if match.groupdict().get(w)), "on")
        subject = re.sub(r"\s+", " ", _FILLER.sub(" ", match["sub"])).strip()
        if not subject or re.search(r"\b(?:ich|du|wir|man)\b", subject):
            return None
        entry = house.orders._watchable(subject, what, turn.area)
        if entry is None and what in ("open", "closed") and re.search(r"\b(?:fenster|tür|tor)\b", subject) is None:
            return None
        if entry is None:
            return None  # Not a device of this house: "Wann wurde die Mauer geöffnet?" is a question for Gemini.
        name = saying.thing(entry, "nom")
        name = name[:1].upper() + name[1:]
        if entry.room and entry.room.casefold() not in name.casefold():
            name += f" {saying.room_phrase(entry.room)}"
        done = {"open": "geöffnet", "closed": "geschlossen", "on": "eingeschaltet", "off": "ausgeschaltet"}[what]
        if (match.re is not _SINCE or holds(house, entry, what) is True) and not house.history.follows(entry, what):
            return f"Das zeichne ich nicht auf: {name}."
        if match.re is _HOW_OFTEN:
            return self._how_often(entry, what, text, name, done, now)
        if match.re is _SINCE:
            if holds(house, entry, what) is not True:
                current = house.catalog.describe_state(entry, house.miniserver.state)
                return house.miniserver.qualify_reading(f"{name} ist gerade {current or 'ohne Rückmeldung'}.", "de")
            change = house.history.last(entry.uuid, what)
            if change is None:
                return self._no_record(name)
            state = {"open": "offen", "closed": "geschlossen", "on": "an", "off": "aus"}[what]
            if change.late:
                return f"{name} ist mindestens seit {past_text(change.ts, now)} {state}, den genauen Zeitpunkt habe ich nicht mitbekommen."
            took = now.timestamp() - change.ts
            since = when.in_duration(max(60, int(took / 60) * 60)).removeprefix("in ")
            return f"{name} ist seit {since} {state}." if took < 5400 else f"{name} ist {state}, und zwar seit {past_text(change.ts, now)}."
        if day := re.search(r"\b(?:heute|gestern)\b(?! nacht)", match["sub"]):
            start = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=day[0] == "gestern")
            until = start + timedelta(days=1)
            seen = [c for c in house.history.changes(entry.uuid, start.timestamp()) if c.value == what and not c.late and c.ts < until.timestamp()]
            if not seen:
                return f"Dass {name[:1].lower() + name[1:]} {day[0]} {done} wurde, habe ich nicht aufgezeichnet."
            return f"{name} wurde {past_text(seen[-1].ts, now)} {done}."
        return self._last(entry, what, now, f"{name} wurde zuletzt {{when}} {done}.", None)

    def _last(self, entry, what: str, now: datetime, sentence: str, current: str | None) -> str:
        if current and holds(self.house, entry, what):
            return current
        # For a presence that has ended, the end is what matters.
        change = self.house.history.last(entry.uuid, "off" if current else what)
        if change is None:
            return self._no_record("Dieses Gerät" if current else sentence.split(" wurde zuletzt")[0])
        told = ("irgendwann vor " + past_text(change.ts, now).removeprefix("vor ")) if change.late else past_text(change.ts, now)
        return sentence.format(when=told)

    @staticmethod
    def _no_record(name: str) -> str:
        return f"Dazu habe ich noch keine Aufzeichnung. {name} hat sich nicht geändert, seit ich mitschreibe, und ich behalte vierzehn Tage."

    def _how_often(self, entry, what: str, text: str, name: str, done: str, now: datetime) -> str:
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        end, day = now, "heute"
        if "gestern" in text:
            start, end, day = start - timedelta(days=1), start, "gestern"
        if not self.house.history.changes(entry.uuid):
            return self._no_record(name)
        count = sum(1 for c in self.house.history.changes(entry.uuid, start.timestamp())
                    if c.value == what and not c.late and c.ts <= end.timestamp())
        times = "kein einziges Mal" if not count else "einmal" if count == 1 else f"{count} Mal"
        return f"{name} wurde {day} {times} {done}."

    def _was_warm(self, match: re.Match, turn: Turn, now: datetime) -> str | None:
        said = match["sub"] or match["sub2"]
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        if re.search(r"\b(?:heute|letzte|in der|vergangene) nacht\b", said):
            start, end, span = midnight - timedelta(hours=2), midnight + timedelta(hours=7), "In der Nacht"
        elif "gestern" in said:
            start, end, span = midnight - timedelta(days=1), midnight, "Gestern"
        elif "heute" in said:
            start, end, span = midnight, now, "Heute"
        else:
            return None
        place = re.sub(r"\s+", " ", re.sub(r"\b(?:heute|gestern|letzte|vergangene|in der nacht|nacht)\b", " ", said)).strip()
        outside = not place or re.search(r"draußen|außen", place)
        entry = self.house.orders._watchable("die außentemperatur" if outside else f"{place} temperatur", "above", turn.area)
        if entry is None:
            return None
        found = self.house.history.readings(entry.uuid, start.timestamp(), min(end, now).timestamp())
        if found is None:
            return "Für diese Zeit habe ich keine Messwerte aufgezeichnet."
        low, high = (f"{round(v, 1):g}".replace(".", ",") for v in found)
        where = "draußen" if outside else saying.room_phrase(entry.room) or place
        if low == high:
            return f"{span} waren es {where} durchgehend {low} Grad."
        return f"{span} waren es {where} zwischen {low} und {high} Grad."


def _without(notes: str, gone: str) -> str:
    lines = notes.splitlines()
    lines.remove(gone)
    return "\n".join(lines).strip()
