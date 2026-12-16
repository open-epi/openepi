# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
import zipfile

import pytest

from openepi.infra import upload_safety as us
from tests.fixtures.samples import docx_bytes, pdf_bytes, zip_bytes

MB = 1024 * 1024


@pytest.mark.parametrize(
    ("data", "filename", "media"),
    [
        (b"%PDF-1.7 rest", "x.txt", us.PDF),  # content decides, not the name
        (b"<!doctype html><p>x</p>", "page.md", us.HTML),
        (b"<!-- c --><html><body>x</body></html>", None, us.HTML),
        (b"# Title\n", "policy.md", us.MARKDOWN),
        (b"\xef\xbb\xbfplain words", "notes.txt", us.TEXT),
        (b"plain words", "noext", us.TEXT),
    ],
)
def test_media_type_from_content(data: bytes, filename: str | None, media: str) -> None:
    assert us.check_upload(data, filename, MB).media_type == media


def test_real_docx_and_pdf_are_accepted() -> None:
    assert us.check_upload(docx_bytes(), "a.docx", MB).media_type == us.DOCX
    assert us.check_upload(pdf_bytes(), "a.pdf", MB).media_type == us.PDF


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"", "empty"),
        (b"\x89PNG\r\n\x1a\n\x00\x00", "unsupported"),
        (b"text with \x00 nul", "unsupported"),
        (b"\xff\xfe\xfa invalid utf-8", "unsupported"),
        (b"PK\x03\x04 not really a zip", "not a valid Word"),
    ],
)
def test_refused(data: bytes, message: str) -> None:
    with pytest.raises(us.UnsafeUploadError, match=message):
        us.check_upload(data, "f", MB)


def test_size_limit() -> None:
    with pytest.raises(us.UnsafeUploadError, match="larger"):
        us.check_upload(b"a" * (MB + 1), "f.txt", MB)


def test_zip_that_is_not_docx() -> None:
    with pytest.raises(us.UnsafeUploadError, match="not a Word"):
        us.check_upload(zip_bytes({"hello.txt": b"hi"}), "f.docx", MB)


def test_zip_path_traversal() -> None:
    data = zip_bytes({"[Content_Types].xml": b"x", "word/document.xml": b"x", "../evil": b"x"})
    with pytest.raises(us.UnsafeUploadError, match="unsafe path"):
        us.check_upload(data, "f.docx", MB)


def test_zip_bomb_ratio() -> None:
    data = zip_bytes({"[Content_Types].xml": b"x", "word/document.xml": b"\0" * (5 * MB)})
    with pytest.raises(us.UnsafeUploadError, match="compressed suspiciously"):
        us.check_upload(data, "f.docx", MB)


def test_zip_too_many_entries(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(us, "MAX_ZIP_ENTRIES", 3)
    entries = {"[Content_Types].xml": b"x", "word/document.xml": b"x", "a": b"x", "b": b"x"}
    with pytest.raises(us.UnsafeUploadError, match="too many"):
        us.check_upload(zip_bytes(entries, zipfile.ZIP_STORED), "f.docx", MB)


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("../../etc/passwd", "passwd"),
        ("C:\\Users\\x\\Policy v2.pdf", "Policy v2.pdf"),
        (".hidden", "hidden"),
        ("a<b>|c.pdf", "a_b__c.pdf"),
        (None, "upload"),
        ("", "upload"),
    ],
)
def test_clean_filename(raw: str | None, clean: str) -> None:
    assert us.clean_filename(raw) == clean
