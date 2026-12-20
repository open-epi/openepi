# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""A stand-in model server answering both the Anthropic Messages API (`POST /v1/messages`) and
the OpenAI-style chat completions API (`POST .../chat/completions`). Records every request so
tests can check what each adapter sends; never contacts a real provider."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


@dataclass
class FakeLLM:
    port: int
    requests: list[dict[str, Any]] = field(default_factory=list)
    reply: str = "OK"
    stop_reason: str = "end_turn"  # Anthropic stop_reason; mapped for chat completions
    fallback: bool = False  # Anthropic: report that a fallback model served the turn
    refusal: str | None = None  # chat completions: message.refusal
    fail_with: int | None = None

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"


_FINISH = {"end_turn": "stop", "max_tokens": "length", "refusal": "content_filter"}


@contextmanager
def fake_llm_server() -> Iterator[FakeLLM]:
    state = FakeLLM(port=0)

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            state.requests.append({"path": self.path, "headers": dict(self.headers.items()), "body": body})
            if state.fail_with:
                self._send(state.fail_with, {"type": "error", "error": {"type": "api_error", "message": "x"}})
            elif self.path.endswith("/messages"):
                self._send(200, self._anthropic(body))
            else:
                self._send(200, self._chat(body))

        def _anthropic(self, body: dict[str, Any]) -> dict[str, Any]:
            content: list[dict[str, Any]] = [{"type": "thinking", "thinking": "", "signature": "sig"}]
            usage: dict[str, Any] = {"input_tokens": 12, "output_tokens": 3}
            model = body["model"]
            if state.fallback:
                model = "claude-opus-4-8"
                usage["iterations"] = [
                    {"type": "message", "input_tokens": 12, "output_tokens": 1},
                    {"type": "fallback_message", "input_tokens": 12, "output_tokens": 2},
                ]
            if state.stop_reason != "refusal":
                content.append({"type": "text", "text": state.reply})
            return {
                "id": "msg_fake", "type": "message", "role": "assistant", "model": model,
                "content": content, "stop_reason": state.stop_reason, "stop_sequence": None, "usage": usage,
            }  # fmt: skip

        def _chat(self, body: dict[str, Any]) -> dict[str, Any]:
            message: dict[str, Any] = {"role": "assistant", "content": None if state.refusal else state.reply}
            if state.refusal:
                message["refusal"] = state.refusal
            return {
                "id": "chatcmpl-fake", "object": "chat.completion", "model": body["model"],
                "choices": [{"index": 0, "message": message, "finish_reason": _FINISH[state.stop_reason]}],
                "usage": {"prompt_tokens": 9, "completion_tokens": 2, "total_tokens": 11},
            }  # fmt: skip

        def _send(self, status: int, payload: dict[str, Any]) -> None:
            out = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.send_header("request-id", "req_fake")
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
