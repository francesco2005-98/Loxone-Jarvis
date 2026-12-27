"""HTTP API for the command centre. Everything except login requires a session."""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field, model_validator
from pydantic_core import PydanticCustomError
from starlette.websockets import WebSocketState

from . import __version__, examples, location, tryout, voicelog
from .areas import Area
from .brain.gemini import KNOWN_MODELS, BrainUnavailable
from .brain.tools import Turn
from .events import OVERFLOW
from .house import House
from .lists import list_name
from .loxone.catalog import ActionError
from . import persona
from .people import ENROLL_SENTENCES
from .crypto import new_token
from .security import SESSION_COOKIE, SESSION_TTL, LoginLimiter, live_ticket, own_page
from .settings import SECRET_KEYS, SettingsError
from .updater import UpdateError
from .voice.live import LiveSession
from .voice.mics import PairError

log = logging.getLogger(__name__)

RECOMMENDATION = {
    "board": "Seeed XIAO ESP32-S3 Sense",
    "reichelt": [
        {"article": "406873", "variant": "mit Stiftleiste", "note": "bevorzugt, solange 358353 fehlt"},
        {"article": "358353", "variant": "ohne Stiftleiste", "note": "dasselbe Board"},
    ],
    "warning": "Artikel 358354 und die Header-Variante ohne Kamera haben kein Mikrofon.",
    "hints": [
        "Stabantenne auf den U.FL-Stecker setzen, das Board hat keine eingebaute Antenne.",
        "D11 und D12 sind die Mikrofonleitungen, daran nichts anschließen.",
        "Strom über USB-C. Bei PoE nur über einen Splitter auf 5 V.",
        "Pair in Chrome oder Edge, das Board kann nur 2,4-GHz-WLAN.",
    ],
}


def _readable(value: Any) -> bool:
    """False for text that cannot be stored: half an emoji or a zero byte, as only a broken client sends it."""
    if isinstance(value, str):
        return "\x00" not in value and not any("\ud800" <= c <= "\udfff" for c in value)
    if isinstance(value, dict):
        return all(_readable(k) and _readable(v) for k, v in value.items())
    return all(_readable(v) for v in value) if isinstance(value, list) else True


class Body(BaseModel):
    @model_validator(mode="before")
    @classmethod
    def _check(cls, data: Any) -> Any:
        if not _readable(data):
            raise PydanticCustomError("string_unicode", "unreadable")
        return data


class PasswordBody(Body):
    password: str = Field(max_length=200)


class ChangePasswordBody(Body):
    current: str = Field(max_length=200)
    password: str = Field(max_length=200)


class SentenceBody(Body):
    text: str = Field(max_length=300)
    area: str | None = None


class NoteBody(Body):
    text: str = Field(min_length=1, max_length=4000)
    person: str | None = None


class ListBody(Body):
    list: str = Field(max_length=60)
    text: str = Field(max_length=100)


class EnabledBody(Body):
    enabled: bool


class SettingsBody(Body):
    values: dict[str, Any]


class SecretBody(Body):
    key: str
    value: str = Field(default="", max_length=500)


_PRIVATE_KEYS = {"currentuser", "user", "username", "password", "token", "remoteurl", "localurl", "serialnr", "macaddress", "ip"}


def sanitize_structure(data: Any) -> Any:
    """LoxAPP3 without user, address and token fields, for support."""
    if isinstance(data, dict):
        return {k: sanitize_structure(v) for k, v in data.items() if str(k).lower() not in _PRIVATE_KEYS}
    if isinstance(data, list):
        return [sanitize_structure(v) for v in data]
    return data


class LocationQuery(Body):
    query: str = Field(min_length=2, max_length=200)


class Coordinates(Body):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)


class PreviewBody(Body):
    lang: str = "de"
    voice: str | None = None
    text: str | None = Field(default=None, max_length=300)


class PersonBody(Body):
    name: str = Field(max_length=60)
    anrede: str = "name"
    notes: str = Field(default="", max_length=4000)


class EnrollBody(Body):
    mic_id: str


class AreaBody(Body):
    name: str | None = Field(default=None, max_length=40)
    zone_uuid: str | None = None
    main_light: str | None = None
    rooms: list[str] | None = None


class AnnounceBody(Body):
    area_id: str
    text: str | None = Field(default=None, max_length=300)
    lang: str = "de"


class MicBody(Body):
    name: str | None = Field(default=None, max_length=40)
    area_id: str | None = None


class PairBody(Body):
    ip: str = Field(max_length=64)
    name: str = Field(max_length=64)


class SampleBody(Body):
    area: str
    source: str


class ControlBody(Body):
    voice_feedback: dict[str, dict] | None = None
    voice_commands: dict[str, str] | None = None
    allowed: bool | None = None
    critical: bool | None = None
    aliases: list[str] | None = None
    light_kind: str | None = None


class BulkBody(Body):
    group: str
    allowed: bool


VOICE_WAIT_S = 8.0
VOICE_FORGET_S = 20.0
VOICE_MAX = 12


@dataclass
class VoiceLine:
    session: LiveSession
    worker: asyncio.Task
    outbox: asyncio.Queue
    cookie: str | None
    seen: float
    watch: asyncio.Task | None = None


POLL_WAIT_S = 20.0
POLL_FORGET_S = 60.0
POLL_MAX = 40


@dataclass
class Poll:
    queue: asyncio.Queue
    session: str | None
    seen: float


