"""The worker's search tool: BM25 over ONE question's own paragraph pool.

Choices, and why:

"""
from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from dataclasses import dataclass

from musique import Task

STOP = frozenset(
    "a an the of in on at to for and or is are was were be by with as from "
    "that this which who whom what when where how did does do his her its "
    "their it".split()
)
K1, B = 1.5, 0.75
_TOKEN = re.compile(r"[a-z0-9]+")


def tokenize(text: str) -> list[str]:
    return [w for w in _TOKEN.findall(text.lower()) if w not in STOP]


@dataclass(frozen=True)
class Hit:
    idx: int
    title: str
    text: str
    score: float


class PoolSearch:
    def __init__(self, task: Task):
        self._task = task
        docs = [tokenize(f"{p.title} {p.text}") for p in task.paragraphs]
        n = len(docs)
        self._len = [len(d) for d in docs]
        self._avgdl = (sum(self._len) / n) or 1.0
        self._tf = [Counter(d) for d in docs]
        df = Counter()
        for d in docs:
            df.update(set(d))
        self._idf = {w: math.log(1 + (n - c + 0.5) / (c + 0.5)) for w, c in df.items()}

    def _score(self, i: int, query_terms: set[str]) -> float:
        tf, norm = self._tf[i], K1 * (1 - B + B * self._len[i] / self._avgdl)
        return sum(
            self._idf[w] * tf[w] * (K1 + 1) / (tf[w] + norm)
            for w in query_terms
            if w in tf
        )

    def _tiebreak(self, query: str, idx: int) -> str:
        return hashlib.md5(f"{self._task.id}:{query}:{idx}".encode()).hexdigest()

    def search(self, query: str, k: int = 3) -> list[Hit]:
        if k < 1:
            raise ValueError("k must be >= 1")
        terms = set(tokenize(query))
        hits = []
        for i, p in enumerate(self._task.paragraphs):
            s = self._score(i, terms)
            if s > 0:
                hits.append(Hit(p.idx, p.title, p.text, s))
        hits.sort(key=lambda h: (-h.score, self._tiebreak(query, h.idx)))
        return hits[:k]
