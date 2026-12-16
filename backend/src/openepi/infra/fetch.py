# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Fetch a public document over HTTP(S) without letting a URL reach internal systems.

A URL supplied by a user is untrusted. Before every request, including each redirect, the
host is resolved and every address it resolves to must be a public (globally routable)
address, unless the operator allowed that network explicitly. The connection is then made
to the checked address, so a second DNS answer cannot redirect it (DNS rebinding). Only
ports 80 and 443 are allowed by default; credentials in URLs, HTTPS-to-HTTP downgrades,
compressed transfer encodings and oversized or slow responses are refused.

Uses only the standard library. Environment proxy variables are deliberately ignored: a
proxy would make the address checks meaningless.
"""

from __future__ import annotations

import http.client
import ipaddress
import socket
import ssl
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import unquote, urljoin, urlsplit

from openepi import __version__

USER_AGENT = f"OpenEPI/{__version__} (+https://github.com/open-epi/openepi)"
_REDIRECTS = {301, 302, 303, 307, 308}

type Address = ipaddress.IPv4Address | ipaddress.IPv6Address
type Network = ipaddress.IPv4Network | ipaddress.IPv6Network
type Resolver = Callable[[str, int], list[Address]]


class FetchError(Exception):
    """The document could not be fetched. The message is safe to show to users."""

    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


class BlockedURLError(FetchError):
    """The URL, or a redirect, points somewhere the fetcher must not go."""


@dataclass(frozen=True)
class FetchPolicy:
    max_bytes: int = 25 * 1024 * 1024
    timeout_seconds: float = 30.0  # for the whole fetch, redirects included
    max_redirects: int = 5
    allowed_ports: frozenset[int] = frozenset({80, 443})
    allow_http: bool = True
    allowed_networks: tuple[Network, ...] = field(default_factory=tuple)  # e.g. an intranet


@dataclass(frozen=True)
class FetchResult:
    url: str  # the URL asked for
    final_url: str  # after redirects
    data: bytes
    content_type: str | None
    retrieved_at: datetime
    filename: str


def system_resolver(host: str, port: int) -> list[Address]:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise FetchError(f"the host {host!r} could not be resolved", retryable=True) from exc
    return [ipaddress.ip_address(str(info[4][0]).split("%")[0]) for info in infos]


def address_allowed(address: Address, allowed: Sequence[Network] = ()) -> bool:
    """Public addresses only, unless the operator allowed the network."""
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    if any(address in net for net in allowed):
        return True
    return address.is_global and not address.is_multicast


@dataclass(frozen=True)
class _Target:
    scheme: str
    host: str
    port: int
    path: str  # path and query, as sent


def check_url(url: str, policy: FetchPolicy) -> _Target:
    if len(url) > 2048:
        raise BlockedURLError("the URL is too long")
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError as exc:
        raise BlockedURLError("the URL is not valid") from exc
    scheme = parts.scheme.lower()
    if scheme not in ("https", "http") or (scheme == "http" and not policy.allow_http):
        raise BlockedURLError("only http and https URLs can be fetched")
    if parts.username is not None or parts.password is not None:
        raise BlockedURLError("URLs with credentials are not allowed")
    host = (parts.hostname or "").rstrip(".")
    if not host:
        raise BlockedURLError("the URL has no host")
    port = port or (443 if scheme == "https" else 80)
    if port not in policy.allowed_ports:
        raise BlockedURLError(f"port {port} is not allowed")
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    if any(c in path for c in "\r\n ") or any(c in host for c in "\r\n /\\@"):
        raise BlockedURLError("the URL contains characters that are not allowed")
    return _Target(scheme, host, port, path)


def _resolve(target: _Target, policy: FetchPolicy, resolver: Resolver) -> Address:
    try:
        literal: Address | None = ipaddress.ip_address(target.host.strip("[]"))
    except ValueError:
        literal = None
    addresses = [literal] if literal is not None else resolver(target.host, target.port)
    if not addresses:
        raise FetchError(f"the host {target.host!r} has no addresses", retryable=True)
    blocked = [a for a in addresses if not address_allowed(a, policy.allowed_networks)]
    if blocked:  # refuse if any answer is internal, so a mixed answer cannot be raced
        raise BlockedURLError(f"the host {target.host!r} resolves to a non-public address")
    return addresses[0]


class _PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, host: str, port: int, address: Address, timeout: float) -> None:
        super().__init__(host, port, timeout=timeout)
        self._address = address

    def connect(self) -> None:
        self.sock = socket.create_connection((str(self._address), self.port), self.timeout)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(
        self, host: str, port: int, address: Address, timeout: float, context: ssl.SSLContext
    ) -> None:
        super().__init__(host, port, timeout=timeout, context=context)
        self._address = address
        self._context = context

    def connect(self) -> None:
        raw = socket.create_connection((str(self._address), self.port), self.timeout)
        self.sock = self._context.wrap_socket(raw, server_hostname=self.host)  # verifies the name


def _filename(url: str) -> str:
    last = unquote(urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1])
    return last or urlsplit(url).hostname or "page"


def fetch(
    url: str,
    policy: FetchPolicy | None = None,
    *,
    resolver: Resolver = system_resolver,
    ssl_context: ssl.SSLContext | None = None,
) -> FetchResult:
    policy = policy or FetchPolicy()
    context = ssl_context or ssl.create_default_context()
    deadline = time.monotonic() + policy.timeout_seconds
    current = url
    previous_scheme: str | None = None
    for _ in range(policy.max_redirects + 1):
        target = check_url(current, policy)
        if previous_scheme == "https" and target.scheme == "http":
            raise BlockedURLError("a redirect from https to http was refused")
        address = _resolve(target, policy, resolver)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise FetchError("the server took too long to respond", retryable=True)
        conn: http.client.HTTPConnection = (
            _PinnedHTTPSConnection(target.host, target.port, address, remaining, context)
            if target.scheme == "https"
            else _PinnedHTTPConnection(target.host, target.port, address, remaining)
        )
        try:
            conn.request(
                "GET",
                target.path,
                headers={
                    "User-Agent": USER_AGENT,
                    "Accept": "text/html, application/pdf, application/xhtml+xml, text/*;q=0.8, */*;q=0.5",
                    "Accept-Encoding": "identity",
                    "Connection": "close",
                },
            )
            response = conn.getresponse()
            if response.status in _REDIRECTS:
                location = response.getheader("Location")
                if not location:
                    raise FetchError("a redirect had no location")
                previous_scheme = target.scheme
                current = urljoin(current, location)
                continue
            if response.status != 200:
                raise FetchError(
                    f"the server answered {response.status}",
                    retryable=response.status in (429, 502, 503, 504),
                )
            encoding = (response.getheader("Content-Encoding") or "identity").lower()
            if encoding not in ("identity", ""):
                raise FetchError(f"compressed responses ({encoding}) are not accepted")
            data = _read_limited(response, policy.max_bytes, deadline)
            return FetchResult(
                url=url,
                final_url=current,
                data=data,
                content_type=response.getheader("Content-Type"),
                retrieved_at=datetime.now(UTC),
                filename=_filename(current),
            )
        except TimeoutError as exc:
            raise FetchError("the server took too long to respond", retryable=True) from exc
        except ssl.SSLCertVerificationError as exc:
            raise FetchError("the server's TLS certificate could not be verified") from exc
        except (OSError, http.client.HTTPException) as exc:
            raise FetchError(f"the connection failed ({type(exc).__name__})", retryable=True) from exc
        finally:
            conn.close()
    raise FetchError(f"more than {policy.max_redirects} redirects")


def _read_limited(response: Any, max_bytes: int, deadline: float) -> bytes:
    declared = response.getheader("Content-Length")
    if declared and declared.isdigit() and int(declared) > max_bytes:
        raise FetchError(f"the document is larger than the {max_bytes // (1024 * 1024)} MB limit")
    chunks: list[bytes] = []
    total = 0
    while True:
        if time.monotonic() > deadline:
            raise FetchError("the download took too long", retryable=True)
        chunk = response.read(64 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise FetchError(f"the document is larger than the {max_bytes // (1024 * 1024)} MB limit")
        chunks.append(chunk)
    if total == 0:
        raise FetchError("the server returned an empty document")
    return b"".join(chunks)
