# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Small documents generated in memory for tests. None of them are real policies."""

from __future__ import annotations

import io
import zipfile

MARKDOWN = b"""Intro line before any heading.

# Records Policy

## 1. Purpose

This policy sets rules for keeping records.

## 2. Retention

### 2.1 Schedules

Records must be kept for seven years.

```
# not a heading inside a code fence
```

## 3. Review

Reviewed every year.
"""


def docx_bytes() -> bytes:
    import docx

    document = docx.Document()
    document.core_properties.title = "Travel Policy"
    document.add_heading("Travel Policy", level=1)
    document.add_paragraph("Applies to all staff.")
    document.add_heading("1. Approval", level=2)
    document.add_paragraph("Managers approve travel in advance.")
    document.add_paragraph("Book economy class", style="List Bullet")
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Distance"
    table.cell(0, 1).text = "Mode"
    table.cell(1, 0).text = "Under 500 km"
    table.cell(1, 1).text = "Rail"
    document.add_heading("2. Expenses", level=2)
    document.add_paragraph("Claims are filed within 30 days.")
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


def pdf_bytes(pages: int = 2) -> bytes:
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    out = io.BytesIO()
    c = canvas.Canvas(out, pagesize=letter)
    for page in range(1, pages + 1):
        y = 720
        c.setFont("Helvetica-Bold", 18)
        c.drawString(72, y, f"{page}. Section {page}")
        y -= 40
        c.setFont("Helvetica", 11)
        for line in (f"Body text for section {page}, first line.", "A second line of body text."):
            c.drawString(72, y, line)
            y -= 16
        c.showPage()
    c.save()
    return out.getvalue()


def zip_bytes(entries: dict[str, bytes], compression: int = zipfile.ZIP_DEFLATED) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression) as z:
        for name, data in entries.items():
            z.writestr(name, data)
    return out.getvalue()


def pdf_without_text() -> bytes:
    """A PDF with only a drawing, like a scan with no text layer."""
    from reportlab.pdfgen import canvas

    out = io.BytesIO()
    c = canvas.Canvas(out)
    c.rect(10, 10, 100, 100)
    c.showPage()
    c.save()
    return out.getvalue()
