"""Local speech recognition. Audio never leaves the server.

The default engine is Kroko, a German streaming Zipformer with a search of our
own (kroko.py): about a tenth of a second for a command on four cores, and more
accurate than Whisper small on room recordings. Whisper small and base stay selectable and
work exactly as before.
"""

from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from ..audio.wav import pcm16_to_float
from ..cores import real_cores
from . import isolate, second
from .vad import load_detector

log = logging.getLogger(__name__)

LANGS = ("de", "en")
KROKO = "kroko"
_KROKO_FILES = ("encoder.onnx", "decoder.onnx", "joiner.onnx", "tokens.txt")

_ENGLISH = {
    "the", "turn", "switch", "lights", "light", "please", "what", "is", "it", "time", "on", "off", "in",
    "living", "room", "kitchen", "bedroom", "set", "a", "timer", "for", "minutes", "remind", "me", "how",
    "warm", "cold", "play", "some", "music", "stop", "thank", "you", "yes", "no", "open", "close", "blinds",
    "up", "down", "to", "percent", "and", "of", "my", "today", "date", "day", "hello", "good", "morning",
}
_GERMAN = {
    "der", "die", "das", "und", "ist", "im", "in", "an", "aus", "mach", "mache", "schalte", "schalt", "licht",
    "bitte", "wie", "spät", "es", "ein", "eine", "einen", "mir", "mich", "auf", "zu", "hoch", "runter", "fahr",
    "fahre", "dimm", "stell", "stelle", "wohnzimmer", "küche", "schlafzimmer", "esszimmer", "ja", "nein",
    "danke", "warm", "kalt", "draußen", "uhr", "timer", "erinnere", "spiel", "musik", "rollos", "rollo",
}


@dataclass
class Transcript:
    text: str
    lang: str
    confidence: float
    no_speech: float
    # What Kroko made of the recording, for a closer look at it (ear.py): the encoded sound and the likely readings.
    sound: np.ndarray | None = field(default=None, repr=False, compare=False)
    readings: list = field(default_factory=list, repr=False, compare=False)
    # The same recording, filtered and as it came, both lifted to a good level.
    audio: tuple = field(default=(), repr=False, compare=False)

    @property
    def usable(self) -> bool:
        return bool(self.text) and self.no_speech < 0.6 and self.confidence > -1.2


