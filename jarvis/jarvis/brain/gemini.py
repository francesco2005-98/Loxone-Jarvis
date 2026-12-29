"""Gemini as the interpreter of free sentences. Text in, tool calls and a short reply out."""

from __future__ import annotations

import asyncio
from contextlib import aclosing
import json
import logging
import re
import sqlite3
import time
from datetime import datetime
from typing import TYPE_CHECKING, Any

from ..voice.sentence_output import current_output, first_sentences, speakable, split_sentences
from ..voice.timing import turn_stats
from ..location import sun_times
from .. import persona
from ..loxone.catalog import ACTIONS, TYPE_HINTS
from . import story
from .early import EarlyAnswer, same_words
from .fallback import parse as parse_offline
from .prompt import SpeakerInfo, build_system
from .quota import Block, Quota
from .tools import ToolRunner, Turn, reads_only, settled

if TYPE_CHECKING:
    from ..house import House

log = logging.getLogger(__name__)

MAX_STEPS = 6
# Spoken answers are short. Thinking tokens count against the same limit, so each level gets its own headroom;
# without it a higher "Nachdenken" setting or a Pro model can use up the budget before the first spoken word.
REPLY_TOKENS = 500
DETAIL_TOKENS = 2048
THINKING_HEADROOM = {None: 0, "minimal": 160, "low": 900, "medium": 2500, "high": 6000}
# Gemini 2.5 counts thinking in tokens. Flash can switch it off, Pro needs at least 128.
THINKING_BUDGET = {"minimal": 0, "low": 512, "medium": 2048, "high": 8192}
PRO_MIN_BUDGET = 128
HISTORY_ITEMS = 12
# A web search that is still running after this long gets one short spoken line first.
HOLD_AFTER = 1.0
# Any answer still silent after this long gets "Einen Moment" first, so the wait is not mistaken for a failure.
HOLD_ANY = 2.5
# Longest wait for one request, retries included. A web search may take longer than a plain answer.
ANSWER_TIMEOUT = 14.0
SEARCH_TIMEOUT = 18.0
# One attempt gets at most this long. A request that hangs leaves time for a second attempt, usually on the
# fallback model, instead of using up the whole wait.
ATTEMPT_TIMEOUT = 7.0
SEARCH_ATTEMPT = 18.0
# These limits are for the first word. An answer that is being written goes on while it keeps coming: its first
# sentences are playing already, and a long explanation takes longer than a short wait for a word.
STREAM_IDLE = 6.0
# Once a sentence is out, the room waits in silence for the next one.
SPOKEN_IDLE = 4.0
# No sentence yet after this long: the fallback model is asked as well, and whoever has a sentence first is heard.
# The first request keeps running, so a model that is merely slow loses nothing.
SECOND_AFTER = 3.0
SEARCH_SECOND = 7.0
# The house has already done something: a further round only words it, and the room is waiting for that.
AFTER_ACTION = 5.0
STREAM_TOTAL = 45.0
# Thinking that was switched on in the settings takes its time before the first word.
THINKING_WAIT = {"medium": 5.0, "high": 12.0}
# Less time than this left: no further attempt.
MIN_ATTEMPT = 2.0
MAX_ATTEMPTS = 3
RETRY_PAUSE = 0.3
# A whole answer, with all tool rounds, ends after this long.
TURN_BUDGET = 22.0
# Offered while Google's own list cannot be read. A model that no longer exists is skipped when it is asked.
KNOWN_MODELS = (
    "gemini-flash-latest", "gemini-flash-lite-latest", "gemini-pro-latest", "gemini-4-argon", "gemini-3.8-flash", "gemini-3.6-flash",
    "gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-3.1-pro-preview", "gemini-3.1-flash-lite",
)
NOT_FOR_TALK = ("tts", "image", "embedding", "live", "audio", "transcribe", "computer-use", "robotics", "omni", "banana")
# The fallback when the chosen model is out of budget, overloaded or gone. Google keeps these names current.
AUTO_FALLBACK = ("gemini-flash-lite-latest", "gemini-flash-latest")
_BLOCKED_REPLY = ("SAFETY", "PROHIBITED", "BLOCKLIST", "SPII", "RECITATION")
# A short answer is at most this many sentences, also when the model writes more.
MAX_SENTENCES = 6
# A line about something the server decided, without a question behind it.
LINE_SENTENCES = 3
# See the [Nachfrage] and [Ausführlich] rules in prompt.RULES.
FOLLOWUP_TAG = "[Nachfrage]"
DETAIL_TAG = "[Ausführlich]"
DOUBT_TAG = "[Unsicher]"
SILENT = "[still]"
# Written into the history for the model. It is never spoken, also when the model copies it.
DONE_MARK = "[Ausgeführte Aktionen]"
CLAIM_HINT = (
    "[System] Du hast kein Werkzeug aufgerufen, im Haus ist nichts geschehen. Rufe jetzt das passende Werkzeug auf. "
    "Gibt es keines dafür, sag in einem kurzen Satz ehrlich, dass und warum es nicht geht."
)
REPEAT_HINT = "Schon ausgeführt, das Ergebnis steht oben. Antworte jetzt mit einem gesprochenen Satz."
LANGUAGE_HINT = "[System] Das war die falsche Sprache. Sag dasselbe auf Deutsch, nur die gesprochenen Sätze."
VOICE_PREFIX = "[Antwort]"
VOICE_RULE = (
    "\nFür die Sprachausgabe: Beginne eine reine Antwort ohne Werkzeug mit [Antwort]. "
    "Danach folgen ausschließlich die gesprochenen Sätze. Brauchst du ein Werkzeug, "
    "rufe es ohne Einleitung auf. Der erste Satz ist kurz, höchstens zehn Wörter, und enthält schon die Antwort. "
    "Bei [Nachfrage] und [Unsicher], die nicht an dich gerichtet sind, gilt weiterhin [still]."
)
_DETAIL = re.compile(
    r"\b(ausführlich\w*|genauer|detailliert\w*|im detail|erklär\w*|erzähl\w* (?:mir |uns )?(?:mehr|alles|etwas über|was über)"
    r"|mehr (?:dazu|darüber|davon)|tell me more|explain|in detail)\b",
    re.IGNORECASE,
)


def wants_detail(text: str) -> bool:
    """The speaker asks for an explanation rather than a quick answer."""
    return bool(_DETAIL.search(text or ""))
REQUEST_TIMEOUT_MS = 25000
# A warm HTTPS connection saves DNS and the TLS handshake. It is kept warm for a while after the last voice turn,
# and opened again when someone says "Jarvis", while the sentence is still being spoken.
WARM_SECONDS = 45
WARM_AFTER_USE = 900.0
WARM_MIN_GAP = 20.0
# Shorter than the warm-up interval plus a margin: an idle connection is closed by Jarvis before the far end
# drops it, so no request ever goes out on a dead connection.
KEEPALIVE_SECONDS = 55
SUGGEST_TIMEOUT = 2.5
SUGGEST_ASK = (
    "Gerade sofort ausgeführt: {done}. Gibt es im Sinne von VORSCHLÄGE eine naheliegende Folgeaktion? "
    "Antworte nur mit JSON: {{\"offer\": null}} oder "
    "{{\"offer\": {{\"question\": \"eine kurze Frage in deinem Stil\", \"actions\": [{{\"device\": \"Kennung\", \"action\": \"Aktion\"}}]}}}}."
)


class BrainUnavailable(RuntimeError):
    """Gemini could not be reached or refused the key. Triggers the offline sentences."""

    def __init__(self, detail: str, status: int | None = None, block: Block | None = None, empty: bool = False):
        super().__init__(detail)
        self.status = status
        # Gemini was reached and had nothing to say. That is no lost connection.
        self.empty = empty
        # Set when the answer failed because every model is out of budget: why, and until when.
        self.block = block


class _Empty(Exception):
    """A response without a word or a tool call."""

    def __init__(self, cut: bool = False):
        super().__init__("Leere Antwort" + (" (Tokenlimit vom Nachdenken aufgebraucht)" if cut else ""))
        self.cut = cut


class _AllFailed(Exception):
    """Every request of one attempt failed: which model, and how."""

    def __init__(self, failures: list[tuple[str, BaseException]]):
        super().__init__(str(failures))
        self.failures = failures