def build_router(house: House) -> APIRouter:
    router = APIRouter(prefix="/api")
    limiter = LoginLimiter()
    # X-Forwarded-For can be made up by anyone in the house network. The real sender gets a limit of its own, wider
    # because behind a reverse proxy everybody shares it.
    peers = LoginLimiter(attempts=20)
    sockets: dict[WebSocket, str | None] = {}

    async def close_ended_sessions() -> None:
        """After a logout or a new password: the open live channels of those sessions end too."""
        for ws, token in list(sockets.items()):
            if not house.auth.session_valid(token):
                sockets.pop(ws, None)
                try:
                    await ws.close(code=1008)
                except RuntimeError:
                    pass

    def require(request: Request) -> None:
        if not house.auth.session_valid(request.cookies.get(SESSION_COOKIE)):
            raise HTTPException(status_code=401, detail="Anmeldung erforderlich")

    def ip_of(request: Request) -> str:
        return getattr(request.state, "client_ip", None) or (request.client.host if request.client else "")

    def set_cookie(response: Response, token: str) -> None:
        response.set_cookie(
            SESSION_COOKIE,
            token,
            max_age=SESSION_TTL,
            httponly=True,
            secure=not house.config.insecure_cookies,
            samesite="strict",
            path="/",
        )

    auth = [Depends(require)]

    # ----------------------------------------------------------------- agenda
    @router.get("/agenda", dependencies=auth)
    async def agenda() -> dict:
        planned = [{"id": t["id"], "due_at": t["due_at"], "label": t["label"], "kind": t["kind"],
                    "area": area.name if (area := house.areas.get(t["bereich_id"])) else ""} for t in house.timers.list()]
        return {"rules": house.agenda.public(), "timers": planned}

    @router.post("/agenda", dependencies=auth)
    async def new_rule(body: SentenceBody) -> dict:
        """A standing order typed as a sentence. The same words as by voice, and the same checks."""
        area = house.areas.get(body.area) if body.area else next(iter(house.areas.list()), None)
        if area is None:
            raise HTTPException(400, "Erst einen Bereich anlegen.")
        count = lambda: len(house.agenda.list()) + len(house.timers.list())  # noqa: E731
        before = count()
        turn = Turn(area=area, lang="de", text=body.text)
        reply = await house.orders.handle(turn)
        if turn.pending is not None:
            # There is nobody to answer the question here.
            return {"reply": "Zum Löschen bitte die Schaltflächen in der Liste darunter benutzen.", "created": False}
        if reply is None:
            planned = house.coordinator._schedule(area, body.text, "de", None, "")
            reply = planned[0] if planned else None
        if reply is None:
            raise HTTPException(400, "Das habe ich nicht verstanden. Nennen Sie Zeitpunkt oder Bedingung, Gerät und Aktion.")
        return {"reply": reply, "created": count() > before}

    @router.put("/agenda/{rule_id}", dependencies=auth)
    async def switch_rule(rule_id: str, body: EnabledBody) -> dict:
        if house.agenda.get(rule_id) is None:
            raise HTTPException(404, "Ablauf nicht gefunden")
        house.agenda.set_enabled(rule_id, body.enabled)
        return {"ok": True}

    @router.delete("/agenda/{rule_id}", dependencies=auth)
    async def delete_rule(rule_id: str) -> dict:
        if not house.agenda.remove(rule_id) and not house.timers.cancel(bereich_id=None, timer_id=rule_id):
            raise HTTPException(404, "Ablauf nicht gefunden")
        return {"ok": True}

    @router.get("/lists", dependencies=auth)
    async def lists() -> dict:
        return {"lists": [{"name": name, "items": house.lists.items(name)} for name in house.lists.names()]}

    @router.post("/lists", dependencies=auth)
    async def add_to_list(body: ListBody) -> dict:
        added, known = house.lists.add(list_name(body.list), [body.text])
        if not added and not known:
            raise HTTPException(400, "Der Eintrag ist leer oder die Liste ist voll.")
        house.events.publish({"type": "lists"})
        return {"added": added}

    @router.delete("/lists/{item_id}", dependencies=auth)
    async def remove_from_list(item_id: int) -> dict:
        if not house.lists.remove(item_id):
            raise HTTPException(404, "Eintrag nicht gefunden")
        house.events.publish({"type": "lists"})
        return {"ok": True}

    # ------------------------------------------------------------------ notes
    @router.get("/notes", dependencies=auth)
    async def notes() -> dict:
        """Line by line, as Jarvis stores them: the household first, then everybody."""
        lines = lambda text: [line.strip() for line in text.splitlines() if line.strip()]  # noqa: E731
        return {"notes": [{"person": None, "name": "Haushalt", "items": lines(house.settings.get("house.notes"))},
                          *({"person": p["id"], "name": p["name"], "items": lines(p["notes"])} for p in house.people.list())]}

    @router.post("/notes", dependencies=auth)
    async def add_note(body: NoteBody) -> dict:
        text = " ".join(body.text.split())
        if not text:
            raise HTTPException(400, "Die Notiz ist leer.")
        if len(text) > 300:
            raise HTTPException(400, "Eine Notiz hat höchstens 300 Zeichen.")
        if body.person and house.people.get(body.person) is None:
            raise HTTPException(404, "Person nicht gefunden")
        area = next(iter(house.areas.list()), Area("", "", None, None))
        turn = Turn(area=area, lang="de", text=text, person_id=body.person)
        if not house.household.remember(turn, text, personal=bool(body.person)):
            raise HTTPException(400, "Das Notizbuch ist voll. Erst eine alte Notiz löschen.")
        house.events.publish({"type": "notes"})
        return {"ok": True}

    @router.delete("/notes", dependencies=auth)
    async def remove_note(body: NoteBody) -> dict:
        person = house.people.get(body.person) if body.person else None
        if body.person and person is None:
            raise HTTPException(404, "Person nicht gefunden")
        old = person["notes"] if person else house.settings.get("house.notes")
        rest = [line for line in old.splitlines() if line.strip() != body.text.strip()]
        if len(rest) == len(old.splitlines()):
            raise HTTPException(404, "Notiz nicht gefunden")
        if person:
            house.people.update(person["id"], person["name"], person["anrede"], "\n".join(rest))
        else:
            house.settings.update({"house.notes": "\n".join(rest)})
        house.events.publish({"type": "notes"})
        return {"ok": True}

    # -------------------------------------------------------- what can I say?
    @router.get("/examples", dependencies=auth)
    async def example_sentences() -> dict:
        return {"topics": examples.for_house(house)}

    @router.post("/understand", dependencies=auth)
    async def understand(body: SentenceBody) -> dict:
        """How Jarvis would understand a sentence. Works on a copy of the house: nothing is switched or stored."""
        if not body.text.strip():
            raise HTTPException(400, "Erst einen Satz eingeben.")
        area = house.areas.get(body.area) if body.area else next(iter(house.areas.list()), None)
        try:
            return await tryout.understand(house, body.text.strip(), area)
        except (OSError, sqlite3.Error) as exc:
            log.warning("tryout failed: %s", exc)
            raise HTTPException(503, "Ausprobieren ist gerade nicht möglich: kein Platz im Zwischenspeicher.") from exc

    # ---------------------------------------------------------------- session
    @router.get("/session")
    async def session(request: Request, response: Response) -> dict:
        token = request.cookies.get(SESSION_COOKIE)
        valid = house.auth.session_valid(token)
        if valid:
            set_cookie(response, token)  # Lives on with every visit, like the session itself.
            house.certs.observe(request.headers.get("host"))
        return {
            "authenticated": valid,
            "setup_required": not house.auth.has_password(),
            "version": __version__,
            "https_port": house.config.https_port or None,
            "persona": persona.active(),
        }

    @router.post("/setup")
    async def setup(body: PasswordBody, request: Request) -> Response:
        if house.auth.has_password():
            raise HTTPException(409, "Passwort ist schon gesetzt")
        try:
            house.auth.set_password(body.password)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        response = JSONResponse({"ok": True})
        set_cookie(response, house.auth.create_session(ip_of(request)))
        house.events.log("security", "Oberflächen-Passwort gesetzt")
        return response

    @router.post("/login")
    async def login(body: PasswordBody, request: Request) -> Response:
        ip = ip_of(request)
        peer = request.client.host if request.client else ""
        if limiter.blocked(ip) or peers.blocked(peer):
            raise HTTPException(429, "Zu viele Versuche. Bitte fünf Minuten warten.")
        # Counted before the slow check, or a burst of requests would all pass while the first one is still being checked.
        limiter.fail(ip)
        peers.fail(peer)
        if not await asyncio.to_thread(house.auth.check_password, body.password):
            await asyncio.sleep(0.8)
            house.events.log("security", "Fehlgeschlagene Anmeldung", ip)
            raise HTTPException(401, "Passwort falsch")
        limiter.reset(ip)
        peers.undo(peer)
        house.certs.observe(request.headers.get("host"))
        response = JSONResponse({"ok": True})
        set_cookie(response, house.auth.create_session(ip))
        return response

    @router.post("/logout")
    async def logout(request: Request) -> Response:
        house.auth.end_session(request.cookies.get(SESSION_COOKIE))
        await close_ended_sessions()
        response = JSONResponse({"ok": True})
        response.delete_cookie(
            SESSION_COOKIE,
            path="/",
            httponly=True,
            secure=not house.config.insecure_cookies,
            samesite="strict",
        )
        return response

    @router.post("/password", dependencies=auth)
    async def change_password(body: ChangePasswordBody, request: Request) -> Response:
        ip = ip_of(request)
        if limiter.blocked(ip):
            raise HTTPException(429, "Zu viele Versuche. Bitte fünf Minuten warten.")
        limiter.fail(ip)
        if not await asyncio.to_thread(house.auth.check_password, body.current):
            raise HTTPException(401, "Aktuelles Passwort falsch")
        limiter.reset(ip)
        try:
            house.auth.set_password(body.password)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        await close_ended_sessions()
        house.events.log("security", "Oberflächen-Passwort geändert", ip_of(request))
        response = JSONResponse({"ok": True})
        set_cookie(response, house.auth.create_session(ip_of(request)))
        return response

    # --------------------------------------------------------------- overview
    def status() -> dict:
        mics = list(house.mics.mics.values())
        online = sum(1 for m in mics if m.connected)
        counts = house.catalog.counts(house.miniserver.state)
        audio_total = max(1, len(house.audioserver.clients))
        reachable_total = len(mics) + 1 + audio_total
        reachable = online + int(house.miniserver.connected) + house.audioserver.connected_count
        return {
            "persona": persona.active(),
            "gemini": {
                "configured": house.secrets.has("gemini.api_key"),
                "model": house.settings.get("gemini.model"),
                "error": house.brain.last_error,
                "latency_ms": house.brain.last_latency_ms,
                "fallback": house.brain.fallback_model(),
                "last_model": house.brain.last_model,
                "blocks": house.brain.quota.public(house.settings.tz),
            },
            "mics": {"online": online, "total": len(mics)},
            "loxone": {
                "status": house.miniserver.status,
                "error": house.miniserver.error,
                "name": house.miniserver.structure.ms_name,
            },
            "audioserver": {
                "status": house.audioserver.status,
                "error": house.audioserver.error,
                "servers": house.audioserver.servers(),
            },
            "counts": counts,
            "reachable_pct": int(round(100 * reachable / reachable_total)) if reachable_total else 0,
            "listening": online > 0,
            "response_ms": house.coordinator.average_latency,
            "phases": {area_id: s.phase.value for area_id, s in house.coordinator.sessions.items()},
        }

    @router.get("/overview", dependencies=auth)
    async def overview() -> dict:
        return {
            "status": status(),
            "usage": {**house.usage.current(), "today": house.brain.quota.requests_today()},
            "events": house.events.recent(25),
            "last": house.coordinator.last,
            "timezone": house.settings.get("house.timezone"),
            "notes": house.settings.get("house.notes"),
            "default_anrede": house.settings.get("house.default_anrede"),
            "location": {
                "label": house.settings.get("house.location"),
                "lat": house.settings.get("house.lat"),
                "lon": house.settings.get("house.lon"),
                "suggestion": house.miniserver.structure.location,
            },
        }

    @router.post("/location/search", dependencies=auth)
    async def location_search(body: LocationQuery) -> dict:
        try:
            return {"results": await location.search(body.query)}
        except location.LocationError as exc:
            raise HTTPException(502, str(exc)) from exc

    @router.post("/location/reverse", dependencies=auth)
    async def location_reverse(body: Coordinates) -> dict:
        try:
            label = await location.reverse(body.lat, body.lon)
        except location.LocationError:
            label = f"{body.lat:.5f}, {body.lon:.5f}"
        return {"label": label, "lat": round(body.lat, 5), "lon": round(body.lon, 5)}

    # --------------------------------------------------------------- settings
    @router.get("/settings", dependencies=auth)
    async def get_settings() -> dict:
        return {
            "values": house.settings.all(),
            "secrets": {key: house.secrets.has(key) for key in sorted(SECRET_KEYS)},
        }

    @router.put("/settings", dependencies=auth)
    async def put_settings(body: SettingsBody) -> dict:
        try:
            changed = house.settings.update(body.values)
        except SettingsError as exc:
            return JSONResponse({"error": "Ungültige Eingabe", "fields": exc.errors}, status_code=400)
        return {"ok": True, "values": changed}

    @router.put("/secrets", dependencies=auth)
    async def put_secret(body: SecretBody) -> dict:
        if body.key not in SECRET_KEYS:
            raise HTTPException(400, "unbekannter Schlüssel")
        house.secrets.set(body.key, body.value.strip())
        house.secret_changed(body.key)
        house.events.log("security", f"Zugang {body.key} {'gesetzt' if body.value else 'gelöscht'}")
        return {"ok": True, "set": house.secrets.has(body.key)}

    @router.get("/update", dependencies=auth)
    async def update_state() -> dict:
        return house.updater.public()

    @router.post("/update/check", dependencies=auth)
    async def update_check() -> dict:
        if house.updater.ready:
            await house.updater.check()
        return house.updater.public()

    @router.post("/update/deploy", dependencies=auth)
    async def update_deploy() -> dict:
        try:
            await house.updater.deploy_now()
        except UpdateError as exc:
            raise HTTPException(409, str(exc)) from exc
        return house.updater.public()

    # --------------------------------------------------------------------- ai
    @router.get("/ai/models", dependencies=auth)
    async def models() -> dict:
        try:
            models = await house.brain.models()
            failed = house.brain.models_error
            if failed:
                models = list(dict.fromkeys([*models, *KNOWN_MODELS]))
            error = (f"Google nennt seine Modelle gerade nicht ({failed}). Zur Wahl stehen bekannte Namen, bitte danach "
                     "„Verbindung prüfen“.") if failed else ""
        except BrainUnavailable as exc:
            models, error = list(KNOWN_MODELS), str(exc)
        return {"models": models, "error": error, "current": house.settings.get("gemini.model"),
                "fallback": house.settings.get("gemini.fallback_model")}

    @router.post("/ai/test", dependencies=auth)
    async def ai_test() -> dict:
        try:
            return await house.brain.test()
        except BrainUnavailable as exc:
            return {"ok": False, "error": str(exc)}

    @router.get("/voices", dependencies=auth)
    async def voices() -> dict:
        try:
            items = await house.piper.voices()
        except Exception as exc:  # noqa: BLE001
            return {"voices": [], "error": str(exc)}
        return {"voices": items}


    @router.get("/phrases", dependencies=auth)
    async def phrases() -> dict:
        book = house.phrases
        prompt = house.settings.get("gemini.system_prompt")
        return {
            "examples": book.examples("de"),
            "generated_at": book.generated_at,
            "current": book.current_for(prompt),
        }

    @router.post("/phrases/refresh", dependencies=auth)
    async def phrases_refresh() -> dict:
        if not house.secrets.has("gemini.api_key"):
            raise HTTPException(400, "Erst einen Gemini-Schlüssel setzen")
        if not await house.refresh_phrases(force=True):
            raise HTTPException(502, house.brain.last_error or "Gemini hat keine brauchbaren Sätze geliefert")
        return await phrases()

    @router.post("/tts/preview", dependencies=auth)
    async def preview(body: PreviewBody) -> Response:
        lang = "en" if body.lang == "en" else "de"
        text = body.text or (
            "Guten Abend. Alle Systeme sind bereit." if lang == "de" else "Good evening. All systems are ready."
        )
        try:
            audio = await house.piper.synthesize(text, lang, voice=body.voice)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(502, str(exc)) from exc
        return Response(audio, media_type="audio/wav")

    # ----------------------------------------------------------------- people
    @router.get("/people", dependencies=auth)
    async def people() -> dict:
        return {"people": house.people.list(), "sentences": [persona.named(s) for s in ENROLL_SENTENCES]}

    @router.post("/people", dependencies=auth)
    async def create_person(body: PersonBody) -> dict:
        try:
            return house.people.create(body.name, body.anrede, body.notes)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @router.put("/people/{person_id}", dependencies=auth)
    async def update_person(person_id: str, body: PersonBody) -> dict:
        try:
            person = house.people.update(person_id, body.name, body.anrede, body.notes)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        if person is None:
            raise HTTPException(404, "unbekannt")
        return person

    @router.delete("/people/{person_id}", dependencies=auth)
    async def delete_person(person_id: str) -> dict:
        house.people.delete(person_id)
        return {"ok": True}

    @router.delete("/people/{person_id}/voice", dependencies=auth)
    async def delete_voice(person_id: str) -> dict:
        house.people.set_voice(person_id, None)
        return {"ok": True}

    @router.post("/people/{person_id}/enroll", dependencies=auth)
    async def enroll(person_id: str, body: EnrollBody) -> dict:
        try:
            await house.coordinator.start_enroll(person_id, body.mic_id)
        except KeyError as exc:
            raise HTTPException(404, "Person unbekannt") from exc
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"ok": True, "sentences": [persona.named(s) for s in ENROLL_SENTENCES]}

    @router.post("/people/enroll/cancel", dependencies=auth)
    async def enroll_cancel(body: EnrollBody) -> dict:
        house.coordinator.cancel_enroll(body.mic_id)
        return {"ok": True}

    # ------------------------------------------------------------------ areas
    @router.get("/areas", dependencies=auth)
    async def areas() -> dict:
        return {"areas": [a.public() for a in house.areas.list()]}

    @router.post("/areas", dependencies=auth)
    async def create_area(body: AreaBody) -> dict:
        try:
            return house.areas.create(body.name or "").public()
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @router.put("/areas/{area_id}", dependencies=auth)
    async def update_area(area_id: str, body: AreaBody) -> dict:
        fields = body.model_dump(exclude_unset=True)
        if fields.get("main_light"):
            entry = house.catalog.get(fields["main_light"])
            if entry is None or entry.group != "light":
                raise HTTPException(400, "Hauptlicht muss ein Lichtbaustein sein")
        if fields.get("zone_uuid") and fields["zone_uuid"] not in {z["uuid"] for z in house.catalog.zones()}:
            raise HTTPException(400, "Audio-Zone unbekannt")
        try:
            return house.areas.update(area_id, **fields).public()
        except KeyError as exc:
            raise HTTPException(404, "Bereich unbekannt") from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @router.delete("/areas/{area_id}", dependencies=auth)
    async def delete_area(area_id: str) -> dict:
        house.areas.delete(area_id)
        for mic in house.mics.mics.values():
            if mic.area_id == area_id:
                mic.area_id = None
        return {"ok": True}


    @router.post("/announce/test", dependencies=auth)
    async def announce_test(body: AnnounceBody) -> dict:
        area = house.areas.get(body.area_id)
        if area is None:
            raise HTTPException(404, "Bereich unbekannt")
        lang = "en" if body.lang == "en" else "de"
        text = body.text or (f"Testansage. Hier spricht {persona.name()}." if lang == "de" else f"Test announcement. {persona.name()} here.")
        ok = await house.speech.say(text, lang, [area])
        return {"ok": ok, "error": None if ok else (house.audioserver.error or "siehe Aktivität")}

    # ------------------------------------------------------------------- mics
    @router.get("/mics", dependencies=auth)
    async def mics() -> dict:
        firmware = house.firmware_info()
        return {
            "mics": [m.public() for m in house.mics.mics.values()],
            "recommendation": RECOMMENDATION,
            "firmware": firmware,
            "device_url": house.device_url(),
        }

    @router.put("/mics/{mic_id}", dependencies=auth)
    async def update_mic(mic_id: str, body: MicBody) -> dict:
        if mic_id not in house.mics.mics:
            raise HTTPException(404, "Mikrofon unbekannt")
        fields = body.model_dump(exclude_unset=True)
        try:
            mic = house.mics.update(
                mic_id,
                label=fields.get("name"),
                area_id=fields["area_id"] if "area_id" in fields else False,
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return mic.public()

    @router.delete("/mics/{mic_id}", dependencies=auth)
    async def delete_mic(mic_id: str) -> dict:
        await house.mics.remove(mic_id)
        return {"ok": True}

    @router.post("/mics/update-all", dependencies=auth)
    async def update_all_firmware() -> dict:
        try:
            count = await house.mics.update_all()
        except (KeyError, RuntimeError) as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"ok": True, "count": count}

    @router.post("/mics/{mic_id}/update", dependencies=auth)
    async def update_firmware(mic_id: str) -> dict:
        try:
            await house.mics.update_firmware(mic_id)
        except (KeyError, RuntimeError) as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"ok": True}

    def pair_payload() -> dict:
        """WiFi for Improv. Only handed to a logged-in browser or a fresh pair ticket."""
        return {
            "wifi_ssid": house.settings.get("mics.wifi_ssid"),
            "wifi_password": house.secrets.get("mics.wifi_password") or "",
            "device_url": house.device_url(),
            "firmware": house.firmware_info(),
        }

    async def pair_board(body: PairBody) -> dict:
        from .security import is_trusted

        if not is_trusted(body.ip, house.config.trusted_networks):
            raise HTTPException(400, "Das Board muss eine Adresse im Hausnetz haben")
        try:
            mic = await house.mics.pair(body.ip, body.name)
        except PairError as exc:
            raise HTTPException(409, str(exc)) from exc
        return mic.public()

    tickets: dict[str, float] = {}

    def issue_ticket() -> str:
        now = time.monotonic()
        for key, expires in list(tickets.items()):
            if expires < now:
                tickets.pop(key, None)
        token = new_token(18)
        tickets[token] = now + 600
        return token

    def ticket_ok(token: str) -> None:
        if tickets.get(token, 0) < time.monotonic():
            tickets.pop(token, None)
            raise HTTPException(401, "Pair-Programm abgelaufen. In der Oberfläche erneut laden.")

    @router.get("/mics/pair", dependencies=auth)
    async def pair_info() -> dict:
        return pair_payload()

    @router.post("/mics/pair", dependencies=auth)
    async def pair(body: PairBody) -> dict:
        return await pair_board(body)

    @router.get("/mics/pair/helper", dependencies=auth)
    async def pair_helper(request: Request) -> Response:
        """Script that opens localhost so USB pairing works on http://<IP>."""
        token = issue_ticket()
        origin = f"{request.url.scheme}://{request.headers.get('host', request.url.netloc)}"
        template = (Path(__file__).parent / "static" / "pair" / "jarvis-pair.py").read_text(encoding="utf-8")
        script = template.replace("__JARVIS_URL__", origin).replace("__JARVIS_TOKEN__", token)
        return Response(
            script,
            media_type="text/x-python; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="jarvis-pair.py"'},
        )

    @router.get("/mics/pair/helper/{token}")
    async def pair_helper_info(token: str) -> dict:
        ticket_ok(token)
        return pair_payload()

    @router.post("/mics/pair/helper/{token}")
    async def pair_helper_finish(token: str, body: PairBody) -> dict:
        ticket_ok(token)
        mic = await pair_board(body)
        tickets.pop(token, None)
        return mic

    # ----------------------------------------------------------------- loxone
    @router.get("/loxone", dependencies=auth)
    async def loxone() -> dict:
        ms = house.miniserver
        mcp = house.mcp
        return {
            "status": ms.status,
            "error": ms.error,
            "host": house.settings.get("loxone.host"),
            "user": house.settings.get("loxone.user"),
            "tls": house.settings.get("loxone.tls"),
            "name": ms.structure.ms_name,
            "datapoints": len(ms.values) + len(ms.texts),
            "last_sync": ms.last_sync,
            "rights": ms.token_rights,
            "counts": house.catalog.counts(ms.state),
            "audioserver": {
                "status": house.audioserver.status,
                "error": house.audioserver.error,
                "host": ", ".join(house.audioserver.hosts()) or None,
                "servers": house.audioserver.servers(),
            },
            "mcp": {"url": house.settings.get("mcp.url"), "error": mcp.last_error},
            "last": house.coordinator.last,
            "switches": list(house.coordinator.switches),
        }

    @router.get("/loxone/structure", dependencies=auth)
    async def loxone_structure() -> Response:
        raw = house.miniserver.raw_structure
        if raw is None:
            raise HTTPException(404, "Noch keine Struktur vom Miniserver geladen")
        return Response(
            json.dumps(sanitize_structure(raw), ensure_ascii=False, indent=1),
            media_type="application/json",
            headers={"Content-Disposition": 'attachment; filename="jarvis-loxone-struktur.json"'},
        )

    @router.post("/loxone/reconnect", dependencies=auth)
    async def loxone_reconnect() -> dict:
        house.miniserver.forget_token()
        house.miniserver.reconnect()
        house.audioserver.reconnect()
        return {"ok": True}

    @router.get("/voice/sample", dependencies=auth)
    async def sample_status() -> dict:
        return house.sample.status()

    @router.post("/voice/sample", dependencies=auth)
    async def arm_sample(body: SampleBody) -> dict:
        if body.source not in {"esp", "browser"} or not house.areas.get(body.area):
            raise HTTPException(400, "Bereich und gültige Quelle auswählen")
        house.sample.arm(body.area, body.source)
        return house.sample.status()

    @router.delete("/voice/sample", dependencies=auth)
    async def clear_sample() -> dict:
        house.sample.clear()
        return house.sample.status()

    @router.get("/voice/sample.wav", dependencies=auth)
    async def read_sample() -> Response:
        if not house.sample.status()["available"]:
            raise HTTPException(404, "Keine Diagnoseaufnahme vorhanden")
        return Response(house.sample.audio, media_type="audio/wav", headers={"Cache-Control": "no-store"})

    @router.get("/voice/traces", dependencies=auth)
    async def voice_traces(before: float | None = None, limit: int = 512) -> dict:
        limit = max(1, min(2000, limit))
        upper = time.time() + 1 if before is None else before
        days = house.settings.get("log.retention_days")
        lower = time.time() - days * 86400
        rows = await asyncio.to_thread(house.db.all,
            "SELECT id,data FROM voice_traces WHERE ts >= ? AND ts < ? ORDER BY ts DESC LIMIT ?", (lower, upper, limit))
        items = {row["id"]: json.loads(row["data"]) for row in rows}
        items.update({t.id: t.public() for t in house.coordinator.traces if lower <= t.timestamp < upper})
        page = sorted(items.values(), key=lambda t: t["time"], reverse=True)[:limit]
        return {"retention_days": days, "traces": page, "before": page[-1]["time"] if len(page) == limit else None}

    @router.get("/logs", dependencies=auth)
    async def voice_logs(limit: int = 300, kind: str | None = None) -> dict:
        entries = await asyncio.to_thread(house.voicelog.list, limit, kind)
        summary = await asyncio.to_thread(house.voicelog.summary)
        summary["retention_days"] = house.settings.get("log.retention_days")
        everything = await asyncio.to_thread(house.voicelog.list, voicelog.MAX_TURNS + voicelog.MAX_DROPS)
        areas = {area.name: area.id for area in house.areas.list()}
        failing = [{**item, "area_id": areas.get(item["area"])} for item in voicelog.trouble(everything)]
        return {"entries": entries, "summary": summary, "trouble": failing}

    @router.delete("/logs", dependencies=auth)
    async def clear_voice_logs() -> dict:
        removed = await asyncio.to_thread(house.voicelog.clear)
        house.events.log("security", "Sprachlog geleert", f"{removed} Einträge")
        return {"removed": removed}

    @router.get("/loxone/controls", dependencies=auth)
    async def controls() -> dict:
        state = house.miniserver.state
        items = []
        for entry in house.catalog.entries():
            data = entry.public()
            data["state"] = house.catalog.describe_state(entry, state)
            device = house.catalog.structure.controls.get(entry.uuid)
            data["operation_details"] = house.catalog.extras(entry, state)
            data["available_states"] = sorted(device.states) if device else []
            data["parameters"] = {k: v for k, v in (device.details if device else {}).items()
                                  if k in {"min", "max", "step", "format", "unit", "minPower", "maxPower"}}
            if entry.type == "CarCharger":
                data["charge_limit_kw"] = {key: state(entry.uuid, key) for key in ("minLimit", "maxLimit")}
            items.append(data)
        return {"controls": items}

    @router.put("/loxone/controls/{short_id}", dependencies=auth)
    async def update_control(short_id: str, body: ControlBody) -> dict:
        try:
            entry = house.catalog.update(short_id, **body.model_dump(exclude_unset=True))
        except KeyError as exc:
            raise HTTPException(404, "Baustein unbekannt") from exc
        except ActionError as exc:
            raise HTTPException(400, str(exc)) from exc
        return entry.public()

    @router.post("/loxone/controls/bulk", dependencies=auth)
    async def bulk(body: BulkBody) -> dict:
        changed = 0
        for entry in house.catalog.entries():
            if entry.group == body.group and not entry.secured and entry.allowed != body.allowed:
                house.catalog.update(entry.short_id, allowed=body.allowed)
                changed += 1
        return {"changed": changed}

    @router.get("/loxone/zones", dependencies=auth)
    async def zones() -> dict:
        return {
            "zones": house.catalog.zones(),
            "rooms": house.catalog.rooms(),
            "lights": [
                {"id": e.short_id, "name": e.name, "room": e.room}
                for e in house.catalog.entries()
                if e.group == "light"
            ],
        }

    @router.post("/mcp/test", dependencies=auth)
    async def mcp_test() -> dict:
        if not house.mcp.configured:
            return {"ok": False, "error": "Keine Adresse eingetragen"}
        try:
            return await house.mcp.test()
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:200]}

    @router.post("/audioserver/test", dependencies=auth)
    async def audioserver_test() -> dict:
        servers = await house.audioserver.test(timeout=6)
        if not servers:
            return {"ok": False, "servers": [], "error": "Kein Audioserver gefunden"}
        failed = [s for s in servers if not s["ok"]]
        return {
            "ok": not failed,
            "servers": servers,
            "host": ", ".join(s["host"] for s in servers),
            "error": "; ".join(f"{s['name']}: {s['error']}" for s in failed) or None,
        }

    # ------------------------------------------------------------------- live
    def ws_allowed(ws: WebSocket) -> bool:
        session = ws.cookies.get(SESSION_COOKIE)
        shown = ws.query_params.get("ticket", "")
        if not own_page(ws.headers) and not (session and hmac.compare_digest(shown.encode(), live_ticket(session).encode())):
            log.warning("live channel refused: page %r, Host %r, X-Forwarded-Host %r", ws.headers.get("origin"),
                        ws.headers.get("host"), ws.headers.get("x-forwarded-host"))
            return False
        return house.auth.session_valid(session)

    @router.get("/live/ticket", dependencies=auth)
    async def ticket(request: Request) -> dict:
        return {"ticket": live_ticket(request.cookies.get(SESSION_COOKIE))}

    async def end_voice(session: LiveSession, worker: asyncio.Task) -> None:
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
        await session.cancel_turns()
        house.live_sessions.discard(session)

    # Speaking without a WebSocket: sound and commands come in by POST, what Jarvis says is fetched by waiting requests.
    voices: dict[str, VoiceLine] = {}

    async def watch_voice(key: str, line: VoiceLine) -> None:
        """A closed tab says nothing. It must not stay the room's loudspeaker."""
        try:
            while time.monotonic() - line.seen < VOICE_FORGET_S and house.auth.session_valid(line.cookie):
                await asyncio.sleep(1)
        finally:
            voices.pop(key, None)
            await end_voice(line.session, line.worker)

    def voice_line(request: Request, key: str) -> VoiceLine:
        line = voices.get(key)
        if line is None or line.cookie != request.cookies.get(SESSION_COOKIE):
            raise HTTPException(404, "Diese Sprachverbindung ist beendet")
        line.seen = max(line.seen, time.monotonic())
        return line

    @router.post("/live/voice", dependencies=auth)
    async def voice_open(request: Request) -> dict:
        if len(voices) >= VOICE_MAX:
            raise HTTPException(429, "Zu viele Geräte sprechen gleichzeitig")
        outbox: asyncio.Queue[dict] = asyncio.Queue()
        session = LiveSession(house, outbox.put)
        house.live_sessions.add(session)
        worker = asyncio.create_task(session.run(), name="live-voice")
        key, line = new_token(), VoiceLine(session, worker, outbox, request.cookies.get(SESSION_COOKIE), time.monotonic())
        voices[key] = line
        line.watch = asyncio.create_task(watch_voice(key, line), name="live-voice-watch")
        return {"id": key}

    @router.post("/live/voice/{key}", dependencies=auth)
    async def voice_in(request: Request, key: str) -> dict:
        line = voice_line(request, key)
        data = await request.body()
        if request.headers.get("content-type", "").startswith("application/json"):
            try:
                command = json.loads(data)
            except (ValueError, RecursionError) as exc:
                raise HTTPException(400, "Nachricht unlesbar") from exc
            if isinstance(command, dict) and command.get("type") == "bye":
                line.watch.cancel()
            elif isinstance(command, dict):
                await line.session.command(command)
        elif data:
            line.session.feed(data)
        return {"ok": True}

    @router.get("/live/voice/{key}", dependencies=auth)
    async def voice_out(request: Request, key: str) -> dict:
        line = voice_line(request, key)
        messages = []
        try:
            messages.append(await asyncio.wait_for(line.outbox.get(), timeout=VOICE_WAIT_S))
        except asyncio.TimeoutError:
            pass
        while not line.outbox.empty():
            messages.append(line.outbox.get_nowait())
        return {"messages": messages}

    # For browsers behind a proxy that lets no WebSocket through: the same messages, fetched by ordinary requests.
    polls: dict[str, Poll] = {}

    def end_poll(key: str) -> None:
        if (poll := polls.pop(key, None)) is not None:
            house.events.unsubscribe(poll.queue)

    @router.get("/live/poll", dependencies=auth)
    async def live_poll(request: Request, id: str = "") -> dict:
        now = time.monotonic()
        for key in [key for key, poll in polls.items() if now - poll.seen > POLL_FORGET_S]:
            end_poll(key)
        session = request.cookies.get(SESSION_COOKIE)
        poll = polls.get(id)
        if poll is None or poll.session != session:
            while len(polls) >= POLL_MAX:
                end_poll(min(polls, key=lambda key: polls[key].seen))
            id = new_token()
            polls[id] = Poll(house.events.subscribe(), session, now)
            return {"id": id, "messages": [{"type": "hello", "status": status(), "ts": time.time()}]}
        poll.seen = now + POLL_WAIT_S
        try:
            messages = [await asyncio.wait_for(poll.queue.get(), timeout=POLL_WAIT_S)]
        except asyncio.TimeoutError:
            messages = [{"type": "status", "status": status()}]
        while not poll.queue.empty():
            messages.append(poll.queue.get_nowait())
        poll.seen = time.monotonic()
        if any(message is OVERFLOW for message in messages):
            end_poll(id)
            return {"id": "", "messages": []}  # The next question starts over with a fresh state.
        return {"id": id, "messages": messages}

    @router.websocket("/live/voice")
    async def live_voice(ws: WebSocket) -> None:
        if not ws_allowed(ws):
            await ws.close(code=1008)
            return
        await ws.accept()
        sockets[ws] = ws.cookies.get(SESSION_COOKIE)
        session = LiveSession(house, ws.send_json)
        house.live_sessions.add(session)
        worker = asyncio.create_task(session.run(), name="live-voice")
        failed_at = -60.0
        try:
            while True:
                message = await ws.receive()
                if message["type"] == "websocket.disconnect":
                    break
                # One broken message or one failing moment of the recognition must not cost the tablet its channel.
                try:
                    if message.get("bytes"):
                        session.feed(message["bytes"])
                    elif message.get("text"):
                        data = json.loads(message["text"])
                        if isinstance(data, dict):
                            await session.command(data)
                except WebSocketDisconnect:
                    break
                except (ValueError, RecursionError):
                    log.debug("unreadable message on the live channel")
                except Exception:  # noqa: BLE001
                    if time.monotonic() - failed_at > 60:  # Fifty packets a second would fill the log.
                        failed_at = time.monotonic()
                        log.exception("live audio or command failed")
                    if ws.application_state is not WebSocketState.CONNECTED:
                        break
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            sockets.pop(ws, None)
            await end_voice(session, worker)

    @router.websocket("/live")
    async def live(ws: WebSocket) -> None:
        if not ws_allowed(ws):
            await ws.close(code=1008)
            return
        await ws.accept()
        sockets[ws] = ws.cookies.get(SESSION_COOKIE)
        queue = house.events.subscribe()
        checked = time.monotonic()
        try:
            await ws.send_json({"type": "hello", "status": status(), "ts": time.time()})
            while True:
                try:
                    message = await asyncio.wait_for(queue.get(), timeout=20)
                except asyncio.TimeoutError:
                    message = {"type": "status", "status": status()}
                if message is OVERFLOW:
                    await ws.close(code=1013)
                    break
                if time.monotonic() - checked > 60:
                    checked = time.monotonic()
                    await close_ended_sessions()  # Also those that simply ran out.
                    if ws not in sockets:
                        break
                await ws.send_json(message)
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            sockets.pop(ws, None)
            house.events.unsubscribe(queue)

    return router
