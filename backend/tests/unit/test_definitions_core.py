# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Deterministic rules for defined terms (terms-1) and dated statements (dates-1)."""

from datetime import date

import pytest

from openepi.core.definitions import dated_statements, defined_terms


def _terms(text: str, spans: list[tuple[int, int]] | None = None) -> list[tuple[str, str]]:
    return [(t.term, t.rule) for t in defined_terms(text, spans)]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('"Record" means any information.', [("Record", "quoted_means")]),
        ("“Supplier” includes a contractor.", [("Supplier", "quoted_means")]),
        ("**Employee** means a person employed.", [("Employee", "quoted_means")]),
        ('"Council" refers to the elected council.', [("Council", "quoted_means")]),
        ('the Town of Fernhollow (the "Town") and', [("Town", "alias")]),
        ('the Act (hereinafter "the Statute")', [("the Statute", "alias")]),
        ('Bids marked "confidential" are not shared.', []),
        ("The word means nothing here.", []),
    ],
)
def test_quoted_terms_and_aliases(text: str, expected: list[tuple[str, str]]) -> None:
    assert _terms(text) == expected


def test_definitions_list_only_inside_a_definitions_provision() -> None:
    text = (
        "## 2. Definitions\n\n- Supplier: a business that sells goods.\n- Personal Device – a phone.\n"
        "(a) Manager means the person in charge.\n\n## 3. Rules\n\nNote: this is not a definition.\n"
    )
    span = (0, text.index("## 3."))
    assert _terms(text, [span]) == [
        ("Supplier", "definitions_list"),
        ("Personal Device", "definitions_list"),
        ("Manager", "definitions_list"),
    ]
    assert _terms(text) == []  # without the definitions span, list lines are not definitions


def test_term_offsets_and_definition_sentence() -> None:
    text = 'Intro. In this Policy, "personal information" means information about a person. Next.'
    (term,) = defined_terms(text)
    assert text[term.start : term.end] == "personal information"
    assert term.definition == 'In this Policy, "personal information" means information about a person.'


def test_dates_need_a_cue_before_them_in_the_sentence() -> None:
    text = (
        "This Policy takes effect on April 1, 2024. Approved by council on 15 March 2023.\n"
        "Next review: 2026-06-30. Set in the budget of 2022-01-15. On 2024-01-01 it was approved.\n"
        "It comes into force on 2024-02-30."
    )
    assert [(d.role, d.value) for d in dated_statements(text)] == [
        ("effective", date(2024, 4, 1)),
        ("approved", date(2023, 3, 15)),
        ("review", date(2026, 6, 30)),
    ]  # no cue, cue after the date, and an impossible date are all skipped
    first = dated_statements(text)[0]
    assert text[first.start : first.end] == "April 1, 2024"


def test_defined_term_uses_count_the_term_written_as_a_defined_term() -> None:
    from openepi.core.definitions import defined_term_uses

    text = (
        "The Supplier signs. Later the Supplier pays the Town Clerk, as the Town of Fernhollow asks. "
        "A supplier is any vendor. The Employee-led team and the Employees meet the Town."
    )
    uses = {
        u.term: u for u in defined_term_uses(text, ["Supplier", "Town", "Employee", "personal information"])
    }
    assert set(uses) == {"Supplier", "Town"}  # names, plurals, compounds and lower-case terms are skipped
    assert uses["Supplier"].uses == 2 and text[uses["Supplier"].start : uses["Supplier"].end] == "Supplier"
    assert uses["Town"].uses == 1 and text[uses["Town"].start - 4 : uses["Town"].end] == "the Town"
    assert defined_term_uses(text, []) == []
