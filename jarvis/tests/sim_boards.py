"""A house full of simulated microphones on a clock that jumps, for long random runs in a few seconds.

Real: MicManager, Coordinator, arbitration, Endpointer, SentenceOutput, Speech, LiveSession's neighbours.
Simulated: the boards (as the ESPHome firmware behaves), their link, the room's sound, recognition, handle_text,
Piper and the Audioserver, each slow, broken or silent now and then. Nothing leaves the process.
"""

from __future__ import annotations

import asyncio
import random
import selectors
import time
from types import SimpleNamespace

import numpy as np

from jarvis.audio import wav
from jarvis.audio.audioserver import Announcement
from jarvis.voice import coordinator as coordinator_module
from jarvis.voice import mics as mics_module
from jarvis.voice.arbitration import AreaSession
from jarvis.voice.mics import Mic
from jarvis.voice.sentence_output import current_output
from jarvis.voice.stt import Transcript

CHUNK_S = 0.12


class _JumpingSelector(selectors.DefaultSelector):
    def __init__(self):
        super().__init__()
        self.now = 1000.0

    def select(self, timeout=None):
        ready = super().select(0)
        if not ready and timeout is None:
            raise RuntimeError("everything waits and nothing will ever happen")
        if not ready and timeout > 0:
            self.now += timeout
        return ready


class JumpingLoop(asyncio.SelectorEventLoop):
    """Waiting costs nothing: when every task sleeps, the clock moves to the next timer."""

    def __init__(self):
        self._jump = _JumpingSelector()
        super().__init__(self._jump)

    def time(self):
        return self._jump.now


def _tone(amplitude: float) -> bytes:
    t = np.arange(int(16000 * CHUNK_S)) / 16000
    return (np.sin(2 * np.pi * 220 * t) * amplitude).astype("<i2").tobytes()


QUIET, VOICE, FAR = _tone(30), _tone(9000), _tone(4000)


class Sound:
    """Something audible in an area: a sentence, with the words recognition will hear."""

    def __init__(self, area: str, text: str, start: float, end: float):
        self.area, self.text, self.start, self.end = area, text, start, end


class Board:
    """The board as its firmware behaves: wake word, stream, end of run, and back to the wake word."""

    def __init__(self, sim: "Sim", mic: Mic, loud: bool = True):
        self.sim, self.mic, self.loud = sim, mic, loud
        self.online = True          # reachable on the network
        self.link = None            # the client that holds its voice connection
        self.state = "off"          # off | wake | starting | streaming | stopping
        self.enabled = True
        self.sends = True           # False: a broken microphone or a lost stream
        self.stream = 0
        self.dead_until = 0.0       # holds on to a dead link until then
        self.gap_until = 0.0        # no radio until then
        self.held: list[bytes] = []
        self.firmware = "1.0.5" if loud else "1.0.4"  # houses with both

    def attach(self, client):
        self.link = client
        self._later(1.0, self._wake_on)

    def detach(self):
        self.link = None
        self.stream += 1
        self.state = "off"

    def _later(self, delay, call):
        link = self.link

        def fire():
            if self.link is link and link is not None:
                call()

        asyncio.get_running_loop().call_later(delay, fire)

    def _wake_on(self):
        if self.state in ("off", "stopping") and self.enabled:
            self.state = "wake"

    def switch(self, on: bool):
        self.enabled = on
        if not on and self.state == "wake":
            self.state = "off"
        elif on and self.state == "off":
            self._later(0.1, self._wake_on)

    def hears_wake(self) -> bool:
        if self.link is None or self.state != "wake":
            return False
        self._start("jarvis")
        return True

    def listen(self):
        """The "listen" action. A board that is not idle drops the call without a word."""
        if self.link is not None and self.state in ("wake", "off"):
            self._start(None)

    def _start(self, wake_word):
        self.state = "starting"
        self.stream += 1
        stream, link = self.stream, self.link
        called = self.sim.loop.time()

        async def go():
            await asyncio.sleep(self.sim.rng.uniform(0.02, 0.15))
            if self.link is not link or self.stream != stream:
                return
            port = await link.handlers["handle_start"]("conv", 0, None, wake_word)
            if wake_word:
                self.sim.note("wake", self.mic, port)
            if self.link is not link or self.stream != stream or self.state != "starting":
                return
            if port is None:
                self._end()
                return
            self.state = "streaming"
            if wake_word and self.mic.before_ms and self.sends:
                self.held.append(self.sim.sound_since(self, called - 0.2))  # see firmware/components/pre_roll
            while self.link is link and self.stream == stream and self.state == "streaming":
                if self.sends:
                    await self._deliver(link, self.sim.sound_at(self))
                await asyncio.sleep(CHUNK_S)

        asyncio.ensure_future(go())

    async def _deliver(self, link, chunk):
        """Without radio the board keeps the first 0.2 s in its network stack and the last 0.5 s in its ring; the rest is
        lost. What it kept arrives in one go."""
        self.held.append(chunk)
        if asyncio.get_running_loop().time() < self.gap_until:
            if len(self.held) > 6:
                del self.held[2]
            return
        held, self.held = self.held, []
        for piece in held:
            await link.handlers["handle_audio"](piece)

    def event(self, name):
        self.sim.note(name, self.mic, self.state)
        if name == "RUN_END" and self.sim.rng.random() < self.sim.trouble["run_end_lost"]:
            return
        if name == "RUN_END" and self.state in ("starting", "streaming"):
            self._end()

    def _end(self):
        self.sim.note("end", self.mic)
        self.state = "stopping"
        self._later(0.15, self._wake_on)


