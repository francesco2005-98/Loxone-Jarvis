"""Announcements and music on the Miniserver-paired Loxone Audioservers.

A paired server only accepts commands after `secure/authenticate` with the
Miniserver JWT. The reply is uploaded as WAV and played with
`playuploadedfile`, which runs as an announcement: music pauses and resumes.
A house can have several Audioservers; every zone talks to the one the
Miniserver assigns it.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import re
import socket
import time
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Callable
from urllib.parse import quote, unquote

import aiohttp
from cryptography.hazmat.primitives import padding as sympad
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from ..events import EventBus
from ..loxone.client import MiniserverClient
from ..loxone.protocol import load_public_key
from ..loxone.structure import strip_port
from ..settings import Settings

log = logging.getLogger(__name__)

PORT = 7091
UPLOAD_RATE = 24000
UPLOADED_LIMIT = 5000
# A kept HTTP connection the Audioserver has already dropped otherwise blocks the
# first announcement after a pause for the whole request timeout.
HTTP_IDLE_S = 15.0


# A dead line (power cut, switch restarted) is found by the system within this time while nobody speaks, so the next
# answer does not run into it. (idle, interval, probes)
TCP_KEEPALIVE = (20, 5, 3)
# An announcement whose end was never reported is forgotten after this long.
ANNOUNCEMENT_KEPT_S = 300.0
# An upload that fails quickly met a connection the server had dropped. One that hung is not repeated.
QUICK_FAILURE_S = 3.0
# An answer may come this long after its command and is still recognised as belonging to it.
LATE_ANSWER_S = 20.0
# So long after an announcement the zone has reported whether its music plays again.
RESUME_CHECK_S = 1.5


class AudioserverError(RuntimeError):
    pass


class AudioserverTimeout(AudioserverError):
    """The server took the command and said nothing. It may still have done it."""


class _Waiter:
    __slots__ = ("cmd", "key", "future", "sent")

    def __init__(self, cmd: str, key: str, future: asyncio.Future):
        self.cmd, self.key, self.future, self.sent = cmd, key, future, time.monotonic()


@dataclass
class Announcement:
    filename: str
    players: set[int]
    started: set[int] = field(default_factory=set)
    ended: set[int] = field(default_factory=set)
    began: asyncio.Event = field(default_factory=asyncio.Event)
    finished: asyncio.Event = field(default_factory=asyncio.Event)
    upload_ms: int = 0
    # (server, player): the same player id can exist on two Audioservers.
    zones: list[tuple[str, int]] = field(default_factory=list)
    created: float = field(default_factory=time.monotonic)

    def mark_end(self, player: int) -> None:
        if player in self.players:
            self.ended.add(player)
            if self.ended >= self.players:
                self.finished.set()


def build_authenticate(user: str, jwt: str, pubkey_pem: str, session_token: str) -> str:
    key, iv = os.urandom(32), os.urandom(16)
    padder = sympad.PKCS7(128).padder()
    data = padder.update(jwt.encode("utf-8")) + padder.finalize()
    enc = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    aes_b64 = base64.b64encode(enc.update(data) + enc.finalize()).decode("ascii")
    public = load_public_key(pubkey_pem)
    rsa = public.encrypt(f"{key.hex()}:{iv.hex()}:{session_token}".encode("utf-8"), padding.PKCS1v15())
    rsa_b64 = base64.b64encode(rsa).decode("ascii")
    return "secure/authenticate/" + "/".join(quote(part, safe="") for part in (user, rsa_b64, aes_b64))


class AudioserverClient:
    """One connection to one Audioserver."""

    def __init__(self, address: str, miniserver: MiniserverClient, events: EventBus, name: str = ""):
        self.address = address
        self.name = name or address
        self.miniserver = miniserver
        self.events = events
        self.status = "wartet auf Miniserver"
        self.error: str | None = None
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._ready = asyncio.Event()
        self._waiters: deque[_Waiter] = deque()
        self._announcements: dict[str, Announcement] = {}
        self._event_active: dict[int, bool] = {}
        self._music: dict[int, bool] = {}
        self._uploaded: set[str] = set()
        self._uploading: dict[str, asyncio.Task] = {}
        self._http: aiohttp.ClientSession | None = None
        self._http_used = 0.0
        self._player_names: dict[int, str] = {}
        self._players_fresh = False
        self._players_retry = 0.0
        self._listeners: list[Callable[[int, bool], None]] = []
        self._task: asyncio.Task | None = None
        self._kick = asyncio.Event()

    # ------------------------------------------------------------ lifecycle
    def host(self) -> str:
        return self.address

    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name=f"audioserver {self.address}")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        if self._http is not None:
            await self._http.close()
            self._http = None

    def reconnect(self) -> None:
        self._kick.set()
        if self._ws is not None and not self._ws.closed:
            asyncio.create_task(self._ws.close())

    def on_zone_event(self, listener: Callable[[int, bool], None]) -> None:
        self._listeners.append(listener)

    @property
    def connected(self) -> bool:
        return self._ready.is_set()

    @property
    def player_names(self) -> dict[int, str]:
        return self._player_names

    async def _run(self) -> None:
        backoff = 2.0
        while True:
            self._kick.clear()
            host = self.address
            token = self.miniserver.current_token()
            if not token:
                self.status = "wartet auf Miniserver"
                await self._sleep(5)
                continue
            try:
                self.status = "verbinde"
                await self._session(host, *token)
                backoff = 2.0
                self.status = "getrennt"
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                log.warning("Audioserver %s: %s", host, exc)
                if self.status == "verbunden":
                    backoff = 2.0
                    self.events.log("audio", f"Audioserver {self.name} getrennt", str(exc)[:200])
                self.status = "getrennt"
                self.error = (str(exc) or type(exc).__name__)[:200]
            finally:
                self._ready.clear()
                self._players_fresh = False
                self._players_retry = 0.0
                self._uploaded.clear()  # A restarted server may have lost the files, and says "true" all the same.
                self._fail_waiters(AudioserverError("Verbindung getrennt"))
                self._ws = None
            await self._sleep(backoff)
            backoff = min(backoff * 2, 60.0)

    async def _sleep(self, seconds: float) -> None:
        try:
            await asyncio.wait_for(self._kick.wait(), timeout=seconds)
        except asyncio.TimeoutError:
            pass

    async def _session(self, host: str, user: str, jwt: str) -> None:
        timeout = aiohttp.ClientTimeout(total=None, sock_connect=10)
        async with aiohttp.ClientSession(timeout=timeout) as http:
            ws = await http.ws_connect(
                f"ws://{host}:{PORT}/", protocols=("remotecontrol",), heartbeat=None, max_msg_size=0
            )
            self._ws = ws
            _keep_alive(ws)
            try:
                session_token = await asyncio.wait_for(self._greeting(ws), timeout=10)
                reader = asyncio.create_task(self._reader(ws))
                # A line lost during the sign-in answers nothing any more: go on at once, not after each time limit.
                reader.add_done_callback(
                    lambda _: self._fail_waiters(AudioserverError("Verbindung getrennt")) if self._ws is ws else None)
                try:
                    keys = await self._command("audio/cfg/getkey/full", "getkey_result")
                    pem = keys[0]["pubkey"] if isinstance(keys, list) else keys["pubkey"]
                    result = await self._command(
                        build_authenticate(user, jwt, pem, session_token), "authenticate_result"
                    )
                    if result != "authentication successful":
                        raise AudioserverError(f"Anmeldung abgelehnt: {result}")
                    self.status = "verbunden"
                    self.error = None
                    self._ready.set()
                    self.events.log("audio", f"Audioserver {self.name} angemeldet", host)
                    try:
                        await asyncio.wait_for(self.learn_players(), timeout=3)
                    except Exception as exc:  # noqa: BLE001
                        log.info("player list from %s not loaded: %s", host, exc)
                    await reader
                finally:
                    reader.cancel()
            finally:
                if not ws.closed:
                    await ws.close()

    @staticmethod
    async def _greeting(ws: aiohttp.ClientWebSocketResponse) -> str:
        async for msg in ws:
            if msg.type == aiohttp.WSMsgType.TEXT and "Session-Token:" in msg.data:
                return msg.data.split("Session-Token:", 1)[1].splitlines()[0].strip()
            if msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.ERROR, aiohttp.WSMsgType.CLOSED):
                break
        raise AudioserverError("keine Begrüßung vom Audioserver")

    async def _reader(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        async for msg in ws:
            if msg.type != aiohttp.WSMsgType.TEXT:
                if msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.ERROR, aiohttp.WSMsgType.CLOSED):
                    return
                continue
            try:
                data = json.loads(msg.data)
            except ValueError:
                continue
            if not isinstance(data, dict):
                continue
            if "audio_event" in data:
                self._on_events(data["audio_event"])
            command = str(data.get("command") or "")
            for key, value in data.items():
                if key.endswith("_result"):
                    self._resolve(key, value, command)
            if "error" in data:
                self._reject_oldest(AudioserverError(str(data["error"])[:200]), command)

    def _waiter_for(self, key: str | None, command: str) -> _Waiter | None:
        """The request an answer belongs to. The server repeats the command; without it the order decides.

        A request that was given up stays in line, so its late answer is not taken for the one after it.
        """
        if command:
            for waiter in self._waiters:
                if waiter.cmd == command or unquote(waiter.cmd) == unquote(command):
                    return waiter
        for waiter in self._waiters:
            if (key is None or waiter.key == key) and not (command and waiter.future.done()):
                return waiter
        return None

    def _resolve(self, key: str, value: object, command: str = "") -> None:
        waiter = self._waiter_for(key, command)
        if waiter is not None:
            self._waiters.remove(waiter)
            if not waiter.future.done():
                waiter.future.set_result(value)

    def _reject_oldest(self, exc: Exception, command: str = "") -> None:
        waiter = self._waiter_for(None, command)
        if waiter is not None:
            self._waiters.remove(waiter)
            if not waiter.future.done():
                waiter.future.set_exception(exc)

    def _fail_waiters(self, exc: Exception) -> None:
        while self._waiters:
            future = self._waiters.popleft().future
            if not future.done():
                future.set_exception(exc)
                future.exception()
        for announcement in self._announcements.values():
            announcement.finished.set()
        self._announcements.clear()
        # Nobody will report the end of what was playing. Left as it is, the zone would count as speaking for good.
        speaking = [player for player, active in self._event_active.items() if active]
        self._event_active.clear()
        self._music.clear()
        for player in speaking:
            self._notify(player, False)

    async def _command(self, cmd: str, result_key: str, timeout: float = 8.0) -> object:
        ws = self._ws
        if ws is None or ws.closed:
            raise AudioserverError("Audioserver nicht verbunden")
        waiter = _Waiter(cmd, result_key, asyncio.get_running_loop().create_future())
        for old in [w for w in self._waiters if w.future.done() and w.sent < waiter.sent - LATE_ANSWER_S]:
            self._waiters.remove(old)  # That answer is not coming any more.
        self._waiters.append(waiter)
        try:
            await ws.send_str(cmd)
        except (ConnectionError, aiohttp.ClientError, RuntimeError) as exc:
            if waiter in self._waiters:
                self._waiters.remove(waiter)
            raise AudioserverError("Verbindung zum Audioserver verloren") from exc
        try:
            return await asyncio.wait_for(waiter.future, timeout=timeout)
        except asyncio.TimeoutError:
            # Only the command's name: a search or a login carries an account name behind it.
            raise AudioserverTimeout(f"Keine Antwort auf {'/'.join(cmd.split('/')[:3])}") from None

    def _on_events(self, items: object) -> None:
        if not isinstance(items, list):
            return
        for item in items:
            if not isinstance(item, dict) or "playerid" not in item:
                continue
            try:
                player = int(item["playerid"])
            except (TypeError, ValueError):
                continue
            heard = item.get("name")
            if isinstance(heard, str) and heard.strip():
                self._player_names[player] = heard.strip()
            eventype = item.get("eventype")
            path = str(item.get("audiopath") or "")
            if not eventype:
                self._music[player] = item.get("mode") == "play"
            if eventype and item.get("mode") == "play":
                if not self._event_active.get(player):
                    self._event_active[player] = True
                    self._notify(player, True)
                announcement = self._announcement_for(path, player)
                if announcement is not None:
                    announcement.started.add(player)
                    announcement.began.set()
            elif not eventype and self._event_active.get(player):
                self._event_active[player] = False
                self._notify(player, False)
                for announcement in list(self._announcements.values()):
                    if player in announcement.started:
                        announcement.mark_end(player)
                        if announcement.finished.is_set():
                            self._announcements.pop(announcement.filename, None)

    def _announcement_for(self, path: str, player: int) -> Announcement | None:
        """The running announcement this start event belongs to.

        The path normally ends in the uploaded file name. Some firmware sends it encoded or without the
        extension; then the one announcement waiting in this zone is meant.
        """
        name = unquote(path.rsplit("/", 1)[-1])
        found = self._announcements.get(name)
        if found is None:
            stem = name.rsplit(".", 1)[0]
            found = next((a for key, a in self._announcements.items() if stem and key.startswith(stem)), None)
        if found is None:
            waiting = [a for a in self._announcements.values() if player in a.players and not a.began.is_set()]
            found = waiting[0] if len(waiting) == 1 and "jarvis-" not in name else None
        return found if found is not None and player in found.players else None

    def _notify(self, player: int, active: bool) -> None:
        for listener in list(self._listeners):
            try:
                listener(player, active)
            except Exception:  # noqa: BLE001
                log.exception("zone listener failed")

    # -------------------------------------------------------------- public
    async def ensure_ready(self, timeout: float = 4.0) -> None:
        socket_open = self._ws is not None and not self._ws.closed
        # Unit tests mark a client ready without a socket. A running connection
        # whose socket already closed has to sign in again, or the first command
        # after a pause waits until the send times out.
        if self._ready.is_set() and (socket_open or self._task is None):
            return
        if self._task is None:
            raise AudioserverError(self.error or "Audioserver nicht verbunden")
        if self.status != "verbinde":
            # A sign-in that is just running is only waited for. Closing it would start all over.
            self._ready.clear()
            self._kick.set()
            if socket_open:
                await self._ws.close()
        try:
            await asyncio.wait_for(self._ready.wait(), timeout=timeout)
        except asyncio.TimeoutError as exc:
            raise AudioserverError(self.error or "Audioserver nicht verbunden") from exc

    async def learn_players(self) -> None:
        """Names the Audioserver itself uses. The structure file's player id can point at another room."""
        if self._players_fresh or time.monotonic() < self._players_retry:
            return
        try:
            result = await self._command("audio/cfg/getplayersdetails", "getplayersdetails_result", timeout=3.0)
        except Exception:
            # Don't spend this wait on every sentence when the server has no such command.
            self._players_retry = time.monotonic() + 120
            raise
        for player, label in player_names_from(result):
            self._player_names[player] = label
        self._players_fresh = True

    async def announce(self, targets: list[tuple[int, int]], wav: bytes) -> Announcement:
        """Play WAV (mono, 24 kHz) as announcement on (player_id, volume) targets.

        The file is named after its content. A sentence the server already has
        ("Sehr wohl, Sir.") plays without another upload.
        """
        await self.ensure_ready()
        self._forget_old()
        filename = file_name(wav)
        if filename in self._announcements:
            # The same words are still playing elsewhere; their end must not end this one.
            filename = f"jarvis-{uuid.uuid4().hex[:20]}.wav"
        started = time.monotonic()
        fresh = filename not in self._uploaded
        if fresh:
            await self._upload(filename, wav)
        announcement = Announcement(filename, {pid for pid, _ in targets}, zones=[(self.address, pid) for pid, _ in targets])
        announcement.upload_ms = int((time.monotonic() - started) * 1000)
        self._announcements[filename] = announcement
        try:
            try:
                refused = await self._play(filename, targets)
            except AudioserverTimeout:
                # Only the answer got lost: the zone already plays it. Starting it again would say it twice.
                if not announcement.began.is_set():
                    raise
                refused = {}
            except AudioserverError:
                if fresh:
                    raise
                # The server no longer has the file (restart, cleanup): upload it once more.
                self._uploaded.discard(filename)
                await self._upload(filename, wav)
                refused = await self._play(filename, targets)
        except BaseException:
            self._announcements.pop(filename, None)
            raise
        for player, exc in refused.items():
            self.events.log("audio", f"Ansage in {self._player_names.get(player, f'Player {player}')} nicht möglich", str(exc)[:200])
            announcement.players.discard(player)
            announcement.zones = [zone for zone in announcement.zones if zone[1] != player]
        if refused and announcement.ended >= announcement.players:
            announcement.finished.set()
        return announcement

    def _forget_old(self) -> None:
        limit = time.monotonic() - ANNOUNCEMENT_KEPT_S
        for name in [name for name, a in self._announcements.items() if a.created < limit]:
            self._announcements.pop(name)

    def forget(self, announcement: Announcement) -> None:
        """This one never started: its place must not catch the start of the next, and its file is sent anew."""
        self._uploaded.discard(announcement.filename)
        if self._announcements.get(announcement.filename) is announcement:
            del self._announcements[announcement.filename]

    async def preload(self, wav: bytes) -> None:
        """Upload a piece before it is played, so playing it later starts without the upload."""
        await self.ensure_ready(timeout=2.0)
        filename = file_name(wav)
        if filename not in self._uploaded:
            await self._upload(filename, wav)

    async def _open_http(self) -> aiohttp.ClientSession:
        stale = self._http_used > 0 and time.monotonic() - self._http_used > HTTP_IDLE_S
        if self._http is None or self._http.closed or stale:
            old = self._http
            # The Audioserver can take several seconds to accept a file. A short
            # read timeout aborts that and the announcement never starts.
            timeout = aiohttp.ClientTimeout(total=20, sock_connect=5, sock_read=20)
            self._http = aiohttp.ClientSession(timeout=timeout)
            self._http_used = 0.0
            if old is not None and not old.closed:
                await old.close()
        return self._http

    async def _drop_http(self) -> None:
        old = self._http
        self._http = None
        self._http_used = 0.0
        if old is not None and not old.closed:
            await old.close()

    async def _upload(self, filename: str, wav: bytes) -> None:
        """One upload per file at a time: a piece prepared ahead and then played waits for the same upload."""
        running = self._uploading.get(filename)
        if running is None:
            running = self._uploading[filename] = asyncio.ensure_future(self._put(filename, wav))
            running.add_done_callback(lambda _, name=filename: self._uploading.pop(name, None))
        await asyncio.shield(running)
        if len(self._uploaded) >= UPLOADED_LIMIT:
            self._uploaded.clear()
        self._uploaded.add(filename)

    async def _put(self, filename: str, wav: bytes) -> None:
        url = f"http://{self.host()}:{PORT}/audio/cfg/upload/audioupload/add/{filename}"
        headers = {"Content-Type": "audio/wav", "Accept-Encoding": "identity"}
        for attempt in (1, 2):
            session = await self._open_http()
            began = time.monotonic()
            try:
                async with session.put(url, data=wav, headers=headers) as resp:
                    if resp.status // 100 != 2:
                        raise AudioserverError(f"Upload abgelehnt ({resp.status})")
                    await resp.content.read(1024)
                self._http_used = time.monotonic()
                break
            except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                # A kept-alive connection the server closed while Jarvis was idle.
                await self._drop_http()
                if attempt == 2 or time.monotonic() - began > QUICK_FAILURE_S:
                    raise AudioserverError(f"Hochladen fehlgeschlagen: {exc or type(exc).__name__}"[:200]) from exc

    async def _play(self, filename: str, targets: list[tuple[int, int]]) -> dict[int, Exception]:
        """Start the file in every zone. Zones that refused, if at least one took it; raises when none did."""

        async def one(player: int, volume: int) -> None:
            volume = max(1, min(100, int(volume)))
            # Firmware 17.2/17.3 starts the file only for "player#volume". The slash
            # form "player/volume" is answered with true and then plays nothing,
            # so it is only the fallback when the hash form is refused.
            command = f"audio/grouped/playuploadedfile/{filename}/{player}#{volume}"
            result = await self._command(command, "playuploadedfile_result")
            if result is not True:
                result = await self._command(
                    f"audio/grouped/playuploadedfile/{filename}/{player}/{volume}", "playuploadedfile_result"
                )
            if result is not True:
                raise AudioserverError(f"Ansage in Zone {player} nicht bestätigt")

        results = await asyncio.gather(*(one(player, volume) for player, volume in targets), return_exceptions=True)
        failed = {player: result for (player, _), result in zip(targets, results) if isinstance(result, BaseException)}
        for exc in failed.values():
            if not isinstance(exc, Exception):
                raise exc
        if failed and len(failed) == len(targets):
            raise next(iter(failed.values()))
        return failed

    async def favorites(self, player: int) -> list[dict]:
        await self.ensure_ready()
        result = await self._command(f"audio/cfg/getroomfavs/{player}/0/50", "getroomfavs_result")
        return _favorite_items(result)

    async def play_favorite(self, player: int, slot: int) -> None:
        await self.ensure_ready()
        await self._command(f"audio/{player}/roomfav/play/{slot}", "roomfav_result")

    async def services(self) -> list[dict]:
        await self.ensure_ready()
        result = await self._command("audio/cfg/getservices", "getservices_result")
        return service_accounts(result)

    async def search_service(self, service: str, user: str, query: str, *, kind: str = "playlist", limit: int = 8) -> list[dict]:
        await self.ensure_ready()
        command, key = search_command(service, user, query, kind=kind, limit=limit)
        result = await self._command(command, key, timeout=15)
        return search_items(result)

    async def play_service(self, player: int, service: str, user: str, audiopath: str) -> None:
        await self.ensure_ready()
        command, key = serviceplay_command(player, service, user, audiopath)
        result = await self._command(command, key, timeout=15)
        if result is False:
            raise AudioserverError("Der Audioserver hat die Wiedergabe abgelehnt")

    def event_active(self, player: int) -> bool:
        return bool(self._event_active.get(player))

    def music_playing(self, player: int) -> bool:
        """Music was playing before the current announcement. A playing zone reports every few seconds."""
        return bool(self._music.get(player))

    async def pause(self, player: int) -> None:
        await self.ensure_ready()
        await self._command(f"audio/{player}/pause", "pause_result", timeout=3.0)

    async def play(self, player: int) -> None:
        await self.ensure_ready()
        await self._command(f"audio/{player}/play", "play_result", timeout=3.0)

    def public(self) -> dict:
        return {"name": self.name, "host": self.address, "status": self.status, "error": self.error}