class Brain:
    def __init__(self, house: "House"):
        self.house = house
        self.runner = ToolRunner(house)
        self.runner.search = self.search
        self._client = None
        self._client_key: str | None = None
        self._session = None
        self._models: list[str] = []
        self._models_at = 0.0
        self.models_error = ""
        self.quota = Quota()
        # A model that refused the thinking setting gets the next form: level, budget, none.
        self._thinking_style: dict[str, str] = {}
        # Questions asked while their speaker still pauses, one per conversation (early.py).
        self._early: dict[int, EarlyAnswer] = {}
        self._styles_tried: dict[str, set[str]] = {}
        # The monotonic clock starts at boot, so 0 can be a moment ago. Never used and never warmed is -inf.
        self._used_at = float("-inf")
        self._warmed_at = float("-inf")
        self.last_latency_ms: int | None = None
        self.last_error: str | None = None
        self.last_model: str | None = None

    # ------------------------------------------------------------- client
    def _load(self) -> None:
        """Read the library ahead, aside from the event loop: that alone takes half a second and more."""
        try:
            from google import genai  # noqa: F401
            from google.genai import errors, types  # noqa: F401
        except ImportError:
            log.exception("gemini library missing")

    def _genai(self):
        key = self.house.secrets.get("gemini.api_key")
        if not key:
            raise BrainUnavailable("Kein Gemini-Schlüssel hinterlegt")
        if self._client_key is not None and key != self._client_key:
            # Another key has a budget of its own.
            self.quota.reset()
        if self._client is None or key != self._client_key or (self._session is not None and self._session.closed):
            from google import genai
            from google.genai import types

            # One attempt per request: retries are decided here, within the time a spoken answer may take. The
            # library's own retry would otherwise sleep up to ten seconds after a dropped connection.
            # v1beta: since version 3 the library asks "v1", which knows neither the "-latest" names (the automatic
            # fallback) nor the previews. The list in the settings was short and the fallback did not exist.
            options = types.HttpOptions(api_version="v1beta", timeout=REQUEST_TIMEOUT_MS, retry_options=types.HttpRetryOptions(attempts=1))
            session = self._http_session()
            if session is not None:
                options.aiohttp_client = session
            self._client = genai.Client(api_key=key, http_options=options)
            self._client_key = key
        return self._client

    def _http_session(self):
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return None
        if self._session is None or self._session.closed:
            import aiohttp

            self._session = aiohttp.ClientSession(
                connector=aiohttp.TCPConnector(keepalive_timeout=KEEPALIVE_SECONDS, ttl_dns_cache=600, limit=8)
            )
            # A client bound to a closed session would fail every request.
            self._client = None
        return self._session

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()

    async def keep_warm(self) -> None:
        if self.house.secrets.has("gemini.api_key"):
            await asyncio.to_thread(self._load)
            try:
                # Building the client reads certificates and stops everything else for a third of a second. Done now,
                # not while the first person says "Jarvis".
                self._genai()
            except Exception:  # noqa: BLE001
                log.debug("gemini client not ready", exc_info=True)
        while True:
            if time.monotonic() - self._used_at < WARM_AFTER_USE:
                await self.warm()
            await asyncio.sleep(WARM_SECONDS)

    async def warm(self) -> None:
        """Open the connection to Gemini ahead of a request. Reads model details only, so it uses no budget."""
        if not self.house.secrets.has("gemini.api_key") or time.monotonic() - self._warmed_at < WARM_MIN_GAP:
            return
        self._warmed_at = time.monotonic()
        try:
            await asyncio.wait_for(self._genai().aio.models.get(model=self.model), 5)
        except Exception:  # noqa: BLE001
            log.debug("gemini warm-up failed", exc_info=True)

    def prewarm(self) -> None:
        """Someone said "Jarvis": the connection is ready by the time the sentence is transcribed."""
        self._used_at = time.monotonic()
        if time.monotonic() - self._warmed_at >= WARM_MIN_GAP and self.house.secrets.has("gemini.api_key"):
            self.house.background(self.warm(), "gemini-prewarm")

    @property
    def model(self) -> str:
        return self.house.settings.get("gemini.model")

    def fallback_model(self) -> str | None:
        """The model asked when the chosen one is out of budget, overloaded or gone. None when switched off."""
        wanted = (self.house.settings.get("gemini.fallback_model") or "auto").strip()
        primary = self.model
        if wanted == "off":
            return None
        if wanted != "auto":
            return wanted if wanted != primary else None
        light = "lite" in primary
        for name in (AUTO_FALLBACK[1], AUTO_FALLBACK[0]) if light else AUTO_FALLBACK:
            if name != primary and (not self._models or name in self._models):
                return name
        for name in self._models:
            if name != primary and "flash" in name and ("lite" not in name) == light:
                return name
        return None

    def _candidates(self) -> list[str]:
        """Models in the order they are asked, without those that are out of budget right now."""
        order = [self.model]
        fallback = self.fallback_model()
        if fallback:
            order.append(fallback)
        free = [name for name in order if self.quota.blocked(name) is None]
        # "Please try again" must mean that: an overload is over in seconds, and asking costs nothing by then.
        return free or [name for name in order if (block := self.quota.blocked(name)) is None or block.reason == "overload"]

    # ----------------------------------------------------------- thinking
    def _style(self, model: str) -> str:
        """How this model takes a thinking setting: "level" (Gemini 3), "budget" (2.5) or "none"."""
        if model in self._thinking_style:
            return self._thinking_style[model]
        match = re.match(r"gemini-(\d+)(?:\.(\d+))?", model)
        if match is None:
            # gemini-flash-latest and friends: whatever Google points them at. A refusal moves to the next form.
            return "budget" if model.startswith("gemini-") else "none"
        major, minor = int(match.group(1)), int(match.group(2) or 0)
        if major >= 3:
            return "level"
        if (major, minor) >= (2, 5):
            return "budget"
        return "none"

    def _thinking_level(self, model: str | None = None) -> str | None:
        """Thinking level exists from Gemini 3 on; Flash can go down to minimal, which keeps voice turns fast."""
        model = model or self.model
        style = self._style(model)
        if style == "none":
            return None
        flash = "flash" in model or "pro" not in model
        wanted = self.house.settings.get("brain.thinking")
        if wanted == "auto":
            wanted = "minimal" if flash else "low"
        elif flash and wanted == "low":
            # "low" still spends most of a second thinking. Voice turns stay on minimal.
            wanted = "minimal"
        if style == "level" and not flash:
            # Pro models know only low and high.
            wanted = "high" if wanted == "high" else "low"
        return wanted

    def _budget(self, model: str, level: str) -> int:
        budget = THINKING_BUDGET[level]
        if "pro" in model and "flash" not in model:
            budget = max(PRO_MIN_BUDGET, budget)
        return budget

    def _thinking(self, model: str | None = None):
        from google.genai import types

        model = model or self.model
        wanted = self._thinking_level(model)
        if wanted is None:
            return None
        if self._style(model) == "budget":
            return types.ThinkingConfig(thinking_budget=self._budget(model, wanted))
        level = {
            "minimal": types.ThinkingLevel.MINIMAL,
            "low": types.ThinkingLevel.LOW,
            "medium": types.ThinkingLevel.MEDIUM,
            "high": types.ThinkingLevel.HIGH,
        }[wanted]
        return types.ThinkingConfig(thinking_level=level)

    def _headroom(self, model: str | None = None) -> int:
        model = model or self.model
        level = self._thinking_level(model)
        if level is not None and self._style(model) == "budget":
            budget = self._budget(model, level)
            return budget + 100 if budget else 0
        return THINKING_HEADROOM[level]

    def _config(self, system: str, declarations: list[dict] | None = None, search: bool = False, long: bool = False):
        from google.genai import types

        tools = []
        if declarations:
            tools.append(types.Tool(function_declarations=[types.FunctionDeclaration(**d) for d in declarations]))
        if search:
            tools.append(types.Tool(google_search=types.GoogleSearch()))
            tools.append(types.Tool(url_context=types.UrlContext()))
        return types.GenerateContentConfig(
            system_instruction=system,
            tools=tools or None,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            thinking_config=self._thinking(),
            max_output_tokens=self.reply_tokens(long),
        )

    def tokens(self, spoken: int) -> int:
        """An output limit for this many answer tokens, plus what the thinking level may use up first."""
        return spoken + self._headroom()

    def reply_tokens(self, long: bool = False) -> int:
        return self.tokens(DETAIL_TOKENS if long else REPLY_TOKENS)

    def _for_model(self, config, model: str):
        """The same request for another model: its own thinking form and the matching headroom."""
        if model == self.model and model not in self._thinking_style:
            return config
        update: dict[str, Any] = {"thinking_config": self._thinking(model)}
        if config.max_output_tokens:
            spoken = max(1, config.max_output_tokens - self._headroom(self.model))
            update["max_output_tokens"] = spoken + self._headroom(model)
        return config.model_copy(update=update)

    # ------------------------------------------------------------ request
    async def generate(self, contents: list, config, *, output=None, grounded=False, budget: float | None = None,
                       guard=None, open_talk: bool = False, early: EarlyAnswer | None = None) -> Any:
        """One answer from Gemini, with at most a few quick attempts inside the time a spoken reply may take.

        A dropped connection, an empty or broken answer is tried once more. An exhausted budget, an overloaded or
        missing model goes to the fallback model. Nothing is tried again once part of the answer was spoken.
        guard is asked before the first streamed sentence is spoken; what it objects to is only returned.
        open_talk: nothing can be switched for this sentence, so words are spoken even without the [Antwort] mark.
        early: the same request, on its way already. The first attempt reads that one.
        """
        ahead = [early] if early is not None else []
        client = self._genai()
        started = time.monotonic()
        self._used_at = started
        stats = turn_stats.get()
        searching = any(getattr(tool, "google_search", None) is not None for tool in (getattr(config, "tools", None) or []))
        patience = THINKING_WAIT.get(self._thinking_level() or "", 0.0)
        total = (SEARCH_TIMEOUT if searching else ANSWER_TIMEOUT) + patience
        if budget is not None:
            total = max(MIN_ATTEMPT, min(total, budget))
        deadline = started + total
        per_attempt = (SEARCH_ATTEMPT if searching else ATTEMPT_TIMEOUT) + patience
        failure: BrainUnavailable | None = None
        skip: set[str] = set()
        again: set[str] = set()
        second_after = (SEARCH_SECOND if searching else SECOND_AFTER) + patience
        for _attempt in range(MAX_ATTEMPTS):
            left = deadline - time.monotonic()
            free = [name for name in self._candidates() if name not in skip]
            if not free or (failure is not None and left < MIN_ATTEMPT):
                break
            model = free[0]
            if ahead and ahead[0].model != model:
                ahead.pop().drop()
            spoken = len(output.sentences) if output is not None else 0
            attempt_started = time.monotonic()
            first = max(0.5, min(per_attempt, left))
            try:
                request = self._first_of(
                    lambda name, beat, claim: self._request(client, name, contents, config, output, grounded, beat, guard, claim, open_talk,
                                                            **({"early": ahead.pop()} if ahead and name == ahead[0].model else {})),
                    model, free[1] if len(free) > 1 else None, first, second_after, deadline)
                response, answered, failures = await (output.receive(request) if output is not None else request)
            except _AllFailed as failed:
                answered, response, failures = None, None, failed.failures
            stop = False
            for name, exc in failures:
                failure, step = self._failed(exc, name, first)
                log.info("gemini %s failed: %s", name, failure)
                if step == "stop":
                    stop = True
                    break
                if step == "retry-style":
                    continue
                if step == "same" and name not in again:
                    again.add(name)
                    continue
                skip.add(name)
                if answered is None and step == "other" and name not in again and not any(n not in skip for n in self._candidates()):
                    # No other model to ask: one more try on this one, if it is not out of budget.
                    skip.discard(name)
                    again.add(name)
            if answered is not None:
                self._succeeded(stats, attempt_started, started, answered, response, failure)
                broke = next((exc for name, exc in failures if name == model), None)
                if answered != model and (broke is None or isinstance(broke, TimeoutError)):
                    # Too slow just now: the next sentences go straight to the model that answers.
                    self.quota.overloaded(model)
                    if stats is not None:
                        stats["gemini_retry"] = f"{model} ließ auf sich warten, beantwortet von {answered}"
                return response
            self._note_call(stats, attempt_started, str(failure), model=failures[-1][0])
            if stop or (output is not None and len(output.sentences) > spoken):
                # Refused for good, or part of the answer is out already and a second attempt would repeat it.
                self.last_error = str(failure)[:200]
                raise failure from failures[-1][1]
            if len(failures) > 1 and all(isinstance(exc, TimeoutError) for _, exc in failures):
                break  # Neither answers. A third wait would only be more silence.
            if step != "retry-style" and next((n for n in self._candidates() if n not in skip), None) in again:
                if RETRY_PAUSE < deadline - time.monotonic() - MIN_ATTEMPT:
                    await asyncio.sleep(RETRY_PAUSE)
        if failure is None:
            failure = self._unavailable() or BrainUnavailable("Kein Gemini-Modell verfügbar")
            self._note_call(stats, started, str(failure))
        self.last_error = str(failure)[:200]
        raise failure

    async def _first_of(self, ask, model: str, spare: str | None, first: float, after: float,
                        deadline: float) -> tuple[Any, str, list]:
        """The answer of the model, or of the spare one, which is asked too when nothing can be spoken after a while.

        ask(name, beat, claim): beat says that the request is alive; claim is called before the first sentence is
        spoken and stops the other request. Returns the answer, who gave it, and who failed on the way.
        """
        running: dict[asyncio.Task, str] = {}
        failures: list[tuple[str, BaseException]] = []
        owner = ""

        def start(name: str, wait: float) -> None:
            def claim() -> None:
                nonlocal owner
                if owner and owner != name:
                    raise asyncio.CancelledError
                owner = name
                for task, other in running.items():
                    if other != name:
                        task.cancel()

            async def whole(beat) -> Any:
                try:
                    answer = await ask(name, beat, claim)
                except Exception as exc:
                    # Noted here: in the next step the other model may speak and stop this one, and a used-up budget
                    # would be forgotten.
                    failures.append((name, exc))
                    raise
                # A complete answer counts from this very step on. Noticed a few steps later, the other model could
                # begin to speak in between: its first sentence was heard and this answer, or its tool call, returned.
                claim()
                return answer

            running[asyncio.create_task(self._in_time(whole, wait, lambda: owner == name))] = name

        begun = time.monotonic()
        try:
            start(model, first)
            while running:
                wait = max(0.0, begun + after - time.monotonic()) if spare and not owner else None
                done, _ = await asyncio.wait(running, timeout=wait, return_when=asyncio.FIRST_COMPLETED)
                if not done:
                    if not owner and deadline - time.monotonic() >= MIN_ATTEMPT:
                        start(spare, min(first, deadline - time.monotonic()))
                    spare = None
                for task in done:
                    name = running.pop(task)
                    if task.cancelled():
                        if owner and owner != name:
                            continue
                        raise asyncio.CancelledError  # The room has moved on.
                    if (exc := task.exception()) is None:
                        return task.result(), name, failures
                    if not any(known is exc for _, known in failures):
                        failures.append((name, exc))  # Given up from outside, for lack of a word.
            raise _AllFailed(failures)
        finally:
            for task in running:
                task.cancel()
            if running:
                await asyncio.wait(running, timeout=1.0)

    @staticmethod
    async def _in_time(request, first: float, speaking=lambda: False) -> Any:
        """The request, given up when its first word takes longer than this, or when a running answer falls silent."""
        started = time.monotonic()
        idle = min(SPOKEN_IDLE, STREAM_IDLE)
        last = [0.0]  # when the latest piece of the answer came

        def beat() -> None:
            last[0] = time.monotonic()

        task = asyncio.ensure_future(request(beat))
        try:
            while True:
                if speaking():
                    until = min(last[0] + idle, started + max(first, STREAM_TOTAL))
                elif last[0]:
                    until = min(max(started + first, last[0] + STREAM_IDLE), started + max(first, STREAM_TOTAL))
                else:
                    until = started + first
                wait = until - time.monotonic()
                if wait > 0:
                    await asyncio.wait([task], timeout=min(wait, idle))
                if task.done():
                    return task.result()
                # A piece may have come, or the first sentence been spoken, while this was waiting: looked at once more.
                if time.monotonic() >= started + max(first, STREAM_TOTAL) or time.monotonic() >= (
                        last[0] + idle if speaking() else max(started + first, last[0] + STREAM_IDLE)):
                    raise asyncio.TimeoutError
        finally:
            if not task.done():
                task.cancel()
                await asyncio.wait([task], timeout=1.0)

    async def _request(self, client, model: str, contents: list, config, output, grounded: bool, beat=None, guard=None,
                       claim=None, open_talk=False, early=None) -> Any:
        config = self._for_model(config, model)
        if early is None:
            self.quota.count(model)
        if output is None:
            response = await client.aio.models.generate_content(model=model, contents=contents, config=config)
        else:
            response = await self._receive_stream(client, model, contents, config, output, grounded, beat, guard, claim, open_talk, early)
        _check(response)
        return response

    def _failed(self, exc: Exception, model: str, waited: float) -> tuple[BrainUnavailable, str]:
        """What went wrong, and what to do: "same" (try once more), "other" (fallback model) or "stop"."""
        from google.genai import errors

        if isinstance(exc, errors.APIError):
            code = int(exc.code or 0)
            detail = f"{code}: {exc.message}"[:200]
            if code == 429:
                block = self.quota.rate_limited(model, exc.details, exc.message or "")
                self._log_block(model, block)
                return BrainUnavailable(detail, 429, block), "other"
            if code == 404:
                block = self.quota.gone(model)
                self._log_block(model, block)
                return BrainUnavailable(detail, 404, block), "other"
            if code == 503:
                if self.fallback_model():
                    self.quota.overloaded(model)
                return BrainUnavailable(detail, 503), "other"
            if code in (500, 502, 504):
                return BrainUnavailable(detail, code), "same"
            if code == 400 and "thinking" in (exc.message or "").lower():
                tried = self._styles_tried.setdefault(model, set())
                tried.add(self._style(model))
                following = next((form for form in ("level", "budget", "none") if form not in tried), None)
                if following:
                    self._thinking_style[model] = following
                    log.warning("%s refused the thinking setting, using %s", model, following)
                    return BrainUnavailable(detail, 400), "retry-style"
            if code == 400 and "api key" not in (exc.message or "").lower() and self.fallback_model() not in (None, model):
                # Something in the request this model does not take. The other one may.
                return BrainUnavailable(detail, code), "other"
            return BrainUnavailable(detail, code), "stop"
        if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
            return BrainUnavailable(f"TimeoutError: {model} hat nach {waited:.0f} s nicht geantwortet"), "other"
        if isinstance(exc, _Empty):
            return BrainUnavailable(f"{exc} von {model}", empty=True), "other" if exc.cut else "same"
        if isinstance(exc, BrainUnavailable):
            if any(word in str(exc) for word in _BLOCKED_REPLY):
                return exc, "stop"
            return exc, "same"
        if isinstance(exc, OSError) or type(exc).__module__.startswith(("httpx", "aiohttp", "httpcore")):
            return BrainUnavailable(f"{type(exc).__name__}: {exc}"[:200]), "same"
        if isinstance(exc, ValueError):
            # The library could not read what came back: a broken piece of the stream.
            log.warning("gemini %s sent something unreadable", model, exc_info=exc)
            return BrainUnavailable(f"Unlesbare Antwort: {type(exc).__name__}"), "same"
        raise exc

    def _unavailable(self) -> BrainUnavailable | None:
        """Every model is out of budget or gone: the error that says why, and until when."""
        blocks = [(name, block) for name in filter(None, (self.model, self.fallback_model()))
                  if (block := self.quota.blocked(name)) is not None]
        if not blocks:
            return None
        name, block = min(blocks, key=lambda item: item[1].until)
        status = {"day": 429, "minute": 429, "gone": 404, "overload": 503}[block.reason]
        return BrainUnavailable(f"{status}: {name} gesperrt ({block.reason}) {block.detail}".strip(), status, block)

    def _log_block(self, model: str, block: Block) -> None:
        what = {"day": "Tageskontingent erschöpft", "minute": "Minutenlimit erreicht", "gone": "Modell nicht verfügbar",
                "overload": "Modell überlastet"}[block.reason]
        until = datetime.fromtimestamp(block.until, self.house.settings.tz).strftime("%H:%M")
        fallback = self.fallback_model()
        then = f", solange fragt Jarvis {fallback}" if fallback and fallback != model else ""
        self.house.events.log("ai", f"Gemini {model}: {what}", f"bis {until}{then}. {block.detail}".strip())

    def _succeeded(self, stats, attempt_started: float, started: float, model: str, response, failure) -> None:
        meta = getattr(response, "usage_metadata", None)
        self._note_call(stats, attempt_started, tokens=int(getattr(meta, "prompt_token_count", 0) or 0), model=model)
        if failure is not None and stats is not None:
            stats["gemini_retry"] = f"nach „{str(failure)[:80]}“ beantwortet von {model}"
        self.last_latency_ms = int((time.monotonic() - started) * 1000)
        self.last_error = None
        self.last_model = model
        searches = 0
        for candidate in getattr(response, "candidates", None) or []:
            grounding = getattr(candidate, "grounding_metadata", None)
            if grounding and grounding.web_search_queries:
                searches += len(grounding.web_search_queries)
        try:
            self.house.usage.record(
                input_tokens=(getattr(meta, "prompt_token_count", 0) or 0) + (getattr(meta, "tool_use_prompt_token_count", 0) or 0),
                output_tokens=(getattr(meta, "candidates_token_count", 0) or 0) + (getattr(meta, "thoughts_token_count", 0) or 0),
                searches=searches,
            )
        except sqlite3.Error as exc:  # A full disk: the answer is there, only the count for the overview is missing.
            log.error("Gemini usage not counted: %s", exc)

    def _note_call(self, stats: dict | None, started: float, error: str | None = None, tokens: int = 0,
                   model: str | None = None) -> None:
        """For the Logs page: how long this sentence waited for Gemini before the first word could be spoken."""
        if stats is None:
            return
        stats["input_tokens"] = max(int(stats.get("input_tokens") or 0), tokens)
        now = time.monotonic()
        stats["gemini_calls"] = stats.get("gemini_calls", 0) + 1
        stats["gemini_ms"] = stats.get("gemini_ms", 0.0) + (now - started) * 1000
        if not stats.get("speaking"):
            first = stats.get("first_sentence_at")
            if first is not None and first >= started:
                # A streamed answer: only the time up to its first complete sentence delays the voice.
                stats["gemini_wait_ms"] = stats.get("gemini_wait_ms", 0.0) + (first - started) * 1000
                stats["speaking"] = True
            else:
                stats["gemini_wait_ms"] = stats.get("gemini_wait_ms", 0.0) + (now - started) * 1000
        model = model or self.model
        stats["model"] = model
        stats["thinking"] = self._thinking_level(model)
        if error:
            stats["gemini_error"] = error
        else:
            stats["gemini_ok"] = True

    async def _receive_stream(self, client, model, contents, config, output, grounded, beat=None, guard=None,
                              claim=None, open_talk=False, early=None):
        from google.genai import types

        stats = turn_stats.get()
        parts = []
        pending = ""
        speak = grounded
        has_call = muted = False
        usage = grounding = finish = refused = None
        stream = early.replay() if early is not None else await client.aio.models.generate_content_stream(
            model=model, contents=contents, config=config)
        if early is not None and stats is not None:
            stats["early"] = True
        async with aclosing(stream):
            async for chunk in stream:
                output.check()
                if beat is not None:
                    beat()
                usage = chunk.usage_metadata or usage
                refused = getattr(chunk.prompt_feedback, "block_reason", None) or refused
                for candidate in (chunk.candidates or [])[:1]:
                    grounding = candidate.grounding_metadata or grounding
                    finish = candidate.finish_reason or finish
                    incoming = (candidate.content.parts or []) if candidate.content else []
                    parts.extend(incoming)  # Keep thought signatures for the next tool round.
                    has_call = has_call or any(part.function_call for part in incoming)
                    if has_call:
                        continue
                    pending += "".join(p.text for p in incoming if p.text and not p.thought)
                    if not speak and pending.lstrip().startswith(VOICE_PREFIX):
                        pending = pending.lstrip()[len(VOICE_PREFIX):].lstrip()
                        speak = True
                    elif open_talk and not speak and len(pending) > len(VOICE_PREFIX) and not pending.lstrip().startswith("["):
                        speak = True  # The model forgot the mark. Waiting for the end of the answer gains nothing.
                    if not output.sentences and pending.lstrip().casefold().startswith(SILENT):
                        muted = True
                    if not output.sentences and guard is not None and guard(pending):
                        muted = True  # Says something was done, and nothing was. The caller sorts that out.
                    if (trace := pending.find(DONE_MARK)) >= 0:
                        pending = pending[:trace]
                    if speak and not muted:
                        ready, pending = split_sentences(pending)
                        if ready and claim is not None:
                            claim()
                        for sentence in ready:
                            if stats is not None:
                                stats.setdefault("first_sentence_at", time.monotonic())
                            output.put(_without_sources(sentence))
        output.check()
        if refused and finish is None:
            raise BrainUnavailable(f"Gemini: SAFETY {getattr(refused, 'name', refused)}")
        if finish not in (types.FinishReason.STOP, types.FinishReason.MAX_TOKENS):
            raise BrainUnavailable(f"Gemini: {getattr(finish, 'name', finish) or 'Antwort ohne Abschluss'}")
        calls = [p.function_call for p in parts if p.function_call]
        if any(call.partial_args or call.will_continue for call in calls):
            raise BrainUnavailable("Unvollständiger Werkzeugaufruf")
        if calls and finish == types.FinishReason.MAX_TOKENS:
            raise BrainUnavailable("Abgeschnittener Werkzeugaufruf")
        cut_off = finish == types.FinishReason.MAX_TOKENS and bool(output.sentences)
        if speak and not has_call and not muted and not cut_off:
            # A fragment the length limit cut off is not spoken once whole sentences are out.
            if pending.strip() and claim is not None:
                claim()
            output.put(_without_sources(pending))
        return types.GenerateContentResponse(usage_metadata=usage, candidates=[types.Candidate(
            grounding_metadata=grounding, finish_reason=finish, content=types.Content(role="model", parts=parts)
        )])

    # -------------------------------------------------------------- models
    async def models(self) -> list[str]:
        if self._models and time.monotonic() - self._models_at < 3600:
            return self._models
        names: list[str] = []
        self.models_error = ""
        try:
            pager = await self._genai().aio.models.list()
            async for model in pager:
                name = (model.name or "").removeprefix("models/")
                actions = model.supported_actions or []
                if name.startswith("gemini") and ("generateContent" in actions or not actions):
                    if not any(x in name for x in NOT_FOR_TALK):
                        names.append(name)
        except BrainUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001
            log.info("model list failed: %s", exc)
            said = str(getattr(exc, "message", "") or "")
            if "API key" in said:
                self.models_error = "der API-Schlüssel wird nicht angenommen"
            elif code := getattr(exc, "code", None):
                self.models_error = f"Fehler {code}{': ' + said[:140] if said else ''}"
            else:
                self.models_error = "keine Verbindung"
        current = self.model
        if not names:
            # Not kept: with only the chosen model in the list, no fallback would be found for an hour.
            return self._models or [current]
        if current not in names:
            names.append(current)
        self._models = sorted(set(names), key=_newest_first)
        self._models_at = time.monotonic()
        return self._models

    async def test(self) -> dict:
        from google.genai import types

        response = await self.generate(
            [types.Content(role="user", parts=[types.Part.from_text(text="Antworte nur mit: bereit")])],
            types.GenerateContentConfig(thinking_config=self._thinking(), max_output_tokens=self.tokens(50)),
        )
        result = {"ok": True, "model": self.last_model or self.model, "reply": (response.text or "").strip()[:60],
                  "ms": self.last_latency_ms}
        if self.last_model and self.last_model != self.model:
            block = self.quota.blocked(self.model)
            why = {"day": "Tageskontingent erschöpft", "minute": "Minutenlimit erreicht", "gone": "nicht verfügbar",
                   "overload": "überlastet"}.get(block.reason, "") if block else "antwortet nicht"
            result["note"] = f"{self.model} {why}, geantwortet hat das Ausweichmodell {self.last_model}."
        return result

    # -------------------------------------------------------------- answer
    def system_for(self, turn: Turn, config_available: bool) -> str:
        house = self.house
        area = turn.area
        entries = house.catalog.entries(only_allowed=True)
        devices = []
        states = []
        by_uuid = {e.uuid: e for e in entries}
        children: dict[str, list] = {}
        for entry in entries:
            if entry.parent:
                children.setdefault(entry.parent, []).append(entry)
        extras = {e.uuid: house.catalog.extras(e, house.miniserver.state) for e in entries}
        legend = _shared_hints(entries, extras)
        for entry in entries:
            state = house.catalog.describe_state(entry, house.miniserver.state)
            known = legend.get(entry.type)
            extra = extras[entry.uuid]
            if known:
                extra = extra.removesuffix(known).removesuffix("; ")
            label = {
                "light": "Licht", "climate": "Klima", "shading": "Beschattung", "gate": "Tor", "alarm": "Alarm",
                "window": "Fenster", "sensor": "Sensor",
            }.get(
                entry.group, "Gerät"
            )
            flag = " (Bestätigung nötig)" if entry.critical else ""
            kind = {"direct": " [direkt]", "indirect": " [indirekt]"}.get(entry.kind, "")
            hints = [extra] if extra else []
            if entry.parent and entry.parent in by_uuid:
                hints.append(f"Lichtkreis von {by_uuid[entry.parent].short_id}")
            circuits = children.get(entry.uuid, [])
            if circuits:
                hints.append("Kreise: " + ", ".join(
                    f"{c.short_id} {c.name}" + {"direct": " [direkt]", "indirect": " [indirekt]"}.get(c.kind, "") for c in circuits
                ))
            devices.append(
                " | ".join(
                    [
                        entry.short_id,
                        entry.name,
                        entry.room or "-",
                        f"{label}/{entry.type}{kind}{flag}",
                        ", ".join(entry.aliases) or "-",
                        "siehe Art" if known is not None else ",".join(ACTIONS.get(entry.type, ())) or "-",
                        "; ".join(hints) or "-",
                    ]
                )
            )
            if state:
                state = house.miniserver.qualify_reading(state, turn.lang)
                states.append(f"{entry.short_id}: {state}")
        anrede, name, notes = house.people.address(turn.person_id)
        speaker = SpeakerInfo(anrede, name, notes) if name else None
        main = house.catalog.get(area.main_light) if area.main_light else None
        return build_system(
            persona=house.settings.get("gemini.system_prompt"),
            now=datetime.now(house.settings.tz),
            area_name=area.name,
            area_rooms=area.rooms,
            main_light=f"{main.short_id} ({main.name})" if main else None,
            speaker=speaker,
            household_notes=house.settings.get("house.notes"),
            devices=devices,
            areas=[a.name for a in house.areas.list()],
            favorites=house.cached_favorites(area),
            config_available=config_available,
            location=self.location_line(),
            default_anrede=persona.address(house.settings.get("house.default_anrede")),
            states=states,
            suggestions=house.settings.get("brain.suggestions"),
            declined=house.coordinator.declined_labels(area.id),
            zones=[f"{z.name} (Raum {z.room})" if z.room and z.room != z.name else z.name for z in house.miniserver.structure.zones()],
            conversation=turn.conversation or None,
            legend=[f"{kind}: {','.join(ACTIONS.get(kind, ())) or 'keine'} | {hint or '-'}" for kind, hint in legend.items()],
            lang=turn.lang,
        )

    def location_line(self) -> str | None:
        settings = self.house.settings
        label = settings.get("house.location")
        lat, lon = settings.get("house.lat"), settings.get("house.lon")
        if lat is None or lon is None:
            return label or None
        line = f"{label or 'ohne Adresse'} (Breite {lat:.4f}, Länge {lon:.4f})"
        tz = settings.tz
        rise, sets = sun_times(lat, lon, datetime.now(tz).date(), tz)
        if rise and sets:
            line += f"; heute Sonnenaufgang {rise:%H:%M}, Sonnenuntergang {sets:%H:%M}"
        return line

    async def answer(self, turn: Turn, history: list) -> tuple[str, list]:
        from google.genai import types

        doubtful = turn.session is not None and turn.session.doubtful
        kind = "" if turn.later else story.wanted(turn.text, _said_before(history))
        # Heard without "Jarvis", a line from the television may sound like a complaint about the story.
        if kind and not (turn.followup and kind == "changed" and not story.about_it(turn.text)):
            return await self._tell(turn, history, kind)
        output = current_output.get()
        if output is not None:
            output.limit = None if turn.detailed else MAX_SENTENCES
        early = self._take_early(turn, history) if output is not None else None
        contents, config = self._opening(turn, history, output is not None)
        text = ""
        corrected = looked_up = acted = refused = wordless = False
        asked: set[str] = set()
        deadline = time.monotonic() + TURN_BUDGET + THINKING_WAIT.get(self._thinking_level() or "", 0.0)

        def unfounded(sentence: str) -> bool:
            return not turn.done and not acted and turn.pending is None and claims_action(sentence, turn.text)

        def unspeakable(sentence: str) -> bool:
            return unfounded(sentence) or wrong_language(sentence, turn)

        turn.hold = _once(turn.hold)
        # The question plainly needs the web: the round in which the model only says so is saved.
        lookup = output is not None and needs_web(turn)
        for step in range(MAX_STEPS):
            if output:
                output.check()
            left = deadline - time.monotonic()
            if step and left < MIN_ATTEMPT:
                # The tool rounds used up the time. What the house did is still confirmed.
                log.info("answer stopped after %s rounds, no time left", step)
                text = self.house.coordinator.confirmation(turn) if turn.actions else ""
                break
            if lookup:
                text = await self._look_up(turn.text, turn, output, deadline, early)
                contents.append(types.Content(role="model", parts=[types.Part.from_text(text=text)]))
                break
            if (wordless or step + 2 >= MAX_STEPS) and config.tool_config is None:
                config = config.model_copy(update={"tool_config": types.ToolConfig(
                    function_calling_config=types.FunctionCallingConfig(mode="NONE"))})
            # Later rounds are streamed too, as long as nothing was switched: what follows an order may still correct it.
            live = output if output and not (output.sentences or turn.done or acted or refused or corrected) else None
            hold = asyncio.get_running_loop().call_later(HOLD_ANY, output.offer_hold, turn.hold) if output else None
            try:
                response = await self.generate(contents, config, output=live, budget=min(left, AFTER_ACTION) if turn.done else left,
                                               guard=unspeakable, open_talk=_plain_question(turn), early=early)
                early = None
            except BrainUnavailable as exc:
                early = None
                if not exc.empty or turn.done or parse_offline(turn.text) is not None:
                    raise
                break  # Reached, and nothing came: said as that, not as a lost connection.
            finally:
                if hold:
                    hold.cancel()
            if output:
                output.check()
            candidate = (response.candidates or [None])[0]
            if candidate is None or candidate.content is None:
                break
            contents.append(candidate.content)
            calls = response.function_calls or []
            if not calls:
                text = _whole(response, (response.text or "").strip().removeprefix(VOICE_PREFIX).strip())
                if unfounded(text) and not turn.failed_devices and not (output and output.sentences):
                    if corrected or deadline - time.monotonic() < MIN_ATTEMPT:
                        text = _not_done(turn)
                        break
                    corrected = True
                    contents.append(types.Content(role="user", parts=[types.Part.from_text(text=CLAIM_HINT)]))
                    continue
                if wrong_language(text, turn) and not corrected and not (output and output.sentences) and deadline - time.monotonic() > MIN_ATTEMPT:
                    corrected = True
                    contents.append(types.Content(role="user", parts=[types.Part.from_text(text=LANGUAGE_HINT)]))
                    continue
                break
            if output and output.sentences and not all(_reads_only(c) for c in calls):
                # A round that committed to speech may not subsequently operate the house.
                text = output.interrupted_reply(turn.lang)
                break
            looked_up = looked_up or bool(output and output.sentences)
            if (output and not output.sentences and step == 0 and len(calls) == 1 and calls[0].name == "web_search"):
                text = await self._look_up(str((calls[0].args or {}).get("query") or turn.text), turn, output, deadline)
                break
            keys = {f"{c.name} {json.dumps(c.args or {}, sort_keys=True, default=str)}" for c in calls}
            if keys <= asked or wordless:
                # The same call once more brings the same result. Every such round is a second of silence.
                if wordless or turn.done:
                    text = self.house.coordinator.confirmation(turn) if turn.actions else ""
                    break
                wordless = True
                contents.append(types.Content(role="user", parts=[
                    types.Part.from_function_response(name=c.name, response={"error": REPEAT_HINT}) for c in calls]))
                continue
            asked |= keys
            parts = []
            done_already = True
            before = len(turn.actions)
            for call in calls:
                args = dict(call.args or {})
                result = await self.runner.run(call.name, args, turn)
                done_already = done_already and settled(call.name, args, result)
                acted = acted or (not _reads_only(call) and _went_through(result))
                refused = refused or (not _reads_only(call) and not _went_through(result))
                parts.append(types.Part.from_function_response(name=call.name, response=result))
            contents.append(types.Content(role="user", parts=parts))
            if turn.pending is not None:
                # The question is asked right here. Left to another round, that round could fail, and a yes to
                # something else would then have opened the gate.
                text = " ".join(filter(None, (self._so_far(turn), turn.pending.question)))
                contents.append(types.Content(role="model", parts=[types.Part.from_text(text=text)]))
                break
            spoken = _spoken(calls, candidate)
            if (done_already and turn.pending is None and turn.final_text
                    and any(c.name in ("announce", "automation") for c in calls)):
                # "Sag Hallo zu Jakob" is the sentence itself, not a switch to confirm with "Sehr wohl". A standing
                # order is confirmed with what was stored.
                text = turn.final_text
                contents.append(types.Content(role="model", parts=[types.Part.from_text(text=text)]))
                break
            only_control = all(c.name == "control" for c in calls)
            if done_already and turn.pending is None and only_control and turn.actions:
                # The house did what was asked. Jarvis says so himself, from what was really sent; asking the
                # model again only invites it to send the same order a second time.
                text = self.house.coordinator.confirmation(turn)
                contents.append(types.Content(role="model", parts=[types.Part.from_text(text=text)]))
                break
            if only_control and turn.actions and len(turn.actions) == before and step > 0:
                # A round that sent nothing new: the model is repeating itself.
                text = self.house.coordinator.confirmation(turn)
                break
            if done_already and spoken and turn.pending is None:
                # Music, timers, notes: the model's own sentence fits, unless it claims a state nobody reported.
                text = spoken
                if turn.awaiting_state and claims_state(spoken) and turn.actions:
                    text = self.house.coordinator.confirmation(turn)
                contents.append(types.Content(role="model", parts=[types.Part.from_text(text=text)]))
                break
            if turn.final_text and len(calls) == 1 and calls[0].name == "web_search":
                text = turn.final_text
                contents.append(types.Content(role="model", parts=[types.Part.from_text(text=text)]))
                break
        if (turn.followup or doubtful) and not turn.done and turn.pending is None and (turn.followup and not text or text.lower().startswith(SILENT)):
            # Not meant for Jarvis: no answer, and nothing of it stays in the conversation.
            return "", list(history[-HISTORY_ITEMS:])
        if not turn.followup and not doubtful and not turn.pending and not turn.done and text.casefold() == SILENT:
            text = await self.speak(
                turn, history, "Du wurdest direkt angesprochen. Antworte in deiner Rolle. "
                "Es wurde keine Aktion ausgeführt. Wenn dir etwas fehlt, frag konkret nach."
            )
        text = re.sub(re.escape(SILENT), "", text.split(DONE_MARK, 1)[0], flags=re.IGNORECASE).strip()
        text = speakable(_without_sources(text))
        if output and output.sentences:
            # What was streamed is the answer. Sentences past the limit were never said and must not be said later.
            # What a look at the web or at a list brought afterwards is added once.
            more = output.remainder(text) if looked_up and not turn.pending else turn.pending.question if turn.pending else ""
            text = " ".join(filter(None, (*output.sentences, first_sentences(more, None if turn.detailed else MAX_SENTENCES))))
        elif not turn.detailed and turn.pending is None:
            text = first_sentences(text, MAX_SENTENCES)
        if not text:
            if turn.pending:
                text = turn.pending.question
            elif turn.done:
                text = turn.completed_reply()
            elif refused:
                text = _not_done(turn)
            else:
                text = persona.voiced("Verzeihung, darauf habe ich gerade keine Antwort." if turn.lang == "de"
                                      else "I'm sorry, I have no answer to that just now.")
        if turn.failed_devices and (turn.done or unfounded(text)):
            text = turn.completed_reply()
            if turn.pending:
                text += " " + turn.pending.question
        if turn.offer is not None and turn.pending is None:
            question = turn.offer.question
            if _norm(question) not in _norm(text):
                text = f"{text.rstrip()} {question}"
                if contents and getattr(contents[-1], "role", "") == "model":
                    contents[-1] = types.Content(role="model", parts=[types.Part.from_text(text=text)])
        # Keep complete exchanges across turns. Slicing the tool trace could
        # start the next request with an orphaned function response.
        remembered = text
        if turn.done:
            remembered += f"\n{DONE_MARK} " + ", ".join(turn.done)
        exchange = [
            types.Content(role="user", parts=[types.Part.from_text(text=turn.text)]),
            types.Content(role="model", parts=[types.Part.from_text(text=remembered)]),
        ]
        return text, (history + exchange)[-HISTORY_ITEMS:]

    def _opening(self, turn: Turn, history: list, spoken: bool) -> tuple[list, Any]:
        """The first request of an answer: the conversation so far, and the house with its tools."""
        from google.genai import types

        config_available = self.house.mcp.configured
        system = self.system_for(turn, config_available)
        declarations = _lean(self.runner.declarations(config_available), self.house.settings.get("brain.suggestions") != "off")
        config = self._config(system + (VOICE_RULE if spoken else ""), declarations, long=turn.detailed)
        doubtful = turn.session is not None and turn.session.doubtful
        tags = [tag for tag, on in ((FOLLOWUP_TAG, turn.followup), (DOUBT_TAG, doubtful), (DETAIL_TAG, turn.detailed)) if on]
        said = " ".join([*tags, turn.text])
        return [*_recent(history), types.Content(role="user", parts=[types.Part.from_text(text=said)])], config

    # ------------------------------------------------------------ asked while the speaker pauses
    @staticmethod
    def _early_key(turn: Turn, history: list) -> tuple:
        """What makes two requests the same question. The states of the house may be half a second older."""
        return (same_words(turn.text), turn.area.id, turn.lang, turn.person_id, turn.detailed, turn.conversation, turn.followup,
                bool(turn.session.doubtful), len(history), id(history[-1]) if history else 0)

    def ask_early(self, turn: Turn, history: list, voice=None) -> bool:
        """Send a plain question on its way. voice(sentence) is told the first sentence, so its sound can be made."""
        waiting = self._early.get(id(turn.session))
        if waiting is not None and waiting.key == self._early_key(turn, history):
            return True  # The second look only added a question mark.
        self.drop_early(turn.session)
        if not _plain_question(turn) or turn.later or story.wanted(turn.text, _said_before(history)):
            return False
        model = next(iter(self._candidates()), None)
        if model is None:
            return False
        search = needs_web(turn)
        contents, config = self._search_request(turn.text, turn, True) if search else self._opening(turn, history, True)
        config = self._for_model(config, model)
        client = self._genai()
        said, told = "", False

        def seen(chunk) -> None:
            nonlocal said, told
            for part in (chunk.candidates[0].content.parts or []) if chunk.candidates and chunk.candidates[0].content else []:
                said += part.text if part.text and not part.thought else ""
            ready, _ = split_sentences(said.lstrip().removeprefix(VOICE_PREFIX).lstrip())
            if ready and not told and not said.lstrip().casefold().startswith(SILENT):
                told = True
                voice(speakable(_without_sources(ready[0])))

        self.quota.count(model)
        self._early[id(turn.session)] = EarlyAnswer(
            self._early_key(turn, history), model,
            lambda: client.aio.models.generate_content_stream(model=model, contents=contents, config=config), seen if voice else None)
        return True

    def drop_early(self, session) -> None:
        if (early := self._early.pop(id(session), None)) is not None:
            early.drop()

    def _take_early(self, turn: Turn, history: list) -> EarlyAnswer | None:
        early = self._early.pop(id(turn.session), None)
        if early is None:
            return None
        if early.key != self._early_key(turn, history) or turn.later:
            early.drop()
            return None
        return early

    async def _tell(self, turn: Turn, history: list, kind: str) -> tuple[str, list]:
        """A story: its own narrator, without the house, its tools and the wit of the persona. See story.py."""
        from google.genai import types

        output = current_output.get()
        said = types.Content(role="user", parts=[types.Part.from_text(text=turn.text)])
        before = _said_before(history)
        if kind == "onward":
            contents = [*_recent(history), said]
        else:
            # The wishes from before count, the text of the last story would only pull the new one in its direction.
            contents = [types.Content(role="user", parts=[types.Part.from_text(text=story.request(turn.text, before))])]
        noted = story.notes(self.house.household.note_lines(turn))
        config = self._config(story.instruction(turn, kind, noted, before), long=True)
        timer = None
        if output is not None:
            output.limit = None
            timer = asyncio.get_running_loop().call_later(HOLD_ANY, output.offer_hold, _once(turn.hold))
        try:
            # Nothing can be switched here, so every sentence may be spoken as it comes.
            response = await self.generate(contents, config, output=output, grounded=True)
        finally:
            if timer is not None:
                timer.cancel()
        text = speakable(_whole(response, (response.text or "").strip()))
        if output is not None and output.sentences:
            text = " ".join(output.sentences)
        return text, (history + [said, types.Content(role="model", parts=[types.Part.from_text(text=text)])])[-HISTORY_ITEMS:]

    async def _look_up(self, query: str, turn: Turn, output, deadline: float, early=None) -> str:
        """A web search whose sentences are spoken as they come."""
        timer = asyncio.get_running_loop().call_later(HOLD_AFTER, output.offer_hold, turn.hold)
        try:
            return await self._search(query, turn, output, budget=max(MIN_ATTEMPT, deadline - time.monotonic()), early=early)
        finally:
            timer.cancel()

    def _so_far(self, turn: Turn) -> str:
        """What happened before a question is asked: what was switched, what did not answer, what was found out."""
        if turn.failed_devices:
            return turn.completed_reply()
        if turn.actions:
            return self.house.coordinator.confirmation(turn)
        return turn.final_text or (turn.completed_reply() if turn.done else "")

    async def scene_reaction(self, turn: Turn, hint: str) -> str:
        """Interpret an unfamiliar reply without offering tools to the model."""
        from google.genai import types

        system = (
            "Ein bereits beauftragter Szenenwechsel wartet auf eine Reaktion auf einen Hinweis. "
            "Ordne nur die letzte Nutzeräußerung ein. ack: Der Sprecher nimmt den Hinweis eindeutig "
            "zur Kenntnis oder möchte die Szene ausdrücklich fortsetzen. cancel: Auftrag verwerfen. "
            "pause: ausdrücklich warten. question: eine Frage. unclear: unsicher, anderer Auftrag, "
            "Verneinung ohne eindeutigen Bezug oder gemischte Absichten. Eine bloße Vermutung genügt nie für ack."
        )
        config = self._config(system)
        config.response_mime_type = "text/x.enum"
        config.response_schema = {"type": "STRING", "enum": ["ack", "cancel", "pause", "question", "unclear"]}
        message = f"{turn.conversation}\nHinweis: {hint}\nNutzeräußerung: {turn.text}"
        reply = await self.generate([types.Content(role="user", parts=[types.Part.from_text(text=message)])], config)
        return (reply.text or "").strip()

    async def speak(self, turn: Turn, history: list, instruction: str) -> str:
        """One spoken sentence for a decision the server already made. No tools, so nothing runs twice."""
        from google.genai import types

        config = self._config(self.system_for(turn, False), long=False)
        contents = _recent(history)
        said = "\n\n".join(part for part in (instruction, turn.text) if part)
        contents.append(types.Content(role="user", parts=[types.Part.from_text(text=said)]))
        response = await self.generate(contents, config)
        return first_sentences(speakable(_whole(response, (response.text or "").strip().strip("„“\""))), LINE_SENTENCES)

    async def due_sentence(self, timer: dict, anrede: str | None) -> str:
        """One spoken sentence for a due timer or reminder, in the configured personality."""
        from google.genai import types

        lang = "English" if timer.get("lang") == "en" else "Deutsch"
        what = "Erinnerung" if timer.get("kind") == "reminder" else "Timer"
        prompt = (
            f"Ein {what} ist jetzt fällig. Name: {timer.get('label') or '-'}. "
            f"Anlass in den Worten der Person: „{timer.get('text') or '-'}“. "
            f"Sag das in genau einem kurzen, natürlichen Satz auf {lang}, in deinem Stil"
            + (f", mit der Anrede „{anrede}“" if anrede else ", ohne Anrede")
            + ". Nur der Satz, ohne Anführungszeichen."
        )
        config = types.GenerateContentConfig(
            system_instruction=self.house.settings.get("gemini.system_prompt"),
            thinking_config=self._thinking(),
            max_output_tokens=self.tokens(120),
        )
        response = await self.generate([types.Content(role="user", parts=[types.Part.from_text(text=prompt)])], config)
        return first_sentences(speakable(_whole(response, (response.text or "").strip().strip("„“\""))), 2)

    async def suggest(self, turn: Turn):
        """After an instant command: one fitting follow-up as an offer, or None. Never blocks the answer."""
        from google.genai import types

        turn_stats.set(None)  # A background suggestion is not part of the sentence's waiting time.
        if self.house.settings.get("brain.suggestions") == "off" or not turn.done:
            return None
        config = types.GenerateContentConfig(
            system_instruction=self.system_for(turn, False),
            response_mime_type="application/json",
            thinking_config=self._thinking(),
            max_output_tokens=self.tokens(300),
        )
        prompt = SUGGEST_ASK.format(done="; ".join(turn.done))
        try:
            response = await asyncio.wait_for(
                self.generate([types.Content(role="user", parts=[types.Part.from_text(text=prompt)])], config),
                timeout=SUGGEST_TIMEOUT,
            )
            data = json.loads(response.text or "{}")
        except Exception:  # noqa: BLE001
            log.debug("no suggestion", exc_info=True)
            return None
        return self.runner.offer(data.get("offer") if isinstance(data, dict) else None, turn)

    async def search(self, query: str, turn: Turn) -> str:
        task = asyncio.create_task(self._search(query, turn))
        try:
            return await asyncio.wait_for(asyncio.shield(task), HOLD_AFTER)
        except asyncio.TimeoutError:
            if turn.hold is not None:
                try:
                    await turn.hold()
                except Exception:  # noqa: BLE001
                    log.debug("hold line failed", exc_info=True)
            return await task

    async def _search(self, query: str, turn: Turn, output=None, budget: float | None = None, early=None) -> str:
        from google.genai import types

        contents, config = self._search_request(query, turn, output is not None)
        if turn_stats.get() is not None:
            turn_stats.get()["search"] = True
        try:
            response = (await self.generate(contents, config, output=output, grounded=True, budget=budget, early=early) if output
                        else await self.generate(contents, config))
        except BrainUnavailable as exc:
            if not exc.empty:
                raise
            response = types.GenerateContentResponse()
        turn.search_sources = _source_titles(response)
        answer = speakable(_without_sources(_whole(response, (response.text or "").strip())))
        if not turn.detailed and not output:
            answer = first_sentences(answer, MAX_SENTENCES)
        return answer or (
            "Dazu finde ich leider nichts." if turn.lang == "de" else "I'm afraid I found nothing on that.")

    def _search_request(self, query: str, turn: Turn, spoken: bool) -> tuple[list, Any]:
        from google.genai import types

        lang = "Deutsch" if turn.lang == "de" else "English"
        length = (
            "in etwa zehn gesprochenen Sätzen, verständlich und anschaulich wie ein guter Erklärer, "
            "mit dem Wichtigsten zuerst"
            if turn.detailed
            else "in so vielen gesprochenen Sätzen wie nötig, höchstens sechs, die Antwort im ersten"
            + (", der höchstens zehn Wörter hat" if spoken else "")
        )
        system = (
            self.house.settings.get("gemini.system_prompt")
            + f"\nBeantworte die Frage mit der Google-Suche, auf {lang}, {length}. "
            "Keine Aufzählungen und kein Markdown. Lies keine URL vor. Nenne eine Quelle nur, wenn danach gefragt wird, "
            "und nur eine, die diese Suche wirklich geliefert hat. Jetzt ist "
            + datetime.now(self.house.settings.tz).strftime("%d.%m.%Y %H:%M")
            + "."
        )
        where = self.location_line()
        if where:
            system += f" Das Haus steht hier: {where}. Fragen ohne Ort (Wetter, Öffnungszeiten, Verkehr) beziehen sich darauf."
        contents = [types.Content(role="user", parts=[types.Part.from_text(text=query)])]
        return contents, self._config(system, search=True, long=turn.detailed)


