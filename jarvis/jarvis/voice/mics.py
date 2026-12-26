"""XIAO ESP32-S3 Sense boards running the Jarvis ESPHome firmware.

Jarvis is the API client. Each board has its own Noise key, set once during
Pair over an all-zeros-key connection and stored encrypted. Unknown boards
are never connected.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import re
import secrets
import time
import uuid
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from .. import persona
from .arbitration import SAME_CALL_S, Earshot, Phase

if TYPE_CHECKING:
    from ..house import House

log = logging.getLogger(__name__)

API_PORT = 6053
KEY_PREFIX = "mic.key."
LISTEN_CHECK_S = 0.6
WAKE_WORDS_TIMEOUT_S = 8.0
# The firmware gives its microphone to one connection and refuses a second one without telling. After a dropout the
# board holds on to the dead link for up to 150 s; a server that is back sooner was connected and never heard a word
# until the next reconnect. Asking again a few times (seconds after the connect) settles it. Repeats do no harm.
RESUBSCRIBE_S = (5.0, 20.0, 45.0, 90.0, 160.0)
# Without radio a board keeps about half a second of sound and drops the rest. After a gap this long the sound is held
# for a moment: a board that has not caught up by then lost words, and what is left of an order may be another order.
GAP_S = 0.3
CATCH_UP_S = 0.12
LOST_S = 0.25
# A pause this long before the gap: the sentence was probably over.
PAUSE_MS = 250
# Nothing at all for this long in the middle of a word. Shorter than the coordinator's STALL_S, which would take what
# has arrived for the whole sentence.
SILENT_S = 2.2
# The comparison with the boards of other rooms comes in the first pause this long, before a sentence can end.
COMPARE_MS = 180
# So long after its last sound a stream still counts for the comparison: the louder board may have been faster.
RECENT_S = 3.0
# How long a question can be answered (handle_text of the coordinator drops it after that).
QUESTION_S = 30.0
TORN = "Verzeihung, die Verbindung zum Mikrofon ist abgerissen. Bitte sagen Sie es noch einmal."
# From this firmware on a sentence begins 200 ms before the wake word was recognised (firmware/components/pre_roll).
# The sentence end looks away a little longer than that, until the last syllable of the name is surely over.
PRE_ROLL_SINCE = (1, 0, 5)
PRE_ROLL_MS = 240
# Download, flash, restart and WiFi. A board that needs longer has a problem the next one should not get as well.
UPDATE_S = 240.0
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9\-]{1,62}$")


class PairError(RuntimeError):
    pass


@dataclass
class Mic:
    id: str
    name: str
    label: str
    mac: str
    host: str | None
    area_id: str | None
    firmware: str | None
    last_seen: float | None
    client: Any = None
    reconnect: Any = None
    connected: bool = False
    switch_key: int | None = None
    number_key: int | None = None
    button_key: int | None = None
    services: dict[str, Any] = field(default_factory=dict)
    # The wake words in its firmware, as the board reports them. None until it has answered.
    wake_words: list[str] | None = None
    unsubscribe: Any = None
    level: float = 0.0
    # Streams the board opened since start, to see whether "listen" arrived.
    starts: int = 0
    # The stream that is open, see _Stream.
    stream: Any = None
    # What the server last saw from this board: wake-ups since start, the last one, its outcome, the audio.
    diag: dict = field(default_factory=dict)
    # One link at a time: two connections to one board fight over its microphone, and the loser hears nothing.
    dialling: asyncio.Lock = field(default_factory=asyncio.Lock)
    # Setups in a row that failed, so a board that never becomes ready is not dialled without a pause.
    failures: int = 0

    @property
    def before_ms(self) -> int:
        """How much of a sentence after the wake word may still be the wake word."""
        version = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", self.firmware or "")
        return PRE_ROLL_MS if version and tuple(map(int, version.groups())) >= PRE_ROLL_SINCE else 0

    def public(self) -> dict:
        return {
            "id": self.id,
            "name": self.label,
            "device": self.name,
            "mac": self.mac,
            "host": self.host,
            "area_id": self.area_id,
            "firmware": self.firmware,
            "online": self.connected,
            "last_seen": self.last_seen,
            "diag": dict(self.diag),
            # False: the firmware does not know the name in use yet and needs the update.
            "knows_name": self.wake_words is None or persona.active() in self.wake_words,
        }


class _Stream:
    """One stream of a board on its way to the coordinator. Notices when words got lost over the radio."""

    def __init__(self, manager: "MicManager", mic: Mic, called: bool = False):
        self.manager, self.mic, self.coordinator = manager, mic, manager.house.coordinator
        self.loop = asyncio.get_running_loop()
        self.last = self.loop.time()
        self.late = 0.0  # how far the sound is behind the clock
        self.held: list[bytes] | None = None
        # The last voice before sound that was lost in a pause. Words after it belong to an order with a hole.
        self.hole: int | None = None
        self.over: Any = None  # the sentence that was given up; nothing more of it may arrive
        self.area_id = mic.area_id
        others = any(m.connected and m.area_id and m.area_id != mic.area_id for m in manager.mics.values())
        # Also without "Jarvis": while a room waits for a reply its microphone is open for what is said next door.
        self.called = called
        self.ear = Earshot() if others and mic.id not in self.coordinator.enroll else None
        self.compared = -1
        self.loop.call_later(SILENT_S, self._silent)

    def _run(self) -> Any:
        """The sentence of this board, once a voice was heard in it."""
        run = self.coordinator.runs.get(self.mic.id)
        heard = run is not None and run.state == "listening" and run.kind != "enroll" and run.endpointer.speech_started
        return run if heard else None

    def packet(self, data: bytes) -> None:
        now = self.loop.time()
        gap, self.last = now - self.last, now
        if gap >= GAP_S and self.held is None and self._run() is not None:
            self.held = []
            self.loop.call_later(CATCH_UP_S, self._caught_up, self.late, self.late + gap)
        self.late += gap - len(data) / 32000
        if self.held is not None:
            self.held.append(data)
            return
        self._deliver(data)
        if self.hole is not None and (run := self._run()) is not None and run.endpointer.last_speech_ms > self.hole:
            self._torn(run)

    def _caught_up(self, before: float, behind: float) -> None:
        if self.held is None:
            return
        if behind - self.late > 0.05 and self.late - before > LOST_S:
            self.loop.call_later(CATCH_UP_S, self._caught_up, before, self.late)  # Still coming in faster than spoken.
            return
        run = self._run()
        if run is not None and self.late - before > LOST_S:
            if run.endpointer.silence_ms < PAUSE_MS:
                self._torn(run)
                return
            self.hole = run.endpointer.last_speech_ms
        self.flush()

    def flush(self) -> None:
        held, self.held = self.held, None
        for data in held or ():
            self._deliver(data)

    def _deliver(self, data: bytes) -> None:
        if self.over is not None and self.coordinator.runs.get(self.mic.id) is self.over:
            return
        if self.ear is not None and self.over is None:
            self.ear.feed(data, self.loop.time())
            run = self._run()
            if run is not None and run.endpointer.silence_ms >= COMPARE_MS and run.endpointer.last_speech_ms != self.compared:
                self.compared = run.endpointer.last_speech_ms
                self._next_door()
                if self.over is not None:
                    return
        self.manager.pass_on(self.mic, data)

    def _next_door(self) -> None:
        """Through an open door the board of the next room hears the sentence too, and "Licht aus" would switch both rooms.
        The room where the voice is louder keeps it."""
        if not (self.called or any(mic.stream and mic.stream.called for mic in self.manager.mics.values())):
            return
        for mic in self.manager.mics.values():
            other = mic.stream
            if (mic is self.mic or other is None or other.ear is None or other.over is not None or other.area_id == self.area_id
                    or self.loop.time() - other.last > RECENT_S or not (self.called or other.called)
                    or self.called and other.called and abs(other.ear.begin - self.ear.begin) > SAME_CALL_S
                    or not self.ear.same_voice(other.ear)):
                continue
            start, end = max(self.ear.begin, other.ear.begin), min(self.ear.end, other.ear.end)
            quieter, louder = sorted((self, other), key=lambda stream: stream.loudness(start, end))
            run = self.coordinator.runs.get(quieter.mic.id)
            if run is None or run.kind == "enroll" or run.state not in ("collecting", "listening"):
                continue  # Its sentence is already being answered.
            quieter.over, quieter.held = run, None
            self.manager.house.background(self.manager.yield_to(quieter.mic, run, louder.area_id), "next door")
            if quieter is self:
                return

    def loudness(self, start: float, end: float) -> float:
        """How loud the voice is in this room: at its loudest board. That one may have lost to a clearer one further away."""
        room = [mic.stream.ear for mic in self.manager.mics.values()
                if mic.stream not in (None, self) and mic.stream.ear is not None and mic.stream.area_id == self.area_id
                and abs(mic.stream.ear.begin - self.ear.begin) <= SAME_CALL_S]
        return self.ear.level(start, end) * max((self.ear.louder(ear) for ear in room), default=1.0)

    def _silent(self) -> None:
        if self.over is not None or self.mic.stream is not self:
            return
        quiet = self.loop.time() - self.last
        if quiet < SILENT_S - 0.01:
            self.loop.call_later(SILENT_S - quiet, self._silent)
            return
        run = self._run()
        if run is not None and run.endpointer.silence_ms < PAUSE_MS:
            self._torn(run)
        elif self.mic.id in self.coordinator.runs:
            self.loop.call_later(SILENT_S, self._silent)

    def _torn(self, run: Any) -> None:
        self.over, self.held, self.hole = run, None, None
        self.manager.house.background(self.manager.torn(self.mic, run), "torn sentence")


class MicManager:
    def __init__(self, house: "House"):
        self.house = house
        self.mics: dict[str, Mic] = {}
        self._updating: Any = None

    # ------------------------------------------------------------ storage
    def load(self) -> None:
        for row in self.house.db.all("SELECT * FROM mics ORDER BY created_at"):
            mic = Mic(
                id=row["id"],
                name=row["name"],
                label=row["label"] or row["name"],
                mac=row["mac"],
                host=row["host"],
                area_id=row["bereich_id"],
                firmware=row["firmware"],
                last_seen=row["last_seen"],
            )
            self.mics[mic.id] = mic

    def _save(self, mic: Mic) -> None:
        self.house.db.execute(
            "UPDATE mics SET host=?, bereich_id=?, firmware=?, last_seen=? WHERE id=?",
            (mic.host, mic.area_id, mic.firmware, mic.last_seen, mic.id),
        )

    def in_area(self, area_id: str) -> list[Mic]:
        return [m for m in self.mics.values() if m.area_id == area_id]

    def update(self, mic_id: str, *, label: str | None = None, area_id: str | None | bool = False) -> Mic:
        mic = self.mics[mic_id]
        if label is not None:
            label = label.strip()
            if not 1 <= len(label) <= 40:
                raise ValueError("Name mit 1 bis 40 Zeichen")
            mic.label = label
            self.house.db.execute("UPDATE mics SET label=? WHERE id=?", (label, mic.id))
        if area_id is not False:
            if area_id and self.house.areas.get(area_id) is None:
                raise ValueError("Bereich unbekannt")
            mic.area_id = area_id or None
            self._save(mic)
        return mic

    # --------------------------------------------------------- connection
    async def start(self) -> None:
        self.load()
        for mic in list(self.mics.values()):
            try:
                await self._connect(mic)
            except Exception:  # noqa: BLE001
                # One board with a broken entry must not keep the others silent.
                log.exception("connecting %s failed", mic.name)
                self.house.events.log("mic", f"{mic.label} lässt sich nicht verbinden", "Bitte neu koppeln")

    async def stop(self) -> None:
        for mic in list(self.mics.values()):
            async with mic.dialling:
                await self._disconnect(mic)

    async def _connect(self, mic: Mic, instead_of: Any = None) -> None:
        async with mic.dialling:
            if self.mics.get(mic.id) is mic and (instead_of is None or mic.client is instead_of):
                await self._dial(mic)

    async def _dial(self, mic: Mic) -> None:
        from aioesphomeapi import APIClient, ReconnectLogic

        key = self.house.secrets.get(KEY_PREFIX + mic.id)
        if not mic.host or not key:
            return
        await self._disconnect(mic)
        client = APIClient(
            mic.host,
            API_PORT,
            None,
            client_info="loxone-jarvis",
            noise_psk=key,
            expected_name=mic.name,
            expected_mac=re.sub(r"[^0-9a-f]", "", mic.mac.lower()),
        )
        mic.client = client

        # An error in one of these would end the reconnecting for good and leave the board deaf until a restart.
        # A link that was replaced meanwhile has no say any more.
        async def on_connect() -> None:
            if mic.client is not client:
                return
            try:
                await self._on_connect(mic)
                mic.failures = 0
            except Exception as exc:  # noqa: BLE001
                log.exception("setting up %s failed", mic.name)
                if mic.client is not client:
                    return
                mic.connected = False
                self.house.background(self._start_over(mic, client, exc), "mic start over")

        async def on_disconnect(expected: bool) -> None:
            if mic.client is not client:
                return
            mic.connected = False
            mic.unsubscribe = None
            try:
                await self.house.coordinator.drop_mic(mic)
                self.house.events.publish({"type": "mic", "mic": mic.public()})
                if not expected:
                    self.house.events.log("mic", f"{mic.label} getrennt")
            except Exception:  # noqa: BLE001
                log.exception("disconnect of %s", mic.name)

        mic.reconnect = ReconnectLogic(
            client=client, on_connect=on_connect, on_disconnect=on_disconnect, name=mic.name
        )
        await mic.reconnect.start()

    async def _start_over(self, mic: Mic, client: Any, exc: Exception) -> None:
        """Connected, but the board never became ready: drop the link, so it is dialled again."""
        if mic.client is not client:
            return
        try:
            self.house.events.log("mic", f"{mic.label} war nicht bereit, neuer Versuch", str(exc)[:200])
        except Exception:  # noqa: BLE001
            log.exception("event log")
        delay = min(60.0, 5.0 * 2 ** (mic.failures - 1)) if mic.failures else 0.0
        mic.failures += 1
        await asyncio.sleep(delay)
        await self._connect(mic, instead_of=client)

    async def _disconnect(self, mic: Mic) -> None:
        if mic.reconnect is not None:
            try:
                await mic.reconnect.stop()
            except Exception:  # noqa: BLE001
                pass
        if mic.client is not None:
            try:
                await mic.client.disconnect()
            except Exception:  # noqa: BLE001
                pass
        mic.client = None
        mic.reconnect = None
        mic.connected = False
        # The old link reports nothing any more, so a sentence it was carrying ends here.
        try:
            await self.house.coordinator.drop_mic(mic)
        except Exception:  # noqa: BLE001
            log.exception("disconnect of %s", mic.name)

    async def _on_connect(self, mic: Mic) -> None:
        client = mic.client
        info, entities, services = await client.device_info_and_list_entities()
        mic.firmware = info.project_version or info.esphome_version
        mic.last_seen = time.time()
        mic.switch_key = mic.number_key = mic.button_key = None
        for entity in entities:
            ident = getattr(entity, "object_id", "") or getattr(entity, "name", "").lower().replace(" ", "_")
            kind = type(entity).__name__
            if kind == "SwitchInfo" and ident == "wake_word_enabled":
                mic.switch_key = entity.key
            elif kind == "NumberInfo" and ident == "wake_word_sensitivity":
                mic.number_key = entity.key
            elif kind == "ButtonInfo" and ident == "factory_reset":
                mic.button_key = entity.key
        mic.services = {s.name: s for s in services}
        coordinator = self.house.coordinator

        async def handle_start(conversation_id: str, flags: int, audio_settings: Any, wake_word: str | None):
            mic.starts += 1
            mic.stream = _Stream(self, mic, bool(wake_word))
            try:
                return await coordinator.on_start(mic, conversation_id, wake_word)
            except Exception:  # noqa: BLE001
                # Without any answer the board waits for one forever.
                log.exception("start from %s", mic.name)
                return None

        async def handle_stop(abort: bool) -> None:
            if mic.stream is not None:
                mic.stream.flush()
            await coordinator.on_stop(mic, abort)

        async def handle_audio(data: bytes, data2: bytes | None = None) -> None:
            if mic.stream is None:
                self.pass_on(mic, data)
            else:
                mic.stream.packet(data)

        mic.unsubscribe = client.subscribe_voice_assistant(
            handle_start=handle_start, handle_stop=handle_stop, handle_audio=handle_audio
        )
        mic.connected = True
        for delay in RESUBSCRIBE_S:
            asyncio.get_running_loop().call_later(delay, self._ask_for_microphone, mic, client)
        mic.diag["connected_at"] = time.time()
        self._save(mic)
        # The board keeps the wake word switch across reboots. A mute sent while it was
        # offline never arrived, so it is set again on every connect.
        self.mute(mic, False)
        self.apply_sensitivity(mic)
        mic.wake_words = None
        self.apply_wake_word(mic)
        address = self.house.device_url()
        if address and "set_server_url" in mic.services:
            try:
                await client.execute_service(mic.services["set_server_url"], {"server_url": address})
            except Exception:  # noqa: BLE001
                log.info("set_server_url failed for %s", mic.name, exc_info=True)
        self.house.events.publish({"type": "mic", "mic": mic.public()})
        self.house.events.log("mic", f"{mic.label} verbunden", mic.host or "")

    def pass_on(self, mic: Mic, data: bytes) -> None:
        try:
            self.house.coordinator.on_audio(mic, data)
        except Exception as exc:  # noqa: BLE001
            log.exception("audio from %s", mic.name)
            self.house.coordinator.broken_run(mic, exc)

    async def torn(self, mic: Mic, run: Any) -> None:
        """Words of this sentence got lost. "Licht in der Küche aus" without its middle switches the wrong light, so
        nothing is switched, and whoever spoke to Jarvis hears why."""
        coordinator = self.house.coordinator
        if coordinator.runs.get(mic.id) is not run or run.state != "listening":
            return
        session = coordinator.session(run.area_id)
        asked = session.expects_reply()
        addressed = run.kind == "command" or run.named or asked
        if asked:
            coordinator._replace_run(mic.id)
            session.release()  # The question stays open for the answer said again.
            coordinator._phase(run.area_id)
        else:
            await coordinator.on_stop(mic, True)
        self.send(mic, "RUN_END")
        coordinator._nothing(mic, "Ton vom Mikrofon mitten im Satz verloren", "Das WLAN am Mikrofon hatte eine Lücke.")
        if asked:
            await self._ask_again(run, session)
        elif addressed:
            coordinator._tell(run.area_id, TORN)

    async def _ask_again(self, run: Any, session: Any) -> None:
        coordinator, area = self.house.coordinator, self.house.areas.get(run.area_id)
        if area is None:
            return
        line, gen = persona.voiced(TORN), coordinator._generation(area.id)
        coordinator._note_said(area.id, line)
        await self.house.speech.say(line, "de", [area])
        if not coordinator._fresh(area.id, gen) or session.phase != Phase.IDLE:
            return  # Somebody said "Jarvis" meanwhile.
        seconds = float(self.house.settings.get("voice.followup_s")) or 8
        if session.pending is not None:
            seconds = min(seconds, session.pending.created + QUESTION_S - time.monotonic())
        if seconds < 1:
            session.reset()
            return
        await coordinator._await_reply(area, run, seconds)

    async def yield_to(self, mic: Mic, run: Any, area_id: str) -> None:
        coordinator = self.house.coordinator
        if coordinator.runs.get(mic.id) is not run:
            return
        area = self.house.areas.get(area_id)
        reason = f"Derselbe Satz war im Bereich {area.name if area else '?'} lauter, er gilt dort"
        if run.kind == "followup" and (here := self.house.areas.get(run.area_id)) is not None:
            coordinator._replace_run(mic.id)
            self.send(mic, "RUN_END")
            await coordinator._drop(here, run, reason)  # The window for a reply stays open here.
            return
        await coordinator.on_stop(mic, True)
        self.send(mic, "RUN_END")
        coordinator._nothing(mic, reason)

    def _ask_for_microphone(self, mic: Mic, client: Any) -> None:
        """The same subscription once more, on the same connection (see RESUBSCRIBE_S)."""
        if mic.client is not client or not mic.connected:
            return
        from aioesphomeapi.api_pb2 import SubscribeVoiceAssistantRequest
        from aioesphomeapi.model import VoiceAssistantSubscriptionFlag

        try:
            client._get_connection().send_message(
                SubscribeVoiceAssistantRequest(subscribe=True, flags=VoiceAssistantSubscriptionFlag.API_AUDIO))
        except Exception:  # noqa: BLE001
            log.debug("subscribing %s again failed", mic.name, exc_info=True)

    # --------------------------------------------------------------- pair
    async def pair(self, host: str, device_name: str) -> Mic:
        from aioesphomeapi import ZERO_NOISE_PSK, APIClient

        device_name = device_name.strip().lower()
        if not NAME_RE.match(device_name):
            raise PairError("Gerätename ungültig")
        client = APIClient(host, API_PORT, None, client_info="loxone-jarvis", noise_psk=ZERO_NOISE_PSK)
        try:
            await asyncio.wait_for(client.connect(login=False), timeout=15)
            info = await client.device_info()
            if info.name != device_name:
                raise PairError(f"Unter {host} meldet sich {info.name}, nicht {device_name}")
            if "jarvis" not in (info.project_name or ""):
                raise PairError("Auf dem Board läuft nicht die Jarvis-Firmware")
            if not info.api_encryption_provisionable:
                raise PairError("Das Board hat schon einen Schlüssel. Erst „Werkseinstellungen“ oder neu flashen.")
            key = base64.b64encode(secrets.token_bytes(32))
            if not await client.noise_encryption_set_key(key):
                raise PairError("Das Board hat den Schlüssel abgelehnt")
            mac = info.mac_address.lower()
        except PairError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise PairError(f"Board unter {host} nicht erreichbar: {exc}") from exc
        finally:
            try:
                await client.disconnect(force=True)
            except Exception:  # noqa: BLE001
                pass

        existing = next((m for m in self.mics.values() if m.mac == mac), None)
        if existing:
            async with existing.dialling:
                await self._disconnect(existing)
            mic = existing
            mic.host = host
            mic.name = device_name
            self.house.db.execute("UPDATE mics SET name=?, host=? WHERE id=?", (device_name, host, mic.id))
        else:
            mic = Mic(
                id=uuid.uuid4().hex[:10],
                name=device_name,
                label=f"Mikrofon {len(self.mics) + 1}",
                mac=mac,
                host=host,
                area_id=None,
                firmware=info.project_version,
                last_seen=time.time(),
            )
            self.house.db.execute(
                "INSERT INTO mics(id, name, label, mac, host, bereich_id, firmware, last_seen, created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (mic.id, mic.name, mic.label, mic.mac, mic.host, None, mic.firmware, mic.last_seen, time.time()),
            )
            self.mics[mic.id] = mic
        self.house.secrets.set(KEY_PREFIX + mic.id, key.decode("ascii"))
        self.house.events.log("mic", f"{mic.label} gekoppelt", device_name)
        await asyncio.sleep(0.5)
        await self._connect(mic)
        return mic

    async def hello(self, device_name: str, host: str, version: str | None) -> bool:
        """A board reports its address after boot. Only known boards are considered."""
        mic = next((m for m in self.mics.values() if m.name == device_name), None)
        if mic is None:
            return False
        mic.last_seen = time.time()
        if mic.connected:
            # It says hello although the link looks fine: it rebooted, or somebody else uses its name.
            # The check now finds a dead link in seconds; the address only changes once the link is gone.
            try:
                mic.client.send_keepalive_now()
            except Exception:  # noqa: BLE001
                log.debug("keepalive failed", exc_info=True)
        elif mic.host != host:
            mic.host = host  # stored once the board with the right key answered there
            await self._connect(mic)
        elif mic.dialling.locked():
            pass  # Already being dialled.
        elif mic.reconnect is None:
            await self._connect(mic)
        else:
            mic.reconnect.notify_device_seen()
        return True

    async def remove(self, mic_id: str) -> None:
        mic = self.mics.get(mic_id)
        if mic is None:
            return
        if mic.connected and mic.button_key is not None:
            try:
                mic.client.button_command(mic.button_key)
                await asyncio.sleep(0.3)
            except Exception:  # noqa: BLE001
                pass
        self.mics.pop(mic.id, None)  # First, so nothing dials it again.
        async with mic.dialling:
            await self._disconnect(mic)
        self.house.secrets.delete(KEY_PREFIX + mic.id)
        self.house.db.execute("DELETE FROM mics WHERE id = ?", (mic.id,))

    # ------------------------------------------------------------ control
    def send(self, mic: Mic, event: str, data: dict[str, str] | None = None) -> None:
        from aioesphomeapi import VoiceAssistantEventType

        if not mic.connected or mic.client is None:
            return
        try:
            mic.client.send_voice_assistant_event(getattr(VoiceAssistantEventType, f"VOICE_ASSISTANT_{event}"), data)
        except Exception:  # noqa: BLE001
            log.debug("send %s to %s failed", event, mic.name, exc_info=True)

    def mute(self, mic: Mic, muted: bool) -> None:
        if mic.connected and mic.switch_key is not None:
            try:
                mic.client.switch_command(mic.switch_key, not muted)
            except Exception:  # noqa: BLE001
                log.debug("mute failed", exc_info=True)

    def speaking(self, area_id: str, active: bool, mute: bool = False) -> None:
        """Keep the chosen wake sensitivity while Jarvis talks.

        Raising it made the announcement and the room trip the model. A reply
        that itself says "Jarvis" still mutes the boards, or he would wake himself.
        """
        value = float(self.house.settings.get("mic.sensitivity"))
        for mic in self.in_area(area_id):
            self.mute(mic, mute)
            if mic.connected and mic.number_key is not None:
                try:
                    mic.client.number_command(mic.number_key, value)
                except Exception:  # noqa: BLE001
                    log.debug("sensitivity failed", exc_info=True)

    async def listen(self, mic: Mic) -> bool:
        """Open the microphone for the next sentence. One quiet retry: the board sometimes misses the first call."""
        starts = mic.starts
        for attempt in (1, 2):
            if await self._listen_once(mic):
                self.house.background(self._listen_again(mic, starts), "listen check")
                return True
            if attempt == 1 and mic.connected:
                await asyncio.sleep(0.3)
        return False

    async def _listen_again(self, mic: Mic, starts: int) -> None:
        """A board still closing its last stream drops the call without an error. Ask once more if none opened."""
        await asyncio.sleep(LISTEN_CHECK_S)
        if mic.connected and mic.starts == starts and mic.area_id not in self.house.coordinator.speaking:
            await self._listen_once(mic)

    async def _listen_once(self, mic: Mic) -> bool:
        service = mic.services.get("listen")
        if not mic.connected or service is None or mic.client is None:
            return False
        try:
            await mic.client.execute_service(service, {})
            return True
        except Exception:  # noqa: BLE001
            log.info("listen failed on %s", mic.name, exc_info=True)
            return False

    def apply_sensitivity(self, mic: Mic | None = None) -> None:
        value = float(self.house.settings.get("mic.sensitivity"))
        for target in [mic] if mic else list(self.mics.values()):
            if target.connected and target.number_key is not None:
                try:
                    target.client.number_command(target.number_key, value)
                except Exception:  # noqa: BLE001
                    log.debug("sensitivity failed", exc_info=True)

    def apply_wake_word(self, mic: Mic | None = None) -> None:
        """Tell the boards which name to listen for. They keep it across reboots."""
        for target in [mic] if mic else list(self.mics.values()):
            if target.connected and target.client is not None:
                self.house.background(self._choose_wake_word(target, target.client), "wake word")

    async def _choose_wake_word(self, mic: Mic, client: Any) -> None:
        try:
            if mic.wake_words is None:
                found = await client.get_voice_assistant_configuration(WAKE_WORDS_TIMEOUT_S)
                if mic.client is not client:
                    return
                mic.wake_words = [w.id for w in found.available_wake_words]
                self.house.events.publish({"type": "mic", "mic": mic.public()})
            name = persona.active()
            if name in mic.wake_words:
                await client.set_voice_assistant_configuration([name])
            else:
                # An older firmware knows only "Jarvis". It stays awake for that rather than going deaf.
                self.house.events.log("mic", f"{mic.label} hört noch nicht auf „{persona.name()}“",
                                      "Auf der Mikrofonseite einmal die Firmware aktualisieren")
        except Exception:  # noqa: BLE001
            log.info("wake word of %s not set", mic.name, exc_info=True)

    def outdated(self) -> list[Mic]:
        firmware = self.house.firmware_info()
        return [m for m in self.mics.values() if firmware and m.connected and m.firmware != firmware["version"]]

    async def update_all(self) -> int:
        """All reachable boards, one after the other. When one does not come back with the new version the rest keeps
        the old one, so that a bad update costs one microphone and not the whole house."""
        if self._updating is not None and not self._updating.done():
            raise RuntimeError("Die Aktualisierung läuft bereits")
        waiting = self.outdated()
        if not waiting:
            raise RuntimeError("Kein verbundenes Mikrofon braucht ein Update")
        await self.update_firmware(waiting[0].id)  # A missing address or image is told right away.
        self._updating = self.house.background(self._update_rest(waiting), "firmware updates")
        return len(waiting)

    async def _update_rest(self, waiting: list[Mic]) -> None:
        version = self.house.firmware_info()["version"]
        for index, mic in enumerate(waiting):
            if index:
                if self.mics.get(mic.id) is not mic or not mic.connected:
                    self.house.events.log("mic", f"{mic.label} übersprungen", "Beim Aktualisieren nicht verbunden")
                    continue
                try:
                    await self.update_firmware(mic.id)
                except Exception as exc:  # noqa: BLE001
                    self.house.events.log("mic", f"{mic.label} nicht aktualisiert", str(exc)[:200])
                    return
            until = time.monotonic() + UPDATE_S
            while not (mic.connected and mic.firmware == version):
                if self.mics.get(mic.id) is not mic:
                    break  # removed meanwhile
                if time.monotonic() > until:
                    self.house.events.log("mic", f"{mic.label} meldet sich nicht mit Firmware {version}",
                                          "Die übrigen Mikrofone behalten ihre bisherige Firmware")
                    return
                await asyncio.sleep(1.0)
        self.house.events.log("mic", f"Mikrofone aktualisiert auf Firmware {version}")

    async def update_firmware(self, mic_id: str) -> None:
        mic = self.mics[mic_id]
        firmware = self.house.firmware_info()
        if not firmware:
            raise RuntimeError("Kein Firmware-Abbild im Container")
        url = self.house.device_url()
        if not url:
            raise RuntimeError("Jarvis-Adresse im Hausnetz fehlt")
        service = mic.services.get("ota_update")
        if not mic.connected or service is None:
            raise RuntimeError("Mikrofon nicht verbunden")
        await mic.client.execute_service(
            service, {"url": f"{url}/device/firmware/ota.bin", "md5sum": firmware["ota_md5"]}
        )
        self.house.events.log("mic", f"{mic.label} lädt Firmware {firmware['version']}")
