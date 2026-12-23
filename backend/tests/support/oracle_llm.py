# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""A stand-in model for the benchmark. For statement extraction it answers with the labelled
statements whose quotes appear in the provisions it is sent; for an assessment, with the case's
key: the expected provisions it was sent, shaped so that code computes the expected outcome. It
tests the harness (matching and scoring), not a model's quality."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from openepi.core.evidence import normalize_quote
from openepi.evaluation.suite import AssessCase, ExpectedLink, ExpectedStatement, RelateCase, Suite
from openepi.infra.llm import Completion, Message

_BLOCK = re.compile(r'<(data-[0-9a-f]+) label="provision" ref="([^"]+)">\n(.*?)\n</\1>', re.DOTALL)
_ANY_BLOCK = re.compile(r'<(data-[0-9a-f]+) label="(\w+)" ref="([^"]+)">\n(.*?)\n</\1>', re.DOTALL)


@dataclass
class OracleLLM:
    labels: list[ExpectedStatement]
    cases: list[AssessCase] = field(default_factory=list)
    links: list[ExpectedLink] = field(default_factory=list)
    kind_of: Callable[[ExpectedStatement], str] = lambda label: label.kind
    provider: str = "oracle"
    model: str = "labels"
    calls: int = field(default=0)

    @classmethod
    def for_suite(cls, suite: Suite, **kwargs: Any) -> OracleLLM:
        labels = [s for d in suite.corpus.documents for v in d.versions for s in (v.statements or [])]
        cases = [c for c in suite.cases.cases if isinstance(c, AssessCase)]
        links = [k for c in suite.cases.cases if isinstance(c, RelateCase) for k in c.expect]
        return cls(labels, cases, links, **kwargs)

    def complete(
        self,
        system: str,
        messages: Sequence[Message],
        *,
        json_schema: Any = None,
        max_output_tokens: Any = None,
    ) -> Completion:
        self.calls += 1
        if "links" in (json_schema or {}).get("properties", {}):
            return self._relate(messages[0].content)
        if messages[0].content.startswith("Question: "):
            if "citations" in (json_schema or {}).get("properties", {}):
                return self._baseline(messages[0].content)
            return self._assess(messages[0].content)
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

    def _relate(self, content: str) -> Completion:
        """The expected links whose two quotes are in the focus and a candidate it was sent."""
        blocks = [(label, ref, normalize_quote(text)) for _t, label, ref, text in _ANY_BLOCK.findall(content)]
        focus = next(text for label, _ref, text in blocks if label == "focus")
        out = [
            {"candidate": ref, "type": k.type, "focus_quote": k.source_quote,
             "candidate_quote": k.target_quote, "rationale": "From the key."}
            for k in self.links if normalize_quote(k.source_quote) in focus
            for label, ref, text in blocks if label == "candidate" and normalize_quote(k.target_quote) in text
        ]  # fmt: skip
        return Completion(json.dumps({"links": out}), self.provider, self.model, "end_turn",
                          input_tokens=100, output_tokens=10)  # fmt: skip

    def _case(self, content: str) -> tuple[AssessCase | None, list[tuple[str, str, str]]]:
        question = content.split("\n", 1)[0].removeprefix("Question: ")
        situation = (
            content.split("\n\nSituation: ", 1)[1].split("\n", 1)[0] if "\n\nSituation: " in content else None
        )
        blocks = _BLOCK.findall(content)
        sent = normalize_quote(" ".join(text for _tag, _ref, text in blocks))
        same = [c for c in self.cases if c.question == question and c.situation == situation]
        return max(
            same, key=lambda c: sum(normalize_quote(i.quote) in sent for i in c.expect), default=None
        ), blocks

    def _baseline(self, content: str) -> Completion:
        """The key, answered as a RAG model would: cites what it was shown, picks the outcome."""
        case, blocks = self._case(content)
        citations = [
            {"excerpt": ref, "quote": item.quote}
            for _tag, ref, text in blocks for item in (case.expect if case else [])
            if normalize_quote(item.quote) in normalize_quote(text)
        ]  # fmt: skip
        answer = {
            "answer": "From the key.", "outcome": case.outcome if case else "insufficient_information",
            "citations": citations, "missing_facts": [" ".join(w) for w in case.missing] if case else [],
        }  # fmt: skip
        return Completion(json.dumps(answer), self.provider, self.model, "end_turn",
                          input_tokens=100, output_tokens=10)  # fmt: skip

    def _assess(self, content: str) -> Completion:
        question = content.split("\n", 1)[0].removeprefix("Question: ")
        situation = (
            content.split("\n\nSituation: ", 1)[1].split("\n", 1)[0] if "\n\nSituation: " in content else None
        )
        blocks = _BLOCK.findall(content)
        sent = normalize_quote(" ".join(text for _tag, _ref, text in blocks))
        same = [c for c in self.cases if c.question == question and c.situation == situation]
        # Cases that share a question differ by date or caller: take the one whose key was sent.
        case = max(same, key=lambda c: sum(normalize_quote(i.quote) in sent for i in c.expect), default=None)
        items: list[dict[str, Any]] = []
        if case is not None:
            for _tag, ref, text in blocks:
                for item in case.expect:
                    if normalize_quote(item.quote) in normalize_quote(text):
                        items.append({
                            "candidate": ref, "quote": item.quote,
                            "applicability": "applies_if" if case.outcome == "conditional" else "applies",
                            "statement_kind": "obligation", "text": f"restated: {item.quote}",
                            "responsible_actor": None, "conditions": [],
                            "missing_facts": [" ".join(words) for words in case.missing] if not items else [],
                            "contradicted_by_situation": case.outcome == "potentially_inconsistent",
                        })  # fmt: skip
        outcome = case.outcome if case is not None else None
        answer = {
            "summary": "From the key.", "items": items,
            "potential_conflicts": [{"items": [0, 1], "reason": "key"}]
            if outcome == "conflicting_requirements" else [],
            "interpretation_flags": ["key"] if outcome == "human_review_required" else [],
        }  # fmt: skip
        return Completion(json.dumps(answer), self.provider, self.model, "end_turn",
                          input_tokens=100, output_tokens=10)  # fmt: skip
