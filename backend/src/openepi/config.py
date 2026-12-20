# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Runtime configuration, read from environment variables prefixed with OPENEPI_."""

from __future__ import annotations

import ipaddress
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import Field, PostgresDsn, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

if TYPE_CHECKING:
    from openepi.infra.fetch import FetchPolicy


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="OPENEPI_", env_file=None, extra="ignore")

    env: Literal["development", "test", "production"] = "development"
    database_url: SecretStr = Field(
        default=SecretStr("postgresql://openepi:openepi@localhost:5432/openepi"),
        description="libpq connection URL. Never logged.",
    )
    db_pool_min: int = Field(default=1, ge=1)
    db_pool_max: int = Field(default=10, ge=1)
    db_app_role: str | None = Field(
        default="openepi_app",
        description="Role the API switches to, so row-level security applies. Empty if the API already "
        "logs in as a role without ownership or BYPASSRLS.",
    )
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    worker_id: str = "worker-1"
    worker_poll_seconds: float = Field(default=5.0, gt=0)
    job_stale_after_seconds: int = Field(default=120, ge=10)
    storage_path: Path = Path("/var/lib/openepi/files")
    max_upload_mb: int = Field(default=25, ge=1, le=500)
    fetch_timeout_seconds: float = Field(default=30.0, gt=0, le=300)
    fetch_allow_http: bool = True
    fetch_allow_ports: list[int] = Field(default_factory=lambda: [80, 443])
    fetch_allow_networks: list[str] = Field(
        default_factory=list,
        description="CIDR ranges that URL fetching may reach although they are not public, e.g. an intranet",
    )

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    def fetch_policy(self) -> FetchPolicy:
        from openepi.infra.fetch import FetchPolicy

        return FetchPolicy(
            max_bytes=self.max_upload_bytes,
            timeout_seconds=self.fetch_timeout_seconds,
            allow_http=self.fetch_allow_http,
            allowed_ports=frozenset(self.fetch_allow_ports),
            allowed_networks=tuple(ipaddress.ip_network(n, strict=False) for n in self.fetch_allow_networks),
        )

    def dsn(self) -> str:
        value = self.database_url.get_secret_value()
        PostgresDsn(value)  # validates the URL shape
        return value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
