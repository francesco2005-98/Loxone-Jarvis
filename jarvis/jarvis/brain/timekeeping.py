"""Looking after timers, alarm clocks and reminders: named ones, several at once, moving, listing, snoozing.

"Nudel-Timer 8 Minuten", "wie lange noch bei den Nudeln", "stopp den Nudel-Timer", "verschieb den Wecker auf acht",
"welche Erinnerungen habe ich", "lösch die Erinnerung an die Mülltonne", and "noch fünf Minuten" right after it rang.
Setting a plain timer, alarm clock or reminder stays with quick.py and orders.py.
"""

from __future__ import annotations

import math
import re
import time
from dataclasses import replace
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from .. import overview, undo
from ..agenda import RuleError, date_text
from . import normalize, quick, when
from .orders import _CLOCK, _GET_UP, _clock, words_of
from .tools import Pending, Turn

if TYPE_CHECKING:
    from ..house import House

# "Noch fünf Minuten" belongs to the timer that has just rung.
SNOOZE_VALID_S = 600.0
SNOOZE_S = 300

_SPAN = r"(?:[\wäöüß.]+ ){1,4}?(?:sekunden?|minuten?|stunden?|viertelstunde|dreiviertelstunde)"
_SET_VERB = r"(?:(?:stelle?|setze?|mache?|starte?|leg|lege)(?: (?:mir|uns|mal))* )?"
_ART = r"(?:(?:einen|den|nen|ein|noch einen|einen zweiten|zweiten|meinen) )?"
# The name comes first ("Nudel-Timer 8 Minuten") or with "für" before the time ("Timer für die Pizza auf 12 Minuten").
_NAMED = re.compile(rf"{_SET_VERB}{_ART}(?!(?:einen|den|ein|nen|noch) ?)(?P<name>[a-zäöüß]{{3,20}})[- ]?timer (?:(?:auf|für|über|von|mit) )?(?P<span>{_SPAN})(?: (?:stellen|starten|an))?|"
                    rf"{_SET_VERB}{_ART}timer (?:für|namens) (?:(?:die|den|das|der) )?(?P<name2>[a-zäöüß]{{3,20}}) (?:(?:auf|für|über|von) )?(?P<span2>{_SPAN})(?: (?:stellen|starten))?|"
                    rf"{_SET_VERB}für (?:(?:die|den|das|der) )?(?P<name4>[a-zäöüß]{{2,20}}) {_ART}timer (?:auf|für|über|von) (?P<span4>{_SPAN})|"
                    rf"{_SET_VERB}{_ART}timer (?P<name3>[a-zäöüß]{{3,20}}) (?:auf )?(?P<span3>{_SPAN})")
_ANOTHER = re.compile(rf"{_SET_VERB}(?:noch einen|(?:einen |den )?(?:neuen|weiteren|zweiten|kurzen)) timer (?:auf|für|über|von) (?P<span>{_SPAN})(?: (?:stellen|starten))?")
_NO_NAME = {"neuen", "neuer", "weiteren", "weiterer", "zweiten", "zweiter", "kurzen", "kurzzeit", "count", "einen", "den", "ein", "auf", "für", "über", "von", "mit",
            "der", "die", "das", "stelle", "stell", "halbe", "eine", "unseren", "unserer", "unser", "mein", "meiner", "dieser", "diesen", "sämtliche", "alle"}
_SEVERAL = {"nudel": "Nudeln", "kartoffel": "Kartoffeln", "ei": "Eier"}
_NAME = r"(?:(?:die|den|das|der|dem) )?(?P<name>[a-zäöüß]{3,20}?)"
_LEFT = re.compile(rf"wie (?:lange|lang|viel zeit) (?:(?:noch|ist|sind|hat|haben|dauert|dauern|brauchen|braucht|müssen|muss|läuft|geht|es|das|denn|wir) )*(?:bei |für |beim |bis (?:zu )?)?{_NAME}"
                   rf"(?:[- ]?timer)?(?: (?:noch|fertig|kochen|im ofen|sind|ist))*|wann (?:sind|ist) {_NAME.replace('<name>', '<name2>')} fertig|was macht (?:der )?(?P<name3>[a-zäöüß]{{3,20}})[- ]?timer")
