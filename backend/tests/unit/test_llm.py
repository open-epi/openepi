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
    cfg = LLMConfig(
        provider="anthropic", model=kw.pop("model", "claude-opus-5-5"), api_key="sk-test", base_url=base, **kw
    )
    client = build_client(cfg)
    assert isinstance(client, AnthropicLLM)
    client._client = client._client.with_options(max_retries=0)
    return client


def _chat(base: str, **kw: Any) -> OpenAICompatibleLLM:
    cfg = LLMConfig(
        provider=kw.pop("provider", "openai_compatible"), model="local-model", base_url=base + "/v1", **kw
    )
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
        "OK",
        "anthropic",
        "claude-opus-5-5",
        False,
        False,
    )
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
        "effort": "xhigh",
        "format": {"type": "json_schema", "schema": SCHEMA},
    }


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
        value, _ = complete_json(
            _chat(srv.base, provider="openai", token_field="max_completion_tokens"), "s", ASK, SCHEMA
        )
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
        "anthropic",
        "claude-opus-5-5",
        None,
        None,
        "high",
    )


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
    for name in (
        "OPENEPI_LLM_MODEL",
        "OPENEPI_LLM_BASE_URL",
        "OPENEPI_LLM_API_KEY",
        "OPENEPI_LLM_AWS_REGION",
        "OPENEPI_LLM_AZURE_RESOURCE",
        "OPENEPI_LLM_EXTRA_HEADERS",
    ):
        monkeypatch.setenv(name, "")
    cfg = Settings().llm_config()
    assert cfg is not None and (cfg.model, cfg.base_url, cfg.api_key) == ("claude-opus-5-5", None, None)
    assert (cfg.aws_region, cfg.azure_resource, dict(cfg.extra_headers)) == (None, None, {})


# --- Claude on Amazon Bedrock and Microsoft Foundry, AI gateways -------------------------------


def _no_cloud_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "AWS_BEARER_TOKEN_BEDROCK",
        "ANTHROPIC_AWS_API_KEY",
        "ANTHROPIC_FOUNDRY_API_KEY",
        "ANTHROPIC_BEDROCK_MANTLE_BASE_URL",
    ):
        monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize(("provider", "prefix"), [("bedrock", "/anthropic"), ("foundry", "/anthropic")])
def test_claude_on_bedrock_and_foundry(provider: str, prefix: str, monkeypatch: pytest.MonkeyPatch) -> None:
    _no_cloud_env(monkeypatch)
    with fake_llm_server() as srv:
        cfg = LLMConfig(
            provider=provider,
            model="anthropic.claude-opus-5-5",
            api_key="cloud-key",  # type: ignore[arg-type]
            base_url=srv.base + prefix,
            aws_region="us-east-1",
            azure_resource="r",
        )
        client = build_client(cfg)
        assert isinstance(client, AnthropicLLM) and not client.uses_refusal_fallbacks
        out = client.complete("Be brief.", ASK)
    req = srv.requests[0]
    headers = {k.lower(): v for k, v in req["headers"].items()}
    assert req["path"].startswith(prefix + "/v1/messages")
    assert "cloud-key" in headers.get("authorization", "") + headers.get("x-api-key", "") + headers.get(
        "api-key", ""
    )
    assert "fallbacks" not in req["body"] and FALLBACK_BETA not in headers.get("anthropic-beta", "")
    assert req["body"]["thinking"] == {"type": "adaptive"}
    assert out.provider == provider and out.text == "OK"


def test_bedrock_error_messages_name_the_cloud(monkeypatch: pytest.MonkeyPatch) -> None:
    _no_cloud_env(monkeypatch)
    with fake_llm_server() as srv:
        srv.fail_with = 401
        cfg = LLMConfig(provider="bedrock", model="m", api_key="k", base_url=srv.base, aws_region="us-east-1")
        client = build_client(cfg)
        assert isinstance(client, AnthropicLLM)
        client._client = client._client.with_options(max_retries=0)
        with pytest.raises(LLMError, match="Amazon Bedrock rejected the credentials"):
            client.complete("s", ASK)


