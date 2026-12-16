# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Dataset manifests: a YAML list of public documents to fetch into a source.

A manifest names where each document lives and, once pinned, the SHA-256 of the exact bytes
expected. The repository ships manifests, never the documents themselves, so documents whose
redistribution is restricted are fetched by each operator from the publisher.

    version: 1
    source:
      name: Example public policies
      access_groups: [everyone]
    documents:
      - ref: records-policy
        url: https://example.org/policies/records.html
        title: Records Policy
        instrument_type: policy
        sha256: 3a7bd3e2...   # optional; pins the exact bytes

Loading uses yaml.safe_load (no arbitrary objects) and the models below (no unknown keys).
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from uuid import UUID

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from openepi.infra import documents
from openepi.infra.auth import Principal
from openepi.infra.blobs import BlobStore
from openepi.infra.db import Conn
from openepi.infra.fetch import FetchError, FetchPolicy, FetchResult
from openepi.infra.upload_safety import UnsafeUploadError

MAX_MANIFEST_BYTES = 1024 * 1024


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ManifestSource(_Strict):
    name: str = Field(min_length=1, max_length=200)
    access_groups: list[str] = Field(default_factory=list)
    owner: str | None = None
    description: str | None = None


class ManifestDocument(_Strict):
    ref: str = Field(min_length=1, max_length=500, description="Stable identifier; becomes external_ref")
    url: str = Field(min_length=8, max_length=2048)
    title: str | None = Field(default=None, max_length=500)
    instrument_type: str | None = Field(default=None, max_length=100)
    sha256: str | None = Field(default=None, pattern=r"^[0-9a-fA-F]{64}$")


class Manifest(_Strict):
    version: Literal[1]
    source: ManifestSource
    documents: list[ManifestDocument] = Field(min_length=1, max_length=10_000)

    @model_validator(mode="after")
    def _unique_refs(self) -> Manifest:
        refs = [d.ref for d in self.documents]
        duplicates = sorted({r for r in refs if refs.count(r) > 1})
        if duplicates:
            raise ValueError(f"duplicate refs: {', '.join(duplicates)}")
        return self


class ManifestError(ValueError):
    pass


def load_manifest(path: Path) -> Manifest:
    data = path.read_bytes()
    if len(data) > MAX_MANIFEST_BYTES:
        raise ManifestError("the manifest is larger than 1 MB")
    try:
        raw = yaml.safe_load(data)
        return Manifest.model_validate(raw)
    except yaml.YAMLError as exc:
        raise ManifestError(f"the manifest is not valid YAML: {exc}") from exc
    except ValidationError as exc:
        raise ManifestError(f"the manifest is not valid:\n{exc}") from exc


type Outcome = Literal["new", "new_version", "unchanged", "changed", "failed"]


@dataclass(frozen=True)
class EntryReport:
    ref: str
    outcome: Outcome
    sha256: str | None = None
    detail: str = ""


def run(
    conn: Conn,
    principal: Principal,
    blobs: BlobStore,
    manifest: Manifest,
    policy: FetchPolicy,
    *,
    accept_changed: bool = False,
    fetcher: Callable[[str, FetchPolicy], FetchResult] | None = None,
) -> list[EntryReport]:
    """Fetch every document in the manifest into its source (created if missing).

    A document whose bytes differ from its pinned sha256 is reported as "changed" and not
    stored, unless accept_changed is set; then it is stored as a new version.
    """
    source = _ensure_source(conn, principal, manifest.source)
    reports: list[EntryReport] = []
    for entry in manifest.documents:
        try:
            with conn.transaction():
                ingested, fetched = documents.ingest_url(
                    conn,
                    principal,
                    blobs,
                    source,
                    entry.url,
                    policy,
                    fetcher=fetcher,
                    expected_sha256=None if accept_changed else entry.sha256,
                    external_ref=entry.ref,
                    title=entry.title,
                    instrument_type=entry.instrument_type,
                )
        except documents.HashMismatchError as exc:
            reports.append(EntryReport(entry.ref, "changed", exc.actual, f"pinned {exc.expected}"))
            continue
        except (FetchError, UnsafeUploadError) as exc:
            reports.append(EntryReport(entry.ref, "failed", None, str(exc)))
            continue
        sha = hashlib.sha256(fetched.data).hexdigest()
        if not ingested.created:
            outcome: Outcome = "unchanged"
        else:
            outcome = "new" if ingested.seq == 1 else "new_version"
        detail = "" if fetched.final_url == entry.url else f"redirected to {fetched.final_url}"
        if accept_changed and entry.sha256 and entry.sha256.lower() != sha:
            detail = f"accepted change from pinned {entry.sha256.lower()} " + detail
        reports.append(EntryReport(entry.ref, outcome, sha, detail.strip()))
    return reports


def _ensure_source(conn: Conn, principal: Principal, spec: ManifestSource) -> UUID:
    existing = next((s for s in documents.list_sources(conn, principal) if s["name"] == spec.name), None)
    if existing is not None:
        return UUID(str(existing["id"]))
    created = documents.create_source(
        conn, principal, spec.name, "url", spec.access_groups, spec.owner, spec.description
    )
    return UUID(str(created["id"]))


def pinned(manifest: Manifest, reports: list[EntryReport]) -> str:
    """The manifest as YAML with each fetched document's sha256 filled in."""
    hashes = {r.ref: r.sha256 for r in reports if r.sha256 and r.outcome != "failed"}
    data = manifest.model_dump(mode="json", exclude_none=True)
    for doc in data["documents"]:
        if doc["ref"] in hashes:
            doc["sha256"] = hashes[doc["ref"]]
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True)
