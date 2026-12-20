# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Text generation through a model provider the operator chooses.

Two adapters sit behind one small interface (`LLMClient`):

* `AnthropicLLM` calls Claude through Anthropic's official Python SDK (the default provider).
* `OpenAICompatibleLLM` calls any `/chat/completions` endpoint: OpenAI, Google Gemini's
  OpenAI-compatible endpoint, AI gateways, and local model servers (Ollama, vLLM, llama.cpp,
  LM Studio).

Prompts and completions are never logged here. Every `Completion` names the provider and the
model that produced it, so callers can record both with whatever they derive from it.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, Protocol

from openepi import __version__

if TYPE_CHECKING:
    import anthropic

Provider = Literal["anthropic", "openai", "gemini", "openai_compatible"]
Effort = Literal["low", "medium", "high", "xhigh", "max"]
TokenField = Literal["max_tokens", "max_completion_tokens"]

# Claude models that accept the server-side refusal fallback (beta server-side-fallback-2026-07-01).
_FALLBACK_MODELS = frozenset(
    {"claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5"}
)
FALLBACK_BETA = "server-side-fallback-2026-07-01"
MAX_RESPONSE_BYTES = 16 * 1024 * 1024


class LLMError(Exception):
    """The provider failed or answered something unusable. The message is safe to show operators."""


@dataclass(frozen=True)
class Message:
    role: Literal["user", "assistant"]
    content: str


@dataclass(frozen=True)
class Completion:
    text: str
    provider: str
    model: str  # the model that actually answered (may differ from the requested one after a fallback)
    stop_reason: str | None
    refused: bool = False
    truncated: bool = False
    served_by_fallback: bool = False
    input_tokens: int | None = None
    output_tokens: int | None = None


@dataclass(frozen=True)
class LLMConfig:
    provider: Provider
    model: str
    api_key: str | None = None
    base_url: str | None = None
    max_output_tokens: int = 16_000
    timeout_seconds: float = 300.0
    effort: Effort = "high"  # Claude only
    refusal_fallbacks: bool = True  # Claude only
    token_field: TokenField = "max_tokens"  # noqa: S105 - a field name; OpenAI-compatible only


class LLMClient(Protocol):
    provider: str
    model: str

    def complete(
        self,
        system: str,
        messages: Sequence[Message],
        *,
        json_schema: Mapping[str, Any] | None = None,
        max_output_tokens: int | None = None,
    ) -> Completion: ...


def complete_json(
    client: LLMClient, system: str, messages: Sequence[Message], schema: Mapping[str, Any]
) -> tuple[dict[str, Any], Completion]:
    """Ask for output that follows a JSON Schema and parse it. Raises LLMError when unusable."""
    completion = client.complete(system, messages, json_schema=schema)
    if completion.refused:
        raise LLMError(f"model {completion.model!r} declined the request")
    if completion.truncated:
        raise LLMError("the model's answer was cut off at the output token limit")
    try:
        value = json.loads(completion.text)
    except json.JSONDecodeError as exc:
        raise LLMError("the model did not return valid JSON") from exc
    if not isinstance(value, dict):
        raise LLMError("the model returned JSON that is not an object")
    return value, completion


def build_client(config: LLMConfig) -> LLMClient:
    if config.provider == "anthropic":
        return AnthropicLLM(config)
    return OpenAICompatibleLLM(config)