def _keep_alive(ws: aiohttp.ClientWebSocketResponse) -> None:
    """Let the system watch the line. Needs nothing from the Audioserver but an ordinary TCP stack."""
    sock = ws.get_extra_info("socket")
    if sock is None:
        return
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        for option, value in zip(("TCP_KEEPIDLE", "TCP_KEEPINTVL", "TCP_KEEPCNT"), TCP_KEEPALIVE):
            if hasattr(socket, option):
                sock.setsockopt(socket.IPPROTO_TCP, getattr(socket, option), value)
    except OSError:
        log.debug("tcp keepalive not available", exc_info=True)


def file_name(wav: bytes) -> str:
    """Named after its content: the same words need no second upload."""
    return f"jarvis-{hashlib.sha256(wav).hexdigest()[:20]}.wav"


def _norm_name(value: str) -> str:
    text = value.casefold().replace("ß", "ss")
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def resolve_player(names: dict[int, str], zone_name: str, room: str | None, fallback: int | None) -> int | None:
    """The player the Audioserver calls by this zone's name, else the structure id.

    Wohnzimmer in the structure can carry Esszimmer's player id. The name in the
    Audioserver's own player list is what actually comes out of the speakers.
    """
    indexed: dict[str, list[int]] = {}
    for player, label in names.items():
        key = _norm_name(label)
        if key:
            indexed.setdefault(key, []).append(player)

    def pick(key: str) -> int | None:
        found = indexed.get(key) or []
        if not found:
            return None
        if fallback in found:
            return fallback
        return found[0] if len(found) == 1 else None

    zone_key = _norm_name(zone_name)
    chosen = pick(zone_key) if zone_key else None
    if chosen is not None:
        return chosen
    known = _norm_name(names.get(fallback, "")) if fallback is not None else ""
    room_key = _norm_name(room or "")
    # The structure id is present under some other name. Use the room only when
    # that name is not already the room, so "Audio · Wohnzimmer" can still match.
    if room_key and room_key != zone_key and room_key != known:
        room_pick = pick(room_key)
        if room_pick is not None:
            return room_pick
    return fallback


