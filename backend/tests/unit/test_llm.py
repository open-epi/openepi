# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Model adapters against a local fake server: no request leaves the machine."""

from typing import Any

import pytest

from openepi.config import Settings
from openepi.infra.llm import (
    FALLBACK_BETA,
    AnthropicLLM,
    LLMConfig,
    LLMError,
    Message,
    OpenAICompatibleLLM,
    build_client,
    complete_json,
)
from tests.support.fake_llm import fake_llm_server

SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}
ASK = [Message("user", "Is it ok?")]


def _claude(base: str, **kw: Any) -> AnthropicLLM:
    cfg = LLMConfig(provider="anthropic", model=kw.pop("model", "claude-opus-5-5"), api_key="sk-test",
                    base_url=base, **kw)  # fmt: skip
    client = build_client(cfg)
    assert isinstance(client, AnthropicLLM)
    client._client = client._client.with_options(max_retries=0)
    return client


def _chat(base: str, **kw: Any) -> OpenAICompatibleLLM:
    cfg = LLMConfig(provider=kw.pop("provider", "openai_compatible"), model="local-model",
                    base_url=base + "/v1", **kw)  # fmt: skip
    client = build_client(cfg)
    assert isinstance(client, OpenAICompatibleLLM)
    return client


def test_claude_request_uses_adaptive_thinking_effort_and_default_fallbacks() -> None:
    with fake_llm_server() as srv:
        out = _claude(srv.base).complete("Be brief.", ASK)
    req = srv.requests[0]
    body = req["body"]
    assert req["path"].startswith("/v1/messages")
    assert req["headers"]["Authorization"] == "Bearer sk-test"
    assert FALLBACK_BETA in req["headers"]["anthropic-beta"]
    assert body["model"] == "claude-opus-5-5" and body["max_tokens"] == 16_000
    assert body["system"] == "Be brief." and body["messages"] == [{"role": "user", "content": "Is it ok?"}]
    assert body["thinking"] == {"type": "adaptive"} and body["output_config"] == {"effort": "high"}
    assert body["fallbacks"] == "default"
    assert (out.text, out.provider, out.model, out.refused, out.served_by_fallback) == (
        "OK", "anthropic", "claude-opus-5-5", False, False)  # fmt: skip
    assert (out.input_tokens, out.output_tokens) == (12, 3)


def test_claude_fallbacks_only_where_supported_and_when_enabled() -> None:
    with fake_llm_server() as srv:
        _claude(srv.base, model="claude-haiku-5-5").complete("s", ASK)
        _claude(srv.base, refusal_fallbacks=False).complete("s", ASK)
    for req in srv.requests:
        assert "fallbacks" not in req["body"]
        assert FALLBACK_BETA not in req["headers"].get("anthropic-beta", "")


def test_claude_structured_output_and_served_by_fallback() -> None:
    with fake_llm_server() as srv:
        srv.reply, srv.fallback = '{"ok": true}', True
        value, out = complete_json(_claude(srv.base, effort="xhigh"), "s", ASK, SCHEMA)
    assert value == {"ok": True}
    assert out.served_by_fallback and out.model == "claude-opus-4-8"
    assert srv.requests[0]["body"]["output_config"] == {
        "effort": "xhigh", "format": {"type": "json_schema", "schema": SCHEMA}}  # fmt: skip


def test_claude_refusal_and_truncation() -> None:
    with fake_llm_server() as srv:
        srv.stop_reason = "refusal"
        out = _claude(srv.base).complete("s", ASK)
        assert out.refused and out.text == ""
        with pytest.raises(LLMError, match="declined"):
            complete_json(_claude(srv.base), "s", ASK, SCHEMA)
        srv.stop_reason = "max_tokens"
        with pytest.raises(LLMError, match="cut off"):
            complete_json(_claude(srv.base), "s", ASK, SCHEMA)


@pytest.mark.parametrize(("status", "message"), [(401, "credentials"), (404, "does not know"), (500, "500")])
def test_claude_errors_are_safe_messages(status: int, message: str) -> None:
    with fake_llm_server() as srv:
        srv.fail_with = status
        with pytest.raises(LLMError, match=message) as info:
            _claude(srv.base).complete("s", ASK)
    assert "sk-test" not in str(info.value)