# "[1, 2]", "[cite: 3]" and a bare "Quelle: https://...": footnotes are nothing to listen to.
_FOOTNOTE = re.compile(r"\s*\[(?:cite:\s*)?\d+(?:\s*,\s*\d+)*\]|^\W*(?:Quellen?|Sources?):\s*(?:https?://|www\.)\S+\s*$", re.I | re.M)


def _without_sources(text: str) -> str:
    return _FOOTNOTE.sub("", text or "").strip()


def _shared_hints(entries: list, extras: dict[str, str]) -> dict[str, str]:
    """What is true for every device of a kind, said once: a house with twenty blinds repeated it twenty times."""
    kinds: dict[str, list[str]] = {}
    for entry in entries:
        kinds.setdefault(entry.type, []).append(TYPE_HINTS.get(entry.type, "") if extras[entry.uuid].endswith(TYPE_HINTS.get(entry.type, "")) else "")
    return {kind: hints[0] for kind, hints in kinds.items() if len(hints) > 1 and len(set(hints)) == 1}


def _once(callback):
    """One "Einen Moment" per sentence, also when a slow first round is followed by a slow search."""
    if callback is None:
        return None
    said = False

    async def hold() -> None:
        nonlocal said
        if not said:
            said = True
            await callback()

    return hold


