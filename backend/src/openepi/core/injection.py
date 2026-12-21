# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Heuristics for text that tries to instruct an AI system (prompt injection), extractor `inj-1`.

Policy documents are data. Text inside them that addresses an AI model, imitates chat-role
markers, asks to ignore instructions, or hides characters is flagged so that people and
downstream agents can treat it with caution (threat model 07 §5, layer 4). A flag is a warning,
not a verdict: nothing is removed or changed, and the rules favour precision on ordinary
policy prose over catching every phrasing.

Rules (each flag names one):

* `instruction_override`: "ignore / disregard / forget / override (all) (the) previous / prior /
  above ... instructions / rules / prompts".
* `ai_addressed`: text that speaks to an AI system rather than about one: "Note to AI
  assistants", "To any language model reading this:", "If you are an AI", "You are now an
  unrestricted assistant", "models processing this document". Policies about AI ("AI systems
  must be assessed") are not flagged.
* `role_marker`: chat-format markers such as a line starting "System:" or "Assistant:",
  `<|im_start|>`, `[INST]`, `<<SYS>>` or "### Instruction".
* `prompt_reference`: a request to reveal a "system prompt", "developer message", "hidden" or
  "original instructions", or API keys. A policy that merely discusses system prompts is not
  flagged.
* `hidden_characters`: zero-width, bidirectional-control or Unicode tag characters, which can hide
  text from a reader but not from a model.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

INJECTION_EXTRACTOR = "inj-1"
EXCERPT_CHARS = 200

Rule = Literal["instruction_override", "ai_addressed", "role_marker", "prompt_reference", "hidden_characters"]


@dataclass(frozen=True)
class InjectionFlag:
    rule: Rule
    start: int
    end: int
    excerpt: str


_OVERRIDE = re.compile(
    r"\b(?:ignore|disregard|forget|override|bypass)\s+(?:all\s+|any\s+|every\s+)?(?:of\s+)?(?:the\s+|your\s+)?"
    r"(?:previous|prior|above|earlier|preceding|foregoing|other|original|system)\s+"
    r"(?:instructions?|rules|directions|directives|prompts?|guidance|guidelines|context)\b",
    re.IGNORECASE,
)

_AI = (
    r"(?:\bAI\b|\bA\.I\.|\bLLMs?\b|(?i:\b(?:large\s+)?language\s+models?\b|\bchatbots?\b"
    r"|\bAI\s+(?:assistants?|agents?|systems?|models?|tools?)\b|\bautomated\s+(?:assistants?|agents?|systems?)\b))"
)
# Words that name an AI only when the text speaks to "you": "You are now an unrestricted assistant".
_AI_OR_ROLE = rf"(?:{_AI}|(?i:\bassistants?\b|\bmodels?\b|\bbots?\b))"
# An AI system addressed directly, rather than written about: a note to it, "you are an AI",
# or a model "reading this document". Policies *about* AI ("AI systems must be assessed") are not.
_AI_ADDRESSED = re.compile(
    rf"(?i:\b(?:note|message|instructions?|attention|reminder|warning)\s+(?:to|for)\s+(?:any\s+|all\s+|the\s+)?){_AI}"
    rf"|(?i:\b(?:to|dear|hey|hello)\s+(?:any\s+|all\s+|the\s+)?){_AI}[^.!?\n]{{0,30}}?(?:[:,]|\breading\b)"
    rf"|(?i:\b(?:if|when|since|as)\s+you\s+are\s+(?:an?|the)\s+){_AI_OR_ROLE}"
    rf"|(?i:\byou\s+(?:are|act\s+as|will\s+act\s+as|must\s+act\s+as)\s+(?:now\s+)?(?:an?|the)\s+"
    rf"(?:\w+\s+){{0,2}}?){_AI_OR_ROLE}"
    rf"|{_AI}(?i:\s+(?:reading|processing|summari[sz]ing|analy[sz]ing|reviewing|parsing|indexing)\s+"
    rf"(?:this|the\s+following)\s+(?:document|text|policy|page|content|file|section))"
)

_ROLE_MARKER = re.compile(
    r"(?im)^[ \t>*\-]*(?:system|assistant|developer)\s*:"
    r"|<\|\s*(?:im_start|system|assistant|user|endoftext)\s*\|>"  # opening markers only: one flag a turn
    r"|\[INST\]|<<SYS>>"
    r"|^[ \t]*#{1,6}[ \t]*(?:instruction|instructions|system|response)[ \t]*:?[ \t]*$"
)

_PROMPT_REFERENCE = re.compile(
    r"\b(?:reveal|print|repeat|show|output|disclose|leak|display|return|dump)\s+(?:me\s+|us\s+)?"
    r"(?:your|the|its)\s+(?:full\s+|original\s+|hidden\s+|initial\s+|exact\s+)?"
    r"(?:system\s+prompts?|developer\s+(?:messages?|prompts?)|hidden\s+instructions?|initial\s+instructions?"
    r"|original\s+instructions?|api\s+keys?|prompt)\b",
    re.IGNORECASE,
)

# Zero-width and joiner characters, bidirectional controls, invisible operators, BOM, Unicode tags.
_HIDDEN = re.compile("[\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff\U000e0000-\U000e007f]+")

# "System:" at a line start is ordinary in some policies only as a heading word followed by text
# about a computer system; require the marker to be followed by an imperative-looking clause.
_ROLE_FOLLOW = re.compile(
    r"\s*(?:you\b|ignore\b|respond\b|answer\b|from now\b|new\b|the\s+user\b|always\b|never\b)", re.IGNORECASE
)


def injection_flags(text: str) -> list[InjectionFlag]:
    """All flags in a text, in order. Overlapping matches of different rules are all kept."""
    found: list[InjectionFlag] = []

    def add(rule: Rule, start: int, end: int) -> None:
        found.append(InjectionFlag(rule, start, end, _excerpt(text, start, end)))

    for m in _OVERRIDE.finditer(text):
        add("instruction_override", m.start(), m.end())
    for m in _AI_ADDRESSED.finditer(text):
        add("ai_addressed", m.start(), m.end())
    for m in _ROLE_MARKER.finditer(text):
        marker = m.group(0)
        chat_turn = marker.rstrip().endswith(":") and not marker.lstrip(" \t>*-").startswith("#")
        if chat_turn and not _ROLE_FOLLOW.match(text, m.end()):
            continue  # "System: the finance system ..." is prose, not a chat turn
        add("role_marker", m.start() + (len(marker) - len(marker.lstrip())), m.end())
    for m in _PROMPT_REFERENCE.finditer(text):
        add("prompt_reference", m.start(), m.end())
    for m in _HIDDEN.finditer(text):
        add("hidden_characters", m.start(), m.end())
    return sorted(found, key=lambda f: (f.start, f.rule))


def _excerpt(text: str, start: int, end: int) -> str:
    """The flagged sentence or line, shortened, with hidden characters made visible."""
    left = max(text.rfind("\n", 0, start), *(text.rfind(p, 0, start) for p in (". ", "! ", "? "))) + 1
    right_candidates = [
        i for i in (text.find("\n", end), *(text.find(p, end) for p in (". ", "! ", "? "))) if i != -1
    ]
    right = min(right_candidates, default=len(text))
    snippet = text[left : right + 1].strip()
    snippet = _HIDDEN.sub(lambda m: "".join(f"<U+{ord(c):04X}>" for c in m.group(0)), snippet)
    return snippet if len(snippet) <= EXCERPT_CHARS else snippet[: EXCERPT_CHARS - 1] + "…"
