"""Self-update: only tested versions, never twice, never in the middle of a conversation, and the token stays home."""

import asyncio
import json

import pytest
from aiohttp import web

from jarvis import updater as module
from jarvis.settings import SettingsError
from jarvis.updater import Updater, UpdateError

OLD, NEW, IMAGE = "a" * 40, "b" * 40, "c" * 40
TOKEN = "7|geheimer-token"


class World:
    """GitHub and Coolify on one local port."""

    def __init__(self, house, tmp_path, monkeypatch):
        self.house, self.path, self.monkeypatch = house, tmp_path / "update.json", monkeypatch
        self.commits = [(NEW, "Neu")]
        self.run = {"status": "completed", "conclusion": "success", "head_sha": NEW}
        self.answer, self.github, self.calls, self.github_headers = 200, 200, [], []
        house.coordinator.quiet_for = lambda: 999.0

    def go(self, work, running=OLD):
        async def scenario():
            app = web.Application()
            app.router.add_get("/repos/{o}/{r}/commits", self._commits)
            app.router.add_get("/repos/{o}/{r}/actions/workflows/ci.yml/runs", self._runs)
            app.router.add_route("*", "/api/v1/deploy", self._deploy)
            runner = web.AppRunner(app)
            await runner.setup()
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            port = site._server.sockets[0].getsockname()[1]
            self.monkeypatch.setattr(module, "GITHUB", f"http://127.0.0.1:{port}")
            self.house.settings.update({"deploy.url": f"http://127.0.0.1:{port}/api/v1/deploy?uuid=x1&force=false"})
            self.house.secrets.set("coolify.token", TOKEN)
            try:
                return await work(Updater(self.house, self.path, running))
            finally:
                await runner.cleanup()

        return asyncio.run(scenario())

    async def _commits(self, request):
        self.github_headers.append(dict(request.headers))
        return web.json_response([{"sha": s, "commit": {"message": m}} for s, m in self.commits], status=self.github)

    async def _runs(self, request):
        return web.json_response({"workflow_runs": [self.run]}, status=self.github)

    async def _deploy(self, request):
        self.calls.append((request.method, request.headers.get("Authorization")))
        status = self.answer(request.method) if callable(self.answer) else self.answer
        return web.Response(status=status, headers={"Location": "/api/v1/deploy?uuid=weg"} if status == 302 else {})


@pytest.fixture
def world(house, tmp_path, monkeypatch):
    return World(house, tmp_path, monkeypatch)


def test_a_tested_version_is_deployed_once(world):
    async def work(up):
        return await up.check(), await up.check()

    assert world.go(work) == (True, False)
    assert world.calls == [("GET", f"Bearer {TOKEN}")]
    assert all("Authorization" not in h for h in world.github_headers)
    # Still known after the restart that Coolify causes, also when nobody says which version runs.
    assert world.go(lambda up: up.check(), running="") is False and len(world.calls) == 1


@pytest.mark.parametrize("run", [
    {"status": "in_progress", "conclusion": None, "head_sha": NEW},
    {"status": "completed", "conclusion": "failure", "head_sha": NEW},
    {"status": "completed", "conclusion": "success", "head_sha": OLD},  # pushed a moment ago, its own run is not there yet
])
def test_an_untested_version_waits(world, run):
    world.run = run
    assert world.go(lambda up: up.check()) is False and not world.calls


def test_the_firmware_commit_counts_as_tested_with_the_version_below(world):
    world.commits = [(IMAGE, "Firmware-Abbild [skip ci]"), (NEW, "Neu")]
    assert world.go(lambda up: up.check()) is True
    assert json.loads(world.path.read_text())["sha"] == IMAGE


def test_first_look_without_a_known_version_does_not_rebuild(world):
    async def work(up):
        first = await up.check()
        world.commits, world.run = [(IMAGE, "Weiter")], {**world.run, "head_sha": IMAGE}
        return first, await up.check()

    assert world.go(work, running="") == (False, True)


def test_nobody_is_cut_off(world):
    world.house.coordinator.quiet_for = lambda: 5.0
    assert world.go(lambda up: up.check()) is False and not world.calls


@pytest.mark.parametrize("status, word", [(401, "Token"), (403, "Recht"), (404, "Webhook"), (302, "https"), (500, "500")])
def test_a_refusal_is_said_and_tried_again_later(world, status, word):
    world.answer = status

    async def work(up):
        with pytest.raises(UpdateError, match=word):
            await up.deploy_now()
        failed = up.public()
        world.answer = 200
        return failed, await up.check()

    failed, again = world.go(work)
    assert word in failed["error"] and TOKEN not in json.dumps(failed) and again is True
    assert len(world.calls) == 2, "a redirect is not followed"


def test_post_where_get_is_not_allowed(world):
    world.answer = lambda method: 405 if method == "GET" else 200
    assert world.go(lambda up: up.check()) is True
    assert [c[0] for c in world.calls] == ["GET", "POST"]


def test_github_silent_is_no_reason_to_rebuild(world):
    world.github = 403

    async def work(up):
        return await up.check(), up.error

    done, error = world.go(work)
    assert done is False and "GitHub" in error and not world.calls


@pytest.mark.parametrize("url", ["ftp://x/deploy?uuid=1", "http://ich:pw@haus/api/v1/deploy?uuid=1", "http://haus/", "http://haus/api/v1/deploy"])
def test_only_a_deploy_webhook_is_accepted(house, url):
    with pytest.raises(SettingsError):
        house.settings.update({"deploy.url": url})
