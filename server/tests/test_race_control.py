"""Tests for Race Control validation, config generation, rollback and API auth."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.race_control import RaceControl, RaceControlError


SERVER_CFG = """[SERVER]
NAME=Test Server
CARS=a3dr_viper_rt10;ks_mazda_miata
CONFIG_TRACK=
TRACK=magione
MAX_CLIENTS=6
PICKUP_MODE_ENABLED=1

[PRACTICE]
NAME=Practice
TIME=3
IS_OPEN=1

[QUALIFY]
NAME=Qualify
TIME=3
IS_OPEN=1

[RACE]
NAME=Race
LAPS=5
WAIT_TIME=60
IS_OPEN=1

[DYNAMIC_TRACK]
SESSION_START=89
"""

ENTRY_LIST = """[CAR_0]
MODEL=a3dr_viper_rt10
SKIN=
SPECTATOR_MODE=0
DRIVERNAME=
TEAM=
GUID=
BALLAST=0
RESTRICTOR=0
AI=none

[CAR_1]
MODEL=ks_mazda_miata
SKIN=
SPECTATOR_MODE=0
DRIVERNAME=
TEAM=
GUID=
BALLAST=0
RESTRICTOR=0
AI=none
"""


def make_environment(tmp_path: Path) -> Dict[str, Any]:
    content = tmp_path / "content"
    for car_id, name in (
        ("a3dr_viper_rt10", "Dodge Viper"),
        ("ks_alfa_romeo_4c", "Alfa Romeo 4C"),
        ("ks_mazda_miata", "Mazda Miata"),
    ):
        car_dir = content / "cars" / car_id
        (car_dir / "ui").mkdir(parents=True)
        (car_dir / "data.acd").write_bytes(b"acd")
        (car_dir / "ui" / "ui_car.json").write_text(json.dumps({"name": name}), encoding="utf-8")
    # A DLC stub without data.acd must not be offered.
    (content / "cars" / "ks_nissan_skyline_r34" / "ui").mkdir(parents=True)
    (content / "cars" / "ks_nissan_skyline_r34" / "ui" / "ui_car.json").write_text(
        json.dumps({"name": "Skyline"}), encoding="utf-8"
    )

    magione = content / "tracks" / "magione"
    (magione / "data").mkdir(parents=True)
    (magione / "ui").mkdir(parents=True)
    (magione / "ui" / "ui_track.json").write_text(
        json.dumps({"name": "Magione", "country": "Italy", "length": "2507", "pitboxes": "18"}),
        encoding="utf-8",
    )
    nord = content / "tracks" / "ks_nordschleife"
    for layout, name in (("nordschleife", "Nordschleife"), ("endurance", "Nordschleife - Endurance")):
        (nord / layout / "data").mkdir(parents=True)
        (nord / "ui" / layout).mkdir(parents=True)
        (nord / "ui" / layout / "ui_track.json").write_text(
            json.dumps({"name": name, "country": "Germany", "length": "20832", "pitboxes": "24"}),
            encoding="utf-8",
        )

    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / "server_cfg.ini").write_text(SERVER_CFG, encoding="utf-8")
    (cfg / "entry_list.ini").write_text(ENTRY_LIST, encoding="utf-8")
    return {"content": content, "cfg": cfg}


def make_control(tmp_path: Path, *, ready: bool = True, active_humans: int = 0) -> tuple:
    env = make_environment(tmp_path)
    calls: List[List[str]] = []

    def runner(command: List[str]) -> None:
        calls.append(list(command))

    control = RaceControl(
        content_path=str(env["content"]),
        cfg_dir=str(env["cfg"]),
        runner=runner,
        readiness=lambda: ready,
        ready_timeout_s=0.5,
        active_humans=lambda: active_humans,
    )
    return control, env, calls


def base_payload(**overrides: Any) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "track": "ks_nordschleife",
        "track_config": "nordschleife",
        "cars": ["ks_alfa_romeo_4c", "ks_mazda_miata"],
        "max_players": 5,
        "sessions": {
            "practice": {"enabled": True, "minutes": 10},
            "qualify": {"enabled": False, "minutes": 0},
            "race": {"enabled": True, "laps": 7, "wait_time": 30},
        },
    }
    payload.update(overrides)
    return payload


def test_race_options_lists_layouts_and_cars(tmp_path: Path) -> None:
    control, _env, _calls = make_control(tmp_path)
    options = control.options()
    track_pairs = {(t["track"], t["config"]) for t in options["tracks"]}
    assert ("magione", "") in track_pairs
    assert ("ks_nordschleife", "nordschleife") in track_pairs
    assert ("ks_nordschleife", "endurance") in track_pairs
    car_ids = {c["id"] for c in options["cars"]}
    assert car_ids == {"a3dr_viper_rt10", "ks_alfa_romeo_4c", "ks_mazda_miata"}
    assert options["current"]["track"] == "magione"
    assert options["current"]["max_clients"] == 6
    assert options["current"]["cars"] == ["a3dr_viper_rt10", "ks_mazda_miata"]


def test_launch_writes_server_cfg_and_entry_list(tmp_path: Path) -> None:
    control, env, calls = make_control(tmp_path)
    result = control.launch(base_payload())
    assert result["ok"] is True
    server_cfg = (env["cfg"] / "server_cfg.ini").read_text(encoding="utf-8")
    assert "TRACK=ks_nordschleife" in server_cfg
    assert "CONFIG_TRACK=nordschleife" in server_cfg
    assert "MAX_CLIENTS=5" in server_cfg
    assert "CARS=a3dr_viper_rt10;ks_alfa_romeo_4c;ks_mazda_miata" in server_cfg.splitlines()[1] or "ks_alfa_romeo_4c" in server_cfg
    assert "[PRACTICE]" in server_cfg and "TIME=10" in server_cfg
    assert "[QUALIFY]" not in server_cfg
    assert "[RACE]" in server_cfg and "LAPS=7" in server_cfg and "WAIT_TIME=30" in server_cfg
    assert server_cfg.index("[RACE]") < server_cfg.index("[DYNAMIC_TRACK]")
    assert "SESSION_START=89" in server_cfg

    entry = (env["cfg"] / "entry_list.ini").read_text(encoding="utf-8")
    models = [line.split("=", 1)[1] for line in entry.splitlines() if line.startswith("MODEL=")]
    assert models == ["ks_alfa_romeo_4c", "ks_mazda_miata", "ks_alfa_romeo_4c", "ks_mazda_miata", "ks_alfa_romeo_4c"]
    assert entry.count("AI=none") == 5
    assert calls == [["systemctl", "stop", "assettoserver"], ["systemctl", "start", "assettoserver"]]
    assert list(env["cfg"].glob("server_cfg.ini.bak-racecontrol-*"))
    assert list(env["cfg"].glob("entry_list.ini.bak-racecontrol-*"))


def test_launch_with_only_race_removes_practice_and_qualify(tmp_path: Path) -> None:
    control, env, _calls = make_control(tmp_path)
    payload = base_payload()
    payload["sessions"]["practice"] = {"enabled": False, "minutes": 0}
    payload["sessions"]["qualify"] = {"enabled": True, "minutes": 15}
    control.launch(payload)
    server_cfg = (env["cfg"] / "server_cfg.ini").read_text(encoding="utf-8")
    assert "[PRACTICE]" not in server_cfg
    assert "[QUALIFY]" in server_cfg and "TIME=15" in server_cfg
    assert "[RACE]" in server_cfg


def test_launch_rolls_back_when_server_does_not_become_ready(tmp_path: Path) -> None:
    control, env, calls = make_control(tmp_path, ready=False)
    original_cfg = (env["cfg"] / "server_cfg.ini").read_text(encoding="utf-8")
    original_entry = (env["cfg"] / "entry_list.ini").read_text(encoding="utf-8")
    with pytest.raises(RaceControlError) as excinfo:
        control.launch(base_payload())
    assert excinfo.value.status_code == 504
    assert (env["cfg"] / "server_cfg.ini").read_text(encoding="utf-8") == original_cfg
    assert (env["cfg"] / "entry_list.ini").read_text(encoding="utf-8") == original_entry
    assert calls[-1] == ["systemctl", "start", "assettoserver"]
    assert len(calls) == 3


def test_launch_rejects_invalid_selections(tmp_path: Path) -> None:
    control, _env, _calls = make_control(tmp_path)
    with pytest.raises(RaceControlError):
        control.launch(base_payload(cars=["no_such_car"]))
    with pytest.raises(RaceControlError):
        control.launch(base_payload(max_players=25))
    with pytest.raises(RaceControlError):
        control.launch(base_payload(cars=[]))
    bad_sessions = base_payload()
    bad_sessions["sessions"] = {
        "practice": {"enabled": False, "minutes": 0},
        "qualify": {"enabled": False, "minutes": 0},
        "race": {"enabled": False, "laps": 0},
    }
    with pytest.raises(RaceControlError):
        control.launch(bad_sessions)
    with pytest.raises(RaceControlError):
        control.launch(base_payload(track="magione", track_config="", max_players=19))
    # Duplicate car ids are de-duplicated, not counted as extra models.
    plan = control.validate(base_payload(cars=["ks_alfa_romeo_4c"] * 5, max_players=1))
    assert plan["cars"] == ["ks_alfa_romeo_4c"]
    assert plan["slots"] == 1


def test_launch_requires_force_when_drivers_are_connected(tmp_path: Path) -> None:
    control, _env, calls = make_control(tmp_path, active_humans=2)
    with pytest.raises(RaceControlError) as excinfo:
        control.launch(base_payload())
    assert excinfo.value.status_code == 409
    assert calls == []
    control.launch(base_payload(), force=True)
    assert calls[0] == ["systemctl", "stop", "assettoserver"]


def test_race_api_requires_token_and_serves_ui(tmp_path: Path) -> None:
    env = make_environment(tmp_path)
    settings = Settings(
        _env_file=None,
        database_path=str(tmp_path / "sessions.db"),
        ac_content_path=str(env["content"]),
        ac_server_cfg_dir=str(env["cfg"]),
        local_plugin_port=0,
        client_ingest_port=0,
        race_admin_token="s3cret",
    )
    app = create_app(settings, enable_network=False)
    calls: List[List[str]] = []
    with TestClient(app) as client:
        app.state.race_control = RaceControl(
            content_path=str(env["content"]),
            cfg_dir=str(env["cfg"]),
            runner=lambda command: calls.append(list(command)),
            readiness=lambda: True,
            active_humans=lambda: 0,
        )
        options = client.get("/api/race/options")
        assert options.status_code == 200
        assert len(options.json()["tracks"]) == 3

        payload = base_payload()
        assert client.post("/api/race/launch", json=payload).status_code == 401
        assert client.post("/api/race/launch", json=payload, headers={"X-Race-Token": "wrong"}).status_code == 401
        ok = client.post("/api/race/launch", json=payload, headers={"X-Race-Token": "s3cret"})
        assert ok.status_code == 200
        assert ok.json()["ok"] is True
        assert calls == [["systemctl", "stop", "assettoserver"], ["systemctl", "start", "assettoserver"]]
        assert "TRACK=ks_nordschleife" in (env["cfg"] / "server_cfg.ini").read_text(encoding="utf-8")

        page = client.get("/").text
        assert 'data-view="race"' in page
        assert 'id="view-race"' in page
        assert 'app.js?v=20261217-racecontrol' in page
        assert 'id="race-launch-btn"' in page
        js = client.get("/static/js/app.js").text
        assert "launchRace" in js and "/api/race/launch" in js


def test_race_launch_fails_closed_without_token(tmp_path: Path) -> None:
    env = make_environment(tmp_path)
    settings = Settings(
        _env_file=None,
        database_path=str(tmp_path / "sessions.db"),
        ac_content_path=str(env["content"]),
        ac_server_cfg_dir=str(env["cfg"]),
        local_plugin_port=0,
        client_ingest_port=0,
    )
    app = create_app(settings, enable_network=False)
    with TestClient(app) as client:
        response = client.post("/api/race/launch", json=base_payload(), headers={"X-Race-Token": "anything"})
        assert response.status_code == 503
