"""Merge the two telemetry sources into one live view and persist history.

The state manager owns the single source of truth the WebSocket broadcasts:
one row per car slot, built from AssettoServer UDP packets and enriched by the
opt-in ``LiveDashBridge`` client app. It also decides when a new session row
starts and samples frames for replay.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any, Dict, List, Optional

from .config import Settings
from .database import Database
from .models import (
    CarState,
    CarUpdate,
    ClientTelemetry,
    ConnectionInfo,
    LapCompleted,
    SessionInfo,
)

LOG = logging.getLogger(__name__)

#: Seconds a car is kept after its connection closes, so a reconnect does not
#: flicker the map marker away.
DISCONNECT_GRACE_S = 2.0


class StateManager:
    def __init__(self, db: Database, settings: Settings) -> None:
        self._db = db
        self._settings = settings
        self._lock = asyncio.Lock()

        self._cars: Dict[int, CarState] = {}
        self._disconnected: Dict[int, float] = {}

        self._session_id: Optional[int] = None
        self._session_started_at: float = 0.0
        self._session_elapsed_ms: int = 0
        self._session_had_human: bool = False
        self._track: str = ""
        self._track_config: str = ""
        self._server_name: str = ""
        self._session_info: SessionInfo = SessionInfo()

        self._frames_written = 0
        self._last_frame_at = 0.0

    # ------------------------------------------------------------------ session

    @property
    def session_id(self) -> Optional[int]:
        return self._session_id

    @property
    def track(self) -> str:
        return self._track

    @property
    def track_config(self) -> str:
        return self._track_config

    def _has_human(self) -> bool:
        return any(not car.is_ai and car.is_connected for car in self._cars.values())

    async def _start_session(self, track: str, track_config: str, server_name: str) -> None:
        if self._session_id is not None:
            await self._db.end_session(self._session_id)
            LOG.info("Session %s closed", self._session_id)

        self._session_id = await self._db.create_session(track, track_config, server_name)
        self._session_started_at = time.time()
        self._session_elapsed_ms = 0
        self._session_had_human = False
        self._frames_written = 0
        self._track = track
        self._track_config = track_config
        self._server_name = server_name
        LOG.info(
            "Session %s started (track=%s config=%s server=%s)",
            self._session_id,
            track,
            track_config,
            server_name,
        )

    async def handle_session_info(self, info: SessionInfo) -> None:
        """``ACSP_NEW_SESSION`` / ``ACSP_SESSION_INFO``.

        A new session row is created on server start, on any track change, or
        when the plugin reports a different session index.
        """

        async with self._lock:
            track_changed = bool(info.track) and (
                info.track != self._track or info.track_config != self._track_config
            )
            index_changed = (
                self._session_info.session_index != info.session_index
                and info.session_index >= self._session_info.session_index
                and self._session_id is not None
                and info.track == self._track
            )
            first_session = self._session_id is None

            self._session_info = info
            if not self._server_name and info.server_name:
                self._server_name = info.server_name

            if first_session or track_changed:
                await self._start_session(
                    info.track or self._track,
                    info.track_config or self._track_config,
                    info.server_name or self._server_name,
                )
            elif index_changed:
                await self._start_session(self._track, self._track_config, self._server_name)
            elif info.server_name:
                self._server_name = info.server_name

    async def handle_new_connection(self, info: ConnectionInfo) -> None:
        async with self._lock:
            was_empty = not self._has_human()
            car = self._cars.get(info.car_id)
            if car is None:
                car = CarState(car_id=info.car_id)
                self._cars[info.car_id] = car

            car.driver_name = info.driver_name or car.driver_name
            car.driver_guid = info.driver_guid or car.driver_guid
            car.car_model = info.car_model or car.car_model
            car.car_skin = info.car_skin or car.car_skin
            car.is_ai = info.is_ai
            car.is_connected = True
            car.last_server_update = time.time()
            self._disconnected.pop(info.car_id, None)

            # A human joining an already-used-but-now-empty server starts a new
            # stint. The very first human after a session row was opened keeps
            # that row, so server start does not produce a one-frame session.
            if not car.is_ai and was_empty and self._session_had_human:
                await self._start_session(
                    self._track,
                    self._track_config,
                    self._server_name,
                )
            if not car.is_ai:
                self._session_had_human = True

    async def restore_player(
        self,
        car_id: int,
        driver_name: str,
        car_model: str = "",
        car_skin: str = "",
    ) -> None:
        """Reconcile a connected human from AssettoServer's HTTP details.

        Used after the pitwall restarts mid-session: ACSP car updates rebuild
        the car geometry, but the original NEW_CONNECTION packet was already
        sent, so the driver name/guid would otherwise stay empty and the
        bridge telemetry could not match the car.
        """

        async with self._lock:
            car = self._cars.get(car_id)
            if car is None:
                car = CarState(car_id=car_id)
                self._cars[car_id] = car
            if driver_name:
                car.driver_name = driver_name
            if car_model:
                car.car_model = car_model
            if car_skin:
                car.car_skin = car_skin
            car.is_ai = False
            car.is_connected = True
            car.last_server_update = time.time()
            self._disconnected.pop(car_id, None)

    async def handle_connection_closed(self, info: ConnectionInfo) -> None:
        async with self._lock:
            car = self._cars.get(info.car_id)
            if car is not None:
                car.is_connected = False
                car.drop_client_telemetry()
                self._disconnected[info.car_id] = time.time()
            self._disconnected[info.car_id] = time.time()

    async def handle_car_update(self, update: CarUpdate) -> None:
        async with self._lock:
            car = self._cars.get(update.car_id)
            if car is None:
                car = CarState(car_id=update.car_id)
                self._cars[update.car_id] = car
            self._disconnected.pop(update.car_id, None)
            car.is_connected = True
            car.apply_update(update)

    async def handle_lap_completed(self, lap: LapCompleted) -> None:
        async with self._lock:
            car = self._cars.get(lap.car_id)
            driver_name = car.driver_name if car else ""
            driver_guid = car.driver_guid if car else ""
            sectors: List[int] = []
            trace: List[List[float]] = []
            if car is not None:
                sectors = list(car.last_lap_sectors)
                trace = list(car.last_trace)
                car.record_lap(lap)

            if self._session_id is None:
                await self._start_session(self._track, self._track_config, self._server_name)

            await self._db.add_lap(
                self._session_id,
                lap.car_id,
                driver_name,
                driver_guid,
                lap.lap_time_ms,
                lap.cuts,
                sectors=sectors,
            )
            if trace and car is not None:
                await self._db.add_lap_trace(
                    self._session_id,
                    lap.car_id,
                    driver_name,
                    car.laps_completed,
                    lap.lap_time_ms,
                    trace,
                )

    # ------------------------------------------------------------ client merge

    def _match_car(self, telemetry: ClientTelemetry) -> Optional[CarState]:
        guid = (telemetry.guid or "").strip()
        driver = (telemetry.driver or "").strip().lower()

        if guid:
            for car in self._cars.values():
                if car.driver_guid and car.driver_guid == guid:
                    return car
        if driver:
            for car in self._cars.values():
                if car.driver_name.strip().lower() == driver:
                    return car
        return None

    async def apply_client_telemetry(self, telemetry: ClientTelemetry) -> bool:
        async with self._lock:
            car = self._match_car(telemetry)
            if car is None:
                return False
            self._disconnected.pop(car.car_id, None)
            car.apply_client(telemetry)
            return True

    def _expire_client_telemetry(self, now: float) -> None:
        timeout = self._settings.client_timeout_s
        for car in self._cars.values():
            last = car.last_client_update
            if car.has_extended_telemetry and last is not None and now - last > timeout:
                car.drop_client_telemetry()
            if car.is_connected and now - car.last_server_update > max(timeout * 4, 15.0):
                car.is_connected = False

        for car_id, closed_at in list(self._disconnected.items()):
            if now - closed_at > DISCONNECT_GRACE_S:
                self._cars.pop(car_id, None)
                self._disconnected.pop(car_id, None)

    # ---------------------------------------------------------------- snapshots

    def _session_block(self) -> Dict[str, Any]:
        return {
            "id": self._session_id,
            "track": self._track,
            "track_config": self._track_config,
            "server_name": self._server_name,
            "started_at": self._session_started_at,
            "elapsed_ms": self._session_elapsed_ms,
            "session_name": self._session_info.name,
            "session_type": self._session_info.session_type,
            "session_index": self._session_info.session_index,
            "laps": self._session_info.laps,
            "ambient_temp": self._session_info.ambient_temp,
            "road_temp": self._session_info.road_temp,
        }

    def _assign_positions(self) -> None:
        """Rank every active car by race progress (laps, then spline position)."""

        active = [car for car in self._cars.values() if car.is_connected]
        active.sort(
            key=lambda car: (
                max(car.laps_completed, car.client_laps),
                car.norm_pos or car.normalized_spline_pos,
            ),
            reverse=True,
        )
        for index, car in enumerate(active):
            car.position = index + 1
        for car in self._cars.values():
            if not car.is_connected:
                car.position = 0

    def _cars_block(self) -> List[Dict[str, Any]]:
        self._assign_positions()
        cars = sorted(
            self._cars.values(),
            key=lambda car: (0 if car.is_connected else 1, car.is_ai, car.car_id),
        )
        return [car.to_dict() for car in cars]

    def live_traces(self) -> Dict[str, Any]:
        """Latest distance-indexed traces and sector splits per active car.

        Kept out of the WebSocket snapshot because a full trace is a few
        thousand points; the comparison view fetches it on demand.
        """

        traces: List[Dict[str, Any]] = []
        for car in self._cars.values():
            if not car.is_connected:
                continue
            trace = car.lap_trace if len(car.lap_trace) >= 8 else car.last_trace
            traces.append(
                {
                    "car_id": car.car_id,
                    "driver_name": car.driver_name,
                    "is_ai": car.is_ai,
                    "has_extended_telemetry": car.has_extended_telemetry,
                    "lap_number": max(car.laps_completed, car.client_laps),
                    "lap_time_ms": car.last_lap_ms or 0,
                    "best_lap_ms": car.best_lap_ms or 0,
                    "last_lap_sectors": list(car.last_lap_sectors),
                    "sectors": list(car.sectors),
                    "max_speed_kmh": round(car.max_speed_kmh, 1),
                    "trace": trace,
                }
            )
        traces.sort(key=lambda item: (item["is_ai"], item["car_id"]))
        return {"session_id": self._session_id, "traces": traces}

    def snapshot(self) -> Dict[str, Any]:
        """Build the live state payload broadcast to every dashboard."""

        now = time.time()
        self._expire_client_telemetry(now)
        if self._session_started_at:
            self._session_elapsed_ms = int((now - self._session_started_at) * 1000)

        cars = self._cars_block()
        humans = [car for car in cars if car["is_connected"] and not car["is_ai"]]
        return {
            "type": "state",
            "server_time": now,
            "session": self._session_block(),
            "cars": cars,
            "counts": {"human": len(humans), "ai": len([c for c in cars if c["is_ai"] and c["is_connected"]])},
        }

    # -------------------------------------------------------------- persistence

    async def maybe_sample_frame(self, force: bool = False) -> bool:
        """Write one compact frame at ``frame_sample_hz`` while humans are on track."""

        now = time.time()
        if not force and now - self._last_frame_at < self._settings.frame_sample_period:
            return False
        if not self._has_human():
            return False
        if self._session_id is None:
            return False

        self._last_frame_at = now
        state = self.snapshot()
        compact = {
            "cars": [
                {
                    "car_id": car["car_id"],
                    "driver_name": car["driver_name"],
                    "is_ai": car["is_ai"],
                    "is_connected": True,
                    "pos": car["pos"],
                    "speed_kmh": car["speed_kmh"],
                    "gear": car["gear"],
                    "gear_label": car["gear_label"],
                    "engine_rpm": car["engine_rpm"],
                    "has_extended_telemetry": car["has_extended_telemetry"],
                    "gas": car["gas"],
                    "brake": car["brake"],
                    "tyre_temp": car["tyre_temp"],
                    "tyre_surface": car["tyre_surface"],
                    "tyre_wear": car["tyre_wear"],
                    "brake_temp": car["brake_temp"],
                    "fuel": car["fuel"],
                    "max_fuel": car["max_fuel"],
                    "fuel_per_lap": car["fuel_per_lap"],
                    "position": car["position"],
                    "is_in_pit": car["is_in_pit"],
                    "laps_completed": car["laps_completed"],
                    "last_lap_ms": car["last_lap_ms"],
                    "best_lap_ms": car["best_lap_ms"],
                }
                for car in state["cars"]
                if car["is_connected"]
            ]
        }
        await self._db.add_frame(self._session_id, self._session_elapsed_ms, compact)
        self._frames_written += 1
        return True

    def debug_counters(self) -> Dict[str, Any]:
        return {
            "cars": len(self._cars),
            "humans": len([c for c in self._cars.values() if not c.is_ai and c.is_connected]),
            "ai": len([c for c in self._cars.values() if c.is_ai and c.is_connected]),
            "session_id": self._session_id,
            "frames_written": self._frames_written,
        }


def encode_snapshot(payload: Dict[str, Any]) -> str:
    return json.dumps(payload, separators=(",", ":"))