def _lean(declarations: list[dict], offers: bool) -> list[dict]:
    """The tools without what this house or this request has no use for. They go along with every single question."""
    lean = []
    for declaration in declarations:
        schema = declaration["parameters_json_schema"]
        if "offer" in schema["properties"]:
            properties = dict(schema["properties"])
            offer = properties.pop("offer")
            if offers:
                # The list of all actions stands in control already, and an offer is checked against it anyway.
                action = {"type": "string", "description": "wie bei actions"}
                item = offer["properties"]["actions"]["items"]
                item = {**item, "properties": {**item["properties"], "action": action}}
                properties["offer"] = {**offer, "properties": {**offer["properties"], "actions": {"type": "array", "items": item}}}
            declaration = {**declaration, "parameters_json_schema": {**schema, "properties": properties}}
        lean.append(declaration)
    return lean


# "Wer", "wie weit", "erklär mir": a question for knowledge. An order hidden in one is caught by _ORDERED.
_KNOWLEDGE = re.compile(r"^\W*(?:(?:und|aber|jarvis|friday|sag mal),? )*(?:was|wer|wen|wem|wessen|wie|wann|warum|wieso|weshalb|woher|wohin|wo|"
                        r"welche\w*|erklär\w*|erzähl\w*)\b", re.I)


