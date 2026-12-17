"""Opt-in client telemetry ingest (``LiveDashBridge`` -> dashboard).

Players who run the Windows bridge send compact JSON datagrams to
``0.0.0.0:CLIENT_INGEST_PORT``::

    {"guid": "...", "driver": "...", "gas": 0.0-1.0, "brake": 0.0-1.0,
     "speed_kmh": 123.4, "gear": 4, "tyre_temp": [fl, fr, rl, rr],
     "fuel": 32.5, "max_fuel": 60.0}
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Dict, Optional

from .config import Settings
from .models import ClientTelemetry
from .state_manager import StateManager

LOG = logging.getLogger(__name__)

MAX_PAYLOAD_BYTES = 16384


def parse_client_payload(data: bytes) -> Optional[ClientTelemetry]:
    """Decode and validate one bridge datagram. ``None`` means "ignore"."""

    if not data or len(data) > MAX_PAYLOAD_BYTES:
        return None
    try:
        raw = json.loads(data.decode("utf-8", errors="strict"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    if not raw.get("guid") and not raw.get("driver"):
        return None
    try:
        return ClientTelemetry(**raw)
    except (TypeError, ValueError):
        return None


class ClientIngestProtocol(asyncio.DatagramProtocol):
    def __init__(self, settings: Settings, state: StateManager) -> None:
        self._settings = settings
        self._state = state
        self._transport: Optional[asyncio.DatagramTransport] = None
        self._stats: Dict[str, int] = {"received": 0, "accepted": 0, "rejected": 0, "unmatched": 0}
        self._tasks: set[asyncio.Task[Any]] = set()

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self._transport = transport  # type: ignore[assignment]
        LOG.info("Client telemetry ingest listening on UDP 0.0.0.0:%s", self._settings.client_ingest_port)

    def datagram_received(self, data: bytes, addr: Any) -> None:
        self._stats["received"] += 1
        telemetry = parse_client_payload(data)
        if telemetry is None:
            self._stats["rejected"] += 1
            LOG.debug("Rejected bridge payload from %s (%d bytes)", addr, len(data))
            return

        self._stats["accepted"] += 1
        task = asyncio.ensure_future(self._merge(telemetry))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _merge(self, telemetry: ClientTelemetry) -> None:
        matched = await self._state.apply_client_telemetry(telemetry)
        if not matched:
            self._stats["unmatched"] += 1

    def stats(self) -> Dict[str, Any]:
        return dict(self._stats)