class Recognizer:
    def __init__(self, models_dir: Path):
        self.models_dir = models_dir
        self._models: dict[str, object] = {}
        self._lock = threading.Lock()
        self._warned = False
        self.second: second.SecondEars | None = None
        self.isolator: isolate.Isolator | None = None

    @staticmethod
    def _threads() -> int:
        return max(2, real_cores())

    def _model(self, name: str):
        with self._lock:
            model = self._models.get(name)
            if model is None:
                model = self._load_kroko() if name == KROKO else self._load_whisper(name)
                self._models[name] = model
            return model

    def _load_whisper(self, name: str):
        from faster_whisper import WhisperModel

        path = self.models_dir / "whisper" / name
        source = str(path) if path.exists() else name
        return WhisperModel(source, device="cpu", compute_type="int8", cpu_threads=self._threads(), num_workers=1)

    def _load_kroko(self):
        from .kroko import Kroko

        path = self.models_dir / KROKO
        missing = [f for f in _KROKO_FILES if not (path / f).exists()]
        if missing:
            raise FileNotFoundError(f"Kroko-Modell fehlt in {path}: {', '.join(missing)}")
        # One thread for each run, and kroko.py puts the runs on different cores. With four threads one run was a sixth faster on an idle server, half as fast on a busy one, at three times the work.
        return Kroko(path, 1)

    @property
    def kroko(self):
        """The loaded engine, or None. Never loads it."""
        return self._models.get(KROKO)

    def preload(self, name: str) -> None:
        load_detector()
        if name == KROKO and not self._kroko_installed():
            name = "small"
        self._model(name)
        if name == KROKO and self.second is None:
            try:
                self.second = second.SecondEars.load(self.models_dir / second.NAME, real_cores())
            except Exception:  # noqa: BLE001 - Kroko alone is enough to run the house.
                log.warning("Zweite Spracherkennung nicht verfügbar", exc_info=True)
        if name == KROKO and self.isolator is None:
            try:
                self.isolator = isolate.Isolator.load(self.models_dir / isolate.NAME, real_cores())
            except Exception:  # noqa: BLE001 - as above
                log.warning("Stimmentrennung nicht verfügbar", exc_info=True)

    def transcribe(self, pcm: bytes, *, model: str, language: str, prompt: str = "", raw: bytes | None = None) -> Transcript:
        """raw: the same recording before high_pass(). Kroko hears both and errs less than with either one."""
        audio = prepare_audio(pcm16_to_float(pcm))
        if audio.size < 16000 * 0.3:
            return Transcript("", language if language in LANGS else "de", -9.0, 1.0)
        if model == KROKO and (language == "en" or not self._kroko_installed()):
            # Kroko is a German model; English-only households keep Whisper, as does an image without Kroko.
            model = "small"
        if model == KROKO:
            return self._kroko(audio, language, prepare_audio(pcm16_to_float(raw)) if raw and len(raw) == len(pcm) else None)
        return self._whisper(audio, model, language, prompt)

    def _kroko_installed(self) -> bool:
        path = self.models_dir / KROKO
        installed = all((path / f).exists() for f in _KROKO_FILES)
        if not installed and not self._warned:
            self._warned = True
            log.warning("Kroko-Modell fehlt in %s, Erkennung läuft mit Whisper small", path)
        return installed

    # ------------------------------------------------------------ kroko
    def _kroko(self, audio: np.ndarray, language: str, raw: np.ndarray | None = None) -> Transcript:
        engine = self._model(KROKO)
        start, end = voiced(audio)
        versions = [audio[start:end]] + ([raw[start:end]] if raw is not None else [])
        sound = engine.encode([np.ascontiguousarray(v) for v in versions])
        readings = engine.listen(sound)
        if len(readings) > 1 and not readings[0].text and readings[1].score > readings[0].score - 1.5:
            readings = readings[1:]  # "Nothing was said" and "Ich friere" nearly as likely: then something was said.
        text = polish(readings[0].text) if readings else ""
        lang = language if language in LANGS else guess_language(text)
        if not text:
            return Transcript("", lang, -9.0, 1.0, sound, audio=tuple(versions))
        best = readings[0]
        return Transcript(text, lang, best.score / max(best.tokens, 1), 0.0, sound, readings, tuple(versions))

    # ---------------------------------------------------------- whisper
    def _whisper(self, audio: np.ndarray, model: str, language: str, prompt: str) -> Transcript:
        whisper = self._model(model)
        fixed = language if language in LANGS else None
        parts, info = self._run(whisper, audio, fixed, prompt)
        lang = fixed or info.language
        if lang not in LANGS:
            # Detection ran inside the same pass; only a third language costs a second one.
            lang = _best_of(info)
            parts, info = self._run(whisper, audio, lang, prompt)
        text = polish(" ".join(s.text.strip() for s in parts).strip())
        if not parts:
            return Transcript("", lang, -9.0, 1.0)
        avg = sum(s.avg_logprob for s in parts) / len(parts)
        no_speech = max(s.no_speech_prob for s in parts)
        return Transcript(text, lang, avg, no_speech)

    @staticmethod
    def _run(whisper, audio, lang: str | None, prompt: str):
        segments, info = whisper.transcribe(
            audio,
            language=lang,
            beam_size=2,
            temperature=0.0,
            condition_on_previous_text=False,
            without_timestamps=True,
            vad_filter=True,
            initial_prompt=prompt[:400] or None,
        )
        return list(segments), info


def _best_of(info) -> str:
    scores = dict(getattr(info, "all_language_probs", None) or [])
    return max(LANGS, key=lambda code: scores.get(code, 0.0)) if scores else "de"


def prepare_audio(audio: np.ndarray) -> np.ndarray:
    """Lift quiet speech. A single click must not keep the sentence quiet.

    The level is the 99th percentile, not the one loudest sample. A recording
    that is only noise (below about -42 dB) stays quiet, so the model does not
    invent words from the floor.
    """
    if audio.size == 0:
        return audio
    audio = np.ascontiguousarray(audio, dtype=np.float32)
    peak = float(np.max(np.abs(audio)))
    if peak < 1e-4:
        return audio.astype(np.float32)
    mean = float(np.mean(audio))
    # Only a real waveform crosses zero. A constant test tone must keep its level.
    if float(np.min(audio)) < 0 < float(np.max(audio)) and abs(mean) < 0.25 * peak:
        audio = audio - mean
    level = float(np.quantile(np.abs(audio), 0.99))
    if level < 0.008 or level >= 0.5:
        return np.clip(audio, -1.0, 1.0).astype(np.float32)
    return np.clip(audio * (0.5 / level), -1.0, 1.0).astype(np.float32)