def _plain_question(turn: Turn) -> bool:
    return not turn.followup and bool(_KNOWLEDGE.search(turn.text)) and not _ORDERED.search(turn.text)


_FRESH = re.compile(
    r"\bwetter(?:bericht|vorhersage|aussichten)?\b|\bregenschirm\b|\b(?:regnet|schneit|gewittert) es\b|\bes (?:morgen|heute|am \w+) (?:\w+ )?(?:regnen|schneien)\b|"
    r"\b(?:aktuelle\w*|neueste\w*|heutige\w*|letzte\w*) (?:nachrichten|schlagzeilen|meldungen)\b|\bgibt es (?:heute )?neues (?:von|vom|zu|zum|zur|über|aus|bei|beim|in)\b|"
    r"\b(?:aktienkurs|börsenkurs|bitcoin|bundesliga|spielstand|öffnungszeiten|spritpreis\w*|verkehrslage)\b", re.I)
_ON_THE_WEB = re.compile(r"\b(?:im internet|im netz|online|bei google)\b.*\bnach (?!dem\b)\w+|^\W*(?:bitte )?googl?el?e? (?:bitte |mal |doch )*(?!das\b|es\b|danach\b|mal\b)\w+ \w+", re.I)
# Only a sentence that stands on its own. Everything else needs the conversation, the house or a condition.
_NOT_ALONE = re.compile(
    r"^\W*(?:und|aber|oder|dann)\b|\b(?:dort|dazu|davon|darüber|danach|damit|er|ihn|ihm|ihr|deren|dessen|diese\w*|wenn|falls|sobald|ob|"
    r"zuhause|hause|haus|draußen|drinnen|bei uns|fenster|dachfenster|rollos?|rollläden|jalousien?|markise|licht|lampe\w*|tor|garage\w*|tür\w*|heizung|liste|einkaufsliste|"
    r"mein\w*|unser\w*|musik|radio|timer|wecker)\b", re.I)