_STOP = re.compile(rf"(?:stopp?e?|lösche?|beende?|streiche?|brich|vergiss|abbrechen) (?:den |die )?(?:(?P<name>[a-zäöüß]{{3,20}})[- ]?timer|timer (?:für|mit) (?:(?:die|den|das|der) )?(?P<name2>[a-zäöüß]{{3,20}}))(?: ab| aus)?|"
                   r"(?:den )?(?P<name3>[a-zäöüß]{3,20})[- ]?timer (?:aus|stoppen|stopp|abbrechen|löschen|beenden)")
_EXTEND = re.compile(rf"(?:verlängere?|gib) (?:den |dem )?(?P<name>[a-zäöüß]{{3,20}})[- ]?timer (?:(?:um|noch) )*(?P<span>{_SPAN})(?: mehr)?|"
                     rf"(?:den |dem )?(?P<name2>[a-zäöüß]{{3,20}})[- ]?timer (?:(?:um|noch) )*(?P<span2>{_SPAN}) (?:länger|verlängern|mehr)")
_STOP_ANY = re.compile(r"(?:stopp?e?|vergiss|lösche?|beende?|streiche?|brich|cancel)(?: (?:den|meinen|die|(?P<all>alle)))* (?P<what>timer|wecker)(?: ab| aus)?|(?:mache?|schalte?|stelle?)(?: (?:den|meinen))? (?P<what3>timer|wecker) (?:aus|ab)|(?:(?:den|(?P<all2>alle)) )?(?P<what2>timer|wecker) (?:aus|stopp|stoppen|abbrechen|löschen|beenden|abstellen)")
_EXTEND_ANY = re.compile(rf"(?:mach|stell|verlängere?)e? (?:den |meinen )?timer (?:(?:um|noch) )*(?P<span>{_SPAN})(?: (?:länger|mehr))?|gib (?:dem )?timer noch (?P<span2>{_SPAN})")
_SHORTEN = re.compile(rf"(?:verkürze?|kürze?) (?:den |meinen )?(?:(?P<name>[a-zäöüß]{{3,20}})[- ]?)?timer(?: um (?P<span>{_SPAN}))?|"
                      rf"(?:mach|stell)e? (?:den |meinen )?timer (?:um )?(?P<span2>{_SPAN}) (?:kürzer|weniger)")
_ENDS = re.compile(r"wann (?:endet|klingelt|läuft|ist) (?:der |mein )?(?:(?P<name>[a-zäöüß]{3,20})[- ]?)?timer(?: (?:ab|aus|fertig|zu ende|um|durch))?")
_PAUSE = re.compile(r"(?:pausiere?|halte?) (?:den |meinen )?timer(?: an)?|(?:den )?timer (?:pausieren|anhalten|pause)")
_RESUME = re.compile(r"(?:den )?timer (?:fortsetzen|weiterlaufen lassen|weiter)|(?:setze?|lass) (?:den )?timer (?:fort|weiterlaufen|weiter)")
_LEFT_ANY = re.compile(r"(?:und )?wie (?:lange|viel zeit)(?: (?:ist|bleibt|dauert es))? noch(?: übrig)?")
_RUNNING = re.compile(r"(?:welche|was für|wie viele) (?:timer|countdowns?) (?:laufen|sind|gibt es|habe ich|haben wir)(?: \w+){0,3}|(?:läuft|laufen)(?: \w+){0,2} timer(?: noch| gerade)?|"
                      r"(?:habe? ich|haben wir|hast du|gibt es|ist|sind)(?: (?:noch|gerade|denn|da|irgendein|irgendeinen|irgendwelche|ein|einen|der|aktuell|momentan))* timer(?: (?:noch|gerade|aktuell))*(?: (?:laufen|am laufen|gestellt|aktiv|an|offen|laufend))?|was läuft (?:für ein|an) timer")
