# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
from datetime import date

import pytest

from openepi.core.evidence import (
    AmbiguousQuoteError,
    QuoteNotFoundError,
    VersionDates,
    in_effect,
    locate_quote,
    normalize_quote,
    quote_sha256,
)


@pytest.mark.parametrize(
    ("raw", "normal"),
    [
        ("  the  \n\t manager\u00a0must ", "the manager must"),
        ("\u201cshall\u201d and \u2018may\u2019", "\"shall\" and 'may'"),
        ("2019\u20132023 \u2014 note", "2019-2023 - note"),
        ("\ufb01nancial", "financial"),  # ligature
        ("re\u00adcords", "records"),  # soft hyphen
        ("Cafe\u0301", "Caf\u00e9"),  # NFC
        ("wait\u2026", "wait..."),
    ],
)
def test_normalize_quote(raw: str, normal: str) -> None:
    assert normalize_quote(raw) == normal


def test_normalization_never_changes_words() -> None:
    assert normalize_quote("must not") != normalize_quote("must")
    assert normalize_quote("Shall") != normalize_quote("shall")  # case is kept
    assert normalize_quote("30 days") != normalize_quote("3 0days")


def test_quote_hash_ignores_typography_only() -> None:
    assert quote_sha256("\u201cA\u201d \u2013 b") == quote_sha256('"A"  - b')
    assert quote_sha256("A b") != quote_sha256("A c")


TEXT = (
    "# 1. Scope\n\nThe \u201cmanager\u201d must approve\ntravel in advance.\n\n"
    "# 2. Claims\n\nThe manager must approve claims.\n"
)


def test_locate_returns_exact_original_span() -> None:
    start, end = locate_quote(TEXT, '"manager" must approve travel')
    assert TEXT[start:end] == "\u201cmanager\u201d must approve\ntravel"


def test_locate_requires_a_unique_occurrence() -> None:
    with pytest.raises(AmbiguousQuoteError) as info:
        locate_quote(TEXT, "must approve")
    assert info.value.count == 2
    claims = TEXT.index("# 2.")
    start, end = locate_quote(TEXT, "must approve", claims)
    assert start > claims and TEXT[start:end] == "must approve"


@pytest.mark.parametrize("quote", ["must authorize", "x", "  "])
def test_locate_refuses_missing_or_tiny_quotes(quote: str) -> None:
    with pytest.raises(QuoteNotFoundError):
        locate_quote(TEXT, quote)


def test_locate_within_a_range_does_not_see_outside_it() -> None:
    with pytest.raises(QuoteNotFoundError):
        locate_quote(TEXT, "claims", 0, TEXT.index("# 2."))


D = date(2024, 6, 1)


@pytest.mark.parametrize(
    ("dates", "as_of", "expected"),
    [
        (VersionDates("current", None, None), None, True),
        (VersionDates("superseded", None, None), None, False),
        (VersionDates("withdrawn", None, None), D, False),
        (VersionDates("draft", date(2020, 1, 1), None), D, False),
        (VersionDates("current", date(2024, 1, 1), None), D, True),
        (VersionDates("current", date(2025, 1, 1), None), D, False),
        (VersionDates("superseded", date(2020, 1, 1), date(2024, 5, 31)), D, False),
        (VersionDates("superseded", date(2020, 1, 1), date(2024, 6, 1)), D, True),
        (VersionDates("superseded", None, None), D, None),
        (VersionDates("current", None, None), D, True),
    ],
)
def test_in_effect(dates: VersionDates, as_of: date | None, expected: bool | None) -> None:
    assert in_effect(dates, as_of) is expected
