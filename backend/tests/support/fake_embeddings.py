# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""A stand-in for an OpenAI-compatible embeddings server.

Vectors are deterministic bags of "concepts": words are mapped through a small synonym table
(so "retain" and "kept" share a concept, the way a real model would place them close) and
hashed into 1024 dimensions. Good enough to test that semantic search finds passages with no
words in common with the query.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DIMS = 1024
CONCEPTS = {
    "keep": "retain", "kept": "retain", "retain": "retain", "retention": "retain", "retained": "retain",
    "store": "retain", "stored": "retain", "preserve": "retain",
    "year": "year", "years": "year", "annual": "year", "annually": "year", "yearly": "year",
    "record": "record", "records": "record", "document": "record", "documents": "record", "files": "record",
    "review": "review", "reviewed": "review", "audit": "review", "assessed": "review",
}  # fmt: skip


def vector(text: str) -> list[float]:
    v = [0.0] * DIMS
    for word in re.findall(r"[a-z]+", text.lower()):
        concept = CONCEPTS.get(word, word)
        v[int(hashlib.sha256(concept.encode()).hexdigest(), 16) % DIMS] += 1.0
    norm = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / norm for x in v]


@dataclass
class FakeEmbeddings:
    port: int
    requests: list[dict[str, object]] = field(default_factory=list)
    fail_with: int | None = None
    dims: int = DIMS

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"


@contextmanager
def fake_embedding_server() -> Iterator[FakeEmbeddings]:
    state = FakeEmbeddings(port=0)

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            state.requests.append({"path": self.path, "auth": self.headers.get("Authorization"), **body})
            if state.fail_with:
                self.send_response(state.fail_with)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            inputs = body["input"] if isinstance(body["input"], list) else [body["input"]]
            data = [
                {
                    "object": "embedding",
                    "index": i,
                    "embedding": vector(t)[: state.dims] + [0.0] * (state.dims - DIMS),
                }
                for i, t in enumerate(inputs)
            ]
            data.reverse()  # servers may answer out of order; clients must sort by index
            out = json.dumps({"object": "list", "data": data, "model": body["model"]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *args: object) -> None:
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    state.port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield state
    finally:
        httpd.shutdown()
        httpd.server_close()
