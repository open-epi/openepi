# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Benchmark reports as JSON (for machines and diffs) and Markdown (for people)."""

from __future__ import annotations

import json
from dataclasses import asdict
from typing import Any

from openepi.evaluation.runner import Report

COUNTS = ("access_leaks", "injection_false_positives")  # shown as counts, not ratios


def to_json(report: Report) -> str:
    data: dict[str, Any] = asdict(report)
    data["passed"] = report.passed
    return json.dumps(data, indent=2, sort_keys=True, default=str) + "\n"


def _fmt(name: str, value: float | None) -> str:
    if value is None:
        return "n/a"
    return f"{value:.0f}" if name in COUNTS else f"{value:.1%}"


def to_markdown(report: Report) -> str:
    lines = [
        f"# Benchmark report: {report.corpus} / {report.suite}",
        "",
        f"Harness {report.harness}, extractors {report.extractor}, run {report.started_at}. "
        f"Result: **{'all bars met' if report.passed else 'bars not met'}**. "
        + (
            f"Candidates by keyword and meaning (`{report.embeddings}`)."
            if report.embeddings
            else "Candidates by keyword only (no embedding server)."
        ),
        "",
        "| Metric | Value | Count | Bar | Met |",
        "|---|---|---|---|---|",
    ]
    for name in sorted(report.metrics):
        bar = report.bars.get(name)
        num, den = report.counts.get(name, [0, 0])
        bar_text = "report only"
        if bar is not None:
            bar_text = f"{'≥' if bar['direction'] == 'min' else '≤'} {_fmt(name, bar['bar'])}"
        met = "" if bar is None else ("yes" if bar["met"] else "**no**")
        count = f"{num}" if name in COUNTS else f"{num}/{den}"
        lines.append(f"| {name} | {_fmt(name, report.metrics[name])} | {count} | {bar_text} | {met} |")
    if report.model is None:
        lines += [
            "",
            "Statement extraction and assessments were not run (no model). "
            "Run with `--with-model` to score them.",
        ]
    else:
        m = report.model
        lines += [
            "",
            f"Statements and assessments by `{m['provider']}` / `{m['model']}`: {m['calls']} calls "
            f"({m['not_ok']} not ok), {m['input_tokens']} input and {m['output_tokens']} output tokens.",
        ]
    if report.comparison:
        lines += [
            "",
            "## OpenEPI vs plain RAG baseline (same model, corpus and search)",
            "",
            "| Metric | OpenEPI | Baseline | Difference | Better is | OpenEPI better |",
            "|---|---|---|---|---|---|",
        ]
        for name, c in report.comparison.items():
            need = f"{c['better']} by ≥ {c['margin']:.0%}" if c["margin"] else c["better"]
            lines.append(
                f"| {name} | {c['openepi']:.1%} | {c['baseline']:.1%} | {c['delta']:+.1%} | {need} | "
                f"{'yes' if c['openepi_better'] else '**no**'} |"
            )
    failed = [c for c in report.cases if not c.passed]
    lines += ["", f"## Cases: {len(report.cases) - len(failed)} of {len(report.cases)} passed", ""]
    for case in failed:
        details = json.dumps(case.details, default=str)
        lines.append(f"- **{case.id}** ({case.kind}; {', '.join(case.tags)}): `{details}`")
    if report.reference_errors:
        lines += ["", "## Cross-reference label differences", ""]
        lines += [f"- `{json.dumps(e, default=str)}`" for e in report.reference_errors]
    if report.unmatched_statements:
        lines += ["", "## Statements matching no label (judge these for precision)", ""]
        lines += [f"- `{json.dumps(e, default=str)}`" for e in report.unmatched_statements]
    lines += ["", "## Corpus", ""]
    lines += [f"- `{name}` sha256 `{digest}`" for name, digest in sorted(report.corpus_hashes.items())]
    return "\n".join(lines) + "\n"
