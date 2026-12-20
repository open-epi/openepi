# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Quote normalization and location, and the verification verdict for evidence.

Evidence stores the exact characters at a span of a version's canonical text. Comparisons
that must tolerate typography (a model or a person retyping a quote with straight quotes,
different dashes or line breaks) use the normalized form defined here. Normalization never
changes letters, digits or their order, so it cannot make different wording match.
"""

from __future__ import annotations

import hashlib
import unicodedata
from dataclasses import dataclass
from datetime import date
from enum import StrEnum

# Characters folded to one representative. Only punctuation and spacing are folded.
_FOLD = {
    "\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201b": "'", "\u2032": "'",
    "\u201c": '"', "\u201d": '"', "\u201e": '"', "\u201f": '"', "\u2033": '"',
    "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-", "\u2015": "-", "\u2212": "-",
    "\u2026": "...",
}  # fmt: skip
_DROP = {"\u00ad", "\u200b", "\u200c", "\u200d", "\u2060", "\ufeff"}  # soft hyphen, zero-width characters


def _fold_char(ch: str) -> str:
    if ch in _DROP:
        return ""
    if ch in _FOLD:
        return _FOLD[ch]
    if ch.isspace():
        return " "
    # NFKC folds ligatures (ﬁ → fi) and full-width forms; it never reorders or drops letters.
    return unicodedata.normalize("NFKC", ch)


def normalize_quote(text: str) -> str:
    """Typography-insensitive form: NFC, folded quotes and dashes, single spaces, trimmed."""
    return _normalize_with_map(unicodedata.normalize("NFC", text))[0]


def quote_sha256(text: str) -> str:
    return hashlib.sha256(normalize_quote(text).encode("utf-8")).hexdigest()


def _normalize_with_map(text: str) -> tuple[str, list[int]]:
    """Normalized text, and for each of its characters the offset in `text` it came from."""
    out: list[str] = []
    origin: list[int] = []
    for i, ch in enumerate(text):
        folded = _fold_char(ch)
        for piece in folded:
            if piece == " " and (not out or out[-1] == " "):
                continue  # collapse runs of whitespace; no leading space
            out.append(piece)
            origin.append(i)
    while out and out[-1] == " ":
        out.pop()
        origin.pop()
    return "".join(out), origin


class QuoteNotFoundError(LookupError):
    pass


class AmbiguousQuoteError(LookupError):
    def __init__(self, count: int) -> None:
        super().__init__(f"the quote occurs {count} times; give a narrower range or a longer quote")
        self.count = count


def locate_quote(text: str, quote: str, start: int = 0, end: int | None = None) -> tuple[int, int]:
    """Find a quote in text[start:end] by normalized comparison.

    Returns the exact span (char_start, char_end) in `text`. The quote must occur exactly once
    in the range, so a citation can never silently attach to the wrong occurrence.
    """
    end = len(text) if end is None else end
    needle = normalize_quote(quote)
    if len(needle) < 3:
        raise QuoteNotFoundError("the quote is too short")
    hay, origin = _normalize_with_map(text[start:end])
    hits: list[int] = []
    at = hay.find(needle)
    while at != -1:
        hits.append(at)
        if len(hits) > 1:
            break
        at = hay.find(needle, at + 1)
    if not hits:
        raise QuoteNotFoundError("the quote does not occur in the text")
    if len(hits) > 1:
        raise AmbiguousQuoteError(hay.count(needle))
    first = hits[0]
    last = first + len(needle) - 1
    return start + origin[first], start + origin[last] + 1


# ------------------------------------------------------------------ verification verdict


class VerificationStatus(StrEnum):
    VERIFIED = "verified"  # levels 1-3 passed; says nothing about whether a claim is correct
    QUOTE_MISMATCH = "quote_mismatch"  # the text at the span is not the recorded quote
    TEXT_ALTERED = "text_altered"  # the canonical text no longer matches its recorded hash
    SOURCE_ALTERED = "source_altered"  # the stored file no longer matches its recorded hash
    SOURCE_MISSING = "source_missing"  # the stored file is gone
    NOT_IN_EFFECT = "not_in_effect"  # quote and source are intact, but the version was not in effect
    EFFECTIVE_UNKNOWN = "effective_unknown"  # intact, but no dates say whether it was in effect then


@dataclass(frozen=True)
class VersionDates:
    status: str  # current | superseded | withdrawn | draft
    effective_from: date | None
    effective_to: date | None


def in_effect(v: VersionDates, as_of: date | None) -> bool | None:
    """Whether the version was in effect on `as_of` (today's state when None).

    With no effective dates recorded, the version's status decides: only `current` counts.
    Returns None when as_of is given but the version has no dates, so it cannot be known.
    """
    if v.status in ("withdrawn", "draft"):
        return False
    if as_of is None:
        return v.status == "current"
    if v.effective_from is None and v.effective_to is None:
        return None if v.status == "superseded" else True
    if v.effective_from is not None and as_of < v.effective_from:
        return False
    return not (v.effective_to is not None and as_of > v.effective_to)
