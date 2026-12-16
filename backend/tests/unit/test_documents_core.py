# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
import pytest

from openepi.core.documents import (
    DocumentBuilder,
    Heading,
    ParsedDocument,
    build_provisions,
    heading_label,
    normalize_text,
)


def test_normalize_text_is_stable_and_canonical() -> None:
    raw = "Cafe\u0301 \r\nline two  \r\n\r\n\r\n\x00end"
    once = normalize_text(raw)
    assert once == "Caf\u00e9\nline two\n\nend\n"
    assert normalize_text(once) == once


@pytest.mark.parametrize(
    ("heading", "label"),
    [
        ("6.1.1 Access control", "6.1.1"),
        ("2. Retention", "2"),
        ("Appendix A Definitions", "Appendix A"),
        ("Section 4 Scope", "Section 4"),
        ("Purpose", None),
        ("A Guide to Records", None),
        ("A.2 Forms", "A.2"),
        ("Article 12: Duties", "Article 12"),
    ],
)
def test_heading_label(heading: str, label: str | None) -> None:
    assert heading_label(heading) == label


def test_builder_offsets_point_at_headings() -> None:
    b = DocumentBuilder()
    b.paragraph("Preamble text.")
    b.heading(1, "  Policy   title ")
    b.paragraph("Body.")
    b.heading(2, "1. Scope", page=2)
    b.paragraph("Scope body.")
    doc = b.build("test")
    assert [h.text for h in doc.headings] == ["Policy title", "1. Scope"]
    for h in doc.headings:
        assert doc.text[h.start :].startswith("#" * h.level + " " + h.text)
    assert doc.text.endswith("\n")


def test_provision_tree_paths_spans_and_preamble() -> None:
    b = DocumentBuilder()
    b.paragraph("Intro.")
    b.heading(1, "Policy")
    b.heading(2, "1. Purpose")
    b.paragraph("Purpose body.")
    b.heading(2, "2. Retention")
    b.heading(3, "2.1 Schedules")
    b.paragraph("Seven years.")
    b.heading(2, "3. Review")
    doc = b.build("test")
    specs = build_provisions(doc)
    assert [(s.path, s.level, s.label) for s in specs] == [
        ("0", 0, None),
        ("1", 1, None),
        ("1.1", 2, "1"),
        ("1.2", 2, "2"),
        ("1.2.1", 3, "2.1"),
        ("1.3", 2, "3"),
    ]
    by_path = {s.path: s for s in specs}
    assert doc.text[by_path["0"].char_start : by_path["0"].char_end].strip() == "Intro."
    retention = doc.text[by_path["1.2"].char_start : by_path["1.2"].char_end]
    assert "Seven years." in retention and "3. Review" not in retention
    assert by_path["1"].char_end == len(doc.text)  # the top heading spans the whole document
    assert by_path["1.2.1"].parent == by_path["1.2"].ordinal
    assert by_path["1.2"].children == [by_path["1.2.1"].ordinal]


def test_no_headings_means_one_preamble() -> None:
    specs = build_provisions(ParsedDocument("Just text.\n", [], "text"))
    assert len(specs) == 1 and specs[0].path == "0" and specs[0].char_end == len("Just text.\n")


def test_heading_offset_outside_text_is_refused() -> None:
    with pytest.raises(ValueError, match="outside"):
        build_provisions(ParsedDocument("abc\n", [Heading(1, "x", 10)], "test"))
