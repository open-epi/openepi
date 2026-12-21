# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Defined terms and dated statements found in canonical text by documented rules. Pure.

Defined terms (extractor `terms-1`):

1. `quoted_means`: a quoted or bold term directly followed by "means", "includes",
   "refers to" or "has the meaning": `"Record" means ...`, `**Employee** means ...`.
2. `definitions_list`: inside a provision whose heading contains "Definitions",
   "Interpretation" or "Glossary", a line (optionally a list item) that starts with a term of
   one to six words followed by "means", ":" or a dash.
3. `alias`: a quoted term in parentheses, optionally after "the" or "hereinafter":
   `the Town of Fernhollow (the "Town")`. The definition is the words before the parentheses.

Dates (extractor `dates-1`): a date in ISO form (2024-04-01), "April 1, 2024" or
"1 April 2024", within the same sentence as, and after, a cue that gives it a role:
`effective` (takes effect, comes into force, effective date, in force), `approved`
(approved, adopted), `review` (review by, next review, to be reviewed). Dates without a cue
are not recorded.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from typing import Literal

TERMS_EXTRACTOR = "terms-1"
DATES_EXTRACTOR = "dates-1"

_Q_OPEN = "\"“'‘"
_Q_CLOSE = "\"”'’"
_QUOTED = rf"(?:[{_Q_OPEN}](?P<q>[^{_Q_OPEN}{_Q_CLOSE}\n]{{1,80}})[{_Q_CLOSE}]|\*\*(?P<b>[^*\n]{{1,80}})\*\*)"
_MEANS = r"(?:means|includes|refers to|has the meaning)\b"
QUOTED_MEANS = re.compile(rf"{_QUOTED}[ \t]+{_MEANS}")
ALIAS = re.compile(rf"\((?:the[ \t]+|hereinafter[ \t]+(?:the[ \t]+)?)?{_QUOTED}\)")
DEFINITIONS_HEADING = re.compile(r"\b(?:definitions?|interpretation|glossary)\b", re.IGNORECASE)
LIST_ENTRY = re.compile(
    r"^[ \t]*(?:[-*•][ \t]+|\([a-z0-9]{1,3}\)[ \t]+|\d+\.[ \t]+)?"
    r"(?P<term>[A-Za-zÀ-ÿ][\w'’\-]*(?:[ \t]+[\w'’\-]+){0,5}?)"
    r"(?:[ \t]+(?:means|includes)\b|[ \t]*:[ \t]|[ \t]+[–—-][ \t]+)",
    re.MULTILINE,
)
_SENTENCE_END = re.compile(r"(?<=[.;!?])\s|\n")


@dataclass(frozen=True)
class DefinedTerm:
    term: str
    start: int  # span of the term itself in the canonical text
    end: int
    definition: str  # the defining sentence (or, for an alias, the phrase it names)
    rule: Literal["quoted_means", "definitions_list", "alias"]


@dataclass(frozen=True)
class DatedStatement:
    role: Literal["effective", "approved", "review"]
    value: date
    start: int  # span of the date in the canonical text
    end: int
    sentence: str


def _sentence(text: str, start: int, end: int) -> str:
    """The sentence (or line) around text[start:end], with Markdown emphasis removed."""
    left = text.rfind("\n", 0, start) + 1
    for m in _SENTENCE_END.finditer(text, left, start):
        left = m.end()
    right_match = _SENTENCE_END.search(text, end)
    right = right_match.start() if right_match else len(text)
    sentence = re.sub(r"\s+", " ", text[left:right].replace("**", "")).strip()
    return re.sub(r"^(?:[-*•]|\([a-z0-9]{1,3}\)|\d+\.)\s+", "", sentence)


def defined_terms(text: str, definition_spans: list[tuple[int, int]] | None = None) -> list[DefinedTerm]:
    """Every defined term. `definition_spans` are the spans of definitions provisions."""
    found: dict[tuple[str, int], DefinedTerm] = {}

    def add(
        term: str, start: int, rule: Literal["quoted_means", "definitions_list", "alias"], definition: str
    ) -> None:
        term = term.strip()
        if not term or len(term) > 80:
            return
        key = (term.lower(), start)
        if key not in found:
            found[key] = DefinedTerm(term, start, start + len(term), definition, rule)

    for m in QUOTED_MEANS.finditer(text):
        group = "q" if m.group("q") is not None else "b"
        add(m.group(group), m.start(group), "quoted_means", _sentence(text, m.start(), m.end()))
    for m in ALIAS.finditer(text):
        group = "q" if m.group("q") is not None else "b"
        before = text[max(0, text.rfind("\n", 0, m.start()) + 1) : m.start()].rstrip()
        phrase = " ".join(before.split()[-8:])
        add(m.group(group), m.start(group), "alias", phrase)
    for start, end in definition_spans or []:
        for m in LIST_ENTRY.finditer(text, start, end):
            line_start = text.rfind("\n", 0, m.start("term")) + 1
            if text[line_start : m.start("term")].lstrip().startswith("#"):
                continue  # a heading, not an entry
            term = m.group("term").strip("*_ ")
            if any(t.start <= m.start("term") < t.end + 4 for t in found.values()):
                continue  # already found as a quoted or bold term
            add(
                term,
                m.start("term") + m.group("term").index(term),
                "definitions_list",
                _sentence(text, m.start(), m.end()),
            )
    return sorted(found.values(), key=lambda t: t.start)


