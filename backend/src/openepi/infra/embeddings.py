# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Embeddings through any OpenAI-compatible `/embeddings` endpoint.

Works with local model servers (Ollama, llama.cpp, vLLM, Text Embeddings Inference, LM Studio)
and with AI gateways and cloud APIs. Which endpoint receives document text is the operator's
choice: the default configuration sends nothing anywhere, and the intended default is a model
server on the same host. Text sent for embedding is never logged.
"""

from __future__ import annotations

import json
import math
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from openepi import __version__
from openepi.infra.db import Conn

MAX_INPUT_CHARS = 8_000  # a provision's text beyond this is truncated for embedding only


class EmbeddingError(Exception):
    """The embedding server failed or answered something unusable. Safe to show to operators."""


@dataclass(frozen=True)
class EmbeddingConfig:
    base_url: str  # e.g. http://ollama:11434/v1
    model: str
    dimensions: int
    api_key: str | None = None
    query_instruction: str = ""
    batch_size: int = 32
    timeout_seconds: float = 60.0
    send_dimensions: bool = False  # ask the server for `dimensions`-length vectors (OpenAI-style parameter)
    extra_headers: Mapping[str, str] = field(default_factory=dict)  # e.g. an AI gateway's key; may be secret

    def __repr__(self) -> str:  # never print keys or header values
        return f"EmbeddingConfig(base_url={self.base_url!r}, model={self.model!r})"


class EmbeddingClient:
    def __init__(self, config: EmbeddingConfig) -> None:
        self.config = config

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        out: list[list[float]] = []
        size = max(1, self.config.batch_size)
        for i in range(0, len(texts), size):
            out.extend(self._embed([t[:MAX_INPUT_CHARS] for t in texts[i : i + size]]))
        return out

    def embed_query(self, text: str) -> list[float]:
        return self._embed([self.config.query_instruction + text[:MAX_INPUT_CHARS]])[0]

    def _embed(self, inputs: list[str]) -> list[list[float]]:
        if not inputs:
            return []
        request_body: dict[str, Any] = {
            "model": self.config.model,
            "input": inputs,
            "encoding_format": "float",
        }
        if self.config.send_dimensions:
            request_body["dimensions"] = self.config.dimensions
        body = json.dumps(request_body).encode()
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": f"OpenEPI/{__version__}",
        }
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"
        headers.update(self.config.extra_headers)
        url = self.config.base_url.rstrip("/") + "/embeddings"
        if not url.startswith(("http://", "https://")):
            raise EmbeddingError("the embeddings URL must start with http:// or https://")
        request = urllib.request.Request(url, data=body, headers=headers, method="POST")  # noqa: S310 - checked
        try:
            with urllib.request.urlopen(request, timeout=self.config.timeout_seconds) as response:  # noqa: S310
                payload: Any = json.loads(response.read(64 * 1024 * 1024))
        except urllib.error.HTTPError as exc:
            raise EmbeddingError(f"the embedding server answered {exc.code}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise EmbeddingError(f"the embedding server could not be reached ({type(exc).__name__})") from exc
        except json.JSONDecodeError as exc:
            raise EmbeddingError("the embedding server did not return JSON") from exc
        return self._vectors(payload, len(inputs))

    def _vectors(self, payload: Any, expected: int) -> list[list[float]]:
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, list) or len(data) != expected:
            raise EmbeddingError("the embedding server returned the wrong number of embeddings")
        ordered = sorted(data, key=lambda item: item.get("index", 0) if isinstance(item, dict) else 0)
        vectors: list[list[float]] = []
        for item in ordered:
            vector = item.get("embedding") if isinstance(item, dict) else None
            if not isinstance(vector, list) or len(vector) != self.config.dimensions:
                raise EmbeddingError(
                    f"expected {self.config.dimensions}-dimension embeddings from model {self.config.model!r}"
                )
            floats = [float(x) for x in vector]
            if not all(math.isfinite(x) for x in floats):
                raise EmbeddingError("the embedding server returned a non-finite number")
            vectors.append(floats)
        return vectors


def to_pgvector(vector: Sequence[float]) -> str:
    """The text form pgvector accepts, e.g. '[0.1,0.2]'."""
    return "[" + ",".join(repr(float(x)) for x in vector) + "]"


def embed_version(conn: Conn, client: EmbeddingClient, version_id: UUID) -> int:
    """Embed the provisions of a parsed version that have no embedding for the client's model.
    Returns how many were embedded."""
    model = client.config.model
    rows = conn.execute(
        """SELECT ps.provision_id, ps.body FROM provision_search ps
           WHERE ps.version_id = %s AND NOT EXISTS (
               SELECT 1 FROM provision_embedding e WHERE e.provision_id = ps.provision_id AND e.model = %s)
           ORDER BY ps.provision_id""",
        (version_id, model),
    ).fetchall()
    vectors = client.embed_documents([r["body"] for r in rows])
    for row, vector in zip(rows, vectors, strict=True):
        conn.execute(
            """INSERT INTO provision_embedding (provision_id, model, version_id, embedding)
               VALUES (%s, %s, %s, %s::vector) ON CONFLICT DO NOTHING""",
            (row["provision_id"], model, version_id, to_pgvector(vector)),
        )
    return len(rows)
