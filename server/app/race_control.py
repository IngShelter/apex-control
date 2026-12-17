"""Race Control: select track, cars and sessions, rewrite AssettoServer config
and restart the service.

The pitwall is the only place an operator changes the live race configuration.
Everything is validated against the installed content before any file is
touched; on a failed readiness check the previous configuration is restored.
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

LOG = logging.getLogger(__name__)

SESSION_NAMES = ("PRACTICE", "QUALIFY", "RACE")
MAX_SESSION_MINUTES = 240
MAX_RACE_LAPS = 200
MAX_RACE_WAIT = 600
DEFAULT_PITBOXES = 24


class RaceControlError(Exception):
    """A validation or launch failure with an HTTP status code."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


# ---------------------------------------------------------------- INI helpers


def _parse_sections(text: str) -> Tuple[List[str], List[Dict[str, Any]]]:
    preamble: List[str] = []
    sections: List[Dict[str, Any]] = []
    current: Optional[Dict[str, Any]] = None
    for raw in text.splitlines():
        match = re.match(r"^\s*\[([^\]]+)\]\s*$", raw)
        if match:
            current = {"name": match.group(1).strip(), "lines": []}
            sections.append(current)
        elif current is None:
            preamble.append(raw)
        else:
            current["lines"].append(raw)
    return preamble, sections


def _serialize(preamble: List[str], sections: List[Dict[str, Any]]) -> str:
    blocks: List[str] = []
    pre = "\n".join(preamble).strip("\n")
    if pre:
        blocks.append(pre)
    for section in sections:
        body = "\n".join(section["lines"]).strip("\n")
        block = "[%s]" % section["name"]
        if body:
            block += "\n" + body
        blocks.append(block)
    return "\n\n".join(blocks) + "\n"


def _update_lines(lines: List[str], updates: Dict[str, str]) -> List[str]:
    pending = dict(updates)
    out: List[str] = []
    for line in lines:
        match = re.match(r"^\s*([A-Za-z0-9_]+)\s*=", line)
        if match and match.group(1).upper() in pending:
            key = match.group(1).upper()
            out.append("%s=%s" % (key, pending.pop(key)))
        else:
            out.append(line)
    trailing: List[str] = []
    while out and not out[-1].strip():
        trailing.insert(0, out.pop())
    for key, value in pending.items():
        out.append("%s=%s" % (key, value))
    out.extend(trailing)
    return out


def _section_values(lines: Sequence[str]) -> Dict[str, str]:
    values: Dict[str, str] = {}
    for line in lines:
        match = re.match(r"^\s*([A-Za-z0-9_]+)\s*=\s*(.*)$", line)
        if match:
            values[match.group(1).upper()] = match.group(2).strip()
    return values


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp-race-control")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(str(tmp), str(path))


def _read_json(path: Path) -> Dict[str, Any]:
    try:
        raw = path.read_text(encoding="utf-8-sig", errors="ignore")
        data = json.loads(raw, strict=False)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _int_value(value: Any, default: int = 0) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def _bool_value(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value).strip().lower() in ("1", "true", "yes", "on")


# ------------------------------------------------------------------- control


