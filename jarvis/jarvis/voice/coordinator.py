"""From wake word to spoken answer, once per Bereich, several Bereiche in parallel."""

from __future__ import annotations

import asyncio
import math
import random
import re
import logging
import time
from datetime import datetime, timedelta
from collections import deque
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from ..areas import Area
from ..loxone.catalog import ACTIONS, ActionError
from ..brain import confirm, fallback, quick, when
from .. import persona, undo
from ..brain.household import REPEAT
from ..brain.orders import words_of
from ..brain import affair, block_voice, blocks, colloquial, dialog, emergency, followon, later, misheard, normalize, saying, slots, spoken
from ..brain.gemini import BrainUnavailable, wants_detail
from ..brain.comfort import FADE, Comfort
from ..brain.scenes import SceneNames
from ..brain.messages import Messages
from ..brain.account import Account
from ..brain.survey import Survey
from ..brain.timekeeping import Timekeeping
from ..brain.routines import SPLIT, Routines
from ..brain.phrases import fill
from ..brain.tools import Pending, Turn, freezing
from ..people import ENROLL_SENTENCES
from ..location import sun_times
from . import ear
from .ahead import Ahead, Rehearsed
from .arbitration import ARBITRATION_WINDOW, AreaSession, Offer, Phase, rms
from .speaker import identify, profile_from
from .correct import correct
from .sentence_output import SentenceOutput, current_output
from .timing import VoiceTrace, mark, voice_trace, active_switch, measure_switch, output_started, turn_stats, until_given_up
from .. import voicelog
from .vad import Endpointer, VadConfig, high_pass
from .wake import FRIDAY_WORD, JARVIS_WORD, has_words, says_name, split_wake, without_name

if TYPE_CHECKING:
    from ..house import House
    from .mics import Mic

log = logging.getLogger(__name__)

LEVEL_INTERVAL = 0.06
SUGGEST_WAIT = 0.0
SUGGEST_COOLDOWN = {"reserved": 600.0, "active": 120.0}
OFFER_FOLLOWUP_MIN = 6.0
# Recognition starts on a short pause and is kept if the pause turns into the end of the sentence. Not sooner: with
# 150 or 200 ms of the room after the last word Kroko wrote down more sentences wrongly, and one more light went out.
SPECULATE_MS = 250
# After the announcement the room still rings. A wake in that window is his own voice.
QUIET_AFTER_SPEECH = 0.7
# The first sentence of a streamed answer waits this long for the rest. A short answer then plays as one
# announcement on the Audioserver instead of several, each with its own start delay.
GATHER_S = 0.35
# Shorter than a real command. A false wake leaves only a blip.
MIN_COMMAND_MS = 380
SAID_MEMORY_S = 20.0
# Recognition normally answers within a second. Past this the turn is given up, said and logged.
STT_TIMEOUT = 15
NO_RECOGNITION = "Verzeihung, die Spracherkennung antwortet gerade nicht. Bitte gleich noch einmal."
# Knowing the voice is a help, not a condition: past this the sentence goes on without a name.
SPEAKER_TIMEOUT = 3.0
# Every step of an answer has a limit of its own. This one is for the step that forgot it.
TURN_TIMEOUT = 90.0
# "Jarvis" at a second board this long after the first is a new call, not the same word heard late.
LATE_WAKE_S = 1.5
# The echo of an announcement comes at once. Words that begin later in the stream are somebody's own.
ECHO_WITHIN_MS = 1500
# "Kein Ton vom Mikrofon" is said once in this time per board, so a broken board does not nag.
NO_SOUND_EVERY_S = 60.0
# An enrolment nobody spoke for this long is over. Its board belongs to the conversation again.
ENROLL_IDLE_S = 60.0
_EARLY_READINGS = {"time", "date", "timer_left", "status", "temp"}
# The lowest level "dunkler" dims a light to; switching off is "Licht aus".
MIN_DIM = 5
# Silence that ends a sentence nothing can be wrong about: the time, a temperature.
# The full pause is voice.end_silence_ms.
FAST_END_MS = 400
# The same for other answers from here and for a whole order with one clear target (see _fast_order). Orders are given with a
# breath in the middle ("Mach das Licht im Flur an … und im Bad auch"): at 400 ms more of them switched the wrong thing,
# and the answer is hardly ever ready sooner than this.
KNOWN_END_MS = 550
# "Stell den Timer auf …": a sentence that cannot end here gets this long to go on.
OPEN_END_MS = 1500
# The full pause is over and the recognition still busy: listening on costs nothing, the answer needs it anyway.
LOOK_GRACE_MS = 600
# Words after which something has to follow. "auf", "an" and "zu" end many orders, see _unfinished.
_GOES_ON = re.compile(r"\b(?:und|oder|aber|sondern|außer|ausser|im|in|vom|von|am|beim|bei|ins|für|um|mit|gegen|nach|der|dem|den|einen|einem|einer|eine|mein|meine|meinen|meinem|meiner|alle|jeden|zum|zur|über|als|ob|dass|weil|wenn|welche[rsnm]?)$")
_VERB_FIRST = re.compile(r"(?:(?:bitte|kannst du|könntest du|würdest du) )?(?:mach|schalt|dreh|fahr|stell|dimm|setz|zieh|lass|schließ|öffne|erinner|weck)\w*\b")
_ASKS_OR_ORDERS = re.compile(
    r"(?:(?:und|ach|sag|sag mal|bitte) )?(?:wie|was|wer|wen|wem|wo|woher|wohin|wann|warum|wieso|weshalb|welche[rsnm]?|ist|sind|hat|haben|gibt|"
    r"kannst|könntest|würdest|mach|mache|schalte?|stelle?|fahre?|dreh|dimme?|erzähle?|erkläre?|sage?|lies|spiele?|such|erinnere?|weck|setze?|öffne|schließe?)\b")
# Said to somebody who is to do or know something. Everything else after a reported wake word may be the television.
_SAID_TO_HIM = re.compile(
    r"\?|^(?:(?:und|ach|bitte|dann|jetzt|sag mal|ja|nein|okay|ok)[,.!]? )*(?:wie|was|wer|wen|wem|wo|woher|wohin|wann|warum|wieso|weshalb|welche[rsnm]?|"
    r"mach\w*|schalt\w*|stell\w*|fahr\w*|dreh\w*|dimm\w*|erzähl\w*|erklär\w*|sag|sage|lies|spiel\w*|such\w*|erinner\w*|weck\w*|setz\w*|öffne|schließ\w*|"
    r"kannst|könntest|würdest|hast|bist|weißt|kennst|danke|hallo|guten|gute)\b", re.I)
_AUF_WHAT = re.compile(r"\b(?:timer|wecker|licht|lampe|heizung|temperatur|helligkeit|lautstärke|dimm\w*|stell\w*)\b.*\bauf$|\b(?:erinner|denk)\w*\b.*\ban$")
_FAST_KINDS = {"light", "dim", "named", "kind", "shade", "mood", "climate", "color", "white", "slat", "music"}
# A whole sentence that only asks Jarvis to be quiet, usually right after interrupting him.
_CANCEL_PLANNED = re.compile(
    r"(?:vergiss|lösch\w*|streich\w*|brich|storniere?)\b.*\b(?:vorgemerkt\w*|geplant\w*|vormerkung\w*)\b.*|"
    r"(?:das )?(?:vorgemerkte|geplante)\b.*\b(?:doch nicht|abbrechen|streichen|vergessen|löschen)")
# "Mach das Licht aus, wenn du kannst": politeness, not a condition.
_POLITE_IF = re.compile(r"[, ]*\b(?:wenn|falls|sobald) (?:du (?:gerade )?(?:kannst|magst|möchtest|willst|zeit hast|so nett (?:bist|wärst|wärest)|(?:schon|eh) dabei bist)"
                        r"|es (?:dir )?(?:nichts ausmacht|geht|möglich ist)|möglich)\b[, ]*", re.I)
_VERBS = r"(?=(?:bitte )?(?:mach|schalt|stell|fahr|dreh|dimm|spiel|start|öffn|schließ|lass|setz)\w*\b)"
# "Guten Morgen, mach das Licht an" greets and orders. "Mach heute mal die Rollos runter" means now.
_GREETED = re.compile(rf"^(?:guten (?:morgen|tag|abend)|morgen|hallo|hi)[,.!]? (?:(?:jarvis|friday)[,.!]? )?{_VERBS}|(?<=\w) heute (?:mal|einfach|ausnahmsweise)(?= )", re.I)
# "Morgen, Licht an" may mean tomorrow, "Guten Morgen, Licht an" cannot.
_GREETED = re.compile(rf"{_GREETED.pattern}|^(?:guten (?:morgen|tag|abend)|hallo|hi)[,.!]? (?=(?:das |die |alle )?(?:licht|lampen|rollos?|rol{{2,3}}[aä]den|jalousien?|heizung|musik)\b)", re.I)
# "Nein, mach das Licht aus" after nothing that could be corrected is simply the order.
_NO_LEAD = re.compile(r"^(?:(?:nein|nee|nö|falsch|quatsch|ach)[,.!]? )+", re.I)
_UNSPECIFIED_DEVICE = re.compile(
    r"(?:(?:jarvis|friday)[, ]+)?(?:und )?(?P<verb>mache?|schalte?|stelle?|fahre?|drehe?|dimme?|ziehe?|lasse?) (?:bitte )?"
    r"(?:das da|die da|das|es|die|den|sie|ihn|diese|dieses|diesen|beide|welche)(?: (?:bitte|mal|doch|jetzt|wieder|alle|beide|auch))*"
    r" (?P<state>an|aus|ein|auf|zu|hoch|rauf|runter|herunter|höher|niedriger|auf [\wäöüß]+ ?(?:prozent|%))[.!?]*", re.I,
)

_HUSH = re.compile(
    r"^(?:(?:ok(?:ay)?|ja|nein|danke|bitte)[ ,]+)*"
    r"(?:stopp?|halt|ruhe|still|sei (?:still|ruhig)|genug|schon gut|(?:das )?reicht|abbrechen|vergiss es|hör auf|danke|"
    r"stop|quiet|enough|never ?mind|that'?s (?:enough|fine)|thanks?)"
    r"(?:[ ,]+(?:danke|bitte|jarvis|friday))*[.!]*$"
)


# A board sends audio every few hundredths of a second. Silent for this long means it is gone.
STALL_S = 2.5
# A board that still sends this long after the end of its run missed it, and would never hear "Jarvis" again.
STRAY_S = 1.0
# No sentence takes longer, not even a late start in a follow-up window. A stream that trickles in ends here.
MAX_RUN_S = 40.0


# Called with the first words of a recording, before the second look at them.
_heard_early: ContextVar[Any] = ContextVar("heard_early", default=None)


@dataclass
class Run:
    mic: "Mic"
    area_id: str | None
    kind: str  # command | followup | enroll
    endpointer: Endpointer
    audio: bytearray = field(default_factory=bytearray)
    state: str = "collecting"
    started: float = field(default_factory=time.monotonic)
    spec: asyncio.Future | None = None
    trace: VoiceTrace | None = None
    spec_anchor: int = -1
    # The pause whose words are written down already, while the second look at them may still run.
    decoded: int = -1
    gen: int = 0
    # When the board last sent audio (or the run began).
    heard_at: float = field(default_factory=time.monotonic)
    # What Jarvis would say to the sentence as heard in this pause (see ahead.py), and for which words.
    ahead: asyncio.Future | None = None
    ahead_of: str = ""
    # The voice of the speaker in the recording of `spec`.
    who: asyncio.Future | None = None
    # The dice of this answer: its rehearsal picks the same wording.
    dice: int = field(default_factory=lambda: random.getrandbits(64))
    # Where the wake word fell: "" in a quiet room, "over" his own voice, "tail" right after it.
    echo: str = ""
    # This wake replaced a sentence that was still being answered.
    cut_off: bool = False
    # Another board of the Bereich heard "Jarvis" in this follow-up: the sentence is his, whatever the words say.
    named: bool = False
    # No voice stood out from the room. Only a plain order counts, everything else is noise.
    faint: bool = False


@dataclass
class EnrollJob:
    person_id: str
    mic_id: str
    step: int = 0
    retries: int = 0
    embeddings: list = field(default_factory=list)
    touched: float = field(default_factory=time.monotonic)