class Client:
    """What aioesphomeapi would be: one connection to one board."""

    def __init__(self, sim, board):
        self.sim, self.board = sim, board
        self.handlers = {}
        self.open = False
        self.session = 0

    async def device_info_and_list_entities(self):
        session = self.session
        await asyncio.sleep(0.05)
        if self.session != session or self.sim.rng.random() < self.sim.trouble["setup"]:
            raise TimeoutError("no answer")
        entities = [type("SwitchInfo", (), {"object_id": "wake_word_enabled", "key": 1})(),
                    type("NumberInfo", (), {"object_id": "wake_word_sensitivity", "key": 2})()]
        info = SimpleNamespace(project_version=self.board.firmware, esphome_version="1")
        return info, entities, [SimpleNamespace(name="listen")]

    def subscribe_voice_assistant(self, **handlers):
        self.handlers = handlers
        self._subscribe()
        return lambda: None

    def _subscribe(self):
        board = self.board
        if board.link is not None and board.link is not self and board.link.open:
            self.sim.fail(f"{board.mic.id}: a second connection asks for the microphone")
        elif board.link is None and asyncio.get_running_loop().time() >= board.dead_until:
            board.attach(self)
        # Otherwise the firmware refuses without a word: it takes one voice client and still has one.

    def _get_connection(self):
        if not self.open:
            raise RuntimeError("not connected")
        return SimpleNamespace(send_message=lambda message: self._subscribe())

    def send_voice_assistant_event(self, event, data):
        if self.board.link is self:
            self.board.event(event.name.removeprefix("VOICE_ASSISTANT_"))

    def switch_command(self, key, state):
        if self.board.link is self:
            self.board.switch(state)

    def number_command(self, key, value):
        pass

    def send_keepalive_now(self):
        pass

    async def execute_service(self, service, data):
        if not self.open:
            raise RuntimeError("not connected")
        if service.name == "listen" and self.sim.rng.random() >= self.sim.trouble["listen"]:
            self.board.listen()

    async def disconnect(self, force=False):
        await asyncio.sleep(self.sim.rng.choice([0, 0, 0.5]))
        self.close()

    def close(self):
        self.open = False
        self.session += 1
        if self.board.link is self:
            self.board.detach()


class Reconnect:
    """aioesphomeapi.ReconnectLogic in short: dial, tell, dial again."""

    def __init__(self, *, client, on_connect, on_disconnect, name):
        self.client, self.on_connect, self.on_disconnect = client, on_connect, on_disconnect
        self.stopped = True
        client.board.dialler.add(self)

    async def start(self):
        self.stopped = False
        self._dial(0.05)

    def _dial(self, delay):
        asyncio.get_running_loop().call_later(delay, lambda: asyncio.ensure_future(self._try()))

    async def _try(self):
        if self.stopped or self.client.open:
            return
        if not self.client.board.online:
            self._dial(1.0)
            return
        self.client.open = True
        await self.on_connect()

    async def lost(self):
        if not self.client.open:
            return
        self.client.close()
        await self.on_disconnect(False)
        if not self.stopped:
            self._dial(0.5)

    async def stop(self):
        self.stopped = True

    def notify_device_seen(self):
        self._dial(0.0)