class RaceControl:
    """Read installed content, validate a launch request, write configs, restart."""

    def __init__(
        self,
        content_path: str,
        cfg_dir: str,
        service: str = "assettoserver",
        http_url: str = "http://127.0.0.1:8081",
        ready_timeout_s: float = 30.0,
        runner: Optional[Callable[[Sequence[str]], None]] = None,
        readiness: Optional[Callable[[], bool]] = None,
        active_humans: Optional[Callable[[], int]] = None,
    ) -> None:
        self.content_path = Path(content_path)
        self.cfg_dir = Path(cfg_dir)
        self.service = service
        self.http_url = http_url.rstrip("/")
        self.ready_timeout_s = ready_timeout_s
        self._runner = runner or self._default_runner
        self._readiness = readiness or self._default_readiness
        self._active_humans = active_humans or (lambda: 0)

    # ------------------------------------------------------------- defaults

    @staticmethod
    def _default_runner(command: Sequence[str]) -> None:
        result = subprocess.run(
            list(command),
            check=False,
            capture_output=True,
            text=True,
            timeout=25,
        )
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "").strip()
            raise RuntimeError("%s failed (exit %s): %s" % (" ".join(command), result.returncode, detail))

    def _default_readiness(self) -> bool:
        try:
            with urllib.request.urlopen(self.http_url + "/api/details", timeout=1.5) as response:
                return 200 <= response.status < 300
        except (urllib.error.URLError, OSError, ValueError):
            return False

    def _wait_ready(self) -> bool:
        deadline = time.monotonic() + max(1.0, float(self.ready_timeout_s))
        while time.monotonic() < deadline:
            if self._readiness():
                return True
            time.sleep(0.4)
        return False

    # -------------------------------------------------------------- content

    def track_options(self) -> List[Dict[str, Any]]:
        root = self.content_path / "tracks"
        if not root.is_dir():
            return []
        result: List[Dict[str, Any]] = []
        for track_dir in sorted(root.iterdir(), key=lambda p: p.name.lower()):
            if not track_dir.is_dir():
                continue
            layouts: List[str] = []
            if (track_dir / "data").is_dir():
                layouts.append("")
            else:
                for sub in sorted(track_dir.iterdir(), key=lambda p: p.name.lower()):
                    if sub.is_dir() and (sub / "data").is_dir():
                        layouts.append(sub.name)
            if not layouts:
                continue
            for layout in layouts:
                ui_candidates = []
                if layout:
                    ui_candidates.append(track_dir / "ui" / layout / "ui_track.json")
                ui_candidates.append(track_dir / "ui" / "ui_track.json")
                if layout:
                    ui_candidates.append(track_dir / layout / "ui" / "ui_track.json")
                data: Dict[str, Any] = {}
                for candidate in ui_candidates:
                    if candidate.is_file():
                        data = _read_json(candidate)
                        if data:
                            break
                name = str(data.get("name") or "").strip()
                if not name:
                    name = track_dir.name + (" / " + layout if layout else "")
                pitboxes = _int_value(data.get("pitboxes"), 0)
                if pitboxes <= 0:
                    pitboxes = DEFAULT_PITBOXES
                result.append(
                    {
                        "track": track_dir.name,
                        "config": layout,
                        "name": name,
                        "country": str(data.get("country") or ""),
                        "length": str(data.get("length") or ""),
                        "pitboxes": pitboxes,
                    }
                )
        result.sort(key=lambda item: (item["name"].lower(), item["track"].lower(), item["config"].lower()))
        return result

    def car_options(self) -> List[Dict[str, Any]]:
        root = self.content_path / "cars"
        if not root.is_dir():
            return []
        result: List[Dict[str, Any]] = []
        for car_dir in sorted(root.iterdir(), key=lambda p: p.name.lower()):
            if not car_dir.is_dir() or not (car_dir / "data.acd").is_file():
                continue
            data = _read_json(car_dir / "ui" / "ui_car.json")
            if not data:
                data = _read_json(car_dir / "ui" / "dlc_ui_car.json")
            result.append(
                {
                    "id": car_dir.name,
                    "name": str(data.get("name") or car_dir.name).strip(),
                    "brand": str(data.get("brand") or "").strip(),
                }
            )
        result.sort(key=lambda item: (item["name"].lower(), item["id"].lower()))
        return result

    def current_state(self) -> Dict[str, Any]:
        server_cfg = self._read_server_cfg()
        preamble, sections = _parse_sections(server_cfg)
        server = next((s for s in sections if s["name"].upper() == "SERVER"), None)
        server_values = _section_values(server["lines"]) if server else {}
        sessions: Dict[str, Dict[str, Any]] = {}
        for section in sections:
            upper = section["name"].upper()
            if upper in SESSION_NAMES:
                values = _section_values(section["lines"])
                sessions[upper.lower()] = values
        entry_models: List[str] = []
        entry_path = self.cfg_dir / "entry_list.ini"
        if entry_path.is_file():
            _, entry_sections = _parse_sections(entry_path.read_text(encoding="utf-8", errors="ignore"))
            for section in entry_sections:
                if section["name"].upper().startswith("CAR_"):
                    values = _section_values(section["lines"])
                    model = values.get("MODEL", "").strip()
                    if model:
                        entry_models.append(model)
        return {
            "track": server_values.get("TRACK", "").strip(),
            "track_config": server_values.get("CONFIG_TRACK", "").strip(),
            "max_clients": _int_value(server_values.get("MAX_CLIENTS"), 0),
            "cars": list(dict.fromkeys(entry_models)),
            "entry_models": entry_models,
            "sessions": sessions,
        }

    def options(self) -> Dict[str, Any]:
        return {
            "tracks": self.track_options(),
            "cars": self.car_options(),
            "current": self.current_state(),
            "defaults": {
                "practice": {"enabled": True, "minutes": 3},
                "qualify": {"enabled": True, "minutes": 3},
                "race": {"enabled": True, "laps": 5, "wait_time": 60},
            },
        }

    # -------------------------------------------------------------- validate

    def validate(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(payload, dict):
            raise RaceControlError("Request body must be a JSON object")
        track = str(payload.get("track") or "").strip()
        track_config = str(payload.get("track_config") or "").strip()
        matches = [
            t for t in self.track_options() if t["track"] == track and t["config"] == track_config
        ]
        if not matches:
            raise RaceControlError("Unknown track or layout: %s / %s" % (track, track_config))
        track_info = matches[0]
        pitboxes = int(track_info["pitboxes"])

        valid_cars = {c["id"] for c in self.car_options()}
        raw_cars = payload.get("cars") or []
        if not isinstance(raw_cars, list):
            raise RaceControlError("cars must be a list")
        selected_cars: List[str] = []
        for raw in raw_cars:
            car_id = str(raw or "").strip()
            if not car_id:
                continue
            if car_id not in valid_cars:
                raise RaceControlError("Unknown car: %s" % car_id)
            if car_id not in selected_cars:
                selected_cars.append(car_id)
        if not selected_cars:
            raise RaceControlError("Select at least one car")
        if len(selected_cars) > pitboxes:
            raise RaceControlError(
                "This layout has %d pit boxes; select at most %d cars" % (pitboxes, pitboxes)
            )

        max_players = _int_value(payload.get("max_players"), 0)
        if max_players < 1:
            raise RaceControlError("Max players must be at least 1")
        if max_players > pitboxes:
            raise RaceControlError("Max players cannot exceed %d for this layout" % pitboxes)
        slots = min(pitboxes, max(max_players, len(selected_cars)))

        raw_sessions = payload.get("sessions") or {}
        if not isinstance(raw_sessions, dict):
            raise RaceControlError("sessions must be an object")

        normalized_sessions: Dict[str, Dict[str, Any]] = {}
        for key in ("practice", "qualify", "race"):
            raw = raw_sessions.get(key) or {}
            if not isinstance(raw, dict):
                raise RaceControlError("sessions.%s must be an object" % key)
            enabled = _bool_value(raw.get("enabled"))
            entry: Dict[str, Any] = {"enabled": enabled}
            if key in ("practice", "qualify"):
                minutes = _int_value(raw.get("minutes"), 0)
                if enabled and not (1 <= minutes <= MAX_SESSION_MINUTES):
                    raise RaceControlError(
                        "%s time must be between 1 and %d minutes" % (key.capitalize(), MAX_SESSION_MINUTES)
                    )
                entry["minutes"] = minutes if enabled else 0
            else:
                laps = _int_value(raw.get("laps"), 0)
                wait_time = _int_value(raw.get("wait_time"), 60)
                if enabled and not (1 <= laps <= MAX_RACE_LAPS):
                    raise RaceControlError("Race laps must be between 1 and %d" % MAX_RACE_LAPS)
                if enabled and not (0 <= wait_time <= MAX_RACE_WAIT):
                    raise RaceControlError("Race wait time must be between 0 and %d seconds" % MAX_RACE_WAIT)
                entry["laps"] = laps if enabled else 0
                entry["wait_time"] = wait_time if enabled else 0
            normalized_sessions[key] = entry

        if not any(s["enabled"] for s in normalized_sessions.values()):
            raise RaceControlError("Enable at least one session (Practice, Qualify or Race)")

        return {
            "track": track,
            "track_config": track_config,
            "track_name": track_info["name"],
            "pitboxes": pitboxes,
            "cars": selected_cars,
            "max_players": max_players,
            "slots": slots,
            "sessions": normalized_sessions,
        }

    # ----------------------------------------------------------------- build

    def build_server_cfg(self, text: str, plan: Dict[str, Any]) -> str:
        preamble, sections = _parse_sections(text)
        server = next((s for s in sections if s["name"].upper() == "SERVER"), None)
        if server is None:
            raise RaceControlError("server_cfg.ini has no [SERVER] section", 500)
        all_cars = [c["id"] for c in self.car_options()]
        for car_id in plan["cars"]:
            if car_id not in all_cars:
                all_cars.append(car_id)
        server["lines"] = _update_lines(
            server["lines"],
            {
                "CARS": ";".join(all_cars),
                "TRACK": plan["track"],
                "CONFIG_TRACK": plan["track_config"],
                "MAX_CLIENTS": str(plan["slots"]),
            },
        )
        sessions = plan["sessions"]
        new_sections: List[Dict[str, Any]] = []
        if sessions["practice"]["enabled"]:
            new_sections.append(
                {
                    "name": "PRACTICE",
                    "lines": ["NAME=Practice", "TIME=%d" % sessions["practice"]["minutes"], "IS_OPEN=1"],
                }
            )
        if sessions["qualify"]["enabled"]:
            new_sections.append(
                {
                    "name": "QUALIFY",
                    "lines": ["NAME=Qualify", "TIME=%d" % sessions["qualify"]["minutes"], "IS_OPEN=1"],
                }
            )
        if sessions["race"]["enabled"]:
            new_sections.append(
                {
                    "name": "RACE",
                    "lines": [
                        "NAME=Race",
                        "LAPS=%d" % sessions["race"]["laps"],
                        "WAIT_TIME=%d" % sessions["race"]["wait_time"],
                        "IS_OPEN=1",
                    ],
                }
            )
        remaining = [s for s in sections if s["name"].upper() not in SESSION_NAMES]
        insert_at = next(
            (i for i, s in enumerate(remaining) if s["name"].upper() == "DYNAMIC_TRACK"),
            len(remaining),
        )
        remaining[insert_at:insert_at] = new_sections
        return _serialize(preamble, remaining)

    def build_entry_list(self, plan: Dict[str, Any]) -> str:
        selected = plan["cars"]
        slots = plan["slots"]
        models = list(selected)
        index = 0
        while len(models) < slots:
            models.append(selected[index % len(selected)])
            index += 1
        blocks: List[str] = []
        for i, model in enumerate(models):
            blocks.append(
                "\n".join(
                    [
                        "[CAR_%d]" % i,
                        "MODEL=%s" % model,
                        "SKIN=",
                        "SPECTATOR_MODE=0",
                        "DRIVERNAME=",
                        "TEAM=",
                        "GUID=",
                        "BALLAST=0",
                        "RESTRICTOR=0",
                        "AI=none",
                    ]
                )
            )
        return "\n\n".join(blocks) + "\n"

    # ----------------------------------------------------------------- launch

    def _read_server_cfg(self) -> str:
        path = self.cfg_dir / "server_cfg.ini"
        if not path.is_file():
            return ""
        return path.read_text(encoding="utf-8", errors="ignore")

    def _backup(self, path: Path, original: str, stamp: str) -> None:
        backup = path.with_name("%s.bak-racecontrol-%s" % (path.name, stamp))
        backup.write_text(original, encoding="utf-8", newline="\n")
        backups = sorted(path.parent.glob("%s.bak-racecontrol-*" % path.name))
        for old in backups[:-10]:
            try:
                old.unlink()
            except OSError:
                pass

    def launch(self, payload: Dict[str, Any], force: bool = False) -> Dict[str, Any]:
        plan = self.validate(payload)
        if self._active_humans() > 0 and not force:
            raise RaceControlError(
                "Drivers are connected. Launching will disconnect them; confirm force to restart.",
                409,
            )
        server_path = self.cfg_dir / "server_cfg.ini"
        entry_path = self.cfg_dir / "entry_list.ini"
        originals: Dict[Path, Optional[str]] = {
            server_path: server_path.read_text(encoding="utf-8", errors="ignore") if server_path.is_file() else None,
            entry_path: entry_path.read_text(encoding="utf-8", errors="ignore") if entry_path.is_file() else None,
        }
        if originals[server_path] is None:
            raise RaceControlError("server_cfg.ini not found at %s" % server_path, 500)
        new_server = self.build_server_cfg(originals[server_path] or "", plan)
        new_entry = self.build_entry_list(plan)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        for path, original in originals.items():
            if original is not None:
                self._backup(path, original, stamp)

        def rollback() -> None:
            for path, original in originals.items():
                try:
                    if original is None:
                        if path.exists():
                            path.unlink()
                    else:
                        _write_atomic(path, original)
                except OSError:
                    LOG.exception("Could not restore %s", path)
            try:
                self._runner(["systemctl", "start", self.service])
            except Exception:  # noqa: BLE001 - best-effort recovery
                LOG.exception("Could not restart %s after rollback", self.service)

        try:
            self._runner(["systemctl", "stop", self.service])
        except Exception as exc:  # noqa: BLE001
            raise RaceControlError("Could not stop %s: %s" % (self.service, exc), 502)
        try:
            _write_atomic(server_path, new_server)
            _write_atomic(entry_path, new_entry)
            self._runner(["systemctl", "start", self.service])
            if not self._wait_ready():
                raise RaceControlError(
                    "AssettoServer did not become ready within %ds; previous configuration restored."
                    % int(self.ready_timeout_s),
                    504,
                )
        except Exception as exc:  # noqa: BLE001
            rollback()
            if isinstance(exc, RaceControlError):
                raise
            raise RaceControlError("Could not start %s: %s" % (self.service, exc), 502)
        LOG.info(
            "Race Control launched %s/%s with %d car model(s), %d slots and sessions %s",
            plan["track"],
            plan["track_config"] or "-",
            len(plan["cars"]),
            plan["slots"],
            [k for k, v in plan["sessions"].items() if v["enabled"]],
        )
        return {
            "ok": True,
            "plan": plan,
            "current": self.current_state(),
            "backups": ["%s.bak-racecontrol-%s" % (p.name, stamp) for p in originals if p.is_file()],
        }
