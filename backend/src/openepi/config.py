# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Runtime configuration, read from environment variables prefixed with OPENEPI_."""

from __future__ import annotations

import ipaddress
import json
import re
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import Field, PostgresDsn, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

if TYPE_CHECKING:
    from openepi.infra.embeddings import EmbeddingClient
    from openepi.infra.fetch import FetchPolicy
    from openepi.infra.llm import LLMClient, LLMConfig
    from openepi.infra.model_calls import ModelGuard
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
    token_max_days: int = Field(
        default=90, ge=1, le=3650, description="Longest life of a token a person or agent makes via the API."
    )
    session_hours: int = Field(
        default=12, ge=1, le=24 * 30, description="How long a token from a password sign-in lasts."
    )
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
    embeddings_extra_headers: SecretStr | None = Field(
        default=None,
        description="JSON object of headers sent with every embeddings request (e.g. a gateway key).",
    )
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
                extra_headers=_parse_headers(
                    self.embeddings_extra_headers, "OPENEPI_EMBEDDINGS_EXTRA_HEADERS"
                ),
            )
        )

    llm_provider: Literal[
        "anthropic",
        "bedrock",
        "foundry",
        "openai",
        "gemini",
        "bedrock_openai",
        "foundry_openai",
        "openai_compatible",
        "none",
    ] = Field(
        default="anthropic",
        description="Who generates text: Claude from Anthropic (default), Amazon Bedrock or Microsoft "
        "Foundry; OpenAI; Google Gemini; other models on Bedrock or Foundry; any OpenAI-compatible "
        "server such as an AI gateway or a local Ollama or vLLM; or none. Prompts include document text.",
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
    llm_aws_region: str | None = Field(
        default=None,
        pattern=r"^$|^[a-z]{2}(-[a-z]+)+-\d$",
        description="bedrock and bedrock_openai: AWS region, e.g. us-east-1 (bedrock also reads AWS_REGION).",
    )
    llm_azure_resource: str | None = Field(
        default=None,
        pattern=r"^$|^[A-Za-z0-9][A-Za-z0-9-]{0,62}$",
        description="foundry and foundry_openai: the Foundry resource name (the first label of its host).",
    )
    llm_extra_headers: SecretStr | None = Field(
        default=None,
        description="JSON object of headers sent with every model request, e.g. an AI gateway's key: "
        '{"apikey": "..."} (Kong) or {"x-portkey-api-key": "..."}. Treated as a secret.',
    )

    def llm_headers(self) -> dict[str, str]:
        return _parse_headers(self.llm_extra_headers, "OPENEPI_LLM_EXTRA_HEADERS")

    llm_self_hosted: bool = Field(
        default=False,
        description="openai_compatible only: the endpoint runs on infrastructure you control, so sources "
        "limited to self-hosted models may use it. Every other provider counts as external.",
    )
    source_model_use_default: Literal["any", "self_hosted", "none"] = Field(
        default="any",
        description="Which models a new source's text may go to, unless its creator says otherwise: any "
        "configured model, only a self-hosted one, or none.",
    )
    statements_on_parse: bool = Field(
        default=False,
        description="Extract statements with the configured model whenever a version is parsed. Off: an "
        "administrator or policy owner asks per version (POST /v1/document-versions/{id}/statements).",
    )
    llm_monthly_token_budget: int | None = Field(
        default=None,
        ge=1,
        description="Input plus output tokens each organization may use per calendar month (UTC). "
        "Unset: no token limit.",
    )
    llm_monthly_cost_budget: Decimal | None = Field(
        default=None,
        gt=0,
        description="Estimated spend each organization may use per calendar month (UTC), in the currency "
        "of the prices below. Needs both prices. Unset: no spending limit.",
    )
    llm_price_input_per_mtok: Decimal | None = Field(
        default=None, ge=0, description="Price per million input tokens, for cost estimates."
    )
    llm_price_output_per_mtok: Decimal | None = Field(
        default=None, ge=0, description="Price per million output tokens, for cost estimates."
    )

    @field_validator(
        "llm_monthly_token_budget",
        "llm_monthly_cost_budget",
        "llm_price_input_per_mtok",
        "llm_price_output_per_mtok",
        mode="before",
    )
    @classmethod
    def _empty_is_unset(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @model_validator(mode="after")
    def _check_model_guardrails(self) -> Settings:
        if self.llm_self_hosted and self.llm_provider != "openai_compatible":
            raise ValueError("OPENEPI_LLM_SELF_HOSTED applies only to provider 'openai_compatible'")
        if self.llm_monthly_cost_budget is not None and (
            self.llm_price_input_per_mtok is None or self.llm_price_output_per_mtok is None
        ):
            raise ValueError(
                "OPENEPI_LLM_MONTHLY_COST_BUDGET needs OPENEPI_LLM_PRICE_INPUT_PER_MTOK and "
                "OPENEPI_LLM_PRICE_OUTPUT_PER_MTOK"
            )
        return self

    def model_guard(self) -> ModelGuard | None:
        """The configured model behind its guardrails, or None when text generation is off."""
        from openepi.infra.model_calls import Budget, ModelGuard, Prices

        client = self.llm_client()
        if client is None:
            return None
        prices = None
        if self.llm_price_input_per_mtok is not None and self.llm_price_output_per_mtok is not None:
            prices = Prices(self.llm_price_input_per_mtok, self.llm_price_output_per_mtok)
        return ModelGuard(
            client,
            external=not self.llm_self_hosted,
            budget=Budget(self.llm_monthly_token_budget, self.llm_monthly_cost_budget),
            prices=prices,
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
        base_url = self.llm_base_url or None
        if base_url is None and preset_url is not None:
            base_url = preset_url.format(region=self._llm_region(), resource=self._llm_resource())
        if self.llm_provider == "openai_compatible" and not base_url:
            raise ValueError("OPENEPI_LLM_BASE_URL is required for provider 'openai_compatible'")
        if self.llm_provider == "foundry" and not base_url and not self.llm_azure_resource:
            raise ValueError("OPENEPI_LLM_AZURE_RESOURCE (or OPENEPI_LLM_BASE_URL) is required for 'foundry'")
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
            aws_region=self.llm_aws_region or None,
            azure_resource=self.llm_azure_resource or None,
            extra_headers=self.llm_headers(),
        )

    def _llm_region(self) -> str:
        if "{region}" in (_LLM_PRESETS[self.llm_provider][0] or "") and not self.llm_aws_region:
            raise ValueError(f"OPENEPI_LLM_AWS_REGION is required for provider {self.llm_provider!r}")
        return self.llm_aws_region or ""

    def _llm_resource(self) -> str:
        if "{resource}" in (_LLM_PRESETS[self.llm_provider][0] or "") and not self.llm_azure_resource:
            raise ValueError(f"OPENEPI_LLM_AZURE_RESOURCE is required for provider {self.llm_provider!r}")
        return self.llm_azure_resource or ""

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


_HEADER_NAME = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]{1,128}")
_RESERVED_HEADERS = frozenset({"host", "content-type", "content-length", "transfer-encoding", "connection"})


def _parse_headers(secret: SecretStr | None, setting: str) -> dict[str, str]:
    """Validated extra request headers. Error messages name headers but never echo values."""
    if secret is None or not secret.get_secret_value().strip():
        return {}
    try:
        value = json.loads(secret.get_secret_value())
    except json.JSONDecodeError:
        raise ValueError(f"{setting} must be a JSON object") from None
    if not isinstance(value, dict):
        raise ValueError(f"{setting} must be a JSON object")
    headers: dict[str, str] = {}
    for name, text in value.items():
        if not isinstance(text, str) or not _HEADER_NAME.fullmatch(name) or any(c in text for c in "\r\n\0"):
            raise ValueError(f"{setting}: header {name!r} needs a valid name and a text value")
        if name.lower() in _RESERVED_HEADERS:
            raise ValueError(f"{setting}: header {name!r} is set by OpenEPI")
        headers[name] = text
    return headers


# provider -> (default endpoint, default model, output limit field)
_LLM_PRESETS: dict[str, tuple[str | None, str | None, Literal["max_tokens", "max_completion_tokens"]]] = {
    "anthropic": (None, "claude-opus-5-5", "max_tokens"),
    "bedrock": (None, "anthropic.claude-opus-5-5", "max_tokens"),  # the SDK derives the URL from the region
    "foundry": (None, "claude-opus-5-5", "max_tokens"),  # model = the deployment name
    "bedrock_openai": ("https://bedrock-mantle.{region}.api.aws/v1", None, "max_tokens"),
    "foundry_openai": ("https://{resource}.openai.azure.com/openai/v1", None, "max_completion_tokens"),
    "openai": ("https://api.openai.com/v1", None, "max_completion_tokens"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai", None, "max_tokens"),
    "openai_compatible": (None, None, "max_tokens"),
}


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
