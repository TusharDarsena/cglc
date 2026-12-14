"""The worker's search tool: BM25 over paragraphs, in two shapes.

  PoolSearch  one question's own small pool (MuSiQue: 20 paragraphs). Built per run.
  Corpus      many documents cut into chunks, indexed ONCE and shared by every run (FRAMES). A run searches the
              whole corpus through `Corpus.searcher(...)`, optionally limited to a `scope` of documents or with
              some documents hidden (`exclude`, used to test what the controller does when evidence is missing).

Choices, and why:

* Every retrieval setup has a `version`, which the worker writes to the trace; `04_analyze.py` refuses to
  compare runs whose versions differ. A change to tokenizing or ranking moves hit lists, so it must be a NEW
  version, never an edit of an old one.
* `tokenize` (v1) is the MuSiQue tokenizer and is frozen: it drops accents and non-Latin letters ("Beyonce" and
  "Beyonc" are one word), but every number in every saved MuSiQue trace was retrieved with it. `tokenize_v2`
  folds accents and keeps numbers whole; it is the tokenizer for new corpora.
* Ties are broken by a hash of (task id, query, result id), so a run is reproducible and no result is favoured
  by its position in the file.
"""
from __future__ import annotations

import hashlib
import math
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import replace
from typing import Callable, Sequence

import values
from signals import jaccard, query_tokens
from task import Hit, Searcher, Task  # noqa: F401  (Hit and Searcher are re-exported)

STOP = frozenset(
    "a an the of in on at to for and or is are was were be by with as from "
    "that this which who whom what when where how did does do his her its "
    "their it".split()
)
K1, B = 1.5, 0.75
_TOKEN = re.compile(r"[a-z0-9]+")


def tokenize(text: str) -> list[str]:
    """v1: ASCII letters and digits only. Frozen: the MuSiQue results were produced with it."""
    return [w for w in _TOKEN.findall(text.lower()) if w not in STOP]


def tokenize_v2(text: str) -> list[str]:
    """v2: accents folded ("Beyoncé" -> "beyonce"), any letters kept, each number one token."""
    folded = unicodedata.normalize("NFKD", text.casefold())
    folded = "".join(c for c in folded if not unicodedata.combining(c))
    return [w for w in values.tokens(folded) if w not in STOP]


TOKENIZERS: dict[str, Callable[[str], list[str]]] = {"v1": tokenize, "v2": tokenize_v2}


def _tiebreak(salt: str, query: str, idx: int) -> str:
    return hashlib.md5(f"{salt}:{query}:{idx}".encode()).hexdigest()


# ------------------------------------------------------------------ one question's pool
class PoolSearch:
    version = "pool-bm25-v1"

    def __init__(self, task: Task, tag: str = ""):
        """`tag` marks a pool that is not MuSiQue's own 20 (the MuSiQue-Full suite adds near-misses: "+nm5")."""
        self._task = task
        self.version = PoolSearch.version + tag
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
        return _tiebreak(self._task.id, query, idx)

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


