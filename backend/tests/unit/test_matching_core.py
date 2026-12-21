# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

from openepi.core.matching import Item, match, place_of_heading


def test_place_ignores_section_numbers() -> None:
    assert place_of_heading("3.1 Meals") == place_of_heading("4.2 Meals") == "meals"
    assert place_of_heading("Appendix B: Retention of files") == "retention of files"
    assert place_of_heading("Section 7 Exceptions") == "exceptions"
    assert place_of_heading("B. Scope") == "scope"
    assert place_of_heading("Meals Policy") == "meals policy"  # a word is not a number


def test_same_text_changed_text_added_and_removed() -> None:
    old = [
        Item("o1", "Travel must be approved in advance.", "approval"),
        Item("o2", "The daily meal allowance is 45 dollars.", "meals"),
        Item("o3", "Taxis are not reimbursed.", "taxis"),
    ]
    new = [
        Item("n1", "Travel must be approved  in advance.", "approval"),  # typography only
        Item("n2", "The daily meal allowance is 60 dollars.", "meals"),
        Item("n3", "Hotel stays are reimbursed up to 180 dollars per night.", "accommodation"),
    ]
    matches, removed = match(new, old)
    got = {m.id: (m.status, m.previous_id) for m in matches}
    assert got == {
        "n1": ("same_as_previous", "o1"),
        "n2": ("changed_from", "o2"),
        "n3": ("added", None),
    }
    assert removed == ["o3"]
    assert 0.5 < next(m.similarity for m in matches if m.id == "n2") < 1  # type: ignore[operator]


def test_each_previous_item_is_used_once_and_the_same_place_wins() -> None:
    old = [Item("o1", "Records are kept for seven years.", "financial"),
           Item("o2", "Records are kept for seven years.", "personnel")]  # fmt: skip
    new = [Item("n1", "Records are kept for seven years.", "personnel"),
           Item("n2", "Records are kept for seven years.", "financial")]  # fmt: skip
    matches, removed = match(new, old)
    assert [(m.id, m.previous_id) for m in matches] == [("n1", "o2"), ("n2", "o1")] and removed == []


def test_moved_text_needs_near_identity() -> None:
    old = [Item("o1", "Claims must be submitted within 30 days of return.", "claims")]
    near = [Item("n1", "Claims must be submitted within 30 days after return.", "expenses")]
    far = [Item("n1", "Expense reports go to finance each month.", "expenses")]
    assert match(near, old)[0][0].status == "changed_from"
    assert match(far, old)[0][0].status == "added"
