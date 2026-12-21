# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""A stand-in model for the statement benchmark: it answers with the labelled statements whose
quotes appear in the provisions it is sent. It tests the harness (matching and scoring), not a
model's quality."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from openepi.core.evidence import normalize_quote
from openepi.evaluation.suite import ExpectedStatement, Suite
from openepi.infra.llm import Completion, Message

_BLOCK = re.compile(r'<(data-[0-9a-f]+) label="provision" ref="([^"]+)">\n(.*?)\n</\1>', re.DOTALL)


@dataclass
class OracleLLM:
    labels: list[ExpectedStatement]
    kind_of: Callable[[ExpectedStatement], str] = lambda label: label.kind
    provider: str = "oracle"
    model: str = "labels"
    calls: int = field(default=0)

    @classmethod
    def for_suite(cls, suite: Suite, **kwargs: Any) -> OracleLLM:
        labels = [s for d in suite.corpus.documents for v in d.versions for s in (v.statements or [])]
        return cls(labels, **kwargs)

    def complete(
        self,
        system: str,
        messages: Sequence[Message],
        *,
        json_schema: Any = None,
        max_output_tokens: Any = None,
    ) -> Completion:
        self.calls += 1
        out = []
        for _tag, ref, text in _BLOCK.findall(messages[0].content):
            body = normalize_quote(text)
            for label in self.labels:
                if normalize_quote(label.quote) in body:
                    out.append({
                        "provision": ref, "kind": self.kind_of(label), "quote": label.quote,
                        "text": f"restated: {label.quote}", "modality_cue": None, "subject": None,
                        "action": None, "object": None, "conditions": [],
                        "facets": {"data_categories": [], "thresholds": [], "domains": []},
                    })  # fmt: skip
        return Completion(json.dumps({"statements": out}), self.provider, self.model, "end_turn",
                          input_tokens=100, output_tokens=10)  # fmt: skip
