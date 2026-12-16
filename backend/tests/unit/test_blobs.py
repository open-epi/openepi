# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
import hashlib
import stat
from pathlib import Path

import pytest

from openepi.infra.blobs import BlobStore


def test_put_is_content_addressed_idempotent_and_read_only(tmp_path: Path) -> None:
    store = BlobStore(tmp_path)
    sha = store.put(b"hello")
    assert sha == hashlib.sha256(b"hello").hexdigest()
    assert store.put(b"hello") == sha
    path = tmp_path / sha[:2] / sha
    assert stat.S_IMODE(path.stat().st_mode) == 0o440
    assert store.get(sha) == b"hello" and store.exists(sha) and store.verify(sha)
    assert not list(path.parent.glob(".tmp-*"))


@pytest.mark.parametrize("bad", ["../../etc/passwd", "ABC", "0" * 63])
def test_rejects_non_digest_names(tmp_path: Path, bad: str) -> None:
    with pytest.raises(ValueError, match="SHA-256"):
        BlobStore(tmp_path).get(bad)