class Player:
    """The Audioserver: uploads, starts, ends, and now and then does none of it."""

    def __init__(self, sim):
        self.sim = sim
        self.played: list[tuple[float, str]] = []
        self.count = 0

    async def warm(self, zone):
        await asyncio.sleep(0.02)

    async def player_for(self, zone):
        return int(zone.details["playerid"]), None

    async def preload(self, targets, data):
        await asyncio.sleep(0.05)

    def event_active(self, player):
        return False

    async def announce(self, targets, data):
        rng, trouble = self.sim.rng, self.sim.trouble
        await asyncio.sleep(rng.choice([0.05, 0.2, 1.5]))
        if rng.random() < trouble["announce"]:
            raise RuntimeError("Audioserver antwortet nicht")
        self.count += 1
        item = Announcement(f"f{self.count}", {t[0] for t in targets})
        if rng.random() < trouble["silent"]:
            return item  # never starts
        text, seconds = self.sim.voices[data]
        loop = asyncio.get_running_loop()

        def begin():
            if item.finished.is_set():
                return  # cut before the first word
            item.began.set()
            for player in item.players:
                self.played.append((loop.time(), player, text))

        loop.call_later(0.2, begin)
        if rng.random() >= trouble["endless"]:
            loop.call_later(0.2 + seconds, item.finished.set)
        return item

    async def cut(self, announcement, wait=1.5):
        await asyncio.sleep(0.05)
        announcement.finished.set()
        return True


