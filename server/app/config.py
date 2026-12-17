"""Application settings loaded from the environment or ``server/.env``."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

SERVER_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """Runtime configuration.

    Every field maps to an environment variable of the same upper-case name,
    so ``AC_SERVER_UDP_PORT=11000`` fills ``ac_server_udp_port``.
    """

    model_config = SettingsConfigDict(
        env_file=str(SERVER_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    web_host: str = "0.0.0.0"
    web_port: int = 8000

    ac_server_udp_host: str = "127.0.0.1"
    ac_server_udp_port: int = 11000
    local_plugin_port: int = 12000
    client_ingest_port: int = 12001

    ac_content_path: str = "/opt/assettoserver/content"
    ac_server_cfg_dir: str = "/opt/assettoserver/cfg"
    assetto_service: str = "assettoserver"
    database_path: str = "/var/lib/ac-livedash/sessions.db"

    # Race Control: token required for POST /api/race/launch. Leave empty to
    # disable launching (fail secure) until RACE_ADMIN_TOKEN is set in .env.
    race_admin_token: str = ""
    race_ready_timeout_s: float = 30.0

    # Address shown on the dashboard "Join Server" button. Set JOIN_HOST to the
    # public/LAN/VPN IP players should use (127.0.0.1 is only a safe default).
    join_host: str = "127.0.0.1"
    join_game_port: int = 9600
    join_http_port: int = 8081

    # Optional pitwall UI links / one-click installer settings (all overridable
    # through .env). Leave discord_invite_url empty to hide the Discord button.
    discord_invite_url: str = ""
    driver_installer_base_url: str = ""
    driver_car_pack: str = "a3dr_viper_rt10.zip"

    # AssettoServer plugin cadence and reconnect behaviour.
    realtime_interval_ms: int = 100
    keepalive_interval_s: float = 15.0

    # Dashboard cadence.
    ws_broadcast_hz: int = 15
    frame_sample_hz: int = 5
    client_timeout_s: float = 3.0
    history_frame_limit: int = 20000

    @property
    def ws_broadcast_period(self) -> float:
        return 1.0 / max(1, self.ws_broadcast_hz)

    @property
    def frame_sample_period(self) -> float:
        return 1.0 / max(1, self.frame_sample_hz)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
