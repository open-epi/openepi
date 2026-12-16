# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Canonical text and the provision tree. Pure functions, no I/O.

Every parser produces the same shape: one canonical text (Markdown-like, with headings on
their own lines as "#"-prefixed lines) plus the headings found in it with their character
offsets. build_provisions() turns that into a provision tree whose spans tile the text, so
any character offset belongs to exactly one innermost provision.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field

PREAMBLE_HEADING = "(preamble)"
_LABEL = re.compile(
    r"^\s*("
    r"\d+(?:\.\d+)*\.?"  # 6, 6.1, 6.1.1, 2.
    r"|[A-Z](?:\.\d+)+\.?|[A-Z]\."  # A.1, A.
    r"|[IVXLC]+\."  # IV.
    r"|(?:Appendix|Annex|Schedule|Section|Article|Part|Clause)\s+[A-Z0-9]+(?:\.\d+)*"
    r")[\s:.-]+",
)


@dataclass(frozen=True)
class Heading:
    level: int  # 1..6
    text: str
    start: int  # offset of the heading line in the canonical text
    page: int | None = None

    def __post_init__(self) -> None:
        if not 1 <= self.level <= 6:
            raise ValueError("heading level must be between 1 and 6")


@dataclass(frozen=True)
class ParsedDocument:
    text: str
    headings: list[Heading]
    parser: str
    pages: int | None = None
    title: str | None = None


@dataclass
class ProvisionSpec:
    ordinal: int
    path: str
    heading: str
    label: str | None
    level: int
    char_start: int
    char_end: int
    page: int | None
    parent: int | None  # ordinal of the parent provision
    children: list[int] = field(default_factory=list)


def normalize_text(text: str) -> str:
    """Canonical form used for stored text: NFC, \n line endings, no NUL, no trailing spaces."""
    text = unicodedata.normalize("NFC", text).replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    lines = [line.rstrip() for line in text.split("\n")]
    collapsed: list[str] = []
    for line in lines:
        if line == "" and collapsed and collapsed[-1] == "":
            continue
        collapsed.append(line)
    return "\n".join(collapsed).strip("\n") + "\n"


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def heading_label(heading: str) -> str | None:
    """The document's own numbering at the start of a heading, e.g. '6.1.1' or 'Appendix A'."""
    match = _LABEL.match(heading)
    return match.group(1).rstrip(".") if match else None


def build_provisions(doc: ParsedDocument) -> list[ProvisionSpec]:
    """Build the provision tree. Text before the first heading becomes a level-0 preamble."""
    text_len = len(doc.text)
    if text_len == 0:
        return []
    headings = sorted(doc.headings, key=lambda h: h.start)
    for h in headings:
        if not 0 <= h.start < text_len:
            raise ValueError(f"heading offset {h.start} outside the text")
    specs: list[ProvisionSpec] = []
    first_start = headings[0].start if headings else text_len
    if first_start > 0 and doc.text[:first_start].strip():
        specs.append(
            ProvisionSpec(0, "0", PREAMBLE_HEADING, None, 0, 0, first_start, 1 if doc.pages else None, None)
        )

    stack: list[ProvisionSpec] = []  # open ancestors
    counters: dict[int | None, int] = {}
    for i, h in enumerate(headings):
        end = text_len
        for later in headings[i + 1 :]:
            if later.level <= h.level:
                end = later.start
                break
        while stack and stack[-1].level >= h.level:
            stack.pop()
        parent = stack[-1] if stack else None
        key = parent.ordinal if parent else None
        counters[key] = counters.get(key, 0) + 1
        path = f"{parent.path}.{counters[key]}" if parent else str(counters[key])
        spec = ProvisionSpec(
            ordinal=len(specs),
            path=path,
            heading=h.text,
            label=heading_label(h.text),
            level=h.level,
            char_start=h.start,
            char_end=end,
            page=h.page,
            parent=parent.ordinal if parent else None,
        )
        if end <= h.start:
            raise ValueError("empty provision span")
        if parent:
            parent.children.append(spec.ordinal)
        specs.append(spec)
        stack.append(spec)
    return specs


class DocumentBuilder:
    """Accumulates blocks into canonical text while recording heading offsets."""

    def __init__(self) -> None:
        self._parts: list[str] = []
        self._len = 0
        self.headings: list[Heading] = []

    def _append(self, block: str) -> int:
        if self._parts:
            self._parts.append("\n\n")
            self._len += 2
        start = self._len
        self._parts.append(block)
        self._len += len(block)
        return start

    def heading(self, level: int, text: str, page: int | None = None) -> None:
        text = " ".join(unicodedata.normalize("NFC", text).replace("\x00", "").split())
        if not text:
            return
        level = min(max(level, 1), 6)
        start = self._append(f"{'#' * level} {text}")
        self.headings.append(Heading(level, text, start, page))

    def paragraph(self, text: str) -> None:
        text = unicodedata.normalize("NFC", text).replace("\x00", "")
        text = "\n".join(" ".join(line.split()) for line in text.strip().split("\n") if line.strip())
        if text:
            self._append(text)

    def build(self, parser: str, pages: int | None = None, title: str | None = None) -> ParsedDocument:
        text = "".join(self._parts) + "\n"
        return ParsedDocument(text, list(self.headings), parser, pages, title)
