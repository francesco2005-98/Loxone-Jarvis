"""What the Miniserver line does when things go wrong: a full login against a local stand-in, lost answers, restarts."""

import asyncio
import base64
import hashlib
import hmac
import json
import struct
import time
from urllib.parse import unquote

import pytest
from aiohttp import WSMsgType, web
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from jarvis.loxone import client as client_module
from jarvis.loxone.client import TOKEN_KEY, MiniserverClient, NotConnected
from jarvis.loxone.protocol import LOX_EPOCH, lox_uuid

LAMP, DOOR = "aaaaaaaa-0000-0001-ffff000000000001", "aaaaaaaa-0000-0002-ffff000000000001"
STATE = "bbbbbbbb-0000-0001-0102030405060708"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PEM = KEY.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
STRUCTURE = {
    "msInfo": {"msName": "Prüfhaus"}, "rooms": {"r": {"name": "Ku\u0308che"}}, "cats": {},
    "controls": {
        "a": {"name": "Lampe Süd", "type": "Dimmer", "uuidAction": LAMP, "room": "r", "states": {"position": STATE}},
        "b": {"name": "Taster", "type": "Pushbutton", "uuidAction": DOOR, "room": "r", "states": {}},
    },
}


def raw_uuid(text):
    a, b, c, d = text.split("-")
    return struct.pack("<IHH", int(a, 16), int(b, 16), int(c, 16)) + bytes.fromhex(d)


def header(ident, length, info=0):
    return struct.pack("<BBBBI", 3, ident, info, 0, length)


class Miniserver:
    """Speaks the login, the encryption with changing salts, the state tables and the commands."""

    def __init__(self):
        self.user, self.password = "jarvis@haus", "geheim:ß"
        self.commands, self.logins, self.connections, self.sockets = [], [], 0, []
        self.tokens: set[str] = set()
        self.salt = None
        self.answers = {}  # start of a command -> code that is returned instead
        self.swallow: set[str] = set()
        self.structure = json.dumps(STRUCTURE)
        self.level = 40.0
        self.refreshed = 0

    async def key(self, request):
        return web.json_response({"LL": {"control": "", "value": PEM.replace("\n", ""), "Code": "200"}})

    def decrypt(self, cipher):
        dec = Cipher(algorithms.AES(self.aes[0]), modes.CBC(self.aes[1])).decryptor()
        plain = (dec.update(base64.b64decode(unquote(cipher))) + dec.finalize()).split(b"\0", 1)[0].decode()
        parts = plain.split("/", 3 if plain.startswith("nextSalt") else 2)
        assert self.salt in (None, parts[1]), "every command must carry the current salt"
        self.salt = parts[2] if parts[0] == "nextSalt" else parts[1]
        return parts[-1]

    def hashed(self, secret):
        return hmac.new(bytes.fromhex("ab" * 20), secret.encode(), hashlib.sha256).hexdigest()

    def answer(self, cmd):
        for start, code in self.answers.items():
            if cmd.startswith(start):
                return code, ""
        if cmd.startswith("jdev/sys/getkey2/"):
            assert unquote(cmd.rsplit("/", 1)[1]) == self.user
            return 200, {"key": "ab" * 20, "salt": "aa", "hashAlg": "SHA256"}
        until = int(time.time() - LOX_EPOCH) + 28 * 86400
        if cmd.startswith("jdev/sys/getjwt/"):
            pw = hashlib.sha256(f"{self.password}:aa".encode()).hexdigest().upper()
            good = cmd.split("/")[3] == self.hashed(f"{self.user}:{pw}")
            self.logins.append("password" if good else "wrong")
            if not good:
                return 401, ""
            self.tokens.add(token := f"jwt{len(self.logins)}")
            return 200, {"token": token, "validUntil": until, "tokenRights": 4}
        if cmd.startswith("authwithtoken/"):
            good = any(cmd.split("/")[1] == self.hashed(t) for t in self.tokens)
            self.logins.append("token" if good else "stale")
            return (200, {"validUntil": until, "tokenRights": 4}) if good else (401, "")
        if cmd.startswith("jdev/sys/refreshjwt/"):
            self.refreshed += 1
            self.tokens.add("fresh")
            return 200, {"token": "fresh", "validUntil": until}
        return 200, "1"

    async def ws(self, request):
        ws = web.WebSocketResponse(protocols=("remotecontrol",), autoping=True)
        await ws.prepare(request)
        self.connections += 1
        self.sockets.append(ws)
        self.salt = None
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                continue
            cmd = msg.data
            if cmd == "keepalive":
                await ws.send_bytes(header(6, 0))
                continue
            if cmd == "data/LoxAPP3.json":
                await ws.send_bytes(header(1, 5, 0x80))
                await ws.send_bytes(header(1, len(self.structure.encode())))
                await ws.send_str(self.structure)
                continue
            if cmd.startswith("jdev/sys/keyexchange/"):
                plain = KEY.decrypt(base64.b64decode(cmd.split("/", 3)[3]), padding.PKCS1v15()).decode()
                self.aes = [bytes.fromhex(part) for part in plain.split(":")]
                code, value = 200, "ok"
            else:
                if cmd.startswith("jdev/sys/enc/"):
                    cmd = self.decrypt(cmd.split("/", 3)[3])
                if cmd.startswith("jdev/sps/io/"):
                    self.commands.append(cmd[12:])
                    if cmd[12:] in self.swallow:
                        self.swallow.discard(cmd[12:])
                        continue
                code, value = self.answer(cmd)
            reply = json.dumps({"LL": {"control": cmd.removeprefix("j"), "value": value, "Code": str(code)}})
            await ws.send_bytes(header(0, len(reply.encode())))
            await ws.send_str(reply)
            if cmd == "jdev/sps/enablebinstatusupdate":
                await asyncio.sleep(0.15)
                body = raw_uuid(STATE) + struct.pack("<d", self.level)
                await ws.send_bytes(header(2, len(body)))
                await ws.send_bytes(body)
        return ws


