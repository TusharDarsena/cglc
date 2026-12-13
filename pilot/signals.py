"""Cheap structural signals over the search history. No model calls, no gold.

Works on anything with .step, .query and .ids, so the live controller
(worker.Action) and offline analysis (metrics.Search) share one implementation.

A stall means "this direction stopped producing new paragraphs". It never means
the work is complete.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

_STOPWORDS = frozenset(
    "a an the of in on at to for and or is are was were be by with as from that this which who "
    "whom what when where how did does do his her its their it".split())


@dataclass(frozen=True)
class StallConfig:
    # Exploratory values chosen on the 100 pilot questions. Re-tune on separate data
    # before reporting any result that depends on them.
    tau_j: float = 0.5          # query overlap at or above this counts as repetition
    tau_u: float = 0.0          # share of new paragraphs at or below this counts as no gain
    patience: int = 2           # consecutive such searches before firing
    window: int | None = None   # compare with the last N queries; None means all of them


def query_tokens(text: str) -> frozenset[str]:
    return frozenset(re.findall(r"[a-z0-9]+", text.lower())) - _STOPWORDS


def jaccard(a: frozenset, b: frozenset) -> float:
    """Word overlap of two queries (their `query_tokens`): shared words over all words, 0 to 1."""
    return len(a & b) / len(a | b) if (a | b) else 0.0


def search_signals(searches, window: int | None = None):
    """Yield (step, overlap, unique_passage_rate) for each search."""
    seen: set[int] = set()
    history: list[frozenset[str]] = []
    for s in searches:
        tokens = query_tokens(s.query)
        recent = history if window is None else history[-window:]
        overlap = max((jaccard(tokens, p) for p in recent), default=0.0) if tokens else 0.0
        upr = sum(i not in seen for i in s.ids) / max(1, len(s.ids))
        yield s.step, overlap, upr
        seen.update(s.ids)
        history.append(tokens)


def stall_step(searches, config: StallConfig = StallConfig()) -> int | None:
    """The first step at which the trigger fires, or None."""
    streak = 0
    for step, jaccard, upr in search_signals(searches, config.window):
        streak = streak + 1 if jaccard >= config.tau_j and upr <= config.tau_u else 0
        if streak >= config.patience:
            return step
    return None
