# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Check the licences of OpenEPI's *runtime* dependency closure against the allow-list.

Run inside the backend environment: `uv run python ../scripts/check_licenses.py`. Optional
extras are checked when named and installed: `... check_licenses.py aws`.
Policy: docs/adr/0007-dependency-licence-policy.md. Packages whose licence needs a human
decision are listed in REVIEWED with the reason; anything else must match ALLOWED.
"""

from __future__ import annotations

import re
import sys
from importlib import metadata

from packaging.requirements import Requirement

ROOT = "openepi"

ALLOWED = {
    "MIT", "BSD-2-Clause", "BSD-3-Clause", "Apache-2.0", "ISC", "PSF-2.0", "PostgreSQL", "Zlib",
    "Python-2.0", "Unlicense", "0BSD", "MIT-0", "MIT-CMU",
}
# Classifier / free-text names that map to allowed SPDX ids.
ALIASES = {
    "MIT License": "MIT",
    "BSD License": "BSD-3-Clause",
    "BSD 2-Clause License": "BSD-2-Clause",
    "Apache Software License": "Apache-2.0",
    "Apache License 2.0": "Apache-2.0",
    "Python Software Foundation License": "PSF-2.0",
    "ISC License (ISCL)": "ISC",
}
REVIEWED = {
    # LGPL, used unmodified as a dynamically loaded library (ADR 0007).
    "psycopg": "LGPL-3.0-only, unmodified library",
    "psycopg-binary": "LGPL-3.0-only, unmodified library",
    "psycopg-pool": "LGPL-3.0-only, unmodified library",
}


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def closure(root: str, root_extras: frozenset[str] = frozenset()) -> set[str]:
    """Runtime dependency names of root, following the extras each requirement asks for."""
    seen: set[tuple[str, frozenset[str]]] = set()
    names: set[str] = set()
    stack: list[tuple[str, frozenset[str]]] = [(root, root_extras)]
    while stack:
        name, extras = stack.pop()
        name = _norm(name)
        if (name, extras) in seen:
            continue
        seen.add((name, extras))
        names.add(name)
        try:
            requires = metadata.requires(name) or []
        except metadata.PackageNotFoundError:
            continue
        for spec in requires:
            req = Requirement(spec)
            if req.marker is not None and not any(
                req.marker.evaluate({"extra": extra}) for extra in (extras or {""})
            ):
                continue
            stack.append((req.name, frozenset(req.extras)))
    names.discard(_norm(root))
    return names


def licences(name: str) -> set[str]:
    meta = metadata.metadata(name)
    expr = meta.get("License-Expression")
    if expr:
        return {part.strip("() ") for part in re.split(r"\s+(?:OR|AND)\s+", expr)}
    found = {c.split(" :: ")[-1] for c in meta.get_all("Classifier") or [] if c.startswith("License ::")}
    if not found and meta.get("License"):
        found = {meta["License"].strip().splitlines()[0]}
    return {ALIASES.get(f, f) for f in found}


def main() -> int:
    problems = []
    for name in sorted(closure(ROOT, frozenset(sys.argv[1:]))):
        if name in REVIEWED:
            print(f"reviewed  {name}: {REVIEWED[name]}")
            continue
        found = licences(name)
        # For "A OR B" any allowed alternative is enough; for "A AND B" every part must be allowed.
        ok = bool(found) and (found <= ALLOWED or bool(found & ALLOWED and "OR" in (
            metadata.metadata(name).get("License-Expression") or "")))
        print(f"{'ok' if ok else 'BLOCKED':9} {name}: {', '.join(sorted(found)) or 'unknown'}")
        if not ok:
            problems.append(name)
    if problems:
        print(f"\nLicence check failed for: {', '.join(problems)}. See docs/adr/0007.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
