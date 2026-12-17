# Apex Control

Assetto Corsa server manager and live pitwall for an AssettoServer instance: the server's own UDP plugin
feeds world position, speed and gear for every car, and an optional in-game
Windows app adds pedals, tyre temperatures and fuel for the drivers who opt in.

- **Backend** â€” FastAPI + asyncio UDP listeners + SQLite (WAL), Ubuntu 22.04 / Python 3.10
- **Dashboard** â€” plain HTML/CSS/JS, dark-glass telemetry UI, no build step
- **Client** â€” Assetto Corsa Python app (`LiveDashBridge`), Python 3.3 runtime safe

```
 AssettoServer â”€â”€UDP 11000â”€â”€â–º 127.0.0.1:12000  â”
                                              â”œâ”€â–º state_manager â”€â–º WebSocket 15 Hz â”€â–º browsers/tablets
 LiveDashBridge (AC, Windows) â”€â”€UDP 12001â”€â”€â”€â”€â–º  â”˜        â”‚
                                                         â””â”€â–º SQLite: sessions / laps / frames (5 Hz)
```

## Repository layout

```
server/
  app/
    config.py            settings (env / .env)
    models.py            ACSP payload models and live car state
    database.py          aiosqlite storage, WAL
    state_manager.py     merge of both sources, session lifecycle, frame sampling
    udp_server.py        ACSP listener + packet decoder + keepalive
    udp_client_ingest.py opt-in client JSON ingest
    track_loader.py      map.png + data/map.ini, generated SVG fallback
    main.py              FastAPI app, REST API, /ws/live fan-out
  static/                dashboard (index.html, css/, js/)
  tests/                 pytest suite
  systemd/               ac-livedash.service
client/LiveDashBridge/   Assetto Corsa app (Python 3.3)
```

## 1. Server install (Ubuntu 22.04 LXC)

```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip

sudo mkdir -p /opt/ac-live-telemetry
# copy the repo here, then:
cd /opt/ac-live-telemetry/server
python3 -m venv .venv
./.venv/bin/pip install -U pip
./.venv/bin/pip install -r requirements.txt
cp -n .env.example .env      # edit if AssettoServer is not on 127.0.0.1:11000
```

Run the tests before going live:

```bash
cd /opt/ac-live-telemetry/server
./.venv/bin/pytest
```

Interactive run (foreground, useful for the first smoke test):

```bash
./.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
```

### systemd

```bash
sudo mkdir -p /var/lib/ac-livedash
sudo cp /opt/ac-live-telemetry/server/systemd/ac-livedash.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now ac-livedash
sudo systemctl status ac-livedash --no-pager
journalctl -u ac-livedash -f
```

`StateDirectory=ac-livedash` creates `/var/lib/ac-livedash` (the SQLite location
from `.env`). Open `http://<lxc-ip>:8000/` from any device on the LAN.

## 2. AssettoServer / AC dedicated server plugin

The backend binds `LOCAL_PLUGIN_PORT` (12000) and sends the handshake plus the
100 ms realtime report to `AC_SERVER_UDP_HOST:AC_SERVER_UDP_PORT`
(127.0.0.1:11000 by default).

Add to `server_cfg.ini` on the machine running AssettoServer:

```ini
[SERVER]
UDP_PLUGIN_ADDRESS=127.0.0.1:12000
UDP_PLUGIN_LOCAL_PORT=11000
```

When AssettoServer runs in a different LXC or on Windows, put the real address
in `server/.env`:

```ini
AC_SERVER_UDP_HOST=192.168.1.50
AC_SERVER_UDP_PORT=11000
```

and make sure UDP 11000 reaches AssettoServer and UDP 12000 reaches this box.
The listener re-sends the handshake after 15 s of silence so a restarted
AssettoServer reconnects on its own; `GET /api/health` shows the counters.

### Protocol note

Event ids follow the reference ACSP protocol: `50` new session, `51` new
connection, `52` connection closed, `53` car update, `54` car info, `55` end
session, `56` version, `57` chat, `58` client loaded, `59` session info, `60`
error, `73` lap completed, `130` client event. Commands sent out are `200`
realtime report, `201` get car info, `204` get session info.

## 3. Windows client (`LiveDashBridge`)

Optional. Without it the dashboard still shows every car's map position, speed
and gear from the server.

1. Copy the whole `client/LiveDashBridge` folder to
   `...\steamapps\common\assettocorsa\apps\python\LiveDashBridge`. Keep
   `lib\stdlib\_ctypes.pyd` and `lib\stdlib64\_ctypes.pyd`: AC's embedded
   Python 3.3 has no ctypes extension of its own, and the bridge adds the
   matching folder to `sys.path` before importing `ctypes`.
2. Check `config.ini` (`server_host` defaults to `127.0.0.1`; set your server IP in `config.local.ini`,
   `server_port` 12001, `send_rate_hz` 20, `enabled_by_default` true).
   Machine-specific values go in `config.local.ini` â€” same `[bridge]` keys,
   git-ignored, overrides `config.ini`.
3. In AC: `Options â†’ Python apps` (or the in-game app bar) and enable
   **LiveDashBridge**. A 220x90 window shows `Streaming: ON` / `OFF` and how
   many packets have been sent, with a button to toggle streaming at any time.
4. Driver identity is matched by the AC player nick from shared memory. If two
   drivers share a nick, set an explicit `guid=` in `config.local.ini` (the
   server matches `guid` first, then driver name).

If the driver stops sending for more than 3 seconds the dashboard marks that car
as ACSP-only: the extended gauges are hidden, while map position, speed, gear,
position and lap timing keep updating.

