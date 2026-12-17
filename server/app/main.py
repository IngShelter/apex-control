"""FastAPI application: live dashboard, history API and WebSocket fan-out."""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Dict, List, Optional, Set
from urllib import request as urllib_request
from urllib.parse import quote

from fastapi import Body, FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles

from . import content_names, track_loader
from .config import Settings, get_settings
from .database import Database
from .race_control import RaceControl, RaceControlError
from .state_manager import StateManager, encode_snapshot
from .udp_client_ingest import ClientIngestProtocol
from .udp_server import AcUdpListener, keepalive_loop

LOG = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


class Hub:
    """Fan-out of live snapshots to every connected browser or tablet."""

    def __init__(self) -> None:
        self._queues: Set[asyncio.Queue[str]] = set()

    def register(self, maxsize: int = 8) -> asyncio.Queue[str]:
        queue: asyncio.Queue[str] = asyncio.Queue(maxsize=maxsize)
        self._queues.add(queue)
        return queue

    def unregister(self, queue: asyncio.Queue[str]) -> None:
        self._queues.discard(queue)

    def publish(self, payload: str) -> None:
        for queue in list(self._queues):
            try:
                queue.put_nowait(payload)
            except asyncio.QueueFull:
                # A slow tablet must never back-pressure the sampler: drop the
                # oldest frame and keep the freshest one.
                try:
                    queue.get_nowait()
                    queue.put_nowait(payload)
                except (asyncio.QueueEmpty, asyncio.QueueFull):
                    continue

    @property
    def clients(self) -> int:
        return len(self._queues)


