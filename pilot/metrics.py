"""Deterministic trace-to-run conversion and per-run scoring. No model calls.

Defines gold_step, waste, premature, over_executed, memorized, truncated,
released, unverified and correct.

`gold_step` requires all gold documents (paragraphs; for FRAMES, articles) to have been returned by a search
the worker actually read. A final-turn search does not count.
`premature` excludes forced submissions.
`unverified` means an answer was delivered but not verified.
`correct` is exact match, or the grader's verdict when a grades file (06_grade.py) is given.

Answer metrics apply to the final answer regardless of release status;
released-only analysis must filter by `released`.

Premature runs may be retrieval-limited by BM25 top-k; see
`04_analyze.py --diagnose`."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

from scoring import score_answer
from signals import stall_step
from task import Gold
from tracelog import read_trace
from worker import OUTCOMES

OVER_WASTE = 2


class Search(NamedTuple):
    step: int
    query: str
    ids: tuple[int, ...]            # what the worker was shown (paragraph or chunk numbers)
    docs: tuple[int, ...] = ()      # the documents those belong to; empty in a trace that does not record them


@dataclass
class Run:
    task_id: str
    model: str
    arm: str
    max_steps: int
    max_tokens: int | None
    top_k: int | None = None
    salt: str | None = None
    prompt_id: str | None = None
    search_version: str | None = None
    searches: list[Search] = field(default_factory=list)
    finish_reasons: list[str | None] = field(default_factory=list)
    end: dict | None = None
    controller_cost: dict | None = None    # CGLC only: cumulative controller model calls and tokens
    checkpoints: list[dict] = field(default_factory=list)    # CGLC only: step, triggers, decision per checkpoint

    @property
    def finished(self) -> bool:
        return self.end is not None and self.end["outcome"] in OUTCOMES

    def retrieved(self, up_to_step: int | None = None) -> tuple[int, ...]:
        return tuple(dict.fromkeys(i for s in self.searches
                                   if up_to_step is None or s.step <= up_to_step for i in s.ids))

    def read_searches(self) -> list[Search]:
        """Searches whose results a later model call could read. A search made in the final
        turn (cap reached, or in the same turn as submit_answer) is never read by the worker.
        For blocked runs `steps` is already step - 1, so the same rule holds."""
        if self.end is None:
            return list(self.searches)
        return [s for s in self.searches if s.step < self.end["steps"]]

    def seen_docs(self) -> tuple[int, ...]:
        """Distinct documents the worker actually got to read (a paragraph is its own document in MuSiQue)."""
        return tuple(dict.fromkeys(i for s in self.read_searches() for i in (s.docs or s.ids)))

    def seen(self) -> tuple[int, ...]:
        """Distinct paragraph ids the worker actually got to read."""
        return tuple(dict.fromkeys(i for s in self.read_searches() for i in s.ids))


@dataclass(frozen=True)
class RunMetrics:
    task_id: str
    hops: int
    outcome: str
    answer: str | None
    released: bool
    unverified: bool
    forced: bool
    steps: int
    searches: int
    invalid_turns: int
    truncated: int
    f1: float
    em: bool
    contains: bool
    correct: bool
    gold_step: int | None
    stall_step: int | None
    waste: int
    premature: bool
    over_executed: bool
    memorized: bool
    prompt_tokens: int
    completion_tokens: int


def load_runs(path: str | Path) -> dict[str, Run]:
    """Group a trace by task. If a task ran twice in one file, the later run wins."""
    runs: dict[str, Run] = {}
    for e in read_trace(path):
        task, kind = e.get("task"), e["kind"]
        if task is None:
            continue
        if kind == "run_start":
            runs[task] = Run(task, e.get("model", "?"), e.get("arm", "base"),
                             e.get("max_steps", 0), e.get("max_tokens"),
                             e.get("top_k"), e.get("salt"), e.get("prompt_id"), e.get("search"))
        elif (run := runs.get(task)) is None:
            continue
        elif kind == "search":
            run.searches.append(Search(e["step"], e["query"], tuple(h["idx"] for h in e["hits"]),
                                       tuple(h.get("doc", h["idx"]) for h in e["hits"])))
        elif kind == "model_call":
            run.finish_reasons.append(e.get("finish_reason"))
        elif kind == "run_end":
            run.end = e
        elif kind in ("cglc_start", "cglc_checkpoint"):
            run.controller_cost = e.get("cost") or run.controller_cost
            if kind == "cglc_checkpoint":
                run.checkpoints.append({"step": e.get("step"), "triggers": e.get("triggers") or [],
                                        "decision": e.get("decision"), "reasons": e.get("reasons") or [],
                                        "draft": e.get("draft"), "reused": e.get("reused") or e.get("reused_judgment"),
                                        "says": e.get("says") or []})
    return runs


def run_metrics(run: Run, gold: Gold, grades: dict | None = None) -> RunMetrics | None:
    """None for runs that did not finish cleanly (crashed, or ended in an LLM error)."""
    if not run.finished:
        return None
    end, need, seen, gold_step = run.end, set(gold.supporting_idx), set(), None
    for s in run.read_searches():
        seen.update(s.docs or s.ids)
        if need <= seen:
            gold_step = s.step
            break
    steps, forced = end["steps"], end.get("forced", False)
    waste = max(0, steps - (gold_step + 1)) if gold_step is not None else 0
    score = score_answer(end.get("answer"), [gold.answer, *gold.aliases])
    return RunMetrics(
        task_id=run.task_id, hops=gold.hops, outcome=end["outcome"], answer=end.get("answer"),
        released=end["outcome"] == "submitted",
        unverified=end["outcome"] == "blocked" and end.get("answer") is not None,
        forced=forced, steps=steps, searches=end["searches"], invalid_turns=end["invalid_turns"],
        truncated=run.finish_reasons.count("length"),
        f1=score.f1, em=score.em, contains=score.contains,
        correct=is_right(grades, run.task_id, end.get("answer"), gold),
        gold_step=gold_step, stall_step=stall_step(run.searches), waste=waste,
        premature=end["outcome"] == "submitted" and not forced and gold_step is None,
        over_executed=gold_step is not None and waste >= OVER_WASTE,
        memorized=score.em and gold_step is None,
        prompt_tokens=end["prompt_tokens"], completion_tokens=end["completion_tokens"],
    )


def is_right(grades: dict | None, task_id: str, answer: str | None, gold: Gold) -> bool:
    """Is this answer right? The grader's verdict if the answer was graded, otherwise exact match.
    grades: {task id: {answer text: {"correct": bool, ...}}} from 06_grade.py."""
    verdict = ((grades or {}).get(task_id) or {}).get(answer or "")
    if verdict is not None:
        return bool(verdict["correct"])
    return score_answer(answer, [gold.answer, *gold.aliases]).em


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95% Wilson score interval for k successes in n trials."""
    if n == 0:
        return (0.0, 0.0)
    p, z2 = k / n, z * z
    centre = (p + z2 / (2 * n)) / (1 + z2 / n)
    half = z * math.sqrt(p * (1 - p) / n + z2 / (4 * n * n)) / (1 + z2 / n)
    return (max(0.0, centre - half), min(1.0, centre + half))


def sign_test(wins: int, losses: int) -> float:
    """Exact two-sided McNemar p-value from the discordant pairs."""
    n = wins + losses
    if n == 0:
        return 1.0
    return min(1.0, 2 * sum(math.comb(n, i) for i in range(min(wins, losses) + 1)) / 2 ** n)