def player_names_from(result: object) -> list[tuple[int, str]]:
    """(player id, zone name) pairs from whatever getplayersdetails returns."""
    found: list[tuple[int, str]] = []
    seen: set[int] = set()

    def walk(node: object) -> None:
        if isinstance(node, dict):
            raw = node.get("playerid")
            label = node.get("name")
            if isinstance(label, str) and str(raw).lstrip("-").isdigit():
                player = int(raw)
                if player > 0 and player not in seen and label.strip():
                    seen.add(player)
                    found.append((player, label.strip()))
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(result)
    return found


def parse_hosts(value: str | None) -> list[str]:
    """Manual addresses, separated by comma, semicolon or whitespace."""
    out: list[str] = []
    for part in re.split(r"[\s,;]+", value or ""):
        host = strip_port(part)
        if host and host not in out:
            out.append(host)
    return out


class Audioservers:
    """All Audioservers of the house, one connection each.

    Without manual addresses Jarvis connects to every Audioserver in the
    Miniserver structure. A zone is routed to the server the structure names
    for it, else to the server whose events carried its player id, else to the
    only server there is.
    """

    SYNC_INTERVAL = 5.0

    def __init__(self, settings: Settings, miniserver: MiniserverClient, events: EventBus):
        self.settings = settings
        self.miniserver = miniserver
        self.events = events
        self.clients: dict[str, AudioserverClient] = {}
        self._seen: dict[int, str] = {}
        self._corrections: set[tuple[str, int, int]] = set()
        self._listeners: list[Callable[[int, bool], None]] = []
        self._started = False
        self._task: asyncio.Task | None = None

    # ------------------------------------------------------------ lifecycle
    def configured(self) -> list[dict]:
        found = self.miniserver.structure.audioservers()
        manual = parse_hosts(self.settings.get("audioserver.host"))
        if not manual:
            return found
        by_host = {server["host"]: server for server in found}
        return [{"uuid": by_host.get(h, {}).get("uuid"), "name": by_host.get(h, {}).get("name") or h, "host": h} for h in manual]

    def sync(self) -> None:
        wanted = {server["host"]: server for server in self.configured()}
        for host in [h for h in self.clients if h not in wanted]:
            client = self.clients.pop(host)
            asyncio.create_task(client.stop())
            self._seen = {p: h for p, h in self._seen.items() if h != host}
        for host, server in wanted.items():
            client = self.clients.get(host)
            if client is None:
                client = AudioserverClient(host, self.miniserver, self.events, name=server["name"])
                client.on_zone_event(lambda player, active, h=host: self._zone_event(h, player, active))
                self.clients[host] = client
                if self._started:
                    client.start()
            else:
                client.name = server["name"]

    def start(self) -> None:
        self._started = True
        self.sync()
        for client in self.clients.values():
            client.start()
        self._task = asyncio.create_task(self._watch(), name="audioservers")

    async def stop(self) -> None:
        self._started = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        await asyncio.gather(*(client.stop() for client in self.clients.values()), return_exceptions=True)

    async def _watch(self) -> None:
        while True:
            await asyncio.sleep(self.SYNC_INTERVAL)
            try:
                self.sync()
            except Exception:  # noqa: BLE001
                log.exception("audioserver sync failed")

    def reconnect(self) -> None:
        self.sync()
        for client in self.clients.values():
            client.reconnect()

    def on_zone_event(self, listener: Callable[[int, bool], None]) -> None:
        self._listeners.append(listener)

    def _zone_event(self, host: str, player: int, active: bool) -> None:
        self._seen[player] = host
        for listener in list(self._listeners):
            try:
                listener(player, active)
            except Exception:  # noqa: BLE001
                log.exception("zone listener failed")

    # --------------------------------------------------------------- state
    @property
    def connected(self) -> bool:
        """At least one Audioserver is signed in."""
        return any(client.connected for client in self.clients.values())

    @property
    def connected_count(self) -> int:
        return sum(1 for client in self.clients.values() if client.connected)

    @property
    def status(self) -> str:
        clients = list(self.clients.values())
        if not clients:
            return "nicht eingerichtet" if self.miniserver.connected else "wartet auf Miniserver"
        ok = self.connected_count
        if ok == len(clients):
            return "verbunden"
        if ok:
            return f"teilweise verbunden ({ok}/{len(clients)})"
        states = {client.status for client in clients}
        return states.pop() if len(states) == 1 else "getrennt"

    @property
    def error(self) -> str | None:
        for client in self.clients.values():
            if client.error and not client.connected:
                return client.error if len(self.clients) == 1 else f"{client.name}: {client.error}"
        return None

    def hosts(self) -> list[str]:
        return list(self.clients)

    def servers(self) -> list[dict]:
        return [client.public() for client in self.clients.values()]

    def client_for(self, player: int) -> AudioserverClient | None:
        zone = self.miniserver.structure.zone_for_player(player)
        host = self.miniserver.structure.zone_server_host(zone) if zone else None
        if host in self.clients:
            return self.clients[host]
        if self._seen.get(player) in self.clients:
            return self.clients[self._seen[player]]
        if len(self.clients) == 1:
            return next(iter(self.clients.values()))
        return None

    def ready_for(self, player: int, host: str | None = None) -> bool:
        client = self.client_for_host(host, player)
        return client is not None and client.connected

    def _require(self, player: int, host: str | None = None) -> AudioserverClient:
        """host: the server of the zone that is meant. Two Audioservers may both have a player 1."""
        client = self.client_for_host(host, player)
        if client is None:
            raise AudioserverError(f"Kein Audioserver für Player {player} gefunden")
        return client

    def event_active(self, player: int) -> bool:
        client = self.client_for(player)
        return client is not None and client.event_active(player)

    # ------------------------------------------------------------- commands
    async def test(self, timeout: float = 6.0) -> list[dict]:
        self.sync()

        async def one(client: AudioserverClient) -> dict:
            try:
                await client.ensure_ready(timeout=timeout)
                return {**client.public(), "ok": True}
            except Exception as exc:  # noqa: BLE001
                reason = "wartet auf die Anmeldung am Miniserver" if client.status == "wartet auf Miniserver" else str(exc)
                return {**client.public(), "ok": False, "error": reason[:200]}

        return list(await asyncio.gather(*(one(c) for c in self.clients.values())))

    def client_for_host(self, host: str | None, player: int) -> AudioserverClient | None:
        """The zone's own server. Player ids repeat across Audioservers, so the first match is not enough."""
        if host in self.clients:
            return self.clients[host]
        return self.client_for(player)

    async def player_for(self, zone: object) -> tuple[int, str | None]:
        """Player id and server host for a Loxone zone.

        The id in the structure file is used when the Audioserver calls that
        player by the same name. Otherwise the player that actually bears the
        zone's name is used, so Wohnzimmer is not announced in Esszimmer.
        """
        details = getattr(zone, "details", None) or {}
        raw = details.get("playerid")
        if raw is None or not str(raw).lstrip("-").isdigit():
            raise AudioserverError("Diese Zone hat keinen Player")
        fallback = int(raw)
        structure = getattr(self.miniserver, "structure", None)
        host = structure.zone_server_host(zone) if structure is not None and hasattr(structure, "zone_server_host") else None
        client = self.client_for_host(host, fallback)
        if client is None or not client.connected:
            return fallback, host
        try:
            await client.learn_players()
        except Exception as exc:  # noqa: BLE001
            log.info("player list not loaded: %s", exc)
            return fallback, client.address
        resolved = resolve_player(
            client.player_names, getattr(zone, "name", "") or "", getattr(zone, "room", None), fallback
        )
        if resolved is None:
            resolved = fallback
        if resolved != fallback:
            noted = (str(getattr(zone, "name", "")), fallback, resolved)
            if noted not in self._corrections:
                self._corrections.add(noted)
                self.events.log(
                    "audio",
                    f"Zone {noted[0]}",
                    f"Player {resolved} ({client.player_names.get(resolved, 'ohne Namen')}), "
                    f"nicht Player {fallback} ({client.player_names.get(fallback, 'ohne Namen')})",
                )
        return resolved, client.address

    async def warm(self, zone: object) -> None:
        """Have the zone's Audioserver signed in and its upload connection open before the reply exists."""
        try:
            player, host = await self.player_for(zone)
        except AudioserverError:
            return
        client = self.client_for_host(host, player)
        if client is None:
            return
        try:
            await client.ensure_ready(timeout=3)
        except AudioserverError:
            return
        try:
            await client.learn_players()
        except Exception:  # noqa: BLE001
            log.debug("player list while warming", exc_info=True)

    async def announce(self, targets: list[tuple], wav: bytes) -> Announcement:
        """Play the WAV on every target, each through the Audioserver of its zone.

        A target is (player, volume) or (player, volume, host). The host is the
        server of the zone that was chosen; without it, player ids that exist on
        more than one Audioserver can land in the wrong house.
        """
        groups: dict[str, list[tuple[int, int]]] = defaultdict(list)
        missing: list[int] = []
        for item in targets:
            player, volume = int(item[0]), int(item[1])
            host = item[2] if len(item) > 2 else None
            client = self.client_for_host(host, player)
            if client is None:
                missing.append(player)
            else:
                groups[client.address].append((player, volume))
        if missing:
            self.events.log("audio", "Kein Audioserver für Zone", ", ".join(f"Player {p}" for p in missing))
        if not groups:
            raise AudioserverError("Kein Audioserver für diese Zonen verbunden")
        results = await asyncio.gather(
            *(self.clients[host].announce(group, wav) for host, group in groups.items()), return_exceptions=True
        )
        parts = [r for r in results if isinstance(r, Announcement)]
        failures = [(host, r) for host, r in zip(groups, results) if isinstance(r, BaseException)]
        for host, exc in failures:
            self.events.log("audio", f"Ansage über {self.clients[host].name} fehlgeschlagen", str(exc)[:200])
        if not parts:
            raise failures[0][1]
        if len(parts) == 1:
            return parts[0]
        combined = Announcement("", set().union(*(part.players for part in parts)))
        combined.upload_ms = max(part.upload_ms for part in parts)
        combined.zones = [zone for part in parts for zone in part.zones]
        asyncio.create_task(_join(parts, combined))
        return combined

    async def preload(self, targets: list[tuple], wav: bytes) -> None:
        """Upload a piece to every Audioserver that will play it. Failures only cost the head start."""
        clients: dict[str, AudioserverClient] = {}
        for item in targets:
            client = self.client_for_host(item[2] if len(item) > 2 else None, int(item[0]))
            if client is not None and client.connected:
                clients[client.address] = client
        results = await asyncio.gather(*(client.preload(wav) for client in clients.values()), return_exceptions=True)
        for result in results:
            if isinstance(result, BaseException):
                log.debug("upload ahead failed: %s", result)

    async def cut(self, announcement: Announcement, wait: float = 1.5) -> bool:
        """Try to end an announcement early. True when every zone stopped speaking.

        The Audioserver has no documented stop for an uploaded announcement. Pause
        is the closest command. Zones that were playing music are started again
        once the announcement has ended, so the music does not stay paused.
        """
        paused: list[int] = []
        resume: list[tuple[AudioserverClient, int]] = []
        zones = announcement.zones or [(None, player) for player in sorted(announcement.players)]
        for host, player in zones:
            client = self.client_for_host(host, player)
            if client is None:
                continue
            had_music = client.music_playing(player)
            try:
                await client.pause(player)
            except Exception as exc:  # noqa: BLE001
                log.info("pause on player %s failed: %s", player, exc)
                continue
            paused.append(player)
            if had_music:
                resume.append((client, player))
        try:
            await asyncio.wait_for(announcement.finished.wait(), timeout=wait)
            stopped = True
        except asyncio.TimeoutError:
            stopped = False
        if stopped:
            await self._resume(resume)
            self.events.log("audio", "Durchsage abgebrochen", ", ".join(f"Player {p}" for p in paused))
            return True
        if not announcement.began.is_set():
            # It never started, so the pause met the music itself.
            for host, player in zones:
                if (client := self.client_for_host(host, player)) is not None:
                    client.forget(announcement)
            await self._resume(resume)
            return False
        self.events.log("audio", "Durchsage läuft zu Ende", "Der Audioserver hat die Pause während der Durchsage ignoriert")
        if resume:
            asyncio.create_task(self._resume_later(announcement, resume), name="music after announcement")
        return False

    async def _resume(self, zones: list[tuple[AudioserverClient, int]]) -> None:
        for client, player in zones:
            try:
                await client.play(player)
            except Exception as exc:  # noqa: BLE001
                log.info("resume on player %s failed: %s", player, exc)

    async def _resume_later(self, announcement: Announcement, zones: list[tuple[AudioserverClient, int]]) -> None:
        """The pause may have reached the music behind the announcement. It is started again once that has ended."""
        try:
            await asyncio.wait_for(announcement.finished.wait(), ANNOUNCEMENT_KEPT_S)
        except asyncio.TimeoutError:
            return
        await asyncio.sleep(RESUME_CHECK_S)
        await self._resume([(client, player) for client, player in zones
                            if client.connected and not client.music_playing(player) and not client.event_active(player)])

    async def favorites(self, player: int, host: str | None = None) -> list[dict]:
        return await self._require(player, host).favorites(player)

    async def play_favorite(self, player: int, slot: int, host: str | None = None) -> None:
        await self._require(player, host).play_favorite(player, slot)

    async def services(self, player: int, host: str | None = None) -> list[dict]:
        return await self._require(player, host).services()

    async def search_service(
        self, player: int, service: str, user: str, query: str, *, kind: str = "playlist", limit: int = 8, host: str | None = None
    ) -> list[dict]:
        return await self._require(player, host).search_service(service, user, query, kind=kind, limit=limit)

    async def play_service(self, player: int, service: str, user: str, audiopath: str, host: str | None = None) -> None:
        await self._require(player, host).play_service(player, service, user, audiopath)


