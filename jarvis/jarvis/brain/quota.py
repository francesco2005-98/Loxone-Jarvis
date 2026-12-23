"""Which Gemini model may be asked right now.

A free key has a small budget per model: requests per minute and requests per day. The daily budget resets at
midnight Pacific time. A model that is out of budget, overloaded or gone is skipped until then, so a sentence goes
straight to the fallback model instead of waiting for a refusal first.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

PACIFIC = ZoneInfo("America/Los_Angeles")
# Without a retry hint the per-minute budget is free again after this long.
MINUTE_BLOCK = 60.0
# A model that answered "overloaded" is given a short rest before it is asked again.
OVERLOAD_BLOCK = 45.0
# A model the API does not know (renamed, switched off) is retried after this long.
GONE_BLOCK = 6 * 3600.0


@dataclass(frozen=True)
class Block:
    until: float  # time.time()
    reason: str  # "day" | "minute" | "overload" | "gone"
    detail: str = ""

    def public(self, model: str, tz) -> dict:
        return {"model": model, "reason": self.reason, "until": self.until, "detail": self.detail,
                "until_text": datetime.fromtimestamp(self.until, tz).strftime("%H:%M")}


# Google's daily counter may lag behind the clock. A daily refusal shortly after the reset blocks only this long.
EARLY_DAY = 3600.0
EARLY_BLOCK = 300.0


def next_daily_reset(now: float | None = None) -> float:
    """The moment the daily budget is renewed: the next midnight in California."""
    moment = datetime.fromtimestamp(time.time() if now is None else now, PACIFIC)
    midnight = (moment + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight.timestamp()


def since_daily_reset(now: float | None = None) -> float:
    moment = datetime.fromtimestamp(time.time() if now is None else now, PACIFIC)
    return (moment - moment.replace(hour=0, minute=0, second=0, microsecond=0)).total_seconds()


def _walk(node: Any):
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk(value)


def rate_limit(details: Any, message: str = "") -> tuple[str, float | None, str]:
    """What a 429 means: ("day" | "minute", seconds until a retry makes sense, the limit in words)."""
    if isinstance(details, str):
        try:
            details = json.loads(details)
        except ValueError:
            details = {"message": details}
    quota_ids: list[str] = []
    limit = unit = ""
    retry: float | None = None
    for node in _walk(details):
        quota = node.get("quotaId") or node.get("quota_id")
        if isinstance(quota, str):
            quota_ids.append(quota)
            value = node.get("quotaValue") or node.get("quota_value")
            if value and not limit:
                limit = str(value)
                unit = "Token" if "token" in f"{quota} {node.get('quotaMetric', '')}".lower() else "Anfragen"
        delay = node.get("retryDelay") or node.get("retry_delay")
        if isinstance(delay, str):
            match = re.match(r"\s*([\d.]+)\s*s", delay)
            if match:
                retry = float(match.group(1))
    text = " ".join(quota_ids) + " " + (message or "")
    if re.search(r"per ?day|perday|daily", text, re.IGNORECASE):
        kind = "day"
    elif re.search(r"per ?minute|perminute", text, re.IGNORECASE):
        kind = "minute"
    else:
        # No details: a retry hint of more than a few minutes only fits the daily budget.
        kind = "day" if retry is not None and retry > 600 else "minute"
    words = f"Limit {limit} {unit} pro {'Tag' if kind == 'day' else 'Minute'}" if limit else ""
    return kind, retry, words


class Quota:
    def __init__(self) -> None:
        self._blocks: dict[str, Block] = {}
        self._today = ""
        self._requests: dict[str, int] = {}

    def blocked(self, model: str) -> Block | None:
        block = self._blocks.get(model)
        if block is not None and block.until <= time.time():
            self._blocks.pop(model, None)
            return None
        return block

    def rate_limited(self, model: str, details: Any, message: str = "") -> Block:
        kind, retry, words = rate_limit(details, message)
        if kind == "day":
            # Right after the reset the refusal may still be yesterday's: a short pause, not a whole day.
            until = time.time() + EARLY_BLOCK if since_daily_reset() < EARLY_DAY else next_daily_reset()
        else:
            until = time.time() + max(5.0, retry or MINUTE_BLOCK)
        return self._set(model, Block(until, kind, words))

    def overloaded(self, model: str) -> Block:
        return self._set(model, Block(time.time() + OVERLOAD_BLOCK, "overload"))

    def gone(self, model: str) -> Block:
        return self._set(model, Block(time.time() + GONE_BLOCK, "gone"))

    def _set(self, model: str, block: Block) -> Block:
        current = self._blocks.get(model)
        if current is None or current.until < block.until:
            self._blocks[model] = block
        return self._blocks[model]

    def reset(self) -> None:
        """Another key: nothing of the old one's budget applies."""
        self._blocks.clear()
        self._requests.clear()

    def clear(self, model: str) -> None:
        self._blocks.pop(model, None)

    def count(self, model: str) -> None:
        """One request sent. Counted per Pacific day, like the budget itself."""
        today = datetime.now(PACIFIC).strftime("%Y-%m-%d")
        if today != self._today:
            self._today, self._requests = today, {}
        self._requests[model] = self._requests.get(model, 0) + 1

    def requests_today(self) -> dict[str, int]:
        if datetime.now(PACIFIC).strftime("%Y-%m-%d") != self._today:
            return {}
        return dict(self._requests)

    def public(self, tz) -> list[dict]:
        return [block.public(model, tz) for model in list(self._blocks) if (block := self.blocked(model))]