class AnthropicLLM:
    """Claude through the official `anthropic` SDK.

    Credentials: `config.api_key` when set; otherwise the SDK's own resolution
    (ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN, or a profile from `ant auth login`).
    """

    provider = "anthropic"

    def __init__(self, config: LLMConfig) -> None:
        import anthropic

        self.config = config
        self.model = config.model
        self._anthropic = anthropic
        self._client: anthropic.Anthropic = anthropic.Anthropic(
            api_key=config.api_key,
            base_url=config.base_url,
            timeout=config.timeout_seconds,
            max_retries=2,
        )

    @property
    def uses_refusal_fallbacks(self) -> bool:
        return self.config.refusal_fallbacks and self.model in _FALLBACK_MODELS

    def complete(
        self,
        system: str,
        messages: Sequence[Message],
        *,
        json_schema: Mapping[str, Any] | None = None,
        max_output_tokens: int | None = None,
    ) -> Completion:
        output_config: dict[str, Any] = {"effort": self.config.effort}
        if json_schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": dict(json_schema)}
        request: dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_output_tokens or self.config.max_output_tokens,
            "system": system,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "thinking": {"type": "adaptive"},
            "output_config": output_config,
        }
        errors = self._anthropic
        try:
            if self.uses_refusal_fallbacks:
                response: Any = self._client.beta.messages.create(
                    **request, betas=[FALLBACK_BETA], fallbacks="default"
                )
            else:
                response = self._client.messages.create(**request)
        except errors.AuthenticationError as exc:
            raise LLMError("Anthropic rejected the credentials") from exc
        except errors.PermissionDeniedError as exc:
            raise LLMError("the Anthropic credentials may not use this model or feature") from exc
        except errors.NotFoundError as exc:
            raise LLMError(f"Anthropic does not know model {self.model!r}") from exc
        except errors.RateLimitError as exc:
            raise LLMError("Anthropic rate limit reached; try again later") from exc
        except errors.APIStatusError as exc:
            raise LLMError(f"Anthropic answered {exc.status_code}") from exc
        except errors.APIConnectionError as exc:
            raise LLMError("Anthropic could not be reached") from exc
        return self._completion(response)

    def _completion(self, response: Any) -> Completion:
        text = "".join(block.text for block in response.content if getattr(block, "type", None) == "text")
        usage = getattr(response, "usage", None)
        iterations = getattr(usage, "iterations", None) or []
        fallback = any(getattr(entry, "type", None) == "fallback_message" for entry in iterations)
        stop = response.stop_reason
        return Completion(
            text=text,
            provider=self.provider,
            model=response.model,
            stop_reason=stop,
            refused=stop == "refusal",
            truncated=stop == "max_tokens",
            served_by_fallback=fallback,
            input_tokens=getattr(usage, "input_tokens", None),
            output_tokens=getattr(usage, "output_tokens", None),
        )


class OpenAICompatibleLLM:
    """Any `/chat/completions` endpoint, over the standard library's HTTP client."""

    def __init__(self, config: LLMConfig) -> None:
        if not config.base_url or not config.base_url.startswith(("http://", "https://")):
            raise LLMError("the model endpoint URL must start with http:// or https://")
        self.config = config
        self.provider: str = config.provider
        self.model = config.model

    def complete(
        self,
        system: str,
        messages: Sequence[Message],
        *,
        json_schema: Mapping[str, Any] | None = None,
        max_output_tokens: int | None = None,
    ) -> Completion:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}]
            + [{"role": m.role, "content": m.content} for m in messages],
            self.config.token_field: max_output_tokens or self.config.max_output_tokens,
        }
        if json_schema is not None:
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "openepi_output", "schema": dict(json_schema), "strict": True},
            }
        return self._completion(self._post(body))

    def _post(self, body: dict[str, Any]) -> Any:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": f"OpenEPI/{__version__}",
        }
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"
        url = str(self.config.base_url).rstrip("/") + "/chat/completions"
        data = json.dumps(body).encode()
        request = urllib.request.Request(url, data=data, headers=headers, method="POST")  # noqa: S310 - checked
        try:
            with urllib.request.urlopen(request, timeout=self.config.timeout_seconds) as response:  # noqa: S310
                return json.loads(response.read(MAX_RESPONSE_BYTES))
        except urllib.error.HTTPError as exc:
            raise LLMError(f"the model endpoint answered {exc.code}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise LLMError(f"the model endpoint could not be reached ({type(exc).__name__})") from exc
        except json.JSONDecodeError as exc:
            raise LLMError("the model endpoint did not return JSON") from exc

    def _completion(self, payload: Any) -> Completion:
        choices = payload.get("choices") if isinstance(payload, dict) else None
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise LLMError("the model endpoint returned no choices")
        choice = choices[0]
        raw_message = choice.get("message")
        message: dict[str, Any] = raw_message if isinstance(raw_message, dict) else {}
        content = message.get("content")
        refusal = message.get("refusal")
        finish = choice.get("finish_reason")
        raw_usage = payload.get("usage")
        usage: dict[str, Any] = raw_usage if isinstance(raw_usage, dict) else {}
        return Completion(
            text=content if isinstance(content, str) else "",
            provider=self.provider,
            model=str(payload.get("model") or self.model),
            stop_reason=finish if isinstance(finish, str) else None,
            refused=bool(refusal) or finish == "content_filter",
            truncated=finish == "length",
            input_tokens=_int_or_none(usage.get("prompt_tokens")),
            output_tokens=_int_or_none(usage.get("completion_tokens")),
        )


def _int_or_none(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None