async def _join(parts: list[Announcement], combined: Announcement, limit: float = 180.0) -> None:
    """Began when the first server starts, finished when the last one ends."""

    async def run() -> None:
        began = [asyncio.create_task(part.began.wait()) for part in parts]
        try:
            await asyncio.wait(began, return_when=asyncio.FIRST_COMPLETED)
            combined.began.set()
            await asyncio.gather(*(part.finished.wait() for part in parts))
        finally:
            for task in began:
                task.cancel()

    try:
        await asyncio.wait_for(run(), timeout=limit)
    except asyncio.TimeoutError:
        pass
    finally:
        combined.finished.set()


def search_command(service: str, user: str, query: str, *, kind: str = "playlist", limit: int = 8) -> tuple[str, str]:
    safe_kind = kind if kind in ("playlist", "track", "album", "artist") else "playlist"
    return (
        "audio/cfg/search/{service}/{user}/{kind}/{query}/{limit}/0".format(
            service=quote(service, safe=""),
            user=quote(user, safe=""),
            kind=safe_kind,
            query=quote(query.strip(), safe=""),
            limit=max(1, min(20, int(limit))),
        ),
        "search_result",
    )


def serviceplay_command(player: int, service: str, user: str, audiopath: str) -> tuple[str, str]:
    return (
        f"audio/{int(player)}/serviceplay/{quote(service, safe='')}/{quote(user, safe='')}/{quote(audiopath, safe='')}",
        "serviceplay_result",
    )


