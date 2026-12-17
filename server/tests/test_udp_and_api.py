"""End-to-end tests for ACSP parsing, client merging, storage and the HTTP API."""

from __future__ import annotations

import asyncio
import json
import struct
import time
from pathlib import Path
from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.database import Database
from app.main import create_app
from app.models import ClientTelemetry, ConnectionInfo, LapCompleted
from app.state_manager import StateManager
from app.udp_client_ingest import parse_client_payload
from app.udp_server import (
    ACSP_CAR_UPDATE,
    ACSP_CONNECTION_CLOSED,
    ACSP_LAP_COMPLETED,
    ACSP_NEW_CONNECTION,
    ACSP_NEW_SESSION,
    ACSP_SESSION_INFO,
    AcUdpListener,
    build_car_info_request,
    build_realtime_report,
    parse_packet,
)

# --------------------------------------------------------------------- builders


def u8(value: int) -> bytes:
    return struct.pack("<B", value)


def u16(value: int) -> bytes:
    return struct.pack("<H", value)


def u32(value: int) -> bytes:
    return struct.pack("<I", value)


def f32(value: float) -> bytes:
    return struct.pack("<f", value)


def str_w(value: str) -> bytes:
    return u8(len(value)) + value.encode("utf-32-le")


def str_a(value: str) -> bytes:
    raw = value.encode("ascii")
    return u8(len(raw)) + raw


def session_packet(event: int = ACSP_NEW_SESSION, track: str = "ks_barcelona", config: str = "layout_gp") -> bytes:
    return b"".join(
        [
            u8(event),
            u8(4),  # protocol version
            u8(0),  # session index
            u8(0),  # current session index
            u8(3),  # session count
            str_w("Test Server Practice"),
            str_a(track),
            str_a(config),
            str_a("Practice"),
            u8(1),
            u16(30),
            u16(0),
            u16(60),
            u8(22),
            u8(31),
            str_a("3_clear"),
            u32(120000),
        ]
    )


def connection_packet(event: int = ACSP_NEW_CONNECTION, name: str = "Shelter", guid: str = "76561198000000001") -> bytes:
    return b"".join(
        [
            u8(event),
            str_w(name),
            str_w(guid),
            u8(3),  # car_id
            str_a("ks_ferrari_488_gt3"),
            str_a("01_red"),
        ]
    )


def car_update_packet(
    car_id: int = 3,
    pos: tuple = (10.0, -2.5, 40.0),
    velocity: tuple = (6.0, 0.0, 8.0),
    gear: int = 4,
    rpm: int = 7200,
    spline: float = 0.42,
) -> bytes:
    return b"".join(
        [
            u8(ACSP_CAR_UPDATE),
            u8(car_id),
            struct.pack("<3f", *pos),
            struct.pack("<3f", *velocity),
            u8(gear),
            u16(rpm),
            f32(spline),
        ]
    )


def lap_packet(car_id: int = 3, lap_ms: int = 102345, cuts: int = 1) -> bytes:
    return b"".join(
        [
            u8(ACSP_LAP_COMPLETED),
            u8(car_id),
            u32(lap_ms),
            u8(cuts),
            u8(1),  # one leaderboard entry
            u8(car_id),
            u32(lap_ms),
            u16(4),
            u8(1),
            f32(0.98),
        ]
    )


# ------------------------------------------------------------------- fixtures


def make_settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        database_path=str(tmp_path / "sessions.db"),
        ac_content_path=str(tmp_path / "content"),
        local_plugin_port=0,
        client_ingest_port=0,
    )


@pytest.fixture()
def client(tmp_path: Path) -> Any:
    app = create_app(make_settings(tmp_path), enable_network=False)
    with TestClient(app) as test_client:
        yield test_client


async def _fresh_state(tmp_path: Path) -> tuple:
    settings = make_settings(tmp_path)
    db = Database(settings.database_path)
    await db.connect()
    return db, StateManager(db, settings)


# --------------------------------------------------------------- packet parsing


