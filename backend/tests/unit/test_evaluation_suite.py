# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Benchmark suite files are validated before anything runs."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from pydantic import ValidationError

from openepi.evaluation.__main__ import DEFAULT_SUITE
from openepi.evaluation.suite import load


def _copy(tmp_path: Path) -> Path:
    target = tmp_path / "suite"
    shutil.copytree(DEFAULT_SUITE, target)
    return target


def test_the_bundled_suite_is_valid() -> None:
    suite = load(DEFAULT_SUITE)
    assert len(suite.cases.cases) >= 30
    tags = {t for c in suite.cases.cases for t in c.tags}
    assert {"retrieval", "superseded", "unauthorized", "cross_reference", "no_answer", "quote"} <= tags
    assert len(suite.hashes()) == sum(len(d.versions) for d in suite.corpus.documents)


def test_unknown_document_keys_are_refused(tmp_path: Path) -> None:
    suite = _copy(tmp_path)
    cases = suite / "cases.yaml"
    cases.write_text(cases.read_text().replace('{doc: conduct, label: "2.2"}', "{doc: nope}", 1))
    with pytest.raises(ValueError, match="unknown documents"):
        load(suite)


def test_unknown_fields_are_refused(tmp_path: Path) -> None:
    suite = _copy(tmp_path)
    cases = suite / "cases.yaml"
    cases.write_text(
        cases.read_text().replace("q: gifts from suppliers", "q: gifts from suppliers, typo: 1", 1)
    )
    with pytest.raises(ValidationError):
        load(suite)


def test_document_paths_cannot_escape_the_suite(tmp_path: Path) -> None:
    suite = load(_copy(tmp_path))
    with pytest.raises(ValueError, match="escapes"):
        suite.document_bytes("../corpus.yaml")
