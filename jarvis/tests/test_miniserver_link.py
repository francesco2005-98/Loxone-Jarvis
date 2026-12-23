"""The line to the Miniserver, against a small local stand-in that speaks just enough of the protocol."""

import asyncio
import json
import time

import pytest
from aiohttp import WSMsgType, web

from jarvis.loxone import client as client_module
from jarvis.loxone import protocol as p
from jarvis.loxone.client import MiniserverClient, NotConnected


class Standin:
    """Answers the structure and commands. Login is skipped in the client, it has its own tests."""

    def __init__(self):
        self.commands, self.connections = [], 0
        self.structure_delay, self.silent = 0.0, False

    async def key(self, request):
        return web.json_response({"LL": {"control": "", "value": "KEY", "Code": "200"}})

    async def ws(self, request):
        ws = web.WebSocketResponse(protocols=("remotecontrol",))
        await ws.prepare(request)
        self.connections += 1
        async for msg in ws:
            if msg.type != WSMsgType.TEXT or self.silent:
                continue
            if msg.data == "keepalive":
                await ws.send_bytes(bytes([3, 6, 0, 0, 0, 0, 0, 0]))
            elif msg.data == "data/LoxAPP3.json":
                await asyncio.sleep(self.structure_delay)
                await ws.send_str(json.dumps({"msInfo": {"msName": "Test"}, "rooms": {}, "cats": {}, "controls": {}}))
            else:
                self.commands.append(msg.data)
                await ws.send_str(json.dumps({"LL": {"control": msg.data, "value": "1", "Code": "200"}}))
        return ws


@pytest.fixture
def link(house, monkeypatch):
    standin = Standin()

    async def no_login(self, user, password):
        return None

    monkeypatch.setattr(MiniserverClient, "_authenticate", no_login)
    monkeypatch.setattr(p, "load_public_key", lambda text: None)
    monkeypatch.setattr(p, "Session", lambda key: None)
    house.settings.update({"loxone.user": "jarvis", "loxone.tls": False})
    house.secrets.set("loxone.password", "x")

    def run(scenario):
        async def go():
            app = web.Application()
            app.router.add_get("/jdev/sys/getPublicKey", standin.key)
            app.router.add_get("/ws/rfc6455", standin.ws)
            runner = web.AppRunner(app, shutdown_timeout=0.1)
            await runner.setup()
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            house.settings.update({"loxone.host": f"127.0.0.1:{site._server.sockets[0].getsockname()[1]}"})
            house.miniserver.start()
            try:
                await scenario(house.miniserver, standin)
            finally:
                await house.miniserver.stop()
                await runner.cleanup()

        asyncio.run(asyncio.wait_for(go(), 20))

    return run


async def until(condition, seconds=8.0):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "took too long"
        await asyncio.sleep(0.02)


def test_a_command_while_connecting_waits_for_that_connection(link):
    async def scenario(server, standin):
        standin.structure_delay = 0.6
        await until(lambda: standin.connections == 1)
        await asyncio.sleep(0.1)
        started = time.monotonic()
        reply = await server.command("lamp", "on")
        assert reply.ok and time.monotonic() - started < 3
        assert standin.connections == 1 and standin.commands[-1].endswith("lamp/on")

    link(scenario)


def test_a_line_that_drops_while_loading_does_not_hang(link):
    async def scenario(server, standin):
        standin.structure_delay = 30
        await until(lambda: standin.connections == 1)
        await asyncio.sleep(0.1)
        await server._ws.close()
        standin.structure_delay = 0
        await until(lambda: server.connected)

    link(scenario)


def test_a_silent_line_is_noticed(link, monkeypatch):
    monkeypatch.setattr(client_module, "KEEPALIVE_SECONDS", 0.1)
    monkeypatch.setattr(client_module, "KEEPALIVE_ANSWER", 0.2)

    async def scenario(server, standin):
        await until(lambda: server.connected)
        await asyncio.sleep(0.7)
        assert server.connected and standin.connections == 1, "an answered keepalive keeps the line"
        standin.silent = True
        await until(lambda: not server.connected, 15)

    link(scenario)


def test_a_refused_login_is_not_repeated_by_commands(house):
    server = house.miniserver
    server.status = "fehler"
    kicked = []
    server.reconnect = lambda: kicked.append(1)
    with pytest.raises(NotConnected):
        asyncio.run(server.command("lamp", "on"))
    assert not kicked


def test_the_wait_starts_small_again_after_a_good_connection(house, monkeypatch):
    server = house.miniserver
    house.settings.update({"loxone.host": "127.0.0.1", "loxone.user": "jarvis"})
    house.secrets.set("loxone.password", "x")
    waits = []

    async def connect(*args):
        server.status = "verbunden"
        raise ConnectionError("dropped")

    async def wait(seconds):
        waits.append(seconds)
        if len(waits) == 4:
            raise asyncio.CancelledError

    server._connect, server._wait = connect, wait
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(server._run())
    assert waits == [2.0] * 4
