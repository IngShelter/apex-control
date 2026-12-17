# Apex Control

Assetto Corsa server manager and live pitwall for an [AssettoServer](https://github.com/compujuckel/AssettoServer) instance. The server's own UDP plugin feeds world position, speed and gear for every car; an optional in-game Windows app (`LiveDashBridge`) adds pedals, tyre temperatures and fuel for drivers who opt in.

- **Backend** — FastAPI + asyncio UDP listeners + SQLite (WAL), Ubuntu 22.04 / Python 3.10
- **Dashboard** — plain HTML/CSS/JS, dark Apex Timing Sheet theme, no build step
- **Race Control** — pick track/layout, cars, max players and sessions from the pitwall, then launch; rewrites `server_cfg.ini` + `entry_list.ini`, restarts AssettoServer, waits for readiness, rolls back on failure
- **Client** — Assetto Corsa Python app (`LiveDashBridge`), Python 3.3 runtime safe

```
 AssettoServer --UDP 11000--> 127.0.0.1:12000
                                      |
                                      v
 LiveDashBridge (AC, Windows) --> state_manager --> WebSocket 15 Hz --> browsers/tablets
        UDP 12001 ----------------^      |
                                         v
                              SQLite: sessions / laps / frames (5 Hz)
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
    content_names.py     friendly track/car names from AC UI metadata
    race_control.py      Race Control validation, config writer, restart + rollback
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
cp -n .env.example .env      # edit for your host
```

Run the tests:

```bash
cd /opt/ac-live-telemetry/server
./.venv/bin/pytest
```

Interactive run (foreground):

```bash
./.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
```

### Configuration (`.env`)

| Variable | Purpose |
| --- | --- |
| `WEB_HOST` / `WEB_PORT` | dashboard bind address (default `0.0.0.0:8000`) |
| `AC_SERVER_UDP_HOST` / `AC_SERVER_UDP_PORT` | AssettoServer UDP plugin address (default `127.0.0.1:11000`) |
| `LOCAL_PLUGIN_PORT` / `CLIENT_INGEST_PORT` | backend UDP ports (default `12000` / `12001`) |
| `AC_CONTENT_PATH` | AssettoServer content folder (default `/opt/assettoserver/content`) |
| `AC_SERVER_CFG_DIR` | AssettoServer config folder used by Race Control (default `/opt/assettoserver/cfg`) |
| `ASSETTO_SERVICE` | systemd unit Race Control stops/starts (default `assettoserver`) |
| `RACE_ADMIN_TOKEN` | required token for Race Control launches; empty disables launching |
| `JOIN_HOST` / `JOIN_GAME_PORT` / `JOIN_HTTP_PORT` | server address shown on the **Join Server** button (default `127.0.0.1:9600`, HTTP `8081`) |
| `DISCORD_INVITE_URL` | optional Discord button URL; empty hides the button |
| `DRIVER_INSTALLER_BASE_URL` | optional base URL rendered into the one-click installer; empty derives from `JOIN_HOST`/`WEB_PORT` |
| `DRIVER_CAR_PACK` | car ZIP filename installed by the one-click setup (default `a3dr_viper_rt10.zip`) |
| `DATABASE_PATH` | SQLite path (default `/var/lib/ac-livedash/sessions.db`) |

### systemd

```bash
sudo mkdir -p /var/lib/ac-livedash
sudo cp /opt/ac-live-telemetry/server/systemd/ac-livedash.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now ac-livedash
sudo systemctl status ac-livedash --no-pager
journalctl -u ac-livedash -f
```

`StateDirectory=ac-livedash` creates `/var/lib/ac-livedash` (the SQLite location from `.env`). Open `http://<server-ip>:8000/` from any device on the LAN or VPN.

`ac-livedash` normally runs as root so Race Control can call `systemctl stop/start assettoserver`. If you run it as an unprivileged user, grant that user permission to start/stop only the `assettoserver` unit (for example via a narrow sudoers rule); otherwise keep Race Control disabled by leaving `RACE_ADMIN_TOKEN` empty.

## 2. AssettoServer / AC dedicated server plugin

The backend binds `LOCAL_PLUGIN_PORT` (12000) and sends the handshake plus the 100 ms realtime report to `AC_SERVER_UDP_HOST:AC_SERVER_UDP_PORT` (127.0.0.1:11000 by default).

Add to `server_cfg.ini` on the machine running AssettoServer:

```ini
[SERVER]
UDP_PLUGIN_ADDRESS=127.0.0.1:12000
UDP_PLUGIN_LOCAL_PORT=11000
```

When AssettoServer runs in a different LXC or on Windows, put the real address in `server/.env`:

```ini
AC_SERVER_UDP_HOST=192.0.2.10
AC_SERVER_UDP_PORT=11000
```

Make sure UDP 11000 reaches AssettoServer and UDP 12000 reaches this box. The listener re-sends the handshake after 15 s of silence so a restarted AssettoServer reconnects on its own; `GET /api/health` shows the counters. After a mid-session restart it also reconciles connected drivers from AssettoServer's `http://127.0.0.1:8081/api/details`.

### Protocol note

Event ids follow the reference ACSP protocol: `50` new session, `51` new connection, `52` connection closed, `53` car update, `54` car info, `55` end session, `56` version, `57` chat, `58` client loaded, `59` session info, `60` error, `73` lap completed, `130` client event. Commands sent out are `200` realtime report, `201` get car info, `204` get session info.

## 3. Windows client (`LiveDashBridge`)

Optional. Without it the dashboard still shows every car's map position, speed and gear from the server.

1. Copy the whole `client/LiveDashBridge` folder to `...\steamapps\common\assettocorsa\apps\python\LiveDashBridge`. Keep `lib\stdlib\_ctypes.pyd` and `lib\stdlib64\_ctypes.pyd`: AC's embedded Python 3.3 has no ctypes extension of its own, and the bridge adds the matching folder to `sys.path` before importing `ctypes`.
2. Check `config.ini` (`server_host` defaults to `127.0.0.1`, `server_port` 12001, `send_rate_hz` 20, `enabled_by_default` true). Put machine-specific values in `config.local.ini` — same `[bridge]` keys, git-ignored, overrides `config.ini`. `server_host` must be an IPv4 literal (the pitwall's LAN or VPN/Tailscale address).
3. In AC: `Options -> Python apps` (or the in-game app bar) and enable **LiveDashBridge**. A 220x90 window shows `Streaming: ON` / `OFF` and how many packets have been sent, with a button to toggle streaming at any time.
4. Driver identity is matched by the AC player nick from shared memory. If two drivers share a nick, set an explicit `guid=` in `config.local.ini` (the server matches `guid` first, then driver name).

If the driver stops sending for more than 3 seconds the dashboard marks that car as ACSP-only: the extended gauges are hidden, while map position, speed, gear, position and lap timing keep updating.

The bridge reads the full AC 1.14.3 shared-memory layout (`lib/sim_info.py`, matching `src/layout.ts`) and sends surface/core/brake tyre temperatures, remaining tyre condition (100 new falling to 0), clutch/steer, fuel, lap and sector times, distance, normalized position and a 20 Hz distance-indexed sample used to build lap traces. Engine water/oil temperature is not present in base AC shared memory (it needs CSP Lua), so the inspector shows `N/A` for it. Opponents and AI have only ACSP basics unless they run the bridge themselves.

## 4. Race Control

The **Race Control** tab turns the pitwall into the server's control surface:

1. Pick a **track + layout** (options come from installed content; the layout's pit-box count is shown and enforced).
2. Pick **cars** (search, clear; at most the layout's pit boxes), **max players** and which of **Practice / Qualify / Race** run, with minutes, laps and winner wait time.
3. Enter the `RACE_ADMIN_TOKEN` from `server/.env` and press **Launch Session**.

`POST /api/race/launch` validates everything against `/opt/assettoserver/content`, writes timestamped backups (`*.bak-racecontrol-<timestamp>`), stops `assettoserver`, atomically rewrites `server_cfg.ini` and `entry_list.ini`, starts it again and polls `http://127.0.0.1:8081/api/details` until the server answers (30 s timeout). On timeout or start failure it restores both original files and restarts the previous configuration. On success the browser returns to **Live Pitwall**.

- Entry-list slots cycle the selected cars up to `max(max_players, selected cars)`, capped at the layout's pit boxes; launching writes player slots (`AI=none`).
- Connected drivers cause a `409` response; the UI asks whether to force the restart.
- The endpoint requires the `X-Race-Token` header; an empty `RACE_ADMIN_TOKEN` makes launching fail closed with `503`.
- The pitwall dashboard is not authenticated. Do not expose port 8000 or the game ports publicly without a reverse proxy / VPN; Race Control in particular is meant for LAN or VPN (for example Tailscale) access.

## 5. API

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/` | dashboard |
| GET | `/api/health` | counters: UDP packets, ingest, sessions, WS clients |
| GET | `/api/server` | join address, join URL and optional Discord URL |
| GET | `/api/content/names` | friendly track and car names |
| GET | `/api/track/{track}/meta?config=` | map dimensions and world-to-pixel transform |
| GET | `/api/track/{track}/map.png?config=` | minimap PNG, or generated SVG fallback |
| GET | `/api/sessions` | recorded sessions with lap/frame counts |
| GET | `/api/sessions/{id}/frames` | frames + laps for history replay |
| GET | `/api/sessions/{id}/laps` | completed laps with S1/S2/S3 splits |
| GET | `/api/sessions/{id}/traces` | stored per-lap distance-indexed traces |
| GET | `/api/live/traces` | latest live traces and sector splits per active car |
| GET | `/api/race/options` | installed track/layout options + cars + current server config |
| POST | `/api/race/launch` | validate selection, rewrite configs, restart server (requires `X-Race-Token`) |
| GET | `/downloads/AC-Driver-Setup.cmd` | one-click installer rendered with this deployment's URL |
| WS | `/ws/live` | merged live state, 15 Hz |

`/ws/live` payload:

```json
{
  "type": "state",
  "server_time": 1765840000.1,
  "session": {"id": 7, "track": "ks_barcelona", "track_config": "layout_gp",
              "server_name": "Practice", "elapsed_ms": 412000},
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

## 6. Dashboard behaviour

Five views in the Apex Timing Sheet theme (dark slate, cobalt accent, tabular mono figures):

- **Race Control** — track/layout picker, car multi-select with search, max players, Practice/Qualify/Race toggles and times/laps, admin token, Launch button. Launch restarts the server and redirects back to Live Pitwall.
- **Live Pitwall** — track map with driver markers, ranking table (pos, name, car, speed, RPM, best lap), topbar join/download/Discord actions, and the inspector for the focused driver: speed/gear/RPM/laps, top-down car diagram with four wheel tyre-life boxes, per-corner surface/core/brake temperatures, vertical throttle/brake pedals and fuel gauge with laps left and sectors. Rows and map dots select the focused driver; Up/Down keys cycle rows. `Show AI` toggles AI rows/markers.
- **Driver Comparison** — pick reference and comparison drivers; speed and throttle/brake overlays against lap distance from live bridge traces, lap delta, top speed, S1/S2/S3 sector table with deltas and a generated note. Requires both drivers to run `LiveDashBridge`; otherwise only timing shows.
- **Pit Strategy & Fuel** — pre-fills laps, burn, fuel and laps done from the selected driver; computes fuel to finish, fuel to add, remaining range, pit window, tank capacity, worst tyre life, a stint bar and a strategy table.
- **Session History** — session selector, fastest lap, clean-lap percentage, lap-time progression chart by driver and the full lap log with S1/S2/S3 and clean/cut status.
- Tyre temperature colouring: `<75 °C` muted, `75-88 °C` optimal (green), `89-96 °C` warm (amber), `97-103 °C` hot (orange), `104 °C+` critical (red). Brake temps use their own thresholds (350/500/650 °C).
- Tyre life is remaining condition: `100%` new, falling to `0%`; thresholds are `>=86%` green, `50-85%` amber, `<50%` red.

## 7. Data model

| table | columns |
| --- | --- |
| `sessions` | id, started_at, ended_at, track, track_config, server_name |
| `laps` | id, session_id, car_id, driver_name, driver_guid, lap_time_ms, cuts, created_at, s1_ms, s2_ms, s3_ms, sectors_json |
| `lap_traces` | id, session_id, car_id, driver_name, lap_number, lap_time_ms, trace_json, created_at |
| `telemetry_frames` | id, session_id, elapsed_ms, payload_json |

Existing databases are migrated on startup (`ALTER TABLE` for the newer `laps` columns).

A session row is created on server start, on a track/config change, and when the first human joins an empty server. Frames are sampled at 5 Hz only while at least one human driver is connected, so replay files stay small.