class Coordinator:
    def __init__(self, house: "House"):
        self.house = house
        self._own_words_of: tuple | None = None
        self._own_words_cache: frozenset[str] = frozenset()
        self.sessions: dict[str, AreaSession] = {}
        self.runs: dict[str, Run] = {}
        self.speaking: set[str] = set()
        self.enroll: dict[str, EnrollJob] = {}
        self.traces = deque(maxlen=512)
        self._prepared = {}
        self.ahead = Ahead(house)
        self._active_at = float("-inf")
        self.scene_names = SceneNames(house)
        self.routines = Routines(house)
        self.comfort = Comfort(house)
        self.survey = Survey(house)
        self.account = Account(house)
        self.timekeeping = Timekeeping(house)
        self.messages = Messages(house)
        self.switches = deque(maxlen=50)
        self.latencies: deque[int] = deque(maxlen=20)
        self.last: dict | None = None
        self._declines: dict[str, list[tuple[float, str, str, str]]] = {}
        self._suggested_at: dict[str, float] = {}
        self._level_at: dict[str, float] = {}
        self._gen: dict[str, int] = {}
        self._streams: dict[str, SentenceOutput] = {}
        self._quiet_until: dict[str, float] = {}
        self._said: dict[str, tuple[float, str]] = {}
        self._no_sound_at: dict[str, float] = {}
        # Board -> (since when it sends without a run, last packet).
        self._stray: dict[str, tuple[float, float]] = {}

    # ------------------------------------------------------------ helpers
    def quiet_for(self) -> float:
        """Seconds since the last voice activity. Background work that needs the processor waits for this."""
        if any(run.state != "done" for run in self.runs.values()):
            return 0.0
        if any(session.phase != Phase.IDLE for session in self.sessions.values()):
            return 0.0
        return time.monotonic() - self._active_at

    def _board(self, mic: "Mic", result: str, **values: Any) -> None:
        """For the microphone page: what the server last saw from this board."""
        mic.diag.update(result=result[:160], result_at=time.time(), **values)
        self.house.events.publish({"type": "mic", "mic": mic.public()})

    def _nothing(self, mic: "Mic", reason: str, *notes: str, text: str = "", pause_ms: float = 0, stt_ms: float = 0) -> None:
        """For the Logs page: the board woke up and no sentence came of it."""
        self._board(mic, reason)
        area = self.house.areas.get(mic.area_id) if mic.area_id else None
        self.house.voicelog.add(voicelog.dropped(
            source="Mikrofon", area=area.name if area else mic.label, reason=reason, notes=list(notes),
            text=text, pause_ms=pause_ms, stt_ms=stt_ms))

    def _tell(self, area_id: str | None, line: str) -> None:
        """Explain a sentence that got lost before it could be answered. The Bereich is free again meanwhile."""
        area = self.house.areas.get(area_id) if area_id else None
        if area is None:
            return
        line = persona.voiced(line)
        self._note_said(area.id, line)
        self.house.background(self.house.speech.say(line, "de", [area]), "voice explanation")

    async def clear_to_speak(self, areas: list[Area], limit: float = 20.0) -> None:
        """Before an announcement nobody asked for: let the sentence being spoken, thought about or answered there
        finish. Otherwise a timer talks into the microphone, or into the middle of an answer."""
        deadline = time.monotonic() + limit
        while time.monotonic() < deadline and any(
            session is not None and (session.busy or (session.phase == Phase.FOLLOWUP and session.expects_reply()))
            for session in (self.sessions.get(area.id) for area in areas)
        ):
            await asyncio.sleep(0.2)

    def new_trace(self, source, area_id, station):
        trace = VoiceTrace(source, area_id, station)
        self.traces.append(trace)
        return trace

    def session(self, area_id: str) -> AreaSession:
        session = self.sessions.get(area_id)
        if session is None:
            session = self.sessions[area_id] = AreaSession(area_id)
        return session

    def _phase(self, area_id: str) -> None:
        session = self.sessions.get(area_id)
        phase = session.phase.value if session else "idle"
        if area_id in self.speaking:
            phase = "speaking"
        self.house.events.publish({"type": "phase", "area": area_id, "phase": phase})

    def _level(self, mic: "Mic", data: bytes) -> None:
        now = time.monotonic()
        if now - self._level_at.get(mic.id, 0.0) < LEVEL_INTERVAL:
            return
        self._level_at[mic.id] = now
        level = min(1.0, rms(data) / 6000.0)
        mic.level = level
        self.house.events.publish({"type": "level", "mic": mic.id, "area": mic.area_id, "level": round(level, 3)})

    def set_speaking(self, area_id: str, active: bool, text: str = "") -> None:
        """While Jarvis talks the boards keep listening for "Jarvis", so he can be interrupted.

        Only a reply that itself contains the wake word mutes them, or Jarvis would wake himself.
        """
        if active:
            self.speaking.add(area_id)
            self._quiet_until.pop(area_id, None)
        elif area_id in self.speaking:
            self.speaking.discard(area_id)
            # The tail of the announcement still reaches the microphone. Not after an interruption: that one
            # already removed the Bereich, and the "Jarvis" at the other boards there is the speaker's.
            self._quiet_until[area_id] = time.monotonic() + QUIET_AFTER_SPEECH
        self.house.mics.speaking(area_id, active, mute=active and says_name(text))
        self._phase(area_id)

    @property
    def average_latency(self) -> int | None:
        return int(sum(self.latencies) / len(self.latencies)) if self.latencies else None

    def switch_summary(self):
        if not self.switches:
            return None
        return {"count": len(self.switches), "under_two": sum(row["dispatch_ms"] < 2 for row in self.switches),
                "confirmed": sum(row["acknowledgements"] == row["writes"] for row in self.switches),
                "max_ms": round(max(row["dispatch_ms"] for row in self.switches), 3)}

    # -------------------------------------------------------- device side
    async def on_start(self, mic: "Mic", conversation_id: str, wake_word: str | None) -> int | None:
        mics = self.house.mics
        wake_word = (wake_word or "").strip().casefold() or None
        if wake_word:
            self.house.events.publish({"type": "board_wake", "mic": mic.id})
            mic.diag["wakes"] = int(mic.diag.get("wakes") or 0) + 1
            mic.diag["wake_at"] = time.time()
        job = self.enroll.get(mic.id)
        if job is not None and time.monotonic() - job.touched > ENROLL_IDLE_S:
            # Nobody is reading sentences any more. A follow-up must not end up in a voice profile.
            self._end_enroll(job)
            job = None
        if job is not None and wake_word is None:
            job.touched = time.monotonic()
            self._replace_run(mic.id)
            run = Run(mic, None, "enroll", Endpointer(VadConfig(no_speech_timeout_ms=8000)), state="listening")
            self.runs[mic.id] = run
            self._watch(run)
            mics.send(mic, "RUN_START")
            mics.send(mic, "STT_START")
            return 0
        trace = self.new_trace("esp", mic.area_id, mic.id)
        trace.mark("wake" if wake_word else "listen")
        self._active_at = time.monotonic()
        if wake_word is not None and wake_word in persona.NAMES and wake_word != persona.active():
            # The switch has not reached this board yet, or its firmware knows only the other name. Whoever called is
            # heard either way: a board that turns people away is worse than one that answers to the old name.
            if persona.active() in (mic.wake_words or (persona.active(),)):
                mics.apply_wake_word(mic)
        elif wake_word is not None and wake_word != persona.active():
            trace.mark("rejected", "unknown_wake")
            self._nothing(mic, f"Das Board meldet ein unbekanntes Weckwort: „{wake_word}“")
            return None
        if not mic.area_id or self.house.areas.get(mic.area_id) is None:
            trace.mark("rejected", "no_area")
            self.house.events.log("mic", f"{mic.label} hat keinen Bereich", "Auf der Mikrofonseite zuordnen")
            self._nothing(mic, f"{mic.label} ist keinem Bereich zugeordnet", "Auf der Mikrofonseite einen Bereich wählen.")
            return None
        # A wake right after his own sentence may be the room ringing, or somebody who answers quickly. Turning it
        # away lost whole orders, so it is heard out: only an echo or nothing at all is dropped, silently.
        echo = ("over" if mic.area_id in self.speaking
                else "tail" if time.monotonic() < self._quiet_until.get(mic.area_id, 0.0) else "") if wake_word else ""
        previous = self.runs.get(mic.id)
        if previous is not None and previous.state in ("collecting", "listening"):
            # The same board begins again: whatever it was streaming before is over.
            await self.on_stop(mic, True)
        session = self.session(mic.area_id)
        cut_off = session.phase == Phase.THINKING and wake_word is not None
        busy = mic.area_id in self.speaking or session.phase in (Phase.THINKING, Phase.SPEAKING)
        if busy:
            if wake_word is None:
                trace.mark("rejected", "busy")
                return None
            self.supersede(mic.area_id, keep=mic.id)
        self._unstick(session)
        if wake_word:
            self._hand_over(session, mic)
        offer = session.offer(mic.id, wake_word is not None)
        if offer == Offer.REJECT:
            trace.mark("rejected", "arbitration")
            if wake_word:
                for run in self.runs.values():
                    run.named = run.named or (run.area_id == mic.area_id and run.kind == "followup" and run.state == "listening")
                self._nothing(mic, "Weckwort abgelehnt, der Bereich war noch mit einem anderen Satz beschäftigt",
                              f"Zustand des Bereichs: {session.phase.value}")
            return None
        if offer != Offer.FOLLOWUP:
            # A new wake is the slow path: the Audioserver link and the Gemini connection may have gone idle.
            # Open both while the sentence is still being spoken.
            self._warm_audio(mic.area_id)
            self.house.brain.prewarm()
        if not busy:
            self._replace_run(mic.id)
        noise = int(self.house.settings.get("mic.noise_filter"))
        if offer == Offer.FOLLOWUP:
            trace.activation_id = session.activation_id
            run = Run(mic, mic.area_id, "followup", Endpointer(self._vad(noise, True)), state="listening", gen=self._generation(mic.area_id), trace=trace)
            self.runs[mic.id] = run
            mics.send(mic, "RUN_START")
            mics.send(mic, "STT_START")
        else:
            self.runs[mic.id] = Run(mic, mic.area_id, "command", Endpointer(self._vad(noise, before_ms=mic.before_ms if wake_word else 0)), gen=self._generation(mic.area_id), trace=trace,
                                    echo=echo, cut_off=cut_off)
            mics.send(mic, "RUN_START")
            if not any(other.connected for other in mics.in_area(mic.area_id) if other is not mic):
                # Nothing to compare. Waiting out the arbitration window only delays the sentence.
                self._decide(mic.area_id)
            elif len(session.candidates) == 1:
                asyncio.get_running_loop().call_later(ARBITRATION_WINDOW, self._decide, mic.area_id, session.window_started)
        self._watch(self.runs.get(mic.id))
        self.house.background(self.ahead.aside(self._ready_copies), "copies of the house")
        self._phase(mic.area_id)
        self._board(mic, "Weckwort angenommen, hört zu" if wake_word else "Hört ohne Weckwort zu (Nachfrage)")
        return 0

    def _ready_copies(self) -> None:
        """The copies of the house used up by the last sentence are made again while this one is spoken."""
        try:
            self.house.judge.prepare()
            self.ahead.prepare()
        except Exception:  # noqa: BLE001 - They are made when they are needed.
            log.debug("copies of the house not ready", exc_info=True)

    def _watch(self, run: Run | None) -> None:
        if run is not None:
            asyncio.get_running_loop().call_later(STALL_S, self._stalled, run)

    def _stalled(self, run: Run) -> None:
        """The sentence end is found in the audio. A board that stops sending would keep its Bereich listening
        for good, and every other microphone there would be turned away."""
        if run.state not in ("collecting", "listening"):
            return
        left = STALL_S - (time.monotonic() - run.heard_at)
        if time.monotonic() - run.started > MAX_RUN_S:
            self.house.events.log("mic", f"{run.mic.label} hört zu lange zu", "Aufnahme beendet")
        elif left > 0.05:
            asyncio.get_running_loop().call_later(left, self._stalled, run)
            return
        else:
            self.house.events.log("mic", f"{run.mic.label} sendet keinen Ton mehr", "Aufnahme beendet")
        if run.state == "collecting":
            self.runs.pop(run.mic.id, None)
            run.state = "done"
            if run.area_id:
                self.session(run.area_id).drop(run.mic.id)
                self._phase(run.area_id)
            self.house.mics.send(run.mic, "RUN_END")
            return
        self._finish(run, "end" if run.endpointer.speech_started else "timeout")

    def _warm_audio(self, area_id: str | None) -> None:
        if not area_id:
            return
        area = self.house.areas.get(area_id)
        zone = self.house.zone_of(area) if area is not None else None
        if zone is None:
            return
        self.house.background(self.house.audioserver.warm(zone), "audio-warm")

    def _generation(self, area_id: str) -> int:
        return self._gen.get(area_id, 0)

    def _fresh(self, area_id: str | None, gen: int) -> bool:
        return area_id is not None and self._generation(area_id) == gen

    def _replace_run(self, mic_id: str) -> None:
        """The board opened a new stream. The previous one on this board must not finish later."""
        old = self.runs.get(mic_id)
        if old is None or old.state == "done":
            return
        if old.trace:
            old.trace.mark("cancelled", "replaced")
        old.state = "done"
        if old.spec is not None:
            old.spec.cancel()
        self.runs.pop(mic_id, None)

    def supersede(self, area_id: str, keep: str | None = None) -> None:
        """A new sentence wins. The reply still being prepared or spoken is dropped."""
        self._gen[area_id] = self._generation(area_id) + 1
        self.speaking.discard(area_id)
        self.house.mics.speaking(area_id, False)
        self.house.speech.interrupt(area_id)
        if output := self._streams.pop(area_id, None):
            output.interrupt()
        self.session(area_id).interrupt()
        for mic_id, run in list(self.runs.items()):
            if run.area_id != area_id or mic_id == keep or run.state == "done":
                continue
            run.state = "done"
            if run.spec is not None:
                run.spec.cancel()
            self.house.mics.send(run.mic, "RUN_END")
            self.runs.pop(mic_id, None)
        self._replace_run(keep) if keep else None
        area = self.house.areas.get(area_id)
        self.house.events.log("voice", "Neuer Befehl, der laufende wird verworfen", area.name if area else "")

    def interrupt(self, area_id: str) -> None:
        """ "Jarvis" while he talks: drop the rest of the answer and listen to the new sentence."""
        self.supersede(area_id)

    def _hand_over(self, session: AreaSession, mic: "Mic") -> None:
        """Another board of the Bereich listens and has not heard a word yet, a false wake or an open follow-up
        window. Whoever says "Jarvis" now stands at this board: it takes over instead of being turned away."""
        if session.phase != Phase.LISTENING:
            return
        for run in list(self.runs.values()):
            if run.area_id != session.area_id or run.mic is mic or run.state != "listening" or run.kind == "enroll":
                continue
            if run.endpointer.speech_started or (run.kind == "command" and time.monotonic() - run.started < LATE_WAKE_S):
                return
            if run.trace:
                run.trace.mark("cancelled", "other_microphone")
            self._replace_run(run.mic.id)
            self.house.mics.send(run.mic, "RUN_END")
            session.release()

    def _unstick(self, session: AreaSession) -> None:
        """A Bereich still collecting or listening without a live run (board gone mid-sentence) starts over."""
        if session.phase not in (Phase.COLLECTING, Phase.LISTENING):
            return
        live = any(run.area_id == session.area_id and run.state != "done" for run in self.runs.values())
        if not live:
            session.reset()

    async def drop_mic(self, mic: "Mic") -> None:
        """The board lost its connection: finish or forget what it was streaming."""
        run = self.runs.get(mic.id)
        if run is None:
            return
        if run.kind != "enroll" and run.state == "listening" and run.endpointer.speech_started:
            if run.endpointer.silence_ms >= SPECULATE_MS:
                self._finish(run, "end")  # The last word was already spoken.
                return
            # Half an order is not carried out, but the speaker hears why nothing happens.
            await self.on_stop(mic, True)
            self._nothing(mic, "Verbindung zum Mikrofon mitten im Satz verloren")
            self._tell(run.area_id, "Verzeihung, die Verbindung zum Mikrofon ist abgerissen. Bitte sagen Sie es noch einmal.")
            return
        await self.on_stop(mic, True)

    def broken_run(self, mic: "Mic", exc: Exception) -> None:
        """Handling the audio of this board failed. Left alone, it would stream for good and never hear "Jarvis"."""
        run = self.runs.get(mic.id)
        if run is None or run.state == "done":
            return
        self._replace_run(mic.id)
        self.house.mics.send(mic, "RUN_END")
        self._nothing(mic, f"Fehler bei der Aufnahme: {type(exc).__name__}: {exc}")
        if run.kind == "enroll":
            if job := self.enroll.get(mic.id):
                self._end_enroll(job)
        elif run.area_id:
            self.session(run.area_id).reset()
            self._phase(run.area_id)
            self._tell(run.area_id, _failed("de"))

    def on_audio(self, mic: "Mic", data: bytes) -> None:
        run = self.runs.get(mic.id)
        if run is None or run.state == "done":
            now = time.monotonic()
            since, last = self._stray.get(mic.id, (now, now))
            if now - last > STRAY_S:
                since = now
            elif now - since >= STRAY_S:
                # A RUN_END that arrives while the board is still opening its microphone is ignored there.
                self.house.mics.send(mic, "RUN_END")
                since = now
            self._stray[mic.id] = (since, now)
            return
        self._stray.pop(mic.id, None)
        run.heard_at = time.monotonic()
        self._level(mic, data)
        if run.state == "collecting":
            self.session(run.area_id).feed(mic.id, data)
            return
        run.audio.extend(data)
        result = run.endpointer.feed(data)
        if result != "continue":
            self._finish(run, result)
        elif run.kind != "enroll":
            self._speculate(run)

    def _vad(self, noise: int, followup: bool = False, before_ms: int = 0) -> VadConfig:
        end = int(self.house.settings.get("voice.end_silence_ms"))
        return replace(VadConfig.for_noise_filter(noise, followup, end_silence_ms=end), before_ms=before_ms)

    def _speculate(self, run: Run) -> None:
        ep = run.endpointer
        if not ep.speech_started or not self.house.settings.get("voice.speculative"):
            return
        if run.spec is not None and run.spec_anchor != ep.last_speech_ms:
            # The sentence went on: what was decided in the last pause no longer holds.
            if (talking := self.sessions.get(run.area_id)) is not None:
                self.house.brain.drop_early(talking)
            self._wait_for(run, int(self.house.settings.get("voice.end_silence_ms")) + LOOK_GRACE_MS)
            # Cancelling to_thread does not stop native decoding. Keep one job per stream.
            if not run.spec.done():
                if run.decoded != run.spec_anchor:
                    return
                # Only the second look at half a sentence is left. The larger model would take a second or two
                # for it, and the whole sentence would have to wait.
                run.spec.cancel()
            run.spec = run.ahead = run.who = None
        if run.spec is None and ep.silence_ms >= SPECULATE_MS:
            anchor = run.spec_anchor = ep.last_speech_ms
            self._wait_for(run, int(self.house.settings.get("voice.end_silence_ms")) + LOOK_GRACE_MS)
            token, early = voice_trace.set(run.trace), _heard_early.set(lambda transcript: self._look_ahead(run, anchor, transcript))
            try:
                run.spec = asyncio.ensure_future(self._transcribe(bytes(run.audio), run.area_id))
            finally:
                voice_trace.reset(token)
                _heard_early.reset(early)
            run.spec.add_done_callback(lambda done, run=run, anchor=anchor: self._maybe_finish(run, anchor, done))

    @staticmethod
    def _wait_for(run: Run, silence_ms: int) -> None:
        """How much silence ends this sentence, as far as is known now."""
        run.endpointer.config.end_silence_ms = silence_ms

    @staticmethod
    def _same_pause(run: Run, anchor: int) -> bool:
        return run.state == "listening" and run.spec_anchor == anchor == run.endpointer.last_speech_ms

    def _look_ahead(self, run: Run, anchor: int, transcript) -> None:
        """The words are there. While the second look at them still runs, prepare the answer they would get."""
        run.decoded = anchor
        if not transcript.usable or run.area_id is None or run.spec_anchor != anchor:
            return
        if run.who is None and self.house.speaker.available and self.house.people.profiles():
            run.who = asyncio.ensure_future(self.who(bytes(run.audio)))
        woke, rest = split_wake(transcript.text, either=True)
        text = rest if woke else transcript.text
        if run.ahead is None or run.ahead_of != text:
            run.ahead_of = text
            run.ahead = asyncio.ensure_future(self._rehearse(run, anchor, text))
            run.ahead.add_done_callback(lambda done: self._rehearsed(run, anchor, done))

    async def _rehearse(self, run: Run, anchor: int, text: str) -> Rehearsed | None:
        session, area = self.sessions.get(run.area_id), self.house.areas.get(run.area_id)
        if (area is None or session is None or session.pending is not None or session.affair is not None or not has_words(text)
                or len(text) > 160 or not self.house.settings.get("brain.quick")):
            return None
        person_id = await asyncio.shield(run.who) if run.who is not None else None
        anrede = self._anrede(Turn(area=area, lang="de", text=text, person_id=person_id))
        found = await self.ahead.aside(
            lambda: self.ahead.rehearse(text, area, session, run.dice, anrede) if run.ahead_of == text else None)
        if found is not None and found.verdict.knows and found.reply and self._same_pause(run, anchor):
            # Voiced and uploaded now, it can start the moment the sentence is over.
            self.house.speech.prepare(found.reply, "de", [area])
        elif found is not None and not found.verdict.knows and self._same_pause(run, anchor) and run.ahead_of == text:
            self._ask_early(run, session, area, text, person_id, found)
        return found

    def _ask_early(self, run: Run, session: AreaSession, area: Area, text: str, person_id: str | None, found: Rehearsed) -> None:
        """A question the house cannot answer itself leaves for Gemini in this pause already, see brain/early.py."""
        if (run.kind == "followup" or run.faint or found.verdict.orders or self._unfinished(text, found)
                or person_id is None and self.house.settings.get("voice.known_speakers_only") or not self.house.secrets.has("gemini.api_key")):
            return
        turn = Turn(area=area, lang="de", text=text, person_id=person_id, detailed=wants_detail(text),
                    conversation=self._conversation(session), session=session)
        try:
            if self.house.brain.ask_early(turn, session.history, lambda sentence: self.house.piper.prerender(sentence, "de")) and run.trace:
                run.trace.mark("asked_early")
        except Exception:  # noqa: BLE001 - Without the head start the question is asked as ever.
            log.warning("question not asked early", exc_info=True)

    def _rehearsed(self, run: Run, anchor: int, done: asyncio.Future) -> None:
        if not done.cancelled() and done.exception() is not None:
            log.warning("answer not prepared ahead: %s", done.exception())
        if done is run.ahead and run.spec is not None and run.spec.done():
            self._maybe_finish(run, anchor, run.spec)

    def _maybe_finish(self, run: Run, anchor: int, done: asyncio.Future) -> None:
        """The sentence so far is understood. That decides how long a pause ends it, and perhaps this one is long enough."""
        if done.cancelled() or run.spec is not done or not self._same_pause(run, anchor):
            return
        full = int(self.house.settings.get("voice.end_silence_ms"))
        wait = full
        if done.exception() is None:
            _, transcript = done.result()
            if transcript.usable and run.area_id:
                self.prepare(transcript.text, self.house.areas.get(run.area_id))
                self._look_ahead(run, anchor, transcript)
                wait = self._patience(run, transcript.text, full)
        self._wait_for(run, wait)
        if run.endpointer.silence_ms >= wait:
            self._finish(run, "end")

    def _patience(self, run: Run, text: str, full: int) -> int:
        """Milliseconds of silence that end this sentence: few after a whole order, many where it cannot end."""
        session, area = self.sessions.get(run.area_id), self.house.areas.get(run.area_id)
        if session is not None and (session.pending is not None or session.affair is not None):
            return full  # "Ja … nein, doch nicht."
        ahead = run.ahead.result() if run.ahead is not None and run.ahead.done() and not run.ahead.cancelled() and run.ahead.exception() is None else None
        if self.complete(text, session):
            # "Wie warm ist es … im Schlafzimmer?"
            asked = quick.parse(text)
            return min(KNOWN_END_MS if asked and asked.kind in ("temp", "status") and not asked.room else FAST_END_MS, full)
        if self._fast_order(text, session, area):
            return min(KNOWN_END_MS, full)
        if run.ahead is not None and not run.ahead.done():
            return full + LOOK_GRACE_MS  # A moment later it is known what became of it.
        if self._unfinished(run.ahead_of or text, ahead):
            return max(OPEN_END_MS, full)
        woke, rest = split_wake(text)
        if ahead is not None and ahead.verdict.orders or _VERB_FIRST.match((rest if woke else text).strip(" .!?,").casefold()):
            return full  # "Fahr die Jalousie auf … fünfzig Prozent", "Stelle die Heizung an": not one of the plain orders above.
        if ahead is not None and ahead.verdict.knows and self.house.settings.get("voice.fast_end"):
            return min(KNOWN_END_MS, full)
        return full

    @staticmethod
    def _unfinished(text: str, ahead: Rehearsed | None) -> bool:
        """Nobody ends a sentence like this. The speaker is still thinking."""
        words = text.strip(" .!?,").casefold()
        if _GOES_ON.search(words) or _AUF_WHAT.search(words) or _VERB_FIRST.match(words) and re.search(r" (?:das|die)$", words):
            return True
        if ahead is None:
            return False
        return ahead.lacks or bool(_VERB_FIRST.match(words)) and not ahead.verdict.knows and len(words.split()) <= 6

    def prepare(self, text: str, area: Area | None) -> None:
        """Resolve an ordinary switch during a pause. Only a matching final transcript consumes it."""
        if area is None:
            return
        command = quick.parse(text)
        if not command or command.kind not in {"light", "dim", "named", "shade", "window"}:
            return
        entries, room = quick.targets(self.house, area, command)
        if entries:
            revision = (self.house.catalog.revision, self.house.areas.revision)
            self._prepared[area.id] = (command, revision, entries, room)

    def _known_room(self, room: str) -> bool:
        return (self.house.catalog.has_room(room) or self.house.areas.find(room, exact=True) is not None
                or normalize.basic(room) in self.room_names())

    def room_names(self) -> dict[str, str]:
        """Every way the household names a room (Loxone, areas, aliases.yaml) -> the room."""
        rooms = list(getattr(self.house.catalog.structure, "rooms", {}).values())
        for area in self.house.areas.list():
            rooms += area.rooms
        return self.house.aliases.room_names(rooms)

    def normalized(self, text: str) -> str:
        """The order in its normal form: see brain/normalize.py."""
        return normalize.rooms(normalize.basic(text), self.room_names(), saying.room_phrase, self._own_words())

    def spell_rooms(self, text: str) -> str:
        """ "Licht in Küche, Bad und Flur aus" -> "Licht in der Küche, im Bad und im Flur aus": only a list of known rooms."""
        rooms = self.room_names()
        if not re.search(r",| und ", text) or not rooms:
            return text
        name = "|".join(re.escape(spoken) for spoken in sorted(rooms, key=len, reverse=True))
        place = rf"(?:(?:im|in|in der|in dem|in den|auf der|auf dem|am|vom|der|dem|die|das|den) )?(?:{name})"
        found = re.compile(rf"(?<![\w-]){place}(?:(?:, und |, | und (?:auch )?){place})+(?![\w-])", re.I)
        one = re.compile(rf"{place}(?![\w-])", re.I)
        return found.sub(lambda run: one.sub(lambda m: saying.room_phrase(next(
            rooms[spoken] for spoken in sorted(rooms, key=len, reverse=True) if m[0].lower().endswith(spoken))), run[0]), text)

    def _per_room(self, text: str) -> list[str] | None:
        """ "Im Bad und im Büro auf 21 Grad und das Licht aus": one sentence per room of a list, the other parts as they are."""
        runs: list[list[str]] = []
        phrases = "|".join(re.escape(saying.room_phrase(room)) for room in sorted(set(self.room_names().values()), key=len, reverse=True))

        def note(run: re.Match) -> str:
            runs.append(re.findall(rf"(?:{phrases})(?![\w-])", run[0]))
            return f"§{len(runs) - 1}§"

        if not phrases:
            return None
        marked = re.sub(rf"(?<![\w-])(?:{phrases})(?:(?:, | und )(?:{phrases}))+(?![\w-])", note, text)
        if not runs:
            return None
        parts = []
        for part in (p.strip() for p in SPLIT.split(marked) if p and p.strip()):
            mark = re.search(r"§(\d+)§", part)
            parts += [part.replace(mark[0], place) for place in runs[int(mark[1])]] if mark else [part]
        return parts

    def _main_clause(self, area: Area, text: str) -> str | None:
        """ "Wir essen jetzt, mach im Esszimmer das Licht an": the one complete order beside a remark without any condition."""
        clauses = [c.strip() for c in re.split(r"[,.;!]+\s+", text.strip(" .!")) if c.strip()]
        if len(clauses) == 1 and (cut := re.match(r"(?P<remark>(?!(?:kannst|könntest|würdest|wer|wie|was|wo|bitte)\b)\S+(?: \S+){2,9}) (?P<order>(?:mache?|schalte?|fahre?|dimme?) .+)", clauses[0], re.I)):
            # The recognition writes no comma: "Der Kleine schläft gleich mach im Kinderzimmer das Rollo runter".
            clauses = [cut["remark"], cut["order"]]
        if not 2 <= len(clauses) <= 3 or len(text.split()) > 24:
            return None
        orders = [c for c in clauses if dialog.ORDER_START.match(c)]
        remarks = [c for c in clauses if c not in orders]
        if len(orders) != 1 or any(len(r.split()) < 2 or dialog.MEANS_MORE.search(r) or dialog.ASKS.match(r) or dialog.MORE_TO_DO.search(r) and not dialog.TOLD.search(r)
                                   for r in remarks) or dialog.MEANS_MORE.search(orders[0]):
            return None
        if "?" in text and not re.match(r"(?:kannst|könntest|würdest)\b", orders[0], re.I):
            return None
        order = orders[0].strip(" ?")
        if dialog.DARK.search(" ".join(remarks)) and re.fullmatch(r"(?:mache?|schalte?)(?: (?:bitte|mal|doch|was|etwas))* an", order, re.I):
            order = "mach das Licht an"
        rooms = {real for real, spoken in ((r, s) for s, r in self.room_names().items()) if re.search(rf"\b{re.escape(spoken)}\b", " ".join(remarks), re.I)}
        norm = self.normalized(order)
        if rooms and not any(re.search(rf"\b{re.escape(spoken)}\b", norm) for spoken in self.room_names()):
            if len(rooms) > 1:
                return None
            # "Die Sonne blendet im Büro, fahr das Rollo auf 50 Prozent": the blind over there, not the one here.
            norm = self.normalized(f"{saying.room_phrase(rooms.pop())} {norm}")
        return norm if self._resolve_part(area, None, norm) is not None else None

    def _own_words(self) -> frozenset[str]:
        """Compounds that name a device and not a room: "Außenlicht" on the terrace, while the room "Außen" has no light."""
        catalog = self.house.catalog
        if self._own_words_of != (catalog.revision, self.house.areas.revision):
            allowed = catalog.entries(only_allowed=True)
            rooms = self.room_names()
            words = {word for e in allowed for name in (e.name, *e.aliases) for word in re.findall(r"[a-zäöüß]+", name.lower())}
            keep = set()
            for word in words:
                tail = next((t for t in ("beleuchtung", "lampe", "leuchte", "licht") if word.endswith(t) and len(word) > len(t) + 1), None)
                room = tail and next((r for spoken, r in rooms.items() if word[: -len(tail)] == spoken), None)
                if room and not any(e.room == room and e.group == "light" for e in allowed):
                    keep.add(word)
            self._own_words_cache = frozenset(keep)
            self._own_words_of = (catalog.revision, self.house.areas.revision)
        return self._own_words_cache

    def _fast_order(self, text: str, session: AreaSession | None, area: Area | None) -> bool:
        """A whole order for one clear target, so a short pause cannot be the middle of the sentence.

        Never for the gate or the alarm, never when the sentence ends in a word that carries on ("und",
        "aber", "nicht"), and never while a question waits for an answer.
        """
        if area is None or not self.house.settings.get("voice.fast_end") or not self.house.settings.get("brain.quick"):
            return False
        if session is not None and (session.pending is not None or session.affair is not None):
            return False
        woke, rest = split_wake(text)
        words = (rest if woke else text).strip(" .!?,").casefold()
        if not words or re.search(r"\b(?:und|oder|aber|dann|sondern|außer|ausser|nicht|bitte nicht|mit|bei|im|in|am|auf)$", words):
            return False
        command = quick.parse(words)
        if command is None or command.kind not in _FAST_KINDS:
            return False
        if command.kind == "music":
            return command.action in {"pause", "play", "louder", "quieter", "next", "previous", "volume"}
        if command.room and not self.house.catalog.has_room(command.room) and self.house.areas.find(command.room, exact=True) is None:
            return False
        entries, _ = quick.targets(self.house, area, command)
        return bool(entries) and not any(e.critical for e in entries)

    def complete(self, text: str, session: AreaSession | None = None) -> bool:
        """Only finish a read-only request early. Actions can still be corrected."""
        if session is not None and (session.pending is not None or session.affair is not None):
            return False
        command = quick.parse(text)
        return command is not None and command.kind in _EARLY_READINGS

    async def _transcribe(self, audio: bytes, area_id: str | None = None):
        with until_given_up():
            return await self._listen(audio, area_id)

    async def _listen(self, audio: bytes, area_id: str | None):
        house = self.house
        mark("look")
        pcm = high_pass(audio, int(house.settings.get("mic.noise_filter")))
        transcript = await asyncio.to_thread(
            house.stt.transcribe,
            pcm,
            model=house.settings.get("stt.model"),
            language=house.settings.get("stt.language"),
            prompt=self._stt_prompt(area_id),
            raw=audio,
        )
        mark("decoded")
        if (early := _heard_early.get()) is not None:
            early(transcript)
        transcript = await ear.settle(house, area_id, transcript)
        mark("settled")
        return pcm, transcript

    async def on_stop(self, mic: "Mic", abort: bool) -> None:
        run = self.runs.get(mic.id)
        if run is None:
            return
        if run.state == "collecting":
            self.runs.pop(mic.id, None)
            if run.area_id:
                self.session(run.area_id).drop(mic.id)
                self._phase(run.area_id)
        elif run.state == "listening" and abort:
            self._replace_run(mic.id)
            if run.kind == "enroll" and (job := self.enroll.get(mic.id)):
                self._end_enroll(job)
            if run.area_id:
                self.session(run.area_id).reset()
                self._phase(run.area_id)
        elif run.state == "listening":
            self._finish(run, "end" if run.endpointer.speech_started else "timeout")

    def _decide(self, area_id: str, window: float | None = None) -> None:
        session = self.sessions.get(area_id)
        if session is None or session.phase != Phase.COLLECTING:
            return
        if window is not None and session.window_started != window:
            return  # The timer of a wake that is over. The new one has its own.
        winner, losers = session.decide()
        for loser in losers:
            run = self.runs.pop(loser, None)
            if run:
                # Over for good: its watchdog would otherwise end the next sentence at this board two seconds later.
                run.state = "done"
                if run.trace:
                    run.trace.mark("rejected", "other_microphone")
                self.house.mics.send(run.mic, "RUN_END")
        run = self.runs.get(winner) if winner else None
        if run is None:
            session.reset()
            self._phase(area_id)
            return
        run.state = "listening"
        self.house.mics.send(run.mic, "STT_START")
        buffered = session.buffered_audio()
        run.audio.extend(buffered)
        self._phase(area_id)
        result = run.endpointer.feed(buffered)
        if result != "continue":
            self._finish(run, result)

    def _finish(self, run: Run, result: str) -> None:
        if run.state == "done":
            return
        if run.area_id and not self._fresh(run.area_id, run.gen):
            # A newer sentence already owns the Bereich. Ending this stream would cut that one off.
            run.state = "done"
            self.runs.pop(run.mic.id, None)
            return
        run.state = "done"
        run.mic.diag["audio_s"] = round(len(run.audio) / 32000, 1)
        # One RUN_END while the board still streams. After STT_VAD_END the board waits for a
        # RUN_END, but drops one that arrives while its microphone is still stopping, and then
        # never listens for "Jarvis" again until it reconnects.
        self.house.mics.send(run.mic, "RUN_END")
        audio = bytes(run.audio)
        if run.kind == "enroll":
            self.house.background(self._enroll_step(run, audio, result), "enroll")
            return
        if run.trace:
            if result == "end" and run.endpointer.silence_ms < int(self.house.settings.get("voice.end_silence_ms")):
                run.trace.mark("fast_end", str(run.endpointer.silence_ms))
            if run.endpointer.speech_started:
                run.trace.mark("speech_end", moment=time.monotonic() - run.endpointer.silence_ms / 1000)
            run.trace.mark(result)
        if result == "timeout":
            if run.kind == "command" and len(audio) >= 32000:
                # Someone may have spoken too softly to stand out from the room. The recognition hears more than the level.
                run.faint = True
                self.house.background(self._process(run, audio), "voice")
                return
            self._unheard(run, audio)
            return
        self.house.background(self._process(run, audio), "voice")

    def _unheard(self, run: Run, audio: bytes, text: str = "") -> None:
        """The board listened and no sentence came."""
        self._nothing(
            run.mic, "Nach dem Weckwort wurde keine Sprache erkannt" if run.kind == "command" or not audio
            else "Auf die Nachfrage kam keine Antwort",
            f"{len(audio) / 32000:.1f} s Ton vom Board empfangen, mittlerer Pegel {int(rms(audio))}" if audio
            else "Vom Board kam kein Ton an. Verbindung und Firmware des Mikrofons prüfen.", text=text,
        )
        if self.runs.get(run.mic.id) is run:
            self.runs.pop(run.mic.id, None)
        session = self.session(run.area_id)
        # Open questions end here. What was talked about stays for the next "Jarvis", as after any other answer.
        session.wait_for_name(float(self.house.settings.get("voice.conversation_s")))
        self._phase(run.area_id)
        now = time.monotonic()
        if run.kind == "command" and not audio and now - self._no_sound_at.get(run.mic.id, float("-inf")) >= NO_SOUND_EVERY_S:
            self._no_sound_at[run.mic.id] = now
            self._tell(run.area_id, "Verzeihung, vom Mikrofon kommt gerade kein Ton bei mir an.")
        elif run.cut_off:
            self._interrupted(run)

    def _interrupted(self, run: Run) -> None:
        """A wake cut off a sentence that was still being answered, and then nobody spoke."""
        self._tell(run.area_id, "Verzeihung, ich wurde unterbrochen. Bitte sagen Sie es noch einmal.")

    # ------------------------------------------------------------ process
    def _stt_prompt(self, area_id: str | None = None) -> str:
        """Names the recognition should lean on, the speaking room first.

        For Whisper, which reads the first 400 characters, so in a large house the order decides which names
        help (Kroko leans on voice/wording.py instead): the room the board is in, its devices and moods, then every Loxone
        room, the other areas and audio zones, then the remaining devices.
        """
        house = self.house
        catalog = house.catalog
        state = house.miniserver.state
        entries = catalog.entries(only_allowed=True)
        area = house.areas.get(area_id) if area_id else None
        here = {r.casefold() for r in (area.rooms if area else [])}

        def moods(pool):
            names = []
            for entry in pool:
                if entry.type == "LightControllerV2":
                    names.extend(str(m.get("name") or "") for m in catalog.moods(entry.uuid, state))
            return names

        local = [e for e in entries if e.room and e.room.casefold() in here]
        ordered = [persona.name()]
        if area is not None:
            ordered += [area.name, *area.rooms]
            for entry in local:
                ordered += [entry.name, *entry.aliases]
            ordered += moods(local)
        ordered += sorted(set((getattr(catalog, "structure", None) and catalog.structure.rooms or {}).values()))
        for other in house.areas.list():
            ordered += [other.name, *other.rooms]
        ordered += [z.name for z in house.miniserver.structure.zones()]
        for entry in entries:
            ordered += [entry.name, *entry.aliases]
        ordered += moods(entries)
        seen: list[str] = []
        known: set[str] = set()
        for name in ordered:
            name = (name or "").strip()
            if name and name.casefold() not in known and not re.fullmatch(r"[A-Z]{0,3}\d+", name):
                known.add(name.casefold())
                seen.append(name)
        return ", ".join(seen)[:600]

    def _identify(self, pcm: bytes) -> str | None:
        recognizer = self.house.speaker
        profiles = self.house.people.profiles()
        if not profiles or not recognizer.available:
            return None
        embedding = recognizer.embed(pcm)
        if embedding is None:
            return None
        return identify(embedding, profiles).person_id

    async def who(self, pcm: bytes) -> str | None:
        """The person speaking, or None when that is unknown, takes too long or fails. Never costs the sentence."""
        try:
            return await asyncio.wait_for(asyncio.to_thread(self._identify, pcm), SPEAKER_TIMEOUT)
        except Exception as exc:  # noqa: BLE001
            log.warning("speaker not identified: %s", type(exc).__name__, exc_info=not isinstance(exc, TimeoutError))
            return None

    async def _process(self, run: Run, audio: bytes) -> None:
        token = voice_trace.set(run.trace)
        try:
            await self._process_audio(run, audio)
        finally:
            voice_trace.reset(token)

    async def _process_audio(self, run, audio):
        house = self.house
        session = self.session(run.area_id)
        area = house.areas.get(run.area_id)
        if not self._fresh(run.area_id, run.gen):
            return
        session.start_thinking()
        self._phase(run.area_id)
        started = time.monotonic()
        output = None
        stats: dict = {}
        stats_token = turn_stats.set(stats)
        try:
            heard_first: list[str] = []
            ready = run.spec is not None and run.spec_anchor == run.endpointer.last_speech_ms
            who = run.who if ready and run.who is not None else asyncio.ensure_future(self.who(audio))
            try:
                if ready:
                    pcm, transcript = await asyncio.wait_for(asyncio.shield(run.spec), STT_TIMEOUT)
                else:
                    early = _heard_early.set(lambda first: heard_first.append(first.text))
                    try:
                        pcm, transcript = await asyncio.wait_for(self._transcribe(audio, run.area_id), STT_TIMEOUT)
                    finally:
                        _heard_early.reset(early)
            except asyncio.TimeoutError:
                mark("error", "stt_timeout")
                log.error("speech recognition did not answer within %s s", STT_TIMEOUT)
                house.events.log("voice", "Spracherkennung antwortet nicht", f"nach {STT_TIMEOUT} s abgebrochen")
                self._nothing(run.mic, f"Die Spracherkennung hat {STT_TIMEOUT} s lang nicht geantwortet",
                              "Der Server ist überlastet oder die Erkennung hängt. Hält das an, den Dienst neu starten.",
                              pause_ms=run.endpointer.silence_ms, stt_ms=STT_TIMEOUT * 1000)
                if self._fresh(run.area_id, run.gen) and area is not None:
                    await house.speech.say(persona.voiced(NO_RECOGNITION), "de", [area])
                if self._fresh(run.area_id, run.gen):
                    session.reset()
                    self._phase(run.area_id)
                return
            mark("transcript", "usable" if transcript.usable else "empty")
            transcribed = time.monotonic()
            stt_ms = int((transcribed - started) * 1000)
            run.heard, run.stt_ms = transcript.text if transcript.usable else "", stt_ms
            self._board(run.mic, f"Erkannt: „{transcript.text[:80]}“" if transcript.usable else "Erkennung ohne verwertbaren Satz")
            if self.runs.get(run.mic.id) is run:
                self.runs.pop(run.mic.id, None)
            if not self._fresh(run.area_id, run.gen):
                return
            if area is None:
                session.reset()
                self._phase(run.area_id)
                return
            said = self._recent_said(area.id)
            plainly = heard_first[-1] if heard_first else transcript.text
            # Never as the answer to an open question: a gate needs a yes that was really spoken.
            # Nor as a guess: the end of "Jarvis" alone was once read as "alles aus" and switched the light.
            if run.faint and (session.pending is not None or not transcript.usable or not _same_words(plainly, transcript.text)
                              or quick.parse(split_wake(transcript.text, either=True)[1] or transcript.text) is None):
                self._unheard(run, audio, transcript.text)
                return
            if not transcript.usable:
                if not self._owed(run, session):
                    # Room noise, or a wake the model invented. Stay quiet, but say so in the log.
                    await self._drop(area, run, "Kein verwertbarer Satz erkannt")
                    return
                # Someone said "Jarvis" and then spoke: an answer is owed, even if it is only that he did not understand.
                await self._say_line(area, run, _missed(transcript.lang or "de"), transcript.lang or "de",
                                     transcript.text, stt_ms, started)
                return
            session.missed = 0
            woke, rest = split_wake(transcript.text, either=True)
            spoken = rest if woke else transcript.text
            if woke and not has_words(rest):
                # Just "Jarvis": keep the conversation and listen for the command.
                await self._listen_for_command(area, run)
                return
            if self._own_voice(run, spoken or transcript.text, said):
                await self._drop(area, run, "Nachhall der letzten Ansage")
                return
            if self._blip(run, session) and session.pending is None and quick.parse(spoken) is None and not self._whole_sentence(run, spoken):
                await self._drop(area, run, "Zu kurz für einen Befehl")
                return
            if session.pending is None and _hush(spoken) and not dialog.stops(spoken, session.last_order):
                house.events.log("voice", f"„{transcript.text}“", f"{persona.name()} schweigt")
                self._nothing(run.mic, "Jarvis sollte schweigen", text=transcript.text,
                              pause_ms=run.endpointer.silence_ms, stt_ms=stt_ms)
                session.reset()
                self._phase(area.id)
                return
            # Recognition runs alongside transcription. A pending decision belongs
            # to its speaker, so use the actual recognition result for that turn.
            known_only = house.settings.get("voice.known_speakers_only")
            person_id = await who
            if not self._fresh(run.area_id, run.gen):
                return
            if known_only and person_id is None:
                await self._drop(area, run, "Stimme nicht zugeordnet")
                return
            house.sample.capture(area.id, "esp", audio, run.trace)
            brain_started = time.monotonic()
            # A follow-up that starts with "Jarvis" is a new command, not room talk.
            followup = run.kind == "followup" and not woke and not run.named
            if not self._fresh(run.area_id, run.gen):
                return
            anrede = self._anrede(Turn(area=area, lang=transcript.lang, text=spoken, person_id=person_id))

            async def hold() -> None:
                if self._fresh(run.area_id, run.gen):
                    # The answer follows this line; no pause for the echo in between.
                    await house.speech.say(hold_line(transcript.lang, anrede), transcript.lang, [area], linger=False)

            # The board reported "Jarvis", the text does not show it, and nobody seems to be asked anything. Orders and
            # house matters are settled locally as ever; only Gemini may then decide that it was the television.
            session.doubtful = bool(
                not followup and not woke and session.pending is None and session.affair is None
                and not _SAID_TO_HIM.search(spoken.strip()))
            if session.doubtful and not session.history and _chatter(spoken):
                session.awaiting_command = False
                await self._drop(area, run, "Weckwort wohl falsch erkannt, der Satz galt nicht Jarvis")
                return
            metrics = {}
            spoke_at = time.monotonic()

            async def play_sentence(sentence):
                session.start_speaking()
                self._note_said(area.id, sentence)
                sample = {}
                token = output_started.set(sample)
                try:
                    # A piece followed right away by the next piece of the answer keeps the Bereich speaking.
                    more = output is not None and output.pending()
                    heard = await house.speech.say(sentence, transcript.lang, [area], linger=not more)
                finally:
                    output_started.reset(token)
                if "began" in sample and "began" not in metrics:
                    metrics["began"] = sample["began"]
                    metrics["voice"] = dict(house.speech.last_timing)
                return heard

            async with SentenceOutput(play_sentence, lambda: self._fresh(area.id, run.gen),
                                      lambda sentence: house.piper.prerender(sentence, transcript.lang),
                                      merge=True, gather=GATHER_S,
                                      ahead=lambda text: house.speech.prepare(text, transcript.lang, [area])) as output:
                self._streams[area.id] = output
                with measure_switch(transcribed, started - run.endpointer.silence_ms / 1000) as trace:
                    trace.station = run.mic.id
                    async with asyncio.timeout(TURN_TIMEOUT):
                        random.seed(run.dice)  # The wording that was prepared in the pause.
                        reply, done = await self.handle_text(
                            session, area, spoken, transcript.lang, person_id,
                            followup=followup and not session.awaiting_command,
                            hold=None if session.doubtful else hold  # No "Einen Moment" for the television.
                        )
                resolved = time.monotonic()
                mark("answer")
                brain_ms = int((resolved - brain_started) * 1000)
            switching = trace.measurements()
            if switching:
                self.switches.append(switching)
            if not self._fresh(run.area_id, run.gen):
                return
            if not reply and not done:
                if followup and not session.awaiting_command:
                    house.events.log("voice", f"Nicht an {persona.name()}: „{transcript.text}“", "Gespräch beendet")
                    self._nothing(run.mic, "Nicht an Jarvis gerichtet, Gespräch beendet", text=transcript.text,
                                  pause_ms=run.endpointer.silence_ms, stt_ms=stt_ms)
                    session.reset()
                    self._phase(area.id)
                    return
                if session.doubtful:
                    session.awaiting_command = False
                    await self._drop(area, run, "Weckwort wohl falsch erkannt, der Satz galt nicht Jarvis")
                    return
                reply = _missed(transcript.lang)
            session.awaiting_command = False
            latency = int((resolved - started) * 1000)
            self.latencies.append(latency)
            self.last = utterance = {
                "ts": time.time(),
                "trace_id": run.trace.id if run.trace else None,
                "area": area.name,
                "text": spoken,
                "reply": reply,
                "actions": done,
                "ms": latency,
                "timing": {"stt": stt_ms, "brain": brain_ms, **switching},
                "switch_summary": self.switch_summary(),
            }
            house.events.publish({"type": "utterance", "utterance": self.last})
            house.events.log("voice", f"„{spoken}“", reply[:200])

            def log_turn() -> None:
                began = metrics.get("began")
                house.voicelog.add(voicelog.build(
                    source="Mikrofon", area=area.name, text=spoken, reply=reply, actions=done,
                    pause_ms=run.endpointer.silence_ms, stt_ms=stt_ms,
                    to_audio_ms=(began - transcribed) * 1000 if began else None,
                    answer_ms=(resolved - transcribed) * 1000, voice=metrics.get("voice"), stats=stats, switching=switching,
                    route=session.route,
                ))

            if not reply:
                log_turn()
            if reply:
                if not self._fresh(run.area_id, run.gen):
                    return
                session.start_speaking()
                rest = output.remainder(reply)
                if not rest:
                    heard = output.heard
                else:
                    # Only what the stream has not said yet: an offer, a failure note, or the whole reply.
                    if not output.sentences:
                        house.speech.last_timing = {}
                    heard = await play_sentence(rest) and output.heard
                mark("playback_result", "reported" if heard else "unconfirmed")
                log_turn()
                if "began" in metrics:
                    utterance["timing"]["transcript_to_audio_ms"] = (metrics["began"] - transcribed) * 1000
                if self._fresh(run.area_id, run.gen):
                    self.note_playback(session, reply, heard and not house.speech.interrupted_since(area.id, spoke_at))
                if self.last is utterance:
                    utterance["timing"]["voice"] = house.speech.last_voice_ms
                    utterance["timing"].update(house.speech.last_timing)
                    house.events.publish({"type": "utterance", "utterance": utterance})
                if not self._fresh(run.area_id, run.gen) or house.speech.interrupted_since(area.id, spoke_at):
                    # The new sentence after "Jarvis" owns the Bereich now.
                    return
                offer = await self.take_suggestion(session)
                if not self._fresh(run.area_id, run.gen):
                    return
                if offer is not None:
                    heard = await house.speech.say(offer.question, transcript.lang, [area])
                    if not self._fresh(run.area_id, run.gen) or house.speech.interrupted_since(area.id, spoke_at):
                        return
                    self.note_playback(session, offer.question, heard)
            if not self._fresh(run.area_id, run.gen):
                return
            if session.phase in (Phase.SPEAKING, Phase.THINKING) and (
                not session.keep_talking(float(house.settings.get("voice.conversation_s")))
                or not (house.settings.get("voice.free_followup") or (reply and session.expects_reply()))
            ):
                session.wait_for_name(float(house.settings.get("voice.conversation_s")))
                self._phase(area.id)
            elif session.phase in (Phase.SPEAKING, Phase.THINKING):
                seconds = float(house.settings.get("voice.followup_s"))
                if session.pending is not None or session.affair is not None:
                    seconds = max(seconds, OFFER_FOLLOWUP_MIN)
                await self._await_reply(area, run, seconds)
        except Exception as exc:  # noqa: BLE001
            mark("error", "processing")
            log.exception("voice processing failed")
            self._nothing(run.mic, f"Fehler bei der Verarbeitung: {type(exc).__name__}: {exc}",
                          text=getattr(run, "heard", ""), pause_ms=run.endpointer.silence_ms, stt_ms=getattr(run, "stt_ms", 0))
            if self._fresh(run.area_id, run.gen) and area is not None:
                try:
                    await house.speech.say(_too_long("de") if isinstance(exc, TimeoutError) else _failed("de"), "de", [area])
                except Exception:  # noqa: BLE001
                    log.debug("failure line was not spoken", exc_info=True)
            if self._fresh(run.area_id, run.gen):
                session.reset()
                self._phase(run.area_id)
        finally:
            session.doubtful = False
            self._active_at = time.monotonic()
            turn_stats.reset(stats_token)
            if output is not None and self._streams.get(run.area_id) is output:
                self._streams.pop(run.area_id)
            if self.runs.get(run.mic.id) is run:
                self.runs.pop(run.mic.id, None)

    async def _say_line(self, area: Area, run: Run, reply: str, lang: str, spoken: str, stt_ms: int, started: float) -> None:
        """A line we owe the speaker even though there is no real answer: not understood, or a failure."""
        if not self._fresh(run.area_id, run.gen):
            return
        house = self.house
        session = self.session(run.area_id)
        session.missed += 1
        self.last = {
            "ts": time.time(),
            "area": area.name,
            "text": spoken,
            "reply": reply,
            "actions": [],
            "ms": int((time.monotonic() - started) * 1000),
            "timing": {"stt": stt_ms, "brain": 0},
        }
        house.events.publish({"type": "utterance", "utterance": self.last})
        house.events.log("voice", f"„{spoken or '—'}“", reply)
        house.voicelog.add(voicelog.dropped(
            source="Mikrofon", area=area.name, reason="Nicht verstanden, Jarvis hat nachgefragt", text=spoken,
            pause_ms=run.endpointer.silence_ms, stt_ms=stt_ms))
        session.start_speaking()
        self._note_said(area.id, reply)
        await house.speech.say(reply, lang, [area])
        if not self._fresh(run.area_id, run.gen):
            return
        await self._await_reply(area, run, float(house.settings.get("voice.followup_s")) or 8)

    def _note_said(self, area_id: str, text: str) -> None:
        if text:
            self._said[area_id] = (time.monotonic(), text)

    def _recent_said(self, area_id: str) -> str:
        noted = self._said.get(area_id)
        if noted is None or time.monotonic() - noted[0] > SAID_MEMORY_S:
            return ""
        return noted[1]

    def _owed(self, run: Run, session: AreaSession) -> bool:
        """Someone spoke to Jarvis and it was not understood: say so. Noise gets no answer.

        After "Jarvis" that holds for the sentence and, once, for its repetition. In a follow-up window it holds
        while Jarvis waits for a command or for the answer to his own question.
        """
        ep = run.endpointer
        if not ep.speech_started or run.echo == "tail" or session.missed >= 2:
            return False
        if run.kind != "followup":
            return not self._blip(run, session)
        return ep.speech_ms >= MIN_COMMAND_MS and (
            run.named or session.awaiting_command or session.missed == 1 or (session.missed == 0 and session.expects_reply()))

    def _own_voice(self, run: Run, heard: str, said: str) -> bool:
        """The microphone picked up Jarvis himself. Never after a wake word in a quiet room: "Licht aus" right after
        "Ich schalte das Licht aus" is an order, however much it sounds like the last answer."""
        if run.kind == "command" and not run.echo:
            return False
        if run.kind == "followup" and run.endpointer._speech_from > ECHO_WITHIN_MS:
            return False
        return _echo(heard, said, shortest=1 if run.echo == "tail" else 8)

    def _blip(self, run: Run, session: AreaSession) -> bool:
        """A wake with almost no voice behind it. A yes to an open question is still a sentence."""
        if run.kind == "followup" or session.pending is not None or not run.endpointer.speech_started:
            return False
        return run.endpointer.speech_ms < MIN_COMMAND_MS

    def _whole_sentence(self, run: Run, text: str) -> bool:
        """The voice hardly stood out from the room, but these are the words of somebody who wants something: a question
        or an order from its first word to its last. A scrap from the television starts or ends in the middle."""
        words = re.sub(r"[^a-zäöüß ]", " ", text.casefold()).split()
        if len(words) < 3 or self._unfinished(text, None):
            return False
        return bool(_ASKS_OR_ORDERS.match(" ".join(words)))

    async def _listen_for_command(self, area: Area, run: Run) -> None:
        """The wake word arrived without a sentence yet. Keep the microphone open for it."""
        session = self.session(area.id)
        session.woke()
        session.activation_id = run.trace.id if run.trace else None
        session.awaiting_command = True
        await self._await_reply(area, run, float(self.house.settings.get("voice.followup_s")) or 8)

    async def _await_reply(self, area: Area, run: Run, seconds: float) -> None:
        """Open the microphone without "Jarvis" for a moment, and close the window again if nobody speaks."""
        session = self.session(area.id)
        session.open_followup(run.mic.id, seconds)
        self._phase(area.id)
        if session.phase != Phase.FOLLOWUP:
            return
        asyncio.get_running_loop().call_later(seconds + 0.5, self._expire, area.id, session.followup_until)
        await self.house.mics.listen(run.mic)

    async def _drop(self, area: Area, run: Run, reason: str) -> None:
        """The microphone reacted, but nobody asked for anything. Stay quiet."""
        mark("rejected", reason)
        session = self.session(area.id)
        self.house.events.log("voice", reason, "")
        self._board(run.mic, reason)
        self.house.voicelog.add(voicelog.dropped(
            source="Mikrofon", area=area.name, reason=reason, text=getattr(run, "heard", ""),
            pause_ms=run.endpointer.silence_ms, stt_ms=getattr(run, "stt_ms", 0)))
        remaining = session.followup_until - time.monotonic()
        if run.kind == "followup" and session.followup_mic and remaining > 0.4:
            session.phase = Phase.FOLLOWUP
            self._phase(area.id)
            await self.house.mics.listen(run.mic)
            return
        session.wait_for_name(float(self.house.settings.get("voice.conversation_s")))
        self._phase(area.id)
        if run.cut_off:
            self._interrupted(run)

    def _expire(self, area_id: str, until: float) -> None:
        session = self.sessions.get(area_id)
        if session and session.phase == Phase.FOLLOWUP and session.followup_until == until:
            session.wait_for_name(float(self.house.settings.get("voice.conversation_s")))
            self._phase(area_id)

    async def handle_text(
        self,
        session: AreaSession,
        area: Area,
        text: str,
        lang: str,
        person_id: str | None,
        origin: str = "",
        followup: bool = False,
        hold: Any = None,
    ) -> tuple[str, list[str]]:
        """The spoken reply and the actions taken. An empty reply means: not meant for Jarvis, stay quiet."""
        if text.casefold().strip(" .!?") in {"vergiss den kontext", "vergiss das gespräch", "forget this conversation"}:
            session.reset()
            session.last_order = session.topic = None
            return ("Gespräch vergessen." if lang == "de" else "Conversation forgotten."), []
        trace = active_switch.get()
        station = trace.station if trace else origin
        if person_id is not None:
            for other in (*self.sessions.values(), *(live.session for live in self.house.live_sessions)):
                if other is not session and other.pending and other.pending.person_id == person_id:
                    other.pending = None
        if lang == "de" and (alarm := emergency.reply(text)) is not None:
            session.reset()
            session.route = {"text": text[:200]}
            self._routed(session, "lokal", "Notfall, nichts geschaltet")
            _remember(session, text, alarm)
            return alarm, []
        pending = session.pending
        if (pending and pending.person_id is not None and person_id is None and time.monotonic() - pending.created <= 30
                and lang == "de" and confirm.classify(text) == confirm.Answer.YES):
            # A short "Ja" is often too little to know the voice. The question stays open for the one it was put to,
            # who can say it again. The yes of somebody else who was recognised still ends it, below.
            session.route = {"text": text[:200]}
            self._routed(session, "lokal", "Ja von einer unbekannten Stimme")
            return persona.voiced("Verzeihung, die Stimme habe ich nicht erkannt. Bitte bestätigen Sie es noch einmal."), []
        if pending and (time.monotonic() - pending.created > 30 or
                        (pending.area_id and pending.area_id != area.id) or
                        (pending.station and pending.station != station) or
                        pending.person_id != person_id):
            asked_other = time.monotonic() - pending.created <= 30 and pending.person_id not in (None, person_id)
            session.pending = None
            if asked_other and session.affair is None and lang == "de" and confirm.classify(text) == confirm.Answer.YES:
                session.route = {"text": text[:200]}
                self._routed(session, "lokal", "Ja auf die Frage an jemand anderen")
                return "Diese Frage war an jemand anderen gerichtet. Ich habe nichts ausgeführt.", []
        session.route = {"text": text[:200]}
        if session.pending is None and session.affair is None and confirm.classify(text) == confirm.Answer.YES:
            self._routed(session, "lokal", "Ja ohne offene Frage")
            return ("Im Moment ist nichts offen, das ich bestätigen könnte." if lang == "de"
                    else "There is nothing waiting for a yes at the moment."), []
        began, clock, topic = time.monotonic(), time.time(), session.topic
        result = await self._route_text(session, area, text, lang, person_id, origin, followup, hold)
        if not result[0]:
            session.topic = topic  # Not meant for Jarvis.
        if result[1] and session.undo is not None and session.undo.at < began:
            session.undo = None  # Something else was changed since: "rückgängig" must not reach past it.
        if result[1]:
            self.account.note(clock, text, area.id)
        if result[1] and session.last_order is None:
            session.last_order = dialog.LastOrder(None, person_id, area.id)
        if "stage" not in session.route:
            self._routed(session, "lokal", "Gesprächsablauf: Rückfrage, Bestätigung oder Hinweis")
        if session.pending is not None:
            session.pending.area_id = area.id
            session.pending.station = station
            if session.pending.kind in {"control", "config"} and person_id is None:
                session.pending = None
                done = result[1]
                prefix = (", ".join(done) + ". ") if done else ""
                return prefix + ("Dafür muss ich die Stimme sicher erkennen. Das ist mir eben nicht gelungen." if lang == "de"
                                 else "I need to recognise your voice for this request."), done
            if session.pending.kind == "control":
                try:
                    session.pending.commands = [self.house.catalog.commands(e, op, v, v2, self.house.miniserver.state)
                                                for e, op, v, v2 in session.pending.actions]
                except ActionError as exc:
                    session.pending = None
                    return str(exc), result[1]
        return result

    @staticmethod
    def _routed(session, stage: str, reason: str, command: quick.QuickCommand | None = None, **extra: Any) -> None:
        """Note how this sentence was routed. Shown per sentence on the Logs page."""
        session.route.update(stage=stage, reason=reason[:200], **extra)
        if command is not None:
            session.route["intent"] = {key: value for key, value in (
                ("art", command.kind), ("aktion", command.action), ("raum", command.room), ("gerät", command.device),
                ("wert", command.value if command.value is not None else command.scene), ("umfang", command.scope),
            ) if value not in (None, "")}

    def _taught(self, area, text: str) -> bool:
        """A sentence this household gave a meaning of its own: a routine, a scene or a block bound to it."""
        return bool(self.routines.get(area.id, text)) or (area.id, text.strip(" .!?").casefold()) in self.scene_names.names or any(
            op == "bound" for _, op, *_ in getattr(block_voice.resolve(self.house.catalog, area, text), "actions", ()))

    async def _not_yet(self, turn: Turn, text: str) -> str | None:
        """An order for a moment or a condition the standing orders could not read. It is never carried out now."""
        if (reply := await self.house.orders.later(turn) or await self.house.orders.for_a_while(turn)) is not None:
            self._routed(turn.session, "lokal", "Schaltung zum Vormerken")
            return reply
        if quick.split_delay(text) is not None or quick.restricted_switch_reply(text) and not (later.without_moment(text)):
            return None  # Has a clock, or is refused with its own words further down.
        order = later.without_moment(text)
        if order and not quick.restricted_switch_reply(order) and await self.rehearse(turn.area, order):
            question = "Um wie viel Uhr soll das sein? Ich habe noch nichts geschaltet."
            turn.pending = Pending("gap", question, person_id=turn.person_id, lang="de", state={"wants": "clock", "text": f"{order} {{}}"})
            self._routed(turn.session, "lokal", "Zeitpunkt ohne Uhrzeit, nichts geschaltet")
            return question
        restriction = "Diesen Zeitpunkt oder diese Bedingung kann ich nicht einordnen. Ich habe nichts geschaltet."
        if self.house.secrets.has("gemini.api_key"):
            reply, _ = await self._plan_with_gemini(turn.session, turn.area, text, turn.lang, turn.person_id, turn.origin, restriction)
            turn.pending = turn.session.pending
            return reply
        self._routed(turn.session, "lokal", "Zeitpunkt oder Bedingung unbekannt, nichts geschaltet")
        return restriction

    def _no_order(self, turn: Turn, text: str) -> str | None:
        """ "Ich mache das Licht aus" tells, "Kann ich das Licht ausmachen?" asks. Neither switches."""
        if later.told(text) and self._resolve_part(turn.area, None, self.normalized(re.sub(r"^\W*(?:\w+\W+)*?(?:ich|wir) ", "", text, count=1, flags=re.I))) is not None:
            self._routed(turn.session, "lokal", "Ankündigung, nichts geschaltet")
            return "Gut, das überlasse ich Ihnen. Ich habe nichts geschaltet."
        if (order := later.asked_leave(text)) is None:
            return None
        found = self._resolve_part(turn.area, None, self.normalized(order))
        if found is None:
            return None
        command, entries = found
        value = command.scene if command.kind == "mood" else command.value
        place = saying.room_phrase(entries[0].room) if len({e.room for e in entries}) == 1 and entries[0].room else ""
        part = saying.clause(entries[0], command.action, value, place if command.room else "") if len(entries) == 1 else None
        question = "Ja, das geht. Soll ich das übernehmen?"
        turn.pending = Pending("house", question, person_id=turn.person_id, lang="de",
                               state={"actions": [[e.short_id, command.action, value] for e in entries], "done": (part or "").rstrip(".") or "Erledigt"})
        self._routed(turn.session, "lokal", "Frage nach Erlaubnis, nichts geschaltet")
        return question

    def _as_written(self, area: Area, text: str) -> str:
        """Colloquial spelling, slips of the tongue and reasons out of the way, see brain/spoken.py."""
        names, text = self.room_names(), blocks.titled(blocks.exception(later.whole_question(text)))
        kids = [room for room in set(names.values()) if "kind" in room.casefold()]
        text = spoken.a_bit(text)
        text = spoken.written(text, names, saying.room_phrase(area.rooms[0]) if area.rooms else "",
                              saying.room_phrase(kids[0]) if len(kids) == 1 else "")
        return spoken.over_there(text, names, saying.room_phrase) or spoken.without_reason(text) or spoken.after_remark(text, dialog.MEANS_MORE) or text

    def _names_device(self, area: Area, text: str) -> bool:
        """Something in this house that the sentence could have switched."""
        return blocks.names_device(text, self.house, self.room_names()) or self._resolve_part(area, None, self.normalized(text)) is not None

    async def _in_plain_words(self, session, area, text, lang, person_id, origin, followup, hold):
        """The sentence taken apart into its blocks and put the usual way, None when that leads nowhere either."""
        if session.in_plain_words or session.pending is not None or session.affair is not None:
            return None
        plain = blocks.plain(text, self.house, self.room_names())
        if plain is None or plain == normalize.basic(text):
            return None
        session.in_plain_words, last = True, session.last_order
        try:
            result = await self._route_text(session, area, plain, lang, person_id, origin, followup, hold)
        finally:
            session.in_plain_words = False
        if result is None:
            session.last_order = last
        else:
            session.route["plain"] = plain
        return result

    async def _route_text(self, session, area, text, lang, person_id, origin, followup, hold):
        # An answer is weighed as it was heard. "Ja klar, ich komme gleich runter" is no yes, though the shortened sentence is one.
        heard = text
        text = _POLITE_IF.sub(" ", text).strip(" ,") or text
        text = _GREETED.sub("", spoken.without_name(text, JARVIS_WORD if persona.active() == persona.JARVIS else FRIDAY_WORD))
        if lang == "de":
            text = self._as_written(area, text)
            text = misheard.as_order(text)
            topic, session.topic = session.topic, followon.Topic(text, person_id, area.id)
            if (topic is not None and session.pending is None and session.affair is None and topic.valid(person_id, area.id)
                    and (whole := followon.complete(text, topic, self.room_names())) is not None):
                text = whole
                topic.at = time.monotonic()
                session.topic = topic  # Still the same subject: "Wie lange noch", "Und jetzt?"
            elif topic is not None and followon.courtesy(text):
                session.topic = topic  # "Danke" and "Wie bitte" name no subject. Everything else that is answered does.
            if session.pending is None and session.affair is None and self.house.settings.get("brain.quick"):
                if (why := spoken.no_step(text)) and not self._taught(area, text) and self._names_device(area, text):
                    self._routed(session, "lokal", "kein Schritt möglich, nichts geschaltet")
                    return why, []
                if misheard.tells_state(text) and not self._taught(area, text) and self._names_device(area, text):
                    self._routed(session, "lokal", "Feststellung, nichts geschaltet")
                    return "Das klang nach einer Feststellung, nicht nach einem Auftrag. Ich habe nichts geschaltet.", []
                if (meant := colloquial.meant(text, self.room_names(), self._own_words(), heard)) and not self._taught(area, text):
                    text = meant
        if lang == "de" and REPEAT.match(words_of(text)) and (said := session.last_spoken or self._recent_said(area.id)):
            # A question that is still open stays open.
            self._routed(session, "lokal", "letzten Satz wiederholt")
            return said, []
        if (session.pending is not None and session.pending.kind == "skill_timer"
                and self.house.skills.yes_or_no(heard) == confirm.Answer.UNCLEAR):
            session.pending = None  # Only a suggestion: the next question takes its usual way.
        last, session.last_order = session.last_order, None
        if session.pending is None and session.affair is None and self.house.settings.get("brain.quick"):
            if lang == "de":
                continued = await self._continue(session, area, text, lang, person_id, origin, followup, hold, last)
                if continued is not None:
                    return continued
                if (bare := _NO_LEAD.sub("", text)) != text and quick.parse(self.normalized(bare)) is not None:
                    text = bare
            lesson = self.routines.lesson(text, area, person_id, self._plan)
            if lesson:
                reply, session.pending = lesson
                return reply, []
            parts = self.routines.get(area.id, text)
            if parts:
                # A sentence this household taught: its commands run at once, without Gemini.
                session.last_targets = []
                turn = Turn(area=area, lang=lang, text=text, person_id=person_id, origin=origin, session=session)
                steps = self._plan(area, parts)
                if steps is None:
                    return "Das lässt sich gerade nicht ausführen. Ein Gerät dafür ist nicht mehr freigegeben.", []
                reply = await self._run_plan(turn, steps)
                self._routed(session, "lokal", "eigener Satz des Haushalts")
                session.pending = turn.pending  # "Unter 12 Grad?" waits for its answer.
                _remember(session, text, reply)
                return reply, turn.done
            turn = Turn(area=area, lang=lang, text=text, person_id=person_id, origin=origin, session=session)
            reply = await self.house.orders.handle(turn)
            if reply is not None:
                self._routed(session, "lokal", "Ablauf nach Zeit oder Zustand")
                session.pending = turn.pending
                _remember(session, text, reply)
                return reply, turn.done
            reply = await self.house.household.handle(turn)
            if reply is not None:
                self._routed(session, "lokal", "Haushalt: Liste, Notiz, Verlauf oder Rücknahme")
                session.pending = turn.pending
                _remember(session, text, reply)
                return reply, turn.done
            reply = await self.house.skills.handle(turn)
            if reply is not None:
                self._routed(session, "lokal", "Allgemeines: Rechnen, Kalender, Uhrzeit, Küche oder Plauderei")
                session.pending = turn.pending
                _remember(session, text, reply)
                return reply, turn.done
            taught = self._taught(area, text)
            # A sentence bound to a block or taught as a scene keeps its meaning.
            hangs = lang == "de" and not taught and later.names_condition(text)
            for part, why in () if taught else ((self.messages, "Durchsage oder Höflichkeit"), (self.timekeeping, "Timer, Wecker oder Erinnerung"), (self.account, "Auskunft über das eigene Tun"), (self.survey, "Auskunft über das Haus"),
                              *(() if hangs else ((self.comfort, "mehrere Geräte oder Ablauf im Haus"),))):
                reply = await part.handle(turn)
                if reply is not None:
                    self._routed(session, "lokal", why)
                    session.pending = turn.pending
                    _remember(session, text, reply)
                    return reply, turn.done
            if hangs and (answered := await self._not_yet(turn, text)) is not None:
                session.pending = turn.pending
                _remember(session, text, answered)
                return answered, turn.done
            if lang == "de" and not taught and (refused := self._no_order(turn, text)) is not None:
                session.pending = turn.pending
                _remember(session, text, refused)
                return refused, []
            if lang == "de" and not taught and (bare := misheard.without_lead(text, self.house, area)):
                self._routed(session, "lokal", "erstes Wort verhört, der Rest ist ein vollständiger Auftrag")
                text = bare
            elif (lang == "de" and not taught and (order := self._main_clause(area, text))
                  and blocks.plain(text, self.house, self.room_names()) is None):  # "Licht im Bad 50, Flur 20": no remark, an order
                self._routed(session, "lokal", "Nebenbemerkung überhört, der Auftrag ist vollständig")
                text = order
            if lang == "de" and not taught and misheard.reports(text) and self._resolve_part(area, None, self.normalized(text)) is not None:
                self._routed(session, "lokal", "Vergangenheit oder Bericht, nichts geschaltet")
                return "Das klang nach einem Bericht, nicht nach einem Auftrag. Ich habe nichts geschaltet.", []
            planned = self._schedule(area, text, lang, person_id, origin, session)
            if planned is not None:
                self._routed(session, "lokal", "Schaltung zum Vormerken")
                _remember(session, text, planned[0])
                return planned
            reply = await self.house.orders.later(turn) or await self.house.orders.for_a_while(turn)
            if reply is not None:
                self._routed(session, "lokal", "Schaltung zum Vormerken")
                _remember(session, text, reply)
                return reply, turn.done
            known = quick.parse(text)
            if (known is None or known.kind in quick.SCHEDULABLE | {"music", "gate", "alarm"}) and self.house.orders.not_now(turn):
                restriction = "Die Zeitangabe habe ich so nicht verstanden. Ich habe nichts geschaltet."
                if self.house.secrets.has("gemini.api_key"):
                    return await self._plan_with_gemini(session, area, text, lang, person_id, origin, restriction)
                return restriction, []
        if _CANCEL_PLANNED.fullmatch(split_wake(text)[1].strip(" .!?").casefold() if split_wake(text)[0] else text.strip(" .!?").casefold()):
            timers = self.house.timers
            count = sum(timers.cancel(bereich_id=area.id, timer_id=t["id"]) for t in timers.list(area.id) if t["kind"] == "action")
            count += sum(self.house.agenda.remove(r.id) for r in self.house.agenda.list(area.id) if r.trigger["kind"] == "date")
            if lang == "en":
                return ("The planned actions are cancelled." if count else "Nothing is planned here."), []
            return ("Das Vorgemerkte ist gestrichen." if count else "Hier ist nichts vorgemerkt."), []
        restriction = quick.restricted_switch_reply(text)
        postponed = bool(restriction) and quick.meant_for_later(text)
        if postponed and session.pending is None and session.affair is None and lang == "de" and self.house.secrets.has("gemini.api_key"):
            # A condition or moment the patterns do not know. Gemini may turn it into a standing order, never into a switch.
            return await self._plan_with_gemini(session, area, text, lang, person_id, origin, restriction)
        if restriction:
            self._routed(session, "lokal", "Verneinung oder Einschränkung erkannt, nichts geschaltet")
            session.reset()
            if self.house.settings.get("brain.quick"):
                actions = self._lights_with_exception(area, text)
                if actions:
                    turn = Turn(area=area, lang=lang, text=text, person_id=person_id, origin=origin, session=session)
                    reply = await self._block_request(block_voice.Request(actions, group=True), turn)
                    return reply, turn.done
            return restriction, []
        if followup and session.pending is None and session.affair is None and _fragment(text):
            return "", []
        previous_command, previous_block = session.last_command, session.last_block
        previous_room = session.last_room if session.room_speaker == person_id else None
        same_speaker = session.room_speaker == person_id
        previous_targets = session.last_targets if session.targets_speaker == person_id else []
        session.last_command, session.last_block, session.last_room, session.last_targets = "", None, None, []
        if session.affair is not None and session.pending is None:
            handled = await self._affair_turn(session, area, text, lang, person_id, origin, followup, hold)
            if handled is not None:
                return handled
        selected = None
        command = None
        if session.pending is not None:
            pending: Pending = session.pending  # type: ignore[assignment]
            session.pending = None
            answer = confirm.classify(heard)
            if answer == confirm.Answer.NO and lang == "de" and (order := self._other_wish(area, text, pending)):
                # "Nein, mach lieber das Licht an": the question is answered and there is a new order.
                return await self._route_text(session, area, order, lang, person_id, origin, followup, hold)
            if pending.kind == "offer" and answer == confirm.Answer.UNCLEAR:
                answer = _offer_answer(heard)
            if pending.kind == "skill_timer":
                answer = self.house.skills.yes_or_no(heard)
            if pending.kind in ("learn_scene", "learn_routine", "clear_rules", "clear_list", "skill_timer"):
                if answer == confirm.Answer.YES:
                    if pending.kind in ("clear_list", "skill_timer"):
                        turn = Turn(area=area, lang=lang, text=text, person_id=person_id, origin=origin, session=session)
                        owner = self.house.household if pending.kind == "clear_list" else self.house.skills
                        return owner.confirm(pending.state, turn), turn.done
                    teacher = {"learn_scene": self.scene_names, "learn_routine": self.routines}.get(pending.kind, self.house.orders)
                    return teacher.confirm(pending.state), []
                if answer == confirm.Answer.NO:
                    return "Abgebrochen.", []
                # A new command also ends a lesson about a scene name.
            elif pending.kind == "house":
                if answer == confirm.Answer.UNCLEAR and not pending.state.get("strict"):
                    answer = _offer_answer(heard)
                if answer == confirm.Answer.YES:
                    turn = Turn(area=area, lang=lang, text=text, person_id=person_id, origin=origin, session=session)
                    reply = await self.comfort.confirmed(pending.state, turn)
                    self._routed(session, "lokal", "Rückfrage zum Haus bestätigt")
                    return reply, turn.done
                if answer == confirm.Answer.NO:
                    return "Gut, ich lasse alles, wie es ist.", []
            elif pending.kind == "gap":
                filled = self.comfort.learn_floor(pending.state, text, area) if pending.state["wants"] == "floor" else dialog.fill(pending.state, text, self.room_names(), saying.room_phrase, area.rooms[0] if area.rooms else None)
                if filled is not None:
                    return await self._route_text(session, area, filled, lang, person_id, origin, followup, hold)
                if answer == confirm.Answer.NO or _hush(text):
                    return "Abgebrochen.", []
                if answer == confirm.Answer.YES:
                    session.pending = pending
                    return pending.question, []
            elif pending.kind == "choose":
                offered = [e for key in pending.state["ids"] if (e := self.house.catalog.get(key)) and e.allowed and not e.critical]
                picked = dialog.choose(text, offered, self.house, self.room_names()) if lang == "de" and offered else None
                if picked == [] or (picked is None and answer == confirm.Answer.NO):
                    return ("Abgebrochen." if lang == "de" else "Cancelled."), []
                label = re.sub(r"^(?:die|der|das|the) ", "", text.casefold().strip(" .!?"))
                matches = [entry for key in pending.state["ids"] if (entry := self.house.catalog.get(key))
                           and entry.allowed and not entry.critical
                           and label in {entry.name.casefold(), *(alias.casefold() for alias in entry.aliases)}]
                if not any((item := self.house.catalog.get(key)) and item.allowed and not item.critical
                           for key in pending.state["ids"]):
                    return "Die Auswahl ist nicht mehr verfügbar.", []
                if picked:
                    selected, command = picked if len(picked) > 1 else picked[0], replace(pending.state["command"])
                elif len(matches) == 1:
                    selected = matches[0]
                    command = pending.state["command"]
                elif answer == confirm.Answer.YES:
                    session.pending = pending
                    return pending.question, []
            elif pending.kind == "offer":
                if answer != confirm.Answer.UNCLEAR:
                    reply, done = await self._answer_offer(pending, area, lang, person_id, origin, answer)
                    _remember(session, text, reply)
                    return reply, done
            elif answer == confirm.Answer.YES:
                if person_id is None:
                    return persona.voiced("Verzeihung, die Stimme habe ich nicht erkannt. Ich habe nichts ausgeführt." if lang == "de"
                                          else "I'm sorry, I did not recognise the voice. Nothing was done."), []
                return await self._confirmed(pending, session, area, lang, person_id, origin)
            elif answer == confirm.Answer.NO:
                return ("Abgebrochen." if lang == "de" else "Cancelled."), []
            elif _hush(text):
                return ("Abgebrochen." if lang == "de" else "Cancelled."), []
            if pending.kind not in ("offer", "gap", "choose") and lang == "de" and (confirm.agrees(heard) or confirm.agrees(text)):
                # "Mach das" could be the rest of another order, "Ja klar, ich komme" was said to somebody else. The question stays open for a clear answer.
                session.pending = pending
                self._routed(session, "lokal", "Zustimmung nicht eindeutig, nichts ausgeführt")
                return "Dafür brauche ich ein klares Ja oder Nein.", []
            if selected is None and command is None:
                # Something else was said: the question is gone and the sentence takes the whole way, with every check on it.
                return await self._route_text(session, area, text, lang, person_id, origin, followup, hold)
        session.suggestion = None
        if (vague := _UNSPECIFIED_DEVICE.fullmatch(text.strip())) and not (previous_targets and self._followup(previous_targets, text)):
            question = "Was genau meinen Sie?" if lang == "de" else "What exactly do you mean?"
            self._routed(session, "lokal", "Fürwort ohne Bezug, nichts geschaltet")
            session.pending = Pending("gap", question, person_id=person_id, lang=lang,
                                      state={"wants": "device", "text": f"{vague['verb']} {{}} {vague['state']}".lower()})
            return question, []
        lesson = self.scene_names.lesson(text, area, person_id)
        if lesson:
            reply, session.pending = lesson
            return reply, []
        learned = self.scene_names.names.get((area.id, text.strip(" .!?").casefold()))
        command_text = text
        if learned is not None and selected is None:
            selected = self.scene_names.resolve(learned)
            if selected is None:
                return "Diese Szene ist nicht mehr verfügbar.", []
            command = quick.QuickCommand("scene", selected.room, "im", "mood", scene=learned["scene"])
            command_text = "Szene " + learned["scene"] + (" im " + selected.room if selected.room else "")
        resolved_text = quick.carry_noun(self.spell_rooms(text)) if lang == "de" else text
        if previous_room:
            resolved_text = re.sub(r"\b(?:dort|da drüben)\b", lambda _: "im " + previous_room, resolved_text, flags=re.I)
            if not learned:
                command_text = resolved_text
        addressed, rest = split_wake(text)
        repeat = re.fullmatch(r"(?:und )?(?:im|in der|in dem) ([\wäöüß -]{1,40}?) auch[.?!]?",
                              rest if addressed else text.strip(), re.I)
        request = None
        if repeat and previous_block and same_speaker:
            request = previous_block.in_room(self.house.catalog, repeat[1])
        elif repeat and previous_command and same_speaker:
            prior = quick.parse(previous_command)
            if prior and prior.kind in {"light", "shade", "dim", "temp", "status"} and not prior.scope:
                command = replace(prior, room=repeat[1], prep="im")
        if repeat and (not self.house.settings.get("brain.quick") or (request is None and command is None)):
            return "Was soll dort geschehen? Nennen Sie mir bitte Gerät und Aktion.", []
        continued = False
        if (command is None and selected is None and request is None and not repeat and previous_targets
                and self.house.settings.get("brain.quick")):
            found = self._followup(previous_targets, text)
            if found is not None:
                command, selected = found
                continued = True
        if command is None and not repeat and lang == "de" and re.fullmatch(r"(?:abbruch|abbrechen|(?:ach )?doch nicht)[.!]*", text.strip(), re.I):
            self._routed(session, "lokal", "Abbruch ohne offene Frage")  # A switch just made was taken back above.
            return "Gut. Es ist gerade nichts offen, das ich abbrechen könnte.", []
        norm = self.normalized(text)
        session.route["normalized"] = norm
        if command is None:
            # The normal form first: "Küchenlicht aus" is the kitchen light, not a device called "Küchenlicht".
            command = quick.parse(norm) if command_text == text and norm else None
            if command is None:
                command = quick.parse(command_text)
        if command is None or (command.room and not selected and not repeat and not self._known_room(command.room)):
            command_text = misheard.trusted(command_text, correct(command_text, self.house), self.house)
            if not repeat and selected is None:
                command = quick.parse(command_text)
        if command and command.kind == "mood" and self._defer_bedtime(session, area, command_text, person_id):
            return await self._speak_hint(session, area, text, lang, person_id, origin, followup, hold)
        turn = Turn(
            area=area, lang=lang, text=text, person_id=person_id, origin=origin, followup=followup, detailed=wants_detail(text), hold=hold,
            conversation=self._conversation(session),
            hold_scene=session.affair.scene if session.affair and not session.affair.executed else "",
            session=session,
        )
        if selected is None and not repeat and self.house.settings.get("brain.quick"):
            request = block_voice.resolve(self.house.catalog, area, resolved_text)
            resolved_text = self._shared_state(area, resolved_text)
            several = " und " in resolved_text.casefold()
            if request is None and (several or re.search(r"(?<!\d),|,(?!\d)", resolved_text)):
                try:
                    request = self._combined_lights(area, resolved_text) if several else None
                except ActionError as exc:
                    return str(exc), []
                if request is None:
                    combined = await self._combined(turn, resolved_text)
                    if combined is not None:
                        self._routed(session, "lokal", "mehrere Befehle in einem Satz")
                        session.pending = turn.pending
                        _remember(session, text, combined)
                        return combined, turn.done
        if request is not None:
            if repeat and len(request.actions) != 1:
                return "Was soll dort geschehen? Nennen Sie mir bitte Gerät und Aktion.", []
            reply = await self._block_request(request, turn)
            self._routed(session, "lokal", "Projektbaustein, Sprechweise oder Lichtgruppe")
            if turn.done and len(request.actions) == 1 and not request.group:
                entry, op, value, value2 = request.actions[0]
                session.last_room, session.room_speaker = entry.room, person_id
                if op != "bound":
                    session.last_block = block_voice.RoomAction(entry.name, entry.type, op, value, value2)
                session.last_order = dialog.LastOrder(None, person_id, area.id, targets=[entry.short_id], block=session.last_block)
            session.pending = turn.pending
            _remember(session, text, reply)
            return reply, turn.done
        if command is not None and command.room and selected is None:
            # "Arbeitszimmer" from aliases.yaml is the Loxone room "Büro".
            canonical = self.room_names().get(normalize.basic(command.room))
            if canonical and canonical != command.room:
                command = replace(command, room=canonical)
        # A "room" the house does not have ("am Fernseher", "im Keller") is left to the slot stage.
        unknown_room = bool(command and command.room and selected is None and not repeat and not self._known_room(command.room))
        asked = replace(command) if command else None  # Running it may turn "heller" into a level.
        instant = await self._quick(turn, command=command, selected=selected) if command and not unknown_room else None
        source = "Folgebefehl zum letzten Gerät" if continued else "lokales Muster"
        if instant is None and selected is None and not repeat and request is None and self.house.settings.get("brain.quick"):
            understood = slots.understand(norm, self.house, area, self.room_names())
            if understood is not None and understood.question and slots.no_name(understood, text) and self.house.secrets.has("gemini.api_key"):
                turn.miss, understood = understood.reason, None
            two = re.search(r"\d,\s+\D[^,]*\d", text) is not None  # "Licht im Bad 50, Flur 20": never only one half of it
            if (understood is None or two or understood.question and (not understood.choices or blocks.PLURAL.search(text))) and lang == "de":
                plain = await self._in_plain_words(session, area, text, lang, person_id, origin, followup, hold)
                if plain is not None:
                    return plain
                if two:
                    understood = None
            if understood is not None and understood.question:
                if understood.choices and understood.command is not None:
                    session.pending = Pending("choose", understood.question, person_id=person_id, lang=lang,
                                              state={"ids": [e.short_id for e in understood.choices], "command": understood.command})
                elif understood.gap and lang == "de":
                    session.pending = Pending("gap", understood.question, person_id=person_id, lang=lang, state=understood.gap)
                self._routed(session, "lokal", f"Rückfrage, {understood.reason}", understood.command)
                _remember(session, text, understood.question)
                return understood.question, []
            if understood is not None and understood.command is not None:
                turn.miss = ""
                asked = replace(understood.command)
                instant = await self._quick(turn, command=understood.command, selected=understood.entries)
                if instant is not None:
                    command, source = understood.command, f"Slot-Erkennung: {understood.reason}"
                    command_text = norm
        if instant is not None:
            self._routed(session, "lokal", source, command)
            if turn.pending is None and command and (turn.done or command.kind in {"temp", "status"}):
                session.room_speaker = person_id
                session.last_room = command.room or (area.rooms[0] if len(area.rooms) == 1 else None)
                session.last_command = previous_command if repeat else "" if continued else command_text
                self._note_order(session, turn, asked)
            if turn.pending is not None:
                session.pending = turn.pending
            _remember(session, text, instant)
            if turn.done and self._may_suggest(area):
                session.suggestion = asyncio.ensure_future(self.house.brain.suggest(turn))
            return instant, turn.done
        if session.in_plain_words:
            return None  # Gemini gets the sentence the way it was said, not the way it was put.
        self._routed(session, "gemini", turn.miss or ("kein lokales Muster passt" if command is None
                                                      else "lokal erkannt, aber nicht ausführbar"), command)
        turn.later = turn.later or self.house.orders.not_now(turn)
        try:
            reply, history = await self.house.brain.answer(turn, session.history)
            session.history = history
            if turn.search_sources is not None:
                session.last_sources = turn.search_sources
        except BrainUnavailable as exc:
            self.house.events.log("ai", "Gemini nicht erreichbar", str(exc)[:200])
            output = current_output.get()
            if output:
                output.check()
            if output and output.sentences:
                reply = output.interrupted_reply(lang)
                _remember(session, text, reply)
            elif turn.done:
                reply = turn.completed_reply()
            else:
                reply = await self._fallback(turn, exc)
        if turn.pending is not None:
            session.pending = turn.pending
        elif turn.offer is not None:
            session.pending = turn.offer
        return reply, turn.done

    # ---------------------------------------------------------- continuing the last order
    def _note_order(self, session: AreaSession, turn: Turn, command: quick.QuickCommand) -> None:
        """Remember an order or a question with its parts, so the next sentence may correct it or repeat it elsewhere."""
        catalog = self.house.catalog
        targets = [entry.short_id for entry, _, _ in turn.actions]
        if not turn.done:
            # "Ist das Licht in der Küche an?" - "Mach es aus": the devices the question was about.
            asked: list = []
            if command.kind == "status" and command.device in {"light", "shade"}:
                probe = quick.QuickCommand("on" if command.device == "light" else "up", command.room, command.prep, command.device, scope=command.scope)
                asked = quick.targets(self.house, turn.area, probe)[0]
                if command.device == "light" and command.scope == "house":
                    asked = [e for e in asked if quick.lit(self.house, e)]
            targets = [e.short_id for e in asked if not e.critical]
            session.last_targets, session.targets_speaker = list(targets), turn.person_id
        session.last_order = dialog.LastOrder(command, turn.person_id, turn.area.id, switched=bool(turn.done),
                                              targets=[t for t in dict.fromkeys(targets) if catalog.get(t)])

    async def _continue(self, session, area, text, lang, person_id, origin, followup, hold, last) -> tuple[str, list[str]] | None:
        """ "Nein, in der Küche", "doch nicht", "und im Flur auch": None when the sentence stands on its own."""
        if last is None or not last.valid(person_id, area.id):
            return None
        turn = Turn(area=area, lang=lang, text=text, person_id=person_id, origin=origin, session=session)
        catalog = self.house.catalog
        entries = [e for key in last.targets if (e := catalog.get(key)) is not None and e.allowed and not e.critical]
        if dialog.stops(text, last) and entries:
            return await self._continued(session, turn, [(quick.QuickCommand("stop", None, None, "shade"), entries)])
        step = dialog.step(text)
        there = last.command.room if last.command is not None and last.command.room else entries[0].room if entries and len({e.room for e in entries}) == 1 else None
        if there and (order := self._over_there(area, text, there, step, entries)) is not None:
            session.last_order = last
            return await self._route_text(session, area, order, lang, person_id, origin, followup, hold)
        if step is None:
            return None
        if step.kind in {"back", "no"}:
            if not last.switched:
                return None
            if step.kind == "no":
                session.last_order = last
                self._routed(session, "lokal", "Widerspruch ohne Angabe")
                return "Was war falsch? Nennen Sie mir den Raum oder das Gerät, oder sagen Sie „rückgängig“.", []
            reply = await self.house.household.undo(turn)
            self._routed(session, "lokal", "letzte Schaltung zurückgenommen")
            _remember(session, text, reply)
            return reply, turn.done
        instead = step.kind == "instead"
        rest = step.rest
        command = last.command
        rooms = dialog.places(rest, self.room_names(), area.rooms[0] if area.rooms else None)
        if rooms and not (command is not None and command.kind == "shade" and re.match(r"\W*(?:stopp?|halt)\b", text, re.I)):
            if command is None:
                if last.block is None or len(rooms) != 1 or rooms[0] in (dialog.HOUSE, dialog.OUTSIDE):
                    return None
                request = last.block.in_room(catalog, rooms[0])
                if request is None or len(request.actions) != 1 or request.actions[0][0].critical:
                    return None
                back = await self._take_back(session, turn) if instead and last.switched else ([], "")
                reply = await self._block_request(request, turn)
                session.last_order = dialog.LastOrder(None, person_id, area.id, targets=[request.actions[0][0].short_id], block=last.block)
                return (reply + back[1]).strip(), back[0] + turn.done
            return await self._elsewhere(session, turn, last, rooms, instead)
        if instead and last.switched and entries:
            if (change := self._changed(entries, rest)) is not None:
                return await self._continued(session, turn, [change])
            if command is not None and len(entries) > 1 and step.sure:
                picked = dialog.choose(re.sub(r"^nur ", "", rest), entries, self.house, self.room_names())
                if picked and len(picked) < len(entries):
                    return await self._continued(session, turn, [(replace(command, scope=None), picked)], take_back=True)
        words = rest.split()
        if instead and step.sure and (parsed := quick.parse(self.normalized(rest))) is not None and any(w in slots.VERBS for w in words):
            # A whole new order. The old one goes back only when this one says the same for another place.
            back = [], ""
            if (last.switched and command is not None and (parsed.kind, parsed.action) == (command.kind, command.action)
                    and self._known_room(parsed.room or "") and parsed.room != command.room):
                back = await self._take_back(session, turn)
            reply, done = await self._route_text(session, area, rest, lang, person_id, origin, followup, hold)
            return (reply + back[1]).strip(), back[0] + done
        if step.kind == "again" and quick.parse(self.normalized(rest)) is not None and (set(words) & slots.VERBS or quick._PART_NOUN.search(rest)):
            return await self._route_text(session, area, rest, lang, person_id, origin, followup, hold)  # "Und alle Rollos runter"
        if command is None or not last.switched or not step.sure or len(words) > 5 or set(words) & (slots.VERBS | slots.OPEN):
            return None
        return await self._other_device(session, turn, command, rest, instead)

    def _over_there(self, area: Area, text: str, there: str, step, entries: list) -> str | None:
        """ "Mach es da etwas dunkler" and "Und kühler" after "Licht im Schlafzimmer an": the same room, named again."""
        place = saying.room_phrase(there)
        if step is not None and step.kind == "again" and (match := re.fullmatch(r"(?:(?:noch|etwas|ein bisschen|ein wenig|viel|deutlich) )*(wärmer|kälter|kühler|heller|dunkler)", step.rest)):
            group = "climate" if match[1] in {"wärmer", "kälter", "kühler"} else "light"
            return f"mach es {place} {step.rest}" if any(e.group != group for e in entries) else None
        if any(re.search(rf"\b{re.escape(spoken)}\b", text, re.I) for spoken in self.room_names()):
            return None
        order = spoken.in_room(text, place)
        if order is None and re.match(r"\W*und (?:die |das |den )?(?:licht|lampen|heizung|rollos?|roll\w*|jalousien?|raffstores?)\b", text, re.I) and not re.search(r"\b(?:hier|haus|überall|alle)\b", text, re.I):
            groups = {e.group for e in self.house.catalog.entries(only_allowed=True) if e.room == there}
            noun = re.search(r"\b(?:licht|lampen|heizung|\w*rollos?|roll\w*|\w*jalousien?|\w*raffstores?)\b", text, re.I)
            wanted = "light" if noun[0].lower() in {"licht", "lampen"} else "climate" if noun[0].lower() == "heizung" else "shading"
            order = re.sub(r"^\W*und ", "", text.strip(" .!"), flags=re.I)
            if wanted == "climate":
                order = re.sub(r"(auf (?:\d+(?:[.,]\d+)?|[a-zäöüß]{4,}))$", r"\1 grad", order, flags=re.I)
            # "Licht im Bad an." - "Und die Heizung auf 24": as in one breath, where the room carries over too.
            # Without blinds in the bath the ones here are meant.
            named = re.sub(rf"\b{noun[0]}\b", f"{noun[0]} {place}", order, count=1) if wanted in groups else order
            return named if quick.parse(self.normalized(named)) is not None else None
        if order is None:
            return None
        bare = re.sub(r"^\W*und ", "", order, flags=re.I).strip(" .!")
        # The patterns know the room behind "dunkler" but not in front of "etwas".
        for said in (bare, f"{re.sub(rf' ?{re.escape(place)}', '', bare, count=1, flags=re.I).strip()} {place}"):
            command = quick.parse(self.normalized(said))
            if command is not None and command.kind not in {"gate", "alarm"} and command.room:
                return said
        return None

    async def _elsewhere(self, session, turn: Turn, last, rooms: list[str], instead: bool) -> tuple[str, list[str]] | None:
        """The last order or question again for other rooms. Nothing is taken back before the new place is clear."""
        command = last.command
        reading = command.kind in {"temp", "status"}
        if not reading and command.kind not in quick.SCHEDULABLE:
            return None
        planned = []
        for room in rooms:
            if room == dialog.OUTSIDE:
                if command.kind != "temp":
                    return None
                there = replace(command, room=None, prep=None, device="outside")
            elif room == dialog.HOUSE:
                if command.kind not in {"light", "shade", "status"}:
                    return None
                there = replace(command, room=None, prep=None, scope="house")
            else:
                there = replace(command, room=room, prep="im", scope=None if command.scope == "house" else command.scope,
                                device=None if command.kind == "temp" else command.device)
            if reading:
                planned.append((there, None))
                continue
            probe = replace(there, action="temperature", value=20.0) if there.action == "warmer" else replace(there)
            entries, _ = quick.targets(self.house, turn.area, probe)
            if not entries or any(e.critical for e in entries):
                session.last_order = last
                where = saying.room_phrase(room) if room not in (dialog.HOUSE, dialog.OUTSIDE) else ""
                self._routed(session, "lokal", "Fortsetzung: kein passendes Gerät am genannten Ort", there)
                return f"{where[:1].upper()}{where[1:]} finde ich dafür kein freigegebenes Gerät. Ich habe nichts geändert.".strip(), []
            planned.append((there, entries))
        return await self._continued(session, turn, planned, take_back=instead and last.switched)

    def _changed(self, entries: list, rest: str):
        """ "Aus", "runter", "60 Prozent", "21 Grad": another action or value for the same devices."""
        keys = [e.short_id for e in entries]
        for said in (rest, f"es {rest}"):
            if (found := self._followup(keys, said)) is not None:
                return found
        match = re.fullmatch(r"(?:auf )?(?P<value>\d{1,3}(?:\.\d)?|[a-zäöüß]+)(?: ?(?P<unit>grad|prozent|%))?", rest)
        number = when.word_number(match["value"]) if match else None
        if number is None:
            return None
        rooms = [e for e in entries if e.type == "IRoomControllerV2"]
        if rooms and match["unit"] in (None, "grad") and 5 <= number <= 30:
            return quick.QuickCommand("temperature", None, None, "climate", value=float(number)), rooms
        if rooms or match["unit"] == "grad" or number != int(number):
            return None
        return self._followup(keys, f"auf {int(number)} prozent")

    async def _other_device(self, session, turn: Turn, command: quick.QuickCommand, rest: str, instead: bool):
        """ "Nein, die Stehlampe", "die Pendelleuchte auch": the same for a device called by its name."""
        if command.kind not in {"light", "named", "kind", "dim", "shade", "color", "white"} or command.action in {"rel", "set"}:
            return None
        norm = self.normalized(rest)
        rooms, _, room_words = slots._rooms(norm, self.room_names(), turn.area)
        content = [w for w in slots._content(norm.split(), rooms) if w not in room_words and w != "nur"]
        found, ambiguous = slots._devices(self.house, turn.area, content, rooms, None)
        action = "dim" if command.kind == "dim" else command.action
        fits = [e for e in found or ambiguous if not e.critical and action in ACTIONS.get(e.type, ())]
        if not fits:
            return None
        kind = "shade" if command.kind == "shade" else command.kind if command.kind in {"dim", "color", "white"} else "named"
        there = replace(command, room=None, prep=None, scope=None, kind=kind, device=fits[0].name, light_kind=None)
        if len(fits) > 1:
            question = f"Welches Gerät ist gemeint: {', '.join(e.name for e in fits[:4])}?"
            back = await self._take_back(session, turn) if instead else ([], "")
            session.pending = Pending("choose", question, person_id=turn.person_id, lang=turn.lang,
                                      state={"ids": [e.short_id for e in fits], "command": there})
            return question, back[0]
        return await self._continued(session, turn, [(there, fits)], take_back=instead)

    async def _take_back(self, session, turn: Turn) -> tuple[list[str], str]:
        """(what was sent, what to say) for the order that was a misunderstanding."""
        if session.undo is None or not session.undo.valid or not session.undo.devices:
            return [], " Den vorherigen Zustand kenne ich nicht, das andere bleibt, wie es ist."
        back = Turn(area=turn.area, lang=turn.lang, text=turn.text, person_id=turn.person_id, origin=turn.origin, session=session)
        said = await self.house.household.undo(back)
        session.undo = None
        plain = "Ich stelle den vorherigen Zustand wieder her."
        return back.done, " Das andere nehme ich zurück." if said.startswith(plain) else f" {said}"

    async def _continued(self, session, turn: Turn, planned: list, take_back: bool = False) -> tuple[str, list[str]]:
        back = await self._take_back(session, turn) if take_back else ([], "")
        first = replace(planned[0][0])
        if len(planned) == 1 or planned[0][1] is None:
            replies = [await self._quick(turn, command=command, selected=entries) for command, entries in planned]
            reply = " ".join(r for r in replies if r)
            if not reply and not turn.done:
                reply = "Das lässt sich dort gerade nicht ausführen."
        else:
            reply = await self._run_plan(turn, planned)
        self._routed(session, "lokal", "Korrektur der letzten Schaltung" if take_back else "Fortsetzung der letzten Schaltung", first)
        self._note_order(session, turn, first)
        session.room_speaker, session.last_room = turn.person_id, first.room
        reply = (reply + back[1]).strip()
        _remember(session, turn.text, reply)
        return reply, back[0] + turn.done

    # -------------------------------------------------------------- affairs
    async def _plan_with_gemini(self, session, area, text, lang, person_id, origin, restriction) -> tuple[str, list[str]]:
        turn = Turn(area=area, lang=lang, text=text, person_id=person_id, origin=origin, session=session, later=True,
                    conversation=self._conversation(session))
        self._routed(session, "gemini", "Zeit oder Bedingung, die kein lokales Muster kennt")
        try:
            reply, session.history = await self.house.brain.answer(turn, session.history)
        except BrainUnavailable as exc:
            self.house.events.log("ai", "Gemini nicht erreichbar", str(exc)[:200])
            return restriction, []
        session.pending = turn.pending
        return reply or restriction, turn.done

    def _conversation(self, session: AreaSession) -> str:
        lines = []
        if session.last_spoken:
            how = session.last_playback or "unbekannt"
            lines.append(f"Letzte Jarvis-Äußerung ({how}): „{session.last_spoken}“")
        sources = getattr(session, "last_sources", None) or []
        if sources:
            lines.append("Quellen der letzten Recherche: " + "; ".join(sources))
        item = session.affair
        if item is not None and not item.executed:
            lines.append(item.note())
        if not lines:
            return ""
        return "[Gespräch]\n" + "\n".join(lines) + "\n[/Gespräch]\nDie Nutzeräußerung im Original steht danach."

    def note_playback(self, session: AreaSession, reply: str, heard: bool) -> None:
        if reply:
            session.last_spoken = reply
            session.last_playback = "gehört" if heard else "nicht abgespielt"
        item = session.affair
        if item is not None and item.line and item.line == reply:
            if heard:
                item.hint_spoken = True
                item.asks_to_close = "schliess" in reply.casefold()
            else:
                session.affair = None

    def _defer_bedtime(self, session: AreaSession, area: Area, text: str, person_id: str | None) -> bool:
        if session.affair is not None:
            return False
        command = quick.parse(text)
        if command is None or command.kind != "mood" or not affair.bedtime(command.scene or ""):
            return False
        hints = affair.open_hints(self.house)
        if not hints:
            return False
        entries, _room = quick.targets(self.house, area, command)
        if len(entries) != 1 or not command.scene:
            return False
        session.affair = affair.new_affair(command.scene, entries[0].uuid, hints[0], person_id)
        return True

    async def _affair_turn(
        self, session: AreaSession, area: Area, text: str, lang: str, person_id: str | None, origin: str, followup: bool, hold: Any
    ) -> tuple[str, list[str]] | None:
        item = session.affair
        if item is None:
            return None
        if item.executing:
            return "", []
        if item.executed:
            if affair.reaction(text) in ("ack", "resume"):
                return "", []
            return None
        if item.person_id != person_id:
            if affair.reaction(text) in ("ack", "resume"):
                return "", []
            return None
        if not item.hint_spoken:
            if affair.reaction(text) in ("ack", "resume"):
                return "", []
            return None
        kind = affair.reaction(text)
        turn = Turn(
            area=area, lang=lang, text=text, person_id=person_id, origin=origin, followup=followup, hold=hold,
            conversation=self._conversation(session), hold_scene=item.scene,
        )
        if kind == "unclear" and self.house.secrets.has("gemini.api_key"):
            try:
                kind = await self.house.brain.scene_reaction(turn, item.hint)
            except BrainUnavailable:
                return None
            if session.affair is not item or item.executed or item.executing:
                return "", []
        if kind == "unclear":
            return None
        if item.asks_to_close and kind in ("ack", "resume"):
            reply = await self._wording(
                session, turn, "Das ist keine Zustimmung, die Tür zu schließen. Die Szene startet dadurch nicht. Eine kurze Nachfrage, keine Hausaktion."
            )
            return reply, []
        if kind == "resume" or (kind == "ack" and not item.paused):
            return await self._finish_affair(session, turn, text)
        if kind == "cancel":
            scene = item.scene
            session.affair = None
            reply = await self._wording(session, turn, f"Der Auftrag „{scene}“ ist verworfen. Ein kurzer Satz, keine Hausaktion.")
            return reply, []
        if kind == "pause":
            item.paused = True
            reply = await self._wording(session, turn, "Der Auftrag ist pausiert. Ein kurzer Satz, keine Hausaktion.")
            return reply, []
        try:
            reply, history = await self.house.brain.answer(turn, session.history)
            session.history = history
            if turn.search_sources is not None:
                session.last_sources = turn.search_sources
            if turn.pending is not None:
                session.pending = turn.pending  # A gate asked about in passing: the next "Ja" belongs to it.
        except BrainUnavailable as exc:
            self.house.events.log("ai", "Gemini nicht erreichbar", str(exc)[:200])
            output = current_output.get()
            if output:
                output.check()
            if output and output.sentences:
                reply = output.interrupted_reply(lang)
                _remember(session, text, reply)
            else:
                reply = turn.completed_reply() if turn.done else await self._fallback(turn)
        return reply, turn.done

    async def _finish_affair(self, session: AreaSession, turn: Turn, text: str) -> tuple[str, list[str]]:
        item = session.affair
        if item is None or item.executed or item.executing:
            return "", list(turn.done)
        entry = next((e for e in self.house.catalog.entries(only_allowed=True) if e.uuid == item.entry_uuid), None)
        if entry is None:
            session.affair = None
            reply = await self._wording(session, turn, "Die Szene ist nicht mehr freigegeben. Nenne das, verabschiede dich nicht so, als sei alles erledigt.")
            return reply, []
        turn.release_scene = True
        item.executing = True
        try:
            result = await self.house.brain.runner.execute(entry, "scene", item.scene, None, turn)
        except Exception as exc:  # noqa: BLE001
            result = {"error": str(exc)}
        item.executed = bool(result.get("ok"))
        item.executing = False
        if not item.executed:
            session.affair = None
        if item.executed:
            instruction = (
                f"Die Szene „{item.scene}“ wurde gerade genau einmal ausgeführt. "
                f"Formuliere nur den Abschluss, passend zu dieser Äußerung: „{text}“. "
                "Keine technische Erfolgsmeldung."
            )
        else:
            instruction = (
                f"Die Szene wurde nicht ausgeführt. Grund: {result.get('error') or 'unbekannt'}. "
                "Nenne den Grund. Verabschiede dich nicht so, als sei alles erledigt."
            )
        try:
            reply = await self._wording(session, turn, instruction)
        except BrainUnavailable as exc:
            self.house.events.log("ai", "Gemini nicht erreichbar", str(exc)[:200])
            reply = "" if item.executed else await self._fallback(turn)
        if item.executed and not reply:
            reply = f"Die Szene {item.scene} ist eingestellt." if turn.lang == "de" else f"The {item.scene} scene is set."
            _remember(session, text, reply)
        return reply, turn.done

    async def _speak_hint(
        self, session: AreaSession, area: Area, text: str, lang: str, person_id: str | None, origin: str, followup: bool, hold: Any
    ) -> tuple[str, list[str]]:
        item = session.affair
        turn = Turn(
            area=area, lang=lang, text=text, person_id=person_id, origin=origin, followup=followup, hold=hold,
            conversation=self._conversation(session), hold_scene=item.scene if item else "",
        )
        if item is None:
            return "", []
        instruction = (
            f"Jemand möchte die Szene „{item.scene}“. {item.hint}. "
            "Das ist nur ein Hinweis, keine Sperre. Sprich den Hinweis und warte auf die Reaktion. "
            "Führe die Szene nicht aus."
        )
        try:
            reply = await self._wording(session, turn, instruction)
        except BrainUnavailable as exc:
            self.house.events.log("ai", "Gemini nicht erreichbar", str(exc)[:200])
            reply = item.hint.rstrip(".") + "."
            _remember(session, text, reply)
        item.line = reply
        item.asks_to_close = "schliess" in (reply or "").casefold()
        return reply, []

    async def _wording(self, session: AreaSession, turn: Turn, instruction: str) -> str:
        reply = await self.house.brain.speak(turn, session.history, instruction)
        if reply:
            _remember(session, turn.text, reply)
            if session.affair is not None and not session.affair.line:
                session.affair.line = reply
        return reply

    # --------------------------------------------------------- suggestions
    async def _answer_offer(
        self, offer: Pending, area: Area, lang: str, person_id: str | None, origin: str, answer: confirm.Answer
    ) -> tuple[str, list[str]]:
        """A plain yes or no to Jarvis' own suggestion, decided locally without Gemini."""
        turn = Turn(area=area, lang=lang, text="ja", person_id=person_id, origin=origin)
        anrede = self._anrede(turn)
        if answer == confirm.Answer.NO:
            for entry, action, _, _ in offer.actions:
                self._declines.setdefault(area.id, []).append((time.time(), entry.uuid, action, f"{entry.name}: {action}"))
            return self.house.phrases.pick("offer_declined", lang, anrede=anrede), []
        results = await self.house.brain.runner.execute_all(offer.actions, turn)
        outcomes = [bool(result.get("ok")) for result in results]
        if not all(outcomes):
            return _group_result([e for e, *_ in offer.actions], outcomes, lang), turn.done
        return self.confirmation(turn), turn.done

    def _may_suggest(self, area: Area) -> bool:
        """Background suggestions for instant commands: only with Gemini, other devices around and a pause since the last."""
        house = self.house
        level = house.settings.get("brain.suggestions")
        if level != "active" or not house.secrets.has("gemini.api_key") or not house.notices_allowed(area):
            return False
        if time.monotonic() - self._suggested_at.get(area.id, -1e9) < SUGGEST_COOLDOWN.get(level, 600.0):
            return False
        self._suggested_at[area.id] = time.monotonic()
        return True

    async def take_suggestion(self, session: AreaSession, wait: float = SUGGEST_WAIT) -> Pending | None:
        """The background suggestion, if it is ready by now (or within a short wait). Becomes the open question."""
        task = session.suggestion
        session.suggestion = None
        if task is None:
            return None
        try:
            offer = await asyncio.wait_for(asyncio.shield(task), timeout=wait)
        except (asyncio.TimeoutError, Exception):  # noqa: BLE001
            task.cancel()
            return None
        if offer is not None and session.pending is None:
            session.pending = offer
            _remember_model(session, offer.question)
            return offer
        return None

    def _recent_declines(self, area_id: str) -> list[tuple[float, str, str, str]]:
        hours = float(self.house.settings.get("brain.decline_hours"))
        cutoff = time.time() - hours * 3600
        items = [d for d in self._declines.get(area_id, []) if d[0] >= cutoff]
        self._declines[area_id] = items
        return items

    def declined(self, area_id: str, uuid: str, action: str) -> bool:
        return any(d[1] == uuid and d[2] == action for d in self._recent_declines(area_id))

    def declined_labels(self, area_id: str) -> list[str]:
        return [d[3] for d in self._recent_declines(area_id)]

    async def _confirmed(
        self, pending: Pending, session: AreaSession, area: Area, lang: str, person_id: str | None, origin: str = ""
    ) -> tuple[str, list[str]]:
        turn = Turn(area=area, lang=lang, text="ja", person_id=person_id, origin=origin)
        if pending.kind == "control":
            results = []
            for i, (entry, action, value, value2) in enumerate(pending.actions):
                try:
                    current = self.house.catalog.get(entry.short_id)
                    if pending.commands is not None and (current is None or self.house.catalog.commands(
                            current, action, value, value2, self.house.miniserver.state) != pending.commands[i]):
                        results.append({"error": "Sprachauftrag hat sich geändert."})
                        continue
                    results.append(await self.house.brain.runner.execute(entry, action, value, value2, turn))
                except Exception as exc:  # noqa: BLE001
                    results.append({"error": str(exc)})
            ok = all(r.get("ok") for r in results)
            if not ok:
                return _group_result([e for e, *_ in pending.actions], [bool(r.get("ok")) for r in results], lang), turn.done
            return self.confirmation(turn), turn.done
        try:
            reply = await self.house.config_agent.resume(pending, turn)
        except BrainUnavailable:
            reply = fallback.offline_notice(lang)
        if turn.pending is not None:
            session.pending = turn.pending
        return reply, turn.done

    def _warmer(self, rooms, delta) -> float | None:
        """The new target for "ein Grad wärmer", from what the one room controller is set to now."""
        rooms = [e for e in rooms or [] if e.type == "IRoomControllerV2"]
        current = self.house.miniserver.state(rooms[0].uuid, "tempTarget") if len(rooms) == 1 else None
        if not isinstance(current, (int, float)):
            return None
        return max(5.0, min(30.0, round((float(current) + float(delta or 0)) * 2) / 2))

    def _sun_reply(self, command: quick.QuickCommand, lang: str, anrede: str | None) -> str | None:
        settings = self.house.settings
        lat, lon = settings.get("house.lat"), settings.get("house.lon")
        if lat is None or lon is None:
            return None
        now = datetime.now(settings.tz)
        rise, sets = sun_times(lat, lon, now.date(), settings.tz)
        moment = rise if command.scene == "up" else sets
        if moment is None:
            return None
        clock = when.human_clock(moment, lang)
        tail = f", {anrede}" if anrede else ""
        if lang == "en":
            verb = ("rose" if command.scene == "up" else "set") if moment <= now else ("rises" if command.scene == "up" else "sets")
            return f"The sun {verb} at {clock} today{tail}."
        if moment <= now:
            return f"Die Sonne ist heute um {clock} {'aufgegangen' if command.scene == 'up' else 'untergegangen'}{tail}."
        return f"Die Sonne geht heute um {clock} {'auf' if command.scene == 'up' else 'unter'}{tail}."

    def _followup(self, previous: list[str], text: str):
        """ "Wieder aus", "noch etwas heller": the change applies to the devices the last sentence switched."""
        catalog = self.house.catalog
        entries = [e for key in previous if (e := catalog.get(key)) is not None and e.allowed and not e.critical]
        command = quick.followup(text, {e.group for e in entries})
        if command is None:
            return None
        if command.kind == "climate":
            rooms = [e for e in entries if e.type == "IRoomControllerV2"]
            target = self._warmer(rooms, command.value)
            if target is None:
                return None
            return quick.QuickCommand("temperature", None, None, "climate", value=target), rooms
        group = "shading" if command.kind == "shade" else "light"
        action = "dim" if command.action == "rel" else command.action
        chosen = [e for e in entries if e.group == group and action in ACTIONS.get(e.type, ())]
        if not chosen and action in {"on", "off"}:
            return None
        if not chosen:
            return None
        if command.action == "rel" and any(quick.brightness(self.house, e) is None for e in chosen):
            return None
        return command, chosen

    def _schedule(self, area: Area, text: str, lang: str, person_id: str | None, origin: str, session: AreaSession | None = None):
        """ "Mach das Licht in fünf Minuten aus": the plain command is kept and runs when the time has come."""
        found = quick.split_delay(text)
        if found is None:
            return None
        rest, seconds, clock = found
        command = quick.parse(rest)
        if command is None or command.kind not in quick.SCHEDULABLE or command.action in {"rel", "warmer"}:
            return None
        if command.room and not self.house.catalog.has_room(command.room) and self.house.areas.find(command.room, exact=True) is None:
            return None
        entries, _ = quick.targets(self.house, area, command)
        if not entries:
            # Never pass this on: without the time it would be switched at once.
            return ("I cannot find an enabled device for that. Nothing is planned." if lang == "en"
                    else "Dafür finde ich kein freigegebenes Gerät. Ich habe nichts vorgemerkt."), []
        if any(freezing(e, command.action, command.value) for e in entries):
            return f"Bei {command.value:g} Grad drohen Frostschäden. Das merke ich nicht vor, bitte sagen Sie es mir dann direkt.".replace(".5", ",5"), []
        now = datetime.now(self.house.settings.tz)
        if clock:
            moment = when.parse_clock(clock, now)
            if moment is None:
                return None
            due = moment.timestamp()
            wert = f"at {when.human_clock(moment, lang)}" if lang == "en" else f"um {when.human_clock(moment, lang)}"
        else:
            due = time.time() + int(seconds or 0)
            wert = when.in_duration(int(seconds or 0), lang)
        capitals = {w.lower(): w for w in re.findall(r"[\wäöüßÄÖÜ-]+", text)}
        spoken = " ".join(capitals.get(w, w) for w in rest.split())  # The time stood in the middle: word by word.
        label = spoken[:1].upper() + spoken[1:]
        try:
            timer = self.house.timers.add(kind="action", due_at=due, label=label, text=rest, bereich_id=area.id, lang=lang, origin=origin)
        except ValueError:
            return None
        turn = Turn(area=area, lang=lang, text=text, person_id=person_id, session=session)
        if (last := undo.record(turn)) is not None:
            last.timers.append(timer["id"])
        self.house.events.log("timer", f"Vorgemerkt {wert}: {label}", area.name)
        anrede = self._anrede(turn)
        planned = [f"Vorgemerkt {wert}: {label}"]
        if lang == "de" and len(entries) == 1:
            # "Sehr wohl, Sir. In fünf Minuten schalte ich das Deckenlicht aus." Says what, not only when.
            value = command.scene if command.kind == "mood" else command.value
            place = saying.room_phrase(entries[0].room) if command.room else ""
            part = saying.clause(entries[0], command.action, value, place)
            if part and part.startswith("Ich "):
                verb, _, rest = part[4:].partition(" ")
                lead = fill(random.choice(saying.leads("de")), anrede=anrede)
                return f"{lead} {wert[:1].upper()}{wert[1:]} {verb} ich {rest}.", planned
        return self.house.phrases.pick("action_set", lang, anrede=anrede, wert=wert), planned

    async def run_scheduled(self, timer: dict) -> None:
        """A planned command is due. It runs quietly; only a failure is spoken."""
        house = self.house
        area = house.areas.get(timer.get("bereich_id"))
        lang = timer.get("lang") or "de"
        text = timer.get("text") or ""
        if area is None:
            house.events.log("timer", f"Vorgemerkter Auftrag entfällt: {text}", "Bereich gibt es nicht mehr")
            return
        if text.startswith(FADE):
            await self.comfort.fade_step(timer)
            return
        turn = Turn(area=area, lang=lang, text=text, origin="scheduled")
        command = quick.parse(text)
        try:
            planned = self._plan(area, [text])
            if planned:
                await self._run_plan(turn, planned)
            elif command is not None and command.kind in quick.SCHEDULABLE:
                await self._quick(turn, command=command)
        except Exception:  # noqa: BLE001
            log.exception("scheduled command failed")
        missing = list(dict.fromkeys(turn.failed_devices))
        if turn.done and turn.pending is None and not missing:
            house.events.log("timer", f"Vorgemerkt ausgeführt: {text}", ", ".join(turn.done))
            return
        house.events.log("timer", f"Vorgemerkter Auftrag {'nur teilweise ausgeführt' if turn.done else 'fehlgeschlagen'}: {text}",
                         ", ".join(missing) or area.name)
        if area.zone_uuid:
            line = house.phrases.pick("action_failed", lang, anrede=self._anrede(turn), wert=timer.get("label") or text)
            self._note_said(area.id, line)
            await house.speech.say(line, lang, [area])

    def _plan(self, area: Area, parts: list[str]):
        """Every part as a plain command with its devices, or None when one of them is not clear, safe or enabled."""
        catalog = self.house.catalog
        planned = []
        last_room = None
        for part in parts:
            if len(parts) > 1 and dialog.TOLD.search(part):
                return None  # "Das Licht im Bad ist an, mach das im Flur aus": the first half tells, it does not order.
            norm = self.normalized(part)
            named = [room for spoken, room in self.room_names().items() if re.search(rf"\b{re.escape(spoken)}\b", norm)]
            if named:
                last_room = named[0]
            inherited = False
            if not named and last_room:
                # "Licht in der Küche aus und die Jalousie hoch": the second part is in the kitchen too.
                norm, inherited = f"{saying.room_phrase(last_room).lower()} {norm}", True
            if block_voice.resolve(catalog, area, part) is not None:
                return None
            found = self._resolve_part(area, None if inherited else part, norm)
            if found is None and inherited:
                # "Licht im Flur an und die Rollos hoch": the hall has no blinds, so the ones here are meant.
                found = self._resolve_part(area, part, self.normalized(part))
            if found is None:
                return None
            planned.append(found)
        return planned or None

    async def rehearse(self, area: Area, text: str) -> list[dict] | None:
        """What this plain command would send, without sending it. None when a part is unclear, unsafe or not enabled."""
        text = self.spell_rooms(text)
        parts = quick.expand_rooms(text) or self._per_room(text) or [p.strip() for p in SPLIT.split(text) if p and p.strip()]
        turn = Turn(area=area, lang="de", text=text, origin="scheduled", rehearsal=[])
        # An exception first of all: the block words would read past it and switch too much.
        if quick._SPARING.search(text.casefold()):
            return turn.rehearsal if self.house.settings.get("brain.quick") and await self.comfort.rehearse(turn) else None
        request = block_voice.resolve(self.house.catalog, area, text)
        if request is not None and request.actions:
            # "Alle Rollos im Haus runter", "Bewässerung an": already resolved to devices and functions.
            if any(action in ("bound", "read") or entry.critical for entry, action, _, _ in request.actions):
                return None
            results = await self.house.brain.runner.execute_all(request.actions, turn)
            return turn.rehearsal if all(r.get("ok") for r in results) else None
        if self.house.settings.get("brain.quick") and await self.comfort.rehearse(turn):
            return turn.rehearsal
        turn = Turn(area=area, lang="de", text=text, origin="scheduled", rehearsal=[])
        planned = self._plan(area, [text]) or (self._plan(area, parts) if len(parts) > 1 else None)
        if planned is None or not self.house.settings.get("brain.quick"):
            return None
        await self._run_plan(turn, planned)
        return None if turn.failed_devices or turn.pending else turn.rehearsal or None

    def _resolve_part(self, area: Area, part: str | None, norm: str):
        """One plain, safe order with its devices: the sentence patterns first, then the slot stage.

        part is the raw text, or None when the room was carried over and only the normal form is right."""
        catalog = self.house.catalog
        command = quick.parse(norm) or (quick.parse(part) if part else None)
        if command is not None and command.kind in quick.SCHEDULABLE and command.action not in {"rel", "warmer"}:
            if not command.room or catalog.has_room(command.room) or self.house.areas.find(command.room, exact=True):
                entries, _ = quick.targets(self.house, area, command)
                if entries:
                    return command, entries
        understood = slots.understand(norm, self.house, area, self.room_names())
        if (understood is None or understood.command is None or not understood.entries or understood.question
                or understood.command.kind not in quick.SCHEDULABLE | {"named"} or understood.command.action in {"rel", "warmer"}
                or any(e.critical for e in understood.entries)):
            return None
        return understood.command, understood.entries

    def _shared_state(self, area: Area, text: str) -> str:
        """ "Stehlampe und LED Fernseher an" -> "Stehlampe an und LED Fernseher an", when both are single devices of the house."""
        match = re.fullmatch(r"\W*(?:(?:mach|mache|schalte?) )?(?P<a>[^,]{3,40}?) und (?P<b>[^,]{3,40}) (?P<state>an|aus|ein)(?:schalten|machen)?[.!]*", text, re.I)
        if match is None or re.search(r"\b(?:an|aus|ein|auf|zu|hoch|runter|nicht|licht\w*|lampen)\b", f"{match['a']} {match['b']}", re.I):
            return text
        halves = [f"{match[side]} {match['state']}" for side in "ab"]
        found = [self._resolve_part(area, half, self.normalized(half)) for half in halves]
        return " und ".join(halves) if all(f is not None and len(f[1]) == 1 for f in found) else text

    def _other_wish(self, area: Area, text: str, pending: Pending) -> str | None:
        """The order after a "Nein". A refusal ("Nein, nicht aufmachen", "Nein, lass es") holds none."""
        rest = _NO_LEAD.sub("", split_wake(text)[1].strip() if split_wake(text)[0] else text.strip())
        rest = re.sub(r"^(?:dann |bitte |danke,? )+", "", re.sub(r"\s*\b(?:lieber|stattdessen|besser)\b", "", rest, flags=re.I).strip(), flags=re.I)
        rest = rest.strip(" .!")
        if not rest or rest == text.strip(" .!") or confirm.classify(rest) == confirm.Answer.NO or quick.restricted_switch_reply(rest):
            return None
        norm = self.normalized(rest)
        asked = [(e, action) for key, action, *_ in pending.state.get("actions", ()) if (e := self.house.catalog.get(key))]
        if re.fullmatch(r"(?:auf )?\d+(?:\.\d+)?(?: grad)?", norm):
            # "Nein, auf 20 Grad" is about the room just asked for, never about the one somebody stands in.
            rooms = {e.room for e, action in asked if action == "temperature" and e.room}
            return f"heizung {saying.room_phrase(rooms.pop())} auf {norm.removeprefix('auf ').removesuffix(' grad')} grad" if len(rooms) == 1 else None
        moves = {action for _, action, *_ in pending.actions} if pending.kind == "control" else set()
        if len(norm.split()) < 4 and len(moves) == 1 and (state := {"open": "auf", "close": "zu"}.get(*moves)):
            other = slots.understand(f"{norm} {state}", self.house, area, self.room_names())
            if other is not None and other.command is not None and other.command.kind == "gate" and other.entries:
                return f"{norm} {state}"  # "Nein, das Garagentor": asked again, for the other gate.
        command = quick.parse(norm)
        if command is not None and command.kind in {"gate", "alarm", "music"}:
            return rest
        # "Mach es aus" or "auf 20" names nothing by itself.
        named = slots._types(norm.split(), self.house) or (command is not None and command.kind in {"named", "mood"})
        if named and self._resolve_part(area, rest, norm) is not None:
            return rest
        parts = [p.strip() for p in SPLIT.split(rest.strip(" .!?")) if p and p.strip()]
        return rest if len(parts) > 1 and self._plan(area, parts) else None

    async def _run_plan(self, turn: Turn, planned) -> str:
        cold = [(e, float(command.value)) for command, entries in planned for e in entries if freezing(e, command.action, command.value)]
        if cold and (turn.origin != "scheduled" or turn.rehearsal is not None):
            # The harmless rest at once, one question for everything that could freeze.
            question = self.comfort.ask_frost(turn, cold)
            asked, turn.pending = turn.pending, None
            rest = [(c, entries) for c, entries in planned if not any(freezing(e, c.action, c.value) for e in entries)]
            reply = await self._run_plan(turn, rest) if rest else ""
            turn.pending = asked
            return f"{reply} {question}".strip()
        for command, entries in planned:
            before = len(turn.done)
            await self._quick(turn, command=command, selected=entries)
            if len(turn.done) - before < len(entries):
                sent = {entry.uuid for entry, _, _ in turn.actions}
                turn.failed_devices.extend(e.name for e in entries if e.uuid not in sent and e.name not in turn.failed_devices)
        if turn.failed_devices:
            if turn.done:
                return turn.completed_reply()
            why = next((turn.reasons[name] for name in turn.failed_devices if name in turn.reasons), None)
            return f"{why} {NOTHING_DONE}" if why else self.house.phrases.pick("failed", turn.lang, anrede=self._anrede(turn))
        return self.confirmation(turn, house_wide=len(planned) == 1 and planned[0][0].scope == "house")

    async def _combined(self, turn: Turn, text: str) -> str | None:
        """ "Licht an und Rollos runter", "Licht im Flur und in der Küche aus": nothing is sent before every part is clear."""
        woke, rest = split_wake(text)
        body = (rest if woke else text).strip(" .!?")
        parts = quick.expand_rooms(body) or self._per_room(body) or [p.strip() for p in SPLIT.split(body) if p and p.strip()]
        planned = self._plan(turn.area, parts) if len(parts) >= 2 else None
        if planned is None:
            return await self._with_question(turn, parts) if 2 <= len(parts) <= 4 else None
        return await self._run_plan(turn, planned)

    async def _with_question(self, turn: Turn, parts: list[str]) -> str | None:
        """ "Schließ das Garagentor und mach das Licht aus": the light at once, for the gate the usual question."""
        def gate(part: str):
            norm = self.normalized(part)
            understood = slots.understand(norm, self.house, turn.area, self.room_names())
            if understood is not None and understood.command is not None and understood.entries and not understood.question:
                command, entries = understood.command, understood.entries
            else:
                command, entries = quick.parse(norm), None
            return (command, entries) if command is not None and command.kind in ("gate", "alarm") else None

        guarded = [p for p in parts if gate(p)]
        rest = [p for p in parts if p not in guarded]
        planned = self._plan(turn.area, rest) if len(guarded) == 1 and rest else None
        if planned is None:
            return None
        asked = Turn(area=turn.area, lang=turn.lang, text=guarded[0], person_id=turn.person_id, origin=turn.origin, session=turn.session)
        command, entries = gate(guarded[0])
        question = await self._quick(asked, command=command, selected=entries)
        if asked.pending is None or asked.done:
            return None  # Nothing guarded after all, or no such device: the whole sentence takes its usual way.
        reply = await self._run_plan(turn, planned)
        turn.pending = asked.pending
        return f"{reply} {question}"

    def _lights_with_exception(self, area, text):
        """Subtract one exactly named circuit only from an independently addressable group."""
        woke, rest = split_wake(text)
        words = (rest if woke else text).casefold().strip(" .!?")
        match = re.fullmatch(
            r"(?P<group>(?:(?:bitte )?(?:schalte?|mach[e]?) (?:bitte )?)?(?:alle|sämtliche) "
            r"(?:lichter|lampen|leuchten)(?: (?:im|in der|in dem) [\w -]+?)?) "
            r"(?:außer|ausser|bis auf) (?:(?:dem|der|das|die|den) )?(?P<name>[\w -]+?) "
            r"(?P<state>an|ein|aus)(?: bitte)?", words)
        if not match:
            return None
        base = f"{match['group']} {match['state']}"
        catalog = self.house.catalog
        command = quick.parse(base)
        if not command or command.scope not in {"all", "house"} or block_voice.resolve(catalog, area, base):
            return None
        if command.room and not catalog.has_room(command.room):
            return None
        entries, _ = quick.targets(self.house, area, command)
        if any(e.type not in {"Switch", "Dimmer", "EIBDimmer"} for e in entries):
            return None
        name = match["name"]
        excluded = [e for e in entries if name in {n.casefold() for n in (e.name, *e.aliases)}]
        if name == "hauptlicht" and not command.room and command.scope != "house":
            excluded = [e for e in entries if e.short_id == area.main_light]
        if len(excluded) != 1:
            return None
        return [(e, command.action, None, None) for e in entries if e.uuid != excluded[0].uuid]

    def _combined_lights(self, area, text):
        """Resolve every part before sending the first command."""
        parts = re.split(r"\s+und(?: dann)?\s+", text, flags=re.I)
        commands = [quick.parse(part) for part in parts]
        if len(parts) < 2 or not all(c and c.kind in {"light", "named", "kind"} and c.action in {"on", "off"}
                                     for c in commands):
            return None
        local_rooms = {room.casefold() for room in area.rooms}
        if any(c.room is None for c in commands) and any(c.room and c.room.casefold() not in local_rooms for c in commands):
            raise ActionError("In welchem Raum soll ich welches Licht schalten?")
        actions = []
        seen = {}
        for part, cmd in zip(parts, commands):
            # Project bindings and non-light controls retain their own handling.
            if block_voice.resolve(self.house.catalog, area, part) is not None:
                raise ActionError("Diese Aufträge nehme ich bitte einzeln entgegen.")
            entries, _ = quick.targets(self.house, area, cmd)
            if not entries or any(e.group != "light" or e.critical for e in entries):
                raise ActionError("Welches Licht ist gemeint, und in welchem Raum? Ich habe noch nichts geschaltet.")
            for entry in entries:
                if entry.uuid in seen and seen[entry.uuid] != cmd.action:
                    raise ActionError("Soll dieses Licht an oder aus sein?")
                if entry.uuid not in seen:
                    seen[entry.uuid] = cmd.action
                    actions.append((entry, cmd.action, None, None))
        if any(e.parent in seen for e, *_ in actions):
            raise ActionError("Meinen Sie die gesamte Lichtgruppe oder einen einzelnen Lichtkreis?")
        return block_voice.Request(actions, group=True)

    async def _block_request(self, request: block_voice.Request, turn: Turn) -> str:
        actions = request.actions
        if not actions:
            return "Dafür finde ich kein passendes freigegebenes Gerät."
        if len(actions) > 1 and not request.group:
            places = ", ".join(dict.fromkeys(e.room or e.name for e, *_ in actions))
            return f"Welches Gerät ist gemeint? Zur Auswahl stehen: {places}."
        entry, op, value, _ = actions[0]
        if op == "read":
            value = self.house.catalog.describe_state(entry, self.house.miniserver.state)
            if not value:
                return "Dafür liegt mir kein Messwert vor."
            said = (quick.spoken_state(self.house, entry) if turn.lang == "de" else None) or quick._reading(entry.name, value)
            return self.house.miniserver.qualify_reading(said[:1].upper() + said[1:] + ".", turn.lang)
        if any(e.critical for e, *_ in actions):
            names = ", ".join(e.name for e, *_ in actions)
            question = f"Zur Sicherheit: Soll ich „{turn.text.strip(' .!?')}“ für {names} ausführen?"
            turn.pending = Pending("control", question, actions, lang=turn.lang, person_id=turn.person_id)
            return question
        results = await self.house.brain.runner.execute_all(actions, turn)
        if len(actions) == 1 and results[0].get("raised"):
            return _explain(results[0]["error"], turn.lang)
        outcomes = [bool(result.get("ok")) for result in results]
        if not all(outcomes):
            return _group_result([e for e, *_ in actions], outcomes, turn.lang)
        return self.confirmation(turn, named_room=True)

    async def _quick(self, turn: Turn, command_text: str | None = None, *, command: quick.QuickCommand | None = None,
                     selected=None) -> str | None:
        """Plain commands (light, dimming, blinds, time, date) are handled at once, without Gemini."""
        if not self.house.settings.get("brain.quick"):
            return None
        command = command or quick.parse(command_text or turn.text)
        if command is None:
            return None
        anrede = self._anrede(turn)
        book = self.house.phrases
        if command.kind in ("time", "date"):
            return quick.clock_reply(command, datetime.now(self.house.settings.tz), turn.lang, anrede, book)
        if command.kind == "read_device":
            matches = [e for e in self.house.catalog.entries(only_allowed=True)
                       if any(name.casefold() == command.device.casefold() for name in [e.name, *e.aliases])]
            local = [entry for entry in matches if entry.room in turn.area.rooms]
            matches = local or matches
            if not matches and not turn.text.lower().startswith("welchen wert") and not any(
                name.casefold() == command.device.casefold() for e in self.house.catalog.entries() for name in [e.name, *e.aliases]
            ):
                return None
            if len(matches) != 1:
                return "Welches Gerät genau? Der Name passt auf mehrere oder auf keines." if turn.lang == "de" else "Please name one specific device."
            entry = matches[0]
            value = self.house.catalog.describe_state(entry, self.house.miniserver.state)
            if not value:
                return "Dafür liegt mir kein Messwert vor." if turn.lang == "de" else "I have no reading for that."
            said = (quick.spoken_state(self.house, entry) if turn.lang == "de" else None) or quick._reading(entry.name, value)
            return self.house.miniserver.qualify_reading(said[:1].upper() + said[1:] + ".", turn.lang)
        if command.kind in ("temp", "status"):
            read = quick.temperature_reply if command.kind == "temp" else quick.status_reply
            reply = read(self.house, turn.area, command, turn.lang, anrede, book)
            if not reply and command.kind == "temp" and command.device == "outside" and self.house.secrets.has("gemini.api_key"):
                turn.miss = "keine Außentemperatur im Haus, Gemini kennt das Wetter"
                return None
            if not reply:
                # A question about the house stays in the house, even when the reading is missing.
                return ("Dafür liegt mir gerade kein Messwert vor. Ist das Gerät auf der Loxone-Seite freigegeben?"
                        if turn.lang == "de" else "I have no reading for that.")
            return self.house.miniserver.qualify_reading(reply, turn.lang)
        if command.kind in ("timer", "reminder", "timer_left", "timer_cancel", "timer_extend"):
            return self._quick_timer(turn, command, anrede)
        if command.kind == "sun":
            return self._sun_reply(command, turn.lang, anrede)
        if command.kind == "tone" and selected is None:
            # "Mach das Licht wärmer": the colour lights of the room, not a device called "Licht".
            wanted = quick._room_key(command.room) if command.room else None
            lamps = [e for e in self.house.catalog.entries(only_allowed=True) if e.type == "ColorPickerV2" and not e.critical
                     and (quick._room_key(e.room or "") == wanted if wanted else e.room in turn.area.rooms)]
            if not lamps:
                return None
            command, selected = replace(command, kind="named", action="white", device="licht"), lamps
        if command.action == "warmer":
            rooms = selected if isinstance(selected, list) else quick.targets(
                self.house, turn.area, replace(command, action="temperature", value=20.0))[0]
            target = self._warmer(rooms, command.value)
            if target is None:
                return None
            command, selected = replace(command, action="temperature", value=target), rooms
        if command.kind == "music":
            return await self._quick_music(turn, command, anrede)
        if (command.action in ("dim", "position", "slat") and isinstance(command.value, (int, float)) and command.value > 100
                and turn.lang == "de" and (selected is None or isinstance(selected, list))):
            # The Miniserver would cut it to 100, and the confirmation would name a brightness that does not exist.
            turn.reasons.update((entry.name, "Mehr als 100 Prozent geht nicht.") for entry in selected or ())
            return f"Mehr als 100 Prozent geht nicht. {NOTHING_DONE}"
        choices = []
        prepared = self._prepared.pop(turn.area.id, None)
        if (selected is None and prepared and prepared[0] == command
                and prepared[1] == (self.house.catalog.revision, self.house.areas.revision)):
            entries, room = prepared[2:]
        elif selected is None:
            entries, room = quick.targets(self.house, turn.area, command, choices=choices)
        elif isinstance(selected, list):
            rooms = {entry.room for entry in selected}
            entries, room = list(selected), (rooms.pop() if len(rooms) == 1 else None)
        else:
            entries, room = [selected], selected.room
        if not entries and command.kind == "named" and not selected:
            corrected = misheard.trusted(turn.text, correct(turn.text, self.house), self.house)
            alternative = quick.parse(corrected)
            if alternative and alternative.kind == "named" and alternative.action == command.action and alternative != command:
                replacements, corrected_room = quick.targets(self.house, turn.area, alternative)
                if replacements and not choices:
                    entries, room, command = replacements, corrected_room, alternative
        if not entries:
            if choices:
                names = ", ".join(e.name for e in choices)
                question = f"Welches Gerät ist gemeint: {names}?" if turn.lang == "de" else f"Which device: {names}?"
                turn.pending = Pending("choose", question, state={"ids": [e.short_id for e in choices], "command": command},
                                       person_id=turn.person_id, lang=turn.lang)
                return question
            if command.kind == "mood":
                turn.miss = "Stimmung nicht gefunden"
                return None  # Free-form scenes can still be planned by Gemini.
            if command.kind == "named" and self.house.secrets.has("gemini.api_key"):
                # No device of that name. Gemini knows the conversation and the whole device list.
                turn.miss = f"kein Gerät „{command.device}“ gefunden"
                return None
            if command.kind == "gate" and turn.lang == "de" and command.action in {"open", "close"} and not command.room and len(
                    gates := [e for e in self.house.catalog.entries(only_allowed=True) if e.group == "gate" and command.action in ACTIONS.get(e.type, ())]) > 1:
                # "Mach das Tor zu" with two gates. The answer names one, and that one still asks for its yes.
                question = f"Welches Tor meinen Sie: {', '.join(e.name for e in gates[:4])}?"
                turn.pending = Pending("gap", question, person_id=turn.person_id, lang="de",
                                       state={"wants": "device", "text": f"mach {{}} {'auf' if command.action == 'open' else 'zu'}"})
                return question
            place = command.room.title() if command.room else ""
            if turn.lang != "de":
                return f"I cannot find an enabled device for that{' in ' + place if place else ''}."
            return (f"Unter {place} finde ich dafür kein freigegebenes Gerät." if place
                    else "Dafür finde ich kein freigegebenes Gerät.")
        if command.kind == "named" and command.action == "white":
            color = self.house.miniserver.state(entries[0].uuid, "color")
            current = re.fullmatch(r"temp\(\s*([\d.]+)\s*,\s*([\d.]+)\s*\)", str(color))
            if not current or not self.house.miniserver.connected:
                return ("Mir fehlt die aktuelle Farbtemperatur." if turn.lang == "de" else "I don't have the current colour temperature.")
            command.value = round(max(2700, min(6500, float(current[2]) + command.value)))
            command.value2 = round(max(1, min(100, float(current[1]))))
            command = replace(command, kind="white", scene=f"{command.value} Kelvin")
        elif command.kind == "named" and command.action == "dim":
            command = replace(command, kind="dim")
        if command.kind in ("gate", "alarm"):
            verb = {"open": "öffnen", "close": "schließen", "stop": "anhalten", "arm": "scharf schalten", "disarm": "ausschalten"}.get(command.action, command.action)
            names = " und ".join(saying.thing(entry) if turn.lang == "de" else entry.name for entry in entries)
            question = book.pick("confirm_ask", turn.lang, anrede=anrede, wert=f"{names} {verb}", raum="")
            turn.pending = Pending("control", question, [(entry, command.action, None, None) for entry in entries],
                                   lang=turn.lang, person_id=turn.person_id)
            return question
        if command.kind == "mood":
            if turn.hold_scene and turn.hold_scene.casefold() in (command.scene or "").casefold():
                return None
            value = command.scene
        elif command.value is not None:
            value = str(command.value)
        else:
            value = command.scene
        value2 = command.value2
        action = command.action
        if turn.origin != "scheduled" or turn.rehearsal is not None:
            cold = [e for e in entries if freezing(e, action, value)]
            if cold:
                return self.comfort.ask_frost(turn, [(e, float(str(value).replace(",", "."))) for e in cold])
        levels: list[int] = []
        if action == "rel":
            shade = command.kind == "shade"
            current = [quick.shade_position(self.house, e) if shade else quick.brightness(self.house, e) for e in entries]
            if any(level is None for level in current):
                if shade or (command.value or 0) < 0:
                    # The level is unknown, so "etwas dunkler" has nothing to start from: ask for a value.
                    what = "die Beschattung" if shade else "das Licht"
                    return (f"Ich kenne den aktuellen Stand nicht. Auf wie viel Prozent soll ich {what} stellen?"
                            if turn.lang == "de" else "I don't know the current level. To what percentage?")
                current = [0 for _ in current]  # brighter from an unknown level: the light comes on
            if not shade and (command.value or 0) > 0 and not any(current):
                # "Mehr Licht" while it is dark: there is nothing to brighten yet, so the light comes on.
                command = replace(command, kind="light", action="on", value=None)
                action, value = "on", None
            else:
                delta = command.value or 0
                if not shade and delta < 0:
                    # What is already dark stays untouched: "dunkler" for a light that is off is no order.
                    lit = [(e, level) for e, level in zip(entries, current) if level]
                    if not lit:
                        return self._already(turn, entries, "aus")
                    if all(level <= MIN_DIM for _, level in lit):
                        return self._already(turn, [e for e, _ in lit], "so dunkel, wie es geht. Ganz aus geht es mit „Licht aus“")
                    entries, current = [e for e, _ in lit], [level for _, level in lit]
                elif not shade and all((level or 0) >= 100 for level in current):
                    return self._already(turn, entries, "auf voller Helligkeit")
                # "Dunkler" dims, it never switches off: the light stays at MIN_DIM at least. "Licht aus" switches off.
                floor = 0 if shade else MIN_DIM
                levels = [max(min(floor, level), min(100, int(level + delta))) for level in current if level is not None]
                command.action = "position" if shade else "dim"
                command.value = levels[0]
                value = str(levels[0])
        if any(e.critical for e in entries):
            # "Only with a yes" is set per device and holds for every way a sentence may have found it.
            orders = [(e, command.action, str(levels[i]) if action == "rel" else value, value2) for i, e in enumerate(entries)]
            if turn.origin == "scheduled":
                return self.house.phrases.pick("failed", turn.lang, anrede=anrede)
            question = self.house.brain.runner.question(orders, turn)
            turn.pending = Pending("control", question, orders, lang=turn.lang, person_id=turn.person_id)
            return question
        quiet = (
            self.house.settings.get("brain.quiet_lights")
            and turn.origin != "live" and command.room is None and command.scope != "house"
            and command.kind in {"light", "dim", "kind", "named", "color", "white"}
            and all(entry.group == "light" and entry.room in turn.area.rooms for entry in entries)
        )

        results = await self.house.brain.runner.execute_all(
            [(entry, command.action, str(levels[index]) if action == "rel" else value, value2)
             for index, entry in enumerate(entries)], turn)
        outcomes = [bool(result.get("ok")) for result in results]
        errors = [str(result["error"]) for result in results if result.get("error")]
        ok = all(outcomes)
        turn.failed_devices.extend(entry.name for entry, done in zip(entries, outcomes) if not done)
        if not ok and errors and not any(outcomes):
            reasons = [_reason(result["error"]) for result in results if result.get("said") and turn.lang == "de"]
            turn.reasons.update((entry.name, reason) for entry, reason in zip(entries, reasons) if reason)
            return _explain(errors[0], turn.lang)
        if not ok and len(entries) > 1:
            return _group_result(entries, outcomes, turn.lang)
        if quiet and ok:
            return ""
        if ok:
            return self.confirmation(turn, named_room=bool(command.room), house_wide=command.scope == "house")
        return quick.reply(command, room, turn.lang, anrede, ok, book)

    @staticmethod
    def _already(turn: Turn, entries: list, how: str) -> str:
        """ "Das Licht in der Küche ist schon aus.": nothing to change, so nothing is sent."""
        if turn.session is not None:
            turn.session.last_targets, turn.session.targets_speaker = [e.short_id for e in entries], turn.person_id
        if turn.lang != "de":
            return "There is nothing to change, the light is already there."
        rooms = {e.room for e in entries}
        name = saying.thing(entries[0], "nom") if len(entries) == 1 else "das Licht"
        place = f" {saying.room_phrase(entries[0].room)}" if len(rooms) == 1 and entries[0].room and entries[0].room.casefold() not in name.casefold() else ""
        return f"{name[:1].upper()}{name[1:]}{place} ist schon {how}."

    async def _quick_music(self, turn: Turn, command: quick.QuickCommand, anrede: str | None) -> str | None:
        """Pause, volume, favourites and Spotify search, on the zone of this room."""
        house = self.house
        zone = house.zone_of(turn.area)
        if command.room:
            named = house.areas.find(command.room)
            zone = house.zone_of(named) if named is not None else None
            if zone is None:
                for candidate in house.miniserver.structure.zones():
                    if quick._room_key(candidate.name) == quick._room_key(command.room) or (
                        candidate.room and quick._room_key(candidate.room) == quick._room_key(command.room)
                    ):
                        zone = candidate
                        break
        if zone is None:
            # Recognised as music, but this area plays nowhere: say so instead of asking Gemini.
            if command.room and turn.lang == "de":
                return f"{saying.room_phrase(command.room.title())[:1].upper()}{saying.room_phrase(command.room.title())[1:]} finde ich keine Musikzone."
            return ("Diesem Bereich ist keine Audio-Zone zugeordnet. Das lässt sich auf der Mikrofonseite einstellen."
                    if turn.lang == "de" else "No audio zone is assigned to this area. You can set one on the microphone page.")
        book = house.phrases
        try:
            if command.action == "search":
                title = await house.play_query(zone, command.scene or "")
                turn.done.append(f"Musik {title}")
                return book.pick("music", turn.lang, anrede=anrede, wert=title, raum="")
            if command.action == "favorite":
                await house.play_favorite(zone, command.scene or "")
                turn.done.append(f"Musik {command.scene}")
                return book.pick("music", turn.lang, anrede=anrede, wert=command.scene or "", raum="")
            cmd = {"play": "play", "pause": "pause", "next": "next", "previous": "prev", "louder": "volUp", "quieter": "volDown"}.get(command.action)
            if command.action == "volume":
                cmd = f"volume/{max(0, min(100, int(command.value or 0)))}"
            if cmd is None:
                return book.pick("failed", turn.lang, anrede=anrede)
            repeats = int(command.value or 1) if command.action in ("louder", "quieter") else 1
            for _ in range(max(1, min(4, repeats))):
                reply = await house.miniserver.command(zone.uuid, cmd)
                if not reply.ok:
                    return book.pick("failed", turn.lang, anrede=anrede)
        except Exception:  # noqa: BLE001
            log.exception("quick music failed")
            return book.pick("failed", turn.lang, anrede=anrede)
        spoken = {
            "pause": "die Musik pausiert",
            "play": "die Musik läuft",
            "next": "nächster Titel",
            "previous": "vorheriger Titel",
            "louder": "deutlich lauter" if command.value else "lauter",
            "quieter": "deutlich leiser" if command.value else "leiser",
            "volume": f"auf {int(command.value or 0)} Prozent",
        }.get(command.action, command.action)
        turn.done.append(f"Musik {command.action}")
        said = book.pick("music", turn.lang, anrede=anrede, wert=spoken, raum="")
        return re.sub(r"(?<=[.!?] )[a-zäöü]", lambda m: m[0].upper(), said)

    def _quick_timer(self, turn: Turn, command: quick.QuickCommand, anrede: str | None) -> str | None:
        house = self.house
        book = house.phrases
        lang = turn.lang
        timers = house.timers
        area_id = turn.area.id
        if command.kind == "timer_cancel":
            # A planned switch ("Licht in fünf Minuten aus") is not a timer and stays.
            count = sum(timers.cancel(bereich_id=area_id, timer_id=t["id"]) for t in timers.list(area_id) if t["kind"] != "action")
            return book.pick("timer_cancel" if count else "timer_none", lang, anrede=anrede)
        if command.kind == "timer_extend":
            running = [t for t in timers.list(area_id) if t["kind"] != "action"]
            if not running:
                return book.pick("timer_none", lang, anrede=anrede)
            timer = timers.extend(running[0]["id"], int(command.value or 0)) or running[0]
            seconds = max(1, int(timer["due_at"] - time.time()))
            if seconds > 120:
                seconds = int(math.ceil(seconds / 60) * 60)
            if lang == "de":  # The remaining time alone does not tell that something was added.
                return f"Verlängert{f', {anrede}' if anrede else ''}. Jetzt sind es noch {when.human_duration(seconds, lang)}."
            return book.pick("timer_left", lang, anrede=anrede, wert=when.human_duration(seconds, lang))
        if command.kind == "timer_left":
            now = time.time()
            running = [t for t in timers.list(area_id) if t["kind"] != "action"][:3]
            if not running:
                return book.pick("timer_none", lang, anrede=anrede)
            parts = []
            for timer in running:
                seconds = max(1, int(timer["due_at"] - now))
                if seconds > 120:
                    seconds = int(math.ceil(seconds / 60) * 60)
                left = when.human_duration(seconds, lang)
                label = timer.get("label") or ""
                generic = label.lower() in ("timer", "erinnerung", "reminder", "")
                parts.append(left if generic else (f"{left} for {label}" if lang == "en" else f"{left} für {label}"))
            return book.pick("timer_left", lang, anrede=anrede, wert=(" and " if lang == "en" else " und ").join(parts))
        now_local = datetime.now(house.settings.tz)
        if command.clock:
            if command.kind == "timer":
                # A wake-up at "7 Uhr" is the next seven in the morning, never seven tonight.
                midnight = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
                moment = when.parse_clock(command.clock, midnight - timedelta(seconds=1))
                if moment is not None and moment <= now_local:
                    moment += timedelta(days=1)
            else:
                moment = when.parse_clock(command.clock, now_local)
            if moment is None:
                return None
            due = moment.timestamp()
            wert = f"at {when.human_clock(moment, lang)}" if lang == "en" else f"um {when.human_clock(moment, lang)}"
            if moment.date() != now_local.date():  # Also a reminder: at 18:30 "um 18 Uhr" is tomorrow, and must be said.
                wert = f"tomorrow {wert}" if lang == "en" else f"morgen {wert}"
        else:
            due = time.time() + int(command.value or 0)
            wert = when.human_duration(int(command.value or 0), lang)
            soon = when.in_duration(int(command.value or 0), lang)
            if command.kind == "reminder":
                wert = soon
        label = quick.timer_label(turn.text, command.reason)
        wake = command.kind == "timer" and command.scene == "Wecker"
        if command.kind == "timer":
            text = quick.original_words(turn.text, command.reason)
            label = label or ("Wecker" if wake else "Timer")
        else:
            text = quick.reminder_text(turn.text, command.reason)
            label = label or ("Reminder" if lang == "en" else "Erinnerung")
        try:
            timer = timers.add(kind=command.kind, due_at=due, label=label, text=text, bereich_id=area_id, lang=lang, origin=turn.origin)
            if (last := undo.record(turn)) is not None:
                last.timers.append(timer["id"])
        except ValueError:
            return None
        turn.done.append(f"{command.kind} {label}")
        if wake or (command.kind == "timer" and command.clock):
            return quick.naming(book.pick("wake_set", lang, anrede=anrede, wert=wert if command.clock else soon), text or "", lang)
        said = book.pick("timer_set" if command.kind == "timer" else "reminder_set", lang, anrede=anrede, wert=wert)
        if lang == "de" and not command.clock and command.kind == "timer":
            said = said.replace(f"In {wert}", soon[:1].upper() + soon[1:])  # "In einer Stunde", not "in eine Stunde".
        return quick.naming(said, text or "", lang)

    def confirmation(self, turn: Turn, *, named_room: bool = False, house_wide: bool = False) -> str:
        """What this sentence made the house do, spoken in whole sentences. See brain/saying.py."""
        return saying.confirmation(
            turn.actions, lang=turn.lang, anrede=self._anrede(turn), book=self.house.phrases,
            style=self.house.settings.get("brain.confirm_style"), local_rooms=turn.area.rooms,
            named_room=named_room, house_wide=house_wide,
        )

    def _anrede(self, turn: Turn) -> str | None:
        anrede = self.house.people.address(turn.person_id)[0] if turn.person_id else None
        return anrede or persona.address(self.house.settings.get("house.default_anrede"))

    def _unavailable_line(self, turn: Turn, error: BrainUnavailable | None) -> str | None:
        """Why Gemini gave no answer, said plainly: an exhausted budget, a refused key, a timeout."""
        if error is None:
            return None
        de = turn.lang == "de"
        tail = f", {self._anrede(turn)}" if self._anrede(turn) else ""
        detail = str(error)
        block = getattr(error, "block", None)
        if block is not None and block.reason == "day":
            moment = datetime.fromtimestamp(block.until, self.house.settings.tz)
            until = f"{moment.hour} Uhr" if moment.minute == 0 else f"{moment.hour}:{moment.minute:02d} Uhr"
            return (f"Verzeihung{tail}, das Tageskontingent bei Gemini ist aufgebraucht. Fragen beantworte ich wieder ab "
                    f"{until}, das Haus steuere ich weiterhin." if de else
                    f"My apologies{tail}, today's Gemini quota is used up. I can answer questions again from "
                    f"{moment:%H:%M}; the house still works.")
        if error.status == 429:
            return (f"Verzeihung{tail}, Gemini bremst gerade, zu viele Fragen in kurzer Zeit. In einer Minute geht es wieder."
                    if de else f"My apologies{tail}, Gemini is throttling me just now. Give it a minute.")
        if error.status in (400, 401, 403) and re.search(r"api key|api_key|permission|denied|unauth", detail, re.I):
            return ("Der Gemini-Schlüssel wird abgelehnt. Bitte in den Einstellungen prüfen." if de
                    else "The Gemini key is being refused. Please check it in the settings.")
        if error.status == 404:
            return ("Das eingestellte Gemini-Modell gibt es nicht mehr. Bitte in den Einstellungen ein anderes wählen."
                    if de else "The configured Gemini model no longer exists. Please choose another in the settings.")
        if error.status in (500, 502, 503, 504):
            return (f"Verzeihung{tail}, Gemini ist gerade überlastet. Bitte gleich noch einmal." if de
                    else f"My apologies{tail}, Gemini is overloaded just now. Please try again in a moment.")
        if any(word in detail for word in ("SAFETY", "PROHIBITED", "BLOCKLIST", "SPII", "RECITATION")):
            return (f"Darauf kann ich leider nicht antworten{tail}." if de else f"I'm afraid I can't answer that{tail}.")
        if detail.startswith("TimeoutError"):
            return (f"Verzeihung{tail}, Gemini hat zu lange gebraucht. Ich habe abgebrochen." if de
                    else f"My apologies{tail}, Gemini took too long. I stopped waiting.")
        return None

    async def _fallback(self, turn: Turn, error: BrainUnavailable | None = None) -> str:
        command = fallback.parse(turn.text)
        if command is None:
            said = persona.voiced(self._unavailable_line(turn, error) or "")
            return said or self.house.phrases.pick("offline", turn.lang, anrede=self._anrede(turn))
        house = self.house
        runner = house.brain.runner
        targets = []
        if command.target == "light":
            main = house.catalog.get(turn.area.main_light) if turn.area.main_light else None
            if main and main.allowed and not main.critical:
                targets = [main]
            else:
                targets = [
                    e
                    for e in house.catalog.entries(only_allowed=True)
                    if e.type == "LightControllerV2" and e.room in turn.area.rooms and not e.critical
                ]
        else:
            targets = [
                e
                for e in house.catalog.entries(only_allowed=True)
                if e.group == "shading" and e.room in turn.area.rooms and not e.critical
            ]
        results = await runner.execute_all([(entry, command.action, None, None) for entry in targets], turn)
        outcomes = [bool(result.get("ok")) for result in results]
        if targets and not all(outcomes):
            return _group_result(targets, outcomes, turn.lang)
        if not targets:
            return self.house.phrases.pick("failed", turn.lang, anrede=self._anrede(turn))
        return self.confirmation(turn)

    # --------------------------------------------------------- enrollment
    async def start_enroll(self, person_id: str, mic_id: str) -> None:
        mic = self.house.mics.mics.get(mic_id)
        if mic is None or not mic.connected:
            raise RuntimeError("Mikrofon nicht verbunden")
        if self.house.people.get(person_id) is None:
            raise KeyError(person_id)
        if not self.house.speaker.available:
            raise RuntimeError("Sprechermodell fehlt im Container")
        self.enroll[mic_id] = EnrollJob(person_id, mic_id)
        self._enroll_publish(self.enroll[mic_id], "listening")
        if not await self.house.mics.listen(mic):
            self.enroll.pop(mic_id, None)
            raise RuntimeError("Mikrofon hört nicht zu")

    def cancel_enroll(self, mic_id: str) -> None:
        job = self.enroll.pop(mic_id, None)
        if job:
            self._enroll_publish(job, "cancelled")

    def _end_enroll(self, job: EnrollJob) -> None:
        if self.enroll.get(job.mic_id) is job:
            del self.enroll[job.mic_id]
            self._enroll_publish(job, "failed")

    def _enroll_publish(self, job: EnrollJob, state: str) -> None:
        sentence = persona.named(ENROLL_SENTENCES[job.step]) if job.step < len(ENROLL_SENTENCES) else ""
        self.house.events.publish(
            {
                "type": "enroll",
                "person": job.person_id,
                "mic": job.mic_id,
                "step": job.step,
                "total": len(ENROLL_SENTENCES),
                "sentence": sentence,
                "state": state,
            }
        )

    async def _enroll_step(self, run: Run, audio: bytes, result: str) -> None:
        mics = self.house.mics
        if self.runs.get(run.mic.id) is run:
            self.runs.pop(run.mic.id)
        job = self.enroll.get(run.mic.id)
        if job is None:
            return
        job.touched = time.monotonic()
        embedding = None
        if result != "timeout":
            try:
                embedding = await asyncio.to_thread(self.house.speaker.embed, audio)
            except Exception as exc:  # noqa: BLE001
                log.exception("voice profile failed")
                self.house.events.log("people", "Stimmprofil fehlgeschlagen", str(exc)[:200])
                self._end_enroll(job)
                return
            if self.enroll.get(run.mic.id) is not job:
                return  # Cancelled meanwhile.
        if embedding is None:
            job.retries += 1
            if job.retries > 2:
                self.enroll.pop(run.mic.id, None)
                self._enroll_publish(job, "failed")
                return
            self._enroll_publish(job, "retry")
        else:
            job.embeddings.append(embedding)
            job.step += 1
            if job.step >= len(ENROLL_SENTENCES):
                self.house.people.set_voice(job.person_id, profile_from(job.embeddings))
                self.enroll.pop(run.mic.id, None)
                self._enroll_publish(job, "done")
                self.house.events.log("people", "Stimmprofil gespeichert")
                return
            self._enroll_publish(job, "listening")
        await asyncio.sleep(0.8)
        if self.enroll.get(run.mic.id) is job and not await mics.listen(run.mic):
            self._end_enroll(job)