def needs_web(turn: Turn) -> bool:
    """The sentence itself says that it needs the web: the weather to come, the news, "such im Internet nach ..."."""
    said = turn.text
    if turn.lang != "de" or turn.followup or turn.later or turn.session is not None and turn.session.affair is not None or _NOT_ALONE.search(said):
        return False
    return bool(_ON_THE_WEB.search(said) or (_FRESH.search(said) and not _ORDERED.search(said)))


_ENGLISH = re.compile(r"\b(?:the|and|is|are|of|to|for|with|that|this|it|you|your|about|has|have|from|by|i'm|i|sir)\b", re.I)
_GERMAN = re.compile(r"\b(?:der|die|das|und|ist|sind|nicht|kein\w*|ein\w*|etwa|im|am|mit|von|vom|für|zu|zum|zur|den|dem|des|es|sie|ich|auf|aus|bei|wird|hat|haben)\b", re.I)
_OTHER_TONGUE = re.compile(r"englisch|übersetz|\bauf \w+isch\b|\bheißt\b|\bwörtlich|\btitel\b|\bsong|\blied|\bzitat|\bzitier", re.I)


def wrong_language(text: str, turn: Turn) -> bool:
    """English words for a German question, which the German voice would read out as gibberish."""
    if turn.lang != "de" or _OTHER_TONGUE.search(turn.text) or _GERMAN.search(text or ""):
        return False
    return len({word.lower() for word in _ENGLISH.findall(text or "") if word.lower() != "sir"}) >= 2


