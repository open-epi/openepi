# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""`openepi openapi` prints the schema the web app's types are generated from."""

from __future__ import annotations

import json

import pytest

from openepi import cli


def test_prints_the_schema_without_a_database(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("OPENEPI_DATABASE_URL", "postgresql://nobody@127.0.0.1:1/none")
    cli.main(["openapi"])
    schema = json.loads(capsys.readouterr().out)
    assert schema["openapi"].startswith("3.")
    for path in ("/v1/auth/sign-in", "/v1/assessments", "/v1/assessments/{assessment_id}", "/v1/me"):
        assert path in schema["paths"], path