def _remember(session: AreaSession, text: str, reply: str) -> None:
    """Keep instant answers in the conversation so a follow-up like "und wieder aus" has context."""
    try:
        from google.genai import types
    except ImportError:
        return
    session.history = (
        list(session.history)
        + [
            types.Content(role="user", parts=[types.Part.from_text(text=text)]),
            types.Content(role="model", parts=[types.Part.from_text(text=reply)]),
        ]
    )[-12:]


def _remember_model(session: AreaSession, text: str) -> None:
    try:
        from google.genai import types
    except ImportError:
        return
    session.history = (list(session.history) + [types.Content(role="model", parts=[types.Part.from_text(text=text)])])[-12:]


def _missed(lang: str) -> str:
    return persona.voiced("I'm sorry, I didn't catch that." if lang == "en" else "Verzeihung, das habe ich nicht verstanden.")


def _failed(lang: str) -> str:
    return persona.voiced("I'm sorry, that didn't work." if lang == "en" else "Verzeihung, das hat gerade nicht geklappt.")


def _too_long(lang: str) -> str:
    return persona.voiced("I'm sorry, that took too long. I stopped waiting." if lang == "en"
                          else "Verzeihung, das hat zu lange gedauert. Ich habe abgebrochen.")


def hold_line(lang: str, anrede: str | None) -> str:
    """One short sentence, always the same words, so the voice is already on disk."""
    if lang == "en":
        return f"One moment{', ' + anrede if anrede else ''}. I'll look that up."
    return f"Einen Moment{', ' + anrede if anrede else ''}."


