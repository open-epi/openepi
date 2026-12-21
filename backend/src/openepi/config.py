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
    from openepi.infra.embeddings import EmbeddingClient
    from openepi.infra.fetch import FetchPolicy
    from openepi.infra.llm import LLMClient, LLMConfig
    from openepi.infra.opa import OPAClient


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

    embeddings_url: str | None = Field(
        default=None,
        description="Base URL of an OpenAI-compatible embeddings API, e.g. http://ollama:11434/v1. "
        "Unset: semantic search is off. Document text is sent to this endpoint.",
    )
    embeddings_model: str = "qwen3-embedding:0.6b"
    embeddings_api_key: SecretStr | None = None
    embeddings_dimensions: Literal[1024] = 1024  # fixed by the database schema (migration 0005)
    embeddings_query_instruction: str = (
        "Instruct: Given a question about an organization's policies, retrieve the policy passages "
        "that answer it\nQuery: "
    )
    embeddings_batch_size: int = Field(default=32, ge=1, le=512)
    embeddings_timeout_seconds: float = Field(default=60.0, gt=0, le=600)
    embeddings_send_dimensions: bool = Field(
        default=False,
        description="Send `dimensions: 1024` with each request, for hosted models that can shorten their "
        "vectors (e.g. OpenAI text-embedding-3).",
    )

    def embedding_client(self) -> EmbeddingClient | None:
        if not self.embeddings_url:
            return None
        from openepi.infra.embeddings import EmbeddingClient, EmbeddingConfig

        return EmbeddingClient(
            EmbeddingConfig(
                base_url=self.embeddings_url,
                model=self.embeddings_model,
                dimensions=self.embeddings_dimensions,
                api_key=self.embeddings_api_key.get_secret_value() if self.embeddings_api_key else None,
                query_instruction=self.embeddings_query_instruction,
                batch_size=self.embeddings_batch_size,
                timeout_seconds=self.embeddings_timeout_seconds,
                send_dimensions=self.embeddings_send_dimensions,
            )
        )

    llm_provider: Literal["anthropic", "openai", "gemini", "openai_compatible", "none"] = Field(
        default="anthropic",
        description="Who generates text: Claude (default), OpenAI, Google Gemini, any OpenAI-compatible "
        "server such as a local Ollama or vLLM, or none. Prompts include document text.",
    )
    llm_model: str | None = Field(
        default=None, description="Model id. Default for anthropic: claude-opus-5-5; required otherwise."
    )
    llm_base_url: str | None = Field(
        default=None,
        description="Endpoint override. Required for openai_compatible, e.g. http://ollama:11434/v1.",
    )
    llm_api_key: SecretStr | None = Field(
        default=None,
        description="Provider key. For anthropic, unset means the SDK's own lookup (ANTHROPIC_API_KEY or "
        "an `ant auth login` profile).",
    )
    llm_max_output_tokens: int = Field(default=16_000, ge=256, le=128_000)
    llm_timeout_seconds: float = Field(default=300.0, gt=0, le=1800)
    llm_effort: Literal["low", "medium", "high", "xhigh", "max"] = "high"
    llm_refusal_fallbacks: bool = Field(
        default=True,
        description="Claude only: if the model declines, let Anthropic retry on its default fallback model.",
    )
    llm_token_field: Literal["max_tokens", "max_completion_tokens"] | None = Field(
        default=None,
        description="OpenAI-compatible only: name of the output limit field (default per provider).",
    )

    opa_url: str | None = Field(
        default=None,
        description="Open Policy Agent, e.g. http://opa:8181. Unset: OpenEPI decides access by itself. "
        "Set: every API request also needs OPA's approval, and fails closed if OPA is unavailable.",
    )
    opa_policy_path: str = Field(
        default="openepi/authz",
        pattern=r"^[A-Za-z_][A-Za-z0-9_]*(/[A-Za-z_][A-Za-z0-9_]*)*$",
        description="Path of the decision in OPA's data API (package openepi.authz -> openepi/authz).",
    )
    opa_timeout_seconds: float = Field(default=2.0, gt=0, le=30)
    opa_token: SecretStr | None = Field(default=None, description="Bearer token, if OPA requires one.")

    def opa_client(self) -> OPAClient | None:
        from openepi.infra.opa import OPAClient, OPAConfig

        if not self.opa_url:
            return None
        return OPAClient(
            OPAConfig(
                url=self.opa_url,
                policy_path=self.opa_policy_path,
                timeout_seconds=self.opa_timeout_seconds,
                token=(self.opa_token.get_secret_value() if self.opa_token else None) or None,
            )
        )

    def llm_config(self) -> LLMConfig | None:
        """The resolved model configuration, or None when text generation is off."""
        from openepi.infra.llm import LLMConfig

        if self.llm_provider == "none":
            return None
        preset_url, preset_model, preset_field = _LLM_PRESETS[self.llm_provider]
        model = self.llm_model or preset_model
        if not model:
            raise ValueError(f"OPENEPI_LLM_MODEL is required for provider {self.llm_provider!r}")
        base_url = self.llm_base_url or preset_url
        if self.llm_provider != "anthropic" and not base_url:
            raise ValueError("OPENEPI_LLM_BASE_URL is required for provider 'openai_compatible'")
        return LLMConfig(
            provider=self.llm_provider,
            model=model,
            api_key=(self.llm_api_key.get_secret_value() if self.llm_api_key else None) or None,
            base_url=base_url,
            max_output_tokens=self.llm_max_output_tokens,
            timeout_seconds=self.llm_timeout_seconds,
            effort=self.llm_effort,
            refusal_fallbacks=self.llm_refusal_fallbacks,
            token_field=self.llm_token_field or preset_field,
        )

    def llm_client(self) -> LLMClient | None:
        from openepi.infra.llm import build_client

        config = self.llm_config()
        return build_client(config) if config else None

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


# provider -> (default endpoint, default model, output limit field)
_LLM_PRESETS: dict[str, tuple[str | None, str | None, Literal["max_tokens", "max_completion_tokens"]]] = {
    "anthropic": (None, "claude-opus-5-5", "max_tokens"),
    "openai": ("https://api.openai.com/v1", None, "max_completion_tokens"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai", None, "max_tokens"),
    "openai_compatible": (None, None, "max_tokens"),
}


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
