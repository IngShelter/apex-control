"""SQLite persistence for sessions, laps and sampled telemetry frames."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import aiosqlite

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at   REAL    NOT NULL,
    ended_at     REAL,
    track        TEXT    NOT NULL DEFAULT '',
    track_config TEXT    NOT NULL DEFAULT '',
    server_name  TEXT    NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS laps (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id   INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    car_id       INTEGER NOT NULL,
    driver_name  TEXT    NOT NULL DEFAULT '',
    driver_guid  TEXT    NOT NULL DEFAULT '',
    lap_time_ms  INTEGER NOT NULL,
    cuts         INTEGER NOT NULL DEFAULT 0,
    created_at   REAL    NOT NULL,
    s1_ms        INTEGER NOT NULL DEFAULT 0,
    s2_ms        INTEGER NOT NULL DEFAULT 0,
    s3_ms        INTEGER NOT NULL DEFAULT 0,
    sectors_json TEXT    NOT NULL DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS lap_traces (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id   INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    car_id       INTEGER NOT NULL,
    driver_name  TEXT    NOT NULL DEFAULT '',
    lap_number   INTEGER NOT NULL DEFAULT 0,
    lap_time_ms  INTEGER NOT NULL DEFAULT 0,
    trace_json   TEXT    NOT NULL DEFAULT '[]',
    created_at   REAL    NOT NULL
);

CREATE TABLE IF NOT EXISTS telemetry_frames (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id   INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    elapsed_ms   INTEGER NOT NULL,
    payload_json TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_laps_session    ON laps(session_id);
CREATE INDEX IF NOT EXISTS idx_traces_session  ON lap_traces(session_id, car_id);
CREATE INDEX IF NOT EXISTS idx_frames_session  ON telemetry_frames(session_id, elapsed_ms);
CREATE INDEX IF NOT EXISTS idx_sessions_start  ON sessions(started_at DESC);
"""

#: Columns added after the first deployed schema; applied with ALTER TABLE
#: when an existing database is opened.
MIGRATIONS = (
    ("laps", "s1_ms", "INTEGER NOT NULL DEFAULT 0"),
    ("laps", "s2_ms", "INTEGER NOT NULL DEFAULT 0"),
    ("laps", "s3_ms", "INTEGER NOT NULL DEFAULT 0"),
    ("laps", "sectors_json", "TEXT NOT NULL DEFAULT '[]'"),
)


