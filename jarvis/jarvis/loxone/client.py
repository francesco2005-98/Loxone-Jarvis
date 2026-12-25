"""Live connection to the Miniserver with a token for the non-admin user `jarvis`."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import sqlite3
import time

from ..voice.timing import active_switch, mark
import unicodedata
from collections import deque
from urllib.parse import unquote
from typing import Any, Callable

import aiohttp

from ..crypto import SecretStore
from ..events import EventBus
from ..settings import Settings
from . import protocol as p
from .catalog import Catalog
from .structure import Structure, parse

log = logging.getLogger(__name__)

TOKEN_KEY = "loxone.token"
REQUEST_TIMEOUT = 15.0
KEEPALIVE_SECONDS = 30.0
# The Miniserver answers a keepalive at once. Without any frame for this long the line is dead.
KEEPALIVE_ANSWER = 10.0
# A command is acknowledged within a fraction of a second. Someone is standing in the room and waiting for the answer.
COMMAND_TIMEOUT = 6.0
# The first state table follows the subscription at once. A command must not be built without the moods and levels in it.
FIRST_STATES_WAIT = 1.5
# Answers that really refuse the login. Everything else (a Miniserver that is still starting) is tried again soon.
REFUSED = {400, 401, 403, 404, 423, 477}
# Orders that name the wanted state. Sending one of them twice changes nothing.
_ABSOLUTE = re.compile(r"[Oo]n|[Oo]ff|play|pause|changeTo/\d+|hsv\([\d.,]+\)|temp\([\d.,]+\)|manualPosition/\d+|manualLamelle/\d+|"
                       r"moveToPosition/\d+|setComfortTemperature/[\d.]+|setManualTemperature/[\d.]+|setOperatingMode/\d|volume/\d+")


class AuthError(RuntimeError):
    pass


class NotConnected(RuntimeError):
    pass


class NotSent(NotConnected):
    """The line was already gone: this command never left the house server and may be sent again."""


class _Waiting:
    """A request on the line, with what the Miniserver will name in its answer."""

    __slots__ = ("key", "future")

    def __init__(self, cmd: str, future: asyncio.Future):
        self.key = _echo(cmd)
        self.future = future


def _echo(cmd: str) -> str:
    """The part of a switching command its acknowledgement repeats ("dev/sps/io/<uuid>/on"), "" for all others."""
    _, found, rest = cmd.partition("sps/io/")
    return unquote(rest).casefold() if found else ""


class MiniserverClient:
    def __init__(self, settings: Settings, secrets: SecretStore, catalog: Catalog, events: EventBus):
        self.settings = settings
        self.secrets = secrets
        self.catalog = catalog
        self.events = events
        self.status = "nicht eingerichtet"
        self.error: str | None = None
        self.values: dict[str, float] = {}
        self.texts: dict[str, str] = {}
        self.received_at: dict[str, float] = {}
        self.structure = Structure()
        self.raw_structure: dict | None = None
        self.last_sync: float | None = None
        self.disconnected_at: float | None = None
        self.token_rights = 0
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._session: p.Session | None = None
        self._pending: deque[_Waiting] = deque()
        self._send_lock = asyncio.Lock()
        self._heard_at = 0.0
        self._task: asyncio.Task | None = None
        self._kick = asyncio.Event()
        self._listeners: list[Callable[[set[str]], None]] = []
        self._states_seen = asyncio.Event()

    # ------------------------------------------------------------ lifecycle
    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name="miniserver")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    def reconnect(self) -> None:
        self._kick.set()
        if self._ws is not None and not self._ws.closed:
            asyncio.create_task(self._ws.close())

    def on_states(self, listener: Callable[[set[str]], None]) -> None:
        self._listeners.append(listener)

    @property
    def connected(self) -> bool:
        return self.status == "verbunden" and not getattr(self._ws, "closed", False)

    def qualify_reading(self, reading: str, lang: str) -> str:
        if self.connected or self.disconnected_at is None:
            return reading
        seconds = max(0, int(time.time() - self.disconnected_at))
        if lang == "en":
            return f"Last known reading. Offline for {seconds} seconds. {reading}"
        size, one, many = next(u for u in ((86400, "einem Tag", "Tagen"), (3600, "einer Stunde", "Stunden"), (60, "einer Minute", "Minuten"), (1, "einer Sekunde", "Sekunden")) if seconds >= u[0] or u[0] == 1)
        count = seconds // size
        return f"Letzter bekannter Stand. Seit {one if count == 1 else f'{count} {many}'} ohne Verbindung. {reading}"

    def state(self, control_uuid: str, name: str) -> Any:
        control = self.structure.controls.get(control_uuid)
        if control is None:
            return None
        state_uuid = control.states.get(name)
        if state_uuid is None:
            return None
        if state_uuid in self.texts:
            return self.texts[state_uuid]
        value = self.values.get(state_uuid)
        # A sensor without a reading reports "not a number". That is no value, and "nan Grad" is no answer.
        return None if isinstance(value, float) and not math.isfinite(value) else value

    async def command(self, uuid: str, cmd: str) -> p.Reply:
        was_connected = self.connected and self._ws is not None
        try:
            return await self._command_now(uuid, cmd)
        except (NotConnected, TimeoutError) as exc:
            sent = was_connected and not isinstance(exc, NotSent)
            if sent and not cmd.isdecimal() and not _ABSOLUTE.fullmatch(cmd):
                # A pulse, a step or a gate: whether it arrived is unknown, and a second one could undo the first.
                self.reconnect()
                raise RuntimeError("Empfang unbestätigt. Befehl wurde nicht erneut gesendet.") from None
            if self.status == "fehler":
                # Another try would be another failed login, and the Miniserver locks the user after a few.
                raise NotConnected("Der Miniserver hat die Anmeldung abgelehnt") from None
            if self.status != "verbinde":
                # A connection just being built is only waited for. Closing it would start all over.
                self.events.log("loxone", "Befehl wird wiederholt", "die Verbindung wird neu aufgebaut")
                self.reconnect()
            for _ in range(25):
                await asyncio.sleep(0.2)
                if self.connected:
                    try:
                        return await self._command_now(uuid, cmd)
                    except TimeoutError:
                        raise RuntimeError("Empfang unbestätigt. Der Miniserver antwortet nicht.") from None
            raise NotConnected("Miniserver gerade nicht verbunden")

    async def _command_now(self, uuid: str, cmd: str) -> p.Reply:
        if not self.connected or self._ws is None:
            raise NotSent("Miniserver nicht verbunden")
        sent = time.monotonic()
        text = await self._request(f"jdev/sps/io/{uuid}/{cmd}", timeout=COMMAND_TIMEOUT)
        took = time.monotonic() - sent
        reply = p.parse_reply(text)
        if reply is None:
            raise RuntimeError("unerwartete Antwort vom Miniserver")
        trace = active_switch.get()
        mark("ack" if reply.ok else "nack", uuid)
        if trace is not None and reply.ok:
            trace.last_ack = time.monotonic()
            trace.acknowledgements += 1
            trace.slowest_ack = took if trace.slowest_ack is None else max(trace.slowest_ack, took)
        return reply

    # ---------------------------------------------------------------- loop
    async def _run(self) -> None:
        backoff = 2.0
        while True:
            pause = 0.0
            self._kick.clear()
            host = self.settings.get("loxone.host")
            user = self.settings.get("loxone.user")
            password = self.secrets.get("loxone.password")
            if not host or not user or not (password or self.secrets.has(TOKEN_KEY)):
                self.status = "nicht eingerichtet"
                await self._kick.wait()
                continue
            try:
                self.status = "verbinde"
                self.error = None
                await self._connect(host, user, password)
            except asyncio.CancelledError:
                raise
            except AuthError as exc:
                self.status = "fehler"
                self.error = str(exc)
                self.events.log("loxone", "Miniserver-Anmeldung abgelehnt", str(exc))
                pause = 900.0
            except Exception as exc:  # noqa: BLE001
                log.warning("Miniserver connection: %s", exc)
                if self.status == "verbunden":
                    backoff = 2.0
                    self.events.log("loxone", "Verbindung zum Miniserver getrennt", str(exc)[:200])
                self.status = "getrennt"
                self.error = str(exc)[:200]
            finally:
                if self.disconnected_at is None and self.last_sync is not None:
                    self.disconnected_at = time.time()
                if self.status == "verbunden":
                    self.status = "getrennt"
                self._fail_pending(NotConnected("Verbindung getrennt"))
                self._ws = None
            # The wait comes after the cleanup above: from here on every reading is marked as the last known one.
            if pause:
                await self._wait(pause)
                continue
            await self._wait(backoff)
            backoff = min(backoff * 2, 60.0)

    async def _wait(self, seconds: float) -> None:
        try:
            await asyncio.wait_for(self._kick.wait(), timeout=seconds)
        except asyncio.TimeoutError:
            pass

    def _base(self, host: str, ws: bool) -> str:
        tls = self.settings.get("loxone.tls")
        scheme = ("wss" if tls else "ws") if ws else ("https" if tls else "http")
        return f"{scheme}://{host}"

    async def _connect(self, host: str, user: str, password: str | None) -> None:
        ssl = False if self.settings.get("loxone.tls") else None
        timeout = aiohttp.ClientTimeout(total=20)
        async with aiohttp.ClientSession(timeout=timeout) as http:
            async with http.get(f"{self._base(host, False)}/jdev/sys/getPublicKey", ssl=ssl) as resp:
                body = await resp.text()
            reply = p.parse_reply(body)
            if reply is None or not reply.ok:
                raise RuntimeError("Miniserver liefert keinen öffentlichen Schlüssel")
            self._session = p.Session(p.load_public_key(str(reply.value)))
            ws = await http.ws_connect(
                f"{self._base(host, True)}/ws/rfc6455",
                protocols=("remotecontrol",),
                heartbeat=None,
                autoping=True,
                max_msg_size=0,
                ssl=ssl,
            )
            self._ws = ws
            reader = asyncio.create_task(self._reader(ws), name="miniserver-reader")
            try:
                await self._authenticate(user, password)
                await self._load_structure()
                self.values.clear()
                self.texts.clear()
                self.received_at.clear()
                self._states_seen.clear()
                await self._request("jdev/sps/enablebinstatusupdate")
                if self.structure.state_index:
                    try:
                        await asyncio.wait_for(self._states_seen.wait(), FIRST_STATES_WAIT)
                    except asyncio.TimeoutError:
                        log.info("no state table within %s s", FIRST_STATES_WAIT)
                self.disconnected_at = None
                self.status = "verbunden"
                self.events.log(
                    "loxone",
                    "Loxone synchronisiert",
                    f"{len(self.catalog.entries())} Bausteine, {self.structure.ms_name}",
                )
                keepalive = asyncio.create_task(self._keepalive(ws))
                refresher = asyncio.create_task(self._refresher(user))
                try:
                    await reader
                finally:
                    keepalive.cancel()
                    refresher.cancel()
            except NotConnected:
                pass  # The line dropped while logging in. The close code below says why.
            finally:
                reader.cancel()
                if not ws.closed:
                    await ws.close()
            code = ws.close_code
            if code == 4003:
                raise AuthError("Benutzer nach zu vielen Fehlversuchen gesperrt")
            if code == 4004:
                # The user was changed in Loxone Config: sign in afresh right away. A refusal then is a real one.
                self.secrets.delete(TOKEN_KEY)
                raise ConnectionError("Benutzer in Loxone geändert, neue Anmeldung")
            if code == 4005:
                self.secrets.delete(TOKEN_KEY)
                raise AuthError("Benutzer geändert oder deaktiviert")
            raise ConnectionError(f"Websocket geschlossen ({code})")

    async def _authenticate(self, user: str, password: str | None) -> None:
        assert self._session is not None
        reply = p.parse_reply(await self._request(self._session.keyexchange_command()))
        if reply is None or not reply.ok:
            raise RuntimeError("Schlüsseltausch fehlgeschlagen")

        stored = self._load_token(user)
        if stored:
            key, salt, alg = await self._getkey2(user)
            hashed = p.token_hash(stored["token"], key, alg)
            reply = p.parse_reply(await self._encrypted(f"authwithtoken/{hashed}/{p.quote(user)}"))
            if reply and reply.ok:
                value = reply.value if isinstance(reply.value, dict) else {}
                self.token_rights = int(value.get("tokenRights", 0) or 0)
                stored["valid_until"] = value.get("validUntil", stored.get("valid_until"))
                self._save_token(stored)
                return
            if reply is None or reply.code not in REFUSED:
                # Not a word about the token (a Miniserver still starting): keep it for the next try.
                raise RuntimeError(f"Anmeldung gerade nicht möglich (Code {reply.code if reply else 0})")
            if reply.code == 403:
                raise AuthError("Benutzer nach zu vielen Fehlversuchen gesperrt")
            self.secrets.delete(TOKEN_KEY)

        if not password:
            raise AuthError("Kein Passwort für den Miniserver-Benutzer hinterlegt")
        key, salt, alg = await self._getkey2(user)
        hashed = p.password_hash(user, password, key, salt, alg)
        client_uuid = self._client_uuid()
        reply = p.parse_reply(
            await self._encrypted(
                f"jdev/sys/getjwt/{hashed}/{p.quote(user)}/4/{client_uuid}/{p.quote('Jarvis')}"
            )
        )
        if reply is None or not reply.ok or not isinstance(reply.value, dict):
            code = reply.code if reply else 0
            if code not in REFUSED:
                raise RuntimeError(f"Anmeldung gerade nicht möglich (Code {code})")
            raise AuthError(f"Anmeldung abgelehnt (Code {code}). Benutzer, Passwort und App-Recht prüfen.")
        value = reply.value
        self.token_rights = int(value.get("tokenRights", 0) or 0)
        self._save_token(
            {
                "token": value["token"],
                "valid_until": value.get("validUntil"),
                "alg": alg,
                "user": user,
                "host": self.settings.get("loxone.host"),
            }
        )

    async def _getkey2(self, user: str) -> tuple[str, str, str]:
        reply = p.parse_reply(await self._encrypted(f"jdev/sys/getkey2/{p.quote(user)}"))
        if reply is None or not reply.ok or not isinstance(reply.value, dict):
            if reply is None or reply.code not in REFUSED:
                raise RuntimeError(f"Schlüsselabfrage gerade nicht möglich (Code {reply.code if reply else 0})")
            raise AuthError("Benutzer unbekannt oder Schlüsselabfrage abgelehnt")
        value = reply.value
        return str(value["key"]), str(value.get("salt", "")), str(value.get("hashAlg", "SHA1")).upper()

    async def _load_structure(self) -> None:
        text = await self._request("data/LoxAPP3.json", timeout=90.0)
        # Names typed on some systems arrive with decomposed umlauts; matching and speech expect "ü".
        # A large project is several megabytes; read aside, it does not hold up the microphones.
        data, structure = await asyncio.to_thread(_read_structure, text)
        self.raw_structure = data
        self.structure = structure
        self.catalog.sync(self.structure)
        self.last_sync = time.time()

    async def _keepalive(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        while not ws.closed:
            await asyncio.sleep(KEEPALIVE_SECONDS)
            asked = time.monotonic()
            async with self._send_lock:
                await ws.send_str("keepalive")
            await asyncio.sleep(KEEPALIVE_ANSWER)
            if self._heard_at < asked:
                self.events.log("loxone", "Miniserver antwortet nicht mehr", "die Verbindung wird neu aufgebaut")
                await ws.close()
                return

    async def _refresher(self, user: str) -> None:
        while True:
            await asyncio.sleep(3600)
            stored = self._load_token(user)
            if not stored or not stored.get("valid_until"):
                continue
            remaining = p.lox_time_to_epoch(float(stored["valid_until"])) - time.time()
            if remaining > 3 * 86400:
                continue
            try:
                key, _salt, alg = await self._getkey2(user)
                hashed = p.token_hash(stored["token"], key, alg)
                reply = p.parse_reply(await self._encrypted(f"jdev/sys/refreshjwt/{hashed}/{p.quote(user)}"))
                if reply and reply.ok and isinstance(reply.value, dict):
                    stored["token"] = reply.value.get("token", stored["token"])
                    stored["valid_until"] = reply.value.get("validUntil", stored["valid_until"])
                    self._save_token(stored)
            except Exception:  # noqa: BLE001
                log.warning("token refresh failed", exc_info=True)

    # ---------------------------------------------------------- transport
    async def _encrypted(self, cmd: str) -> str:
        assert self._session is not None
        return await self._request(self._session.encrypt_command(cmd))

    async def _request(self, cmd: str, timeout: float = REQUEST_TIMEOUT) -> str:
        ws = self._ws
        if ws is None or ws.closed:
            raise NotSent("Miniserver nicht verbunden")
        waiting = _Waiting(cmd, asyncio.get_running_loop().create_future())
        async with self._send_lock:
            if ws.closed:
                raise NotSent("Miniserver nicht verbunden")
            self._pending.append(waiting)
            trace = active_switch.get() if cmd.startswith("jdev/sps/io/") else None
            if trace is not None:
                trace.last_write = time.monotonic()
                mark("ws_write")
                trace.writes += 1
                if trace.first_send is None:
                    trace.first_send = time.monotonic()
            try:
                await ws.send_str(cmd)
            except (ConnectionError, aiohttp.ClientError, RuntimeError) as exc:
                # The socket was already closing. Nothing went out, so nobody waits for an answer to it.
                if waiting in self._pending:
                    self._pending.remove(waiting)
                raise NotSent("Miniserver nicht verbunden") from exc
        try:
            return await asyncio.wait_for(asyncio.shield(waiting.future), timeout=timeout)
        except asyncio.TimeoutError:
            if trace is not None:
                mark("timeout", "ack")
            # Keep FIFO order intact: the reply may still come and must be consumed.
            waiting.future.add_done_callback(lambda f: f.exception() if not f.cancelled() else None)
            raise TimeoutError(f"Keine Antwort auf {cmd.split('/')[0:3]}") from None

    def _fail_pending(self, exc: Exception) -> None:
        while self._pending:
            future = self._pending.popleft().future
            if not future.done():
                future.set_exception(exc)
                future.exception()

    async def _reader(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        try:
            await self._read(ws)
        finally:
            # Whoever still waits for a reply on this line would otherwise sit out the whole timeout.
            if self._ws is ws:
                self._fail_pending(NotConnected("Verbindung getrennt"))

    async def _read(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        expect: p.Header | None = None
        estimated: p.Header | None = None
        async for msg in ws:
            self._heard_at = time.monotonic()
            if msg.type == aiohttp.WSMsgType.BINARY:
                data: bytes = msg.data
                if expect is not None and len(data) != expect.length and p.parse_header(data) is not None:
                    expect = None  # The announced payload never came; this is already the next header.
                if expect is None and estimated is not None and len(data) == estimated.length and p.parse_header(data) is None:
                    expect = estimated  # Loxone's own client accepts a payload whose exact header is missing.
                if expect is None:
                    header = p.parse_header(data)
                    if header is None:
                        continue
                    estimated = header if header.estimated else None
                    if header.estimated:
                        continue
                    if header.identifier == p.IDENT_OUT_OF_SERVICE:
                        self.events.log("loxone", "Miniserver geht außer Betrieb")
                        await ws.close()
                        return
                    if header.identifier == p.IDENT_KEEPALIVE or header.length == 0:
                        continue
                    expect = header
                    continue
                ident, expect, estimated = expect.identifier, None, None
                if ident == p.IDENT_VALUES:
                    self._apply(values=p.parse_value_states(data))
                elif ident == p.IDENT_TEXTS:
                    self._apply(texts=p.parse_text_states(data))
                elif ident in (p.IDENT_TEXT, p.IDENT_FILE):
                    self._resolve(data.decode("utf-8", "replace"))
            elif msg.type == aiohttp.WSMsgType.TEXT:
                expect = estimated = None
                self._resolve(msg.data)
            elif msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                return

    def _resolve(self, text: str) -> None:
        """Hand an answer to the request it belongs to.

        Answers come in the order of the requests. An acknowledgement also names its command, so one that was
        swallowed does not shift all the following ones by one, each confirming an order that is not its own.
        """
        reply = p.parse_reply(text) if text[:1] == "{" and len(text) < 4096 else None
        named = _echo(reply.control) if reply is not None else ""
        if named:
            for waiting in self._pending:
                if waiting.key == named:
                    self._pending.remove(waiting)
                    if not waiting.future.done():
                        waiting.future.set_result(text)
                    return
        while self._pending:
            future = self._pending.popleft().future
            if not future.done():
                future.set_result(text)
                return

    def _apply(self, values: dict[str, float] | None = None, texts: dict[str, str] | None = None) -> None:
        changed: set[str] = set()
        self._states_seen.set()
        if values:
            self.values.update(values)
            changed.update(values)
        if texts:
            self.texts.update(texts)
            changed.update(texts)
        self.received_at.update(dict.fromkeys(changed, time.monotonic()))
        for listener in list(self._listeners):
            try:
                listener(changed)
            except Exception:  # noqa: BLE001
                log.exception("state listener failed")

    # -------------------------------------------------------------- token
    def _load_token(self, user: str) -> dict | None:
        raw = self.secrets.get(TOKEN_KEY)
        if not raw:
            return None
        try:
            data = json.loads(raw)
        except ValueError:
            return None
        if data.get("user") != user or data.get("host") != self.settings.get("loxone.host"):
            return None
        if data.get("valid_until") and p.lox_time_to_epoch(float(data["valid_until"])) < time.time():
            return None
        return data

    def _save_token(self, data: dict) -> None:
        try:
            self.secrets.set(TOKEN_KEY, json.dumps(data))
        except sqlite3.Error as exc:  # A full disk: the login itself is good, and the house must stay reachable.
            log.error("Miniserver token not stored: %s", exc)

    def _client_uuid(self) -> str:
        existing = self.secrets.get("loxone.client_uuid")
        if existing:
            return existing
        value = p.new_client_uuid()
        self.secrets.set("loxone.client_uuid", value)
        return value

    def forget_token(self) -> None:
        self.secrets.delete(TOKEN_KEY)

    def current_token(self) -> tuple[str, str] | None:
        """(user, JWT) for the Audioserver login, which accepts the Miniserver token."""
        user = self.settings.get("loxone.user")
        stored = self._load_token(user)
        if not stored or not self.connected:
            return None
        return user, stored["token"]


def _read_structure(text: str) -> tuple[dict, Structure]:
    if "\\u03" in text:
        text = json.dumps(json.loads(text), ensure_ascii=False)  # Combining dots written as \\u0308.
    data = json.loads(unicodedata.normalize("NFC", text))
    if not isinstance(data, dict) or not isinstance(data.get("controls"), dict):
        # A Miniserver that is still starting answers with a status instead of the file. Taken as an empty house,
        # it would take back every release the owner has given.
        raise RuntimeError("Der Miniserver liefert die Strukturdatei gerade nicht")
    return data, parse(data)