def _echo(heard: str, spoken: str, shortest: int = 8) -> bool:
    """True when the microphone picked up a stretch of the sentence Jarvis just said."""
    heard_words = " ".join(re.findall(r"[a-zäöüß0-9]+", without_name(heard, " ").lower()))
    spoken_words = " ".join(re.findall(r"[a-zäöüß0-9]+", (spoken or "").lower()))
    if len(heard_words) < shortest or len(spoken_words) < 8:
        return False
    return f" {heard_words} " in f" {spoken_words} " if shortest < 8 else heard_words in spoken_words


def _same_words(one: str, other: str) -> bool:
    return re.findall(r"\w+", one.casefold()) == re.findall(r"\w+", other.casefold())


def _hush(text: str) -> bool:
    """ "Stopp", "Danke, das reicht": the sentence only asks Jarvis to be quiet."""
    text = without_name(text).strip(" ,.!?").lower()
    return bool(text) and _HUSH.match(text) is not None


def _fragment(text: str) -> bool:
    """One stray word heard after an answer ("Hm", "Na", "Okay"): nothing to act on."""
    return text.strip(" .,!?:").casefold() in {"", "hm", "hmm", "äh", "ähm", "mhm"}


_AMONG_PEOPLE = frozenset(
    "ja jaja nein nee doch genau stimmt ehrlich wirklich echt eben klar na und ach so aha okay ok gut naja tja mhm hm hmm oh ah eh halt mal schon "
    "sicher bestimmt vielleicht absolut wahnsinn krass super toll richtig logisch natürlich eigentlich oder".split())