The bridge reads the full AC 1.14.3 shared-memory layout (`lib/sim_info.py`,
matching `src/layout.ts`) and sends surface/core/brake tyre temperatures, wear,
clutch/steer, fuel, lap and sector times, distance, normalized position and a
20 Hz distance-indexed sample used to build lap traces. Engine water/oil
temperature is not present in base AC shared memory (it needs CSP Lua), so the
inspector shows `N/A` for it. Opponents and AI have only ACSP basics unless
they run the bridge themselves.

## 4. API

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/` | dashboard |
| GET | `/api/health` | counters: UDP packets, ingest, sessions, WS clients |
| GET | `/api/track/{track}/meta?config=` | map dimensions and worldâ†’pixel transform |
| GET | `/api/track/{track}/map.png?config=` | minimap PNG, or generated SVG fallback |
| GET | `/api/sessions` | recorded sessions with lap/frame counts |
| GET | `/api/sessions/{id}/frames` | frames + laps for history replay |
| GET | `/api/sessions/{id}/laps` | completed laps with S1/S2/S3 splits |
| GET | `/api/sessions/{id}/traces` | stored per-lap distance-indexed traces |
| GET | `/api/live/traces` | latest live traces and sector splits per active car |
| GET | `/api/race/options` | installed track/layout options + cars + current server config for Race Control |
| POST | `/api/race/launch` | validate selection, stop AssettoServer, rewrite `server_cfg.ini` + `entry_list.ini`, start and wait for readiness; requires `X-Race-Token` |
| WS | `/ws/live` | merged live state, 15 Hz |

## Race Control

The **Race Control** tab launches a new session configuration from the pitwall:
track/layout, cars, max players and Practice/Qualify/Race on-off with their
times/laps. `POST /api/race/launch` validates against installed content, backs
up both config files (`*.bak-racecontrol-<timestamp>`), writes them atomically,
restarts `assettoserver`, polls `http://127.0.0.1:8081/api/details` until ready
(30 s timeout, then restores the previous files and restarts the old config),
and the browser returns to Live Pitwall.

`RACE_ADMIN_TOKEN` must be set in `server/.env`; the UI sends it as
`X-Race-Token` and refuses launches without it (503 when the server has no
token configured). Connected drivers produce a `409` unless the UI confirms
force. Entry-list slots cycle the selected cars up to `max(max_players,
selected cars)`, capped at the layout's `pitboxes`; launching replaces AI
slots with player slots (`AI=none`).

`/ws/live` payload:

```json
{
  "type": "state",
  "server_time": 1765840000.1,
  "session": {"id": 7, "track": "ks_barcelona", "track_config": "layout_gp",
              "server_name": "Apex Control Practice", "elapsed_ms": 412000},
  "cars": [
    {"car_id": 3, "driver_name": "Shelter", "is_ai": false,
     "pos": [10.0, -2.5, 40.0], "speed_kmh": 142.3, "gear": 5,
     "gear_label": "4", "engine_rpm": 7200, "has_extended_telemetry": true,
     "gas": 0.82, "brake": 0.0, "tyre_temp": [88.0, 89.1, 84.2, 85.0],
     "fuel": 41.5, "max_fuel": 60.0, "laps_completed": 4}
  ],
  "counts": {"human": 1, "ai": 0}
}
```

## 5. Dashboard behaviour

Four views in the Apex Timing Sheet theme (dark slate, cobalt accent, tabular
mono figures):

- **Live Pitwall** â€” track map with driver markers, ranking table (pos, name,
  car, speed, RPM, best lap), and the inspector for the focused driver: per
  corner surface/core/brake temperatures and tyre life, engine temp, fuel,
  fuel per lap, laps left, sector splits, pedals. Rows and map dots select the
  focused driver; `â†‘`/`â†“` cycle rows. `Show AI` toggles AI rows/markers.
- **Driver Comparison** â€” pick reference and comparison drivers; speed and
  throttle/brake overlays against lap distance from live bridge traces, lap
  delta, top speed, S1/S2/S3 sector table with deltas and a generated note.
  Requires both drivers to run `LiveDashBridge`; otherwise only timing shows.
- **Pit Strategy & Fuel** â€” pre-fills laps, burn, fuel and laps done from the
  selected driver; computes fuel to finish, fuel to add, remaining range, pit
  window, tank capacity, worst tyre life, a stint bar and a strategy table.
- **Session History** â€” session selector, fastest lap, clean-lap percentage,
  lap-time progression chart by driver and the full lap log with S1/S2/S3 and
  clean/cut status.
- Tyre colouring: `<75 Â°C` muted, `75â€“88 Â°C` optimal (green), `89â€“96 Â°C` warm
  (amber), `97â€“103 Â°C` hot (orange), `104 Â°C+` critical (red). Brake temps use
  their own thresholds (350/500/650 Â°C).

## 6. Data model

| table | columns |
| --- | --- |
| `sessions` | id, started_at, ended_at, track, track_config, server_name |
| `laps` | id, session_id, car_id, driver_name, driver_guid, lap_time_ms, cuts, created_at, s1_ms, s2_ms, s3_ms, sectors_json |
| `lap_traces` | id, session_id, car_id, driver_name, lap_number, lap_time_ms, trace_json, created_at |
| `telemetry_frames` | id, session_id, elapsed_ms, payload_json |

Existing databases are migrated on startup (`ALTER TABLE` for the newer `laps`
columns).

A session row is created on server start, on a track/config change, and when
the first human joins an empty server. Frames are sampled at 5 Hz only while at
least one human driver is connected, so replay files stay small.