class Sim:
    """Drives the house. Everything random comes from one seed."""

    CALM = dict.fromkeys(("setup", "listen", "announce", "silent", "endless", "stt_error", "stt_hang", "stt_empty", "piper",
                          "brain_error", "brain_hang", "run_end_lost", "half_open"), 0.0)

    def __init__(self, house, monkeypatch, seed: int, trouble: dict | None = None, areas=(1, 2)):
        self.house, self.rng = house, random.Random(seed)
        self.loop = JumpingLoop()
        self.trouble = {**self.CALM, **(trouble or {})}
        self.sounds: list[Sound] = []
        self.voices: dict[bytes, tuple[str, float]] = {}
        self.failures: list[str] = []
        self.history: list[str] = []
        self.replies = 0
        self.boards: list[Board] = []
        self.handled: list[tuple[str, str]] = []
        self._patch(monkeypatch)
        self.loop.set_exception_handler(lambda loop, context: self.fail(f"lost error: {context.get('message')} "
                                                                        f"{context.get('exception')!r}"))
        number = 0
        for index, count in enumerate(areas):
            area = house.areas.create(f"Bereich {index}")
            house.coordinator.sessions[area.id] = AreaSession(area.id, clock=self.loop.time)
            for _ in range(count):
                number += 1
                mic = Mic(f"m{number}", f"jarvis-mic-{number}", f"Mikrofon {number}", "aa:bb:cc:dd:ee:ff", f"10.0.0.{number}",
                          area.id, None, None)
                house.mics.mics[mic.id] = mic
                house.secrets.set(mics_module.KEY_PREFIX + mic.id, "key")
                board = Board(self, mic, loud=number % 2 == 1)
                board.dialler = set()
                self.boards.append(board)
        self.back = 0.0
        self.zones = {a.id: SimpleNamespace(details={"playerid": i + 1}, name=a.name) for i, a in enumerate(house.areas.list())}

    # ---------------------------------------------------------- the world
    def _patch(self, monkeypatch):
        import aioesphomeapi

        house, loop = self.house, self.loop
        real_time = time.time
        offset = real_time() - loop.time()
        monkeypatch.setattr(time, "monotonic", loop.time)
        monkeypatch.setattr(time, "time", lambda: loop.time() + offset)
        monkeypatch.setattr("jarvis.voice.timing.monotonic", loop.time)

        async def inline(function, /, *args, **kwargs):
            return function(*args, **kwargs)

        monkeypatch.setattr(asyncio, "to_thread", inline)
        # Dataclass defaults keep the real clock they were defined with.
        real_run = coordinator_module.Run
        monkeypatch.setattr(coordinator_module, "Run", lambda *a, **k: real_run(
            *a, **{"started": loop.time(), "heard_at": loop.time(), **k}))
        house.settings.update({"voice.free_followup": self.rng.random() < 0.5})
        by_name = lambda host: next(b for b in self.boards if b.mic.host == host)  # noqa: E731
        monkeypatch.setattr(aioesphomeapi, "APIClient", lambda host, *a, **k: Client(self, by_name(host)))
        monkeypatch.setattr(aioesphomeapi, "ReconnectLogic", Reconnect)
        self.player = house.audioserver
        self.player = Player(self)
        house.audioserver = self.player
        house.zone_of = lambda area: self.zones.get(area.id)
        house.brain.prewarm = lambda: None
        house.speech.render = self._render
        house.coordinator._transcribe = self._transcribe
        house.coordinator.handle_text = self._handle

    def fail(self, text):
        self.failures.append(f"{self.loop.time():.2f} {text}")

    def note(self, *items):
        self.history.append(f"{self.loop.time():.2f} " + " ".join(getattr(i, "id", None) or str(i) for i in items))

    @property
    def clock(self) -> float:
        """The moment whose sound is asked for."""
        return self.loop.time() - self.back

    def sound_since(self, board: Board, start: float) -> bytes:
        """What was to be heard at a board from `start` until now."""
        size = round((self.loop.time() - start) * 16000) * 2
        sound = b""
        while len(sound) < size:
            self.back += CHUNK_S
            sound = self.sound_at(board) + sound
        self.back = 0.0
        return sound[-size:]

    def sound_at(self, board: Board) -> bytes:
        now = self.clock
        speaking = any(s.area == board.mic.area_id and s.start <= now < s.end for s in self.sounds)
        return (VOICE if board.loud else FAR) if speaking else QUIET

    async def _render(self, text, lang, lead_ms=None):
        await asyncio.sleep(self.rng.choice([0.05, 0.3, 1.0]))
        if self.rng.random() < self.trouble["piper"]:
            raise RuntimeError("Piper antwortet nicht")
        seconds = max(0.3, len(text) * 0.05)
        pcm = wav.Pcm(np.frombuffer(text.encode("utf-16-le").ljust(4, b"\0"), dtype=np.int16), 24000)
        pcm = SimpleNamespace(samples=pcm.samples, rate=24000, duration=seconds)
        self.voices[wav.encode(pcm)] = (text, seconds)
        return pcm

    async def _transcribe(self, audio, area_id=None):
        rng, trouble = self.rng, self.trouble
        end = self.loop.time()
        begin = end - len(audio) / 32000 - 0.3
        heard = [s for s in self.sounds if s.area == area_id and s.start < end and s.end > begin]
        self.note("stt", area_id, f"{len(audio) / 32000:.2f} s", [s.text for s in heard])
        await asyncio.sleep(rng.choice([0.1, 0.1, 0.6]))
        roll = rng.random()
        if roll < trouble["stt_error"]:
            raise RuntimeError("Erkennung kaputt")
        if roll < trouble["stt_error"] + trouble["stt_hang"]:
            await asyncio.sleep(60)
        if not heard or rng.random() < trouble["stt_empty"]:
            return audio, Transcript("", "de", -9.0, 1.0)
        return audio, Transcript(" ".join(s.text for s in heard), "de", 0.0, 0.0)

    async def _handle(self, session, area, text, lang, person_id, origin="", followup=False, hold=None):
        rng = self.rng
        self.replies += 1
        name = f"Antwort {self.replies}"
        self.handled.append((area.id, text))
        roll = rng.random()
        if roll < self.trouble["brain_error"]:
            await asyncio.sleep(rng.choice([0, 2]))
            raise RuntimeError("Gemini kaputt")
        if roll < self.trouble["brain_error"] + self.trouble["brain_hang"]:
            await asyncio.sleep(10_000)
        session.pending = None
        if followup and rng.random() < 0.3:
            return "", []
        kind = rng.choice(["quick", "quick", "slow", "stream", "stream", "ask", "hold"])
        if kind == "stream":
            output = current_output.get()

            async def read():
                parts = []
                for index in range(rng.randint(1, 5)):
                    await asyncio.sleep(rng.choice([0.05, 0.8, 3]))
                    output.put(f"{name} Satz {"rot blau gelb rosa lila".split()[index]}.")
                    parts.append(f"{name} Satz {"rot blau gelb rosa lila".split()[index]}.")
                    if rng.random() < self.trouble["brain_error"]:
                        output.put("Die Antwort wurde unterbrochen.", force=True)
                        return " ".join(output.sentences)
                return " ".join(parts)

            return await output.receive(read()), []
        if kind in ("slow", "hold"):
            if kind == "hold":
                current_output.get().offer_hold(hold)
            await asyncio.sleep(rng.uniform(1, 9))
        return name + (" - soll ich?" if kind == "ask" else " ist erledigt."), []

    # -------------------------------------------------------------- acting
    def say(self, area_id: str, text: str, *, wake: bool = True, pause: float = 0.1, length: float = 1.2) -> list[Board]:
        """Someone speaks. The boards of the area hear "Jarvis" a moment apart; the sentence follows."""
        now = self.loop.time()
        woken = []
        if wake:
            for board in self.boards:
                if board.mic.area_id == area_id and board.link is not None and board.state == "wake":
                    woken.append(board)
                    self.loop.call_later(self.rng.uniform(0, 0.25), board.hears_wake)
        self.sounds = [s for s in self.sounds if s.end > now - 60]
        # A stream that is already open hears the wake word too, with words before the sentence or without.
        self.sounds.append(Sound(area_id, text, now if wake else now + 0.3 + pause, now + 0.3 + pause + length))
        self.note("say", area_id, repr(text), "wake" if wake else "", [b.mic.id for b in woken])
        return woken

    async def drop(self, board: Board, seconds: float) -> None:
        self.note("link lost", board.mic)
        board.online = False
        for logic in list(board.dialler):
            await logic.lost()
        if self.rng.random() < self.trouble["half_open"]:
            board.dead_until = self.loop.time() + self.rng.uniform(5, 150)
        self.loop.call_later(seconds, setattr, board, "online", True)

    # ------------------------------------------------------------ checking
    async def settle(self, seconds: float = 200.0) -> None:
        """Let everything come to rest, then nothing may be left over."""
        for board in self.boards:
            board.sends = True
        await asyncio.sleep(seconds)
        co = self.house.coordinator
        for area_id, session in co.sessions.items():
            if session.phase.value != "idle":
                self.fail(f"{area_id} still {session.phase.value}")
            if session.pending is not None:
                self.fail(f"{area_id} keeps a pending action")
            if session.awaiting_command:
                self.fail(f"{area_id} still waits for a command")
        if co.runs:
            self.fail(f"runs left: { {k: r.state for k, r in co.runs.items()} }")
        if co.speaking or co._streams or self.house.speech._cuts:
            self.fail(f"still speaking: {co.speaking} {list(co._streams)} {list(self.house.speech._cuts)}")
        for area_id, lock in self.house.speech._locks.items():
            if lock.locked():
                self.fail(f"{area_id}: announcement lock held")
        for board in self.boards:
            if board.state != "wake":
                self.fail(f"{board.mic.id} is deaf: {board.state}, link {board.link is not None}, connected {board.mic.connected}")
            elif not board.mic.connected or board.mic.client is not board.link:
                self.fail(f"{board.mic.id}: the server does not use the link the board has")
        left = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
        if left:
            self.fail(f"tasks left: {[t.get_name() + ' ' + str(t.get_coro()) for t in left]}")
        spoken = [text for _, _, text in self.player.played if text.startswith("Antwort")]
        seen = set()
        for text in spoken:
            for sentence in text.split(".") if "Satz" in text else [text]:
                sentence = sentence.strip()
                if sentence.startswith("Antwort") and sentence in seen:
                    self.fail(f"spoken twice: {sentence}")
                seen.add(sentence)

    def run(self, scenario) -> None:
        async def whole():
            await self.house.mics_start()
            await asyncio.sleep(3)
            await scenario()

        async def start_mics():
            for mic in list(self.house.mics.mics.values()):
                await self.house.mics._connect(mic)

        self.house.mics_start = start_mics
        asyncio.set_event_loop(self.loop)
        try:
            self.loop.run_until_complete(whole())
        finally:
            for task in asyncio.all_tasks(self.loop):
                task.cancel()
            self.loop.run_until_complete(asyncio.sleep(0))
            asyncio.set_event_loop(None)
            self.loop.close()
