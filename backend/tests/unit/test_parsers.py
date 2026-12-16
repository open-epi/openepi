# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
import pytest

from openepi.core.documents import build_provisions
from openepi.infra import upload_safety as types
from openepi.infra.parsers import ParseError, parse
from tests.fixtures.samples import MARKDOWN, docx_bytes, pdf_bytes, pdf_without_text


def test_markdown() -> None:
    doc = parse(MARKDOWN, types.MARKDOWN)
    assert doc.title == "Records Policy"
    assert [(h.level, h.text) for h in doc.headings] == [
        (1, "Records Policy"),
        (2, "1. Purpose"),
        (2, "2. Retention"),
        (3, "2.1 Schedules"),
        (2, "3. Review"),
    ]
    assert "# not a heading inside a code fence" in doc.text
    paths = [s.path for s in build_provisions(doc)]
    assert paths == ["0", "1", "1.1", "1.2", "1.2.1", "1.3"]


def test_plain_text_has_no_headings() -> None:
    doc = parse(b"line one\r\nline two", types.TEXT)
    assert doc.text == "line one\nline two\n" and doc.headings == []


def test_html_keeps_main_content_and_drops_chrome() -> None:
    html = b"""<!doctype html><html><head><title>Leave Policy</title><script>alert(1)</script></head>
    <body><nav>Menu Home About</nav><header>Site header</header>
    <main>
      <h1>Leave Policy</h1>
      Loose intro text <a href="#">with a link</a>.
      <div>Text directly in a div.</div>
      <h2>1. Annual leave</h2><p>Staff get <strong>20 days</strong>.</p>
      <ul><li>Carry over 5 days<ul><li>Nested item</li></ul></li></ul>
      <table><tr><th>Years</th><th>Days</th></tr><tr><td>5+</td><td>25</td></tr></table>
      <p hidden>secret hidden text</p>
    </main><footer>Footer</footer></body></html>"""
    doc = parse(html, types.HTML)
    assert doc.title == "Leave Policy"
    assert [(h.level, h.text) for h in doc.headings] == [(1, "Leave Policy"), (2, "1. Annual leave")]
    for kept in (
        "Loose intro text with a link .",
        "Text directly in a div.",
        "Staff get 20 days .",
        "Nested item",
        "Years | Days",
        "5+ | 25",
    ):
        assert kept in doc.text, kept
    for dropped in ("alert", "Menu Home", "Site header", "Footer", "secret hidden"):
        assert dropped not in doc.text, dropped


def test_docx() -> None:
    doc = parse(docx_bytes(), types.DOCX)
    assert doc.title == "Travel Policy"
    assert [(h.level, h.text) for h in doc.headings] == [
        (1, "Travel Policy"),
        (2, "1. Approval"),
        (2, "2. Expenses"),
    ]
    assert "- Book economy class" in doc.text
    assert "Under 500 km | Rail" in doc.text
    assert (
        doc.text.index("Managers approve") < doc.text.index("Distance | Mode") < doc.text.index("2. Expenses")
    )


def test_pdf_headings_by_font_size_with_pages() -> None:
    doc = parse(pdf_bytes(pages=3), types.PDF)
    assert doc.pages == 3
    assert [(h.level, h.text, h.page) for h in doc.headings] == [
        (1, "1. Section 1", 1),
        (1, "2. Section 2", 2),
        (1, "3. Section 3", 3),
    ]
    assert "Body text for section 2, first line." in doc.text
    specs = build_provisions(doc)
    assert [s.label for s in specs] == ["1", "2", "3"]


def test_pdf_without_text_layer_is_refused() -> None:
    with pytest.raises(ParseError, match="no text layer"):
        parse(pdf_without_text(), types.PDF)


@pytest.mark.parametrize("media", [types.PDF, types.DOCX])
def test_malformed_binary_is_a_parse_error(media: str) -> None:
    with pytest.raises(ParseError):
        parse(b"%PDF-1.4 garbage" if media == types.PDF else b"PK\x03\x04garbage", media)


def test_unknown_media_type() -> None:
    with pytest.raises(ParseError, match="no parser"):
        parse(b"x", "image/png")
