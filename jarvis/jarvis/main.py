"""Process entry: the command centre on JARVIS_HTTP_PORT (and HTTPS on JARVIS_HTTPS_PORT), the board listener on JARVIS_DEVICE_PORT."""

from __future__ import annotations

import asyncio
import contextlib
import fcntl
import logging
import os
import signal
import socket
import ssl
import time
from pathlib import Path
from typing import IO

import uvicorn
from fastapi import FastAPI
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles

from . import errors
from .api import build_router
from .config import Config
from . import persona
from .device_api import create_device_app
from .house import STATIC_DIR, House
from .security import BodyLimitMiddleware, HardeningMiddleware, LanOnlyMiddleware


log = logging.getLogger("jarvis")


def create_app(house: House) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    errors.install(app)
    app.add_middleware(BodyLimitMiddleware)
    app.add_middleware(HardeningMiddleware)
    app.add_middleware(LanOnlyMiddleware, networks=house.config.trusted_networks)
    app.include_router(build_router(house))
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    def as_named(file: str, media_type: str) -> Response:
        """A page of the shell under the name and in the colour of whoever is at work, right from the first picture."""
        text = persona.dressed((STATIC_DIR / file).read_text("utf-8"))
        return Response(text, media_type=media_type, headers={"Cache-Control": "no-cache"})

    @app.get("/", include_in_schema=False)
    async def index() -> Response:
        return as_named("index.html", "text/html")

    @app.get("/manifest.webmanifest", include_in_schema=False)
    async def manifest() -> Response:
        return as_named("manifest.webmanifest", "application/manifest+json")

    @app.get("/sw.js", include_in_schema=False)
    async def service_worker() -> Response:
        return as_named("sw.js", "text/javascript")

    @app.get("/jarvis-ca.crt", include_in_schema=False)
    async def ca_certificate() -> Response:
        if not house.config.https_port or not house.certs.ca_cert.exists():
            return Response("HTTPS ist ausgeschaltet", status_code=404)
        return Response(
            house.certs.ca_cert.read_bytes(),
            media_type="application/x-x509-ca-cert",
            headers={"Content-Disposition": 'attachment; filename="jarvis-ca.crt"', "Cache-Control": "no-cache"},
        )

    @app.get("/health", include_in_schema=False)
    async def health() -> dict:
        return {"ok": True}

    return app


# A request that hangs on Gemini or Piper must not use up the ten seconds Docker waits before it kills the container.
SHUTDOWN_S = 3


class _Server(uvicorn.Server):
    """Leaves the signals to serve(). uvicorn raises a caught SIGTERM again when it is done, and the process would end
    before the house had written its history and closed the boards."""

    @contextlib.contextmanager
    def capture_signals(self):
        yield


def _listen(port: int, what: str) -> socket.socket:
    """The port is taken before anything in the house starts, so a second Jarvis never rings the timers of the first."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("0.0.0.0", port))
    except OSError as exc:
        sock.close()
        raise SystemExit(f"Port {port} ({what}) ist nicht frei: {exc.strerror}. Läuft Jarvis schon?") from exc
    sock.setblocking(False)
    return sock


def _claim(data_dir: Path, patience: float = 15.0) -> IO | None:
    """One Jarvis per data volume. During a redeploy the old one may still be finishing, so the new one waits a moment."""
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        handle = open(data_dir / "jarvis.lock", "w")  # noqa: SIM115  held until the process ends
    except OSError:
        return None  # Opening the database explains what is wrong with the volume.
    deadline = time.monotonic() + patience
    while True:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return handle
        except BlockingIOError:
            if time.monotonic() >= deadline:
                raise SystemExit(f"Ein anderer Jarvis arbeitet schon mit {data_dir}. Erst diesen beenden.") from None
            time.sleep(0.5)
        except OSError:
            return handle  # Some network volumes cannot lock.


async def serve() -> None:
    logging.basicConfig(
        level=log_level(os.environ.get("JARVIS_LOG_LEVEL")),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    for noisy in ("uvicorn.access", "httpx", "google_genai", "aioesphomeapi"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    try:
        config = Config.from_env()
    except ValueError as exc:
        raise SystemExit(f"Eine Umgebungsvariable ist ungültig (Ports sind Zahlen, JARVIS_TRUSTED_NETWORKS Netze wie 192.168.0.0/16): {exc}") from exc
    http, boards = _listen(config.http_port, "Weboberfläche"), _listen(config.device_port, "Mikrofone")
    https = _listen(config.https_port, "HTTPS") if config.https_port else None
    claim = _claim(config.data_dir)
    house = House(config)
    app, device_app = create_app(house), create_device_app(house)
    device_app.add_middleware(BodyLimitMiddleware)
    servers = [
        (_Server(uvicorn.Config(app, proxy_headers=False, access_log=False, ws_max_size=1 << 20, timeout_graceful_shutdown=SHUTDOWN_S)), http),
        (_Server(uvicorn.Config(device_app, proxy_headers=False, access_log=False, timeout_graceful_shutdown=SHUTDOWN_S)), boards),
    ]
    log.info("Weboberfläche erreichbar auf Port %s", config.http_port)
    secure = _secure_server(app, house) if https is not None else None
    if https is not None and secure is None:
        https.close()
    if secure is not None:
        servers.append((secure, https))
        log.info(
            "Live-Modus und App über HTTPS auf Port %s. Zertifikat einmal pro Gerät installieren: http://<Server>:%s/jarvis-ca.crt",
            config.https_port,
            config.http_port,
        )

    def end(*_) -> None:
        for server, _sock in servers:
            server.should_exit = True

    loop = asyncio.get_running_loop()
    for number in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(number, end)
    try:
        await house.start()
        tasks = [asyncio.create_task(server.serve(sockets=[sock])) for server, sock in servers]
        # Whichever ends first takes the others with it: half a Jarvis is worse than a restart.
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        end()
        await asyncio.gather(*tasks)
    finally:
        await house.stop()
        if claim is not None:
            claim.close()
        log.info("Jarvis ist beendet")


def log_level(name: str | None) -> str:
    """A typing error in the environment must not keep the house from starting."""
    name = (name or "INFO").strip().upper()
    return name if name in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL") else "INFO"


def _secure_server(app: FastAPI, house: House) -> uvicorn.Server | None:
    try:
        cert, key = house.certs.ensure()
        ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(cert, key)
    except Exception as exc:  # noqa: BLE001
        log.warning("HTTPS nicht verfügbar, Live-Modus ohne Mikrofon: %s", exc)
        return None
    server = _Server(
        uvicorn.Config(
            app,
            ssl_certfile=str(cert),
            ssl_keyfile=str(key),
            proxy_headers=False,
            access_log=False,
            ws_max_size=1 << 20,
            timeout_graceful_shutdown=SHUTDOWN_S,
        )
    )

    def reload() -> None:
        # New handshakes pick up the re-signed certificate; open connections keep theirs.
        context = getattr(server.config, "ssl", None)
        if context is not None:
            context.load_cert_chain(str(house.certs.cert), str(house.certs.key))

    house.certs.on_change(reload)
    return server


def run() -> None:
    asyncio.run(serve())
