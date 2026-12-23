# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""python -m openepi.evaluation [--suite DIR] [--out DIR]

Runs a benchmark suite against the database in OPENEPI_DATABASE_URL (migrated). When an
embedding server is configured (OPENEPI_EMBEDDINGS_URL), the corpus is embedded and assessment
candidates are also found by meaning; the report names the embedding model. The run
happens in a transaction that is rolled back, so it leaves nothing behind. Exits 1 when a
bar is not met.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from openepi.config import get_settings
from openepi.evaluation import report as fmt
from openepi.evaluation.runner import run
from openepi.evaluation.suite import load
from openepi.infra.db import connect

DEFAULT_SUITE = Path(__file__).resolve().parents[4] / "benchmarks" / "syn-muni"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m openepi.evaluation", description=__doc__)
    parser.add_argument(
        "--suite", type=Path, default=DEFAULT_SUITE, help="suite directory (corpus.yaml, cases.yaml)"
    )
    parser.add_argument("--out", type=Path, help="write report.json and report.md to this directory")
    parser.add_argument(
        "--with-model",
        action="store_true",
        help="also extract statements and run the assessment cases with the configured model, and score "
        "them (sends the corpus to the model and costs tokens)",
    )
    parser.add_argument(
        "--baseline",
        action="store_true",
        help="with --with-model, also answer every assessment case with a plain RAG baseline (same model, "
        "corpus and search) and compare (about as many calls again)",
    )
    args = parser.parse_args(argv)
    if args.baseline and not args.with_model:
        parser.error("--baseline needs --with-model")
    settings = get_settings()
    suite = load(args.suite)
    guard = None
    if args.with_model:
        guard = settings.model_guard()
        if guard is None:
            parser.error("--with-model needs a model (OPENEPI_LLM_PROVIDER is none)")
    with connect(settings.dsn()) as conn:
        report = run(
            conn,
            suite,
            app_role=settings.db_app_role or None,
            guard=guard,
            embedder=settings.embedding_client(),
            baseline=args.baseline,
        )
    markdown = fmt.to_markdown(report)
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "report.json").write_text(fmt.to_json(report), encoding="utf-8")
        (args.out / "report.md").write_text(markdown, encoding="utf-8")
    print(markdown)
    return 0 if report.passed else 1


if __name__ == "__main__":
    sys.exit(main())
