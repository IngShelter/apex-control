"""Typed state objects shared by the UDP listeners, the state manager and the API.

Two sources feed these objects:

* the AssettoServer UDP plugin (authoritative world position, velocity, gear, RPM)
* the opt-in ``LiveDashBridge`` client app (pedals, tyre core temperatures, fuel)
"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel, Field, field_validator

TYRE_CORNERS: Tuple[str, str, str, str] = ("fl", "fr", "rl", "rr")


def gear_label(gear: int) -> str:
    """Translate the ACSP gear byte into what a driver reads on the dash.

    ACSP sends ``0`` for reverse, ``1`` for neutral and ``2..9`` for first
    through eighth gear.
    """

    if gear <= 0:
        return "R"
    if gear == 1:
        return "N"
    return str(min(gear - 1, 8))


class SessionInfo(BaseModel):
    """Decoded ``ACSP_NEW_SESSION`` / ``ACSP_SESSION_INFO`` payload."""

    protocol_version: int = 0
    session_index: int = 0
    current_session_index: int = 0
    session_count: int = 0
    server_name: str = ""
    track: str = ""
    track_config: str = ""
    name: str = ""
    session_type: int = 0
    time: int = 0
    laps: int = 0
    wait_time: int = 0
    ambient_temp: int = 0
    road_temp: int = 0
    weather_graphics: str = ""
    elapsed_ms: int = 0


class CarUpdate(BaseModel):
    """Decoded ``ACSP_CAR_UPDATE`` payload."""

    car_id: int
    pos: Tuple[float, float, float] = (0.0, 0.0, 0.0)
    velocity: Tuple[float, float, float] = (0.0, 0.0, 0.0)
    gear: int = 1
    engine_rpm: int = 0
    normalized_spline_pos: float = 0.0
    speed_kmh: float = 0.0


class ConnectionInfo(BaseModel):
    """Decoded ``ACSP_NEW_CONNECTION`` / ``ACSP_CONNECTION_CLOSED`` payload."""

    driver_name: str = ""
    driver_guid: str = ""
    car_id: int = -1
    car_model: str = ""
    car_skin: str = ""

    @property
    def is_ai(self) -> bool:
        guid = (self.driver_guid or "").strip()
        return not guid or guid.upper().startswith("AI") or self.driver_name.startswith("AI")


class LapCompleted(BaseModel):
    """Decoded ``ACSP_LAP_COMPLETED`` payload (leaderboard entries ignored)."""

    car_id: int
    lap_time_ms: int
    cuts: int = 0
    grip_level: float = 0.0


def _four_floats(value: Any) -> List[float]:
    out: List[float] = [0.0, 0.0, 0.0, 0.0]
    if isinstance(value, (list, tuple)):
        for index, raw in enumerate(value[:4]):
            try:
                out[index] = float(raw)
            except (TypeError, ValueError):
                out[index] = 0.0
    return out


def _int_list(value: Any, limit: int = 8) -> List[int]:
    out: List[int] = []
    if isinstance(value, (list, tuple)):
        for raw in value[:limit]:
            try:
                out.append(int(raw))
            except (TypeError, ValueError):
                continue
    return out


class ClientTelemetry(BaseModel):
    """Compact JSON payload pushed by ``LiveDashBridge`` from inside the game.

    The first block is the original opt-in payload; the fields below extend it
    with the per-corner data the pitwall needs (surface temps, wear, brake
    temps), fuel/sector timing and the per-packet sample used to build lap
    traces for the comparison charts.
    """

    guid: str = ""
    driver: str = ""
    gas: float = 0.0
    brake: float = 0.0
    speed_kmh: float = 0.0
    gear: int = 1
    tyre_temp: List[float] = Field(default_factory=lambda: [0.0, 0.0, 0.0, 0.0])
    fuel: float = 0.0
    max_fuel: float = 0.0

    steer: float = 0.0
    clutch: float = 0.0
    tyre_surface: List[float] = Field(default_factory=lambda: [0.0, 0.0, 0.0, 0.0])
    tyre_wear: List[float] = Field(default_factory=lambda: [0.0, 0.0, 0.0, 0.0])
    brake_temp: List[float] = Field(default_factory=lambda: [0.0, 0.0, 0.0, 0.0])
    water_temp: float = 0.0
    oil_temp: float = 0.0

    laps_completed: int = 0
    lap_time_ms: int = 0
    last_lap_ms: int = 0
    best_lap_ms: int = 0
    dist_m: float = 0.0
    norm_pos: float = 0.0
    sector_index: int = 0
    last_sector_ms: int = 0
    sectors: List[int] = Field(default_factory=list)
    last_lap_sectors: List[int] = Field(default_factory=list)
    is_in_pit: bool = False

    @field_validator("gas", "brake", "steer", "clutch", mode="before")
    @classmethod
    def _clamp_unit(cls, value: Any) -> float:
        try:
            return min(1.0, max(0.0, float(value)))
        except (TypeError, ValueError):
            return 0.0

    @field_validator("tyre_temp", "tyre_surface", "tyre_wear", "brake_temp", mode="before")
    @classmethod
    def _four_corners(cls, value: Any) -> List[float]:
        return _four_floats(value)

    @field_validator("sectors", "last_lap_sectors", mode="before")
    @classmethod
    def _sectors(cls, value: Any) -> List[int]:
        return _int_list(value)

    @field_validator(
        "speed_kmh", "fuel", "max_fuel", "water_temp", "oil_temp", "dist_m", "norm_pos",
        mode="before",
    )
    @classmethod
    def _number(cls, value: Any) -> float:
        try:
            return float(value)
        except (TypeError, ValueError):
            return 0.0

    @field_validator(
        "gear", "laps_completed", "lap_time_ms", "last_lap_ms", "best_lap_ms",
        "sector_index", "last_sector_ms",
        mode="before",
    )
    @classmethod
    def _gear(cls, value: Any) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return 0

    @field_validator("is_in_pit", mode="before")
    @classmethod
    def _bool(cls, value: Any) -> bool:
        if isinstance(value, bool):
            return value
        try:
            return bool(int(value))
        except (TypeError, ValueError):
            return bool(value)


class CarState(BaseModel):
    """Everything the dashboard knows about one car slot."""

    car_id: int
    driver_name: str = ""
    driver_guid: str = ""
    car_model: str = ""
    car_skin: str = ""
    is_ai: bool = False
    is_connected: bool = True

    pos: Tuple[float, float, float] = (0.0, 0.0, 0.0)
    velocity: Tuple[float, float, float] = (0.0, 0.0, 0.0)
    speed_kmh: float = 0.0
    gear: int = 1
    engine_rpm: int = 0
    normalized_spline_pos: float = 0.0

    has_extended_telemetry: bool = False
    gas: float = 0.0
    brake: float = 0.0
    clutch: float = 0.0
    steer: float = 0.0
    tyre_temp: List[float] = Field(default_factory=lambda: [0.0, 0.0, 0.0, 0.0])
    tyre_surface: List[float] = Field(default_factory=lambda: [0.0, 0.0, 0.0, 0.0])
    tyre_wear: List[float] = Field(default_factory=lambda: [0.0, 0.0, 0.0, 0.0])
    brake_temp: List[float] = Field(default_factory=lambda: [0.0, 0.0, 0.0, 0.0])
    water_temp: float = 0.0
    oil_temp: float = 0.0
    fuel: float = 0.0
    max_fuel: float = 0.0
    fuel_per_lap: float = 0.0

    laps_completed: int = 0
    last_lap_ms: Optional[int] = None
    best_lap_ms: Optional[int] = None

    lap_time_ms: int = 0
    dist_m: float = 0.0
    norm_pos: float = 0.0
    sector_index: int = 0
    last_sector_ms: int = 0
    sectors: List[int] = Field(default_factory=list)
    last_lap_sectors: List[int] = Field(default_factory=list)
    position: int = 0
    is_in_pit: bool = False

    # Internal client-lap / trace bookkeeping (not serialized directly).
    client_laps: int = 0
    max_speed_kmh: float = 0.0
    lap_trace: List[List[float]] = Field(default_factory=list)
    last_trace: List[List[float]] = Field(default_factory=list)
    _lap_start_fuel: Optional[float] = None

    last_server_update: float = Field(default_factory=time.time)
    last_client_update: Optional[float] = None

    def apply_update(self, update: CarUpdate) -> None:
        self.pos = update.pos
        self.velocity = update.velocity
        self.speed_kmh = round(update.speed_kmh, 2)
        self.gear = update.gear
        self.engine_rpm = update.engine_rpm
        self.normalized_spline_pos = round(update.normalized_spline_pos, 6)
        self.max_speed_kmh = max(self.max_speed_kmh, self.speed_kmh)
        # A live ACSP update always means the car is back; during long track
        # loads there can be >15 s between NEW_CONNECTION and the first update,
        # so the timeout in StateManager may have flipped this off.
        self.is_connected = True
        self.last_server_update = time.time()

    def apply_client(self, telemetry: ClientTelemetry) -> None:
        self.gas = round(telemetry.gas, 3)
        self.brake = round(telemetry.brake, 3)
        self.clutch = round(telemetry.clutch, 3)
        self.steer = round(telemetry.steer, 4)
        self.tyre_temp = [round(value, 1) for value in telemetry.tyre_temp]
        self.tyre_surface = [round(value, 1) for value in telemetry.tyre_surface]
        self.tyre_wear = [round(value, 2) for value in telemetry.tyre_wear]
        self.brake_temp = [round(value, 1) for value in telemetry.brake_temp]
        self.water_temp = round(telemetry.water_temp, 1)
        self.oil_temp = round(telemetry.oil_temp, 1)
        self.fuel = round(telemetry.fuel, 2)
        self.max_fuel = round(telemetry.max_fuel, 2)
        self.lap_time_ms = int(telemetry.lap_time_ms)
        self.dist_m = round(telemetry.dist_m, 2)
        self.norm_pos = round(telemetry.norm_pos, 6)
        self.sector_index = int(telemetry.sector_index)
        self.last_sector_ms = int(telemetry.last_sector_ms)
        self.sectors = list(telemetry.sectors)
        self.last_lap_sectors = list(telemetry.last_lap_sectors)
        self.is_in_pit = bool(telemetry.is_in_pit)
        if telemetry.last_lap_ms > 0:
            self.last_lap_ms = int(telemetry.last_lap_ms)
        if telemetry.best_lap_ms > 0:
            self.best_lap_ms = int(telemetry.best_lap_ms)
        if telemetry.lap_time_ms > 0:
            self.lap_time_ms = int(telemetry.lap_time_ms)

        # Track-lap bookkeeping: fuel per lap and a distance-indexed trace for
        # the comparison charts. ``laps_completed`` in the bridge payload is
        # what tells us the previous lap just closed.
        if telemetry.fuel > 0.0:
            if self._lap_start_fuel is None or telemetry.fuel > self._lap_start_fuel + 0.5:
                self._lap_start_fuel = telemetry.fuel
        if telemetry.laps_completed > self.client_laps:
            if (
                self._lap_start_fuel is not None
                and telemetry.fuel > 0.0
                and self._lap_start_fuel > telemetry.fuel
            ):
                self.fuel_per_lap = round(self._lap_start_fuel - telemetry.fuel, 3)
            self._lap_start_fuel = telemetry.fuel
            if self.lap_trace:
                self.last_trace = self.lap_trace
            self.lap_trace = []
            self.max_speed_kmh = 0.0
        self.client_laps = max(self.client_laps, int(telemetry.laps_completed))
        self.lap_trace.append(
            [
                round(telemetry.norm_pos, 5),
                round(telemetry.dist_m, 1),
                round(telemetry.speed_kmh, 1),
                round(telemetry.gas, 3),
                round(telemetry.brake, 3),
            ]
        )
        if len(self.lap_trace) > 2400:
            self.lap_trace = self.lap_trace[::2]
        self.has_extended_telemetry = True
        self.is_connected = True
        self.last_client_update = time.time()

    def drop_client_telemetry(self) -> None:
        self.has_extended_telemetry = False
        self.gas = 0.0
        self.brake = 0.0
        self.clutch = 0.0
        self.steer = 0.0
        self.tyre_temp = [0.0, 0.0, 0.0, 0.0]
        self.tyre_surface = [0.0, 0.0, 0.0, 0.0]
        self.tyre_wear = [0.0, 0.0, 0.0, 0.0]
        self.brake_temp = [0.0, 0.0, 0.0, 0.0]
        self.water_temp = 0.0
        self.oil_temp = 0.0
        self.sectors = []
        self.last_lap_sectors = []

    def record_lap(self, lap: LapCompleted) -> None:
        self.laps_completed += 1
        self.last_lap_ms = lap.lap_time_ms
        if self.best_lap_ms is None or lap.lap_time_ms < self.best_lap_ms:
            self.best_lap_ms = lap.lap_time_ms

    def to_dict(self) -> Dict[str, Any]:
        return {
            "car_id": self.car_id,
            "driver_name": self.driver_name,
            "driver_guid": self.driver_guid,
            "car_model": self.car_model,
            "car_skin": self.car_skin,
            "is_ai": self.is_ai,
            "is_connected": self.is_connected,
            "pos": list(self.pos),
            "velocity": list(self.velocity),
            "speed_kmh": self.speed_kmh,
            "gear": self.gear,
            "gear_label": gear_label(self.gear),
            "engine_rpm": self.engine_rpm,
            "normalized_spline_pos": self.normalized_spline_pos,
            "has_extended_telemetry": self.has_extended_telemetry,
            "gas": self.gas,
            "brake": self.brake,
            "clutch": self.clutch,
            "steer": self.steer,
            "tyre_temp": list(self.tyre_temp),
            "tyre_surface": list(self.tyre_surface),
            "tyre_wear": list(self.tyre_wear),
            "brake_temp": list(self.brake_temp),
            "water_temp": self.water_temp,
            "oil_temp": self.oil_temp,
            "fuel": self.fuel,
            "max_fuel": self.max_fuel,
            "fuel_per_lap": self.fuel_per_lap,
            "laps_completed": self.laps_completed,
            "last_lap_ms": self.last_lap_ms,
            "best_lap_ms": self.best_lap_ms,
            "lap_time_ms": self.lap_time_ms,
            "dist_m": self.dist_m,
            "norm_pos": self.norm_pos,
            "sector_index": self.sector_index,
            "last_sector_ms": self.last_sector_ms,
            "sectors": list(self.sectors),
            "last_lap_sectors": list(self.last_lap_sectors),
            "position": self.position,
            "is_in_pit": self.is_in_pit,
            "max_speed_kmh": round(self.max_speed_kmh, 1),
        }


class TrackMeta(BaseModel):
    """Result of resolving ``map.png`` + ``data/map.ini`` for a track."""

    track: str
    track_config: str = ""
    width: int = 2048
    height: int = 2048
    x_offset: float = 1024.0
    z_offset: float = 1024.0
    scale_factor: float = 1.0
    has_map_image: bool = False
    fallback: bool = True

    def to_dict(self) -> Dict[str, Any]:
        return self.model_dump()