def service_accounts(result: object) -> list[dict]:
    """Spotify (and other) accounts configured on the Audioserver."""
    found: list[dict] = []
    seen: set[tuple[str, str]] = set()

    def walk(node: object) -> None:
        if isinstance(node, dict):
            label = " ".join(str(node.get(key, "")) for key in ("service", "name", "type", "cmd", "id")).lower()
            user = node.get("user") or node.get("uid") or node.get("username") or node.get("account")
            service = "spotify" if "spotify" in label else ""
            if service and user:
                item = (service, str(user))
                if item not in seen:
                    seen.add(item)
                    found.append({"service": service, "user": str(user), "name": str(node.get("name") or "Spotify")})
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(result)
    return found


def search_items(result: object) -> list[dict]:
    """Playable hits, playlists first."""
    found: list[dict] = []
    seen: set[str] = set()

    def walk(node: object) -> None:
        if isinstance(node, dict):
            path = node.get("audiopath") or node.get("path") or node.get("uri") or node.get("id")
            name = node.get("name") or node.get("title")
            if isinstance(path, str) and name and ":" in path and path not in seen:
                seen.add(path)
                found.append(
                    {
                        "name": str(name),
                        "path": path,
                        "playlist": _is_playlist(node, path),
                        "user": str(node.get("user") or ""),
                    }
                )
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(result)
    playlists = [item for item in found if item["playlist"]]
    return playlists or found


def _is_playlist(node: dict, path: str) -> bool:
    kind = str(node.get("type") if node.get("type") is not None else node.get("audiotype") or "").lower()
    if "playlist" in kind or "playlist" in path.lower():
        return True
    return kind in {"2", "3", "7", "11", "13"}


def _favorite_items(result: object) -> list[dict]:
    """Find the favourites list in whatever envelope the server returns."""
    stack = [result]
    while stack:
        current = stack.pop()
        if isinstance(current, list):
            if current and all(isinstance(x, dict) and ("name" in x or "title" in x) for x in current):
                out = []
                for index, item in enumerate(current, start=1):
                    slot = item.get("slot")
                    out.append(
                        {
                            "slot": int(slot) if str(slot).isdigit() else index,
                            "name": str(item.get("name") or item.get("title") or ""),
                        }
                    )
                return out
            stack.extend(current)
        elif isinstance(current, dict):
            stack.extend(current.values())
    return []