@pytest.fixture
def line(house, monkeypatch):
    ms = Miniserver()
    house.settings.update({"loxone.user": ms.user, "loxone.tls": False})
    house.secrets.set("loxone.password", ms.password)

    def run(scenario, prepare=None):
        async def go():
            app = web.Application()
            app.router.add_get("/jdev/sys/getPublicKey", ms.key)
            app.router.add_get("/ws/rfc6455", ms.ws)
            runner = web.AppRunner(app, shutdown_timeout=0.1)
            await runner.setup()
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            house.settings.update({"loxone.host": f"127.0.0.1:{site._server.sockets[0].getsockname()[1]}"})
            if prepare:
                prepare()
            house.miniserver.start()
            try:
                await scenario(house.miniserver)
            finally:
                await house.miniserver.stop()
                await runner.cleanup()

        asyncio.run(asyncio.wait_for(go(), 30))

    run.ms = ms
    return run


async def until(condition, seconds=8.0):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "took too long"
        await asyncio.sleep(0.02)


def test_login_states_and_the_stored_token(line, house):
    async def scenario(server):
        await until(lambda: server.connected)
        assert line.ms.logins == ["password"]
        assert server.structure.controls[LAMP].room == "Küche", "decomposed umlauts are joined"
        assert server.state(LAMP, "position") == 40.0, "a command must not be built before the first states are there"
        for index in range(40):
            await server._getkey2(line.ms.user)  # more than one salt lasts
        await line.ms.sockets[-1].close()
        await until(lambda: line.ms.connections == 2 and server.connected)
        assert line.ms.logins == ["password", "token"]

    line(scenario)


def test_a_swallowed_answer_never_confirms_another_order(line, monkeypatch):
    monkeypatch.setattr(client_module, "COMMAND_TIMEOUT", 0.6)

    async def scenario(server):
        await until(lambda: server.connected)
        line.ms.swallow.add(f"{DOOR}/pulse")
        lost, good = await asyncio.gather(server.command(DOOR, "pulse"), server.command(LAMP, "30"), return_exceptions=True)
        assert good.ok and good.control.endswith(f"{LAMP}/30")
        assert isinstance(lost, RuntimeError) and "unbestätigt" in str(lost)
        assert line.ms.commands == [f"{DOOR}/pulse", f"{LAMP}/30"], "nothing is sent twice"

    line(scenario)


