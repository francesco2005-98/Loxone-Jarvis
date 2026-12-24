"""Jarvis updates himself: he looks whether GitHub has a newer tested version and asks Coolify in the house to deploy it.

GitHub cannot reach a Coolify that is only known in the home network, and nobody should open the router for that. So
the question goes the other way round: from the house to GitHub, where the repository is public, and then to Coolify
next door. The token for Coolify never leaves the house.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import aiohttp

if TYPE_CHECKING:
    from .house import House

log = logging.getLogger(__name__)

REPO = os.environ.get("JARVIS_REPO", "francesco2005-98/Loxone-Jarvis")
GITHUB = "https://api.github.com"
EVERY_S = 300.0  # Two questions each time; GitHub answers 60 an hour without an account.
FIRST_AFTER_S = 60.0
QUIET_S = 60.0  # Nobody is cut off in the middle of a conversation.
TIMEOUT = aiohttp.ClientTimeout(total=30)
_SHA = re.compile(r"[0-9a-f]{40}")


class UpdateError(RuntimeError):
    pass


class Updater:
    def __init__(self, house: "House", path: Path, running: str | None = None):
        self.house = house
        self.path = path
        running = running if running is not None else os.environ.get("SOURCE_COMMIT", "")
        self.running = running if _SHA.fullmatch(running) else ""
        self.latest = ""
        self.testing = False
        self.error = ""
        self.checked_at: float | None = None
        self._lock = asyncio.Lock()
        try:
            self._kept: dict[str, Any] = json.loads(path.read_text("utf-8"))
            if not isinstance(self._kept, dict):
                raise ValueError
        except (OSError, ValueError):
            self._kept = {}

    # -------------------------------------------------------------- state
    @property
    def ready(self) -> bool:
        return bool(self.house.settings.get("deploy.url") and self.house.secrets.has("coolify.token"))

    @property
    def deployed(self) -> str:
        """The version that runs, or the one Coolify was last asked for. A failed build is not asked for in a circle."""
        return self._kept.get("sha") or self.running

    def public(self) -> dict:
        return {
            "ready": self.ready, "auto": self.house.settings.get("deploy.auto"), "repo": REPO, "running": self.running[:7],
            "deployed": self.deployed[:7], "deployed_at": self._kept.get("at"), "latest": self.latest[:7], "testing": self.testing,
            "error": self.error, "checked_at": self.checked_at,
        }

    def _keep(self, sha: str, at: float | None) -> None:
        self._kept = {"sha": sha, "at": at}
        try:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._kept), "utf-8")
            tmp.replace(self.path)
        except OSError as exc:
            log.warning("update state not saved: %s", exc)

    # --------------------------------------------------------------- work
    async def run(self) -> None:
        await asyncio.sleep(FIRST_AFTER_S)
        while True:
            if self.ready and self.house.settings.get("deploy.auto"):
                try:
                    await self.check()
                except Exception:  # noqa: BLE001 - The next round tries again.
                    log.warning("update check failed", exc_info=True)
            await asyncio.sleep(EVERY_S)

    async def check(self) -> bool:
        """Deploy the newest version if its tests are green. True when Coolify was asked."""
        async with self._lock:
            try:
                sha, tested = await self._newest()
                self.latest, self.testing, self.checked_at, self.error = sha, not tested, time.time(), ""
                if not tested or sha in (self._kept.get("sha"), self.running):
                    return False
                if not self.deployed:
                    # First look, and nobody says which version runs: take it as the newest, not as a reason to rebuild.
                    self._keep(sha, None)
                    return False
                if self.house.coordinator.quiet_for() < QUIET_S:
                    return False
                await self._deploy(sha)
                return True
            except UpdateError as exc:
                self._failed(str(exc))
                return False

    async def deploy_now(self) -> None:
        async with self._lock:
            if not self.ready:
                raise UpdateError("Webhook und Token von Coolify fehlen noch")
            try:
                sha = (await self._newest())[0]
            except UpdateError:
                sha = self.deployed  # Coolify can fetch it even when GitHub does not answer us.
            self.latest = sha
            try:
                await self._deploy(sha)
            except UpdateError as exc:
                self._failed(str(exc))
                raise

    def _failed(self, why: str) -> None:
        if why != self.error:
            self.house.events.log("system", "Automatische Aktualisierung", why)
        self.error = why

    async def _newest(self) -> tuple[str, bool]:
        """The head of main and whether exactly this version passed its tests.

        The firmware image is committed by GitHub itself with "[skip ci]"; there the version below it counts. A commit
        whose run has not even started yet is not tested, however green the run before it was.
        """
        commits = await self._github(f"/repos/{REPO}/commits?sha=main&per_page=10")
        runs = await self._github(f"/repos/{REPO}/actions/workflows/ci.yml/runs?branch=main&event=push&per_page=1")
        if not isinstance(commits, list) or not commits or not isinstance(runs, dict):
            raise UpdateError("GitHub nennt keine Version")
        sha = str(commits[0].get("sha") or "")
        if not _SHA.fullmatch(sha):
            raise UpdateError("GitHub nennt keine Version")
        source = next((c.get("sha") for c in commits if "[skip ci]" not in str((c.get("commit") or {}).get("message"))), None)
        last = next(iter(runs.get("workflow_runs") or []), {})
        green = last.get("status") == "completed" and last.get("conclusion") == "success"
        return sha, bool(source) and green and last.get("head_sha") == source

    async def _github(self, path: str) -> Any:
        try:
            async with aiohttp.ClientSession(timeout=TIMEOUT, headers={"Accept": "application/vnd.github+json"}) as http:
                async with http.get(GITHUB + path) as resp:
                    if resp.status in (403, 429):
                        raise UpdateError("GitHub beantwortet gerade keine weiteren Fragen, später geht es weiter")
                    if resp.status != 200:
                        raise UpdateError(f"GitHub antwortet mit Fehler {resp.status}")
                    return await resp.json()
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
            raise UpdateError("GitHub ist nicht erreichbar") from exc

    async def _deploy(self, sha: str) -> None:
        url, token = self.house.settings.get("deploy.url"), self.house.secrets.get("coolify.token")
        before = dict(self._kept)
        # Written down first: Coolify may replace this container before its answer has arrived.
        self._keep(sha, time.time())
        try:
            async with aiohttp.ClientSession(timeout=TIMEOUT, headers={"Authorization": f"Bearer {token}"}) as http:
                # No redirects: the token is meant for this address only.
                async with http.get(url, allow_redirects=False) as resp:
                    status = resp.status
                if status == 405:
                    async with http.post(url, allow_redirects=False) as resp:
                        status = resp.status
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            self._keep(before.get("sha", ""), before.get("at"))
            raise UpdateError("Coolify ist unter der eingetragenen Adresse nicht erreichbar") from exc
        if status not in (200, 201, 202):
            self._keep(before.get("sha", ""), before.get("at"))
            raise UpdateError({
                401: "Coolify lehnt den Token ab", 403: "Dem Token fehlt in Coolify das Recht „deploy“, oder die API ist ausgeschaltet",
                404: "Coolify kennt diese Anwendung nicht, bitte den Webhook neu kopieren",
            }.get(status, "Coolify leitet weiter, bitte die Adresse mit https eintragen" if 300 <= status < 400
                  else f"Coolify antwortet mit Fehler {status}"))
        self.error = ""
        self.house.events.log("system", "Neue Version", f"Coolify baut {sha[:7] or 'die neueste Version'}, danach startet alles neu")
