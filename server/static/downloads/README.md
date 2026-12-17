# Pitwall downloads

These files are served by the pitwall at `/static/downloads/` so a remote driver
can install everything from one place.

| File | Purpose |
|---|---|
| `AC-Driver-Setup.cmd` | One-click Windows installer: finds Assetto Corsa, installs the app + car pack, activates the Python app |
| `LiveDashBridge.zip` | Content Manager-installable AC Python app (unzips to `apps/python/LiveDashBridge`) |
| `cars/<car_id>.zip` | Full car pack for a car the server runs but Content Manager cannot auto-source |
| `tracks/<track_id>.zip` | Full track pack (Dream Pack 1 `ks_nordschleife`) for Content Manager auto-download |

## AC-Driver-Setup.cmd

`install.cmd` equivalent for drivers: double-click (or drag the `assettocorsa`
folder onto it). It resolves the AC path from the default Steam locations or
`HKCU\Software\Valve\Steam`, checks the pitwall is reachable, downloads both
archives, installs them, writes `config.local.ini` with the pitwall's host for
LiveDashBridge, and appends `[LIVEDASHBRIDGE] ACTIVE=1` to
`Documents\Assetto Corsa\cfg\python.ini`.

The checked-in `.cmd` is a template. The pitwall serves
`/downloads/AC-Driver-Setup.cmd` with `__PITWALL_BASE__` replaced from
`JOIN_HOST`/`WEB_PORT` (or `DRIVER_INSTALLER_BASE_URL`) and `__CAR_PACK_ZIP__`
from `DRIVER_CAR_PACK`.

Requires Windows 10 1803+ (bundled `curl.exe` and `tar.exe`); it falls back to
PowerShell `Expand-Archive` when `tar` is missing.

Guard rails: refuses to run while `acs.exe` is running (locked `_ctypes.pyd`),
and when the game folder is not writable (e.g. under `Program Files`) it
relaunches itself elevated with a UAC prompt, passing the detected path along.

## LiveDashBridge.zip

Built from `client/LiveDashBridge/`:

```powershell
$stage = "$env:TEMP\ldb_pkg_stage\apps\python\LiveDashBridge"
New-Item -ItemType Directory -Force -Path $stage | Out-Null
Copy-Item .\client\LiveDashBridge\* $stage -Recurse -Force
Compress-Archive -Path "$env:TEMP\ldb_pkg_stage\apps" -DestinationPath .\dist\LiveDashBridge.zip -Force
Copy-Item .\dist\LiveDashBridge.zip .\server\static\downloads\LiveDashBridge.zip -Force
```

The app ships with the safe default `server_host = 127.0.0.1`; the one-click
installer writes a `config.local.ini` with the deployment's pitwall host, or
you can set `server_host` manually.

## cars/*.zip and Content Manager missing-content

AssettoServer shares download links with Content Manager through
`cfg/cm_content/content.json` on the game server (requires
`EnableServerDetails: true` in `extra_cfg.yml`). Example with a mod car, a
Dream Pack 1 car and a track:

```json
{
  "cars": {
    "a3dr_viper_rt10": {
      "url": "http://YOUR_SERVER_IP:8000/static/downloads/cars/a3dr_viper_rt10.zip",
      "version": "2026-02-15_A"
    },
    "ks_alfa_romeo_4c": {
      "url": "http://YOUR_SERVER_IP:8000/static/downloads/cars/ks_alfa_romeo_4c.zip"
    }
  },
  "track": {
    "url": "http://YOUR_SERVER_IP:8000/static/downloads/tracks/ks_nordschleife.zip"
  }
}
```

The `version` must match the car's `ui/ui_car.json` `version`, otherwise
Content Manager keeps offering the download. Official Kunos cars/tracks ship
no `version`, so their entries omit it. The `track` entry is a single object
for the track currently configured on the server; it applies when the server
runs `ks_nordschleife`.

## Official content sync (base game + Dream Pack 1)

A fully synced server can keep every official base car/track plus Dream Pack 1
installed under `/opt/assettoserver/content/`:

- 96 base/free cars copied server-side as `data.acd` + `ui/` only (checksums
  and UI names; the full cars live on the drivers' own AC installs).
- 10 Dream Pack 1 cars (full local copies are zipped in `cars/` for Content
  Manager) and 17 official tracks (copied without `.kn5` models, matching
  AssettoServer's server-side needs; `ks_nordschleife.zip` holds the full
  track for drivers).
- `/opt/assettoserver/cfg/server_cfg.ini` `CARS=` lists all 96 + the Viper
  mod (97). `entry_list.ini` still controls which cars appear as joinable
  slots on the live server.
- Build the track zip from a full AC install:

```powershell
tar.exe -a -c -f .\server\static\downloads\tracks\ks_nordschleife.zip -C "<AC>\content\tracks" ks_nordschleife
```

Rebuild a car zip on a machine that has the full car installed (the server's
`content/cars` copy is stripped to `data.acd` + `ui` for checksumming and will
NOT work on a client):

```powershell
tar.exe -a -c -f .\server\static\downloads\cars\<car_id>.zip -C "<AC>\content\cars" <car_id>
```

Car packs are git-ignored (`server/static/downloads/cars/*.zip`); they are
generated on the host that has the mod installed.
