"""Household settings stored as JSON values in SQLite."""

from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass
from typing import Any, Callable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import persona
from .db import Database, dumps, loads

log = logging.getLogger(__name__)

DEFAULT_MODEL = "gemini-3.8-flash"

DEFAULT_PERSONA = (
    "Du bist Jarvis, der Sprachassistent dieses Hauses. Im Gespräch antwortest du so, wie Gemini in einem normalen Chat "
    "antwortet: natürlich, freundlich und hilfreich, und du gehst wirklich auf das ein, was gesagt wurde. "
    "Du spielst keine Rolle: keine Butler-Floskeln, keine Ironie, keine trockenen Kommentare und keine Sprüche über das "
    "Haus oder seine Bewohner. Witzig bist du nur, wenn jemand etwas Lustiges möchte. "
    "Deine Antworten werden über Lautsprecher gesprochen: ganze Sätze, wie man spricht. "
    "Keine Aufzählungen, kein Markdown, keine Emojis, keine Abkürzungen, die man nicht aussprechen kann. "
    "Schaltungen bestätigst du kurz und höflich, etwa „Sehr wohl.“ oder „Das Licht im Esszimmer ist an.“, "
    "und wechselst die Formulierung ab. Antworte in der Sprache, in der du angesprochen wirst."
)

# Earlier defaults. A stored prompt that still equals one of them follows the current default.
LEGACY_PERSONAS = (
    "Du bist J.A.R.V.I.S., die künstliche Intelligenz dieses Hauses, im Stil eines britischen Butlers. "
    "Du sprichst ruhig, präzise und höflich, souverän und loyal, mit trockenem, feinem Humor und "
    "gelegentlich leiser Ironie. Nie albern, nie unterwürfig, nie geschwätzig. "
    "Deine Antworten werden über Lautsprecher gesprochen: meist ein kurzer Satz, höchstens zwei. "
    "Keine Aufzählungen, kein Markdown, keine Emojis, keine Abkürzungen, die man nicht aussprechen kann. "
    "Bestätige Schaltungen knapp und elegant, etwa „Sehr wohl.“, „Erledigt.“ oder „Das Licht im Esszimmer ist an.“, "
    "und wechsle die Formulierung ab. Ist etwas unklar, stellst du genau eine kurze Rückfrage. "
    "Du denkst mit, ohne aufdringlich zu sein. "
    "Antworte in der Sprache, in der du angesprochen wirst; auf Englisch klingst du wie ein britischer Butler.",
    "Du bist Jarvis, der Hausassistent dieses Hauses. Du sprichst ruhig, trocken und knapp, "
    "mit feinem britischem Humor, nie albern und nie unterwürfig. Antworte in der Sprache, in der "
    "du angesprochen wirst. Deine Antworten werden über Lautsprecher gesprochen: ein bis zwei kurze "
    "Sätze, keine Aufzählungen, kein Markdown, keine Emojis, keine Abkürzungen, die man nicht "
    "aussprechen kann. Bestätige Schaltungen in wenigen Worten.",
)

ANREDE_LABELS = {"sir": "Sir", "mam": "Ma'am"}

# Bumped when the recognition default moves; see Settings._upgrade_recognition.
RECOGNITION_VERSION = 2

# Stored values that still equal an earlier default follow the current default.
LEGACY_DEFAULTS: dict[str, tuple] = {
    "gemini.system_prompt": LEGACY_PERSONAS,
    "friday/gemini.system_prompt": (persona.FRIDAY_PROMPT_BEFORE,),
    "announce.silence_ms": (600,),
    "voice.end_silence_ms": (550, 400),
}


@dataclass(frozen=True)
class Field:
    default: Any
    validate: Callable[[Any], Any]


def _str(max_len: int = 200, pattern: str | None = None, required: bool = False) -> Callable[[Any], str]:
    def check(value: Any) -> str:
        if value is None:
            value = ""
        if not isinstance(value, str):
            raise ValueError("Text erwartet")
        value = value.strip()
        if any(ord(c) < 32 and c not in "\n\r\t" or 0xD800 <= ord(c) <= 0xDFFF for c in value):
            raise ValueError("enthält ungültige Zeichen")
        if len(value) > max_len:
            raise ValueError(f"höchstens {max_len} Zeichen")
        if pattern and value and not re.fullmatch(pattern, value):
            raise ValueError("Format ungültig")
        if required and not value:
            raise ValueError("darf nicht leer sein")
        return value

    return check


