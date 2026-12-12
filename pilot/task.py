"""The types every dataset shares: what a worker may see (Task, Hit) and what only scoring may see (Gold).

The worker, the controller and the search code import from here, never from a dataset module, so a second
dataset (FRAMES) plugs in without touching them. `Task` and `Gold` are different types on purpose: the
gold paragraphs or articles and the answer live only in `Gold`, so leaking them to the worker needs an
explicit, visible line of code.

Vocabulary:
  idx   what the worker calls a result: a paragraph number (MuSiQue) or a chunk number (FRAMES)
  doc   the unit gold is stated in: the paragraph (MuSiQue, so doc == idx) or the article (FRAMES).
        Gold coverage ("did the worker read every needed document?") is always measured on docs.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class Paragraph:
    idx: int          # per-question 0-19, NOT a global id; key on (task id, idx)
    title: str
    text: str


@dataclass(frozen=True)
class Hit:
    """One search result."""
    idx: int
    title: str
    text: str
    score: float
    doc: int | None = None      # the document this result belongs to; None means the result is its own document

    @property
    def doc_id(self) -> int:
        return self.idx if self.doc is None else self.doc


@dataclass(frozen=True)
class Task:
    """Everything the worker (and the controller) may see. A dataset with a per-question pool fills
    `paragraphs`; a dataset with one shared corpus leaves it empty and supplies a Searcher instead."""
    id: str
    question: str
    paragraphs: tuple[Paragraph, ...] = ()


@dataclass(frozen=True)
class Gold:
    """Scoring only. Never pass this to the worker or the controller."""
    id: str
    hops: int                          # how many documents the question needs
    answer: str
    aliases: tuple[str, ...]
    supporting_idx: tuple[int, ...]    # the gold documents (see "doc" above)
    sub_questions: tuple[dict, ...]    # the benchmark's own decomposition, if it has one
    tags: tuple[str, ...] = ()         # e.g. FRAMES reasoning types, used to stratify and to report


class Searcher(Protocol):
    """What the worker searches with. `version` names the retrieval setup and is written to the trace, so two
    runs with different retrieval cannot be compared by mistake."""
    version: str

    def search(self, query: str, k: int = 3) -> list[Hit]: ...


# ------------------------------------------------------------ local cache of (Task, Gold) pairs
def save_jsonl(path: Path, pairs: list[tuple[Task, Gold]]) -> None:
    with path.open("w", encoding="utf-8") as f:
        for t, g in pairs:
            f.write(json.dumps({"task": asdict(t), "gold": asdict(g)}, ensure_ascii=False) + "\n")


def load_jsonl(path: Path) -> list[tuple[Task, Gold]]:
    out = []
    with path.open(encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            t = d["task"]
            task = Task(t["id"], t["question"], tuple(Paragraph(**p) for p in t.get("paragraphs", ())))
            g = d["gold"]
            gold = Gold(g["id"], g["hops"], g["answer"], tuple(g["aliases"]),
                        tuple(g["supporting_idx"]), tuple(g["sub_questions"]), tuple(g.get("tags", ())))
            out.append((task, gold))
    return out
