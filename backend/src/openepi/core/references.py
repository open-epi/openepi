# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Explicit cross-references found in canonical text by documented rules. Pure functions.

Rules (extractor `xref-1`), all case-sensitive where capitals carry meaning:

1. Section references: a keyword (section, subsection, paragraph, clause, article, part,
   appendix, annex, schedule, §) followed by one or more labels ("4.2", "6.1.1(a)",
   "Appendix A", "sections 4.1 and 4.2"). Followed by "of [the] <Title>" they point into that
   instrument; followed by "of this ..." or nothing, into the same document. Followed by
   "of the Act" (a bare instrument word) they are skipped: the target cannot be known.
2. Instrument titles: capitalised words around an instrument word, e.g. "Travel Policy",
   "Policy on Service and Digital", "Directive on the Management of Procurement",
   "Financial Administration Act". A bare instrument word ("the Policy") is not a title.
3. Supersession notices: a title directly after "replaces", "supersedes", "rescinds" or
   "repeals" is recorded as `supersedes` instead of `references`.

Text is matched within a line; a title broken across lines is not found. Precision is
preferred over recall: an uncertain mention is left out rather than guessed.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

EXTRACTOR = "xref-1"

INSTRUMENT_WORDS = (
    "Policy", "Policies", "Directive", "Standard", "Guideline", "Guidelines", "Guide", "Procedure",
    "Procedures", "Framework", "Regulation", "Regulations", "Act", "Code", "By-law", "Bylaw",
    "Plan", "Strategy", "Manual", "Protocol", "Charter",
)  # fmt: skip
_TYPE = r"(?:" + "|".join(re.escape(w) for w in sorted(INSTRUMENT_WORDS, key=len, reverse=True)) + r")\b"
_NOT_TYPE = r"(?!" + _TYPE + r")"
_CAP = _NOT_TYPE + r"[A-ZÀ-ÖØ-Þ][\w'’\-]*"  # a capitalised word that is not an instrument word
_SP = r"[ \t]+"
# Words that may join capitalised words inside a title.
_PREFIX_JOIN = r"(?:and|of|for|to|&)"
_SUFFIX_JOIN = r"(?:and|of|for|the|on|to|in|with|&)"
_PREFIX = rf"{_CAP}(?:{_SP}(?:{_PREFIX_JOIN}{_SP})?{_CAP})*"
_SUFFIX = (
    rf"(?:on|for|of|respecting|concerning){_SP}(?:the{_SP})?{_CAP}(?:{_SP}(?:{_SUFFIX_JOIN}{_SP})*{_CAP})*"
)
TITLE = re.compile(
    rf"(?<![\w'’\-])(?:(?P<prefix>{_PREFIX}){_SP})?(?P<type>{_TYPE})(?:{_SP}(?P<suffix>{_SUFFIX}))?"
)

# Capitalised words that start a sentence or phrase rather than a title.
_LEADING_STOPWORDS = frozenset(
    """a an all also and any applicable as at both by consistent corresponding current each either
    every existing for former from if in its new no of or other our per previous pursuant refer
    relevant same see such that the their these this those to under unless when where with within
    your""".split()  # noqa: SIM905 - a word list reads better as text
)

_KEYWORDS = {
    "section": "section", "sections": "section", "subsection": "section", "subsections": "section",
    "paragraph": "section", "paragraphs": "section", "clause": "section", "clauses": "section",
    "article": "section", "articles": "section", "part": "section", "parts": "section",
    "§": "section", "§§": "section",
    "appendix": "Appendix", "appendices": "Appendix", "annex": "Annex", "annexes": "Annex",
    "schedule": "Schedule", "schedules": "Schedule",
}  # fmt: skip
_NUM_LABEL = r"\d+(?:\.\d+)*(?:\([a-z0-9]{1,4}\))*"
_LETTER_LABEL = r"[A-Z](?:\.\d+)*"
_LABEL = rf"(?:{_NUM_LABEL}|{_LETTER_LABEL})(?!\w|\.\d)"
_LIST_JOIN = r"(?:\s*,\s*(?:and\s+|or\s+)?|\s+(?:and|or|to|through)\s+|\s*[-–]\s*)"
SECTION_REF = re.compile(
    r"(?<![\w§])(?P<kw>[Ss]ections?|[Ss]ubsections?|[Pp]aragraphs?|[Cc]lauses?|[Aa]rticles?|[Pp]arts?"
    r"|[Aa]ppendix|[Aa]ppendices|[Aa]nnex(?:es)?|[Ss]chedules?|§§?)"
    rf"[ \t]*(?P<labels>{_LABEL}(?:{_LIST_JOIN}{_LABEL})*)"
)
_ONE_LABEL = re.compile(_LABEL)
_OF_TARGET = re.compile(rf"{_SP}(?:of|in){_SP}(?:(?P<this>this|that|these){_SP}|(?:the{_SP})?)")
_HEADING_START = re.compile(r"#{1,6}[ \t]*")
_WORD = re.compile(r"[\w\-]*")
_SUPERSEDES_BEFORE = re.compile(
    rf"\b(?:replaces|supersedes|rescinds|repeals){_SP}(?:the{_SP})?(?:(?:former|previous|existing){_SP})?$"
)