def test_parse_car_update_binary_layout() -> None:
    parsed = parse_packet(car_update_packet())
    assert parsed is not None
    kind, update = parsed
    assert kind == "car_update"
    assert update.car_id == 3
    assert update.pos == pytest.approx((10.0, -2.5, 40.0), rel=1e-5)
    assert update.velocity == pytest.approx((6.0, 0.0, 8.0), rel=1e-5)
    assert update.gear == 4
    assert update.engine_rpm == 7200
    assert update.normalized_spline_pos == pytest.approx(0.42, rel=1e-5)
    # |v| = 10 m/s -> 36 km/h
    assert update.speed_kmh == pytest.approx(36.0, rel=1e-3)


def test_parse_session_info_and_new_session() -> None:
    for event in (ACSP_NEW_SESSION, ACSP_SESSION_INFO):
        parsed = parse_packet(session_packet(event))
        assert parsed is not None
        kind, info = parsed
        assert kind == "session"
        assert info.track == "ks_barcelona"
        assert info.track_config == "layout_gp"
        assert info.server_name == "Test Server Practice"
        assert info.session_type == 1
        assert info.ambient_temp == 22
        assert info.road_temp == 31
        assert info.elapsed_ms == 120000


def test_parse_new_connection_and_closed() -> None:
    parsed = parse_packet(connection_packet())
    assert parsed is not None
    kind, conn = parsed
    assert kind == "connection_new"
    assert conn.driver_name == "Shelter"
    assert conn.driver_guid == "76561198000000001"
    assert conn.car_id == 3
    assert conn.car_model == "ks_ferrari_488_gt3"
    assert conn.is_ai is False

    ai = parse_packet(connection_packet(ACSP_CONNECTION_CLOSED, name="AI_Racer", guid=""))
    assert ai is not None
    assert ai[0] == "connection_closed"
    assert ai[1].is_ai is True


def test_parse_lap_completed() -> None:
    parsed = parse_packet(lap_packet())
    assert parsed is not None
    kind, lap = parsed
    assert kind == "lap"
    assert lap.car_id == 3
    assert lap.lap_time_ms == 102345
    assert lap.cuts == 1
    assert lap.grip_level == pytest.approx(0.98, rel=1e-5)


def test_parse_rejects_truncated_packet() -> None:
    assert parse_packet(b"") is None
    truncated = car_update_packet()[:10]
    try:
        parse_packet(truncated)
    except ValueError:
        pass
    else:  # pragma: no cover - a truncated frame must never be accepted silently
        raise AssertionError("truncated car update should raise ProtocolError")


def test_command_builders() -> None:
    assert build_realtime_report(100) == struct.pack("<BH", 200, 100)
    assert build_car_info_request(3) == struct.pack("<BB", 201, 3)


# ----------------------------------------------------------------- client merge


def test_client_payload_validation() -> None:
    good = json.dumps(
        {
            "guid": "76561198000000001",
            "driver": "Shelter",
            "gas": 0.8,
            "brake": 0.1,
            "speed_kmh": 142.5,
            "gear": 5,
            "tyre_temp": [80.1, 81.0, 79.4, 78.8],
            "fuel": 32.4,
            "max_fuel": 60.0,
        }
    ).encode()
    parsed = parse_client_payload(good)
    assert parsed is not None
    assert parsed.gas == pytest.approx(0.8)
    assert parsed.tyre_temp == pytest.approx([80.1, 81.0, 79.4, 78.8])

    assert parse_client_payload(b"{not json") is None
    assert parse_client_payload(b'{"gas": 0.5}') is None  # no identity: unusable
    clamped = parse_client_payload(b'{"driver":"X","gas":4.2,"brake":-1,"tyre_temp":[1]}')
    assert clamped is not None
    assert clamped.gas == 1.0 and clamped.brake == 0.0
    assert clamped.tyre_temp == [1.0, 0.0, 0.0, 0.0]