_REMINDERS = re.compile(r"(?:welche|was für|wie viele) erinnerungen (?:habe ich|haben wir|gibt es|sind|stehen|hast du|laufen)(?: (?!an \w|von\b)\w+){0,4}|"
                        r"(?:zeig|lies|nenn|sag)e?(?: mir)? (?:meine|die|alle) erinnerungen(?: vor| an)?|(?:woran|an was) (?:wirst|willst|sollst|musst) du (?:mich|uns)(?: \w+){0,2} erinnern|"
                        r"(?:habe ich|gibt es|stehen)(?: \w+){0,2} erinnerungen(?: \w+){0,2}|meine erinnerungen")
_FORGET = re.compile(r"(?:lösche?|streiche?|vergiss|entferne?|storniere?|nimm) (?P<all>alle |meine |die ganzen )?(?:(?:die|meine) )?erinnerung(?P<many>en)?(?: (?:an|für|mit|wegen|zu|zum|zur|ans) (?P<what>.+?))?(?: (?:raus|weg))?")
_THING = r"(?:(?:den|die|meinen|meine|das) )?(?:(?P<wake>wecker|weckzeit|weckruf)|erinnerung(?: (?:an|für|mit|wegen|ans|zum|zur) (?P<what>(?:(?:die|den|das|der|dem|meine|meinen) )?.+?))?|(?P<timer>[a-zäöüß]{3,20})[- ]?timer)"
_MOVE = re.compile(rf"(?:verschieb\w*|verleg\w*|änder\w*|stell\w*|setz\w*|rück\w*|schieb\w*) {_THING} (?P<to>(?:auf|um|nach|ab) .+|{_SPAN} (?:später|früher|nach hinten|nach vorne?|vor|zurück))(?: (?:um|vor|verschieben|stellen|verlegen))?")
_BY = re.compile(rf"(?:um )?(?P<span>{_SPAN}) (?P<way>später|früher|nach hinten|nach vorne?|vor|zurück|verschieben)")
_SNOOZE = re.compile(rf"(?:snooze|schlummern|schlummertaste|(?:nur )?noch (?:mal )?(?P<span>{_SPAN})(?: schlafen| liegen bleiben| länger)?|(?:weck|erinnere?) (?:mich|uns) (?:(?:in )?(?P<span2>{_SPAN}) (?:nochmal|noch mal|noch einmal|wieder)|"
                     rf"(?:nochmal|noch mal|noch einmal|wieder|später|gleich)(?: nochmal)?(?: in (?P<span3>{_SPAN}))?)|(?:nochmal|noch mal) in (?P<span4>{_SPAN})|später nochmal|gleich nochmal)")


def _stem(word: str) -> str:
    """ "Nudeln", "Nudel" and "nudel" name the same timer."""
    word = normalize.fold(word.casefold())
    return re.sub(r"(?:en|n|e|s|er)$", "", word) if len(word) > 4 else word


# "Sag mir in zwanzig Minuten Bescheid, dass die Wäsche fertig ist" is a reminder in other words.
_TELL_ME = re.compile(rf"(?:sage?|gib|gebe|melde?)(?: (?:mir|uns|dich))+ (?P<when>in {_SPAN}|um (?!die\b)[\w:.]+(?: uhr(?: \w+)?)?)(?: bescheid)?(?: (?P<why>dass .+))?")


