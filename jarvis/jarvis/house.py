"""Wires every service together. One instance per process."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Coroutine

from . import persona
from .agenda import Agenda
from .brain.household import Household
from .brain.skills import Skills
from .brain.orders import Orders
from .history import History
from .lists import Lists
from .areas import Area, Areas
from .audio.audioserver import Audioservers
from .audio.speech import Speech
from .audio.tts import Piper
from .brain.config_agent import ConfigAgent
from .brain.gemini import Brain
from .config import Config
from .cores import cores
from .crypto import SecretStore
from .db import back_up, backup_path, open_database
from .events import EventBus
from .loxone.catalog import Catalog
from .loxone.client import MiniserverClient
from .loxone.feedback import DeviceFeedback
from .loxone.structure import LoxControl
from .mcp_client import ConfigMcp
from .people import People
from .rain import RainReminder
from .security import Auth
from .settings import Settings
from .timers import GRACE_S, TimerService
from .tls import Certificates
from .brain.phrases import FRIDAY_DEFAULT, PhraseBook, fill
from .brain import saying
from .brain.aliases import Aliases
from .updater import Updater
from .usage import Usage
from .voicelog import VoiceLog
from .voice.coordinator import Coordinator
from .voice.sample import DiagnosticSample
from .voice.mics import MicManager
from .voice.speaker import SpeakerRecognizer
from .voice.live import early_model
from .voice.acoustic import AcousticWake
from .voice import ear
from .voice.judge import Judge
from .voice.stt import Recognizer

log = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).parent / "static"
DUE_TIMEOUT = 4.0
# The cache warm-up waits this long after the last voice activity and rests between rendered sentences.
WARMUP_QUIET_S = 20.0
WARMUP_GAP_S = 0.6
# Longest wait for one part of the house when Jarvis ends. Docker kills the container after its grace period.
STOP_S = 3.0
BACKUP_EVERY_S = 86400.0
FIRMWARE_DIR = STATIC_DIR / "firmware"


class House:
    def __init__(self, config: Config):
        self.config = config
        self.db = open_database(config.db_path)
        self.secrets = SecretStore(self.db, config.secret_key, config.data_dir)
        self.settings = Settings(self.db)
        self.events = EventBus(self.db)
        self.voicelog = VoiceLog(self.db, self.events)
        self.auth = Auth(self.db)
        self.usage = Usage(self.db, self.settings)
        self.areas = Areas(self.db)
        self.people = People(self.db)
        self.timers = TimerService(self.db, self.settings)
        self.catalog = Catalog(self.db)
        self.miniserver = MiniserverClient(self.settings, self.secrets, self.catalog, self.events)
        self.feedback = DeviceFeedback(self.miniserver, self.events)
        self.audioserver = Audioservers(self.settings, self.miniserver, self.events)
        self.piper = Piper(config.piper_url, self.settings, cache_dir=config.data_dir / "tts-cache")
        self.wake_detector = AcousticWake(self._wake_model())
        self.stt = Recognizer(config.models_dir)
        self.judge = Judge(self)
        self.speaker = SpeakerRecognizer(config.models_dir / "speaker" / "wespeaker_en_voxceleb_resnet34_LM.onnx")
        self.mcp = ConfigMcp(self.settings)
        self.speech = Speech(self)
        self.mics = MicManager(self)
        # Compile lazy parsing patterns during startup, before a board can send its first command.
        from .brain.quick import parse
        for sample in ("Licht an", "Licht aus", "Wie warm ist es?", "Stimmung Kino"):
            parse(sample)
        self.sample = DiagnosticSample()
        self.coordinator = Coordinator(self)
        self.brain = Brain(self)
        self.config_agent = ConfigAgent(self, self.brain)
        self.brain.runner.config_task = self.config_agent.run
        self._tasks: set[asyncio.Task] = set()
        self._silent_devices: dict[str, list[str]] = {}
        self._favorites: dict[str, tuple[float, list[dict]]] = {}  # by zone: two Audioservers may both have a player 1
        self.live_sessions: set = set()
        self.certs = Certificates(config.data_dir / "tls")
        self.updater = Updater(self, config.data_dir / "update.json")
        self._books = {
            persona.JARVIS: PhraseBook(config.data_dir / "phrases.json"),
            persona.FRIDAY: PhraseBook(config.data_dir / "phrases-friday.json", FRIDAY_DEFAULT),
        }
        self.aliases = Aliases(config.data_dir)
        self._reply_warmup: asyncio.Task | None = None
        self.rain = RainReminder(self)
        self.agenda = Agenda(self)
        self.orders = Orders(self)
        self.lists = Lists(self.db)
        self.history = History(self)
        self.household = Household(self)
        self.skills = Skills(self)
        self.started_at = time.time()
        self.settings.on_change(self._settings_changed)

    @property
    def phrases(self) -> PhraseBook:
        """The instant answers of whoever is at work."""
        return self._books[persona.active()]

    def _wake_model(self) -> Path:
        return self.config.models_dir / "wake" / f"{persona.active()}.json"

    # ------------------------------------------------------------ lifecycle
    def _use_initial_password(self) -> None:
        if self.config.initial_password and not self.auth.has_password():
            try:
                self.auth.set_password(self.config.initial_password)
            except ValueError as exc:
                # Not a reason to stop the house: the first visit asks for a password instead.
                log.error("JARVIS_INITIAL_PASSWORD wird nicht verwendet: %s", exc)
                self.events.log("security", "Startpasswort nicht verwendet", str(exc))

    async def start(self) -> None:
        persona.use(self.settings.get("assistant.persona"))
        if persona.is_friday():
            self.wake_detector = AcousticWake(self._wake_model())
        self._use_initial_password()
        self.miniserver.start()
        self.audioserver.start()
        self.timers.start(self._timer_due, self._timer_missed)
        self.agenda.start()
        await self.mics.start()
        self._trace_stop = asyncio.Event()
        self._trace_worker = asyncio.create_task(self._save_traces())
        self.background(self._housekeeping(), "housekeeping")
        self._mention_cores()
        self._preload_recognition()
        self.background(self._keep_ears_ready(), "ears")
        self.background(self._warm_voices(), "voice-warmup")
        self.background(self.brain.keep_warm(), "gemini-warm")
        self.background(self.refresh_phrases(), "phrases")
        self.background(self.updater.run(), "updater")

    def _mention_cores(self) -> None:
        count = cores()
        log.info("%d Prozessorkerne verfügbar", count)
        if count < 4:
            self.events.log("system", f"Jarvis hat nur {count} Prozessorkern{'' if count == 1 else 'e'}",
                            "Die Spracherkennung wird mit vier Kernen deutlich schneller. Zuteilung in der virtuellen Maschine oder in Coolify prüfen.")

    def _preload_recognition(self) -> None:
        model = self.settings.get("stt.model")
        for name in dict.fromkeys([model, early_model(model)]):
            self.background(self._preload(name), f"stt-preload-{name}")

    async def _preload(self, name: str) -> None:
        try:
            await asyncio.to_thread(self.stt.preload, name)
        except Exception as exc:  # noqa: BLE001
            log.error("Erkennungsmodell %s lässt sich nicht laden: %s", name, exc)
            self.events.log("voice", "Spracherkennung nicht bereit", f"Modell {name} lässt sich nicht laden")

    async def _keep_ears_ready(self) -> None:
        """What the recognition wants to know about the house is worked out while nobody speaks, not after a sentence."""
        while True:
            if self.stt.kroko is not None and self.coordinator.quiet_for() > 3:
                try:
                    await asyncio.to_thread(ear.prepare, self)
                except Exception:  # noqa: BLE001 - The next sentence tries again.
                    log.warning("Vorbereitung der Spracherkennung fehlgeschlagen", exc_info=True)
            await asyncio.sleep(5)

    async def _warm_voices(self, attempts: int = 10) -> None:
        """Piper loads a voice on first use; doing that now keeps it out of the first answer."""
        for _ in range(attempts):
            try:
                for lang in ("de", "en"):
                    await self.piper.synthesize(".", lang)
                self._schedule_light_audio()
                return
            except Exception:  # noqa: BLE001
                await asyncio.sleep(6)

    def _schedule_light_audio(self) -> None:
        if self._reply_warmup and not self._reply_warmup.done():
            self._reply_warmup.cancel()
        self._reply_warmup = self.background(self._warm_light_audio(), "light-reply-audio")

    async def _warm_light_audio(self) -> None:
        """The light confirmations people hear most, rendered ahead so they start at once."""
        address = persona.address(self.settings.get("house.default_anrede"))
        rooms = sorted({e.room for e in self.catalog.entries(only_allowed=True) if e.group == "light" and e.room})
        places = ["", "im ganzen Haus", *(saying.room_phrase(room) for room in rooms)]
        tail = f", {address}" if address else ""
        for place in places:
            where = f" {place}" if place else ""
            for verb in ("ein", "aus"):
                sentence = f"Ich schalte das Licht{where} {verb}"
                await self._warm_line(f"{sentence}{tail}.")
                for lead in saying.leads("de"):
                    await self._warm_line(f"{fill(lead, anrede=address)} {sentence}.")

    async def _warm_line(self, line: str) -> None:
        """One sentence for the cache, without taking the processor from a sentence someone is saying.

        New wording means several hundred sentences. Piper and the recognition share the same cores, so the
        warm-up steps aside while Jarvis is in use and leaves a gap after every sentence it had to render.
        """
        while self.coordinator.quiet_for() < WARMUP_QUIET_S:
            await asyncio.sleep(1.0)
        started = time.monotonic()
        await self.piper.synthesize(line, "de")
        rendered = time.monotonic() - started > 0.1  # A cached sentence costs nothing and needs no gap.
        await asyncio.sleep(WARMUP_GAP_S if rendered else 0.05)

    async def stop(self) -> None:
        """Every part ends for itself: a board that does not answer must not cost the history or the open database."""
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.wait(tasks, timeout=1.0)
        parts = {"timers": self.timers.stop, "agenda": self.agenda.stop, "mics": self.mics.stop, "audioserver": self.audioserver.stop,
                 "miniserver": self.miniserver.stop, "brain": self.brain.close, "traces": self._stop_traces}

        async def end(name: str, stop: Any) -> None:
            try:
                await asyncio.wait_for(stop(), STOP_S)
            except Exception:  # noqa: BLE001
                log.warning("%s ließ sich nicht sauber beenden", name, exc_info=True)

        await end("timers", parts.pop("timers"))  # First: an unfinished timer goes back into the database.
        await asyncio.gather(*(end(name, stop) for name, stop in parts.items()))
        for finish in (self.judge.close, self.coordinator.ahead.close, self.feedback.close, self.sample.clear, self.history.flush, self.db.close):
            try:
                finish()
            except Exception:  # noqa: BLE001
                log.exception("shutdown step failed")

    async def _stop_traces(self) -> None:
        if getattr(self, "_trace_worker", None):
            self._trace_stop.set()
            await self._trace_worker

    async def _save_traces(self):
        wait = 1.0
        while True:
            pending = [(t, t.revision, t.public()) for t in self.coordinator.traces if t.saved < t.revision]
            if pending:
                rows = [(t.id, t.timestamp, json.dumps(data)) for t, _, data in pending]
                try:
                    await asyncio.to_thread(self.db.executemany, "INSERT OR REPLACE INTO voice_traces VALUES(?,?,?)", rows)
                except Exception as exc:  # noqa: BLE001
                    log.warning("Sprachdiagnose konnte nicht gespeichert werden: %s", exc)
                    if self._trace_stop.is_set():
                        return
                    wait = min(300.0, wait * 2)  # A full disk would otherwise fill the container log as well.
                else:
                    wait = 1.0
                    for trace, revision, _ in pending:
                        trace.saved = revision
            if self._trace_stop.is_set():
                if any(t.saved < t.revision for t in self.coordinator.traces):
                    continue
                return
            try:
                await asyncio.wait_for(self._trace_stop.wait(), wait)
            except asyncio.TimeoutError:
                pass

    def background(self, coro: Coroutine, name: str) -> asyncio.Task | None:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            coro.close()
            return None
        task = asyncio.create_task(coro, name=name)
        self._tasks.add(task)

        def done(t: asyncio.Task) -> None:
            self._tasks.discard(t)
            if not t.cancelled() and t.exception() is not None:
                log.error("background task %s failed", name, exc_info=t.exception())

        task.add_done_callback(done)
        return task

    def notices_allowed(self, area):
        hour = datetime.now(self.settings.tz).hour
        start, end = (self.settings.get(key) for key in ("house.quiet_from", "house.quiet_until"))
        if start != end and (hour - start) % 24 < (end - start) % 24:
            return False
        names = {s.strip().casefold() for s in self.settings.get("house.notice_areas").split(",") if s.strip()}
        return not names or area.name.casefold() in names

    async def _housekeeping(self) -> None:
        while True:
            for step in (lambda: self.events.prune(int(self.settings.get("log.retention_days"))), self.auth.prune, self.certs.renew):
                try:
                    step()
                except Exception:  # noqa: BLE001
                    log.exception("housekeeping step failed")
            await self._back_up()
            await asyncio.sleep(3600)

    async def _back_up(self) -> None:
        """Once a day, and right after the first start: a copy to go on with should the database ever be damaged."""
        copy = backup_path(self.config.db_path)
        try:
            if copy.exists() and 0 <= time.time() - copy.stat().st_mtime < BACKUP_EVERY_S:
                return
            await asyncio.to_thread(back_up, self.config.db_path)
        except Exception as exc:  # noqa: BLE001
            log.warning("Tägliche Sicherung der Datenbank nicht möglich: %s", exc)

    def _change_persona(self) -> None:
        """Jarvis hands over to Friday, or she to him: name, ears and manner. Voice and prompt come from the settings."""
        self.wake_detector = AcousticWake(self._wake_model())
        self.mics.apply_wake_word()
        # What the other one said does not carry on in the new one's mouth.
        for session in (*self.coordinator.sessions.values(), *(live.session for live in self.live_sessions)):
            session.history = []
        self.events.publish({"type": "persona", "persona": persona.active()})
        self.events.log("ai", f"{persona.name()} übernimmt", "Name, Stimme, Weckwort und Persönlichkeit umgestellt")

    def _settings_changed(self, keys: set[str]) -> None:
        if "assistant.persona" in keys:
            self._change_persona()
        if "house.notes" in keys:
            self.events.publish({"type": "notes"})
        if keys & {"loxone.host", "loxone.user", "loxone.tls"}:
            self.miniserver.forget_token()
            self.miniserver.reconnect()
        if keys & {"audioserver.host"}:
            self.audioserver.reconnect()
        if "mic.sensitivity" in keys:
            self.mics.apply_sensitivity()
        if "gemini.system_prompt" in keys:
            self.background(self.refresh_phrases(), "phrases")
        if keys & {"voice.de", "voice.en", "voice.speed", "house.default_anrede"}:
            self.background(self._warm_voices(attempts=1), "voice-warmup")
        if "stt.model" in keys:
            self._preload_recognition()

    async def refresh_phrases(self, force: bool = False) -> bool:
        """Let Gemini word the instant answers in the current personality; keeps the old book on failure."""
        prompt, book = self.settings.get("gemini.system_prompt"), self.phrases
        if not self.secrets.has("gemini.api_key") or (not force and book.current_for(prompt)):
            return False
        try:
            await book.generate(self.brain, prompt)
        except Exception as exc:  # noqa: BLE001
            log.warning("instant phrases not refreshed: %s", exc)
            return False
        self._schedule_light_audio()
        self.events.log("ai", "Sofortantworten neu formuliert", "aus der aktuellen Persönlichkeit")
        return True

    def secret_changed(self, key: str) -> None:
        if key == "loxone.password":
            self.miniserver.forget_token()
            self.miniserver.reconnect()
        if key == "gemini.api_key":
            self.background(self.refresh_phrases(), "phrases")

    # --------------------------------------------------------------- audio
    def zone_of(self, area: Area) -> LoxControl | None:
        if not area.zone_uuid:
            return None
        zone = self.miniserver.structure.controls.get(area.zone_uuid)
        return zone if zone and zone.type == "AudioZoneV2" else None

    def cached_favorites(self, area: Area) -> list[str]:
        zone = self.zone_of(area)
        if zone is None or zone.details.get("playerid") is None:
            return []
        cached = self._favorites.get(zone.uuid)
        if cached is None or time.monotonic() - cached[0] > 600:
            if self.audioserver.ready_for(int(zone.details["playerid"]), self._server_of(zone)):
                self.background(self._load_favorites(zone), "favorites")
        return [f"{f['slot']}: {f['name']}" for f in (cached[1] if cached else [])]

    def _server_of(self, zone: LoxControl) -> str | None:
        return self.miniserver.structure.zone_server_host(zone)

    async def _load_favorites(self, zone: LoxControl) -> None:
        try:
            items = await self.audioserver.favorites(int(zone.details["playerid"]), self._server_of(zone))
            self._favorites[zone.uuid] = (time.monotonic(), items)
        except Exception:  # noqa: BLE001
            self._favorites[zone.uuid] = (time.monotonic(), [])

    async def play_favorite(self, zone: LoxControl, value: Any) -> None:
        from .loxone.catalog import ActionError

        player = zone.details.get("playerid")
        slot: int | None = None
        text = str(value or "").strip()
        if text.isdigit():
            slot = int(text)
        elif player is not None:
            if zone.uuid not in self._favorites:
                await self._load_favorites(zone)
            for fav in self._favorites.get(zone.uuid, (0, []))[1]:
                if text.lower() in fav["name"].lower() or fav["name"].lower() in text.lower():
                    slot = fav["slot"]
                    break
        if slot is None:
            slot = 1 if not text else None
        if slot is None:
            raise ActionError("Favorit nicht gefunden")
        return await self._play_slot(zone, slot)

    async def _play_slot(self, zone: LoxControl, slot: int) -> None:
        from .loxone.catalog import ActionError

        player = zone.details.get("playerid")
        host = self._server_of(zone)
        if player is not None and self.audioserver.ready_for(int(player), host):
            await self.audioserver.play_favorite(int(player), slot, host)
        else:
            reply = await self.miniserver.command(zone.uuid, f"playZoneFav/{slot}")
            if not reply.ok:
                raise ActionError(f"Miniserver meldet Code {reply.code}")

    async def play_query(self, zone: LoxControl, query: str) -> str:
        """Play a room favourite or the first matching Spotify playlist."""
        from .loxone.catalog import ActionError

        text = str(query or "").strip()
        if len(text) < 2:
            raise ActionError("Suchbegriff fehlt")
        player = zone.details.get("playerid")
        if player is None:
            raise ActionError("Diese Zone hat keinen Player")
        player_id, host = int(player), self._server_of(zone)
        if not self.audioserver.ready_for(player_id, host):
            raise ActionError("Audioserver dieser Zone nicht verbunden")
        if zone.uuid not in self._favorites:
            await self._load_favorites(zone)
        favourite = _match_favourite(text, self._favorites.get(zone.uuid, (0, []))[1])
        if favourite is not None:
            await self.play_favorite(zone, favourite["name"])
            return favourite["name"]
        accounts = await self.audioserver.services(player_id, host)
        spotify = next((account for account in accounts if account["service"] == "spotify"), None)
        if spotify is None:
            raise ActionError("Spotify ist am Audioserver dieser Zone nicht angemeldet")
        items = await self.audioserver.search_service(player_id, "spotify", spotify["user"], text, host=host)
        if not items:
            raise ActionError(f"Keine Spotify-Playlist zu „{text}“")
        item = items[0]
        await self.audioserver.play_service(player_id, "spotify", item["user"] or spotify["user"], item["path"], host)
        self.events.log("audio", f"Spotify: {item['name']}", text)
        return item["name"]

    # --------------------------------------------------------------- timers
    def device_silent(self, area, name: str, lang: str) -> None:
        """A light that was just switched by voice did not react. Said once per Bereich, not once per lamp."""
        names = self._silent_devices.setdefault(area.id, [])
        if not names:
            asyncio.get_running_loop().call_later(0.6, self._say_silent, area, lang)
        if name not in names:
            names.append(name)

    def _say_silent(self, area, lang: str) -> None:
        names = self._silent_devices.pop(area.id, [])
        if not names or not area.zone_uuid:
            return
        joined = names[0] if len(names) == 1 else ", ".join(names[:-1]) + (" and " if lang == "en" else " und ") + names[-1]
        line = self.phrases.pick("no_response" if len(names) == 1 else "no_response_many", lang,
                                 anrede=persona.address(self.settings.get("house.default_anrede")), wert=joined)
        self.coordinator._note_said(area.id, line)
        self.background(self.speech.say(line, lang, [area]), "silent-device")

    def _timer_missed(self, timer: dict) -> None:
        area = self.areas.get(timer.get("bereich_id"))
        what = "Vorgemerkte Schaltung" if timer.get("kind") == "action" else "Timer"
        self.events.log("timer", f"{what} verpasst: {timer.get('label') or timer.get('text')}",
                        f"{persona.name()} war zum Zeitpunkt nicht in Betrieb. {area.name if area else ''}".strip())

    async def miniserver_ready(self, seconds: float) -> bool:
        """Wait for the Miniserver after a start or a dropped line. False when it did not come in time."""
        if self.miniserver.connected or not self.settings.get("loxone.host"):
            return self.miniserver.connected
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline and not self.miniserver.connected:
            await asyncio.sleep(0.5)
        if self.miniserver.connected:
            await asyncio.sleep(1.0)  # The states follow the structure.
        return self.miniserver.connected

    async def _timer_due(self, timer: dict) -> None:
        try:
            # Right after a restart neither devices nor audio zones are known yet.
            await self.miniserver_ready(GRACE_S["action"] if timer.get("kind") == "action" else 45.0)
        except asyncio.CancelledError:
            # Jarvis ends while it waits. The next start makes up for it, or says that it was missed.
            self.timers.put_back(timer)
            raise
        if timer.get("kind") == "action":
            await self.coordinator.run_scheduled(timer)
            return
        lang = timer.get("lang") or "de"
        try:
            message = await self.due_message(timer)
            self.events.log("timer", message)
            await self.tell(timer.get("bereich_id"), message, lang, timer.get("origin") or "")
        except asyncio.CancelledError:
            self.timers.put_back(timer)  # Better said twice than cut off by a restart.
            raise

    async def tell(self, area_id: str | None, message: str, lang: str = "de", origin: str = "") -> None:
        """Say something nobody asked for right now: in its Bereich, on the tablet it was set from, or everywhere."""
        if origin == "live":
            browsers = [s for s in self.live_sessions if s.area.id == area_id]
            if browsers:
                await asyncio.gather(*(s.announce(message, lang) for s in browsers), return_exceptions=True)
                return
        area = self.areas.get(area_id)
        areas = [area] if area else [a for a in self.areas.list() if a.zone_uuid]
        await self.coordinator.clear_to_speak(areas)
        if area is not None:
            self.coordinator._note_said(area.id, message)
        await self.speech.say(message, lang, areas)

    async def due_message(self, timer: dict) -> str:
        """The sentence for a due timer or reminder: worded by Gemini in the personality, else from the phrase book."""
        lang = timer.get("lang") or "de"
        label = (timer.get("label") or "").strip()
        text = (timer.get("text") or "").strip()
        anrede = persona.address(self.settings.get("house.default_anrede"))
        # A plain timer has fitting sentences in the phrase book. Only a reminder in the person's own words is
        # worth a request from the daily Gemini budget.
        if self.secrets.has("gemini.api_key") and timer.get("kind") == "reminder" and text:
            try:
                said = await asyncio.wait_for(self.brain.due_sentence(timer, anrede), timeout=DUE_TIMEOUT)
                if said:
                    return said
            except Exception:  # noqa: BLE001
                log.debug("due sentence from Gemini failed", exc_info=True)
        if timer.get("kind") == "reminder":
            return self.phrases.pick("reminder_due", lang, anrede=anrede, wert=text or label)
        if label.lower() in ("", "timer"):
            return self.phrases.pick("timer_due_plain", lang, anrede=anrede)
        return self.phrases.pick("timer_due", lang, anrede=anrede, wert=label)

    # -------------------------------------------------------------- devices
    def device_url(self) -> str | None:
        address = self.settings.get("mics.jarvis_address")
        if not address:
            return None
        if ":" not in address.split("]")[-1]:
            address = f"{address}:{self.config.device_port}"
        return f"http://{address}"

    def firmware_info(self) -> dict | None:
        manifest = FIRMWARE_DIR / "manifest.json"
        if not manifest.exists():
            return None
        try:
            return json.loads(manifest.read_text("utf-8"))
        except ValueError:
            return None


def _match_favourite(query: str, favourites: list[dict]) -> dict | None:
    wanted = query.strip().lower()
    exact = [item for item in favourites if str(item.get("name") or "").lower() == wanted]
    if exact:
        return exact[0]
    contained = [
        item
        for item in favourites
        if len(str(item.get("name") or "")) >= 3
        and (str(item["name"]).lower() in wanted or wanted in str(item["name"]).lower())
    ]
    if not contained:
        return None
    contained.sort(key=lambda item: len(str(item["name"])), reverse=True)
    return contained[0]
