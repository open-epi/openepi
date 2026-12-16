# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Parsers: untrusted bytes -> canonical text + headings (openepi.core.documents).

Each parser is deliberately simple and deterministic. They run only in the worker.
Supported: Markdown, plain text, HTML (main content only), Word .docx, born-digital PDF.
Scanned PDFs without a text layer are refused with a clear error rather than guessed at.
"""

from __future__ import annotations

import io
import re
from collections import Counter
from collections.abc import Iterator

from openepi.core.documents import DocumentBuilder, Heading, ParsedDocument, normalize_text
from openepi.infra import upload_safety as types

MAX_PAGES = 2_000
MAX_CHARS = 5_000_000


class ParseError(ValueError):
    """The document could not be parsed. The message is safe to show to users."""


def parse(data: bytes, media_type: str) -> ParsedDocument:
    parser = _PARSERS.get(media_type)
    if parser is None:
        raise ParseError(f"no parser for {media_type}")
    try:
        doc = parser(data)
    except ParseError:
        raise
    except Exception as exc:  # malformed input; the bytes never change, so retrying cannot help
        raise ParseError(f"the document could not be read ({type(exc).__name__})") from exc
    if len(doc.text) > MAX_CHARS:
        raise ParseError("the document's text is longer than the supported maximum")
    if not doc.text.strip():
        raise ParseError("no text could be extracted from the document")
    return doc


# ------------------------------------------------------------------ Markdown and text

_ATX = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
_FENCE = re.compile(r"^(```|~~~)")


def parse_markdown(data: bytes) -> ParsedDocument:
    text = normalize_text(data.decode("utf-8-sig"))
    headings: list[Heading] = []
    offset = 0
    in_fence = False
    title = None
    for line in text.split("\n"):
        if _FENCE.match(line):
            in_fence = not in_fence
        elif not in_fence and (m := _ATX.match(line)):
            heading_text = m.group(2).strip()
            if heading_text:
                headings.append(Heading(len(m.group(1)), heading_text, offset))
                title = title or (heading_text if len(m.group(1)) == 1 else None)
        offset += len(line) + 1
    return ParsedDocument(text, headings, "markdown", None, title)


def parse_text(data: bytes) -> ParsedDocument:
    return ParsedDocument(normalize_text(data.decode("utf-8-sig")), [], "text")


# ------------------------------------------------------------------ HTML

_DROP_TAGS = (
    "script",
    "style",
    "noscript",
    "template",
    "nav",
    "header",
    "footer",
    "aside",
    "form",
    "button",
    "iframe",
    "svg",
    "object",
    "embed",
)
_BLOCKS = {"p", "li", "dt", "dd", "pre", "blockquote", "figcaption", "caption", "address"}
# Elements that start a new block of text.
_STRUCTURE = _BLOCKS | {
    "div",
    "section",
    "article",
    "main",
    "body",
    "ul",
    "ol",
    "dl",
    "figure",
    "details",
    "summary",
    "table",
    "tr",
    "td",
    "th",
    "hr",
    "br",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
}


_HEADING_TAG = re.compile(r"h[1-6]")


def parse_html(data: bytes) -> ParsedDocument:
    from bs4 import BeautifulSoup, Tag
    from bs4.element import Comment, NavigableString

    soup = BeautifulSoup(data, "html.parser")  # stdlib parser: no network, no entity expansion
    title_tag = soup.find("title")
    title = title_tag.get_text(" ", strip=True) if isinstance(title_tag, Tag) else None
    for tag in soup.find_all(_DROP_TAGS):
        tag.decompose()
    for tag in soup.find_all(True, attrs={"hidden": True}):
        tag.decompose()
    root = soup.find("main") or soup.find(True, attrs={"role": "main"}) or soup.body or soup
    builder = DocumentBuilder()
    inline: list[str] = []  # running text not yet inside a block

    def flush() -> None:
        if inline:
            builder.paragraph(" ".join(inline))
            inline.clear()

    def has_block(node: Tag) -> bool:
        return node.find(_STRUCTURE) is not None

    def walk(node: Tag) -> None:
        for child in node.children:
            if isinstance(child, Comment):
                continue
            if isinstance(child, NavigableString):
                if child.strip():
                    inline.append(child.strip())
                continue
            if not isinstance(child, Tag):
                continue
            name = child.name.lower()
            if name == "br":
                flush()
            elif _HEADING_TAG.fullmatch(name):
                flush()
                builder.heading(int(name[1]), child.get_text(" ", strip=True))
            elif name == "table":
                flush()
                for row in child.find_all("tr"):
                    cells = [c.get_text(" ", strip=True) for c in row.find_all(["th", "td"])]
                    builder.paragraph(" | ".join(c for c in cells if c))
            elif name in _BLOCKS and not has_block(child):
                flush()
                text = child.get_text(" ", strip=True)
                builder.paragraph(f"- {text}" if name == "li" else text)
            elif name in _STRUCTURE or has_block(child):
                flush()
                walk(child)  # a container, or a block holding further blocks: descend
                flush()
            else:  # inline element such as <a>, <span>, <strong>
                text = child.get_text(" ", strip=True)
                if text:
                    inline.append(text)

    if isinstance(root, Tag):
        walk(root)
    flush()
    return builder.build("html", title=title)


# ------------------------------------------------------------------ Word .docx


def parse_docx(data: bytes) -> ParsedDocument:
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    document = docx.Document(io.BytesIO(data))
    builder = DocumentBuilder()
    title = (document.core_properties.title or "").strip() or None

    def blocks() -> Iterator[Paragraph | Table]:
        body = document.element.body
        for child in body.iterchildren():
            if child.tag.endswith("}p"):
                yield Paragraph(child, document)
            elif child.tag.endswith("}tbl"):
                yield Table(child, document)

    for block in blocks():
        if isinstance(block, Table):
            for row in block.rows:
                cells: list[str] = []
                for cell in row.cells:
                    text = cell.text.strip()
                    if text and (not cells or cells[-1] != text):  # merged cells repeat
                        cells.append(text)
                builder.paragraph(" | ".join(cells))
            continue
        text = block.text.strip()
        if not text:
            continue
        style = (block.style.name if block.style is not None else "") or ""
        level = _docx_heading_level(style)
        if level:
            builder.heading(level, text)
            if level == 1 and title is None:
                title = text
        elif style.lower().startswith("list"):
            builder.paragraph(f"- {text}")
        else:
            builder.paragraph(text)
    return builder.build("docx", title=title)


def _docx_heading_level(style: str) -> int | None:
    s = style.strip().lower()
    if s == "title":
        return 1
    m = re.fullmatch(r"heading\s*([1-9])", s)
    return min(int(m.group(1)), 6) if m else None


# ------------------------------------------------------------------ PDF (born-digital)

_HEADING_MAX_CHARS = 150


def parse_pdf(data: bytes) -> ParsedDocument:
    from pdfminer.high_level import extract_pages
    from pdfminer.layout import LAParams, LTChar, LTTextContainer, LTTextLine
    from pdfminer.pdfparser import PDFSyntaxError

    lines: list[tuple[int, int, float, str]] = []  # (page, text box, font size, text)
    pages = 0
    try:
        for page_number, page in enumerate(extract_pages(io.BytesIO(data), laparams=LAParams()), start=1):
            pages = page_number
            if page_number > MAX_PAGES:
                raise ParseError(f"PDFs longer than {MAX_PAGES} pages are not supported")
            containers = sorted(
                (el for el in page if isinstance(el, LTTextContainer)), key=lambda el: (-el.y1, el.x0)
            )
            for box, container in enumerate(containers):
                for line in container:
                    if not isinstance(line, LTTextLine):
                        continue
                    text = line.get_text().strip()
                    sizes = [
                        round(ch.size, 1) for ch in line if isinstance(ch, LTChar) and ch.get_text().strip()
                    ]
                    if text and sizes:
                        lines.append((page_number, box, Counter(sizes).most_common(1)[0][0], text))
    except PDFSyntaxError as exc:
        raise ParseError("the PDF is damaged or not a PDF") from exc
    if not lines:
        raise ParseError("the PDF has no text layer (scanned PDFs are not supported yet)")

    body_size = Counter(size for _, _, size, _ in lines).most_common(1)[0][0]
    heading_sizes = sorted(
        {s for _, _, s, t in lines if s >= body_size * 1.15 and len(t) <= _HEADING_MAX_CHARS}, reverse=True
    )[:6]
    level_of = {size: i + 1 for i, size in enumerate(heading_sizes)}

    builder = DocumentBuilder()
    paragraph: list[str] = []
    last_box: tuple[int, int] = (0, -1)

    def flush() -> None:
        if paragraph:
            builder.paragraph(" ".join(paragraph))
            paragraph.clear()

    for page_number, box, size, text in lines:
        if (page_number, box) != last_box:  # each pdfminer text box is one paragraph
            flush()
            last_box = (page_number, box)
        level = level_of.get(size)
        if level is not None and len(text) <= _HEADING_MAX_CHARS:
            flush()
            builder.heading(level, text, page=page_number)
        else:
            paragraph.append(text)
    flush()
    return builder.build("pdf", pages=pages)


_PARSERS = {
    types.MARKDOWN: parse_markdown,
    types.TEXT: parse_text,
    types.HTML: parse_html,
    types.DOCX: parse_docx,
    types.PDF: parse_pdf,
}