def test_an_order_on_a_closing_socket_is_sent_once_the_line_is_back(line):
    async def scenario(server):
        await until(lambda: server.connected)

        async def refuse(*args):
            raise ConnectionResetError("Cannot write to closing transport")

        server._ws.send_str = refuse
        assert (await server.command(DOOR, "pulse")).ok, "it never left the house, so it is no second pulse"
        assert line.ms.commands == [f"{DOOR}/pulse"]

    line(scenario)


def test_a_half_open_line_answers_the_speaker_in_time(line, monkeypatch):
    monkeypatch.setattr(client_module, "COMMAND_TIMEOUT", 0.5)

    async def scenario(server):
        await until(lambda: server.connected)
        line.ms.swallow.update({f"{LAMP}/50"})
        started = time.monotonic()
        assert (await server.command(LAMP, "50")).ok
        assert time.monotonic() - started < 4
        assert line.ms.commands == [f"{LAMP}/50", f"{LAMP}/50"] and line.ms.connections == 2

    line(scenario)


def test_a_starting_miniserver_does_not_empty_the_house(line, house, monkeypatch):
    async def scenario(server):
        await until(lambda: server.connected)
        lamp = next(e for e in house.catalog.entries() if e.uuid == LAMP)
        house.catalog.update(lamp.short_id, allowed=True)
        line.ms.structure = json.dumps({"LL": {"control": "data/LoxAPP3.json", "value": "", "Code": "503"}})
        await line.ms.sockets[-1].close()
        await until(lambda: line.ms.connections >= 3)
        assert not server.connected
        line.ms.structure = json.dumps(STRUCTURE)
        await until(lambda: server.connected)
        assert house.catalog.get(lamp.short_id).allowed

    monkeypatch.setattr(MiniserverClient, "_wait", lambda self, seconds: asyncio.sleep(0.05))
    line(scenario)


@pytest.mark.parametrize("command", ["jdev/sys/getkey2", "authwithtoken"])
def test_a_busy_miniserver_is_not_a_refused_login(line, house, monkeypatch, command):
    waits = []

    async def wait(self, seconds):
        waits.append(seconds)
        if len(waits) == 2:  # the first try after the restart fails
            line.ms.answers.clear()
        await asyncio.sleep(0.05)

    async def scenario(server):
        await until(lambda: server.connected)
        token = house.secrets.get(TOKEN_KEY)
        line.ms.answers[command] = 503
        await line.ms.sockets[-1].close()
        await until(lambda: line.ms.connections == 3 and server.connected)
        assert max(waits) < 60, "fifteen minutes are for a refused password"
        assert json.loads(house.secrets.get(TOKEN_KEY))["token"] == json.loads(token)["token"]
        assert line.ms.logins[-1] == "token"

    monkeypatch.setattr(MiniserverClient, "_wait", wait)
    line(scenario)


@pytest.mark.parametrize("code,login", [(4004, "password"), (4006, "token")])
def test_a_changed_user_or_an_update_signs_in_again_soon(line, code, login):
    async def scenario(server):
        await until(lambda: server.connected)
        await line.ms.sockets[-1].close(code=code)
        await until(lambda: line.ms.connections == 2 and server.connected)
        assert line.ms.logins[-1] == login

    line(scenario)


def test_a_full_disk_does_not_lock_jarvis_out_of_the_house(line, house, monkeypatch):
    """After every short break the login and the comparison of the blocks run again. They must not depend on the disk."""
    monkeypatch.setattr(house.events, "log", lambda *args: None)

    data = json.loads(line.ms.structure)
    data["controls"]["a"]["isSecured"] = True
    line.ms.structure = json.dumps(data)

    async def scenario(server):
        await until(lambda: server.connected)
        house.db.execute("PRAGMA query_only = ON")  # Every write fails, reading goes on: as on a full disk.
        try:
            await line.ms.sockets[-1].close()
            await until(lambda: line.ms.connections >= 2)
            await until(lambda: server.connected or server.error)
        finally:
            house.db.execute("PRAGMA query_only = OFF")
        assert server.connected, server.error
        assert (await server.command(DOOR, "pulse")).ok
        assert not next(e for e in house.catalog.entries() if e.uuid == LAMP).allowed

    line(scenario)