def test_state_manager_merges_client_telemetry(tmp_path: Path) -> None:
    async def scenario() -> Dict[str, Any]:
        db, state = await _fresh_state(tmp_path)
        try:
            await state.handle_session_info(parse_packet(session_packet())[1])
            await state.handle_new_connection(parse_packet(connection_packet())[1])
            await state.handle_car_update(parse_packet(car_update_packet())[1])

            matched = await state.apply_client_telemetry(
                ClientTelemetry(
                    guid="76561198000000001",
                    driver="Shelter",
                    gas=0.75,
                    brake=0.0,
                    tyre_temp=[88.0, 89.0, 84.0, 85.0],
                    fuel=41.5,
                    max_fuel=60.0,
                )
            )
            assert matched is True
            snapshot = state.snapshot()
            assert snapshot["session"]["track"] == "ks_barcelona"

            car = snapshot["cars"][0]
            assert car["driver_name"] == "Shelter"
            assert car["speed_kmh"] == pytest.approx(36.0, rel=1e-3)
            assert car["gear_label"] == "3"  # ACSP gear 4 == third gear
            assert car["has_extended_telemetry"] is True
            assert car["gas"] == pytest.approx(0.75)
            assert car["fuel"] == pytest.approx(41.5)

            # Stale client packets must drop the extended gauges, keep map data.
            state._cars[3].last_client_update = time.time() - 10.0
            stale = state.snapshot()["cars"][0]
            assert stale["has_extended_telemetry"] is False
            assert stale["gas"] == 0.0
            assert stale["speed_kmh"] == pytest.approx(36.0, rel=1e-3)

            unmatched = await state.apply_client_telemetry(ClientTelemetry(guid="unknown", driver="Ghost"))
            assert unmatched is False
            return snapshot
        finally:
            await db.close()

    asyncio.run(scenario())


def test_ai_and_human_flags(tmp_path: Path) -> None:
    async def scenario() -> None:
        db, state = await _fresh_state(tmp_path)
        try:
            await state.handle_new_connection(
                parse_packet(connection_packet(name="AI_Driver", guid=""))[1]
            )
            snapshot = state.snapshot()
            assert snapshot["counts"] == {"human": 0, "ai": 1}
            assert snapshot["cars"][0]["is_ai"] is True
        finally:
            await db.close()

    asyncio.run(scenario())


def test_restore_player_rebuilds_identity_after_restart(tmp_path: Path) -> None:
    async def scenario() -> None:
        db, state = await _fresh_state(tmp_path)
        try:
            # After an ac-livedash restart only ACSP car updates arrive: a
            # car with no driver identity is created first.
            await state.handle_car_update(parse_packet(car_update_packet(car_id=2))[1])
            await state.restore_player(2, "Shelter", "bmw_1m", "")
            matched = await state.apply_client_telemetry(
                ClientTelemetry(guid="", driver="Shelter", fuel=30.0, max_fuel=45.0)
            )
            assert matched is True
            snap = state.snapshot()
            assert snap["counts"] == {"human": 1, "ai": 0}
            car = snap["cars"][0]
            assert car["is_connected"] is True
            assert car["is_ai"] is False
            assert car["driver_name"] == "Shelter"
            assert car["car_model"] == "bmw_1m"
            assert car["has_extended_telemetry"] is True
        finally:
            await db.close()

    asyncio.run(scenario())


def test_car_reconnects_after_long_track_load_timeout(tmp_path: Path) -> None:
    async def scenario() -> None:
        db, state = await _fresh_state(tmp_path)
        try:
            await state.handle_new_connection(parse_packet(connection_packet())[1])
            # Simulate a 20 s track load: no ACSP update arrives, so the
            # timeout marks the car offline.
            state._cars[3].last_server_update = time.time() - 20.0
            offline = state.snapshot()
            assert offline["counts"] == {"human": 0, "ai": 0}
            assert offline["cars"][0]["is_connected"] is False

            # The first update after loading must bring the car back online.
            await state.handle_car_update(parse_packet(car_update_packet())[1])
            online = state.snapshot()
            assert online["counts"] == {"human": 1, "ai": 0}
            assert online["cars"][0]["is_connected"] is True

            # Client telemetry also revives a car marked offline by a gap.
            state._cars[3].is_connected = False
            matched = await state.apply_client_telemetry(
                ClientTelemetry(guid="76561198000000001", driver="Shelter", fuel=30.0, max_fuel=45.0)
            )
            assert matched is True
            revived = state.snapshot()
            assert revived["cars"][0]["is_connected"] is True
        finally:
            await db.close()

    asyncio.run(scenario())


# --------------------------------------------------------------------- storage


