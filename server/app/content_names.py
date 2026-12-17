"""Friendly track and car names from AssettoServer content metadata.

Each AC track and car folder ships a small JSON file with the name players see
in the game's UI (``ui_track.json`` / ``ui_car.json`` / ``dlc_ui_car.json``).
The pitwall reads those once so the dashboard can show "Magione — Italy" and
"Dodge Viper SR I RT/10" instead of raw folder ids such as
``csp/2651/../magione`` or ``a3dr_viper_rt10``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Optional

from .track_loader import normalize_track


def _read_json(path: Path) -> Optional[Dict[str, Any]]:
    try:
        with path.open("r", encoding="utf-8-sig", errors="ignore") as handle:
            text = handle.read()
        # Kunos UI JSON regularly embeds raw newlines inside descriptions,
        # which strict JSON rejects; strict=False accepts them.
        data = json.loads(text, strict=False)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _first_existing(candidates: list) -> Optional[Path]:
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _track_ui_file(track_root: Path, track_config: str) -> Optional[Path]:
    candidates = []
    if track_config:
        candidates.append(track_root / "ui" / track_config / "ui_track.json")
    candidates.append(track_root / "ui" / "ui_track.json")
    found = _first_existing(candidates)
    if found is not None:
        return found
    try:
        return next(iter(sorted((track_root / "ui").glob("*/ui_track.json"))), None)
    except OSError:
        return None


def track_names(content_path: str) -> Dict[str, Dict[str, Any]]:
    tracks_root = Path(content_path) / "tracks"
    result: Dict[str, Dict[str, Any]] = {}
    if not tracks_root.is_dir():
        return result
    try:
        children = sorted(tracks_root.iterdir())
    except OSError:
        return result
    for child in children:
        if not child.is_dir():
            continue
        ui_file = _track_ui_file(child, "")
        data = _read_json(ui_file) if ui_file is not None else None
        if not data:
            continue
        result[child.name] = {
            "name": str(data.get("name") or child.name),
            "country": str(data.get("country") or ""),
            "city": str(data.get("city") or ""),
            "length": str(data.get("length") or ""),
            "run": str(data.get("run") or ""),
        }
    return result


def car_names(content_path: str) -> Dict[str, Dict[str, str]]:
    cars_root = Path(content_path) / "cars"
    result: Dict[str, Dict[str, str]] = {}
    if not cars_root.is_dir():
        return result
    try:
        children = sorted(cars_root.iterdir())
    except OSError:
        return result
    for child in children:
        if not child.is_dir():
            continue
        ui_dir = child / "ui"
        ui_file = _first_existing([ui_dir / "ui_car.json", ui_dir / "dlc_ui_car.json"])
        data = _read_json(ui_file) if ui_file is not None else None
        if not data:
            continue
        name = str(data.get("name") or child.name)
        year = data.get("year")
        result[child.name] = {
            "name": name,
            "brand": str(data.get("brand") or ""),
            "year": int(year) if isinstance(year, (int, float)) and 1900 <= year <= 2100 else 0,
        }
    return result


def normalize_track_name(track: str) -> str:
    """Match AssettoServer's CSP-prefixed track names to a folder id."""

    value = normalize_track(track)
    return value.lower()


def all_names(content_path: str) -> Dict[str, Any]:
    return {
        "tracks": track_names(content_path),
        "cars": car_names(content_path),
    }


def track_info(content_path: str, track: str) -> Optional[Dict[str, Any]]:
    tracks = track_names(content_path)
    key = normalize_track_name(track)
    if key in tracks:
        return tracks[key]
    for name, info in tracks.items():
        if name.lower() == key:
            return info
    return None
