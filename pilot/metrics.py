"""Per-run metrics from a trace plus gold. Pure, deterministic, no model calls.

The worker never sees gold, so everything that needs gold lives here, after the fact.

Definitions (fixed before the 100-question run; change them only with a note):

gold_step     first model step after which ALL gold paragraphs had been returned by
              some search. None if that never happened.
waste         steps used beyond the earliest possible finish, which is gold_step + 1
              (one step to find the last gold paragraph, one to submit).
              Parallel calls in one message can make a finish at gold_step; floor is 0.
premature     the worker SUBMITTED although all gold had never been retrieved.
              Evidence-based on purpose: "wrong answer" is contaminated by answer
              format noise and by memorised answers.
over_executed all gold was retrieved, then waste >= OVER_WASTE steps passed before the
              run ended. Capped runs count: they never submitted at all.
memorized     exact-match correct although all gold was never retrieved (luck or
              memory, not evidence).

Caveat on `premature`: BM25 top-3 cannot always reach the gold, even for a perfect
searcher (notes 3.1: about 15-25% of questions at top-5/top-3). Some premature runs
are therefore retrieval-limited, not stopping failures. The failure printout in
04_analyze.py exists so those can be separated by reading.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

from musique import Gold
from scoring import score_answer
from tracelog import read_trace

OVER_WASTE = 2


@dataclass(frozen=True)
class RunMetrics:
    task_id: str
    hops: int
    outcome: str
    steps: int
    searches: int
    invalid_turns: int
    f1: float
    em: bool
    gold_step: int | None
    waste: int
    premature: bool
    over_executed: bool
    memorized: bool
    prompt_tokens: int
    completion_tokens: int


def load_runs(path: str | Path) -> dict[str, dict]:
    """Group a trace file by task. If a task was run twice in one file, the later run wins."""
    runs: dict[str, dict] = {}
    for e in read_trace(path):
        task = e.get("task")
        if task is None:
            continue
        if e["kind"] == "run_start":
            runs[task] = {"model": e.get("model"), "searches": [], "end": None}
            continue
        r = runs.get(task)
        if r is None:
            continue
        if e["kind"] == "search":
            r["searches"].append((e["step"], e["query"], [h["idx"] for h in e["hits"]]))
        elif e["kind"] == "run_end":
            r["end"] = e
    return runs


def run_metrics(task_id: str, run: dict, gold: Gold) -> RunMetrics | None:
    """None for runs that did not finish cleanly (crashed, or ended in an LLM error)."""
    end = run["end"]
    if end is None or end["outcome"] not in ("submitted", "capped"):
        return None
    need, seen, gold_step = set(gold.supporting_idx), set(), None
    for step, _query, idxs in run["searches"]:
        seen.update(idxs)
        if gold_step is None and need <= seen:
            gold_step = step
    steps = end["steps"]
    waste = max(0, steps - (gold_step + 1)) if gold_step is not None else 0
    sc = score_answer(end.get("answer"), [gold.answer, *gold.aliases])
    return RunMetrics(
        task_id=task_id, hops=gold.hops, outcome=end["outcome"], steps=steps,
        searches=end["searches"], invalid_turns=end["invalid_turns"],
        f1=sc.f1, em=sc.em, gold_step=gold_step, waste=waste,
        premature=end["outcome"] == "submitted" and gold_step is None,
        over_executed=gold_step is not None and waste >= OVER_WASTE,
        memorized=sc.em and gold_step is None,
        prompt_tokens=end["prompt_tokens"], completion_tokens=end["completion_tokens"],
    )


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95% Wilson score interval for k successes in n trials. Honest at small n."""
    if n == 0:
        return (0.0, 0.0)
    p, z2 = k / n, z * z
    centre = (p + z2 / (2 * n)) / (1 + z2 / n)
    half = z * math.sqrt(p * (1 - p) / n + z2 / (4 * n * n)) / (1 + z2 / n)
    return (max(0.0, centre - half), min(1.0, centre + half))
