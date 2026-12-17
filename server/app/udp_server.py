"""AssettoServer UDP plugin listener and ACSP packet decoder.

Wire format (little endian) is the reference ACSP protocol used by the AC
dedicated server and AssettoServer's UDP plugin. Every packet starts with a
single ``uint8`` event id; strings are length-prefixed (one byte count of
characters) and either UTF-32LE (``char * 4``) or plain ASCII.

Event ids::

    50 NEW_SESSION      51 NEW_CONNECTION    52 CONNECTION_CLOSED
    53 CAR_UPDATE       54 CAR_INFO          55 END_SESSION
    56 VERSION          57 CHAT              58 CLIENT_LOADED
    59 SESSION_INFO     60 ERROR             73 LAP_COMPLETED
    130 CLIENT_EVENT

Command ids sent to the server::

    200 REALTIMEPOS_INTERVAL   201 GET_CAR_INFO   204 GET_SESSION_INFO
"""

from __future__ import annotations

import asyncio
import logging
import struct
import time
from typing import Any, Callable, Dict, Optional, Tuple

from .config import Settings
from .models import CarUpdate, ConnectionInfo, LapCompleted, SessionInfo
from .state_manager import StateManager

LOG = logging.getLogger(__name__)

# Event ids (server -> plugin).
ACSP_NEW_SESSION = 50
ACSP_NEW_CONNECTION = 51
ACSP_CONNECTION_CLOSED = 52
ACSP_CAR_UPDATE = 53
ACSP_CAR_INFO = 54
ACSP_END_SESSION = 55
ACSP_VERSION = 56
ACSP_CHAT = 57
ACSP_CLIENT_LOADED = 58
ACSP_SESSION_INFO = 59
ACSP_ERROR = 60
ACSP_LAP_COMPLETED = 73
ACSP_CLIENT_EVENT = 130

# Command ids (plugin -> server).
ACSP_REALTIMEPOS_INTERVAL = 200
ACSP_GET_CAR_INFO = 201
ACSP_GET_SESSION_INFO = 204


class ProtocolError(ValueError):
    """Raised when a datagram is shorter or shaped differently than expected."""


class BufferReader:
    """Bounds-checked cursor over one datagram."""

    __slots__ = ("_data", "_offset")

    def __init__(self, data: bytes) -> None:
        self._data = data
        self._offset = 0

    @property
    def remaining(self) -> int:
        return len(self._data) - self._offset

    def _take(self, size: int) -> bytes:
        if size < 0 or self._offset + size > len(self._data):
            raise ProtocolError(
                f"need {size} bytes at offset {self._offset}, only {self.remaining} left"
            )
        chunk = self._data[self._offset : self._offset + size]
        self._offset += size
        return chunk

    def u8(self) -> int:
        return struct.unpack("<B", self._take(1))[0]

    def u16(self) -> int:
        return struct.unpack("<H", self._take(2))[0]

    def u32(self) -> int:
        return struct.unpack("<I", self._take(4))[0]

    def f32(self) -> float:
        return struct.unpack("<f", self._take(4))[0]

    def vec3(self) -> Tuple[float, float, float]:
        return struct.unpack("<3f", self._take(12))

    def string_utf32(self) -> str:
        length = self.u8()
        raw = self._take(length * 4)
        return raw.decode("utf-32-le", errors="replace").rstrip("\x00")

    def string_ascii(self) -> str:
        length = self.u8()
        raw = self._take(length)
        return raw.decode("ascii", errors="replace").rstrip("\x00")


def parse_session_info(reader: BufferReader) -> SessionInfo:
    return SessionInfo(
        protocol_version=reader.u8(),
        session_index=reader.u8(),
        current_session_index=reader.u8(),
        session_count=reader.u8(),
        server_name=reader.string_utf32(),
        track=reader.string_ascii(),
        track_config=reader.string_ascii(),
        name=reader.string_ascii(),
        session_type=reader.u8(),
        time=reader.u16(),
        laps=reader.u16(),
        wait_time=reader.u16(),
        ambient_temp=reader.u8(),
        road_temp=reader.u8(),
        weather_graphics=reader.string_ascii(),
        elapsed_ms=reader.u32(),
    )


def parse_connection_info(reader: BufferReader) -> ConnectionInfo:
    return ConnectionInfo(
        driver_name=reader.string_utf32(),
        driver_guid=reader.string_utf32(),
        car_id=reader.u8(),
        car_model=reader.string_ascii(),
        car_skin=reader.string_ascii(),
    )


def parse_car_update(reader: BufferReader) -> CarUpdate:
    car_id = reader.u8()
    pos = reader.vec3()
    velocity = reader.vec3()
    gear = reader.u8()
    engine_rpm = reader.u16()
    spline = reader.f32()
    speed_kmh = (velocity[0] ** 2 + velocity[1] ** 2 + velocity[2] ** 2) ** 0.5 * 3.6
    return CarUpdate(
        car_id=car_id,
        pos=pos,
        velocity=velocity,
        gear=gear,
        engine_rpm=engine_rpm,
        normalized_spline_pos=spline,
        speed_kmh=speed_kmh,
    )


def parse_lap_completed(reader: BufferReader) -> LapCompleted:
    car_id = reader.u8()
    lap_time = reader.u32()
    cuts = reader.u8()
    # Leaderboard block: count byte, then 8 bytes per car, then grip level.
    if reader.remaining >= 1:
        entries = reader.u8()
        for _ in range(entries):
            if reader.remaining < 8:
                break
            reader.u8()
            reader.u32()
            reader.u16()
            reader.u8()
    grip = reader.f32() if reader.remaining >= 4 else 0.0
    return LapCompleted(car_id=car_id, lap_time_ms=lap_time, cuts=cuts, grip_level=grip)