def test_bedrock_without_a_key_needs_the_aws_extra(monkeypatch: pytest.MonkeyPatch) -> None:
    _no_cloud_env(monkeypatch)
    try:
        import boto3  # type: ignore[import-not-found]  # noqa: F401
    except ImportError:
        pass
    else:
        pytest.skip("boto3 is installed; SigV4 is available")
    with pytest.raises(LLMError, match="aws"):
        client = build_client(
            LLMConfig(provider="bedrock", model="m", aws_region="us-east-1", base_url="http://127.0.0.1:9")
        )
        client.complete("s", ASK)


def test_gateway_authenticates_with_its_own_headers(monkeypatch: pytest.MonkeyPatch) -> None:
    _no_cloud_env(monkeypatch)
    with fake_llm_server() as srv:
        cfg = LLMConfig(
            provider="anthropic",
            model="claude-opus-5-5",
            base_url=srv.base,
            extra_headers={"apikey": "kong-key", "x-route": "policy"},
        )
        build_client(cfg).complete("s", ASK)
        _chat(srv.base, extra_headers={"x-portkey-api-key": "pk"}).complete("s", ASK)
    claude, chat = ({k.lower(): v for k, v in r["headers"].items()} for r in srv.requests)
    assert claude["apikey"] == "kong-key" and claude["x-route"] == "policy"
    assert "authorization" not in claude and "x-api-key" not in claude
    assert chat["x-portkey-api-key"] == "pk"


def test_config_repr_hides_keys_and_header_values() -> None:
    cfg = LLMConfig(provider="anthropic", model="m", api_key="sk-secret", extra_headers={"apikey": "hidden"})
    assert "sk-secret" not in repr(cfg) and "hidden" not in repr(cfg)


def test_settings_for_bedrock_and_foundry() -> None:
    bedrock = Settings(llm_provider="bedrock", llm_aws_region="eu-west-1").llm_config()
    assert bedrock and (bedrock.model, bedrock.base_url, bedrock.aws_region) == (
        "anthropic.claude-opus-5-5",
        None,
        "eu-west-1",
    )
    other = Settings(
        llm_provider="bedrock_openai", llm_model="openai.gpt-oss-120b", llm_aws_region="us-west-2"
    )
    cfg = other.llm_config()
    assert cfg and cfg.base_url == "https://bedrock-mantle.us-west-2.api.aws/v1"
    assert isinstance(other.llm_client(), OpenAICompatibleLLM)
    foundry = Settings(llm_provider="foundry", llm_azure_resource="contoso-ai").llm_config()
    assert foundry and (foundry.model, foundry.azure_resource) == ("claude-opus-5-5", "contoso-ai")
    gpt = Settings(
        llm_provider="foundry_openai", llm_model="my-gpt", llm_azure_resource="contoso-ai"
    ).llm_config()
    assert gpt and gpt.base_url == "https://contoso-ai.openai.azure.com/openai/v1"
    assert gpt.token_field == "max_completion_tokens"
    with pytest.raises(ValueError, match="OPENEPI_LLM_AWS_REGION"):
        Settings(llm_provider="bedrock_openai", llm_model="m").llm_config()
    with pytest.raises(ValueError, match="OPENEPI_LLM_AZURE_RESOURCE"):
        Settings(llm_provider="foundry").llm_config()
    with pytest.raises(ValueError, match="OPENEPI_LLM_AZURE_RESOURCE"):
        Settings(llm_provider="foundry_openai", llm_model="m").llm_config()
    with pytest.raises(ValueError):
        Settings(llm_aws_region="us-east-1.evil.example/")


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ("not json", "JSON object"),
        ('["apikey"]', "JSON object"),
        ('{"Content-Type": "text/plain"}', "set by OpenEPI"),
        ('{"bad header": "x"}', "valid name"),
        ('{"apikey": "a\\r\\nX-Injected: 1"}', "valid name"),
        ('{"apikey": 5}', "valid name"),
    ],
)
def test_extra_headers_are_validated_without_echoing_values(raw: str, message: str) -> None:
    with pytest.raises(ValueError, match=message) as err:
        Settings(llm_extra_headers=raw).llm_config()  # type: ignore[arg-type]
    assert "X-Injected" not in str(err.value) and "text/plain" not in str(err.value)