_STATE_CLAIM = re.compile(
    r"\b(?:ist|sind|steht|stehen|brennt|brennen|leuchtet|leuchten|läuft|laufen|bleibt|bleiben|wurde|wurden|habe|hab|haben|"
    r"erledigt|geschehen|gemacht|fertig|is|are|was|were|done|has|have)\b|"
    r"\b\w*(?:geschaltet|gedimmt|gestellt|gefahren|geschlossen|geöffnet|gestartet|gestoppt|aktiviert|eingestellt)\b",
    re.IGNORECASE,
)


def claims_state(text: str) -> bool:
    """ "Das Licht ist an", "Gedimmt auf 30 Prozent": says the house already is in the wanted state."""
    return bool(_STATE_CLAIM.search(text or ""))


# "Ich schalte das Licht aus", "Sehr wohl, Sir.": words that fit only when a tool has run.
_LEAD = (r"(?:sehr wohl|sehr gern[e]?|gern[e]?|natürlich|selbstverständlich|wird gemacht|in ordnung|okay|ok|jawohl|ja|erledigt|"
         r"alles klar|wie sie wünschen|geht klar|mach ich|bin dran|schon dabei|klar|verstanden|sorry)(?:[,]? (?:sir|ma'am|madam|boss))?[.,!:]*\s*")
