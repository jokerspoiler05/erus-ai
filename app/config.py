"""Runtime configuration, read once from the environment.

Every setting can be overridden with an environment variable. See README.md.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

load_dotenv()


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _env_int(name: str, default: int) -> int:
    raw = _env(name)
    return int(raw) if raw else default


def _env_float(name: str, default: float) -> float:
    raw = _env(name)
    return float(raw) if raw else default


def _env_bool(name: str, default: bool = False) -> bool:
    raw = _env(name).lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "on")


def _env_list(name: str) -> list[str]:
    return [item.strip() for item in _env(name).split(",") if item.strip()]


@dataclass(frozen=True)
class Settings:
    app_name: str = "Erus AI"
    version: str = "1.1.0"

    # Deployment
    on_vercel: bool = field(default_factory=lambda: bool(_env("VERCEL")))
    log_level: str = field(default_factory=lambda: _env("ERUS_LOG_LEVEL", "INFO"))
    cors_origins: list[str] = field(default_factory=lambda: _env_list("ERUS_CORS_ORIGINS"))

    # Auth: comma-separated client API keys. Required unless auth is explicitly disabled.
    api_keys: list[str] = field(default_factory=lambda: _env_list("ERUS_API_KEYS"))
    auth_disabled: bool = field(default_factory=lambda: _env_bool("ERUS_AUTH_DISABLED"))

    # Cost and abuse controls
    daily_job_limit: int = field(default_factory=lambda: _env_int("ERUS_DAILY_JOB_LIMIT", 25))
    # Files sent through the API itself (Vercel caps request bodies at ~4.5 MB).
    max_upload_mb: float = field(default_factory=lambda: _env_float("ERUS_MAX_UPLOAD_MB", 4.0))
    # Files the browser uploads straight to Vercel Blob (no Vercel body limit).
    max_direct_video_mb: float = field(default_factory=lambda: _env_float("ERUS_MAX_DIRECT_VIDEO_MB", 500.0))
    max_direct_photo_mb: float = field(default_factory=lambda: _env_float("ERUS_MAX_DIRECT_PHOTO_MB", 25.0))
    max_video_seconds: float = field(default_factory=lambda: _env_float("ERUS_MAX_VIDEO_SECONDS", 15.0))
    max_prompt_chars: int = field(default_factory=lambda: _env_int("ERUS_MAX_PROMPT_CHARS", 1500))
    job_timeout_seconds: int = field(default_factory=lambda: _env_int("ERUS_JOB_TIMEOUT_SECONDS", 1800))
    poll_min_interval_seconds: float = field(default_factory=lambda: _env_float("ERUS_POLL_MIN_INTERVAL_SECONDS", 3.0))

    # Database: any SQLAlchemy async URL. postgres:// URLs are converted to asyncpg.
    database_url: str = field(default_factory=lambda: _env("DATABASE_URL"))

    # AI providers
    magic_hour_api_key: str = field(default_factory=lambda: _env("ERUS_MAGIC_HOUR_API_KEY"))
    replicate_token: str = field(default_factory=lambda: _env("ERUS_REPLICATE_TOKEN"))
    fal_key: str = field(default_factory=lambda: _env("ERUS_FAL_KEY"))
    magic_hour_base: str = field(default_factory=lambda: _env("ERUS_MAGIC_HOUR_BASE", "https://api.magichour.ai"))
    replicate_base: str = field(default_factory=lambda: _env("ERUS_REPLICATE_BASE", "https://api.replicate.com"))
    replicate_model: str = field(default_factory=lambda: _env("ERUS_REPLICATE_MODEL", "minimax/video-01"))
    fal_queue_base: str = field(default_factory=lambda: _env("ERUS_FAL_QUEUE_BASE", "https://queue.fal.run"))
    fal_model: str = field(
        default_factory=lambda: _env("ERUS_FAL_MODEL", "fal-ai/kling-video/v1.6/standard/image-to-video")
    )

    # Result storage (Vercel Blob). Without a token, provider URLs are returned as-is;
    # those expire after a while, so set a token in production.
    blob_token: str = field(default_factory=lambda: _env("BLOB_READ_WRITE_TOKEN"))
    blob_api_url: str = field(default_factory=lambda: _env("VERCEL_BLOB_API_URL", "https://vercel.com/api/blob"))
    max_result_mb: float = field(default_factory=lambda: _env_float("ERUS_MAX_RESULT_MB", 200.0))

    @property
    def max_upload_bytes(self) -> int:
        return int(self.max_upload_mb * 1024 * 1024)

    @property
    def max_result_bytes(self) -> int:
        return int(self.max_result_mb * 1024 * 1024)


settings = Settings()