# ------------------------------------------------------------------ one corpus, many runs
class Corpus:
    """BM25 over every chunk of every document. Read-only after construction, so all threads share one.

    `chunks` are Hit objects whose `idx` is unique across the corpus and whose `doc` is the document they
    belong to. Word statistics (IDF) come from the whole corpus, not from a handful of paragraphs."""

    def __init__(self, chunks: Sequence[Hit], tokenizer: str = "v2", name: str = "corpus"):
        self._tok = TOKENIZERS[tokenizer]
        self.chunks = list(chunks)
        if len({c.idx for c in self.chunks}) != len(self.chunks):
            raise ValueError("chunk ids are not unique")
        docs = [self._tok(f"{c.title} {c.text}") for c in self.chunks]
        self._len = [len(d) for d in docs]
        n = len(docs)
        self._avgdl = (sum(self._len) / n) or 1.0
        self._post: dict[str, list[tuple[int, int]]] = defaultdict(list)
        for pos, d in enumerate(docs):
            for w, tf in Counter(d).items():
                self._post[w].append((pos, tf))
        self._idf = {w: math.log(1 + (n - len(p) + 0.5) / (len(p) + 0.5)) for w, p in self._post.items()}
        h = hashlib.sha1()
        for c in self.chunks:
            h.update(f"{c.idx}\x1f{c.doc}\x1f{c.title}\x1f{c.text}\x1e".encode())
        self.fingerprint = h.hexdigest()[:10]
        self.version = f"{name}-bm25-{tokenizer}-{self.fingerprint}"

    def search(self, query: str, k: int, *, scope: frozenset | None = None, exclude: frozenset = frozenset(),
               salt: str = "") -> list[Hit]:
        if k < 1:
            raise ValueError("k must be >= 1")
        scores: dict[int, float] = defaultdict(float)
        for w in set(self._tok(query)):
            idf = self._idf.get(w)
            if idf is None:
                continue
            for pos, tf in self._post[w]:
                scores[pos] += idf * tf * (K1 + 1) / (tf + K1 * (1 - B + B * self._len[pos] / self._avgdl))
        ranked = []
        for pos, s in scores.items():
            doc = self.chunks[pos].doc_id
            if doc in exclude or (scope is not None and doc not in scope):
                continue
            ranked.append((-s, pos))
        ranked.sort()
        # ties are broken by the hash, but only among the results that could make the cut
        if len(ranked) > k:
            cut = ranked[k - 1][0]
            ranked = [r for r in ranked if r[0] <= cut]
        ranked.sort(key=lambda r: (r[0], _tiebreak(salt, query, self.chunks[r[1]].idx)))
        return [replace(self.chunks[pos], score=-neg) for neg, pos in ranked[:k]]

    def searcher(self, salt: str, scope: frozenset | None = None, exclude: frozenset = frozenset()) -> "CorpusSearch":
        return CorpusSearch(self, salt, scope, exclude)


class CorpusSearch:
    """One run's view of a Corpus (the Searcher the worker uses)."""

    def __init__(self, corpus: Corpus, salt: str, scope: frozenset | None, exclude: frozenset):
        self._corpus, self._salt, self._scope, self._exclude = corpus, salt, scope, exclude
        self.version = corpus.version + (f"+scope{len(scope)}" if scope is not None else "") \
            + (f"+hide{len(exclude)}" if exclude else "")

    def search(self, query: str, k: int = 3) -> list[Hit]:
        return self._corpus.search(query, k, scope=self._scope, exclude=self._exclude, salt=self._salt)


class FreshSearch:
    """One run's search where asking again gets something new (FRAMES; the same for every arm).

    BM25 returns the same top k for the same words, so a worker that rewords a query slightly sees the same chunks
    again and spends a turn for nothing (in the first FRAMES runs 6 of 10 searches were such repeats, and the needed
    chunk often sat just below the top 5). A query whose word overlap (signals.jaccard, the controller's own
    measure) with any earlier query of this run is at least `tau` is a repeat: it returns the best k chunks this run
    has not been shown yet. Any other query is answered exactly as before. Fewer than k come back only when the
    corpus has no more matches. The version records `tau`, so a trace from this search never compares with a trace
    from the plain one."""

    def __init__(self, inner: CorpusSearch, tau: float = 0.5):
        self._inner, self._tau = inner, tau
        self.version = f"{inner.version}+fresh{tau:g}"
        self._asked: list[frozenset] = []
        self._shown: set[int] = set()

    def search(self, query: str, k: int = 3) -> list[Hit]:
        if k < 1:
            raise ValueError("k must be >= 1")
        words = query_tokens(query)
        if any(jaccard(words, earlier) >= self._tau for earlier in self._asked):
            # k + (number already shown) results always hold k new ones, if the corpus has them
            hits = [h for h in self._inner.search(query, k + len(self._shown)) if h.idx not in self._shown][:k]
        else:
            hits = self._inner.search(query, k)
        self._asked.append(words)
        self._shown.update(h.idx for h in hits)
        return hits