class Timekeeping:
    def __init__(self, house: "House"):
        self.house = house

    async def handle(self, turn: Turn) -> str | None:
        if turn.lang != "de" or len(turn.text) > 160:
            return None
        text = re.sub(r"\b(?:bitte|mal|doch|jetzt)\b ?", "", words_of(turn.text)).strip()
        text = re.sub(r"^(?:(?:kannst|könntest|würdest) du |ich möchte |ich will )", "", text)
        text = re.sub(r"^((?:lösche?|stoppe?|streiche?|vergiss) .*(?:timer|wecker|erinnerung\w*)) wieder$", r"\1", text)
        if told := _TELL_ME.fullmatch(text):
            asked = f"erinnere mich {told['when']} daran, {quick.original_words(turn.text, told['why'])}" if told["why"] else f"stell einen timer {told['when'].replace('in ', 'auf ', 1)}"
            command = quick.parse(asked)
            if command is not None and command.kind in ("timer", "reminder"):
                return self.house.coordinator._quick_timer(replace(turn, text=asked), command, self.house.coordinator._anrede(turn))
        for part in (self._snooze, self._reset, self._set, self._move, self._extend, self._extend_any, self._shorten, self._ends, self._hold, self._stop, self._stop_any, self._left, self._left_any, self._timers, self._reminders, self._forget):
            if (reply := part(text, turn)) is not None:
                return reply
        return None

    # -------------------------------------------------------------- helpers
    def _rows(self, turn: Turn, *kinds: str) -> list[dict]:
        return [t for t in self.house.timers.list(turn.area.id) if t["kind"] in kinds]

    def _called(self, rows: list[dict], name: str | None) -> list[dict]:
        wanted = _stem(name or "")
        return [t for t in rows if wanted and any(_stem(w).startswith(wanted) or (len(_stem(w)) > 3 and wanted.startswith(_stem(w)))
                                                  for w in re.findall(r"[\wäöüß]+", f"{t['label']} {t['text']}"))]

    def _wear(self, turn: Turn, word: str) -> str:
        """The name as it was said, with its capital."""
        match = re.search(rf"\b{re.escape(word)}\w*", turn.text, re.I)
        said = match[0] if match else word
        said = re.sub(r"[- ]?timer$", "", said, flags=re.I)
        said = _SEVERAL.get(said.casefold(), said)
        return (said[:1].upper() + said[1:])[:40]

    def _remaining(self, timer: dict) -> str:
        seconds = max(1, int(timer["due_at"] - time.time()))
        return when.human_duration(int(math.ceil(seconds / 60) * 60) if seconds > 120 else seconds)

    def _text(self, timer: dict) -> str:
        now = datetime.now(self.house.settings.tz)
        return date_text(datetime.fromtimestamp(timer["due_at"], now.tzinfo), now)

    def _anrede(self, turn: Turn) -> str:
        name = self.house.coordinator._anrede(turn)
        return f", {name}" if name else ""

    def _add(self, turn: Turn, **values) -> dict:
        timer = self.house.timers.add(bereich_id=turn.area.id, lang="de", origin=turn.origin, **values)
        if (last := undo.record(turn)) is not None:
            last.timers.append(timer["id"])
        turn.done.append(f"{values['kind']} {values['label']}")
        return timer

    def _shift(self, turn: Turn, timer: dict, due: float) -> None:
        """The same timer at another moment. The old one comes back with "rückgängig"."""
        old = timer["due_at"]
        self.house.timers.extend(timer["id"], int(round(due - old)))
        undo.also(turn, lambda: self.house.timers.extend(timer["id"], int(round(old - due))))
        turn.done.append(f"Verschoben: {timer['label']}")

    # --------------------------------------------------------------- timers
    def _reset(self, text: str, turn: Turn) -> str | None:
        """ "Mach zwölf draus": the running timer gets the new time, no second one (see brain/followon.py)."""
        match = re.fullmatch(rf"timer neu auf (?P<span>{_SPAN})", text)
        seconds = when.parse_duration(match["span"]) if match else None
        rows = self._own(turn) if seconds else []
        if not rows:
            return None
        self._shift(turn, max(rows, key=lambda t: t["created_at"]), time.time() + seconds)
        return f"Geändert{self._anrede(turn)}. Der Timer läuft jetzt noch {when.human_duration(seconds)}."

    def _set(self, text: str, turn: Turn) -> str | None:
        if (another := _ANOTHER.fullmatch(text)) and (seconds := when.parse_duration(another["span"])):
            self._add(turn, kind="timer", due_at=time.time() + seconds, label="Timer", text="")
            return f"Der Timer läuft{self._anrede(turn)}, {when.human_duration(seconds)}."
        match = _NAMED.fullmatch(text)
        if match is None:
            return None
        name, span = match["name"] or match["name2"] or match["name3"] or match["name4"], match["span"] or match["span2"] or match["span3"] or match["span4"]
        seconds = when.parse_duration(span)
        if name in _NO_NAME or when.word_number(name) is not None or not seconds:
            return None
        label = self._wear(turn, name)
        self._add(turn, kind="timer", due_at=time.time() + seconds, label=label, text=label)
        return f"Der Timer für {label} läuft{self._anrede(turn)}, {when.human_duration(seconds)}."

    def _left(self, text: str, turn: Turn) -> str | None:
        match = _LEFT.fullmatch(text)
        if match is None:
            return None
        found = self._called(self._rows(turn, "timer", "reminder"), match["name"] or match["name2"] or match["name3"])
        if not found:
            return None  # "Wie lange noch bis Weihnachten" is no question about a timer.
        return f"{found[0]['label']}: noch {self._remaining(found[0])}."

    def _stop(self, text: str, turn: Turn) -> str | None:
        match = _STOP.fullmatch(text)
        name = match and (match["name"] or match["name2"] or match["name3"])
        if not name or name in _NO_NAME or name in {"alle", "meine", "meinen"}:
            return None
        rows = self._rows(turn, "timer", "reminder")
        found = self._called(rows, name)
        if not found:
            running = [t["label"] for t in rows if t["kind"] == "timer"]
            return f"Einen Timer für „{self._wear(turn, name)}“ gibt es nicht." + (f" Es läuft: {overview.joined(running)}." if running else "")
        self._remove(turn, found)
        return f"Der Timer für {found[0]['label']} ist gestoppt."

    def _own(self, turn: Turn) -> list[dict]:
        """The timers alone: neither the alarm clock nor a reminder may vanish with "Stopp den Timer"."""
        return [t for t in self._rows(turn, "timer") if t["label"] != "Wecker"]

    def _which(self, turn: Turn, rows: list[dict], template: str) -> str:
        names = [t["label"] if t["label"].casefold() != "timer" else f"der mit noch {self._remaining(t)}" for t in rows]
        question = f"Es laufen {len(rows)} Timer: {overview.joined(names)}. Welchen meinen Sie?"
        turn.pending = Pending("gap", question, person_id=turn.person_id, lang="de", state={"wants": "timer", "text": template})
        return question

    def _stop_any(self, text: str, turn: Turn) -> str | None:
        match = _STOP_ANY.fullmatch(text)
        if match is None:
            return None
        if (match["what"] or match["what2"] or match["what3"]) == "wecker":
            rows = [t for t in self._rows(turn, "timer") if t["label"] == "Wecker"]
            if not rows:
                return "Es ist kein Wecker gestellt."
            self._remove(turn, rows)
            return "Der Wecker ist gelöscht." if len(rows) == 1 else f"{len(rows)} Wecker sind gelöscht."
        rows = self._own(turn)
        if not rows:
            return "Es läuft gerade kein Timer."
        if len(rows) > 1 and not (match["all"] or match["all2"]):
            return self._which(turn, rows, "stopp den {}-timer")
        self._remove(turn, rows)
        return "Der Timer ist gestoppt." if len(rows) == 1 else f"{len(rows)} Timer sind gestoppt."

    def _extend_any(self, text: str, turn: Turn) -> str | None:
        match = _EXTEND_ANY.fullmatch(text)
        seconds = when.parse_duration(match["span"] or match["span2"]) if match else None
        if not seconds or text.startswith("stell") and "länger" not in text:
            return None  # "Stell den Timer auf zehn Minuten" sets one.
        rows = self._own(turn)
        if not rows:
            return "Es läuft gerade kein Timer."
        if len(rows) > 1:
            return self._which(turn, rows, f"verlänger den {{}}-timer um {match['span'] or match['span2']}")
        self._shift(turn, rows[0], rows[0]["due_at"] + seconds)
        return f"Noch {self._remaining({**rows[0], 'due_at': rows[0]['due_at'] + seconds})}."

    def _meant(self, turn: Turn, name: str | None) -> list[dict]:
        rows = self._own(turn)
        return self._called(rows, name) if name else rows

    def _shorten(self, text: str, turn: Turn) -> str | None:
        if (match := _SHORTEN.fullmatch(text)) is None:
            return None
        rows = self._meant(turn, match["name"])
        if not rows:
            return "Es läuft gerade kein Timer."
        span = match["span"] or match["span2"]
        if len(rows) > 1:
            return self._which(turn, rows, "verkürze den {}-timer" + (f" um {span}" if span else ""))
        seconds = when.parse_duration(span) if span else None
        if not seconds:
            turn.pending = Pending("gap", question := "Um wie viel soll ich den Timer kürzen?", person_id=turn.person_id, lang="de",
                                   state={"wants": "duration", "text": f"verkürze den {match['name'] + '-' if match['name'] else ''}timer um {{}}"})
            return question
        if rows[0]["due_at"] - seconds <= time.time() + 1:
            return f"So viel ist nicht mehr übrig. Der Timer läuft noch {self._remaining(rows[0])}."
        self._shift(turn, rows[0], rows[0]["due_at"] - seconds)
        return f"Verkürzt{self._anrede(turn)}. Jetzt sind es noch {self._remaining({**rows[0], 'due_at': rows[0]['due_at'] - seconds})}."

    def _ends(self, text: str, turn: Turn) -> str | None:
        if (match := _ENDS.fullmatch(text)) is None:
            return None
        rows = self._meant(turn, match["name"])
        if not rows:
            return "Es läuft gerade kein Timer."
        told = [("Der Timer endet " if t["label"].casefold() == "timer" else f"{t['label']}: ") + self._text(t).removeprefix("heute ") for t in rows]
        return f"{told[0]}, also in {self._remaining(rows[0])}.".replace("in eine ", "in einer ") if len(rows) == 1 else f"{overview.joined(told)}."

    def _hold(self, text: str, turn: Turn) -> str | None:
        """A timer cannot be paused: the time it had left would be gone after a restart. Said openly, not left to Gemini."""
        pause = _PAUSE.fullmatch(text)
        if pause is None and not _RESUME.fullmatch(text):
            return None
        rows = self._own(turn)
        if not rows:
            return "Es läuft gerade kein Timer."
        left = f"Er läuft noch {self._remaining(rows[0])}." if len(rows) == 1 else f"Es laufen {len(rows)}."
        return f"Anhalten kann ich einen Timer nicht. {left}" if pause else f"Angehalten ist keiner. {left}"

    def _left_any(self, text: str, turn: Turn) -> str | None:
        """A bare "Wie lange noch?" while something is running."""
        if not _LEFT_ANY.fullmatch(text) or not (rows := self._own(turn)):
            return None
        return f"Noch {self._remaining(rows[0])}." if len(rows) == 1 else self._timers("welche timer laufen", turn)

    def _remove(self, turn: Turn, rows: list[dict]) -> None:
        for row in rows:
            self.house.timers.cancel(bereich_id=None, timer_id=row["id"])
            keep = {k: row[k] for k in ("kind", "due_at", "label", "text", "bereich_id", "lang", "origin")}
            undo.also(turn, lambda keep=keep: keep["due_at"] > time.time() + 1 and self.house.timers.add(**keep))
        turn.done.append("Gelöscht: " + ", ".join(r["label"] for r in rows))

    def _extend(self, text: str, turn: Turn) -> str | None:
        match = _EXTEND.fullmatch(text)
        found = self._called(self._rows(turn, "timer"), match["name"] or match["name2"]) if match else []
        seconds = when.parse_duration(match["span"] or match["span2"]) if match else None
        if not found or not seconds:
            return None
        self._shift(turn, found[0], found[0]["due_at"] + seconds)
        return f"{found[0]['label']}: noch {self._remaining({**found[0], 'due_at': found[0]['due_at'] + seconds})}."

    def _timers(self, text: str, turn: Turn) -> str | None:
        if not _RUNNING.fullmatch(text):
            return None
        rows = [t for t in self._rows(turn, "timer") if t["label"] != "Wecker"]
        if not rows:
            return "Es läuft gerade kein Timer."
        lines = [f"{t['label']} noch {self._remaining(t)}" if t["label"].casefold() != "timer" else f"einer noch {self._remaining(t)}" for t in rows]
        return f"{'Es läuft ein Timer' if len(rows) == 1 else f'Es laufen {len(rows)} Timer'}: {overview.joined(lines)}."

    # ------------------------------------------------------------ reminders
    def _reminders(self, text: str, turn: Turn) -> str | None:
        if not _REMINDERS.fullmatch(text):
            return None
        lines = [f"{self._text(t)}: {t['text'] or t['label']}" for t in self._rows(turn, "reminder")]
        for rule in self.house.agenda.list(turn.area.id):
            if rule.say and not rule.actions and rule.trigger["kind"] in ("time", "date", "sun") and rule.say != _GET_UP:
                lines.append(f"{self.house.agenda.when_text(rule)}: {rule.say.rstrip('.').removeprefix('Zur Erinnerung: ')}")
        if not lines:
            return "Es ist keine Erinnerung vorgemerkt."
        lines = [line[:1].upper() + line[1:] for line in lines]
        more = f" Dazu {len(lines) - 5} weitere." if len(lines) > 5 else ""
        return f"{'Eine Erinnerung' if len(lines) == 1 else f'{len(lines)} Erinnerungen'}. {'. '.join(lines[:5])}.{more}"

    def _pick(self, turn: Turn, what: str | None) -> list[dict]:
        rows = self._rows(turn, "reminder")
        return [t for t in rows if self._called([t], re.sub(r"^(?:die|den|das|der|dem|meine|meinen) ", "", what).split()[-1])] if what else rows

    def _forget(self, text: str, turn: Turn) -> str | None:
        match = _FORGET.fullmatch(text)
        if match is None:
            return None
        rows = self._pick(turn, match["what"])
        if not rows:
            return "Eine solche Erinnerung ist nicht vorgemerkt." if match["what"] else "Es ist keine Erinnerung vorgemerkt."
        if len(rows) > 1 and not match["all"] and not match["many"]:
            names = overview.joined([t["label"] for t in rows])
            return f"Es sind mehrere Erinnerungen vorgemerkt: {names}. Welche soll ich löschen? Sagen Sie zum Beispiel „Lösch die Erinnerung an {rows[0]['label']}“."
        self._remove(turn, rows)
        return "Die Erinnerung ist gelöscht." if len(rows) == 1 else f"{len(rows)} Erinnerungen sind gelöscht."

    # ------------------------------------------------------- moving, snooze
    def _move(self, text: str, turn: Turn) -> str | None:
        match = _MOVE.fullmatch(text)
        if match is None:
            return None
        now = datetime.now(self.house.settings.tz)
        by, clock = _BY.fullmatch(match["to"]), _CLOCK.search(re.sub(r"^(?:auf|nach|ab) ", "um ", match["to"]))
        seconds = when.parse_duration(by["span"]) if by else None
        at = _clock(clock, clock["part"] or "") if clock and not by else None
        if seconds is None and at is None:
            return None
        if match["wake"]:
            rows = [t for t in self._rows(turn, "timer") if t["label"] == "Wecker"]
            if not rows:
                if re.match(r"(?:stell|setz)", text):
                    return None  # "Stell den Wecker auf halb acht" sets one.
                return self._move_rule(turn, at, seconds if by and by["way"] in {"später", "nach hinten", "zurück", "verschieben"} else -(seconds or 0))
            missing = "Es ist kein Wecker gestellt."
        elif match["timer"]:
            if match["timer"] in _NO_NAME:
                return None
            rows, missing = self._called(self._rows(turn, "timer"), match["timer"]), f"Einen Timer für „{self._wear(turn, match['timer'])}“ gibt es nicht."
        else:
            rows, missing = self._pick(turn, match["what"]), "Eine solche Erinnerung ist nicht vorgemerkt."
        if not rows:
            return missing
        if len(rows) > 1:
            return f"Welche Zeit soll ich verschieben? Vorgemerkt ist {overview.joined([self._text(t) + ' ' + t['label'] for t in rows])}."
        old = datetime.fromtimestamp(rows[0]["due_at"], now.tzinfo)
        if at is not None:
            new = old.replace(hour=at[0], minute=at[1], second=0, microsecond=0)
            if not match["wake"] and new <= now and at[0] < 12 and new + timedelta(hours=12) > now:
                new += timedelta(hours=12)  # "Auf acht" in the afternoon is this evening.
            elif new <= now:
                new += timedelta(days=1)
            elif match["wake"] and new - timedelta(days=1) > now and new - old > timedelta(hours=12):
                # Tomorrow half past six "auf 23 Uhr" is tonight, but "auf acht" stays tomorrow, also at half past seven.
                new -= timedelta(days=1)
        else:
            new = old + timedelta(seconds=seconds if by["way"] in {"später", "nach hinten", "zurück", "verschieben"} else -seconds)
        if new <= now:
            return "Dieser Zeitpunkt ist schon vorbei. Ich habe nichts geändert."
        self._shift(turn, rows[0], new.timestamp())
        what = "Der Wecker klingelt" if match["wake"] else f"Der Timer für {rows[0]['label']} klingelt" if match["timer"] else "Ich erinnere Sie"
        return f"Geändert{self._anrede(turn)}. {what} {date_text(new, now)}."

    def _move_rule(self, turn: Turn, at: tuple[int, int] | None, seconds: int) -> str:
        """A returning alarm clock ("werktags um halb sieben") keeps its days."""
        rules = [r for r in self.house.agenda.list() if r.say == _GET_UP and r.trigger["kind"] == "time"]
        if not rules:
            return "Es ist kein Wecker gestellt."
        if len(rules) > 1:
            return "Es ist mehr als ein Wecker gestellt. Löschen Sie bitte den alten, und stellen Sie ihn neu."
        rule = rules[0]
        if at is None:
            hour, minute = (int(p) for p in rule.trigger["at"].split(":"))
            minutes = (hour * 60 + minute + seconds // 60) % 1440
            at = minutes // 60, minutes % 60
        try:
            new = self.house.agenda.add(area=rule.area, trigger={**rule.trigger, "at": f"{at[0]:02d}:{at[1]:02d}"}, say=rule.say, once=rule.once, origin=rule.origin, lang=rule.lang)
        except RuleError as exc:
            return f"{exc} Ich habe nichts geändert."
        self.house.agenda.remove(rule.id)
        undo.also(turn, lambda: self.house.agenda.remove(new.id) and self.house.agenda.restore(rule))
        turn.done.append("Wecker verschoben")
        moment = self.house.agenda.when_text(new)
        return f"Geändert{self._anrede(turn)}. Der Wecker klingelt {moment[:1].lower()}{moment[1:]}."

    def _snooze(self, text: str, turn: Turn) -> str | None:
        match = _SNOOZE.fullmatch(text)
        rung = self.house.timers.last_rung
        if match is None or rung is None or time.time() - rung["rang_at"] > SNOOZE_VALID_S or rung.get("bereich_id") != turn.area.id:
            return None
        said = match["span"] or match["span2"] or match["span3"] or match["span4"]
        seconds = when.parse_duration(said) if said else SNOOZE_S
        if not seconds:
            return None
        self.house.timers.last_rung = None
        self._add(turn, kind=rung["kind"], due_at=time.time() + seconds, label=rung["label"], text=rung["text"])
        soon = when.in_duration(seconds)
        return f"Gern{self._anrede(turn)}. {soon[:1].upper()}{soon[1:]} melde ich mich noch einmal."
