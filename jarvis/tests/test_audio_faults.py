"""The Audioserver and the voice when something goes wrong, against a stand-in server and a stand-in Piper on loopback."""

import asyncio
import io
import json
import time
import wave

import numpy as np
import pytest
from aiohttp import WSMsgType, web
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from jarvis.audio import audioserver as audio_module
from jarvis.audio import speech as speech_module
from jarvis.audio import tts as tts_module
from jarvis.audio import wav
from jarvis.audio.audioserver import AudioserverClient, AudioserverError, Audioservers, AudioserverTimeout
from jarvis.audio.tts import Piper, TtsError
from jarvis.loxone.structure import parse

PEM = rsa.generate_private_key(public_exponent=65537, key_size=2048).public_key().public_bytes(
    serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()


def tone(seconds=0.2, rate=22050):
    out = io.BytesIO()
    with wave.open(out, "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(rate)
        target.writeframes((np.sin(np.arange(int(rate * seconds)) / 10) * 3000).astype("<i2").tobytes())
    return out.getvalue()


class Server:
    """Uploads, playback events, music, and the ways in which they go wrong."""

    def __init__(self):
        self.commands, self.uploads, self.sockets, self.files = [], [], [], set()
        self.refuse: set[int] = set()  # players that say false
        self.mute: list[str] = []  # commands that get no answer
        self.late: dict[str, float] = {}  # seconds an answer to this command is late
        self.silent = 0  # announcements that are confirmed and never start
        self.length = 0.15
        self.music: dict[int, bool] = {}
        self.greeting_delay = 0.0
        self.upload_delay = 0.0
        self.playing: dict[int, str] = {}

    async def event(self, player, **data):
        for ws in self.sockets:
            if not ws.closed:
                await ws.send_str(json.dumps({"audio_event": [{"playerid": player, **data}]}))

    async def put(self, request):
        await request.read()
        self.uploads.append(request.match_info["name"])
        await asyncio.sleep(self.upload_delay)
        self.files.add(request.match_info["name"])
        return web.Response()

    async def run(self, name, player):
        self.playing[player] = name
        await self.event(player, mode="play", eventype=7, audiopath=f"file:///audioupload/{name}")
        until = time.monotonic() + self.length
        while time.monotonic() < until and self.playing.get(player) == name:
            await asyncio.sleep(0.01)
        self.playing.pop(player, None)
        await self.event(player, mode="play" if self.music.get(player) else "stop")

    async def ws(self, request):
        ws = web.WebSocketResponse(protocols=("remotecontrol",))
        await ws.prepare(request)
        self.sockets.append(ws)
        await asyncio.sleep(self.greeting_delay)
        await ws.send_str("LWSS V 17.2 | Session-Token:ABC")
        jobs = set()
        async for msg in ws:
            if msg.type == WSMsgType.TEXT:
                job = asyncio.create_task(self.answer(ws, msg.data))
                jobs.add(job)
                job.add_done_callback(jobs.discard)
        return ws

    async def answer(self, ws, cmd):
        self.commands.append(cmd if not cmd.startswith("secure/") else "secure")
        parts = cmd.split("/")
        reply = {"command": cmd}
        if cmd.startswith("audio/cfg/getkey"):
            reply["getkey_result"] = [{"pubkey": PEM.replace("\n", "")}]
        elif cmd.startswith("secure/authenticate"):
            reply["authenticate_result"] = "authentication successful"
        elif "getplayersdetails" in cmd:
            reply["getplayersdetails_result"] = []
        elif "playuploadedfile" in cmd:
            player = int(parts[4].split("#")[0])
            reply["playuploadedfile_result"] = player not in self.refuse
            if player not in self.refuse and parts[3] in self.files:
                if self.silent:
                    self.silent -= 1
                else:
                    asyncio.ensure_future(self.run(parts[3], player))
        elif parts[-1] in ("pause", "play"):
            player = int(parts[1])
            if player in self.playing:
                self.playing.pop(player)
            else:
                self.music[player] = parts[-1] == "play"
                await self.event(player, mode="play" if self.music[player] else "stop")
            reply[f"{parts[-1]}_result"] = True
        else:
            reply["getroomfavs_result" if "roomfavs" in cmd else "other_result"] = [{"items": [{"slot": 1, "name": cmd}]}]
        if cmd in self.mute:
            self.mute.remove(cmd)
            return
        await asyncio.sleep(self.late.pop(cmd, 0))
        if not ws.closed:
            await ws.send_str(json.dumps(reply))


class Miniserver:
    connected = True
    structure = parse({})

    def current_token(self):
        return "jarvis", "a.b.c"


class Log:
    def __init__(self):
        self.entries = []

    def log(self, kind, title, detail="", **_):
        self.entries.append((title, detail))


def with_server(monkeypatch, scenario):
    async def go():
        server = Server()
        app = web.Application()
        app.router.add_get("/", server.ws)
        app.router.add_put("/audio/cfg/upload/audioupload/add/{name}", server.put)
        runner = web.AppRunner(app, shutdown_timeout=0.1)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        monkeypatch.setattr(audio_module, "PORT", site._server.sockets[0].getsockname()[1])
        client = AudioserverClient("127.0.0.1", Miniserver(), Log(), name="Audioserver")
        client.start()
        try:
            await client.ensure_ready()
            await scenario(server, client)
        finally:
            await client.stop()
            await runner.cleanup()

    asyncio.run(asyncio.wait_for(go(), 30))


def pool_of(client):
    pool = Audioservers.__new__(Audioservers)
    pool.miniserver, pool.events, pool.clients, pool._seen, pool._started = client.miniserver, client.events, {client.address: client}, {}, False
    return pool


def test_a_late_answer_belongs_to_the_command_it_names(monkeypatch):
    async def scenario(server, client):
        first, second = "audio/cfg/getroomfavs/1/0/50", "audio/cfg/getroomfavs/2/0/50"
        server.late[first] = 0.3
        with pytest.raises(AudioserverTimeout, match="Keine Antwort") as failed:
            await client._command(first, "getroomfavs_result", timeout=0.1)
        assert "1/0/50" not in str(failed.value)
        server.late[second] = 0.4
        result = await client._command(second, "getroomfavs_result", timeout=2)
        assert result[0]["items"][0]["name"] == second, "the late answer of zone 1 is not the answer for zone 2"

    with_server(monkeypatch, scenario)


def test_one_refusing_zone_does_not_repeat_the_announcement_in_the_other(monkeypatch):
    async def scenario(server, client):
        server.refuse.add(4)
        done = await client.announce([(3, 40), (4, 40)], tone())
        await asyncio.wait_for(done.finished.wait(), 2)
        assert done.players == {3}
        assert sum("/3#" in cmd for cmd in server.commands) == 1
        assert any("Player 4 nicht möglich" in title for title, _ in client.events.entries)
        server.refuse.add(3)
        with pytest.raises(AudioserverError):
            await client.announce([(3, 40), (4, 40)], tone(0.3))
        assert not client._announcements

    with_server(monkeypatch, scenario)


def test_a_lost_answer_does_not_say_a_sentence_twice(monkeypatch):
    async def scenario(server, client):
        real = client._command

        async def short(cmd, key, timeout=8.0):
            return await real(cmd, key, 0.3)

        client._command = short
        server.length = 1.0
        data = tone()
        server.mute.append(f"audio/grouped/playuploadedfile/{audio_module.file_name(data)}/3#40")
        done = await client.announce([(3, 40)], data)
        assert done.began.is_set() and len(server.uploads) == 1
        assert sum("playuploadedfile" in cmd for cmd in server.commands) == 1

    with_server(monkeypatch, scenario)


def test_a_restarted_server_gets_the_file_again_and_nothing_counts_as_playing(monkeypatch):
    async def scenario(server, client):
        seen = []
        client.on_zone_event(lambda player, active: seen.append((player, active)))
        server.length = 5
        done = await client.announce([(3, 40)], tone())
        await asyncio.wait_for(done.began.wait(), 2)
        server.files.clear()
        client.reconnect()
        await asyncio.wait_for(done.finished.wait(), 2)
        assert seen == [(3, True), (3, False)] and not client.event_active(3)
        await client.ensure_ready()
        server.length = 0.1
        again = await client.announce([(3, 40)], tone())
        await asyncio.wait_for(again.finished.wait(), 2)
        assert len(server.uploads) == 2

    with_server(monkeypatch, scenario)


def test_waiting_for_a_sign_in_does_not_start_it_over(monkeypatch):
    async def scenario(server, client):
        server.greeting_delay = 0.4
        client.reconnect()
        await asyncio.sleep(0.1)
        await asyncio.gather(*(client.ensure_ready() for _ in range(3)))
        assert len(server.sockets) == 2

    with_server(monkeypatch, scenario)


def test_a_hanging_upload_is_tried_once(monkeypatch):
    async def scenario(server, client):
        monkeypatch.setattr(audio_module, "QUICK_FAILURE_S", 0.05)
        server.upload_delay = 0.4
        import aiohttp
        client._http = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=0.2))
        with pytest.raises(AudioserverError, match="Hochladen fehlgeschlagen"):
            await client.announce([(3, 40)], tone())
        assert len(server.uploads) == 1

    with_server(monkeypatch, scenario)


