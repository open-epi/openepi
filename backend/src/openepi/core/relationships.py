# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Relationships a model infers between provisions (E6.3; 05 §2).

For one provision (the focus) a model sees a few related provisions (candidates) and says which
of them the focus implements, makes an exception to, or assigns responsibility for, with an
exact quote from each side. Code then finds both quotes in their own provisions. A link whose
quotes are not both found exactly once is dropped: an inferred link is only kept with its
evidence. Inferred links are AI output (origin ai_inferred) and are reviewable.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict

from openepi.core.evidence import AmbiguousQuoteError, QuoteNotFoundError, locate_quote
from openepi.core.prompts import Prompt, register

RelationshipType = Literal["implements", "exception_to", "assigns_responsibility"]
TYPES: tuple[str, ...] = RelationshipType.__args__  # type: ignore[attr-defined]

MAX_RATIONALE = 1_000
MIN_FOCUS_CHARS = 40  # shorter own text is a heading or a stub
MAX_CANDIDATES = 6
MAX_CANDIDATE_CHARS = 3_000
MAX_FOCUS = 200  # provisions per run, which bounds model calls per run


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProposedLink(_Strict):
    candidate: str
    type: RelationshipType
    focus_quote: str
    candidate_quote: str
    rationale: str


class Inference(_Strict):
    links: list[ProposedLink]


INSTRUCTIONS = """\
You find how provisions of an organization's policy documents relate to each other. The block
labelled "focus" is one provision. The blocks labelled "candidate" are provisions from other
documents, or from elsewhere in the same document, that may be related to it.

For each candidate that the focus clearly relates to in one of these ways, return one link:

- implements: the focus puts the candidate into practice. It sets out how, by whom or when
  something the candidate requires or permits is done (for example a procedure step that carries
  out a policy requirement).
- exception_to: the focus makes an explicit exception to, or carve-out from, a rule the candidate
  states.
- assigns_responsibility: the focus names who is responsible or accountable for something the
  candidate requires.

Each link has:
- candidate: the ref of the candidate block.
- type: one of the three above.
- focus_quote: the shortest exact, contiguous passage from the focus block that shows the
  relationship, copied character for character.
- candidate_quote: the same from the candidate block: the requirement, rule or duty concerned.
- rationale: one or two sentences, in the documents' language, saying why.

Rules: return a link only when the texts show it; sharing a topic or a word is not enough, and a
mere mention or citation is not a link of these types. Never paraphrase in quotes, join separate
passages or add ellipses. Answer with a JSON object {"links": [...]}; an empty list is a valid
and common answer."""

PROMPT = register(
    Prompt(
        id="relationships.infer",
        version=1,
        instructions=INSTRUCTIONS,
        output=Inference,
        description="Implements, exception_to and assigns_responsibility links for one provision (E6.3)",
    )
)

TASK = (
    "Which candidates does the focus provision implement, make an exception to, or assign responsibility for?"
)


@dataclass(frozen=True)
class Span:
    """A provision's own text inside its version's canonical text."""

    provision_id: str
    version_id: str
    ref: str
    canonical_text: str
    char_start: int
    char_end: int

    @property
    def text(self) -> str:
        return self.canonical_text[self.char_start : self.char_end]


@dataclass(frozen=True)
class CheckedLink:
    type: str
    to: Span
    from_span: tuple[int, int]
    to_span: tuple[int, int]
    from_quote: str
    to_quote: str
    rationale: str


def check(
    focus: Span, candidates: dict[str, Span], links: Iterable[ProposedLink]
) -> tuple[list[CheckedLink], int]:
    """Keep the links whose two quotes are each found exactly once in their own provision.

    Returns the kept links (one per candidate and type) and how many proposals were dropped.
    """
    kept: dict[tuple[str, str], CheckedLink] = {}
    dropped = 0
    for link in links:
        to = candidates.get(link.candidate.strip())
        rationale = link.rationale.strip()[:MAX_RATIONALE]
        found_from = _locate(focus, link.focus_quote)
        found_to = _locate(to, link.candidate_quote) if to else None
        if to is None or not rationale or found_from is None or found_to is None:
            dropped += 1
            continue
        key = (link.type, to.provision_id)
        if key in kept:
            dropped += 1
            continue
        kept[key] = CheckedLink(
            type=link.type,
            to=to,
            from_span=found_from,
            to_span=found_to,
            from_quote=link.focus_quote.strip(),
            to_quote=link.candidate_quote.strip(),
            rationale=rationale,
        )
    return list(kept.values()), dropped


def _locate(span: Span, quote: str) -> tuple[int, int] | None:
    try:
        return locate_quote(span.canonical_text, quote, span.char_start, span.char_end)
    except (QuoteNotFoundError, AmbiguousQuoteError):
        return None
