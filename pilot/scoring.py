"""Answer scoring against gold. Deterministic string match, no LLM judge.

Scoring knows nothing about Gold or Task. Callers pass `[gold.answer, *gold.aliases]`.
"""
from __future__ import annotations

import re
import string
from collections import Counter
from dataclasses import dataclass
from typing import Sequence

_ARTICLES = re.compile(r"\b(a|an|the)\b")
_PUNCT = frozenset(string.punctuation)


def normalize(text: str | None) -> str:
    if not text:
        return ""
    s = text.lower()
    s = "".join(ch for ch in s if ch not in _PUNCT)
    s = _ARTICLES.sub(" ", s)
    return " ".join(s.split())


def _f1(pred: list[str], ref: list[str]) -> float:
    if not pred or not ref:
        return float(pred == ref)  # both empty counts as a match, as in SQuAD
    common = sum((Counter(pred) & Counter(ref)).values())
    if common == 0:
        return 0.0
    precision, recall = common / len(pred), common / len(ref)
    return 2 * precision * recall / (precision + recall)


@dataclass(frozen=True)
class Score:
    em: bool
    f1: float
    contains: bool   # lenient: a reference appears as whole words inside the prediction


def score_answer(prediction: str | None, references: Sequence[str]) -> Score:
    """Best score over all acceptable references (answer + aliases)."""
    if not references:
        raise ValueError("score_answer needs at least one reference answer")
    pred = normalize(prediction)
    refs = [normalize(r) for r in references]
    return Score(
        em=any(pred == r for r in refs),
        f1=max(_f1(pred.split(), r.split()) for r in refs),
        contains=any(r and f" {r} " in f" {pred} " for r in refs),
    )