@dataclass(frozen=True)
class Mention:
    kind: Literal["references", "supersedes"]
    start: int  # character offsets into the canonical text
    end: int
    mention: str
    target_title: str | None  # as written, without a leading "the"; None for the same document
    target_label: str | None  # e.g. "4.2" or "Appendix A"; None for a whole instrument


@dataclass(frozen=True)
class Title:
    start: int
    end: int
    text: str


def find_title(text: str, pos: int = 0, *, anchored: bool = False) -> Title | None:
    """The first instrument title at or after `pos` (exactly at `pos` when anchored)."""
    for match in TITLE.finditer(text, pos):
        if anchored and match.start() != pos:
            return None
        title = _clean(match)
        if title is not None:
            return title
        if anchored:
            return None
    return None


def _clean(match: re.Match[str]) -> Title | None:
    """Drop leading stop words from a title match; None if only a bare instrument word is left."""
    start = match.start()
    prefix = match.group("prefix")
    if prefix:
        words = re.split(r"([ \t]+)", prefix)  # keeps separators so offsets stay exact
        while words and words[0].lower() in _LEADING_STOPWORDS:
            start += len(words[0]) + (len(words[1]) if len(words) > 1 else 0)
            words = words[2:]
        prefix = "".join(words)
        if not prefix:
            start = match.start("type")
    if not prefix and not match.group("suffix"):
        return None
    return Title(start, match.end(), match.string[start : match.end()])


def _labels(kw: str, labels: str) -> list[str]:
    family = _KEYWORDS[kw.lower()]
    out: list[str] = []
    for raw in _ONE_LABEL.findall(labels):
        base = re.sub(r"\(.*$", "", raw)  # 6.1.1(a) points into 6.1.1
        if family == "section":
            if not base[0].isdigit():
                continue  # "section A" is too unusual to trust
            out.append(base)
        else:
            out.append(f"{family} {base}")
    return out


def extract(text: str) -> list[Mention]:
    """Every explicit cross-reference and supersession notice in `text`, in text order."""
    mentions: list[Mention] = []
    taken: list[tuple[int, int]] = []

    for match in SECTION_REF.finditer(text):
        labels = _labels(match.group("kw"), match.group("labels"))
        line_start = text.rfind("\n", 0, match.start()) + 1
        if not labels or _HEADING_START.fullmatch(text, line_start, match.start()):
            continue  # a heading's own number ("## Appendix A: Forms") is not a reference
        end = match.end()
        target: str | None = None
        of = _OF_TARGET.match(text, end)
        if of and not of.group("this"):
            title = find_title(text, of.end(), anchored=True)
            if title is not None:
                target, end = title.text, title.end
            elif TITLE.match(text, of.end()):
                continue  # "section 4 of the Act": the instrument cannot be known
        elif of:
            end = _WORD.match(text, of.end()).end()  # type: ignore[union-attr]  # "of this policy"
        for label in labels:
            mentions.append(
                Mention("references", match.start(), end, text[match.start() : end], target, label)
            )
        taken.append((match.start(), end))

    pos = 0
    while (title := find_title(text, pos)) is not None:
        pos = title.end
        if any(s <= title.start < e for s, e in taken):
            continue
        before = text[max(0, title.start - 60) : title.start]
        sup = _SUPERSEDES_BEFORE.search(before)
        kind: Literal["references", "supersedes"] = "supersedes" if sup else "references"
        mentions.append(Mention(kind, title.start, title.end, title.text, title.text, None))

    mentions.sort(key=lambda m: (m.start, m.target_label or ""))
    return mentions


def innermost(spans: Sequence[tuple[int, int]], offset: int) -> int | None:
    """Index of the innermost span (latest start) containing `offset`, if any."""
    best: int | None = None
    for i, (start, end) in enumerate(spans):
        if start <= offset < end and (best is None or start >= spans[best][0]):
            best = i
    return best