def voiced(audio: np.ndarray, sample_rate: int = 16000) -> tuple[int, int]:
    """Where the voice starts and ends, with a short margin around it."""
    if audio.size < sample_rate:
        return 0, audio.size
    frame = 320
    loud = [i for i in range(0, audio.size, frame) if float(np.max(np.abs(audio[i : i + frame]))) > 0.05]
    if len(loud) < 3:
        return 0, audio.size
    start = max(0, loud[0] - int(0.2 * sample_rate))
    end = min(audio.size, loud[-1] + frame + int(0.6 * sample_rate))
    return (start, end) if end - start >= int(0.3 * sample_rate) else (0, audio.size)


# A voice that stays this far below the speaker for this long is the television, not the end of the sentence.
_BEHIND_DB, _BEHIND_S, _SILENT_DB = 6.5, 0.9, 20.0


def foreground(audio: np.ndarray, sample_rate: int = 16000) -> int | None:
    """Where the speaker stops and somebody quieter goes on talking. None when nobody does."""
    step = sample_rate // 20
    count = audio.size // step
    if count < 24:
        return None
    level = 10 * np.log10(np.mean(audio[: count * step].reshape(count, step) ** 2, axis=1) + 1e-9)
    # A syllable is loud for a moment and quiet between: the loudest twentieth within a third of a second counts.
    loud = np.array([level[max(0, i - 3) : i + 4].max() for i in range(count)])
    near = np.flatnonzero(loud > np.quantile(loud, 0.9) - _BEHIND_DB)
    end = int(near[-1]) - 3 + 1
    behind = level[near[-1] + 1 :]
    if behind.size * step < _BEHIND_S * sample_rate or end * step < 0.5 * sample_rate or np.median(loud[near[-1] + 1 :]) < np.quantile(loud, 0.9) - _SILENT_DB:
        return None
    return min(audio.size, end * step + int(0.15 * sample_rate))


# Two loudnesses in one recording: how far apart they must be, and how long each lasts at least.
_STEP_DB, _STEP_HEAD_S, _STEP_TAIL_S = 3.0, 0.5, 0.5


def step(audio: np.ndarray, sample_rate: int = 16000) -> int | None:
    """Where the recording gets quieter once and for all: the likeliest end of the speaker, only good for a try."""
    size = sample_rate // 50
    count = audio.size // size
    head, tail = int(_STEP_HEAD_S * 50), int(_STEP_TAIL_S * 50)
    if count < head + tail:
        return None
    power = np.mean(audio[: count * size].reshape(count, size) ** 2, axis=1) + 1e-9
    total = np.cumsum(power)
    at = np.arange(head, count - tail + 1)
    before, after = total[at - 1] / at, (total[-1] - total[at - 1]) / (count - at)
    # Two stretches of noise, each with its own loudness: the cut that explains the recording best.
    cost = at * np.log(before) + (count - at) * np.log(after)
    best = int(np.argmin(np.where(before > after, cost, np.inf)))
    if 10 * np.log10(before[best] / after[best]) < _STEP_DB:
        return None
    return min(audio.size, int(at[best]) * size + int(0.1 * sample_rate))


def trim_silence(audio: np.ndarray, sample_rate: int = 16000) -> np.ndarray:
    """Keep a short margin around the voice and drop a long quiet wait."""
    start, end = voiced(audio, sample_rate)
    return np.ascontiguousarray(audio[start:end])


def polish(text: str) -> str:
    """Mend the short garbage words this German model writes instead of a command."""
    if not text:
        return text
    text = re.sub(r"\bpro zent\b", "Prozent", text, flags=re.IGNORECASE)
    text = _mend_licht(text)
    for heard, meant in _MISHEARD_START:
        text = heard.sub(meant, text)

    def one(match: re.Match[str]) -> str:
        return _MISHEARD.get(match.group(0).casefold(), match.group(0))

    for heard, meant in _MISHEARD_ANYWHERE:
        text = heard.sub(meant, text)
    return re.sub(r"[A-Za-zÄÖÜäöüß]+", one, text)


