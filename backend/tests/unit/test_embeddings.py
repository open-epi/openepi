# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
import pytest

from openepi.config import Settings
from openepi.infra.embeddings import EmbeddingClient, EmbeddingConfig, EmbeddingError, to_pgvector
from tests.support.fake_embeddings import DIMS, fake_embedding_server, vector


def _client(url: str, **kw: object) -> EmbeddingClient:
    return EmbeddingClient(EmbeddingConfig(base_url=url, model="m", dimensions=DIMS, **kw))  # type: ignore[arg-type]


def test_batches_keep_input_order_and_send_the_key() -> None:
    with fake_embedding_server() as srv:
        texts = [f"text number {i}" for i in range(5)]
        out = _client(srv.url, batch_size=2, api_key="k-123").embed_documents(texts)
    assert out == [vector(t) for t in texts]
    assert len(srv.requests) == 3 and all(r["auth"] == "Bearer k-123" for r in srv.requests)
    assert srv.requests[0]["path"] == "/v1/embeddings" and srv.requests[0]["model"] == "m"


def test_query_gets_the_instruction_prefix() -> None:
    with fake_embedding_server() as srv:
        _client(srv.url, query_instruction="Query: ").embed_query("retention")
    assert srv.requests[0]["input"] == ["Query: retention"]


def test_wrong_dimensions_are_refused() -> None:
    with fake_embedding_server() as srv:
        srv.dims = 768
        with pytest.raises(EmbeddingError, match="1024-dimension"):
            _client(srv.url).embed_query("x")


def test_server_errors_and_unreachable() -> None:
    with fake_embedding_server() as srv:
        srv.fail_with = 500
        with pytest.raises(EmbeddingError, match="answered 500"):
            _client(srv.url).embed_query("x")
    with pytest.raises(EmbeddingError, match="could not be reached"):
        _client("http://127.0.0.1:9", timeout_seconds=1).embed_query("x")
    with pytest.raises(EmbeddingError, match="http"):
        _client("file:///etc").embed_query("x")


def test_settings_build_a_client_only_when_configured() -> None:
    assert Settings().embedding_client() is None  # type: ignore[call-arg]
    client = Settings(embeddings_url="http://m:1/v1", embeddings_api_key="s").embedding_client()  # type: ignore[call-arg, arg-type]
    assert (
        client is not None and client.config.api_key == "s" and client.config.model == "qwen3-embedding:0.6b"
    )


def test_pgvector_text_form() -> None:
    assert to_pgvector([0.5, -1, 2e-9]) == "[0.5,-1.0,2e-09]"


def test_dimensions_are_sent_only_when_asked() -> None:
    with fake_embedding_server() as srv:
        _client(srv.url).embed_query("x")
        _client(srv.url, send_dimensions=True).embed_query("x")
    assert "dimensions" not in srv.requests[0] and srv.requests[1]["dimensions"] == DIMS
