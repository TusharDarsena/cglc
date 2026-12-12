"""Traces -> runs -> per-run metrics. Pure and deterministic, no model calls.

This is the only module that knows the trace format, and (with scoring) the only
place gold meets a run.

Definitions:

gold_step     first model step after which ALL gold paragraphs had been returned by
              some search the worker could read (a search in the final turn is never
              read, so it does not count). None if that never happened.
waste         steps beyond the earliest possible finish, gold_step + 1. Floor 0.
premature     the worker CHOSE to submit although all gold had never been retrieved.
              Forced answers are excluded: the worker did not choose to stop.
over_executed all gold was retrieved, then waste >= OVER_WASTE steps passed.
memorized     exact-match correct although all gold was never retrieved.
truncated     model calls cut off by the output limit (finish_reason "length").
released      the run's answer was accepted (outcome "submitted").
unverified    the run delivered an answer that was NOT verified (outcome "blocked" with an answer): a
              refused answer that was passed on, or one accepted without a working check.
              `answer`, `em`, `f1` and `contains` describe whatever answer the run ended with, released or
              not; reports that mean "released" must also test `released`.

Caveat on `premature`: BM25 top-k cannot always reach the gold, so some premature
runs are retrieval-limited. `04_analyze.py --diagnose` separates them.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

from musique import Gold
from scoring import score_answer
from signals import stall_step
from tracelog import read_trace
from worker import OUTCOMES

OVER_WASTE = 2


class Search(NamedTuple):
    step: int
    query: str
    ids: tuple[int, ...]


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
                             e.get("top_k"), e.get("salt"), e.get("prompt_id"))
        elif (run := runs.get(task)) is None:
            continue
        elif kind == "search":
            run.searches.append(Search(e["step"], e["query"], tuple(h["idx"] for h in e["hits"])))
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


def run_metrics(run: Run, gold: Gold) -> RunMetrics | None:
    """None for runs that did not finish cleanly (crashed, or ended in an LLM error)."""
    if not run.finished:
        return None
    end, need, seen, gold_step = run.end, set(gold.supporting_idx), set(), None
    for s in run.read_searches():
        seen.update(s.ids)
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
        gold_step=gold_step, stall_step=stall_step(run.searches), waste=waste,
        premature=end["outcome"] == "submitted" and not forced and gold_step is None,
        over_executed=gold_step is not None and waste >= OVER_WASTE,
        memorized=score.em and gold_step is None,
        prompt_tokens=end["prompt_tokens"], completion_tokens=end["completion_tokens"],
    )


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