def test_database_records_sessions_laps_and_frames(tmp_path: Path) -> None:
    async def scenario() -> None:
        db, state = await _fresh_state(tmp_path)
        try:
            await state.handle_session_info(parse_packet(session_packet())[1])
            await state.handle_new_connection(parse_packet(connection_packet())[1])
            await state.handle_car_update(parse_packet(car_update_packet())[1])
            await state.handle_lap_completed(parse_packet(lap_packet())[1])

            assert await state.maybe_sample_frame(force=True) is True
            assert await state.maybe_sample_frame(force=True) is True

            session_id = state.session_id
            assert session_id is not None

            sessions = await db.list_sessions()
            assert sessions[0]["id"] == session_id
            assert sessions[0]["track"] == "ks_barcelona"
            assert sessions[0]["track_config"] == "layout_gp"
            assert sessions[0]["lap_count"] == 1
            assert sessions[0]["frame_count"] == 2
            assert sessions[0]["active"] is True

            laps = await db.get_laps(session_id)
            assert laps[0]["lap_time_ms"] == 102345
            assert laps[0]["driver_name"] == "Shelter"
            assert laps[0]["cuts"] == 1

            frames = await db.get_frames(session_id)
            assert len(frames) == 2
            assert frames[0]["state"]["cars"][0]["car_id"] == 3
            assert frames[1]["elapsed_ms"] >= frames[0]["elapsed_ms"]
        finally:
            await db.close()

    asyncio.run(scenario())


def test_first_human_keeps_the_session_row(tmp_path: Path) -> None:
    """Server start opens a row; the first driver must not spawn a second one."""

    async def scenario() -> None:
        db, state = await _fresh_state(tmp_path)
        try:
            await state.handle_session_info(parse_packet(session_packet())[1])
            opened = state.session_id
            await state.handle_new_connection(parse_packet(connection_packet())[1])
            assert state.session_id == opened

            # Everyone leaves, then a new driver arrives: that is a new stint.
            await state.handle_connection_closed(
                parse_packet(connection_packet(ACSP_CONNECTION_CLOSED))[1]
            )
            state._disconnected.clear()
            state._cars.clear()
            await state.handle_new_connection(
                parse_packet(connection_packet(name="Second", guid="76561198000000002"))[1]
            )
            assert state.session_id != opened
            assert len(await db.list_sessions()) == 2
        finally:
            await db.close()

    asyncio.run(scenario())


def test_track_change_starts_new_session(tmp_path: Path) -> None:
    async def scenario() -> None:
        db, state = await _fresh_state(tmp_path)
        try:
            await state.handle_session_info(parse_packet(session_packet())[1])
            first = state.session_id
            await state.handle_session_info(
                parse_packet(session_packet(track="ks_monza", config="layout_1"))[1]
            )
            second = state.session_id
            assert first != second
            sessions = await db.list_sessions()
            assert {row["track"] for row in sessions} == {"ks_barcelona", "ks_monza"}
            ids = {row["id"]: row for row in sessions}
            assert ids[first]["active"] is False
            assert ids[second]["active"] is True
        finally:
            await db.close()

    asyncio.run(scenario())


# ------------------------------------------------------------------- HTTP API


def test_api_sessions_and_history(client: TestClient) -> None:
    response = client.get("/api/sessions")
    assert response.status_code == 200
    assert response.json() == {"sessions": []}

    missing = client.get("/api/sessions/999/frames")
    assert missing.status_code == 404


def test_api_track_meta_and_fallback_map(client: TestClient, tmp_path: Path) -> None:
    meta = client.get("/api/track/ks_barcelona/meta", params={"config": "layout_gp"})
    assert meta.status_code == 200
    body = meta.json()
    assert body["track"] == "ks_barcelona"
    assert body["fallback"] is True
    assert body["has_map_image"] is False
    assert body["width"] == 2048 and body["height"] == 2048

    image = client.get("/api/track/ks_barcelona/map.png", params={"config": "layout_gp"})
    assert image.status_code == 200
    assert image.headers["content-type"].startswith("image/svg+xml")
    assert image.content.startswith(b"<svg")