class Database:
    """Thin async wrapper around a single aiosqlite connection.

    WAL plus ``synchronous=NORMAL`` keeps frame inserts cheap enough for the
    5 Hz sampler without risking corruption on an unclean shutdown.
    """

    def __init__(self, path: str) -> None:
        self.path = path
        self._conn: Optional[aiosqlite.Connection] = None

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Database.connect() has not been awaited yet")
        return self._conn

    async def connect(self) -> None:
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self.path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA journal_mode=WAL;")
        await self._conn.execute("PRAGMA synchronous=NORMAL;")
        await self._conn.execute("PRAGMA foreign_keys=ON;")
        await self._conn.executescript(SCHEMA)
        await self._migrate()
        await self._conn.commit()

    async def _migrate(self) -> None:
        for table, column, definition in MIGRATIONS:
            cursor = await self.conn.execute(f"PRAGMA table_info({table})")
            columns = {row[1] for row in await cursor.fetchall()}
            if column not in columns:
                await self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    async def create_session(self, track: str, track_config: str, server_name: str) -> int:
        cursor = await self.conn.execute(
            "INSERT INTO sessions (started_at, track, track_config, server_name) VALUES (?, ?, ?, ?)",
            (time.time(), track, track_config, server_name),
        )
        await self.conn.commit()
        return int(cursor.lastrowid)

    async def end_session(self, session_id: int) -> None:
        await self.conn.execute(
            "UPDATE sessions SET ended_at = ? WHERE id = ? AND ended_at IS NULL",
            (time.time(), session_id),
        )
        await self.conn.commit()

    async def close_open_sessions(self) -> int:
        """Close rows left open by a previous process (unclean restart).

        Without this a crash or a service restart leaves an ``active`` session
        dangling forever next to the new one.
        """

        cursor = await self.conn.execute(
            "UPDATE sessions SET ended_at = ? WHERE ended_at IS NULL",
            (time.time(),),
        )
        await self.conn.commit()
        return int(cursor.rowcount or 0)

    async def add_lap(
        self,
        session_id: int,
        car_id: int,
        driver_name: str,
        driver_guid: str,
        lap_time_ms: int,
        cuts: int = 0,
        sectors: Optional[List[int]] = None,
    ) -> int:
        sector_list = [int(value) for value in (sectors or [])][:3]
        while len(sector_list) < 3:
            sector_list.append(0)
        cursor = await self.conn.execute(
            "INSERT INTO laps (session_id, car_id, driver_name, driver_guid, lap_time_ms, cuts,"
            " created_at, s1_ms, s2_ms, s3_ms, sectors_json)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                session_id,
                car_id,
                driver_name,
                driver_guid,
                int(lap_time_ms),
                int(cuts),
                time.time(),
                sector_list[0],
                sector_list[1],
                sector_list[2],
                json.dumps(sector_list),
            ),
        )
        await self.conn.commit()
        return int(cursor.lastrowid)

    async def add_lap_trace(
        self,
        session_id: int,
        car_id: int,
        driver_name: str,
        lap_number: int,
        lap_time_ms: int,
        trace: List[List[float]],
    ) -> None:
        if not trace:
            return
        # Keep the stored trace compact: ten points per second at 20 Hz is
        # plenty for an overlay chart and keeps rows small.
        compact = trace[::2] if len(trace) > 1200 else trace
        await self.conn.execute(
            "INSERT INTO lap_traces (session_id, car_id, driver_name, lap_number,"
            " lap_time_ms, trace_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                session_id,
                car_id,
                driver_name,
                int(lap_number),
                int(lap_time_ms),
                json.dumps(compact, separators=(",", ":")),
                time.time(),
            ),
        )
        await self.conn.commit()

    async def add_frame(self, session_id: int, elapsed_ms: int, payload: Dict[str, Any]) -> None:
        await self.conn.execute(
            "INSERT INTO telemetry_frames (session_id, elapsed_ms, payload_json) VALUES (?, ?, ?)",
            (session_id, int(elapsed_ms), json.dumps(payload, separators=(",", ":"))),
        )
        await self.conn.commit()

    async def list_sessions(self, limit: int = 50) -> List[Dict[str, Any]]:
        cursor = await self.conn.execute(
            """
            SELECT s.id, s.started_at, s.ended_at, s.track, s.track_config, s.server_name,
                   (SELECT COUNT(*) FROM laps l WHERE l.session_id = s.id) AS lap_count,
                   (SELECT COUNT(*) FROM telemetry_frames f WHERE f.session_id = s.id) AS frame_count
              FROM sessions s
             ORDER BY s.started_at DESC
             LIMIT ?
            """,
            (int(limit),),
        )
        rows = await cursor.fetchall()
        return [
            {
                "id": row["id"],
                "started_at": row["started_at"],
                "ended_at": row["ended_at"],
                "track": row["track"],
                "track_config": row["track_config"],
                "server_name": row["server_name"],
                "lap_count": row["lap_count"],
                "frame_count": row["frame_count"],
                "active": row["ended_at"] is None,
            }
            for row in rows
        ]

    async def get_session(self, session_id: int) -> Optional[Dict[str, Any]]:
        cursor = await self.conn.execute(
            "SELECT id, started_at, ended_at, track, track_config, server_name FROM sessions WHERE id = ?",
            (int(session_id),),
        )
        row = await cursor.fetchone()
        if row is None:
            return None
        return {
            "id": row["id"],
            "started_at": row["started_at"],
            "ended_at": row["ended_at"],
            "track": row["track"],
            "track_config": row["track_config"],
            "server_name": row["server_name"],
            "active": row["ended_at"] is None,
        }

    async def get_laps(self, session_id: int) -> List[Dict[str, Any]]:
        cursor = await self.conn.execute(
            "SELECT car_id, driver_name, driver_guid, lap_time_ms, cuts, created_at,"
            "       s1_ms, s2_ms, s3_ms, sectors_json"
            "  FROM laps WHERE session_id = ? ORDER BY created_at, id",
            (int(session_id),),
        )
        rows = await cursor.fetchall()
        laps: List[Dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            try:
                item["sectors"] = json.loads(item.pop("sectors_json") or "[]")
            except (TypeError, ValueError):
                item["sectors"] = []
            laps.append(item)
        return laps

    async def get_lap_traces(self, session_id: int, limit: int = 40) -> List[Dict[str, Any]]:
        cursor = await self.conn.execute(
            "SELECT car_id, driver_name, lap_number, lap_time_ms, trace_json, created_at"
            "  FROM lap_traces WHERE session_id = ? ORDER BY created_at DESC, id DESC LIMIT ?",
            (int(session_id), int(limit)),
        )
        rows = await cursor.fetchall()
        traces: List[Dict[str, Any]] = []
        for row in rows:
            try:
                trace = json.loads(row["trace_json"] or "[]")
            except (TypeError, ValueError):
                trace = []
            traces.append(
                {
                    "car_id": row["car_id"],
                    "driver_name": row["driver_name"],
                    "lap_number": row["lap_number"],
                    "lap_time_ms": row["lap_time_ms"],
                    "trace": trace,
                    "created_at": row["created_at"],
                }
            )
        return traces

    async def get_frames(self, session_id: int, limit: int = 20000) -> List[Dict[str, Any]]:
        cursor = await self.conn.execute(
            "SELECT elapsed_ms, payload_json FROM telemetry_frames"
            " WHERE session_id = ? ORDER BY elapsed_ms LIMIT ?",
            (int(session_id), int(limit)),
        )
        rows = await cursor.fetchall()
        frames: List[Dict[str, Any]] = []
        for row in rows:
            try:
                payload = json.loads(row["payload_json"])
            except (TypeError, ValueError):
                continue
            frames.append({"elapsed_ms": row["elapsed_ms"], "state": payload})
        return frames
