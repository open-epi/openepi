# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""The OPA client and how it reads decisions; against a local stand-in, never a real service."""

from typing import Any

import pytest

from openepi.config import Settings
from openepi.infra.opa import Decision, OPAClient, OPAConfig, PolicyUnavailable, parse_decision
from tests.support.fake_opa import fake_opa


def test_without_opa_nothing_is_configured() -> None:
    assert Settings().opa_client() is None


def test_settings_build_a_client_and_hide_the_token() -> None:
    s = Settings(opa_url="http://opa:8181", opa_policy_path="org/openepi", opa_token="t0ken")  # type: ignore[arg-type]
    client = s.opa_client()
    assert client is not None and client.endpoint == "http://opa:8181/v1/data/org/openepi"
    assert "t0ken" not in repr(client.config) and "t0ken" not in repr(s)
    with pytest.raises(ValueError):
        Settings(opa_policy_path="../secrets")
    with pytest.raises(ValueError, match="http"):
        OPAClient(OPAConfig(url="file:///etc/passwd"))


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"result": True}, Decision(allow=True)),
        ({"result": False}, Decision(allow=False)),
        ({"result": {"allow": True, "helper": 1}}, Decision(allow=True)),
        (
            {"result": {"allow": True, "roles": ["reader"], "access_groups": ["hr"]}},
            Decision(allow=True, roles=frozenset({"reader"}), access_groups=frozenset({"hr"})),
        ),
        ({"result": {"allow": False, "reason": "x" * 500}}, Decision(allow=False, reason="x" * 200)),
    ],
)
def test_decisions(payload: dict[str, Any], expected: Decision) -> None:
    assert parse_decision(payload) == expected


@pytest.mark.parametrize(
    "payload",
    [
        {},  # undefined: no policy at that path
        {"result": "yes"},
        {"result": {"allow": "true"}},
        {"result": {"reason": "no allow"}},
        {"result": {"allow": True, "roles": "admin"}},
        {"result": {"allow": True, "access_groups": [1, 2]}},
        [],
    ],
)
def test_unusable_answers_fail_closed(payload: Any) -> None:
    with pytest.raises(PolicyUnavailable):
        parse_decision(payload)


def test_client_sends_input_and_token() -> None:
    with fake_opa() as opa:
        client = OPAClient(OPAConfig(url=opa.url, token="opa-token"))
        assert client.decide({"action": "search"}) == Decision(allow=True)
    req = opa.requests[0]
    assert req["path"] == "/v1/data/openepi/authz"
    assert req["body"] == {"input": {"action": "search"}}
    assert req["headers"]["Authorization"] == "Bearer opa-token"


@pytest.mark.parametrize(("status", "raw"), [(500, b"{}"), (200, b"not json"), (200, b"\xff\xfe")])
def test_client_errors_fail_closed(status: int, raw: bytes) -> None:
    with fake_opa() as opa:
        opa.status, opa.raw = status, raw
        with pytest.raises(PolicyUnavailable):
            OPAClient(OPAConfig(url=opa.url)).decide({})


def test_unreachable_opa_fails_closed() -> None:
    with pytest.raises(PolicyUnavailable, match="could not be reached"):
        OPAClient(OPAConfig(url="http://127.0.0.1:9", timeout_seconds=0.5)).decide({})
