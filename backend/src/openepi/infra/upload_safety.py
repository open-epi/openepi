# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Checks on untrusted uploaded bytes, before anything is stored or parsed.

The media type is decided from the content, not from the filename or the client's claim.
Word files are ZIP archives and are inspected for path tricks, encryption and decompression
bombs before any parser sees them.
"""

from __future__ import annotations

import io
import re
import unicodedata
import zipfile
from dataclasses import dataclass

PDF = "application/pdf"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
HTML = "text/html"
MARKDOWN = "text/markdown"
TEXT = "text/plain"

MAX_ZIP_ENTRIES = 2_000
MAX_ZIP_UNCOMPRESSED = 200 * 1024 * 1024
MAX_ZIP_RATIO = 200

_HTML_START = re.compile(rb"^\s*(<!--.*?-->\s*)*(<!doctype\s+html|<html[\s>])", re.IGNORECASE | re.DOTALL)
_FILENAME_BAD = re.compile(r"[^\w .,()\[\]-]")


class UnsafeUploadError(ValueError):
    """The upload is refused. The message is safe to show to the uploader."""


@dataclass(frozen=True)
class CheckedUpload:
    media_type: str
    filename: str
    size: int


def clean_filename(name: str | None) -> str:
    name = unicodedata.normalize("NFC", (name or "").replace("\\", "/").split("/")[-1]).strip()
    name = _FILENAME_BAD.sub("_", name).lstrip(".")[:200]
    return name or "upload"


def _check_docx(data: bytes) -> None:
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise UnsafeUploadError("the file is not a valid Word (.docx) document") from exc
    with archive:
        infos = archive.infolist()
        if len(infos) > MAX_ZIP_ENTRIES:
            raise UnsafeUploadError("the Word document has too many parts")
        total = 0
        names = set()
        for info in infos:
            if info.flag_bits & 0x1:
                raise UnsafeUploadError("encrypted Word documents are not supported")
            name = info.filename
            if name.startswith("/") or ".." in name.split("/") or "\\" in name:
                raise UnsafeUploadError("the Word document contains an unsafe path")
            total += info.file_size
            if total > MAX_ZIP_UNCOMPRESSED:
                raise UnsafeUploadError("the Word document expands to more than the allowed size")
            if info.compress_size and info.file_size / info.compress_size > MAX_ZIP_RATIO:
                raise UnsafeUploadError("the Word document is compressed suspiciously well")
            names.add(name)
        if "word/document.xml" not in names or "[Content_Types].xml" not in names:
            raise UnsafeUploadError("the ZIP file is not a Word (.docx) document")


def _is_text(data: bytes) -> bool:
    if b"\x00" in data:
        return False
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def check_upload(data: bytes, filename: str | None, max_bytes: int) -> CheckedUpload:
    """Decide the media type from content and refuse anything unsupported or unsafe."""
    size = len(data)
    if size == 0:
        raise UnsafeUploadError("the file is empty")
    if size > max_bytes:
        raise UnsafeUploadError(f"the file is larger than the {max_bytes // (1024 * 1024)} MB limit")
    name = clean_filename(filename)
    lower = name.lower()
    if data.startswith(b"%PDF-"):
        media = PDF
    elif data.startswith(b"PK\x03\x04"):
        _check_docx(data)
        media = DOCX
    elif _is_text(data):
        head = data[:4096].lstrip(b"\xef\xbb\xbf")
        if _HTML_START.match(head):
            media = HTML
        elif lower.endswith((".md", ".markdown")):
            media = MARKDOWN
        else:
            media = TEXT
    else:
        raise UnsafeUploadError(
            "unsupported file type: upload PDF, Word (.docx), HTML, Markdown or plain text"
        )
    return CheckedUpload(media, name, size)