def _chatter(text: str) -> bool:
    """ "Ja, ehrlich.", "Na klar", "Ach so": what people say to each other. It answers something, and here nobody asked."""
    words = re.findall(r"[a-zäöüß]+", text.casefold())
    return bool(words) and all(word in _AMONG_PEOPLE for word in words)


def _offer_answer(text: str) -> confirm.Answer:
    """Friendly yes or no words that are fine for a harmless offer, though not for the alarm or for anything stored."""
    words = re.findall(r"[a-zäöüß]+", text.lower())
    if confirm.agrees(text):
        return confirm.Answer.YES
    if words and words[0] in ("nö", "nee", "lass", "lieber") and len(words) <= 4:
        return confirm.Answer.NO
    return confirm.Answer.UNCLEAR


def _explain(error: str, lang: str = "de") -> str:
    """Why the Miniserver did not do it, in a sentence. Never sent on to Gemini."""
    text = (error or "").casefold()
    if "nicht verbunden" in text or "verbindung" in text or "not connected" in text:
        return ("Der Miniserver ist gerade nicht erreichbar. Ich habe nichts geschaltet." if lang == "de"
                else "The Miniserver cannot be reached right now. Nothing was switched.")
    if "unbestätigt" in text or "keine antwort" in text or "timeout" in text:
        return ("Der Miniserver hat den Befehl nicht bestätigt. Ich sende ihn nicht noch einmal, damit nichts doppelt schaltet."
                if lang == "de" else "The Miniserver did not confirm the order. I won't send it again, so nothing switches twice.")
    if "code" in text:
        return ("Der Miniserver hat den Befehl abgelehnt. Bitte prüfen Sie die Rechte des Benutzers jarvis in Loxone Config."
                if lang == "de" else "The Miniserver refused the order. Please check the rights of the user jarvis.")
    if "windschutz" in text:
        return "Der Windschutz ist aktiv, deshalb bewegt sich die Beschattung nicht." if lang == "de" else "The wind protection is active."
    if "freigabe" in text or "freigegeben" in text:
        return persona.named("Dieses Gerät ist für Jarvis nicht mehr freigegeben." if lang == "de"
                             else "This device is no longer enabled for Jarvis.")
    if lang == "de" and (reason := _reason(error)):
        return f"{reason} {NOTHING_DONE}"
    return persona.voiced("Verzeihung, das hat gerade nicht geklappt." if lang == "de" else "I'm sorry, that didn't work.")