def test_claude_unreachable() -> None:
    with pytest.raises(LLMError, match="could not be reached"):
        _claude("http://127.0.0.1:9").complete("s", ASK)


def test_chat_completions_request_and_reply() -> None:
    with fake_llm_server() as srv:
        out = _chat(srv.base, api_key="k-1").complete("Be brief.", ASK, max_output_tokens=300)
    req = srv.requests[0]
    assert req["path"] == "/v1/chat/completions" and req["headers"]["Authorization"] == "Bearer k-1"
    assert req["body"] == {
        "model": "local-model",
        "messages": [{"role": "system", "content": "Be brief."}, {"role": "user", "content": "Is it ok?"}],
        "max_tokens": 300,
    }
    assert (out.text, out.provider, out.stop_reason) == ("OK", "openai_compatible", "stop")
    assert out.input_tokens == 9


def test_chat_completions_structured_output_and_token_field() -> None:
    with fake_llm_server() as srv:
        srv.reply = '{"ok": false}'
        value, _ = complete_json(_chat(srv.base, provider="openai", token_field="max_completion_tokens"),
                                 "s", ASK, SCHEMA)  # fmt: skip
    body = srv.requests[0]["body"]
    assert value == {"ok": False}
    assert body["max_completion_tokens"] == 16_000 and "max_tokens" not in body
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["schema"] == SCHEMA


def test_chat_completions_refusal_truncation_and_bad_json() -> None:
    with fake_llm_server() as srv:
        srv.refusal = "I can't help with that."
        assert _chat(srv.base).complete("s", ASK).refused
        srv.refusal, srv.stop_reason = None, "max_tokens"
        assert _chat(srv.base).complete("s", ASK).truncated
        srv.stop_reason, srv.reply = "end_turn", "not json"
        with pytest.raises(LLMError, match="valid JSON"):
            complete_json(_chat(srv.base), "s", ASK, SCHEMA)
        srv.fail_with = 503
        with pytest.raises(LLMError, match="answered 503"):
            _chat(srv.base).complete("s", ASK)


def test_chat_completions_needs_an_http_url() -> None:
    with pytest.raises(LLMError, match="http"):
        OpenAICompatibleLLM(LLMConfig(provider="openai_compatible", model="m", base_url="file:///etc"))


def test_settings_default_to_claude_opus() -> None:
    cfg = Settings(_env_file=None).llm_config()  # type: ignore[call-arg]
    assert cfg is not None
    assert (cfg.provider, cfg.model, cfg.base_url, cfg.api_key, cfg.effort) == (
        "anthropic", "claude-opus-5-5", None, None, "high")  # fmt: skip


def test_settings_presets_and_requirements() -> None:
    openai = Settings(llm_provider="openai", llm_model="m1").llm_config()
    assert openai and openai.base_url == "https://api.openai.com/v1"
    assert openai.token_field == "max_completion_tokens"
    gemini = Settings(llm_provider="gemini", llm_model="m2", llm_api_key="g").llm_config()  # type: ignore[arg-type]
    assert gemini and gemini.base_url.startswith("https://generativelanguage.googleapis.com/")  # type: ignore[union-attr]
    assert gemini.api_key == "g" and gemini.token_field == "max_tokens"
    assert Settings(llm_provider="none").llm_config() is None
    with pytest.raises(ValueError, match="OPENEPI_LLM_MODEL"):
        Settings(llm_provider="openai").llm_config()
    with pytest.raises(ValueError, match="OPENEPI_LLM_BASE_URL"):
        Settings(llm_provider="openai_compatible", llm_model="m").llm_config()
    local = Settings(
        llm_provider="openai_compatible", llm_model="qwen3", llm_base_url="http://ollama:11434/v1"
    )
    assert isinstance(local.llm_client(), OpenAICompatibleLLM)


def test_api_key_is_not_in_repr() -> None:
    s = Settings(llm_api_key="sk-secret")  # type: ignore[arg-type]
    assert "sk-secret" not in repr(s)


def test_empty_environment_values_mean_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("OPENEPI_LLM_MODEL", "OPENEPI_LLM_BASE_URL", "OPENEPI_LLM_API_KEY"):
        monkeypatch.setenv(name, "")
    cfg = Settings().llm_config()
    assert cfg is not None and (cfg.model, cfg.base_url, cfg.api_key) == ("claude-opus-5-5", None, None)