@pytest.mark.parametrize("starts", [True, False])
def test_music_goes_on_after_an_interruption(monkeypatch, starts):
    async def scenario(server, client):
        pool = pool_of(client)
        await client.play(3)
        await asyncio.sleep(0.05)
        assert client.music_playing(3)
        server.length = 5
        server.silent = 0 if starts else 1
        done = await client.announce([(3, 40)], tone())
        if starts:
            await asyncio.wait_for(done.began.wait(), 2)
        assert await pool.cut(done, wait=0.3) is starts
        await asyncio.sleep(0.05)
        assert server.music[3] is True, "the pause must not leave the room silent"

    with_server(monkeypatch, scenario)


# ------------------------------------------------------------------ the voice
def piper_with(tmp_path, house, answers, voices=("de_DE-thorsten-medium", "en_GB-alan-medium")):
    asked = []

    class Fake(Piper):
        async def _post(self, payload):
            asked.append(payload)
            answer = answers.pop(0) if len(answers) > 1 else answers[0]
            if isinstance(answer, Exception):
                raise answer
            return answer

        async def voices(self):
            return [{"id": v, "lang": v[:2]} for v in voices]

    return Fake("http://piper.invalid", house.settings, cache_dir=tmp_path), asked


def test_broken_audio_is_reported_and_never_kept(house, tmp_path):
    good = tone()
    for broken in (b"", b"RIFF", good[:len(good) // 2], tone(0)):
        piper, asked = piper_with(tmp_path, house, [broken, good])

        async def scenario():
            with pytest.raises(TtsError):
                await piper.synthesize("Sehr wohl.", "de")
            assert await piper.synthesize("Sehr wohl.", "de") == good
            await asyncio.sleep(0.05)

        asyncio.run(scenario())
        assert len(asked) == 2
        path, = tmp_path.glob("*.wav")
        path.write_bytes(good[:100])  # a power cut in the middle of writing
        again, asked = piper_with(tmp_path, house, [good])
        assert asyncio.run(again.synthesize("Sehr wohl.", "de")) == good and len(asked) == 1
        for left in tmp_path.glob("*.wav"):
            left.unlink()


def test_piper_restarting_costs_a_moment_and_not_the_answer(house, tmp_path, monkeypatch):
    import aiohttp
    monkeypatch.setattr(tts_module, "RETRY_AFTER_S", 0.01)
    piper, asked = piper_with(tmp_path, house, [aiohttp.ServerDisconnectedError(), tone()])
    assert asyncio.run(piper.synthesize("Sehr wohl.", "de")) == tone() and len(asked) == 2


def test_a_voice_that_is_gone_is_replaced(house, tmp_path):
    house.settings.update({"voice.de": "de_DE-weg-high"})
    piper, asked = piper_with(tmp_path, house, [tts_module.VoiceMissing("weg"), tone()])
    assert asyncio.run(piper.synthesize("Sehr wohl.", "de")) == tone()
    assert asked[-1]["voice"] == "de_DE-thorsten-medium"
    assert not piper._cache, "the chosen voice is asked for again next time"
    piper, _ = piper_with(tmp_path, house, [tts_module.VoiceMissing("Stimme weg")], voices=())
    with pytest.raises(TtsError):
        asyncio.run(piper.synthesize("Sehr wohl.", "de"))


def test_the_voice_cache_is_bounded_in_bytes(house, tmp_path, monkeypatch):
    monkeypatch.setattr(tts_module, "CACHE_BYTES", len(tone()) * 3)
    piper, _ = piper_with(None, house, [tone()])

    async def scenario():
        for index in range(10):
            await piper.synthesize(f"Satz {index}.", "de")

    asyncio.run(scenario())
    assert len(piper._cache) == 3


def test_a_long_answer_is_spoken_to_its_end(house):
    asked = []

    async def synthesize(text, lang, voice=None):
        asked.append(text)
        return tone(0.05)

    house.piper.synthesize = synthesize
    text = " ".join(f"Das ist Satz Nummer {index}, und er ist nicht kurz." for index in range(80))
    asyncio.run(house.speech.render(text, "de"))
    assert " ".join(asked) == text and max(map(len, asked)) <= speech_module.PIECE_CHARS
    assert speech_module._pieces("a" * 2000) == ["a" * 900, "a" * 900, "a" * 200]


class Zone:
    def __init__(self, uuid, player):
        self.uuid, self.details = uuid, {"playerid": player}
        self.name = self.room = uuid


def speaking(house, zones, length=0.05):
    """Speech with a voice and an Audioserver that take their time."""
    from jarvis.audio.audioserver import Announcement
    said, running = [], set()

    async def announce(targets, data):
        for player, *_ in targets:
            assert player not in running, "two answers at once in one zone"
            running.add(player)
        said.append(targets)
        found = Announcement(f"{len(said)}.wav", {player for player, *_ in targets})
        found.began.set()

        def end():
            running.difference_update(player for player, *_ in targets)
            found.finished.set()

        asyncio.get_running_loop().call_later(length, end)
        return found

    async def player_for(zone):
        return zone.details["playerid"], None

    async def warm(zone):
        return None

    async def render(text, lang, lead_ms=None):
        await asyncio.sleep(0.01)
        return wav.Pcm(np.zeros(2400, dtype="<i2"), 24000)

    house.zone_of = lambda area: zones[area.id]
    house.audioserver.announce, house.audioserver.player_for, house.audioserver.warm = announce, player_for, warm
    house.speech.render = render
    return said


def test_two_announcements_for_the_same_rooms_do_not_wait_for_each_other(house, monkeypatch):
    monkeypatch.setattr(speech_module, "UNMUTE_DELAY", 0.0)
    a, b, c = (house.areas.create(name) for name in ("Küche", "Bad", "Flur"))
    zones = {a.id: Zone("z1", 1), b.id: Zone("z2", 2), c.id: Zone("z1", 1)}
    said = speaking(house, zones)

    async def scenario():
        say = house.speech.say
        assert all(await asyncio.wait_for(asyncio.gather(say("Eins.", "de", [a, b]), say("Zwei.", "de", [b, a])), 3))
        said.clear()
        # Two Bereiche with the same zone: once, not twice and not never.
        assert await asyncio.wait_for(say("Drei.", "de", [a, c, a]), 3)
        assert [[player for player, *_ in targets] for targets in said] == [[1]]
        # Somebody gives up while waiting: the zones are free afterwards.
        long = asyncio.create_task(say("Vier.", "de", [b]))
        await asyncio.sleep(0.02)
        waiting = asyncio.create_task(say("Fünf.", "de", [a, b]))
        await asyncio.sleep(0.01)
        waiting.cancel()
        await long
        assert await asyncio.wait_for(say("Sechs.", "de", [a, b]), 3)
        assert not any(lock.locked() for lock in house.speech._locks.values())

    asyncio.run(scenario())


def test_an_interruption_does_not_wait_for_a_slow_voice(house, monkeypatch):
    monkeypatch.setattr(speech_module, "UNMUTE_DELAY", 0.0)
    area = house.areas.create("Küche")
    said = speaking(house, {area.id: Zone("z1", 1)})

    async def render(text, lang, lead_ms=None):
        await asyncio.sleep(5)

    house.speech.render = render

    async def scenario():
        task = asyncio.create_task(house.speech.say("Eine lange Antwort.", "de", [area]))
        await asyncio.sleep(0.05)
        assert house.speech.interrupt(area.id)
        assert await asyncio.wait_for(task, 0.5) is False
        assert not said

    asyncio.run(scenario())


def test_resampling_keeps_length_and_tone_for_every_length():
    for size in (1, 2, 4001, 22050, 44101):
        for source, target in ((22050, 24000), (16000, 24000), (44100, 16000)):
            samples = (np.sin(np.arange(size) * 2 * np.pi * 440 / source) * 8000).astype("<i2")
            out = wav.resample(wav.Pcm(samples, source), target).samples
            assert out.size == int(round(size * target / source))
            if size > 4000:
                middle = slice(out.size // 4, 3 * out.size // 4)
                wanted = np.sin(np.arange(out.size) * 2 * np.pi * 440 / target) * 8000
                assert np.abs(out[middle] - wanted[middle]).max() < 4
    started = time.perf_counter()
    wav.resample(wav.Pcm(np.ones(1323007, dtype="<i2"), 22050), 24000)
    assert time.perf_counter() - started < 0.8, "a length with a large prime factor took ten times as long"


def test_piper_keeps_only_a_few_voices_loaded(monkeypatch, tmp_path):
    import importlib.util
    import sys
    import types
    from pathlib import Path

    loaded = []
    module = types.ModuleType("piper")
    module.PiperVoice = type("PiperVoice", (), {"load": staticmethod(lambda path: loaded.append(Path(path).stem) or path)})
    module.SynthesisConfig = object
    monkeypatch.setitem(sys.modules, "piper", module)
    monkeypatch.setenv("PIPER_VOICES", str(tmp_path))
    spec = importlib.util.spec_from_file_location("piper_server", Path(__file__).parents[2] / "piper" / "server.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    names = [f"de_DE-stimme{index}-low" for index in range(5)]
    for name in names:
        (tmp_path / f"{name}.onnx").write_bytes(b"")
        server.load(name)
        server.load(names[0])
    assert len(server._cache) == server.MAX_LOADED and loaded.count(names[0]) == 1


def test_giving_up_between_two_locks_frees_the_first(house, monkeypatch):
    monkeypatch.setattr(speech_module, "UNMUTE_DELAY", 0.0)
    a, b = (house.areas.create(name) for name in ("Küche", "Bad"))
    speaking(house, {a.id: Zone("z1", 1), b.id: Zone("z2", 2)}, length=0.3)

    async def scenario():
        say = house.speech.say
        long = asyncio.create_task(say("Lang.", "de", [b]))
        await asyncio.sleep(0.05)
        waiting = asyncio.create_task(say("Wartet.", "de", [a, b]))
        await asyncio.sleep(0.05)
        waiting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting
        assert await long
        assert await asyncio.wait_for(say("Danach.", "de", [a]), 1), "the first area must be free again"

    asyncio.run(scenario())


def test_a_dead_voice_is_heard_as_such_and_no_question_counts_as_asked(house, monkeypatch, tmp_path):
    import aiohttp
    monkeypatch.setattr(speech_module, "UNMUTE_DELAY", 0.0)
    monkeypatch.setattr(tts_module, "RETRY_AFTER_S", 0.01)
    monkeypatch.setattr(speech_module, "SPARE_AFTER_S", 0.0)
    area = house.areas.create("Küche")
    render = house.speech.render
    said = speaking(house, {area.id: Zone("z1", 1)})
    house.speech.render = render
    house.piper, asked = piper_with(tmp_path, house, [tone()])

    async def scenario():
        say = house.speech.say
        assert await say("Das Licht ist an.", "de", [area])
        await asyncio.sleep(0.05)
        assert asked[-1]["text"] == tts_module.VOICE_DOWN["de"]
        count = len(asked)
        assert await say("Das Licht ist an.", "de", [area])
        await asyncio.sleep(0.05)
        assert len(asked) == count, "recorded once, not after every answer"
        said.clear()
        # A new process, and Piper is gone: only the recording on disk is left.
        house.piper, _ = piper_with(tmp_path, house, [aiohttp.ClientConnectionError("refused")])
        assert await say("Soll ich das Garagentor öffnen?", "de", [area]) is False
        assert len(said) == 1 and house.speech.last_heard is False
        assert await say("Noch ein Satz.", "de", [area]) is False
        assert len(said) == 1, "once, not for every sentence of the answer"
        said.clear()
        house.speech._spare_at = float("-inf")
        house.piper, _ = piper_with(tmp_path / "leer", house, [aiohttp.ClientConnectionError("refused")])
        assert await say("Ohne Aufnahme.", "de", [area]) is False and not said

    asyncio.run(scenario())