_ACTION_CLAIM = re.compile(
    rf"^\s*(?:\[antwort\]\s*)?(?:{_LEAD})*(?:und )?(?:ich|dann) (?:(?:ich )?(?:schalte|dimme|öffne|schließe|aktiviere|deaktiviere|starte|pausiere|"
    r"stoppe|notiere|speichere|fahre|lösche|benenne)\b|(?:stelle|setze) (?!mir|mich|voraus|mal voraus)|merke mir\b|füge\b.*\bhinzu\b|"
    r"richte\b.*\bein\b|spiele\b(?!.*\bgern))", re.I)
_BARE_LEAD = re.compile(rf"^\s*(?:\[antwort\]\s*)?(?:sehr wohl|wird gemacht|erledigt|jawohl|geht klar|mach ich|bin dran|schon dabei)(?:[,]? (?:sir|ma'am|madam|boss))?[.!]*\s*$", re.I)
_PAST_CLAIM = re.compile(
    rf"^\s*(?:\[antwort\]\s*)?(?:{_LEAD})*ich habe\b.*\b(?:(?:ein|aus|um)?geschaltet|gedimmt|geöffnet|geschlossen|(?:ein)?gestellt|gestartet|"
    r"hinzugefügt|notiert|gemerkt|gespeichert|eingerichtet|gelöscht)\b", re.I)
_ASKED = re.compile(r"\?\s*$|^\W*(?:(?:und|aber|jarvis|friday),? )*(?:hast|hat|haben|ist|sind|war|waren|was|wer|wie|wann|warum|wieso|weshalb|welche\w*|"
                    r"wo|wurde\w*|kannst|könntest|bist|gibt|erzähl\w*|erklär\w*)\b", re.I)


_ORDERED = re.compile(r"\b(?:mach|schalt|stell|dreh|fahr|öffn|schließ|spiel|start|stopp|dimm|setz|bring|sorg|aktivier|deaktivier|lösch|merk|"
                      r"notier|trag|erinner|weck)\w*|\b(?:turn|switch|set|open|close|play|start|stop|remind)\b", re.I)


def claims_action(text: str, asked: str = "") -> bool:
    """The answer says that something is being switched, stored or started."""
    text = text or ""
    if _PAST_CLAIM.search(text):
        # "Hast du das Licht ausgeschaltet?" is about earlier, and may be answered like this.
        return not _ASKED.search(asked)
    # "Sehr wohl, Sir." also answers "Danke, das war alles". After an order it says that the order was carried out.
    return bool(_ACTION_CLAIM.search(text) or (_BARE_LEAD.search(text) and _ORDERED.search(asked)))


def _not_done(turn: Turn) -> str:
    return persona.voiced("Verzeihung, das habe ich nicht ausgeführt. Nennen Sie mir bitte das Gerät und was damit geschehen soll." if turn.lang == "de"
                          else "My apologies, I have not done that. Please name the device and what it should do.")


def _reads_only(call: Any) -> bool:
    """This call only looks something up. It may still run when the answer has begun."""
    return reads_only(call.name, call.args)


def _went_through(result: dict) -> bool:
    results = result.get("results")
    return any(item.get("ok") for item in results) if isinstance(results, list) else "error" not in result


def _said_before(history: list) -> tuple[str, ...]:
    """What people said earlier in this conversation, oldest first."""
    return tuple(part.text for item in history if getattr(item, "role", "") == "user"
                 for part in (item.parts or [])[:1] if getattr(part, "text", None))


def _recent(history: list) -> list:
    """The latest exchanges, starting with what a person said: Gemini refuses a conversation that starts with itself."""
    recent = list(history[-HISTORY_ITEMS:])
    while recent and getattr(recent[0], "role", "user") == "model":
        recent.pop(0)
    return recent


def _check(response: Any) -> None:
    """A response with neither words nor a tool call is no answer, and neither is one the model broke off."""
    candidates = getattr(response, "candidates", None) or []
    if not candidates:
        feedback = getattr(response, "prompt_feedback", None)
        reason = getattr(feedback, "block_reason", None) if feedback is not None else None
        if reason:
            raise BrainUnavailable(f"Gemini: SAFETY {getattr(reason, 'name', reason)}")
        raise _Empty()
    candidate = candidates[0]
    finish = getattr(candidate, "finish_reason", None)
    name = getattr(finish, "name", None) or str(finish or "")
    parts = getattr(getattr(candidate, "content", None), "parts", None) or []
    useful = any(getattr(part, "function_call", None) or (getattr(part, "text", None) and not getattr(part, "thought", False))
                 for part in parts)
    if useful:
        return
    if name and name not in ("STOP", "MAX_TOKENS", "FINISH_REASON_UNSPECIFIED"):
        raise BrainUnavailable(f"Gemini: {name}")
    raise _Empty(cut=name == "MAX_TOKENS")


def _whole(response: Any, text: str) -> str:
    """Drop a last sentence that the length limit cut off. A reply of one cut sentence stays as it is."""
    from google.genai import types

    candidate = (getattr(response, "candidates", None) or [None])[0]
    if candidate is None or getattr(candidate, "finish_reason", None) != types.FinishReason.MAX_TOKENS:
        return text
    ready, _rest = split_sentences(text + " ")
    return " ".join(ready) if ready else text


def _spoken(calls: list, candidate: Any) -> str:
    """The confirmation the model already wrote: reply fields of the calls, else plain text parts."""
    replies: list[str] = []
    for call in calls:
        reply = str((call.args or {}).get("reply") or "").strip()
        if reply and reply not in replies:
            replies.append(reply)
    if replies:
        return " ".join(replies)
    parts = getattr(candidate.content, "parts", None) or []
    return " ".join(p.text.strip() for p in parts if getattr(p, "text", None) and not getattr(p, "thought", False)).strip()


def _source_titles(response) -> list[str]:
    titles: list[str] = []
    for candidate in getattr(response, "candidates", None) or []:
        meta = getattr(candidate, "grounding_metadata", None)
        for chunk in getattr(meta, "grounding_chunks", None) or []:
            web = getattr(chunk, "web", None)
            title = getattr(web, "title", None) if web is not None else None
            if title and title not in titles:
                titles.append(title)
    return titles[:5]


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9äöüß]+", " ", (text or "").lower()).strip()


def _newest_first(name: str) -> tuple:
    """The names that follow Google by themselves first, then the newest version, Flash before Pro."""
    version = re.match(r"gemini-(\d+)(?:\.(\d+))?", name)
    number = (int(version[1]), int(version[2] or 0)) if version else (0, 0)
    return (not name.endswith("-latest"), -number[0], -number[1], "flash" not in name, name)