def create_app(settings: Optional[Settings] = None, enable_network: bool = True) -> FastAPI:
    cfg = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        db = Database(cfg.database_path)
        await db.connect()
        stale = await db.close_open_sessions()
        if stale:
            LOG.info("Closed %d session row(s) left open by the previous run", stale)
        state = StateManager(db, cfg)
        hub = Hub()
        tasks: List[asyncio.Task[Any]] = []
        transports: List[asyncio.BaseTransport] = []

        app.state.db = db
        app.state.state_manager = state
        app.state.hub = hub
        app.state.settings = cfg
        app.state.udp_stats = {}
        app.state.ingest_stats = {}
        app.state.race_control = RaceControl(
            content_path=cfg.ac_content_path,
            cfg_dir=cfg.ac_server_cfg_dir,
            service=cfg.assetto_service,
            http_url="http://127.0.0.1:%d" % cfg.join_http_port,
            ready_timeout_s=cfg.race_ready_timeout_s,
            active_humans=lambda: int(state.snapshot().get("counts", {}).get("human", 0)),
        )

        if enable_network:
            loop = asyncio.get_running_loop()

            udp_transport, udp_listener = await loop.create_datagram_endpoint(
                lambda: AcUdpListener(cfg, state),
                local_addr=("0.0.0.0", cfg.local_plugin_port),
                reuse_port=False,
            )
            transports.append(udp_transport)

            ingest_transport, ingest_protocol = await loop.create_datagram_endpoint(
                lambda: ClientIngestProtocol(cfg, state),
                local_addr=("0.0.0.0", cfg.client_ingest_port),
                reuse_port=False,
            )
            transports.append(ingest_transport)

            app.state.udp_stats = udp_listener
            app.state.ingest_stats = ingest_protocol
            tasks.append(asyncio.create_task(keepalive_loop(udp_listener, cfg)))
            tasks.append(asyncio.create_task(_sampler(state)))
            tasks.append(asyncio.create_task(_broadcaster(state, hub, cfg)))
            tasks.append(asyncio.create_task(_reconcile_players(state, cfg)))

        LOG.info("Dashboard ready on http://%s:%s", cfg.web_host, cfg.web_port)
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            for task in tasks:
                try:
                    await task
                except (asyncio.CancelledError, Exception):  # noqa: BLE001 - shutdown best effort
                    pass
            for transport in transports:
                transport.close()
            await db.close()

    app = FastAPI(title="AC Live Telemetry", version="1.0.0", lifespan=lifespan)
    app.state.settings = cfg

    if STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    # ------------------------------------------------------------- live plumbing

    async def _sampler(state: StateManager) -> None:
        while True:
            await asyncio.sleep(cfg.frame_sample_period)
            try:
                await state.maybe_sample_frame()
            except Exception as exc:  # pragma: no cover - keep the loop alive
                LOG.warning("Frame sampling failed: %s", exc)

    async def _reconcile_players(state: StateManager, settings: Settings) -> None:
        """Re-attach driver identity after a pitwall restart mid-session."""

        url = "http://127.0.0.1:%d/api/details" % settings.join_http_port

        def fetch() -> Dict[str, Any]:
            with urllib_request.urlopen(url, timeout=1.5) as response:
                return json.loads(response.read().decode("utf-8", errors="ignore"))

        while True:
            try:
                data = await asyncio.to_thread(fetch)
                players = data.get("players") if isinstance(data, dict) else None
                cars = players.get("Cars") if isinstance(players, dict) else None
                if isinstance(cars, list):
                    for car_id, entry in enumerate(cars):
                        if not isinstance(entry, dict):
                            continue
                        if entry.get("IsConnected") and entry.get("DriverName"):
                            await state.restore_player(
                                car_id,
                                str(entry.get("DriverName") or ""),
                                str(entry.get("Model") or ""),
                                str(entry.get("Skin") or ""),
                            )
            except Exception:  # noqa: BLE001 - reconcile loop must stay alive
                pass
            await asyncio.sleep(3.0)

    async def _broadcaster(state: StateManager, hub: Hub, settings: Settings) -> None:
        while True:
            await asyncio.sleep(settings.ws_broadcast_period)
            if hub.clients == 0:
                continue
            try:
                hub.publish(encode_snapshot(state.snapshot()))
            except Exception as exc:  # pragma: no cover
                LOG.warning("Snapshot broadcast failed: %s", exc)

    # ------------------------------------------------------------------- routes

    @app.get("/", response_class=HTMLResponse)
    async def index() -> Any:
        page = STATIC_DIR / "index.html"
        if not page.is_file():
            raise HTTPException(status_code=500, detail="static/index.html missing")
        return FileResponse(str(page), media_type="text/html", headers={"Cache-Control": "no-cache"})

    @app.get("/api/health")
    async def health() -> Dict[str, Any]:
        state: StateManager = app.state.state_manager
        udp = app.state.udp_stats
        ingest = app.state.ingest_stats
        return {
            "status": "ok",
            "session": state.debug_counters(),
            "udp": udp.stats() if udp else {},
            "ingest": ingest.stats() if ingest else {},
            "ws_clients": app.state.hub.clients,
            "network_enabled": enable_network,
        }

    @app.get("/api/server")
    async def server_info() -> Dict[str, Any]:
        settings: Settings = app.state.settings
        host = settings.join_host
        return {
            "host": host,
            "game_port": settings.join_game_port,
            "http_port": settings.join_http_port,
            "address": "%s:%d" % (host, settings.join_game_port),
            "join_url": "https://acstuff.club/s/q:race/online/join?ip=%s&httpPort=%d"
            % (quote(host, safe=""), settings.join_http_port),
            "discord_url": settings.discord_invite_url,
        }

    @app.get("/downloads/AC-Driver-Setup.cmd")
    async def driver_setup_script() -> Response:
        """Serve the one-click installer with this deployment's pitwall URL."""

        template_path = STATIC_DIR / "downloads" / "AC-Driver-Setup.cmd"
        if not template_path.is_file():
            raise HTTPException(status_code=404, detail="installer template missing")
        settings: Settings = app.state.settings
        base_url = settings.driver_installer_base_url or "http://%s:%d/static/downloads" % (
            settings.join_host,
            settings.web_port,
        )
        text = template_path.read_text(encoding="utf-8", errors="ignore")
        text = text.replace("__PITWALL_BASE__", base_url.strip())
        text = text.replace("__CAR_PACK_ZIP__", settings.driver_car_pack.strip())
        return Response(
            content=text,
            media_type="text/plain; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="AC-Driver-Setup.cmd"'},
        )

    # ``{track:path}`` because AssettoServer reports CSP-prefixed names such as
    # ``csp/2651/../ks_monza66``; track_loader.normalize_track strips the prefix.
    @app.get("/api/content/names")
    async def content_display_names() -> Dict[str, Any]:
        return content_names.all_names(app.state.settings.ac_content_path)

    # ------------------------------------------------------------ race control

    @app.get("/api/race/options")
    async def race_options() -> Dict[str, Any]:
        control: RaceControl = app.state.race_control
        return await asyncio.to_thread(control.options)

    @app.post("/api/race/launch")
    async def race_launch(
        request: Request,
        payload: Dict[str, Any] = Body(...),
        force: bool = Query(default=False),
    ) -> Dict[str, Any]:
        settings: Settings = app.state.settings
        if not settings.race_admin_token:
            raise HTTPException(status_code=503, detail="RACE_ADMIN_TOKEN is not configured on the server")
        supplied = request.headers.get("x-race-token", "")
        if not supplied or not hmac.compare_digest(supplied, settings.race_admin_token):
            raise HTTPException(status_code=401, detail="Invalid race admin token")
        control: RaceControl = app.state.race_control
        try:
            return await asyncio.to_thread(control.launch, payload, force)
        except RaceControlError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc))

    @app.get("/api/track/{track:path}/meta")
    async def track_meta(track: str, config: str = Query(default="")) -> Dict[str, Any]:
        meta = track_loader.load_track_meta(app.state.settings.ac_content_path, track, config)
        if not meta.track and not meta.track_config:
            raise HTTPException(status_code=404, detail="unknown track")
        payload = meta.to_dict()
        info = content_names.track_info(app.state.settings.ac_content_path, track)
        if info:
            payload.update({"display_name": info["name"], "country": info["country"], "length": info["length"]})
        return payload

    @app.get("/api/track/{track:path}/map.png")
    async def track_map(track: str, config: str = Query(default="")) -> Response:
        meta = track_loader.load_track_meta(app.state.settings.ac_content_path, track, config)
        image = track_loader.find_map_image(app.state.settings.ac_content_path, track, config)
        if image is not None:
            return FileResponse(str(image), media_type="image/png")
        svg = track_loader.build_fallback_svg(track, config, meta)
        return Response(content=svg, media_type="image/svg+xml")

    @app.get("/api/sessions")
    async def sessions(limit: int = Query(default=50, ge=1, le=500)) -> Dict[str, Any]:
        rows = await app.state.db.list_sessions(limit)
        return {"sessions": rows}

    @app.get("/api/live/traces")
    async def live_traces() -> Dict[str, Any]:
        state: StateManager = app.state.state_manager
        return state.live_traces()

    @app.get("/api/sessions/{session_id}/frames")
    async def session_frames(session_id: int) -> Dict[str, Any]:
        db: Database = app.state.db
        session = await db.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="session not found")
        frames = await db.get_frames(session_id, app.state.settings.history_frame_limit)
        laps = await db.get_laps(session_id)
        return {"session": session, "frames": frames, "laps": laps}

    @app.get("/api/sessions/{session_id}/laps")
    async def session_laps(session_id: int) -> Dict[str, Any]:
        db: Database = app.state.db
        session = await db.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="session not found")
        return {"session": session, "laps": await db.get_laps(session_id)}

    @app.get("/api/sessions/{session_id}/traces")
    async def session_traces(session_id: int, limit: int = Query(default=40, ge=1, le=200)) -> Dict[str, Any]:
        db: Database = app.state.db
        session = await db.get_session(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="session not found")
        traces = await db.get_lap_traces(session_id, limit)
        return {"session": session, "traces": traces}

    @app.websocket("/ws/live")
    async def ws_live(websocket: WebSocket) -> None:
        await websocket.accept()
        state: StateManager = app.state.state_manager
        hub: Hub = app.state.hub
        queue = hub.register()
        try:
            await websocket.send_text(json.dumps(state.snapshot(), separators=(",", ":")))
            while True:
                payload = await queue.get()
                await websocket.send_text(payload)
        except WebSocketDisconnect:
            pass
        except RuntimeError:  # pragma: no cover - socket already closed
            pass
        finally:
            hub.unregister(queue)

    return app


app = create_app()


def run() -> None:  # pragma: no cover - console entry point
    import uvicorn

    settings = get_settings()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    uvicorn.run(
        "app.main:app",
        host=settings.web_host,
        port=settings.web_port,
        log_level="info",
    )


if __name__ == "__main__":  # pragma: no cover
    run()
