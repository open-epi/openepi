# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Matching a version against the previous one (E4.5, 05 §8). Deterministic; no model.

Each item of the new version (a provision, or a statement) is paired with at most one item of
the previous version, and each previous item is used at most once:

1. same text (typography-insensitive) -> `same_as_previous`, preferring the same place;
2. otherwise the same place (provision heading; for statements, the provision they were
   paired through) and text at least `CHANGED_MIN` similar -> `changed_from`;
3. otherwise anywhere, text at least `MOVED_MIN` similar -> `changed_from`.

Items left over are `added` (new version) or `removed` (previous version).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Literal

from openepi.core.evidence import normalize_quote

RULE = "match-1"
CHANGED_MIN = 0.5  # same place: a substantial share of the text survives
MOVED_MIN = 0.8  # different place: nearly the same text
# "3.1 ", "Section 7 ", "Appendix B: ", "B. ": a number, or one capital letter, with its label.
_NUMBER = re.compile(r"^\s*(?:(?i:section|appendix|part|article)\s+)?(?:\d+(?:\.\d+)*|[A-Z])[.):]?\s+")

Status = Literal["same_as_previous", "changed_from", "added"]


@dataclass(frozen=True)
class Item:
    id: str
    text: str
    place: str  # where it sits: a provision's heading, or the id of a statement's paired provision


@dataclass(frozen=True)
class Match:
    id: str
    status: Status
    previous_id: str | None
    similarity: float | None


def place_of_heading(heading: str) -> str:
    """A heading without its number, so renumbered sections still pair: '3.1 Meals' -> 'meals'."""
    return normalize_quote(_NUMBER.sub("", heading)).casefold()


def similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, normalize_quote(a), normalize_quote(b), autojunk=False).ratio()


def match(new: Sequence[Item], previous: Sequence[Item]) -> tuple[list[Match], list[str]]:
    """Pair new items with previous ones. Returns one Match per new item, and the removed ids."""
    free = {p.id: p for p in previous}
    result: dict[str, Match] = {}

    def take(item: Item, prev: Item, status: Status, score: float) -> None:
        result[item.id] = Match(item.id, status, prev.id, round(score, 3))
        del free[prev.id]

    # 1. identical text; the same place first, then anywhere
    norm = {p.id: normalize_quote(p.text) for p in previous}
    for same_place in (True, False):
        for item in new:
            if item.id in result:
                continue
            text = normalize_quote(item.text)
            for prev in list(free.values()):
                if norm[prev.id] == text and (not same_place or prev.place == item.place):
                    take(item, prev, "same_as_previous", 1.0)
                    break

    # 2. same place, similar text; 3. anywhere, nearly the same text
    for same_place, threshold in ((True, CHANGED_MIN), (False, MOVED_MIN)):
        for item in new:
            if item.id in result:
                continue
            candidates = [p for p in free.values() if not same_place or p.place == item.place]
            scored = [(similarity(item.text, p.text), p) for p in candidates]
            best = max(scored, key=lambda sp: sp[0], default=None)
            if best is not None and best[0] >= threshold:
                take(item, best[1], "changed_from", best[0])

    matches = [result.get(i.id) or Match(i.id, "added", None, None) for i in new]
    return matches, [p.id for p in previous if p.id in free]