# "Licht" heard as "Nicht" at the start of an order. Only where "nicht" cannot be meant: no verb, just a
# place and an or aus ("Nicht im Wohnzimmer an"). "Mach das Licht nicht an" stays a refusal.
_NICHT = re.compile(
    r"^(?P<lead>(?:(?:hey |ok |okay )?(?:jarvis|friday)[,.!]? )?(?:(?:mach|mache|schalte|schalt|dreh)(?: mal)? (?:bitte )?)?(?:das |die )?)"
    r"(?P<word>nicht)(?P<rest> (?:im|in der|in dem|am|auf der|auf dem|beim|überall|im ganzen haus)\b[^,;]*? (?:an|aus|ein)[.!]?)$",
    re.IGNORECASE,
)


def _mend_licht(text: str) -> str:
    match = _NICHT.match(text.strip())
    if not match:
        return text
    lead = match["lead"]
    if re.search(r"\b(?:mach|mache|schalte|schalt|dreh)\b", lead, re.I) and not re.search(r"\b(?:das|die)\s*$", lead, re.I):
        return text  # "Mach nicht im Wohnzimmer an" is not a misheard light.
    word = "Licht" if match["word"][0].isupper() else "licht"
    if re.search(r"\bdie\s*$", lead, re.I):
        word = "Lichter" if word[0].isupper() else "lichter"
    return f"{lead}{word}{match['rest']}"


# The first word is the weakest spot. These starts mean only one thing: nobody says "Weg mich um sieben Uhr".
_LEAD = r"^(?P<lead>(?:(?:hey |ok |okay )?(?:jarvis|friday)[,.!]? )?)"
_MISHEARD_START = tuple((re.compile(_LEAD + heard, re.IGNORECASE), r"\g<lead>" + meant) for heard, meant in (
    (r"(?:weg|deck|leck|reck|wecker|bitte),? mich (?=(?:um|morgen|heute|in|gegen|jeden|nächsten|täglich|werktags)\b)(?!.*\bwe[ck]+en\b)", "Weck mich "),
    (r"(?:sagt|sah|sage|sagte|seid|sach|sagst) bescheid(?=,? wenn\b|,? sobald\b)", "Sag Bescheid"),
    (r"merkt? (?:ihr|dir),? (?=dass\b)", "Merk dir, "),
    (r"erinnert mich (?=(?:um|morgen|heute|in|an|gegen|jeden)\b)", "Erinnere mich "),
))


# "Alle Teime", "Kartoffelteamer", "sind geradezu?", "unterhalb sieben".
_MISHEARD_ANYWHERE = tuple((re.compile(heard, re.IGNORECASE), meant) for heard, meant in (
    # "Keine Gruselgeschichte" is written as "keine große Geschichte", and the wish is lost. Only after a refusal.
    (r"\b(keine?|ohne|nicht so eine?) (?:große|gruse|gruße)[ -]?(?=geschichten?\b)", r"\1 Grusel"),
    (r"\b(kein|ohne) (?:gruse|gruße|guse|kose|großel)\b", r"\1 Grusel"),
    (r"(?<=[a-zäöüß])t(?:eim|eam|aim|im)er\b", "timer"),
    (r"\b(?:tei|tai|thei)m(?:er|e|a|ar)\b|\bteamer\b|\btime(?= (?:laufen|auf|von|für|über|stellen|löschen)\b)|(?<=alle )time\b", "Timer"),
    (r"\bauf halt(?=[.?!]?$)", "auf halb"),
    (r"(?<= )geradezu(?=[.?!]?$)", "gerade zu"),
    (r"\bunterhalb (?=(?:eins|zwei|drei|vier|fünf|sechs|sieben|acht|neun|zehn|elf|zwölf|\d{1,2})\b(?! (?:grad|prozent)))", "um halb "),
))


# Only forms that are not German words. A real word is left for the name corrector.
_MISHEARD = {
    "lich": "Licht",
    "lichd": "Licht",
    "lcht": "Licht",
    "rolos": "Rollos",
    "jalusie": "Jalousie",
    "jalusien": "Jalousien",
    "heizug": "Heizung",
    "heizunk": "Heizung",
    "proznt": "Prozent",
    "automatick": "Automatik",
    "automatig": "Automatik",
    "garagntor": "Garagentor",
    "garagentohr": "Garagentor",
    "fensta": "Fenster",
    "lamelen": "Lamellen",
    "sakhalo": "Sag Hallo",
    "ahn": "an",
    "sagallo": "Sag Hallo",
}


def guess_language(text: str) -> str:
    """German unless the words are clearly English."""
    words = re.findall(r"[a-zäöüß']+", text.lower())
    english = sum(w in _ENGLISH for w in words)
    german = sum(w in _GERMAN for w in words)
    return "en" if english >= 2 and english > german else "de"
