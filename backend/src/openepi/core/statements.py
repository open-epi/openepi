# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Statements: what a provision requires, forbids, permits or assigns (05 §4).

A model reads a batch of provisions and restates each normative or descriptive assertion as a
typed statement with the exact words it rests on. Code then checks every quote against the
provision's own text (E4.4). A statement whose quote cannot be found exactly once in its
provision is kept, marked unverified, and left out of answers by default.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict

from openepi.core.evidence import AmbiguousQuoteError, QuoteNotFoundError, locate_quote
from openepi.core.prompts import Prompt, register

StatementKind = Literal[
    "obligation",
    "prohibition",
    "permission",
    "exception",
    "responsibility",
    "approval_requirement",
    "definition",
    "procedure_step",
    "condition",
    "other",
]
KINDS: tuple[str, ...] = StatementKind.__args__  # type: ignore[attr-defined]

# Limits enforced in code: provider schema dialects differ on length constraints.
MAX_TEXT = 1_000
MAX_FIELD = 300
MAX_LIST = 20
BATCH_CHARS = 8_000  # provision text per model call
MIN_PROVISION_CHARS = 20  # shorter own text is only a heading


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Condition(_Strict):
    text: str
    quote: str


class Threshold(_Strict):
    measure: str
    op: Literal["<", "<=", ">", ">=", "="]
    value: float
    unit: str | None


class Facets(_Strict):
    data_categories: list[str]
    thresholds: list[Threshold]
    domains: list[str]


class ExtractedStatement(_Strict):
    provision: str
    kind: StatementKind
    quote: str
    text: str
    modality_cue: str | None
    subject: str | None
    action: str | None
    object: str | None
    conditions: list[Condition]
    facets: Facets


class Extraction(_Strict):
    statements: list[ExtractedStatement]


INSTRUCTIONS = """\
You extract statements from an organization's policy documents. Each data block holds the own
text of one provision (a section without its subsections); its ref identifies it.

For every assertion a provision makes about what someone must, must not, may or is responsible
for doing, and for every definition, approval requirement, exception, procedure step or
applicability condition, return one statement:

- provision: the ref of the block the statement comes from.
- kind: obligation (must/shall/is required to), prohibition (must not/may not/is not permitted),
  permission (may/is allowed to), exception (an explicit carve-out from another rule),
  responsibility (someone is responsible or accountable for something), approval_requirement
  (something needs someone's approval or authorization), definition (a term is defined),
  procedure_step (a step in a described process), condition (a rule about when something
  applies), or other (a normative assertion that fits none of these).
- quote: the shortest exact, contiguous passage from that block that states it, copied
  character for character. Never paraphrase, join separate passages or add ellipses.
- text: a short restatement in plain language, in the document's language.
- modality_cue: the words that carry the force (for example "must", "shall not", "may", "is
  responsible for"), copied from the text, or null.
- subject: who it binds or empowers, as the text names them, or null.
- action: what is to be done, not done or allowed, or null.
- object: what it concerns, or null.
- conditions: when it applies, each with its own exact quote; empty when unconditional.
- facets: data_categories (kinds of information it concerns, for example "personal
  information"), thresholds (amounts, durations or counts the text states, with measure,
  operator, number and unit) and domains (the policy areas it belongs to, for example
  "procurement" or "records"); empty lists when none apply.

Rules: extract only what the text says; do not infer requirements it does not state. Headings,
purpose statements and background with no normative force produce no statement. One sentence
with two separate requirements produces two statements. Answer with a JSON object of the form
{"statements": [...]}; an empty list is a valid answer."""

PROMPT = register(
    Prompt(
        id="statements.extract",
        version=1,
        instructions=INSTRUCTIONS,
        output=Extraction,
        description="Typed statements from a batch of provisions (E4.3)",
    )
)

TASK = "Extract the statements from these provisions."


@dataclass(frozen=True)
class ProvisionText:
    id: str
    ref: str  # short label the model cites, e.g. "p12"
    char_start: int
    char_end: int  # end of the provision's own text (before its first subsection)
    text: str


def batches(provisions: Sequence[ProvisionText], limit: int = BATCH_CHARS) -> list[list[ProvisionText]]:
    """Provisions in document order, grouped so each group stays within `limit` characters.

    Provisions whose own text is too short to hold a statement are left out. A provision longer
    than the limit gets a group of its own.
    """
    out: list[list[ProvisionText]] = []
    size = 0
    for p in provisions:
        if len(p.text.strip()) < MIN_PROVISION_CHARS:
            continue
        if out and size + len(p.text) <= limit:
            out[-1].append(p)
            size += len(p.text)
        else:
            out.append([p])
            size = len(p.text)
    return out


@dataclass(frozen=True)
class CheckedStatement:
    provision_id: str
    statement: ExtractedStatement
    verified: bool
    char_start: int | None
    char_end: int | None
    problem: str | None
    conditions: list[dict[str, object]]


def _clip(value: str | None, limit: int) -> str | None:
    if value is None:
        return None
    value = value.strip()
    return value[:limit] if value else None


def tidy(s: ExtractedStatement) -> ExtractedStatement:
    """Trim fields to their limits and drop empty list entries."""
    return s.model_copy(
        update={
            "text": (_clip(s.text, MAX_TEXT) or ""),
            "quote": s.quote.strip(),
            "modality_cue": _clip(s.modality_cue, MAX_FIELD),
            "subject": _clip(s.subject, MAX_FIELD),
            "action": _clip(s.action, MAX_FIELD),
            "object": _clip(s.object, MAX_FIELD),
            "conditions": [c for c in s.conditions if c.text.strip()][:MAX_LIST],
            "facets": Facets(
                data_categories=[d.strip()[:MAX_FIELD] for d in s.facets.data_categories if d.strip()][
                    :MAX_LIST
                ],
                thresholds=s.facets.thresholds[:MAX_LIST],
                domains=[d.strip()[:MAX_FIELD] for d in s.facets.domains if d.strip()][:MAX_LIST],
            ),
        }
    )


def check(
    canonical_text: str, by_ref: dict[str, ProvisionText], statements: Iterable[ExtractedStatement]
) -> tuple[list[CheckedStatement], int]:
    """Verify each statement's quote inside its own provision.

    Returns the checked statements and the number dropped because they cite a provision that
    was not in the batch, or have no restatement.
    """
    out: list[CheckedStatement] = []
    dropped = 0
    for raw in statements:
        s = tidy(raw)
        p = by_ref.get(s.provision.strip())
        if p is None or not s.text:
            dropped += 1
            continue
        conditions = [
            {
                "text": c.text.strip()[:MAX_TEXT],
                "quote": c.quote.strip(),
                "verified": _locate(canonical_text, c.quote, p) is not None,
            }
            for c in s.conditions
        ]
        try:
            start, end = locate_quote(canonical_text, s.quote, p.char_start, p.char_end)
        except (QuoteNotFoundError, AmbiguousQuoteError) as exc:
            out.append(CheckedStatement(p.id, s, False, None, None, str(exc), conditions))
        else:
            out.append(CheckedStatement(p.id, s, True, start, end, None, conditions))
    return out, dropped


def _locate(canonical_text: str, quote: str, p: ProvisionText) -> tuple[int, int] | None:
    try:
        return locate_quote(canonical_text, quote, p.char_start, p.char_end)
    except (QuoteNotFoundError, AmbiguousQuoteError):
        return None
