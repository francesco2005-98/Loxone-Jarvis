"""What an order in this house can sound like, for sentences the recogniser got nearly right.

"Kirche liegt aus" is no German order, but it sounds like exactly one sentence of this house: "Küche Licht
aus". The orders Jarvis knows are written down as a small network of words (with the rooms, devices and moods
of the house); a sentence that was not understood is compared with it by sound, across word boundaries.

It only ever answers with a sentence of the network, and only when that sentence
- sounds nearly the same as what was heard,
- is clearly closer than the same sentence with another room, device, number or direction,
- and leaves no longer stretch of the spoken sentence unexplained ("morgen", "wenn es regnet").
Questions can only become questions, never an order.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING

import numpy as np

from ..brain import misheard

if TYPE_CHECKING:
    from ..areas import Area
    from ..house import House

# ------------------------------------------------------------------------------ sound
# One sign for each sound: A ei, O au, Y eu, @ the weak e, S sch, X ch, N ng, R an r that is hardly spoken.
_SPELLING = (
    ("tsch", "tS"), ("sch", "S"), ("chs", "ks"), ("ch", "X"), ("ck", "k"), ("ph", "f"), ("qu", "kv"), ("th", "t"),
    ("tz", "Z"), ("ng", "N"), ("nk", "Nk"), ("ieh", "i"), ("ie", "i"), ("äu", "Y"), ("eu", "Y"), ("ei", "A"), ("ai", "A"),
    ("ay", "A"), ("au", "O"), ("ah", "a"), ("eh", "e"), ("ih", "i"), ("oh", "o"), ("uh", "u"), ("äh", "ä"), ("öh", "ö"),
    ("üh", "ü"), ("ß", "s"), ("x", "ks"), ("z", "Z"), ("v", "f"), ("w", "v"), ("y", "ü"), ("c", "k"), ("dt", "t"),
)
_VOWELS = "aeiouäöüAOY@"
_GROUPS = ("pbf", "tdZs", "kgX", "fv", "sSZX", "mnN", "lnrR", "jiü", "XS")
_NEAR_VOWELS = ("ie", "iü", "üö", "öe", "eä", "eiä", "uo", "oa", "aA", "Oa", "Oo", "YOö", "uü", "oö", "@eöä6", "Ae", "aä")


@lru_cache(maxsize=4096)
def sounds(word: str) -> str:
    """One German word as a rough sound string."""
    text = re.sub(r"[^a-zäöüß]", "", word.lower().replace("é", "e"))
    text = re.sub(r"^s(?=[tp])", "S", text)
    text = re.sub(r"(?<=[a-zäöüß])ig$", "iX", text)
    out, i = "", 0
    while i < len(text):
        for spelled, sign in _SPELLING:
            if text.startswith(spelled, i):
                out += sign
                i += len(spelled)
                break
        else:
            out += text[i]
            i += 1
    out = re.sub(r"(.)\1+", r"\1", out)
    out = re.sub(r"(?<=[^aeiouäöüAOY])e(?=[nlrmst]?$)", "@", out) if len(out) > 3 else out
    out = re.sub(rf"(?<=[{_VOWELS}])r(?![{_VOWELS}])", "R", out)
    out = re.sub(rf"(?<=[{_VOWELS}])h(?=[{_VOWELS}])", "", out)
    return out.translate(str.maketrans("bdg", "ptk"))[-1:].join((out[:-1], "")) if out else ""


_SIGNS = "abdefghijklmnopqrstuvwxyzäöüßAOYSXNRZ@6"
_INDEX = {sign: i for i, sign in enumerate(_SIGNS)}
_WEAK = {"R": 0.25, "@": 0.35, "h": 0.4, "t": 0.6, "e": 0.65, "n": 0.7, "r": 0.6}


def _costs() -> tuple[np.ndarray, np.ndarray]:
    """(sound heard for sound meant, sound too many or missing)."""
    size = len(_SIGNS)
    swap = np.full((size, size), 1.1, dtype=np.float32)
    for a in _SIGNS:
        for b in _SIGNS:
            cost = 0.0 if a == b else 0.75 if (a in _VOWELS) and (b in _VOWELS) else 1.0 if (a in _VOWELS) == (b in _VOWELS) else 1.3
            if a != b and any(a in g and b in g for g in _GROUPS):
                cost = 0.5
            if a != b and any(a in g and b in g for g in _NEAR_VOWELS):
                cost = 0.4
            swap[_INDEX[a], _INDEX[b]] = cost
    for a, b in ("bp", "dt", "gk", "rR", "e@", "sZ", "fv", "üi", "iX", "öe"):
        swap[_INDEX[a], _INDEX[b]] = swap[_INDEX[b], _INDEX[a]] = 0.25
    loose = np.array([_WEAK.get(sign, 0.8 if sign in _VOWELS else 0.85) for sign in _SIGNS], dtype=np.float32)
    return swap, loose


_SWAP, _LOOSE = _costs()


# ------------------------------------------------------------------------------ the network
class Network:
    """Words between numbered points. A template is a line such as "[mach] @light [@in] @switch"."""

    def __init__(self, classes: dict[str, list[str]], meanings: dict[tuple[str, str], str] | None = None):
        self.classes = classes
        self.people: set[str] = set()  # names in this household, in lower case
        self.meanings = meanings or {}  # (class, said) -> what it stands for, where two words mean the same
        self.words: list[tuple[str, str, str, int, int]] = []  # said, sounds, class, from, to
        self._links: list[tuple[int, int]] = []
        self._points = 1
        self.ends: dict[int, str] = {}  # last point of a template -> its kind
        self._built = None

    def _point(self) -> int:
        self._points += 1
        return self._points - 1

    def add(self, kind: str, *templates: str) -> None:
        for template in templates:
            tokens = re.findall(r"[\[\]()|]|[^\s\[\]()|]+", template)
            end, rest = self._alternatives(tokens, 0)
            if rest:
                raise ValueError(f"template: {template}")
            self.ends[end] = kind

    def _alternatives(self, tokens: list[str], start: int) -> tuple[int, list[str]]:
        out, at = self._point(), start
        while tokens:
            token = tokens.pop(0)
            if token in "])":
                break
            if token == "|":
                self._links.append((at, out))
                at = start
            elif token in "[(":
                before = at
                at, tokens = self._alternatives(tokens, before)
                if token == "[":
                    self._links.append((before, at))
            elif token.startswith("@"):
                at = self._word(token[1:], self.classes.get(token[1:], []), at)
            else:
                at = self._word("", [token], at)
        self._links.append((at, out))
        return out, tokens

    def _word(self, name: str, choices: list[str], start: int) -> int:
        out = self._point()
        for said in choices:
            sound = "".join(sounds(w) for w in said.split())
            if sound:
                self.words.append((said, sound, name, start, out))
        return out

    def _build(self):
        starts, ends, signs, before = [], [], [], []
        count = sum(len(w[1]) for w in self.words)
        for _said, sound, _name, start, _out in self.words:
            starts.append(len(signs))
            for k, sign in enumerate(sound):
                before.append(count + start if k == 0 else len(signs) - 1)
                signs.append(_INDEX[sign])
            ends.append(len(signs) - 1)
        into: dict[int, set[int]] = {}
        for a, b in self._links:
            into.setdefault(b, set()).add(a)
        by_point: dict[int, list[int]] = {}
        for index, word in enumerate(self.words):
            by_point.setdefault(word[4], []).append(index)
        self.reach: list[list[int]] = []  # point -> words that end there
        self.first = np.zeros(self._points, dtype=bool)
        for point in range(self._points):
            seen, todo = {point}, [point]
            while todo:
                for source in into.get(todo.pop(), ()):
                    if source not in seen:
                        seen.add(source)
                        todo.append(source)
            self.first[point] = 0 in seen
            self.reach.append([w for p in seen for w in by_point.get(p, ())])
        self.starts, self.stops = np.array(starts), np.array(ends)
        self.signs, self.before = np.array(signs), np.array(before)
        filled = [p for p, words in enumerate(self.reach) if words]
        self._filled = np.array(filled)
        self._sources = np.array([ends[w] for p in filled for w in self.reach[p]])
        self._offsets = np.cumsum([0] + [len(self.reach[p]) for p in filled[:-1]])
        self._missing = _LOOSE[self.signs]
        self._built = True

    def _points_from(self, at: np.ndarray, begin: float) -> np.ndarray:
        points = np.full(self._points, np.inf, dtype=np.float32)
        points[self._filled] = np.minimum.reduceat(at[self._sources], self._offsets)
        points[self.first] = np.minimum(points[self.first], begin)
        return points

    def closest(self, heard: str, kinds: set[str], banned: np.ndarray | None = None) -> "Path | None":
        """The cheapest way through the network for the sounds that were heard."""
        if not self._built:
            self._build()
        block = np.zeros(self.signs.size, dtype=np.float32)
        if banned is not None:
            block[self.starts[banned]] = np.inf
        begin, history = 0.0, []
        at = np.full(self.signs.size, np.inf, dtype=np.float32)
        points = np.full(self._points, np.inf, dtype=np.float32)
        points[self.first] = 0.0
        for step in range(len(heard) + 1):
            if step:
                sign = _INDEX[heard[step - 1]]
                extra = float(_LOOSE[sign])
                begin += extra
                at = np.minimum(at + extra, np.concatenate([at, points])[self.before] + _SWAP[sign][self.signs]) + block
            for _ in range(4):  # Up to four sounds of a word may be missing in a row.
                points = self._points_from(at, begin)
                at = np.minimum(at, np.concatenate([at, points])[self.before] + self._missing + block)
            points = self._points_from(at, begin)
            history.append((at, points, begin))
        wanted = [p for p, kind in self.ends.items() if kind in kinds]
        final = min(wanted, key=lambda p: points[p], default=None)
        if final is None or not np.isfinite(points[final]):
            return None
        return self._trace(heard, history, final, float(points[final]))

    def _trace(self, heard: str, history, final: int, cost: float) -> "Path | None":
        step, point, words = len(heard), final, []
        unexplained = longest = 0
        for _ in range(60):
            at, points, begin = history[step]
            ends = [w for w in self.reach[point] if at[self.stops[w]] <= points[point] + 1e-4]
            if not ends:
                longest = max(longest, step)  # Sounds before the first word.
                break
            word = ends[0]
            words.append(word)
            state = int(self.stops[word])
            while True:
                at = history[step][0]
                here, previous, missing = float(at[state]), int(self.before[state]), float(self._missing[state])
                if step:
                    earlier, earlier_points, _ = history[step - 1]
                    sign = _INDEX[heard[step - 1]]
                    source = np.concatenate([earlier, earlier_points])[previous]
                    if source + _SWAP[sign][self.signs[state]] <= here + 1e-4:
                        step -= 1
                        unexplained = 0
                        if previous >= self.signs.size:
                            break
                        state = previous
                        continue
                    if earlier[state] + _LOOSE[sign] <= here + 1e-4:
                        step -= 1
                        unexplained += 1
                        longest = max(longest, unexplained)
                        continue
                source = np.concatenate([history[step][0], history[step][1]])[previous]
                if not source + missing <= here + 1e-3:
                    return None
                if previous >= self.signs.size:
                    break
                state = previous
            point = previous - self.signs.size
            if self.first[point] and history[step][1][point] >= history[step][2] - 1e-4:
                longest = max(longest, step)
                break
        words.reverse()
        return Path(tuple(words), " ".join(self.words[w][0] for w in words), cost, longest, self.ends[final])


@dataclass(frozen=True)
class Path:
    words: tuple[int, ...]
    text: str
    cost: float
    unexplained: int  # longest run of sounds the sentence has no word for
    kind: str


# ------------------------------------------------------------------------------ orders of this house
_NUMBERS = ("eins zwei drei vier fünf sechs sieben acht neun zehn elf zwölf dreizehn vierzehn fünfzehn sechzehn siebzehn achtzehn neunzehn").split()
_TENS = {20: "zwanzig", 30: "dreißig", 40: "vierzig", 50: "fünfzig", 60: "sechzig", 70: "siebzig", 80: "achtzig", 90: "neunzig", 100: "hundert"}


def spoken_number(n: int) -> str:
    if n < 20:
        return _NUMBERS[n - 1] if n else "null"
    if n in _TENS:
        return _TENS[n]
    ones = "ein" if n % 10 == 1 else _NUMBERS[n % 10 - 1]
    return f"{ones}und{_TENS[n // 10 * 10]}"


# "es", "nun": what is left of "Jarvis" when the recording starts within the wake word.
_POLITE = "[jarvis|((es|nun) (mach|mache|schalte|schalt|fahr))] [bitte] [mal] [(kannst|könntest|würdest) du [bitte] [mal]]"
# "order" switches something, "ask" only reads. The same words mean the same as in brain/quick.py and slots.py.
_TEMPLATES = {
    "order": (
        f"{_POLITE} [@verb] [bitte] [mal] [eben] @light [@in] [bitte] @switch [bitte|danke]",
        f"{_POLITE} [@verb] [bitte] [mal] @in [bitte] @light @switch [bitte]",
        f"{_POLITE} [@verb] [bitte] [mal] [die|das|den] @device [@in] [bitte] [wieder] @switch [bitte]",
        f"{_POLITE} [@verb] @in [die|das|den] @device @switch [bitte]",
        f"{_POLITE} [@verb] licht am @spot [@in] @switch",
        "[jarvis] @roomlight @switch [bitte]",
        "[jarvis] @room @light @switch [bitte]",
        "[jarvis] licht @room @switch [bitte]",
        "[jarvis] mach [mir] [mal] licht @in",
        "ich hätte gern licht @in",
        f"{_POLITE} [@verb] (alle|überall) @lights [(im ganzen haus)|@in] @switch",
        "alles aus",
        "[bitte] @in licht machen",
        "[@dimm] @light [@in] auf @percent prozent",
        "[@dimm] @light [@in] auf (@percent|halb|maximum)",
        "[@dimm] @light [@in] auf @percent prozent dimmen",
        "@room [licht] auf @percent prozent",
        "[@dimm] [die|das|den] @device [@in] auf @percent prozent",
        "[@verb] (@light|es) [@in] [@degree] @brighter",
        "[@degree] @brighter [@in]",
        "@in ist es zu @tone",
        "(mehr|weniger) licht [@in]",
        f"{_POLITE} [@move] [alle|überall] @shade [@in|(im ganzen haus)|(im haus)] [bitte] @direction [bitte]",
        f"{_POLITE} [@move] @in @shade @direction",
        "@room @shade (@direction|(auf halb)|(auf @percent prozent))",
        "[@move] @shade [@in] (ein stück) @direction",
        "[@move] @shade [@in] auf (halb|(@percent prozent))",
        "[@move] [das|die|den] @cover [@in] (@direction|(auf halb)|(auf @percent prozent))",
        "(stopp|stoppe|halt) @shade [@in]",
        "[@verb] lamellen [@in] auf @percent prozent",
        "[bitte] [@verb] [die] (heizung|temperatur) [@in|@room] [auf] (@degrees grad|automatik)",
        "[bitte] [@verb] @in [die] heizung auf (@degrees grad|automatik)",
        "@room auf @degrees grad",
        "@in auf @degrees grad [heizen]",
        "[@verb] [es] [@in] [(ein|zwei|drei) grad|etwas] (wärmer|kälter) [@in] [bitte]",
        "@room [(ein|zwei|drei) grad|etwas] (wärmer|kälter)",
        "[@verb] [das|die|alle] fenster [@in] (auf|zu)",
        "(öffne|schließ|schließe) [das|die|den] (fenster|@opening) [@in]",
        "[mach|fahr] [das|die|den] @opening [@in] (auf|zu)",
        "[schalte|mach] [die] alarmanlage (scharf|unscharf)",
        "[starte|aktiviere|mach] (stimmung|szene|lichtstimmung) @mood [@in]",
        "@mood modus",
        "mach es gemütlich",
        "[mach|schalte|dreh] [die] musik (an|aus|lauter|leiser|weiter|stopp)",
        "(lauter|leiser|pause|weiter)",
        "lautstärke [auf] @percent [prozent]",
        "(mach|nimm) das [bitte] [wieder] (rückgängig|zurück)",
    ),
    "ask": (
        "[jarvis] (ist|brennt) [das] [noch] (licht|(die @device)|(das @device)) [@in] [noch] [an|aus]",
        "[jarvis] brennt @in [noch] licht",
        "[jarvis] ist (irgendwo|@in) [noch] [das] licht an",
        "[jarvis] ist [das|die|der] @opening (offen|auf|zu|geschlossen)",
        "[jarvis] (ist|sind) [der|die|das] @shade [@in] (oben|unten|auf|zu|offen|geschlossen)",
        "[jarvis] (ist|sind) [das|die|alle] fenster [@in] (offen|auf|zu|geschlossen)",
        "[jarvis] ist noch ein fenster offen",
        "[jarvis] wie viele fenster sind offen",
        "[jarvis] welche fenster sind [noch] offen",
        "[jarvis] wie (warm|kalt|hell|dunkel) ist es (hier|draußen|(@in [gerade]))",
        "[jarvis] (wie ist die temperatur|(welche temperatur (hat es|ist))) (hier|draußen|@in)",
        "[jarvis] ist es @in warm genug",
        "[jarvis] (läuft|(ist)) die heizung [@in] [an]",
        "[jarvis] auf wie viel grad steht die heizung [@in]",
        "[jarvis] ist jemand @in",
        "[jarvis] ist die alarmanlage scharf",
        "[jarvis] wie viel strom verbrauchen wir [gerade]",
        "[jarvis] wie hoch ist der verbrauch",
        "[jarvis] (wie spät ist es|(wie viel uhr haben wir))",
        "[jarvis] welcher tag ist heute",
        "[jarvis] was steht auf der einkaufsliste",
        "[jarvis] ist alles (zu|aus)",
        "[jarvis] gib mir einen statusbericht",
        "[jarvis] was steht (heute|morgen) an",
        "[jarvis] gib mir einen tagesüberblick",
        "[jarvis] (welche regeln gibt es|(was ist alles geplant))",
    ),
}
_FIXED = {
    "verb": "mach mache schalte schalt stell knips dreh".split(),
    "dimm": "dimm dimme mach stell schalte".split(),
    "move": "fahr fahre mach lass zieh stell".split(),
    "light": ["licht", "das licht", "die lampe", "die lichter", "lampe", "beleuchtung", "die beleuchtung"],
    "lights": ["lichter", "lampen", "das licht", "licht"],
    "switch": ["an", "aus", "ein", "einschalten", "ausschalten", "anmachen", "ausmachen", "anknipsen"],
    "shade": ["rollo", "rollos", "rollladen", "rollläden", "jalousie", "jalousien", "raffstore", "raffstores", "den rollladen",
              "die rollos", "die rollläden", "die jalousie", "die jalousien", "den raffstore"],
    "direction": ["hoch", "runter", "auf", "zu", "hochfahren", "runterfahren", "runterlassen"],
    "degree": ["etwas", "viel", "ein bisschen", "noch"],
    "brighter": ["heller", "dunkler"],
    "tone": ["hell", "dunkel", "warm", "kalt"],
}
_CODE = re.compile(r"^(?:[A-Za-zÄÖÜ]{0,3}\d+[a-z]?|[A-ZÄÖÜ]{1,3})$")
# Words that carry a time, a condition or a refusal: such a sentence is never replaced by an order without them.
_KEEPS = re.compile(
    r"\b(?:morgens?|abends?|nachts?|heute|später|gleich|wenn|falls|sobald|jede\w*|täglich|werktags|\w+tags?|uhr|minuten?|stunden?|sekunden?|"
    r"bescheid|erinner\w*|weck\w*|timer|wecker|merk\w*|kein\w*|nie|nein|nur|auch|außer|ohne|statt|oder|liste|\w+liste|warum|wieso|weshalb|gestern)\b", re.I)
# Two orders in one sentence, or talk about somebody: no single order says that.
_TALK = re.compile(r"\b(?:und|ich (?!hätte|möchte|will|brauche)|sie|er|wir|ihr|man|dich|euch|sich)\b", re.I)
_PLACE = re.compile(r"\b(?:nord|ost|süd|west|links|rechts|vorne|hinten|mitte|erste|zweite|dritte)\b")
_COMPOUND = re.compile(r"\w{2}(?:licht|lampe|leuchte)\b", re.I)
_NUMBER = re.compile(r"\d|zwanzig|dreißig|vierzig|fünfzig|sechzig|siebzig|achtzig|neunzig|hundert|zehn", re.I)
_REQUEST = re.compile(r"^\W*(?:bitte |es )?(?:kannst|könntest|würdest|machst)\b", re.I)
_ASKS = re.compile(r"^\W*(?:(?:jarvis|friday)\W+)?(?:wie|was|wer|wen|wem|wann|wo|woher|wohin|warum|wieso|weshalb|welche\w*|ist|sind|hat|hast|habe?|haben|"
                   r"brennt|läuft|gibt?|war|wird|darf|soll|muss)\b", re.I)

# From one version of the sentence, and from two that were heard independently: cost for each sound, distance to the
# next meaning, longest unexplained run of sounds.
ONE = (0.14, 0.9, 1)
TWO = (0.20, 0.9, 1)


_COVER_KINDS = ("jalousie", "rollo", "rollladen", "raffstore")


def _device_names(house: "House", rooms: set[str]) -> tuple[list[str], list[str], list[str], dict[str, str]]:
    """(lights and switches, gates and named windows, places of a light, blinds and what they are called in Loxone) as they are said, without room and codes."""
    covers: dict[str, str] = {}
    switches, openings, spots = [], ["garage", "garagentor"] if any(e.group == "gate" for e in house.catalog.entries()) else [], []
    for entry in house.catalog.entries(only_allowed=True):
        if entry.type == "LightControllerV2" or entry.group in {"climate", "sensor", "audio", "alarm"}:
            continue
        for name in (entry.name, *entry.aliases, *house.aliases.device_aliases(entry.name)):
            parts = [w for w in re.findall(r"[\wÄÖÜäöüß]+", name) if not _CODE.match(w) and w.lower() not in rooms]
            said = " ".join(parts).lower()
            if len(said) < 4:
                continue
            if entry.group == "shading":
                # "Rollo Süd" is said for "Jalousie Süd". Unknown, it would sound like the next room name.
                kind = next((k for k in _COVER_KINDS if re.search(rf"\b{k}\b", said)), "")
                covers |= {re.sub(rf"\b{kind}\b", k, said): said for k in _COVER_KINDS} if kind != said else {}
                covers[said] = said
                continue
            (openings if entry.group in {"gate", "window"} else switches).append(said)
            if len(parts) == 1 and entry.group in {"light", "other"}:
                spots.append(said)
    return list(dict.fromkeys(switches)), list(dict.fromkeys(openings)), list(dict.fromkeys(spots)), covers


def build(house: "House") -> Network:
    from ..brain.saying import room_phrase

    names = house.coordinator.room_names()  # spoken name -> room
    names = {said: room for said, room in names.items() if len(said) > 2}
    said_rooms = set(names)
    switches, openings, spots, covers = _device_names(house, said_rooms)
    moods = []
    for entry in house.catalog.entries(only_allowed=True):
        if entry.type == "LightControllerV2":
            moods += [str(m.get("name") or "").lower() for m in house.catalog.moods(entry.uuid, house.miniserver.state) if m.get("id") != 778]
    classes = dict(_FIXED)
    classes["in"] = [room_phrase(said).lower() for said in names]
    classes["room"] = list(names)
    # "küchenlicht", "wohnzimmerlicht"
    classes["roomlight"] = [(said + "n" if said.endswith("e") else said) + "licht" for said in names if " " not in said]
    classes["device"], classes["opening"], classes["spot"], classes["cover"] = switches, openings, spots, list(covers)
    classes["mood"] = [m for m in dict.fromkeys(moods) if len(m) > 2]
    classes["percent"] = [spoken_number(n) for n in (*range(5, 101, 5), *range(1, 10))]
    classes["degrees"] = [spoken_number(n) for n in range(15, 31)]
    meanings = {("cover", said): name for said, name in covers.items()}
    meanings |= {("in", room_phrase(said).lower()): room for said, room in names.items()}
    meanings |= {("room", said): room for said, room in names.items()}
    meanings |= {("roomlight", (said + "n" if said.endswith("e") else said) + "licht"): room for said, room in names.items()}
    network = Network(classes, meanings)
    network.people = {part.casefold() for person in house.people.list() for part in str(person.get("name", "")).split()}
    for kind, templates in _TEMPLATES.items():
        network.add(kind, *templates)
    return network


# What a word decides. Two words with the same entry mean the same; politeness, articles and verbs decide nothing.
_MEANS = {
    **dict.fromkeys(("an", "ein", "einschalten", "anmachen", "anknipsen"), "on"), **dict.fromkeys(("aus", "ausschalten", "ausmachen"), "off"),
    **dict.fromkeys(("hoch", "auf", "hochfahren", "öffne", "offen", "oben"), "up"),
    **dict.fromkeys(("runter", "zu", "runterfahren", "runterlassen", "schließ", "schließe", "geschlossen", "unten"), "down"),
    **{w: w for w in ("scharf", "unscharf", "wärmer", "kälter", "lauter", "leiser", "mehr", "weniger", "zwei", "drei", "halb", "maximum",
                      "automatik", "pause", "weiter", "stopp", "stoppe", "halt", "alles", "heller", "dunkler", "hell", "dunkel", "warm", "kalt")},
    **dict.fromkeys(("alle", "überall", "im ganzen haus"), "all"),
}


_DECIDES = {"in", "room", "roomlight", "device", "opening", "spot", "cover", "mood", "percent", "degrees"}


def _meaning(network: Network, name: str, said: str) -> str | None:
    if name in _DECIDES:
        return network.meanings.get((name, said), said)
    return _MEANS.get(said)


def as_sounds(text: str) -> str:
    text = re.sub(r"%", " prozent ", text)
    text = re.sub(r"\d+", lambda m: spoken_number(int(m[0])) if int(m[0]) <= 100 else m[0], text)
    return "".join(sounds(w) for w in re.findall(r"[^\W\d_]+", text))


def distance(heard: str, meant: str) -> float:
    """How far two sentences are apart by sound, the same costs as in the network."""
    return _far(as_sounds(heard), as_sounds(meant))


def _far(a: str, b: str) -> float:
    prev = [0.0]
    for sign in b:
        prev.append(prev[-1] + float(_LOOSE[_INDEX[sign]]))
    for sign in a:
        row, extra = _SWAP[_INDEX[sign]], float(_LOOSE[_INDEX[sign]])
        cur = [prev[0] + extra]
        for j, other in enumerate(b, 1):
            cur.append(min(prev[j] + extra, cur[-1] + float(_LOOSE[_INDEX[other]]), prev[j - 1] + float(row[_INDEX[other]])))
        prev = cur
    return prev[-1]


def invented(first: str, second: str) -> bool:
    """Whether the second version has a direction ("aus", "hoch") that nothing in the first one sounds like."""
    there = set(re.findall(r"\w+", second.casefold()))
    heard = [as_sounds(w) for w in re.findall(r"\w+", first.casefold()) if w not in there or w in _MEANS]
    for word in re.findall(r"\w+", second.casefold()):
        if _MEANS.get(word) in ("on", "off", "up", "down"):
            sound = as_sounds(word)
            # The end of a word as well, a little longer: "Außenlichtern" is "Außenlicht an".
            if min((_far(h[-size:], sound) for h in heard for size in range(len(sound), len(sound) + 3)), default=9.0) > 0.5 * len(sound):
                return True
    return False


@dataclass(frozen=True)
class Guess:
    text: str
    cost: float  # for each sound
    margin: float
    unexplained: int
    kind: str

    def safe(self, limits: tuple[float, float, int]) -> bool:
        cost, margin, unexplained = limits
        return self.cost <= cost and self.margin >= margin and self.unexplained <= unexplained


def may_be_order(text: str) -> bool:
    """False when words in it already rule out a single plain order, so a second try is not worth its time."""
    return not (_KEEPS.search(text) or _TALK.search(text)) and 4 <= len(as_sounds(text)) <= 70


_TO_ALL = {"macht", "schaltet", "stellt", "dreht", "dimmt", "fahrt"}  # "Macht das Licht an" is an order as well.


# Rooms many houses have. Where this one has none, the word must not turn into the name of another room.
_ELSEWHERE = re.compile(r"\b(?:keller|dachboden|speicher|gästezimmer|gäste-?wc|hobbyraum|waschküche|abstellraum|wintergarten|balkon|werkstatt|"
                        r"carport|schuppen|sauna|heizraum|ankleide|arbeitszimmer|speisekammer|musikzimmer|spielzimmer|treppenhaus)s?\b", re.I)


def elsewhere(heard: str, meant: str) -> bool:
    """Whether a room was named that the second sentence does not have."""
    return bool({m.casefold() for m in _ELSEWHERE.findall(heard)} - {m.casefold() for m in _ELSEWHERE.findall(meant)})


def _within(sound: str, heard: str) -> float:
    """How far this word is from the most similar stretch of what was heard."""
    prev = [0.0] * (len(heard) + 1)
    for sign in sound:
        row, missing = _SWAP[:, _INDEX[sign]], float(_LOOSE[_INDEX[sign]])
        cur = [prev[0] + missing]
        for j, other in enumerate(heard, 1):
            cur.append(min(prev[j] + missing, cur[-1] + float(_LOOSE[_INDEX[other]]), prev[j - 1] + float(row[_INDEX[other]])))
        prev = cur
    return min(prev)


_NOUNS = {"light", "lights", "shade", "device", "opening", "spot", "cover", "room", "mood"}
_THINGS = ("heizung", "temperatur", "fenster", "alarmanlage", "musik", "lamellen", "stimmung", "szene")
_SAFETY = re.compile(r"\b(?:fenster|dachfenster|\w*tor|garage|alarmanlage)\b")


def _keeps_the_sense(network: Network, best: Path, said: str, text: str, heard: str) -> bool:
    """The words that make the order were all heard, and no word that was heard plainly has gone missing."""
    first, *others = re.findall(r"\w+", text.casefold())
    known = {w for words in network.classes.values() for name in words for w in name.split()} | set(_THINGS) | {"alles", "alle", "überall"}
    lead = first if first not in known | _TO_ALL and first not in said.split() else ""
    if lead and best.kind == "order":
        # The first word is misheard most often, but "nicht", "Papa" and "bevor" are no misheard "mach".
        if lead in network.people or lead in misheard._MEANING:
            return False
        verb = network.words[best.words[0]]
        if _MEANS.get(verb[0]) == "all":
            return False  # "Anna" is not "alle".
        if verb[2] not in _DECIDES | _NOUNS and verb[0] not in _THINGS and _MEANS.get(verb[0]) is None:
            knips = verb[0] == "knips" and re.match(r"[kg]ni", lead)  # No other German order starts like that.
            if not (knips or misheard._sounds_like_an_order(lead)) or _SAFETY.search(said):
                return False
            if not any(network.words[i][2] in ("percent", "degrees") or _MEANS.get(network.words[i][0]) for i in best.words):
                return False
    for index in best.words:
        word, sound, name, *_ = network.words[index]
        if (name in _NOUNS or word in _THINGS or _MEANS.get(word) in ("on", "off", "up", "down")) and _within(sound, heard) > 0.45 * len(sound):
            return False
    things = {w for name in _NOUNS for words in network.classes.get(name, ()) for w in words.split() if len(w) > 3} | set(_THINGS)
    return all(w in said for w in (first, *others) if w in things)


def guess(network: Network, texts: list[str], limits: tuple[float, float, int] | None = None) -> Guess | None:
    """The sentence of the house all these versions of one utterance point to, or None. `limits`: nothing that is not safe()."""
    texts = [t for t in dict.fromkeys(texts) if t and t.strip()]
    if not texts or any(_KEEPS.search(t) or _TALK.search(t) for t in texts):
        return None
    if any(re.search(r"\bnichts?\b", t, re.I) and re.search(r"\b(?:licht|lichter|lampe\w*|ich|mache?|schalte?|stelle?|dreh|fahre?)\b", t, re.I) for t in texts):
        return None  # "Mach das Licht nicht an"
    if any(re.search(r"\w nichts? (?:an|aus|ein|hoch|runter|auf|zu)\b", t, re.I) for t in texts):
        return None  # "... im Bad nicht aus" may be the end of a refusal.
    kinds = {"ask"} if any(_ASKS.match(t) or t.rstrip().endswith("?") and not _REQUEST.match(t) for t in texts) else {"order", "ask"}
    heard = [as_sounds(t) for t in texts]
    if any(not 4 <= len(h) <= 70 for h in heard):
        return None
    paths = [p for h in heard if (p := network.closest(h, kinds)) is not None]
    if not paths:
        return None

    def price(text: str) -> float:
        return sum(distance(t, text) for t in texts) / len(texts)

    best = min(paths, key=lambda p: price(p.text))
    cost = price(best.text)
    if any(set(_PLACE.findall(t.casefold())) - set(_PLACE.findall(best.text)) for t in texts):
        return None  # "Rollo Ost" is one blind, not all of them.
    if any(_COMPOUND.search(t) for t in texts) and not _COMPOUND.search(best.text):
        return None  # "Leselicht" is a certain light, not the light of the room.
    if any("zimmer" in t.lower() for t in texts) and "zimmer" not in best.text:
        return None  # A room was named, only not which one.
    if any(_NUMBER.search(t) for t in texts) and not any(w in best.text for w in ("prozent", " auf ", "grad", "lautstärke")):
        return None  # A number was heard, the sentence has none: "Fardi Jalousienhundert".
    if any(elsewhere(t, best.text) for t in texts):
        return None
    length = max(min(len(h) for h in heard), 1)
    if not all(_keeps_the_sense(network, best, best.text, t, h) for t, h in zip(texts, heard)):
        return None
    unexplained = min(p.unexplained for p in paths if p.text == best.text)
    if limits is not None and (cost / length > limits[0] or unexplained > limits[2]):
        return None  # Before the expensive part.
    # The same sentence with another room, device, number or direction must be clearly further away.
    margin = np.inf
    meant = {_meaning(network, network.words[i][2], network.words[i][0]) for i in best.words} - {None}
    for piece in meant:
        banned = np.array([_meaning(network, w[2], w[0]) == piece for w in network.words])
        for h in heard:
            other = network.closest(h, kinds, banned)
            if other is not None:
                margin = min(margin, price(other.text) - cost)
                if limits is not None and margin < limits[1]:
                    return None
    said = " ".join(network.meanings.get((w[2], w[0]), w[0]) if w[2] == "cover" else w[0] for w in (network.words[i] for i in best.words))
    return Guess(re.sub(r"^(?:es|nun) ", "", said), cost / length, float(margin), unexplained, best.kind)
