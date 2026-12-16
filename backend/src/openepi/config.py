# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Runtime configuration, read from environment variables prefixed with OPENEPI_."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, PostgresDsn, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="OPENEPI_", env_file=None, extra="ignore")

    env: Literal["development", "test", "production"] = "development"
    database_url: SecretStr = Field(
        default=SecretStr("postgresql://openepi:openepi@localhost:5432/openepi"),
        description="libpq connection URL. Never logged.",
    )
    db_pool_min: int = Field(default=1, ge=1)
    db_pool_max: int = Field(default=10, ge=1)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    worker_id: str = "worker-1"
    worker_poll_seconds: float = Field(default=5.0, gt=0)
    job_stale_after_seconds: int = Field(default=120, ge=10)
    storage_path: Path = Path("/var/lib/openepi/files")
    max_upload_mb: int = Field(default=25, ge=1, le=500)

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    def dsn(self) -> str:
        value = self.database_url.get_secret_value()
        PostgresDsn(value)  # validates the URL shape
        return value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
