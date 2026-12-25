"""Orders while the line to the Miniserver keeps breaking: a pulse never goes out twice, and "done" is never a lie."""

import asyncio
import random

import pytest

from jarvis.loxone import client as client_module

from .test_miniserver_faults import DOOR, LAMP, line, until  # noqa: F401


@pytest.mark.parametrize("seed", range(1))
def test_every_order_once_on_a_bad_line(line, monkeypatch, seed):  # noqa: F811
    monkeypatch.setattr(client_module, "COMMAND_TIMEOUT", 0.4)
    rng, ms = random.Random(seed), line.ms
    results = []

    async def scenario(client):
        await until(lambda: client.connected)

        async def order(number, uuid, cmd):
            await asyncio.sleep(rng.uniform(0, 4))
            try:
                reply = await client.command(uuid, cmd)
                results.append((f"{uuid}/{cmd}", reply.ok))
            except (RuntimeError, TimeoutError) as exc:
                results.append((f"{uuid}/{cmd}", str(exc)))

        async def trouble():
            while True:
                await asyncio.sleep(rng.uniform(0.2, 1.2))
                kind = rng.choice(["drop", "swallow", "swallow", "kick"])
                if kind == "drop" and ms.sockets:
                    await ms.sockets[-1].close()
                elif kind == "swallow":
                    ms.swallow |= {f"{LAMP}/{rng.randint(0, 40)}", f"{DOOR}/puls{rng.randint(0, 40)}"}
                else:
                    client.reconnect()

        noise = asyncio.create_task(trouble())
        await asyncio.gather(*(order(n, LAMP, str(n)) for n in range(40)), *(order(n, DOOR, f"puls{n}") for n in range(40)))
        noise.cancel()
        await until(lambda: client.connected)
        assert (await client.command(LAMP, "on")).ok, "the line is usable afterwards"

    line(scenario)
    assert len(results) == 80
    for command, outcome in results:
        sent = ms.commands.count(command)
        if "puls" in command:
            assert sent <= 1, f"{command} went out {sent} times"
        if outcome is True:
            assert sent >= 1, f"{command} was confirmed and never arrived"