def test_extra_headers_reach_both_clients() -> None:
    s = Settings(
        llm_extra_headers='{"apikey": "k1"}',
        embeddings_url="http://gw/v1",  # type: ignore[arg-type]
        embeddings_extra_headers='{"apikey": "k2"}',
    )
    cfg = s.llm_config()
    assert cfg and dict(cfg.extra_headers) == {"apikey": "k1"}
    emb = s.embedding_client()
    assert emb is not None and dict(emb.config.extra_headers) == {"apikey": "k2"}
    assert "k1" not in repr(s) and "k2" not in repr(s)


def test_llm_show_prints_header_names_but_not_values(capsys: pytest.CaptureFixture[str]) -> None:
    import argparse

    from openepi.cli import _llm_command

    settings = Settings(
        llm_provider="bedrock",
        llm_aws_region="ca-central-1",  # type: ignore[arg-type]
        llm_extra_headers='{"x-gateway-key": "very-secret"}',
    )
    assert _llm_command(argparse.Namespace(action="show"), settings) == 0
    out = capsys.readouterr().out
    assert "anthropic.claude-opus-5-5" in out and "ca-central-1" in out and "x-gateway-key" in out
    assert "very-secret" not in out


def test_only_an_openai_compatible_endpoint_can_be_declared_self_hosted() -> None:
    with pytest.raises(ValueError, match="SELF_HOSTED"):
        Settings(llm_provider="anthropic", llm_self_hosted=True)
    s = Settings(
        llm_provider="openai_compatible",
        llm_base_url="http://ollama:11434/v1",
        llm_model="m",
        llm_self_hosted=True,
    )
    guard = s.model_guard()
    assert guard is not None and guard.external is False
    default = Settings(llm_provider="openai_compatible", llm_base_url="http://ollama:11434/v1", llm_model="m")
    assert default.model_guard().external is True  # type: ignore[union-attr]  # undeclared counts as external
    assert Settings(llm_provider="none").model_guard() is None


def test_a_spending_budget_needs_prices() -> None:
    with pytest.raises(ValueError, match="PRICE"):
        Settings(llm_monthly_cost_budget="50")  # type: ignore[arg-type]
    s = Settings(
        llm_monthly_token_budget=1_000_000,
        llm_monthly_cost_budget="50",  # type: ignore[arg-type]
        llm_price_input_per_mtok="4",  # type: ignore[arg-type]
        llm_price_output_per_mtok="20",  # type: ignore[arg-type]
    )
    guard = s.model_guard()
    assert guard is not None and guard.budget.monthly_tokens == 1_000_000
    assert guard.prices is not None and guard.prices.cost(1_000_000, 0) == 4


def test_llm_show_reports_reach_and_budget(capsys: pytest.CaptureFixture[str]) -> None:
    import argparse

    from openepi.cli import _llm_command

    assert _llm_command(argparse.Namespace(action="show"), Settings(llm_monthly_token_budget=500)) == 0
    out = capsys.readouterr().out
    assert "reach:    external" in out and "500 token limit" in out


def test_empty_budget_settings_mean_no_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("TOKEN_BUDGET", "COST_BUDGET"):
        monkeypatch.setenv(f"OPENEPI_LLM_MONTHLY_{name}", "")
    for name in ("INPUT", "OUTPUT"):
        monkeypatch.setenv(f"OPENEPI_LLM_PRICE_{name}_PER_MTOK", "")
    s = Settings()
    assert s.llm_monthly_token_budget is None and s.llm_monthly_cost_budget is None
