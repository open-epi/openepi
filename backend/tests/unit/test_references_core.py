# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Deterministic cross-reference rules (extractor xref-1)."""

import pytest

from openepi.core.references import extract, innermost


def _found(text: str) -> list[tuple[str, str | None, str | None]]:
    return [(m.kind, m.target_title, m.target_label) for m in extract(text)]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Follow the Travel Policy.", [("references", "Travel Policy", None)]),
        ("See the Policy on Service and Digital.", [("references", "Policy on Service and Digital", None)]),
        ("under the Directive on the Management of Procurement and", [
            ("references", "Directive on the Management of Procurement", None)]),
        ("The Financial Administration Act applies.", [("references", "Financial Administration Act", None)]),
        ("The Code of Conduct governs.", [("references", "Code of Conduct", None)]),
        ("and the Access to Information Act.", [("references", "Access to Information Act", None)]),
        ("All Information Technology Acceptable Use Policy rules", [
            ("references", "Information Technology Acceptable Use Policy", None)]),
        # two titles joined by "and the" stay two titles
        ("the Policy on Service and Digital and the Directive on Security Management", [
            ("references", "Policy on Service and Digital", None),
            ("references", "Directive on Security Management", None)]),
    ],
)  # fmt: skip
def test_instrument_titles(text: str, expected: list[tuple[str, str | None, str | None]]) -> None:
    assert _found(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "This Policy applies to all staff.",
        "Each Directive must comply.",
        "the Policy and the Act",
        "policy on travel",
    ],
)
def test_bare_instrument_words_are_not_titles(text: str) -> None:
    assert _found(text) == []


def test_section_references_inside_and_across_documents() -> None:
    text = (
        "See section 4.2. Sections 5.1, 5.2 and 6.1.1(a) of this policy apply. "
        "Refer to Appendix A of the Procurement Policy, "
        "and subsection 4.1.2 of the Policy on Government Security."
    )
    assert _found(text) == [
        ("references", None, "4.2"),
        ("references", None, "5.1"),
        ("references", None, "5.2"),
        ("references", None, "6.1.1"),
        ("references", "Procurement Policy", "Appendix A"),
        ("references", "Policy on Government Security", "4.1.2"),
    ]
    mention = extract(text)[1]
    assert mention.mention == "Sections 5.1, 5.2 and 6.1.1(a) of this policy"
    assert text[mention.start : mention.end] == mention.mention


def test_ranges_schedules_and_section_signs() -> None:
    assert _found("Sections 3 to 5 and Schedule B. See § 7.") == [
        ("references", None, "3"),
        ("references", None, "5"),
        ("references", None, "Schedule B"),
        ("references", None, "7"),
    ]


def test_unknowable_instrument_is_skipped() -> None:
    assert _found("Under section 12 of the Act, nothing else.") == []


def test_supersession_notices() -> None:
    assert _found("This Policy replaces the Travel Policy. It supersedes the former Directive on Automated "
                  "Decision-Making and refers to the Records Policy.") == [
        ("supersedes", "Travel Policy", None),
        ("supersedes", "Directive on Automated Decision-Making", None),
        ("references", "Records Policy", None),
    ]  # fmt: skip


def test_titles_do_not_span_lines() -> None:
    assert _found("the Policy on Service\nand Digital") == [("references", "Policy on Service", None)]


def test_offsets_are_exact() -> None:
    text = "Intro.\nThe Travel Policy, section 2 of the Records Policy.\n"
    for m in extract(text):
        assert text[m.start : m.end] == m.mention


def test_innermost_span() -> None:
    spans = [(0, 100), (10, 50), (20, 30), (50, 100)]
    assert innermost(spans, 25) == 2
    assert innermost(spans, 40) == 1
    assert innermost(spans, 60) == 3
    assert innermost(spans, 100) is None


def test_a_headings_own_number_is_not_a_reference() -> None:
    assert _found("## Appendix A: Forms\n\n# Section 4 Scope\nSee Appendix A.") == [
        ("references", None, "Appendix A")
    ]
