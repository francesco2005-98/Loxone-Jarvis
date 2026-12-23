"""A stopwatch, the score of a game, and counting. Kept in memory, one of each per area."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .words import count, in_words, joined, number, upper

_NAME = r"(?:[a-zäöüß][a-zäöüß-]{1,20}|team \d|team [a-zäöüß]{2,12}|mich|uns)"
_START = re.compile(r"(?:starte?|start) (?:die |eine |mir (?:die |eine ))?(?:stoppuhr|zeitmessung)|(?:die )?stoppuhr(?: (?:starten|start|an|los))?|stoppe? (?:mir )?(?:mal )?die zeit|(?:nimm|nehme?|miss) (?:mal )?die zeit")
_LAP = re.compile(r"zwischenzeit|(?:neue |nächste )?runde|rundenzeit|zwischenstand der stoppuhr|(?:wie lange läuft die stoppuhr(?: schon)?|was (?:sagt|zeigt) die stoppuhr|wie steht die stoppuhr)")
_STOP = re.compile(r"(?:stoppe?|beende?|halte?|stopp) (?:die )?stoppuhr(?: an)?|(?:die )?stoppuhr (?:stoppen|stopp|anhalten|beenden|aus|ende)|zeit (?:stopp|anhalten)|(?:die )?zeitmessung beenden")
_RESET = re.compile(r"(?:setze?|stelle?) die stoppuhr (?:zurück|auf (?:0|null))|(?:lösche?) die stoppuhr|stoppuhr (?:zurücksetzen|löschen|auf 0|auf null)")

_NEW = re.compile(rf"(?:(?:neues|starte ein(?: neues)?) spiel|(?:neuer|starte einen(?: neuen)?) (?:spielstand|punktestand)|(?:zähle?|führe?) (?:die |unsere )?punkte)(?: (?:mit|für|von|zwischen))? (?P<names>{_NAME}(?: (?:und )?{_NAME}){{1,7}})")
_ADD = re.compile(rf"(?P<n>\d+|ein|einen|noch ein|noch einen)? ?(?:punkte?|tore?|zähler) (?:für|an|geht an) (?P<who>{_NAME})|(?P<who2>{_NAME}) (?:bekommt|kriegt|hat|macht|erhält) (?P<n2>\d+|ein|einen|noch einen) (?:weitere[nr]? )?(?:punkte?|tore?) ?(?:gemacht|geschossen|dazu|bekommen|mehr)?|(?:gib|gebe?) (?P<who3>{_NAME}) (?P<n3>\d+|einen) punkte?")
_TAKE = re.compile(rf"(?:ziehe?|nimm) (?P<who>{_NAME}) (?P<n>\d+|einen) punkte? (?:ab|weg)|(?P<n2>\d+|ein|einen) punkte? (?:abzug|weniger|minus) (?:für|bei) (?P<who2>{_NAME})|(?P<n3>\d+) minuspunkte für (?P<who3>{_NAME})")
_SCORE = re.compile(r"(?:wie (?:steht es|stehts|ist der (?:spielstand|punktestand|stand))|(?:der )?(?:spielstand|punktestand)|wer (?:führt|gewinnt|liegt vorn|liegt vorne|hat gewonnen)|wie viele punkte hat (?P<who>" + _NAME + r"))")
_END = re.compile(r"(?:lösche?|beende?|setze?) (?:den |das )?(?:spielstand|punktestand|spiel)(?: (?:zurück|auf 0|auf null))?|(?:spielstand|punktestand) (?:löschen|zurücksetzen)|(?:das )?spiel (?:beenden|ist (?:aus|vorbei|zu ende))")
_COUNT = re.compile(r"zähle? (?:(?:von )?(?:1 |eins )?bis (?:auf )?(?P<to>\d+)|von (?P<a>\d+) bis (?P<b>\d+)|(?:von )?(?P<down>\d+) (?:rückwärts|runter|herunter)(?: bis (?:0|null))?|rückwärts von (?P<down2>\d+)|(?:von )?(?P<down3>\d+) (?:bis )?(?:0|null) (?:rückwärts|runter|herunter))|(?:mache? )?(?:einen )?countdown(?: von| ab)? (?P<down4>\d+)")
_STOPWORDS = {"licht", "lampe", "den", "der", "die", "das", "dem", "alle", "timer", "wecker", "rollo", "musik", "heizung", "ein", "eine", "einen", "mir", "spiel", "es", "man", "wer", "was",
              "mit", "und", "bis", "zu", "bayern", "dortmund", "deutschland", "gewinner", "verlierer", "besuch"}


@dataclass
class Watch:
    began: float
    laps: list[float] = field(default_factory=list)
    rounds: bool = False


@dataclass
class Tally:
    """What one area keeps count of."""

    watch: Watch | None = None
    score: dict[str, int] = field(default_factory=dict)


def _span(seconds: float) -> str:
    seconds = max(0.0, seconds)
    if seconds < 60:
        return f"{number(round(seconds))} Sekunden" if round(seconds) != 1 else "eine Sekunde"
    whole = round(seconds)
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    parts = [count(hours, "eine Stunde", "Stunden")] * bool(hours) + [count(minutes, "eine Minute", "Minuten")] * bool(minutes)
    parts += [count(secs, "eine Sekunde", "Sekunden")] * bool(secs)
    return joined(parts)


def answer(text: str, tally: Tally, now: float, capitals: dict[str, str]) -> str | None:
    if _START.fullmatch(text):
        if tally.watch and text.startswith(("stopp", "die stoppuhr", "stoppuhr")) and re.search(r"zeit$", text):
            return _stopped(tally, now)  # "Stopp die Zeit" ends a running watch and starts none twice.
        running = tally.watch is not None
        tally.watch = Watch(now)
        return "Die Stoppuhr läuft von vorn." if running else "Die Zeit läuft."
    if _STOP.fullmatch(text):
        return _stopped(tally, now) if tally.watch else "Es läuft keine Stoppuhr." if "stoppuhr" in text else None
    if _RESET.fullmatch(text):
        tally.watch = None
        return "Die Stoppuhr ist zurückgesetzt."
    if _LAP.fullmatch(text):
        if tally.watch is None:
            return "Es läuft keine Stoppuhr." if "stoppuhr" in text else None
        whole = now - tally.watch.began
        if "stoppuhr" in text:
            return f"{upper(_span(whole))}."
        last = tally.watch.laps[-1] if tally.watch.laps else tally.watch.began
        tally.watch.laps.append(now)
        tally.watch.rounds |= "runde" in text
        if not tally.watch.rounds:
            return f"Zwischenzeit: {_span(whole)}."
        return f"Runde {len(tally.watch.laps)}: {_span(now - last)}, insgesamt {_span(whole)}."
    if match := _COUNT.fullmatch(text):
        return _counted(match)
    return _score(text, tally, capitals)


def _stopped(tally: Tally, now: float) -> str:
    watch, tally.watch = tally.watch, None
    laps = f", in {count(len(watch.laps) + 1, 'einer Runde', 'Runden')}" if watch.rounds else ""
    return f"Gestoppt bei {_span(now - watch.began).replace('eine ', 'einer ')}{laps}."


def _counted(match: re.Match) -> str | None:
    down = next((match[k] for k in ("down", "down2", "down3", "down4") if match[k]), None)
    if down:
        first, last = int(down), 0
    else:
        first, last = (int(match["a"]), int(match["b"])) if match["a"] else (1, int(match["to"]))
    if abs(first - last) > 30 or max(first, last) > 1000:
        return "Bis dreißig zähle ich gern mit. Alles darüber dauert uns beiden zu lang."
    step = 1 if last >= first else -1
    numbers = [in_words(n) for n in range(first, last + step, step)]
    return upper(", ".join(numbers)) + "."


def _amount(said: str | None) -> int:
    return int(said) if said and said.isdigit() else 1


def _find(tally: Tally, who: str) -> str | None:
    return next((name for name in tally.score if name.casefold() == who.casefold()), None)


def _score(text: str, tally: Tally, capitals: dict[str, str]) -> str | None:
    show = lambda name: "Sie" if name in ("mich", "uns") else " ".join(capitals.get(w, upper(w)) for w in name.split())  # noqa: E731
    if match := _NEW.fullmatch(text):
        names = [n for n in re.findall(r"team \S+|\S+", match["names"]) if n != "und"]
        if not 2 <= len(names) <= 8 or _STOPWORDS & set(names) or len(set(names)) != len(names):
            return None
        tally.score = {show(n): 0 for n in names}
        return f"Neues Spiel mit {joined(list(tally.score))}. Alle stehen bei null."
    match, sign = _ADD.fullmatch(text), 1
    if match is None:
        match, sign = _TAKE.fullmatch(text), -1
    if match:
        groups = match.groupdict()
        who = next(groups[k] for k in ("who", "who2", "who3") if groups.get(k))
        said = next((groups[k] for k in ("n", "n2", "n3") if groups.get(k)), None)
        if who in _STOPWORDS:
            return None
        name = _find(tally, show(who))
        if name is None and tally.score and len(tally.score) >= 2 and sign < 0:
            return f"{show(who)} spielt gerade nicht mit."
        if name is None and (sign < 0 or (not tally.score and "für" not in text and "an" not in text.split())):
            return None  # "Bayern hat 3 Punkte" is news until a game is running.
        name = name or show(who)
        tally.score[name] = tally.score.get(name, 0) + sign * _amount(said)
        verb = "stehen" if name == "Sie" else "steht"
        return f"{name} {verb} jetzt bei {count(tally.score[name], 'einem Punkt', 'Punkten') if tally.score[name] else 'null'}."
    if match := _SCORE.fullmatch(text):
        if not tally.score:
            return None
        if match["who"]:
            name = _find(tally, show(match["who"]))
            return f"{name} hat {count(tally.score[name], 'einen Punkt', 'Punkte')}." if name else None
        order = sorted(tally.score.items(), key=lambda item: -item[1])
        best = order[0][1]
        if len(order) == 1:
            return f"{order[0][0]} hat {count(best, 'einen Punkt', 'Punkte')}."
        if all(points == best for _, points in order):
            return f"Unentschieden, {'beide' if len(order) == 2 else 'alle'} haben {count(best, 'einen Punkt', 'Punkte')}."
        leaders = [name for name, points in order if points == best]
        rest = [f"{name} {number(points)}" for name, points in order if points != best]
        return f"{joined(leaders)} {'führt' if len(leaders) == 1 and leaders[0] != 'Sie' else 'führen'} mit {count(best, 'einem Punkt', 'Punkten')}. {joined(rest)}."
    if _END.fullmatch(text) and tally.score:
        order = sorted(tally.score.items(), key=lambda item: -item[1])
        tally.score = {}
        if len(order) > 1 and order[0][1] > order[1][1] and "spiel" in text.split():
            return f"Das Spiel ist beendet. Gewonnen hat {order[0][0]} mit {count(order[0][1], 'einem Punkt', 'Punkten')}."
        return "Der Spielstand ist gelöscht."
    return None