def parse_packet(data: bytes) -> Optional[Tuple[str, Any]]:
    """Decode one datagram into ``(kind, model)`` or ``None`` when irrelevant."""

    if len(data) < 2:
        return None

    reader = BufferReader(data)
    event = reader.u8()

    if event in (ACSP_NEW_SESSION, ACSP_SESSION_INFO):
        return "session", parse_session_info(reader)
    if event == ACSP_NEW_CONNECTION:
        return "connection_new", parse_connection_info(reader)
    if event == ACSP_CONNECTION_CLOSED:
        return "connection_closed", parse_connection_info(reader)
    if event == ACSP_CAR_UPDATE:
        return "car_update", parse_car_update(reader)
    if event == ACSP_LAP_COMPLETED:
        return "lap", parse_lap_completed(reader)
    return None


def build_realtime_report(interval_ms: int) -> bytes:
    return struct.pack("<BH", ACSP_REALTIMEPOS_INTERVAL, max(0, min(65535, int(interval_ms))))


def build_session_info_request(index: int = 0) -> bytes:
    return struct.pack("<BH", ACSP_GET_SESSION_INFO, max(0, min(65535, int(index))))


def build_car_info_request(car_id: int) -> bytes:
    return struct.pack("<BB", ACSP_GET_CAR_INFO, max(0, min(255, int(car_id))))


class AcUdpListener(asyncio.DatagramProtocol):
    """Binds ``LOCAL_PLUGIN_PORT`` and drives the state manager."""

    def __init__(self, settings: Settings, state: StateManager) -> None:
        self._settings = settings
        self._state = state
        self._transport: Optional[asyncio.DatagramTransport] = None
        self._server_addr = (settings.ac_server_udp_host, settings.ac_server_udp_port)
        self._last_packet_at: float = 0.0
        self._stats: Dict[str, int] = {"received": 0, "parsed": 0, "ignored": 0, "errors": 0}
        self._tasks: set[asyncio.Task[Any]] = set()

    # ------------------------------------------------------------- lifecycle

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self._transport = transport  # type: ignore[assignment]
        LOG.info(
            "ACSP listener bound on UDP %s:%s (server %s:%s)",
            "0.0.0.0",
            self._settings.local_plugin_port,
            *self._server_addr,
        )
        self.handshake()

    def connection_lost(self, exc: Optional[Exception]) -> None:
        if exc is not None:
            LOG.warning("ACSP listener closed: %s", exc)

    def _send(self, payload: bytes) -> None:
        if self._transport is None:
            return
        try:
            self._transport.sendto(payload, self._server_addr)
        except OSError as exc:  # pragma: no cover - socket level failure
            LOG.debug("UDP send failed: %s", exc)

    def handshake(self) -> None:
        """Ask for the current session and enable the 100 ms car report."""

        self._send(build_session_info_request())
        self._send(build_realtime_report(self._settings.realtime_interval_ms))
        LOG.info("Sent ACSP handshake + realtime report (%s ms)", self._settings.realtime_interval_ms)

    def request_state(self) -> None:
        """Re-assert the report after silence so AssettoServer reconnects."""

        self.handshake()

    # ---------------------------------------------------------------- incoming

    def datagram_received(self, data: bytes, addr: Any) -> None:
        self._stats["received"] += 1
        self._last_packet_at = time.monotonic()

        try:
            parsed = parse_packet(data)
        except ProtocolError as exc:
            self._stats["errors"] += 1
            LOG.debug("Dropped malformed ACSP packet from %s: %s", addr, exc)
            return
        except Exception as exc:  # pragma: no cover - defensive
            self._stats["errors"] += 1
            LOG.warning("Unexpected ACSP parse failure: %s", exc)
            return

        if parsed is None:
            self._stats["ignored"] += 1
            return

        self._stats["parsed"] += 1
        kind, model = parsed
        self._dispatch(kind, model)

    def _dispatch(self, kind: str, model: Any) -> None:
        coro: Callable[[], Any]
        if kind == "session":
            coro = lambda: self._state.handle_session_info(model)
        elif kind == "connection_new":
            coro = lambda: self._state.handle_new_connection(model)
        elif kind == "connection_closed":
            coro = lambda: self._state.handle_connection_closed(model)
        elif kind == "car_update":
            coro = lambda: self._state.handle_car_update(model)
        elif kind == "lap":
            coro = lambda: self._state.handle_lap_completed(model)
        else:  # pragma: no cover - parse_packet already filters
            return

        task = asyncio.ensure_future(coro())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    # ----------------------------------------------------------------- stats

    def stats(self) -> Dict[str, Any]:
        return {
            **self._stats,
            "silence_s": round(time.monotonic() - self._last_packet_at, 2) if self._last_packet_at else None,
        }


async def keepalive_loop(listener: AcUdpListener, settings: Settings) -> None:
    """Re-send the handshake when the plugin has been silent for a while."""

    while True:
        await asyncio.sleep(max(1.0, settings.keepalive_interval_s))
        silence = time.monotonic() - listener._last_packet_at
        if silence >= settings.keepalive_interval_s:
            LOG.info("No ACSP traffic for %.1fs, re-sending handshake", silence)
            listener.request_state()