def test_api_track_meta_uses_map_ini(client: TestClient, tmp_path: Path) -> None:
    track_dir = tmp_path / "content" / "tracks" / "ks_monza" / "layout_1"
    (track_dir / "data").mkdir(parents=True)
    (track_dir / "map.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (track_dir / "data" / "map.ini").write_text(
        "[PARAMETERS]\nWIDTH=1024\nHEIGHT=512\nX_OFFSET=-250\nZ_OFFSET=120\nSCALE_FACTOR=0.5\n",
        encoding="utf-8",
    )

    body = client.get("/api/track/ks_monza/meta", params={"config": "layout_1"}).json()
    assert body["has_map_image"] is True
    assert body["fallback"] is False
    assert body["width"] == 1024 and body["height"] == 512
    assert body["x_offset"] == pytest.approx(-250.0)
    assert body["z_offset"] == pytest.approx(120.0)
    assert body["scale_factor"] == pytest.approx(0.5)


def test_api_track_route_accepts_csp_prefixed_names(client: TestClient, tmp_path: Path) -> None:
    """AssettoServer reports ``csp/2651/../ks_monza66``; the route must survive it."""

    track_dir = tmp_path / "content" / "tracks" / "ks_monza66" / "full"
    (track_dir / "data").mkdir(parents=True)
    (track_dir / "map.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (track_dir / "data" / "map.ini").write_text(
        "[PARAMETERS]\nWIDTH=831\nHEIGHT=1525\nX_OFFSET=252.683\nZ_OFFSET=1311.72\nSCALE_FACTOR=1.6\n",
        encoding="utf-8",
    )

    prefixed = "csp/2651/../ks_monza66"
    meta = client.get(f"/api/track/{prefixed}/meta")
    assert meta.status_code == 200
    body = meta.json()
    assert body["track"] == "ks_monza66"
    # No CONFIG_TRACK on the server: the loader must pick the layout folder.
    assert body["track_config"] == "full"
    assert body["has_map_image"] is True
    assert body["width"] == 831

    image = client.get(f"/api/track/{prefixed}/map.png")
    assert image.status_code == 200
    assert image.headers["content-type"] == "image/png"


def test_open_sessions_are_closed_on_start(tmp_path: Path) -> None:
    """A restart must not leave the previous session row marked active."""

    async def scenario() -> None:
        db, state = await _fresh_state(tmp_path)
        await state.handle_session_info(parse_packet(session_packet())[1])
        opened = state.session_id
        assert opened is not None
        await db.close()

        reopened = Database(str(tmp_path / "sessions.db"))
        await reopened.connect()
        try:
            assert await reopened.close_open_sessions() == 1
            rows = await reopened.list_sessions()
            assert rows[0]["active"] is False
            assert await reopened.close_open_sessions() == 0
        finally:
            await reopened.close()

    asyncio.run(scenario())


def test_index_and_health(client: TestClient) -> None:
    page = client.get("/")
    assert page.status_code == 200
    assert "AC Pitwall" in page.text or "AC Live Telemetry" in page.text

    health = client.get("/api/health").json()
    assert health["status"] == "ok"
    assert health["network_enabled"] is False


def test_websocket_pushes_snapshot(client: TestClient) -> None:
    with client.websocket_connect("/ws/live") as ws:
        payload: Dict[str, Any] = ws.receive_json()
    assert payload["type"] == "state"
    assert payload["session"]["track"] == ""
    assert payload["cars"] == []
    assert payload["counts"] == {"human": 0, "ai": 0}


# ---------------------------------------------------------------- UDP transport


def test_udp_listener_feeds_state_manager(tmp_path: Path) -> None:
    async def scenario() -> None:
        db, state = await _fresh_state(tmp_path)
        settings = make_settings(tmp_path)
        loop = asyncio.get_running_loop()
        transport, listener = await loop.create_datagram_endpoint(
            lambda: AcUdpListener(settings, state),
            local_addr=("127.0.0.1", 0),
        )
        try:
            sock = transport.get_extra_info("socket")
            port = sock.getsockname()[1]

            sender = loop.create_datagram_endpoint(
                asyncio.DatagramProtocol, local_addr=("127.0.0.1", 0)
            )
            sender_transport, _ = await sender

            sender_transport.sendto(
                session_packet(), ("127.0.0.1", port)
            )
            sender_transport.sendto(
                connection_packet(), ("127.0.0.1", port)
            )
            sender_transport.sendto(
                car_update_packet(), ("127.0.0.1", port)
            )
            await asyncio.sleep(0.25)

            snapshot = state.snapshot()
            assert snapshot["session"]["track"] == "ks_barcelona"
            assert len(snapshot["cars"]) == 1
            assert snapshot["cars"][0]["speed_kmh"] == pytest.approx(36.0, rel=1e-3)
            assert listener.stats()["parsed"] >= 3
            sender_transport.close()
        finally:
            transport.close()
            await db.close()

    asyncio.run(scenario())


