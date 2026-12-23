"""What the interface gets when a request fails: one plain German sentence, never a stack trace or the input itself."""

from __future__ import annotations

import logging
import sqlite3

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

log = logging.getLogger(__name__)

FIELD_NAMES = {
    "text": "Text", "area": "Bereich", "area_id": "Bereich", "list": "Liste", "password": "Passwort", "current": "Aktuelles Passwort",
    "name": "Name", "notes": "Notizen", "anrede": "Anrede", "query": "Suche", "lat": "Breitengrad", "lon": "Längengrad", "ip": "Adresse",
    "key": "Schlüssel", "value": "Wert", "values": "Einstellungen", "aliases": "Sprechweisen", "voice_commands": "Eigene Sprachbefehle",
    "voice_feedback": "Rückmeldung", "mic_id": "Mikrofon", "rooms": "Räume", "allowed": "Freigabe", "critical": "Ja nötig",
    "enabled": "Aktiv", "source": "Mikrofonquelle", "group": "Gruppe", "voice": "Stimme", "lang": "Sprache", "limit": "Anzahl", "before": "Zeitpunkt",
}
HTTP_TEXT = {
    400: "Eingabe ungültig", 403: "Anfrage abgelehnt", 404: "Nicht gefunden", 405: "Diese Aktion gibt es hier nicht",
    413: "Die Anfrage ist zu groß", 429: "Zu viele Anfragen, bitte kurz warten",
}
UNREADABLE = "Die Eingabe enthält Zeichen, die sich nicht speichern lassen"


def _why(error: dict) -> str:
    kind, ctx = str(error.get("type") or ""), error.get("ctx") or {}
    if kind == "missing":
        return "fehlt"
    if kind == "string_too_long":
        return f"höchstens {ctx.get('max_length')} Zeichen"
    if kind == "string_too_short":
        return f"mindestens {ctx.get('min_length')} Zeichen"
    if kind == "string_unicode":
        return "enthält ungültige Zeichen"
    if kind.startswith("string"):
        return "Text erwartet"
    if kind.startswith("bool"):
        return "Ja oder Nein erwartet"
    if kind in ("greater_than_equal", "greater_than"):
        return f"mindestens {ctx.get('ge', ctx.get('gt'))}"
    if kind in ("less_than_equal", "less_than"):
        return f"höchstens {ctx.get('le', ctx.get('lt'))}"
    if kind.startswith(("int", "float", "finite")):
        return "Zahl erwartet"
    if kind.startswith("list"):
        return "Liste erwartet"
    return "Format ungültig"


def explain(errors) -> str:
    """The first problems in words. The rejected input is not repeated: it may be a password."""
    said = []
    for error in errors:
        if error.get("type") == "json_invalid":
            return "Die Anfrage ist nicht lesbar"
        where = [str(part) for part in error.get("loc") or () if part not in ("body", "query", "path")]
        name = FIELD_NAMES.get(where[0], "Eingabe") if where else "Eingabe"
        text = f"{name}: {_why(error)}"
        if text not in said:
            said.append(text)
    return ", ".join(said[:3]) or HTTP_TEXT[400]


def storage_text(exc: sqlite3.Error) -> str:
    """Why the database refused, as something the household can act on."""
    name = getattr(exc, "sqlite_errorname", "") or ""
    if name.startswith("SQLITE_FULL"):
        return "Der Datenträger ist voll. Es wurde nichts gespeichert"
    if name.startswith(("SQLITE_READONLY", "SQLITE_CANTOPEN", "SQLITE_PERM")):
        return "Das Datenverzeichnis ist schreibgeschützt. Es wurde nichts gespeichert"
    if name.startswith(("SQLITE_CORRUPT", "SQLITE_NOTADB")):
        return "Die Datenbank ist beschädigt. Jarvis neu starten, dann wird die letzte Sicherung verwendet"
    if name.startswith(("SQLITE_BUSY", "SQLITE_LOCKED")):
        return "Die Datenbank ist gerade gesperrt. Bitte noch einmal versuchen"
    return "Das ließ sich nicht speichern. Der Grund steht im Protokoll des Servers"


def install(app: FastAPI) -> None:
    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse({"detail": explain(exc.errors())}, status_code=422)

    @app.exception_handler(HTTPException)
    async def refused(request: Request, exc: HTTPException) -> JSONResponse:
        # Starlette words its own refusals ("Not Found") in English.
        own = exc.detail if isinstance(exc.detail, str) and exc.detail not in ("Not Found", "Method Not Allowed") else ""
        if not own or own in ("Bad Request", "Too Many Requests", "There was an error parsing the body"):
            own = HTTP_TEXT.get(exc.status_code, f"Fehler {exc.status_code}")
        return JSONResponse({"detail": own}, status_code=exc.status_code, headers=getattr(exc, "headers", None))

    @app.exception_handler(UnicodeEncodeError)
    async def unreadable(request: Request, exc: UnicodeEncodeError) -> JSONResponse:
        return JSONResponse({"detail": UNREADABLE}, status_code=400)

    @app.exception_handler(OverflowError)
    async def too_big(request: Request, exc: OverflowError) -> JSONResponse:
        return JSONResponse({"detail": "Die Zahl ist zu groß"}, status_code=400)

    @app.exception_handler(sqlite3.Error)
    async def storage(request: Request, exc: sqlite3.Error) -> JSONResponse:
        log.error("%s %s: %s", request.method, request.url.path, exc)
        return JSONResponse({"detail": storage_text(exc)}, status_code=503)

    @app.exception_handler(Exception)
    async def failed(request: Request, exc: Exception) -> JSONResponse:
        return JSONResponse({"detail": "Das hat nicht geklappt. Der Grund steht im Protokoll des Servers"}, status_code=500)
