# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
import ipaddress

import pytest

from openepi.infra.fetch import (
    Address,
    BlockedURLError,
    FetchError,
    FetchPolicy,
    address_allowed,
    check_url,
    fetch,
)
from tests.support.http_server import Route, serve

LOCAL = (ipaddress.ip_network("127.0.0.0/8"),)


def _local_policy(port: int, **kw: object) -> FetchPolicy:
    return FetchPolicy(allowed_networks=LOCAL, allowed_ports=frozenset({port}), **kw)  # type: ignore[arg-type]


def _resolves_to(*ips: str):  # type: ignore[no-untyped-def]
    def resolver(host: str, port: int) -> list[Address]:
        return [ipaddress.ip_address(ip) for ip in ips]

    return resolver


# ------------------------------------------------------------------ address and URL checks


@pytest.mark.parametrize(
    "ip",
    [
        "127.0.0.1",
        "10.1.2.3",
        "172.16.0.1",
        "192.168.1.1",
        "169.254.169.254",
        "100.64.0.1",
        "0.0.0.0",  # noqa: S104 - an address under test, not a binding
        "224.0.0.1",
        "::1",
        "fe80::1",
        "fc00::1",
        "::ffff:127.0.0.1",
        "::ffff:10.0.0.1",
    ],
)
def test_non_public_addresses_are_blocked(ip: str) -> None:
    assert not address_allowed(ipaddress.ip_address(ip))


@pytest.mark.parametrize("ip", ["8.8.8.8", "2606:4700:4700::1111", "::ffff:8.8.8.8"])
def test_public_addresses_are_allowed(ip: str) -> None:
    assert address_allowed(ipaddress.ip_address(ip))


def test_operator_can_allow_a_network() -> None:
    assert address_allowed(ipaddress.ip_address("10.1.2.3"), (ipaddress.ip_network("10.0.0.0/8"),))


@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("file:///etc/passwd", "only http"),
        ("gopher://example.org/", "only http"),
        ("ftp://example.org/x.pdf", "only http"),
        ("https://user:pw@example.org/", "credentials"),
        ("https://example.org:8443/", "port 8443"),
        ("http://example.org:22/", "port 22"),
        ("https:///nohost", "no host"),
        ("https://example.org:99999/", "not valid"),
        ("https://exa mple.org/", "not allowed"),
        ("https://example.org/" + "a" * 2100, "too long"),
    ],
)
def test_bad_urls_are_refused(url: str, message: str) -> None:
    with pytest.raises(BlockedURLError, match=message):
        check_url(url, FetchPolicy())


def test_http_can_be_disabled() -> None:
    with pytest.raises(BlockedURLError, match="only http"):
        check_url("http://example.org/", FetchPolicy(allow_http=False))


@pytest.mark.parametrize(
    "answers",
    [("127.0.0.1",), ("169.254.169.254",), ("93.184.216.34", "10.0.0.5"), ("::1",)],
)
def test_hostnames_resolving_to_internal_addresses_are_blocked(answers: tuple[str, ...]) -> None:
    with pytest.raises(BlockedURLError, match="non-public"):
        fetch("https://internal.example/", resolver=_resolves_to(*answers))


@pytest.mark.parametrize(
    "url", ["http://127.0.0.1/", "http://[::1]/", "http://169.254.169.254/latest/meta-data/"]
)
def test_ip_literals_are_checked(url: str) -> None:
    with pytest.raises(BlockedURLError, match="non-public"):
        fetch(url)


# ------------------------------------------------------------------ against a local server


def test_fetch_follows_redirects_and_returns_bytes() -> None:
    routes = {
        "/old": Route(301, headers={"Location": "/policies/records.html"}),
        "/policies/records.html": Route(
            200, b"<html><body>Records</body></html>", {"Content-Type": "text/html"}
        ),
    }
    with serve(routes) as srv:
        result = fetch(srv.url("/old"), _local_policy(srv.port))
    assert result.data.startswith(b"<html>")
    assert result.final_url.endswith("/policies/records.html") and result.url.endswith("/old")
    assert result.filename == "records.html" and result.content_type == "text/html"


def test_redirect_to_an_internal_address_is_blocked() -> None:
    routes = {"/r": Route(302, headers={"Location": "http://169.254.169.254/latest/meta-data/"})}
    with serve(routes) as srv, pytest.raises(BlockedURLError, match="non-public"):
        policy = FetchPolicy(allowed_networks=LOCAL, allowed_ports=frozenset({srv.port, 80}))
        fetch(srv.url("/r"), policy)


def test_redirect_loops_stop() -> None:
    with serve({"/a": Route(302, headers={"Location": "/a"})}) as srv:
        with pytest.raises(FetchError, match="redirects"):
            fetch(srv.url("/a"), _local_policy(srv.port, max_redirects=3))
        assert len(srv.hits) == 4


def test_without_allowed_network_the_local_server_is_unreachable() -> None:
    with serve({"/x": Route(200, b"x")}) as srv:
        with pytest.raises(BlockedURLError):
            fetch(srv.url("/x"), FetchPolicy(allowed_ports=frozenset({srv.port})))
        assert srv.hits == []  # refused before any connection


def test_size_limit_declared_and_streamed() -> None:
    big = b"a" * 2048
    routes = {
        "/declared": Route(200, big),
        "/streamed": Route(200, big, {"Content-Length": "10"}),  # lies about its length
    }
    with serve(routes) as srv:
        with pytest.raises(FetchError, match="larger"):
            fetch(srv.url("/declared"), _local_policy(srv.port, max_bytes=1024))
        with pytest.raises(FetchError):
            fetch(srv.url("/streamed"), _local_policy(srv.port, max_bytes=5))


def test_compressed_responses_are_refused() -> None:
    gz = Route(200, b"\x1f\x8b...", {"Content-Encoding": "gzip"})
    with serve({"/gz": gz}) as srv, pytest.raises(FetchError, match="compressed"):
        fetch(srv.url("/gz"), _local_policy(srv.port))


@pytest.mark.parametrize(("status", "retryable"), [(404, False), (403, False), (503, True), (429, True)])
def test_error_statuses(status: int, retryable: bool) -> None:
    with serve({"/e": Route(status, b"no")}) as srv, pytest.raises(FetchError, match=str(status)) as info:
        fetch(srv.url("/e"), _local_policy(srv.port))
    assert info.value.retryable is retryable


def test_slow_server_times_out() -> None:
    slow = Route(200, b"x", delay=2.0)
    with serve({"/slow": slow}) as srv, pytest.raises(FetchError, match="too long") as info:
        fetch(srv.url("/slow"), _local_policy(srv.port, timeout_seconds=0.5))
    assert info.value.retryable


def test_empty_document_is_refused() -> None:
    with serve({"/empty": Route(200, b"")}) as srv, pytest.raises(FetchError, match="empty"):
        fetch(srv.url("/empty"), _local_policy(srv.port))