# ------------------------------------------------------- extended pitwall data


def test_extended_bridge_payload_fields() -> None:
    payload = {
        "guid": "76561198000000001",
        "driver": "Shelter",
        "gas": 0.9,
        "brake": 0.05,
        "clutch": 0.0,
        "steer": -0.12,
        "speed_kmh": 151.0,
        "gear": 5,
        "tyre_temp": [86.0, 87.0, 82.0, 83.0],
        "tyre_surface": [91.5, 92.0, 88.0, 89.0],
        "tyre_wear": [12.5, 13.0, 8.0, 9.5],
        "brake_temp": [420.0, 431.0, 310.0, 300.0],
        "fuel": 33.2,
        "max_fuel": 45.0,
        "laps_completed": 4,
        "lap_time_ms": 81234,
        "last_lap_ms": 80500,
        "best_lap_ms": 79812,
        "dist_m": 1830.4,
        "norm_pos": 0.73,
        "sector_index": 2,
        "last_sector_ms": 27100,
        "sectors": [26100, 26900],
        "last_lap_sectors": [26010, 26800, 27702],
        "is_in_pit": 0,
    }
    parsed = parse_client_payload(json.dumps(payload).encode())
    assert parsed is not None
    assert parsed.tyre_surface == pytest.approx([91.5, 92.0, 88.0, 89.0])
    assert parsed.tyre_wear == pytest.approx([12.5, 13.0, 8.0, 9.5])
    assert parsed.brake_temp == pytest.approx([420.0, 431.0, 310.0, 300.0])
    assert parsed.last_lap_sectors == [26010, 26800, 27702]
    assert parsed.dist_m == pytest.approx(1830.4)
    assert parsed.is_in_pit is False


def test_lap_trace_sectors_and_positions(tmp_path: Path) -> None:
    async def scenario() -> None:
        db, state = await _fresh_state(tmp_path)
        try:
            await state.handle_session_info(parse_packet(session_packet())[1])
            await state.handle_new_connection(parse_packet(connection_packet())[1])
            await state.handle_car_update(parse_packet(car_update_packet())[1])
            # A second human further back on the spline.
            second = ConnectionInfo(driver_name="Friend", driver_guid="76561198000000002", car_id=5, car_model="ks_mazda_miata")
            await state.handle_new_connection(second)

            for lap in range(1, 3):
                await state.apply_client_telemetry(
                    ClientTelemetry(
                        guid="76561198000000001",
                        driver="Shelter",
                        speed_kmh=120.0,
                        gas=1.0,
                        fuel=40.0 - lap,
                        max_fuel=45.0,
                        laps_completed=lap,
                        last_lap_ms=80000 + lap * 10,
                        best_lap_ms=80000,
                        dist_m=100.0,
                        norm_pos=0.35 + lap * 0.01,
                        sectors=[26000, 27000],
                        last_lap_sectors=[26000, 27000, 28000],
                    )
                )
                state._cars[3].last_client_update = time.time()
                await state.handle_lap_completed(
                    LapCompleted(car_id=3, lap_time_ms=80000 + lap * 10, cuts=0)
                )

            snapshot = state.snapshot()
            assert snapshot["cars"][0]["position"] == 1
            assert snapshot["cars"][1]["position"] == 2
            assert snapshot["cars"][0]["tyre_surface"] == [0.0, 0.0, 0.0, 0.0]
            assert snapshot["cars"][0]["fuel_per_lap"] > 0

            laps = await db.get_laps(state.session_id)
            assert [lap["sectors"] for lap in laps] == [[26000, 27000, 28000], [26000, 27000, 28000]]
            assert laps[0]["s1_ms"] == 26000 and laps[0]["s3_ms"] == 28000

            traces = await db.get_lap_traces(state.session_id)
            assert len(traces) >= 1
            assert traces[0]["trace"]
            live = state.live_traces()
            assert len(live["traces"]) == 2
            assert live["traces"][0]["last_lap_sectors"] == [26000, 27000, 28000]
        finally:
            await db.close()

    asyncio.run(scenario())


