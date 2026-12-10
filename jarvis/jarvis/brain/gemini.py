"""Gemini as the interpreter of free sentences. Text in, tool calls and a short reply out."""

from __future__ import annotations

import asyncio
from contextlib import aclosing
import logging
import re
import time
from datetime import datetime
from typing import TYPE_CHECKING, Any

from ..voice.sentence_output import current_output, first_sentences, speakable, split_sentences
from ..voice.timing import turn_stats
from ..location import sun_times
from ..settings import ANREDE_LABELS
from ..loxone.catalog import ACTIONS
from .prompt import SpeakerInfo, build_system
from .tools import ToolRunner, Turn, settled

if TYPE_CHECKING:
    from ..house import House

log = logging.getLogger(__name__)

MAX_STEPS = 6
# Spoken answers are short. Thinking tokens count against the same limit, so each level gets its own headroom;
# without it a higher "Nachdenken" setting or a Pro model can use up the budget before the first spoken word.
REPLY_TOKENS = 220
DETAIL_TOKENS = 2048
THINKING_HEADROOM = {None: 0, "minimal": 160, "low": 900, "medium": 2500, "high": 6000}
HISTORY_ITEMS = 6
# A web search that is still running after this long gets one short spoken line first.
HOLD_AFTER = 1.0
# Any answer still silent after this long gets "Einen Moment" first, so the wait is not mistaken for a failure.
HOLD_ANY = 2.5
# Longest wait for one request. A web search may take longer than a plain answer.
ANSWER_TIMEOUT = 12.0
SEARCH_TIMEOUT = 25.0
# A short answer is at most this many sentences, also when the model writes more.
MAX_SENTENCES = 3
# See the [Nachfrage] and [Ausführlich] rules in prompt.RULES.
FOLLOWUP_TAG = "[Nachfrage]"
DETAIL_TAG = "[Ausführlich]"
SILENT = "[still]"
VOICE_PREFIX = "[Antwort]"
VOICE_RULE = (
    "\nFür die Sprachausgabe: Beginne eine reine Antwort ohne Werkzeug mit [Antwort]. "
    "Danach folgen ausschließlich die gesprochenen Sätze. Brauchst du ein Werkzeug, "
    "rufe es ohne Einleitung auf. Bei einer nicht an dich gerichteten Nachfrage gilt weiterhin [still]."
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
# A warm HTTPS connection saves DNS and the TLS handshake on every sentence after a pause.
WARM_SECONDS = 45
KEEPALIVE_SECONDS = 300
SUGGEST_TIMEOUT = 2.5
SUGGEST_ASK = (
    "Gerade sofort ausgeführt: {done}. Gibt es im Sinne von VORSCHLÄGE eine naheliegende Folgeaktion? "
    "Antworte nur mit JSON: {{\"offer\": null}} oder "
    "{{\"offer\": {{\"question\": \"eine kurze Frage in deinem Stil\", \"actions\": [{{\"device\": \"Kennung\", \"action\": \"Aktion\"}}]}}}}."
)


class BrainUnavailable(RuntimeError):
    """Gemini could not be reached or refused the key. Triggers the offline sentences."""

    def __init__(self, detail: str, status: int | None = None):
        super().__init__(detail)
        self.status = status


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
        self.last_latency_ms: int | None = None
        self.last_error: str | None = None

    # ------------------------------------------------------------- client
    def _genai(self):
        key = self.house.secrets.get("gemini.api_key")
        if not key:
            raise BrainUnavailable("Kein Gemini-Schlüssel hinterlegt")
        if self._client is None or key != self._client_key:
            from google import genai
            from google.genai import types

            options = types.HttpOptions(timeout=REQUEST_TIMEOUT_MS)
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
        return self._session

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()

    async def keep_warm(self) -> None:
        while True:
            if self.house.secrets.has("gemini.api_key"):
                try:
                    await self._genai().aio.models.get(model=self.model)
                except Exception:  # noqa: BLE001
                    log.debug("gemini warm-up failed", exc_info=True)
            await asyncio.sleep(WARM_SECONDS)

    @property
    def model(self) -> str:
        return self.house.settings.get("gemini.model")

    def _thinking_level(self) -> str | None:
        """Thinking level exists from Gemini 3 on; Flash can go down to minimal, which keeps voice turns fast."""
        match = re.match(r"gemini-(\d+)", self.model)
        if not match or int(match.group(1)) < 3:
            return None
        flash = "flash" in self.model
        wanted = self.house.settings.get("brain.thinking")
        if wanted == "auto":
            wanted = "minimal" if flash else "low"
        elif flash and wanted == "low":
            # "low" still spends most of a second thinking. Voice turns stay on minimal.
            wanted = "minimal"
        if not flash:
            # Pro models know only low and high.
            wanted = "high" if wanted == "high" else "low"
        return wanted

    def _thinking(self):
        from google.genai import types

        wanted = self._thinking_level()
        if wanted is None:
            return None
        level = {
            "minimal": types.ThinkingLevel.MINIMAL,
            "low": types.ThinkingLevel.LOW,
            "medium": types.ThinkingLevel.MEDIUM,
            "high": types.ThinkingLevel.HIGH,
        }[wanted]
        return types.ThinkingConfig(thinking_level=level)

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
        return spoken + THINKING_HEADROOM[self._thinking_level()]

    def reply_tokens(self, long: bool = False) -> int:
        return self.tokens(DETAIL_TOKENS if long else REPLY_TOKENS)

    async def generate(self, contents: list, config, *, output=None, grounded=False) -> Any:
        from google.genai import errors

        client = self._genai()
        started = time.monotonic()
        stats = turn_stats.get()
        searching = any(getattr(tool, "google_search", None) is not None for tool in (getattr(config, "tools", None) or []))
        limit = SEARCH_TIMEOUT if searching else ANSWER_TIMEOUT
        try:
            if output is None:
                response = await asyncio.wait_for(
                    client.aio.models.generate_content(model=self.model, contents=contents, config=config), limit)
            else:
                response = await asyncio.wait_for(
                    output.receive(self._receive_stream(client, contents, config, output, grounded)), limit)
        except errors.APIError as exc:
            self.last_error = f"{exc.code}: {exc.message}"[:200]
            self._note_call(stats, started, self.last_error)
            raise BrainUnavailable(self.last_error, exc.code) from exc
        except (asyncio.TimeoutError, OSError) as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"[:200]
            self._note_call(stats, started, self.last_error)
            raise BrainUnavailable(self.last_error) from exc
        except Exception as exc:  # noqa: BLE001  httpx and transport errors
            if type(exc).__module__.startswith(("httpx", "aiohttp", "httpcore")):
                self.last_error = f"{type(exc).__name__}: {exc}"[:200]
                self._note_call(stats, started, self.last_error)
                raise BrainUnavailable(self.last_error) from exc
            raise
        meta = getattr(response, "usage_metadata", None)
        self._note_call(stats, started, tokens=int(getattr(meta, "prompt_token_count", 0) or 0))
        self.last_latency_ms = int((time.monotonic() - started) * 1000)
        self.last_error = None
        usage = getattr(response, "usage_metadata", None)
        searches = 0
        for candidate in getattr(response, "candidates", None) or []:
            meta = getattr(candidate, "grounding_metadata", None)
            if meta and meta.web_search_queries:
                searches += len(meta.web_search_queries)
        self.house.usage.record(
            input_tokens=(getattr(usage, "prompt_token_count", 0) or 0) + (getattr(usage, "tool_use_prompt_token_count", 0) or 0),
            output_tokens=(getattr(usage, "candidates_token_count", 0) or 0) + (getattr(usage, "thoughts_token_count", 0) or 0),
            searches=searches,
        )
        return response

    def _note_call(self, stats: dict | None, started: float, error: str | None = None, tokens: int = 0) -> None:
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
        stats["model"] = self.model
        stats["thinking"] = self._thinking_level()
        if error:
            stats["gemini_error"] = error
        else:
            stats["gemini_ok"] = True

    async def _receive_stream(self, client, contents, config, output, grounded):
        from google.genai import types

        stats = turn_stats.get()
        parts = []
        pending = ""
        speak = grounded
        has_call = muted = False
        usage = grounding = finish = None
        stream = await client.aio.models.generate_content_stream(model=self.model, contents=contents, config=config)
        async with aclosing(stream):
            async for chunk in stream:
                output.check()
                usage = chunk.usage_metadata or usage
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
                    if not output.sentences and pending.lstrip().casefold().startswith(SILENT):
                        muted = True
                    if speak and not muted:
                        ready, pending = split_sentences(pending)
                        for sentence in ready:
                            if stats is not None:
                                stats.setdefault("first_sentence_at", time.monotonic())
                            output.put(sentence)
        output.check()
        if finish not in (types.FinishReason.STOP, types.FinishReason.MAX_TOKENS):
            raise BrainUnavailable(f"Gemini: {finish}")
        calls = [p.function_call for p in parts if p.function_call]
        if any(call.partial_args or call.will_continue for call in calls):
            raise BrainUnavailable("Unvollständiger Werkzeugaufruf")
        if calls and finish == types.FinishReason.MAX_TOKENS:
            raise BrainUnavailable("Abgeschnittener Werkzeugaufruf")
        cut_off = finish == types.FinishReason.MAX_TOKENS and bool(output.sentences)
        if speak and not has_call and not muted and not cut_off:
            # A fragment the length limit cut off is not spoken once whole sentences are out.
            output.put(pending.strip())
        return types.GenerateContentResponse(usage_metadata=usage, candidates=[types.Candidate(
            grounding_metadata=grounding, finish_reason=finish, content=types.Content(role="model", parts=parts)
        )])

    # -------------------------------------------------------------- models
    async def models(self) -> list[str]:
        if self._models and time.monotonic() - self._models_at < 3600:
            return self._models
        names: list[str] = []
        try:
            pager = await self._genai().aio.models.list()
            async for model in pager:
                name = (model.name or "").removeprefix("models/")
                actions = model.supported_actions or []
                if name.startswith("gemini") and ("generateContent" in actions or not actions):
                    if not any(x in name for x in ("tts", "image", "embedding", "live", "audio", "transcribe")):
                        names.append(name)
        except BrainUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001
            log.info("model list failed: %s", exc)
        current = self.model
        if current not in names:
            names.append(current)
        self._models = sorted(set(names), key=lambda n: (("flash" not in n), n), reverse=False)
        self._models_at = time.monotonic()
        return self._models

    async def test(self) -> dict:
        from google.genai import types

        response = await self.generate(
            [types.Content(role="user", parts=[types.Part.from_text(text="Antworte nur mit: bereit")])],
            types.GenerateContentConfig(thinking_config=self._thinking(), max_output_tokens=self.tokens(50)),
        )
        return {"ok": True, "model": self.model, "reply": (response.text or "").strip()[:60], "ms": self.last_latency_ms}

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
        for entry in entries:
            state = house.catalog.describe_state(entry, house.miniserver.state)
            extra = house.catalog.extras(entry, house.miniserver.state)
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
                        ",".join(ACTIONS.get(entry.type, ())),
                        "; ".join(hints) or "-",
                    ]
                )
            )
            if state:
                state = house.miniserver.qualify_reading(state, turn.lang)
                states.append(f"{entry.short_id}: {state}")
        anrede, name, notes = house.people.address(turn.person_id)
        speaker = SpeakerInfo(anrede, name, notes) if anrede else None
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
            default_anrede=ANREDE_LABELS.get(house.settings.get("house.default_anrede")),
            states=states,
            suggestions=house.settings.get("brain.suggestions"),
            declined=house.coordinator.declined_labels(area.id),
            zones=[f"{z.name} (Raum {z.room})" if z.room and z.room != z.name else z.name for z in house.miniserver.structure.zones()],
            conversation=turn.conversation or None,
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

        config_available = self.house.mcp.configured
        system = self.system_for(turn, config_available)
        declarations = self.runner.declarations(config_available)
        output = current_output.get()
        if output is not None:
            output.limit = None if turn.detailed else MAX_SENTENCES
        config = self._config(system + (VOICE_RULE if output else ""), declarations, long=turn.detailed)
        contents = list(history[-HISTORY_ITEMS:])
        tags = [tag for tag, on in ((FOLLOWUP_TAG, turn.followup), (DETAIL_TAG, turn.detailed)) if on]
        said = " ".join([*tags, turn.text])
        contents.append(types.Content(role="user", parts=[types.Part.from_text(text=said)]))
        text = ""
        for step in range(MAX_STEPS):
            if output:
                output.check()
            if output and step == 0:
                hold = asyncio.get_running_loop().call_later(HOLD_ANY, output.offer_hold, turn.hold)
                try:
                    response = await self.generate(contents, config, output=output)
                finally:
                    hold.cancel()
            else:
                response = await self.generate(contents, config)
            if output:
                output.check()
            candidate = (response.candidates or [None])[0]
            if candidate is None or candidate.content is None:
                break
            contents.append(candidate.content)
            calls = response.function_calls or []
            if not calls:
                text = _whole(response, (response.text or "").strip().removeprefix(VOICE_PREFIX).strip())
                break
            if output and output.sentences:
                # A round that committed to speech may not subsequently operate the house.
                text = output.interrupted_reply(turn.lang)
                break
            if (output and step == 0 and len(calls) == 1 and calls[0].name == "web_search"):
                query = str((calls[0].args or {}).get("query", ""))
                timer = asyncio.get_running_loop().call_later(HOLD_AFTER, output.offer_hold, turn.hold)
                try:
                    text = await self._search(query, turn, output)
                finally:
                    timer.cancel()
                break
            parts = []
            done_already = True
            before = len(turn.actions)
            for call in calls:
                args = dict(call.args or {})
                result = await self.runner.run(call.name, args, turn)
                done_already = done_already and settled(call.name, args, result)
                parts.append(types.Part.from_function_response(name=call.name, response=result))
            contents.append(types.Content(role="user", parts=parts))
            spoken = _spoken(calls, candidate)
            if done_already and turn.pending is None and any(c.name == "announce" for c in calls) and turn.final_text:
                # "Sag Hallo zu Jakob" is the sentence itself, not a switch to confirm with "Sehr wohl".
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
        if turn.followup and not turn.done and turn.pending is None and (not text or text.lower().startswith(SILENT)):
            # Not meant for Jarvis: no answer, and nothing of it stays in the conversation.
            return "", list(history[-HISTORY_ITEMS:])
        if not turn.followup and not turn.pending and not turn.done and text.casefold() == SILENT:
            text = await self.speak(
                turn, history, "Du wurdest direkt angesprochen. Antworte in deiner Rolle. "
                "Es wurde keine Aktion ausgeführt. Wenn dir etwas fehlt, frag konkret nach."
            )
        text = re.sub(re.escape(SILENT), "", text, flags=re.IGNORECASE).strip()
        text = speakable(text)
        if output and output.sentences:
            # What was streamed is the answer. Sentences past the limit were never said and must not be said later.
            text = " ".join(output.sentences)
        elif not turn.detailed:
            text = first_sentences(text, MAX_SENTENCES)
        if not text:
            if turn.pending:
                text = turn.pending.question
            elif turn.done:
                text = turn.completed_reply()
            else:
                text = ("Verzeihung, darauf habe ich gerade keine Antwort." if turn.lang == "de"
                        else "I'm sorry, I have no answer to that just now.")
        if turn.failed_devices and turn.done:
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
            remembered += "\n[Ausgeführte Aktionen] " + ", ".join(turn.done)
        exchange = [
            types.Content(role="user", parts=[types.Part.from_text(text=turn.text)]),
            types.Content(role="model", parts=[types.Part.from_text(text=remembered)]),
        ]
        return text, (history + exchange)[-HISTORY_ITEMS:]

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
        contents = list(history[-HISTORY_ITEMS:])
        said = "\n\n".join(part for part in (instruction, turn.text) if part)
        contents.append(types.Content(role="user", parts=[types.Part.from_text(text=said)]))
        response = await self.generate(contents, config)
        return first_sentences(speakable((response.text or "").strip().strip("„“\"")), MAX_SENTENCES)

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
        return (response.text or "").strip().strip("„“\"")[:300]

    async def suggest(self, turn: Turn):
        """After an instant command: one fitting follow-up as an offer, or None. Never blocks the answer."""
        import json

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

    async def _search(self, query: str, turn: Turn, output=None) -> str:
        from google.genai import types

        lang = "Deutsch" if turn.lang == "de" else "English"
        length = (
            "in fünf bis sechs gesprochenen Sätzen, verständlich und anschaulich wie ein guter Erklärer, "
            "mit dem Wichtigsten zuerst"
            if turn.detailed
            else "in ein bis drei kurzen gesprochenen Sätzen, die Antwort im ersten"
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
        if turn_stats.get() is not None:
            turn_stats.get()["search"] = True
        config = self._config(system, search=True, long=turn.detailed)
        response = (await self.generate(contents, config, output=output, grounded=True) if output
                    else await self.generate(contents, config))
        turn.search_sources = _source_titles(response)
        answer = speakable(_whole(response, (response.text or "").strip()))
        if not turn.detailed and not output:
            answer = first_sentences(answer, MAX_SENTENCES)
        return answer or (
            "Dazu finde ich leider nichts." if turn.lang == "de" else "I'm afraid I found nothing on that.")


_STATE_CLAIM = re.compile(
    r"\b(?:ist|sind|steht|stehen|brennt|brennen|leuchtet|leuchten|läuft|laufen|bleibt|bleiben|wurde|wurden|habe|hab|haben|"
    r"erledigt|geschehen|gemacht|fertig|is|are|was|were|done|has|have)\b|"
    r"\b\w*(?:geschaltet|gedimmt|gestellt|gefahren|geschlossen|geöffnet|gestartet|gestoppt|aktiviert|eingestellt)\b",
    re.IGNORECASE,
)


def claims_state(text: str) -> bool:
    """ "Das Licht ist an", "Gedimmt auf 30 Prozent": says the house already is in the wanted state."""
    return bool(_STATE_CLAIM.search(text or ""))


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
