# 10. Cloud model platforms and AI gateways

Date: 2026-12-20 · Status: accepted (D-24)

## Context
Many organizations may use models only through their own cloud account (Amazon Bedrock,
Microsoft Foundry), or only through an AI gateway (LiteLLM, Kong AI Gateway, Portkey,
Cloudflare AI Gateway and others) that holds the provider keys, enforces quotas and logs
usage. ADR 0009 covered Claude from Anthropic, OpenAI, Gemini and any OpenAI-compatible
server. The maintainers also asked about GitHub Copilot.

## Decision
- Two more Claude providers, both through Anthropic's official SDK (no new default
  dependency):
  - `bedrock`: Claude on Amazon Bedrock through its Anthropic Messages API endpoint
    (`AnthropicBedrockMantle`; model ids such as `anthropic.claude-opus-5-5`). It authenticates
    with an Amazon Bedrock API key, or with AWS SigV4 credentials when the optional `aws` extra
    (boto3, Apache-2.0) is installed.
  - `foundry`: Claude on Microsoft Foundry (`AnthropicFoundry`), by resource name and API key.
    The model is the deployment name.
- Two presets for the other models on those platforms, through the existing OpenAI-compatible
  adapter: `bedrock_openai` (`https://bedrock-mantle.{region}.api.aws/v1`) and `foundry_openai`
  (`https://{resource}.openai.azure.com/openai/v1`).
- Anthropic's server-side refusal fallback is used only with Anthropic's own API; Bedrock and
  Foundry do not offer it. A refusal there is reported as a refusal.
- AI gateways: `OPENEPI_LLM_BASE_URL` points either adapter at the gateway. A gateway that
  authenticates with its own header gets it from `OPENEPI_LLM_EXTRA_HEADERS` (a JSON object,
  treated as a secret; only header names are ever printed). When those headers are set, no
  key is configured and the base URL is overridden, the Claude adapter sends no Authorization
  header. Embeddings have the same option (`OPENEPI_EMBEDDINGS_EXTRA_HEADERS`).
  `OPENEPI_LLM_REFUSAL_FALLBACKS=false` helps when a gateway rejects Anthropic beta headers.
- GitHub Copilot is not a provider. GitHub Models, GitHub's model API for applications, was
  retired on 2026-07-30. GitHub's Copilot SDK embeds an agent runtime, needs a Copilot
  subscription, and bills usage to the signed-in account. Copilot's chat endpoint is not
  documented for use by other applications. Organizations that buy models through Microsoft
  can use `foundry` or `foundry_openai`.

## Consequences
- The `aws` extra adds boto3 and its closure (all on the licence allow-list) only when it is
  installed. CI checks its licences and vulnerabilities.
- Bedrock, Foundry and gateway support is tested against a local stand-in server only. Each
  needs one real check (`openepi llm check`) with real credentials before a release, including
  whether each platform accepts `output_config.effort`.
- Entra ID (keyless) authentication for Foundry is not supported yet; it would need
  `azure-identity`.