def test_trace_and_lap_endpoints(tmp_path: Path) -> None:
    app = create_app(make_settings(tmp_path), enable_network=False)
    with TestClient(app) as test_client:
        state = app.state.state_manager

        async def seed() -> int:
            await state.handle_session_info(parse_packet(session_packet())[1])
            await state.handle_new_connection(parse_packet(connection_packet())[1])
            await state.handle_car_update(parse_packet(car_update_packet())[1])
            await state.apply_client_telemetry(
                ClientTelemetry(guid="76561198000000001", driver="Shelter", fuel=30.0, max_fuel=45.0)
            )
            await state.handle_lap_completed(LapCompleted(car_id=3, lap_time_ms=81234, cuts=1))
            return state.session_id or 0

        session_id = asyncio.run(seed())
        live = test_client.get("/api/live/traces")
        assert live.status_code == 200
        assert live.json()["traces"][0]["driver_name"] == "Shelter"

        laps = test_client.get(f"/api/sessions/{session_id}/laps")
        assert laps.status_code == 200
        assert laps.json()["laps"][0]["lap_time_ms"] == 81234
        assert laps.json()["laps"][0]["sectors"] == [0, 0, 0]

        traces = test_client.get(f"/api/sessions/{session_id}/traces")
        assert traces.status_code == 200
        assert "traces" in traces.json()



def test_server_info_endpoint(tmp_path: Path) -> None:
    settings = make_settings(tmp_path).model_copy(
        update={
            "join_host": "192.0.2.10",
            "discord_invite_url": "https://discord.gg/example",
        }
    )
    app = create_app(settings, enable_network=False)
    with TestClient(app) as test_client:
        response = test_client.get("/api/server")
        assert response.status_code == 200
        body = response.json()
        assert body["host"] == "192.0.2.10"
        assert body["address"] == "192.0.2.10:9600"
        assert "ip=192.0.2.10" in body["join_url"]
        assert "httpPort=8081" in body["join_url"]
        assert body["discord_url"] == "https://discord.gg/example"
        page = test_client.get("/")
        assert "join-server-btn" in page.text


def test_bridge_download_is_served(tmp_path: Path) -> None:
    app = create_app(make_settings(tmp_path), enable_network=False)
    with TestClient(app) as test_client:
        response = test_client.get("/static/downloads/LiveDashBridge.zip")
        assert response.status_code == 200
        assert response.content[:2] == b"PK"

        setup = test_client.get("/downloads/AC-Driver-Setup.cmd")
        assert setup.status_code == 200
        assert "@echo off" in setup.text
        assert "apps\\python" in setup.text
        assert "http://127.0.0.1:8000/static/downloads" in setup.text
        assert "a3dr_viper_rt10.zip" in setup.text
        assert "__PITWALL_BASE__" not in setup.text

        template = test_client.get("/static/downloads/AC-Driver-Setup.cmd").text
        assert "__PITWALL_BASE__" in template

        page = test_client.get("/")
        assert "install-bridge-btn" in page.text
        assert "/downloads/AC-Driver-Setup.cmd" in page.text
        assert 'id="discord-btn"' in page.text
        assert "discord.gg/" not in page.text


def test_inspector_has_car_diagram_pedals_and_fuel_gauge(tmp_path: Path) -> None:
    app = create_app(make_settings(tmp_path), enable_network=False)
    with TestClient(app) as test_client:
        page = test_client.get("/").text
        assert 'id="car-telemetry"' in page
        for corner in ("fl", "fr", "rl", "rr"):
            assert f'id="{corner}-wear-box"' in page
            assert f'id="{corner}-surface"' in page
            assert f'id="{corner}-core"' in page
            assert f'id="{corner}-brake"' in page
        assert 'id="car-center-temp"' in page
        assert 'id="ins-gas-bar"' in page
        assert 'id="ins-brake-bar"' in page
        assert 'id="ins-fuel-bar"' in page
        assert 'id="ins-fuel-laps"' in page
        assert page.index('class="pedal-panel"') < page.index('class="fuel-panel"')
        assert "wheel-box" in test_client.get("/static/css/dashboard.css").text
        js = test_client.get("/static/js/app.js").text
        assert "setPedals" in js and "setWheel" in js