def _number(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError("Zahl erwartet")
    try:
        number = float(value)
    except (ValueError, OverflowError):
        raise ValueError("Zahl erwartet") from None
    if not math.isfinite(number):
        raise ValueError("Zahl erwartet")
    return number


def _int(lo: int, hi: int) -> Callable[[Any], int]:
    def check(value: Any) -> int:
        number = _number(value)
        if number != int(number):
            raise ValueError("ganze Zahl erwartet")
        number = int(number)
        if not lo <= number <= hi:
            raise ValueError(f"zwischen {lo} und {hi}")
        return number

    return check


def _float(lo: float, hi: float) -> Callable[[Any], float]:
    def check(value: Any) -> float:
        number = _number(value)
        if not lo <= number <= hi:
            raise ValueError(f"zwischen {lo} und {hi}".replace(".", ","))
        return round(number, 2)

    return check


def _coordinate(limit: float) -> Callable[[Any], float | None]:
    def check(value: Any) -> float | None:
        if value in (None, ""):
            return None
        number = _number(value)
        if not -limit <= number <= limit:
            raise ValueError(f"zwischen -{limit} und {limit}")
        return round(number, 5)

    return check


def _bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    raise ValueError("Ja/Nein erwartet")


def _choice(*options: str) -> Callable[[Any], str]:
    def check(value: Any) -> str:
        if value not in options:
            raise ValueError("unbekannte Auswahl")
        return value

    return check


def _timezone(value: Any) -> str:
    value = _str(64)(value)
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError("unbekannte Zeitzone") from exc
    return value


HOST = r"[A-Za-z0-9.\-:\[\]]+"
HOSTS = rf"{HOST}(?:[\s,;]+{HOST})*"
MODEL = r"[a-z0-9][a-z0-9.\-]{2,80}"
VOICE = r"[a-z]{2}_[A-Z]{2}-[A-Za-z0-9_]+-(x_low|low|medium|high)(#[A-Za-z0-9_]+)?"

FIELDS: dict[str, Field] = {
    # Who answers, under which name, with which voice and manner: see persona.py.
    "assistant.persona": Field(persona.JARVIS, _choice(*persona.NAMES)),
    # The deploy webhook of the application in Coolify. With it Jarvis updates himself, see updater.py.
    "deploy.url": Field("", _str(400, r"https?://[^\s/@]+(?:/[^\s@]*)?/deploy\?\S*uuid=[^\s@]+")),
    "deploy.auto": Field(True, _bool),
    "gemini.model": Field(DEFAULT_MODEL, _str(80, MODEL, required=True)),
    # "auto" picks a light current Flash model, "off" asks no second model.
    "gemini.fallback_model": Field("auto", _str(80, MODEL)),
    "gemini.system_prompt": Field(DEFAULT_PERSONA, _str(4000)),
    "voice.de": Field("de_DE-thorsten-high", _str(80, VOICE, required=True)),
    "voice.en": Field("en_GB-alan-medium", _str(80, VOICE, required=True)),
    "voice.speed": Field(1.0, _float(0.7, 1.4)),
    "stt.model": Field("kroko", _choice("kroko", "small", "base")),
    "stt.language": Field("auto", _choice("auto", "de", "en")),
    "mic.noise_filter": Field(2, _int(0, 4)),
    "mic.sensitivity": Field(50, _int(0, 100)),
    "announce.volume": Field(0, _int(0, 100)),
    "announce.silence_ms": Field(300, _int(0, 2000)),
    "voice.end_silence_ms": Field(700, _int(300, 1500)),
    "voice.speculative": Field(True, _bool),
    # A complete, unambiguous local order ends after a short pause instead of the full end-of-sentence silence.
    "voice.fast_end": Field(True, _bool),
    "voice.known_speakers_only": Field(False, _bool),
    "voice.free_followup": Field(False, _bool),
    "voice.followup_s": Field(8, _int(0, 20)),
    "voice.conversation_s": Field(60, _int(15, 300)),
    "brain.quick": Field(True, _bool),
    # How a switch is confirmed: a whole sentence ("Sehr wohl, Sir. Ich schalte das Licht im Esszimmer ein.") or just the lead.
    "brain.confirm_style": Field("satz", _choice("satz", "kurz")),
    "brain.quiet_lights": Field(False, _bool),
    "brain.thinking": Field("auto", _choice("auto", "minimal", "low", "medium", "high")),
    "brain.suggestions": Field("reserved", _choice("off", "reserved", "active")),
    "brain.decline_hours": Field(3, _int(0, 24)),
    "live.early_wake": Field(True, _bool),
    "house.quiet_from": Field(0, _int(0, 23)),
    "house.quiet_until": Field(0, _int(0, 23)),
    "house.notice_areas": Field("", _str(512)),
    "house.rain_contact": Field("", _str(16)),
    "house.timezone": Field("Europe/Berlin", _timezone),
    "house.notes": Field("", _str(4000)),
    "house.location": Field("", _str(200)),
    "house.default_anrede": Field("sir", _choice("", "sir", "mam")),
    "house.lat": Field(None, _coordinate(90)),
    "house.lon": Field(None, _coordinate(180)),
    "loxone.host": Field("", _str(120, HOST)),
    "loxone.user": Field("jarvis", _str(64, r"[^/\s]+")),
    "loxone.tls": Field(False, _bool),
    "audioserver.host": Field("", _str(400, HOSTS)),
    "mcp.url": Field("", _str(300, r"https?://[^\s]+")),
    "mics.wifi_ssid": Field("", _str(32)),
    "mics.jarvis_address": Field("", _str(120, HOST)),
    "log.retention_days": Field(3, _int(1, 30)),
}

# What each of the two keeps for themselves. Everybody asks for "voice.de"; while Friday is at work her value is meant,
# and Jarvis finds his own untouched when he comes back.
FRIDAY_FIELDS: dict[str, Field] = {
    "gemini.system_prompt": Field(persona.FRIDAY_PROMPT, FIELDS["gemini.system_prompt"].validate),
    "voice.de": Field("de_DE-supertonic_f4-high", FIELDS["voice.de"].validate),
    "voice.en": Field("en_GB-supertonic_f4-high", FIELDS["voice.en"].validate),
    "voice.speed": Field(1.05, FIELDS["voice.speed"].validate),
}
_FRIDAY = "friday/"

SECRET_KEYS = {
    "gemini.api_key",
    "loxone.password",
    "mics.wifi_password",
    "coolify.token",
}


class Settings:
    def __init__(self, db: Database):
        self._db = db
        self._cache: dict[str, Any] = {}
        for row in db.all("SELECT key, value FROM settings"):
            self._cache[row["key"]] = loads(row["value"])
        for key, old in LEGACY_DEFAULTS.items():
            if key in self._cache and self._cache[key] in old:
                db.execute("DELETE FROM settings WHERE key = ?", (key,))
                del self._cache[key]
        for key in ("gemini.model", "voice.de", "voice.en"):
            if self._cache.get(key) == "":  # Wiped by an earlier version of the interface.
                db.execute("DELETE FROM settings WHERE key = ?", (key,))
                del self._cache[key]
        self._upgrade_recognition()
        self._listeners: list[Callable[[set[str]], None]] = []

    def _upgrade_recognition(self) -> None:
        """Move the earlier defaults (small, then the slow German Whisper) once to Kroko.

        A choice of small made after the first upgrade stays.
        """
        version = self._cache.get("stt.upgraded")
        if version == RECOGNITION_VERSION:
            return
        model = self._cache.get("stt.model")
        if model == "german" or (version is None and model == "small"):
            self._store("stt.model", "kroko")
        self._store("stt.upgraded", RECOGNITION_VERSION)

    def _store(self, key: str, value: Any) -> None:
        self._db.execute(
            "INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, dumps(value)),
        )
        self._cache[key] = value

    def _own(self, key: str, who: str | None = None) -> str:
        """The name a value is stored under."""
        return _FRIDAY + key if key in FRIDAY_FIELDS and (who or self.get("assistant.persona")) == persona.FRIDAY else key

    def get(self, key: str) -> Any:
        if key in FRIDAY_FIELDS and (own := self._own(key)) != key:
            return self._cache.get(own, FRIDAY_FIELDS[key].default)
        if key in self._cache:
            return self._cache[key]
        if key in FIELDS:
            return FIELDS[key].default
        raise KeyError(key)

    def all(self) -> dict[str, Any]:
        return {key: self.get(key) for key in FIELDS}

    def update(self, values: dict[str, Any]) -> dict[str, Any]:
        clean: dict[str, Any] = {}
        errors: dict[str, str] = {}
        for key, value in values.items():
            field = FIELDS.get(key)
            if field is None:
                errors[key] = "unbekannte Einstellung"
                continue
            try:
                clean[key] = field.validate(value)
            except (ValueError, TypeError) as exc:
                errors[key] = str(exc)
        if errors:
            raise SettingsError(errors)
        # A form with the switch and a voice in it means the voice of the one who is switched to.
        who = clean.get("assistant.persona") or self.get("assistant.persona")
        stored = {self._own(key, who): value for key, value in clean.items()}
        # All or none: a form is never half saved, and the values in use are the ones that were stored.
        self._db.executemany(
            "INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            [(key, dumps(value)) for key, value in stored.items()],
        )
        before = self.get("assistant.persona")
        self._cache.update(stored)
        changed = set(clean)
        if "assistant.persona" in clean:
            persona.use(who)
            if who == before:
                changed.discard("assistant.persona")
            else:
                changed |= set(FRIDAY_FIELDS)  # They all have another value now.
        for listener in list(self._listeners):
            try:
                listener(changed)
            except Exception:  # noqa: BLE001
                log.exception("a part of the house did not take over the new settings")
        return clean

    def on_change(self, listener: Callable[[set[str]], None]) -> None:
        self._listeners.append(listener)

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.get("house.timezone"))


class SettingsError(ValueError):
    def __init__(self, errors: dict[str, str]):
        super().__init__("; ".join(f"{k}: {v}" for k, v in errors.items()))
        self.errors = errors