def test_a_wrong_password_waits_and_marks_old_readings(line, house):
    async def scenario(server):
        await until(lambda: server.connected)
        line.ms.password = "neu"
        line.ms.tokens.clear()
        await line.ms.sockets[-1].close()
        await until(lambda: server.status == "fehler")
        await asyncio.sleep(0.05)
        assert "Letzter bekannter Stand" in server.qualify_reading("40 %", "de")
        with pytest.raises(NotConnected, match="abgelehnt"):
            await server.command(LAMP, "on")
        assert line.ms.logins.count("wrong") == 1

    line(scenario)


def test_the_token_is_renewed_before_it_runs_out(line, house, monkeypatch):
    async def scenario(server):
        await until(lambda: server.connected)
        stored = json.loads(house.secrets.get(TOKEN_KEY))
        stored["valid_until"] = time.time() - LOX_EPOCH + 3600
        house.secrets.set(TOKEN_KEY, json.dumps(stored))
        original, naps = asyncio.sleep, []

        async def sleep(seconds, *args):
            if seconds == 3600:
                naps.append(seconds)
                if len(naps) > 1:
                    await original(30)
                return await original(0)
            return await original(seconds, *args)

        monkeypatch.setattr(asyncio, "sleep", sleep)
        task = asyncio.create_task(server._refresher(line.ms.user))
        await until(lambda: line.ms.refreshed == 1)
        await original(0.05)
        task.cancel()
        assert server.current_token() == (line.ms.user, "fresh")

    line(scenario)


class Frames:
    """Just enough of a WebSocket to feed frames to the reader."""

    def __init__(self, *frames):
        self.frames = frames

    async def __aiter__(self):
        for data in self.frames:
            yield type("Msg", (), {"type": WSMsgType.TEXT if isinstance(data, str) else WSMsgType.BINARY, "data": data})


def test_the_reader_finds_its_way_back_after_odd_frames(house):
    server = house.miniserver
    value = raw_uuid(STATE) + struct.pack("<d", 7.0)
    text = "Übergabe"
    words = raw_uuid(STATE) + bytes(16) + struct.pack("<I", len(text.encode())) + text.encode()
    words += bytes(-len(text.encode()) % 4)

    def read(*frames):
        server.values.clear()
        server.texts.clear()
        asyncio.run(server._read(Frames(*frames)))
        return dict(server.values), dict(server.texts)

    assert lox_uuid(raw_uuid(STATE)) == STATE
    # A header whose payload never came is followed by the next header.
    assert read(header(2, 48), header(2, 24), value)[0] == {STATE: 7.0}
    # Loxone's own client accepts a payload after an estimated header when the exact one is missing.
    assert read(header(2, 24, 0x80), value)[0] == {STATE: 7.0}
    assert read(header(2, 24, 0x80), header(2, 24), value)[0] == {STATE: 7.0}
    # A cut table loses only its last, incomplete entry.
    assert read(header(2, 31), value + b"\1\2\3\4\5\6\7")[0] == {STATE: 7.0}
    assert read(header(3, len(words)), words)[1] == {STATE: text}
    assert read(header(3, len(words) - 5), words[:-5])[1] == {STATE: words[36:-5].decode("utf-8", "replace")}
    assert read(b"", b"\3", header(7, 0), header(2, 24), value)[0] == {STATE: 7.0}


def test_not_a_number_is_no_reading(dry_house):
    house, _area, _sent = dry_house
    house.miniserver.values.update({"s-tout": float("nan"), "s-jal-wzs": float("inf")})
    entries = {e.name: e for e in house.catalog.entries()}
    state = house.miniserver.state
    assert house.catalog.describe_state(entries["Außentemperatur"], state) == ""
    assert house.catalog.describe_state(entries["Jalousie Wohnzimmer Süd"], state) == ""
