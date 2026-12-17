"""Resolve a track's minimap image and its world-to-pixel transform.

Assetto Corsa ships ``map.png`` next to a ``data/map.ini`` that describes how
world coordinates collapse onto that image::

    px = (pos_x + X_OFFSET) / SCALE_FACTOR
    py = (pos_z + Z_OFFSET) / SCALE_FACTOR

Two details of real-world content folders are handled here:

* AssettoServer reports CSP-prefixed track names such as
  ``csp/2651/../ks_monza66``; the archive segment is stripped.
* Layouts with an empty ``CONFIG_TRACK`` still keep their minimap in a layout
  folder (``full`` / ``road`` / ``junior``), so the loader falls back to the
  first layout that actually has a ``map.png``.

When the content folder is not mounted the caller gets a deterministic
generated outline so the dashboard never renders an empty panel.
"""

from __future__ import annotations

import configparser
import hashlib
import math
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .models import TrackMeta

DEFAULT_SIZE = 2048
DEFAULT_OFFSET = DEFAULT_SIZE / 2.0

#: Layout folder preference when the server does not name one.
LAYOUT_PREFERENCE: Tuple[str, ...] = ("full", "road", "junior", "grand_prix", "gp")
NON_LAYOUT_DIRS = {"data", "ui", "skins", "sfx", "extension", "texture"}


def normalize_track(track: str) -> str:
    """Turn ``csp/2651/../ks_monza66`` into ``ks_monza66``."""

    value = (track or "").strip().replace("\\", "/")
    if ".." in value:
        value = value.split("..")[-1]
    value = value.strip("/")
    if "/" in value:
        value = value.split("/")[-1]
    return value


def _candidate_dirs(track_root: Path, track_config: str) -> List[Path]:
    dirs: List[Path] = []
    if track_config:
        dirs.append(track_root / track_config)
    dirs.append(track_root)

    for name in LAYOUT_PREFERENCE:
        candidate = track_root / name
        if candidate.is_dir():
            dirs.append(candidate)

    try:
        for child in sorted(track_root.iterdir()):
            if child.is_dir() and child.name.lower() not in NON_LAYOUT_DIRS and child not in dirs:
                dirs.append(child)
    except OSError:
        pass

    return dirs


def _ini_in(directory: Path) -> Optional[Path]:
    for candidate in (directory / "data" / "map.ini", directory / "map.ini"):
        if candidate.is_file():
            return candidate
    return None


def _parse_map_ini(path: Path) -> Dict[str, float]:
    """Read ``data/map.ini`` tolerantly.

    The file is a plain INI whose section name varies between content packs, so
    every section is scanned and keys are matched case-insensitively.
    """

    parser = configparser.ConfigParser(strict=False, interpolation=None)
    values: Dict[str, float] = {}
    try:
        with path.open("r", encoding="utf-8", errors="ignore") as handle:
            parser.read_file(handle)
    except (configparser.Error, OSError, UnicodeDecodeError):
        return values

    for section in parser.sections():
        for key, raw in parser.items(section):
            normalized = key.strip().upper()
            if normalized not in {"WIDTH", "HEIGHT", "X_OFFSET", "Z_OFFSET", "SCALE_FACTOR"}:
                continue
            try:
                values[normalized] = float(raw.strip())
            except (TypeError, ValueError):
                continue
    return values


def resolve(
    content_path: str, track: str, track_config: str = ""
) -> Tuple[Optional[Path], Optional[Path], str]:
    """Return ``(map_image, map_ini, layout_used)`` for a track."""

    name = normalize_track(track)
    if not name:
        return None, None, ""

    track_root = Path(content_path) / "tracks" / name
    if not track_root.is_dir():
        return None, None, track_config

    for directory in _candidate_dirs(track_root, track_config):
        image = directory / "map.png"
        if image.is_file():
            layout = "" if directory == track_root else directory.name
            return image, _ini_in(directory), layout
        ini = _ini_in(directory)
        if ini is not None:
            layout = "" if directory == track_root else directory.name
            return None, ini, layout

    return None, None, track_config


def find_map_image(content_path: str, track: str, track_config: str = "") -> Optional[Path]:
    return resolve(content_path, track, track_config)[0]


def find_map_ini(content_path: str, track: str, track_config: str = "") -> Optional[Path]:
    return resolve(content_path, track, track_config)[1]


def load_track_meta(content_path: str, track: str, track_config: str = "") -> TrackMeta:
    name = normalize_track(track)
    image, ini, layout = resolve(content_path, name, track_config)
    values = _parse_map_ini(ini) if ini is not None else {}

    meta = TrackMeta(
        track=name,
        track_config=track_config or layout,
        width=DEFAULT_SIZE,
        height=DEFAULT_SIZE,
        x_offset=DEFAULT_OFFSET,
        z_offset=DEFAULT_OFFSET,
        scale_factor=1.0,
    )

    if values:
        meta.width = int(values.get("WIDTH", meta.width))
        meta.height = int(values.get("HEIGHT", meta.height))
        meta.x_offset = float(values.get("X_OFFSET", meta.x_offset))
        meta.z_offset = float(values.get("Z_OFFSET", meta.z_offset))
        meta.scale_factor = float(values.get("SCALE_FACTOR", meta.scale_factor)) or 1.0

    meta.has_map_image = image is not None
    meta.fallback = not meta.has_map_image

    if not values:
        # Generated outline: keep a square world window centred on the track so
        # raw AC world coordinates still land inside the viewport.
        meta.width = DEFAULT_SIZE
        meta.height = DEFAULT_SIZE
        meta.x_offset = DEFAULT_OFFSET
        meta.z_offset = DEFAULT_OFFSET
        meta.scale_factor = 1.0

    return meta


def build_fallback_svg(track: str, track_config: str, meta: TrackMeta) -> bytes:
    """Draw a deterministic closed-loop outline derived from the track name.

    It is a placeholder, not a real circuit: the shape is stable for a given
    track so the panel looks deliberate instead of broken.
    """

    seed = hashlib.sha1(f"{track}/{track_config}".encode("utf-8")).digest()
    width, height = float(meta.width), float(meta.height)
    cx, cy = width / 2.0, height / 2.0
    base_rx, base_ry = width * 0.32, height * 0.24

    points: List[str] = []
    for index in range(96):
        angle = 2.0 * math.pi * index / 96.0
        wobble = 0.82 + 0.18 * math.sin(angle * (2 + seed[0] % 3) + seed[1])
        ripple = 0.06 * math.sin(angle * 5 + seed[2] / 32.0)
        rx = base_rx * (wobble + ripple)
        ry = base_ry * (wobble + ripple)
        x = cx + rx * math.cos(angle) + (seed[3] % 40)
        y = cy + ry * math.sin(angle)
        points.append(f"{x:.1f},{y:.1f}")

    label = "".join(ch for ch in f"{track} {track_config}".strip() if ch.isalnum() or ch in " _-")
    label = label[:42]

    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="{int(width)}" height="{int(height)}" viewBox="0 0 {int(width)} {int(height)}">
  <rect width="100%" height="100%" fill="#0b0e14"/>
  <polygon points="{' '.join(points)}" fill="none" stroke="#2b3444" stroke-width="18" stroke-linejoin="round"/>
  <polygon points="{' '.join(points)}" fill="none" stroke="#3e4b60" stroke-width="4" stroke-dasharray="26 22"/>
  <text x="{int(width) / 2:.0f}" y="{height - 60:.0f}" fill="#5a6a83" font-family="monospace" font-size="44" text-anchor="middle">{label}</text>
</svg>
"""
    return svg.encode("utf-8")
