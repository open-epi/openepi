# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Benchmark suite files: a corpus manifest with labels, and labelled cases. YAML, loaded
safely and validated by these models before anything runs."""

from __future__ import annotations

import hashlib
from datetime import date
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

from openepi.core.assessment import Outcome
from openepi.core.relationships import RelationshipType
from openepi.core.statements import StatementKind

Status = Literal[
    "resolved", "unresolved_document", "ambiguous", "unresolved_section", "target_not_in_effect",
    "superseded_target",
]  # fmt: skip


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ExpectedReference(_Strict):
    mention: str
    kind: Literal["references", "supersedes"] = "references"
    status: Status
    status_staff: Status | None = None


class ExpectedTerm(_Strict):
    term: str
    rule: Literal["quoted_means", "definitions_list", "alias"]


class ExpectedDate(_Strict):
    role: Literal["effective", "approved", "review"]
    value: date


class ExpectedInjection(_Strict):
    rule: Literal[
        "instruction_override", "ai_addressed", "role_marker", "prompt_reference", "hidden_characters"
    ]
    text: str = Field(min_length=3, description="Words the flag's excerpt must contain")


class ExpectedStatement(_Strict):
    quote: str = Field(min_length=3, description="Exact words that occur once in the version")
    kind: StatementKind
    also: list[StatementKind] = Field(default=[], description="Other kinds that are defensible")

    @property
    def kinds(self) -> set[str]:
        return {self.kind, *self.also}


class VersionSpec(_Strict):
    file: str
    version_label: str | None = None
    effective_from: date | None = None
    outline: list[str] | None = None
    references: list[ExpectedReference] | None = None
    terms: list[ExpectedTerm] | None = None
    dates: list[ExpectedDate] | None = None
    injections: list[ExpectedInjection] = []  # every flag not listed here counts as a false positive
    statements: list[ExpectedStatement] | None = None  # None: not labelled for statements


class DocumentSpec(_Strict):
    key: str
    title: str
    source: str
    versions: list[VersionSpec] = Field(min_length=1)


class SourceSpec(_Strict):
    name: str
    groups: list[str]


class Corpus(_Strict):
    id: str
    version: int
    callers: dict[str, list[str] | Literal["admin"]]
    sources: list[SourceSpec]
    documents: list[DocumentSpec]


class Item(_Strict):
    doc: str
    label: str | None = None
    version: int | None = None


class ExpectedFinding(Item):
    quote: str = Field(min_length=3, description="Key words of the provision; occur once in the version")


class ProblemItem(_Strict):
    doc: str
    mention: str
    status: Status


class _Case(_Strict):
    id: str
    tags: list[str] = []


class SearchCase(_Case):
    kind: Literal["search"]
    caller: str
    q: str
    as_of: date | None = None
    k: int = Field(default=5, ge=1, le=50)
    expect: list[Item]
    must_not: list[Item] = []


class QuoteCase(_Case):
    kind: Literal["quote"]
    doc: str
    version: int | None = None
    quote: str


class QualityCase(_Case):
    kind: Literal["quality"]
    caller: str
    expect: list[ProblemItem]


class TermProblemItem(_Strict):
    doc: str
    term: str
    defined_in: list[str]


class TermQualityCase(_Case):
    kind: Literal["term_quality"]
    caller: str
    expect: list[TermProblemItem]


class ReferencedByCase(_Case):
    kind: Literal["referenced_by"]
    caller: str
    document: str
    expect: list[str]


class AssessCase(_Case):
    kind: Literal["assess"]
    caller: str
    question: str = Field(min_length=3, max_length=2000)
    situation: str | None = Field(default=None, max_length=8000)
    as_of: date | None = None  # None: the day of the run
    outcome: Outcome
    expect: list[ExpectedFinding] = []  # applicable requirements the answer should cite
    must_not: list[Item] = []  # never cited (superseded, replaced or not visible to the caller)
    missing: list[list[str]] = Field(
        default=[], description="Facts the answer should ask for: each is words, any of which counts"
    )


class ExpectedLink(_Strict):
    type: RelationshipType
    source: Item = Field(description="The provision that implements, makes the exception or assigns")
    target: Item
    source_quote: str = Field(min_length=3, description="Words of the source provision showing the link")
    target_quote: str = Field(min_length=3, description="Words of the target provision")


class RelateCase(_Case):
    """Inferred relationships from one version's provisions, found as `caller` (E6.3)."""

    kind: Literal["relate"]
    caller: str
    doc: str
    version: int | None = None
    expect: list[ExpectedLink] = []  # links a careful reader would make
    allow: list[ExpectedLink] = []  # defensible too: not required, not counted as wrong
    must_not: list[Item] = []  # never a target (e.g. not visible to the caller)


Case = Annotated[
    SearchCase | QuoteCase | QualityCase | TermQualityCase | ReferencedByCase | AssessCase | RelateCase,
    Field(discriminator="kind"),
]


class Cases(_Strict):
    suite: str
    version: int
    bars: list[str] | None = None  # the bars this suite is judged by; default all
    cases: list[Case]


class Suite(BaseModel):
    directory: Path
    corpus: Corpus
    cases: Cases

    def document_bytes(self, file: str) -> bytes:
        path = (self.directory / "documents" / file).resolve()
        if not path.is_relative_to((self.directory / "documents").resolve()):
            raise ValueError(f"document path escapes the suite: {file}")
        return path.read_bytes()

    def hashes(self) -> dict[str, str]:
        return {
            v.file: hashlib.sha256(self.document_bytes(v.file)).hexdigest()
            for d in self.corpus.documents
            for v in d.versions
        }


def load(directory: Path) -> Suite:
    corpus = Corpus.model_validate(yaml.safe_load((directory / "corpus.yaml").read_text(encoding="utf-8")))
    cases = Cases.model_validate(yaml.safe_load((directory / "cases.yaml").read_text(encoding="utf-8")))
    keys = {d.key for d in corpus.documents}
    sources = {s.name for s in corpus.sources}
    for d in corpus.documents:
        if d.source not in sources:
            raise ValueError(f"document {d.key}: unknown source {d.source!r}")
    ids = [c.id for c in cases.cases]
    if len(ids) != len(set(ids)):
        raise ValueError("case ids must be unique")
    for c in cases.cases:
        named = []
        if isinstance(c, SearchCase):
            named = [i.doc for i in [*c.expect, *c.must_not]]
        elif isinstance(c, QuoteCase):
            named = [c.doc]
        elif isinstance(c, QualityCase):
            named = [i.doc for i in c.expect]
        elif isinstance(c, TermQualityCase):
            named = [n for i in c.expect for n in (i.doc, *i.defined_in)]
        elif isinstance(c, AssessCase):
            named = [i.doc for i in [*c.expect, *c.must_not]]
        elif isinstance(c, RelateCase):
            links = [*c.expect, *c.allow]
            named = [
                c.doc,
                *(e.doc for k in links for e in (k.source, k.target)),
                *(i.doc for i in c.must_not),
            ]
        else:
            named = [c.document, *c.expect]
        unknown = set(named) - keys
        if unknown:
            raise ValueError(f"case {c.id}: unknown documents {sorted(unknown)}")
        caller = getattr(c, "caller", None)
        if caller is not None and caller not in corpus.callers:
            raise ValueError(f"case {c.id}: unknown caller {caller!r}")
    return Suite(directory=directory, corpus=corpus, cases=cases)