NOTHING_DONE = "Ich habe nichts geschaltet."
_CHOICES = re.compile(r"(?P<what>Szene|Auswahl) nicht gefunden\. Vorhanden: (?P<names>.+)")
# Notes for the model or for the page, not for the ear: a missing parameter, a wrong binding, a bare "nicht unterstützt".
_NOT_SPOKEN = re.compile(r"fehlt$|sprechweise|sprachzuordnung|sequenz|unbekannte|visualisierungs|iso 8601|^nicht unterstützt", re.I)


def _reason(error: str) -> str | None:
    """What the catalog says against an order, as a spoken sentence. None when it helps nobody in the room."""
    text = (error or "").strip().rstrip(".")
    if choices := _CHOICES.fullmatch(text):
        what = "Diese Stimmung" if choices["what"] == "Szene" else "Diese Auswahl"
        return f"{what} gibt es hier nicht. Vorhanden sind: {choices['names']}."
    if cannot := re.match(r"(?P<name>.+) kann '[^']*' nicht\. Möglich: ", text):
        return f"{cannot['name']} kann das nicht."
    if text.startswith("Wert außerhalb"):
        return "Dieser Wert liegt außerhalb des Bereichs, den das Gerät zulässt."
    if text.startswith("Ladeleistung außerhalb"):
        return "Diese Ladeleistung liegt außerhalb der Grenzen, die der Lader meldet."
    # A sentence of its own begins with a capital and has a verb; the short notes do not.
    return f"{text}." if len(text.split()) >= 4 and text[:1].isupper() and not _NOT_SPOKEN.search(text) else None


def _group_result(entries, outcomes, lang):
    labels = [f"{e.name} ({e.room})" if e.room else e.name for e in entries]
    accepted = ", ".join(label for label, ok in zip(labels, outcomes) if ok)
    missing = ", ".join(label for label, ok in zip(labels, outcomes) if not ok)
    several = sum(1 for ok in outcomes if not ok) > 1
    if lang == "en":
        return (f"That worked for {accepted}. " if accepted else "") + f"No response from {missing}."
    return (f"Bei {accepted} hat es geklappt. " if accepted else "") + f"{missing} {'reagieren' if several else 'reagiert'} nicht."