_MONTHS = {
    m: i + 1
    for i, m in enumerate(
        [
            "january",
            "february",
            "march",
            "april",
            "may",
            "june",
            "july",
            "august",
            "september",
            "october",
            "november",
            "december",
        ]
    )
}
_MONTH = r"(?:January|February|March|April|May|June|July|August|September|October|November|December)"
DATE = re.compile(
    rf"\b(?:(?P<iso>\d{{4}}-\d{{2}}-\d{{2}})|(?P<m1>{_MONTH})[ \t]+(?P<d1>\d{{1,2}}),[ \t]*(?P<y1>\d{{4}})"
    rf"|(?P<d2>\d{{1,2}})[ \t]+(?P<m2>{_MONTH})[ \t]+(?P<y2>\d{{4}}))\b"
)
_CUES: list[tuple[Literal["effective", "approved", "review"], re.Pattern[str]]] = [
    (
        "review",
        re.compile(r"\b(?:next review|review(?:ed)? (?:by|before|no later than)|to be reviewed)\b", re.I),
    ),
    (
        "effective",
        re.compile(
            r"\b(?:takes? effect|comes? into (?:force|effect)|effective(?: date| as of| on|:)"
            r"|in force (?:from|as of|on))\b",
            re.I,
        ),
    ),
    ("approved", re.compile(r"\b(?:approved|adopted)\b", re.I)),
]


def _to_date(m: re.Match[str]) -> date | None:
    try:
        if m.group("iso"):
            return date.fromisoformat(m.group("iso"))
        if m.group("m1"):
            return date(int(m.group("y1")), _MONTHS[m.group("m1").lower()], int(m.group("d1")))
        return date(int(m.group("y2")), _MONTHS[m.group("m2").lower()], int(m.group("d2")))
    except ValueError:
        return None  # e.g. February 30


def dated_statements(text: str) -> list[DatedStatement]:
    """Dates that a cue earlier in the same sentence marks as effective, approved or review."""
    out: list[DatedStatement] = []
    for m in DATE.finditer(text):
        value = _to_date(m)
        if value is None:
            continue
        line_start = text.rfind("\n", 0, m.start()) + 1
        sentence_start = max(
            [line_start] + [s.end() for s in _SENTENCE_END.finditer(text, line_start, m.start())]
        )
        before = text[sentence_start : m.start()]
        for role, cue in _CUES:
            if cue.search(before):
                out.append(
                    DatedStatement(role, value, m.start(), m.end(), _sentence(text, m.start(), m.end()))
                )
                break
    return out


# --- Terms used as defined terms without a definition (rule "the-term-1") ---------------------

TERM_USE_RULE = "the-term-1"


@dataclass(frozen=True)
class TermUse:
    term: str
    start: int  # first use
    end: int
    uses: int


def defined_term_uses(text: str, terms: Iterable[str]) -> list[TermUse]:
    """Uses of capitalised defined terms written the way defined terms are: "the Supplier".

    Only terms that start with a capital letter are looked for, since a lower-case term is an
    ordinary phrase. A use followed by another capitalised word or by "of" and a capitalised
    word ("the Town Clerk", "the Town of Fernhollow") is part of a name and is not counted.
    """
    wanted = sorted({t for t in terms if t[:1].isupper()}, key=len, reverse=True)
    if not wanted:
        return []
    pattern = re.compile(
        r"(?<![\w-])[Tt]he\s+(" + "|".join(re.escape(t) for t in wanted) + r")(?![\w-])"
        r"(?!\s+(?:of\s+)?[A-Z])"
    )
    first: dict[str, TermUse] = {}
    for m in pattern.finditer(text):
        term = m.group(1)
        seen = first.get(term)
        if seen is None:
            first[term] = TermUse(term, m.start(1), m.end(1), 1)
        else:
            first[term] = TermUse(term, seen.start, seen.end, seen.uses + 1)
    return sorted(first.values(), key=lambda u: u.start)
