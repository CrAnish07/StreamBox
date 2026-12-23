from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[4]


class Settings(BaseSettings):
    app_env: str = "development"
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    database_url: str = "postgresql+psycopg://streambox:streambox@localhost:5432/streambox"
    storage_root: Path = PROJECT_ROOT / "var" / "media"
    max_upload_bytes: int = 2_147_483_648
    upload_chunk_bytes: int = 8_388_608
    progressive_probe_bytes: int = 16_777_216
    upload_session_ttl_seconds: int = 86_400
    probe_timeout_seconds: int = 120
    ffmpeg_binary: str = "ffmpeg"
    ffprobe_binary: str = "ffprobe"
    max_input_duration_seconds: int = 7_200
    max_input_width: int = 3_840
    max_input_height: int = 2_160
    worker_poll_seconds: float = 2.0
    worker_max_attempts: int = 3
    worker_lease_seconds: int = 120
    worker_heartbeat_seconds: int = 30
    transcode_timeout_seconds: int = 3_600
    progressive_timeout_seconds: int = 86_400
    transcode_range_seconds: int = 30
    transcode_workers: int = 2
    rendition_cache_enabled: bool = True
    rendition_cache_ttl_seconds: int = 2_592_000
    media_host: str = "127.0.0.1"
    media_port: int = 8_001
    media_base_url: str = "http://localhost:8001"
    public_web_base_url: str = "http://localhost:5173"
    web_origin: str = "http://localhost:5173"
    auth_invite_code: str = ""
    session_secret_key: str = ""
    session_max_age_seconds: int = 604_800

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env", env_file_encoding="utf-8", extra="ignore"
    )

    @field_validator("storage_root", mode="before")
    @classmethod
    def resolve_storage_root(cls, value: Path | str) -> Path:
        path = Path(value).expanduser()
        return path if path.is_absolute() else PROJECT_ROOT / path


@lru_cache
def get_settings() -> Settings:
    return Settings()
