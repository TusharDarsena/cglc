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
from signals import StallConfig, stall_step
from task import Gold
from tracelog import read_trace
from worker import OUTCOMES

OVER_WASTE = 2

# ---------------------------------------------------------------------------------------------------------------
# Definitions of the doc 11.2 measures that the doc names but does not define. They are fixed here, before any run is
# scored, so a result cannot shape its own yardstick (doc 14.5). Gold is used to score, never by the controller.
#   repair turns            answers the controller refused (each cost the worker a turn it then had to make up)
#   first usable step       the step of the first proposed answer that was right (the user's "time to a usable answer")
#   unnecessary checkpoint  a mid-run checkpoint that used the judge, raised no item's status, resolved no conflict,
#                           and changed nothing the controller had to act on: the decision was CONTINUE or REDIRECT (not
#                           a nudge to finalize) and no stall or blocker fired it. (It does not depend on what the worker
#                           was told, so arms that tell the worker more or less are counted the same way. A status that
#                           fell, or a conflict that appeared, is not counted as a change: only rises are measured.)
#   wrong redirect          REDIRECT issued although the searches since the previous checkpoint had just read a
#                           gold document the worker had not read before (the direction was producing)
#   redirect recovered      after a REDIRECT, the next checkpoint that measured progress showed an item rise in status
#                           or a conflict resolved
#   missed stall            a structural stall (this run's own thresholds) with no checkpoint of any kind at the stall's
#                           step or the next one, in a run that has a controller and a later turn to act in
#   persistence             searches made after the first stall (default thresholds) until the next first-time read of
#                           a gold document, or the end of the run
#   contradictions          conflicts the ledger raised, and how many were later cleared (flag false -> true -> false)
#   coverage                share of contract items SUPPORTED at the last checkpoint
#   receipt precision       share of the documents behind the last checkpoint's receipts that are gold documents
#   receipt recall          share of gold documents that stand behind at least one receipt
# ---------------------------------------------------------------------------------------------------------------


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
    controller_cost: dict | None = None    # CGLC only: cumulative controller model calls, tokens and latency
    checkpoints: list[dict] = field(default_factory=list)    # CGLC only: step, triggers, decision per checkpoint
    judge_skips: list[dict] = field(default_factory=list)    # CGLC only: mid-run checks that reused the last judge report (tokens saved)
    code: str | None = None                # hash of the code that made the run (tracelog.code_version)
    config: dict | None = None             # CGLC only: the policy.Config the run used
    contract_source: str | None = None     # CGLC only: benchmark, extracted, fallback, benchmark-vague, ...
    latency: list[tuple[bool, float]] = field(default_factory=list)       # (cached, seconds) per worker model call
    drafts: list[tuple[int, str, bool]] = field(default_factory=list)     # (step, answer, accepted): every answer proposed
    final_ledger: dict | None = None       # CGLC and post-check: {item: {"status", "value"}} at the last judge report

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
    # --- cost, worker and controller apart (doc 1.2, 11.2). Latency is server time per call; a cached reply
    # carries the time it took when it was first made, and the rate limiter's waiting is not in it.
    worker_latency: float = 0.0
    ctrl_calls: int = 0
    ctrl_prompt: int = 0
    ctrl_completion: int = 0
    ctrl_latency: float = 0.0
    # --- user time (see the definitions at the top of this file)
    repair_turns: int = 0
    first_usable_step: int | None = None
    # --- controller quality; all zero or None for a run with no controller
    controlled: bool = False
    midrun_checkpoints: int = 0
    unnecessary_checkpoints: int = 0
    redirects: int = 0
    redirects_recovered: int = 0
    redirects_wrong: int = 0
    missed_stall: bool = False
    persistence: int = 0
    contradictions_seen: int = 0
    contradictions_cleared: int = 0
    coverage: float | None = None
    receipt_precision: float | None = None
    receipt_recall: float | None = None

    @property
    def ctrl_tokens(self) -> int:
        return self.ctrl_prompt + self.ctrl_completion

    @property
    def tokens(self) -> int:
        """Everything the run paid for, worker and controller."""
        return self.prompt_tokens + self.completion_tokens + self.ctrl_tokens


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
                             e.get("top_k"), e.get("salt"), e.get("prompt_id"), e.get("search"),
                             code=e.get("code"))
        elif (run := runs.get(task)) is None:
            continue
        elif kind == "search":
            run.searches.append(Search(e["step"], e["query"], tuple(h["idx"] for h in e["hits"]),
                                       tuple(h.get("doc", h["idx"]) for h in e["hits"])))
        elif kind == "model_call":
            run.finish_reasons.append(e.get("finish_reason"))
            run.latency.append((bool(e.get("cached")), float(e.get("latency_s") or 0.0)))
        elif kind == "submit":
            run.drafts.append((e.get("step", 0), e.get("answer") or "", True))
        elif kind == "answer_rejected":
            run.drafts.append((e.get("step", 0), e.get("answer") or "", False))
        elif kind == "run_end":
            run.end = e
        elif kind == "postcheck":            # 08_postcheck.py: one judge call after a forced run
            run.controller_cost = e.get("cost") or {"calls": 0, "prompt": 0, "completion": 0, "latency_s": 0.0}
            run.final_ledger = e.get("ledger") or run.final_ledger
            run.contract_source = (e.get("contract") or {}).get("source")
        elif kind == "cglc_judge_skipped":
            run.judge_skips.append(e.get("saved") or {})
        elif kind in ("cglc_start", "cglc_checkpoint"):
            run.controller_cost = e.get("cost") or run.controller_cost
            if kind == "cglc_start":
                run.config = e.get("config")
                run.contract_source = (e.get("contract") or {}).get("source")
            else:
                run.final_ledger = e.get("ledger") or run.final_ledger
                run.checkpoints.append({"step": e.get("step"), "triggers": e.get("triggers") or [],
                                        "decision": e.get("decision"), "reasons": e.get("reasons") or [],
                                        "draft": e.get("draft"), "reused": e.get("reused") or e.get("reused_judgment"),
                                        "says": e.get("says") or [],
                                        # what the judge and the policy found; None where a short audit line has none
                                        "eff_support": e.get("eff_support"), "eff_contradiction": e.get("eff_contradiction"),
                                        "confidence": e.get("confidence"), "productive": e.get("productive"),
                                        "stalled": e.get("stalled"), "alternative": e.get("alternative"),
                                        "scores": e.get("scores"), "lease": e.get("lease"),
                                        "ledger": e.get("ledger"), "receipts": e.get("receipts"),
                                        "judge_calls": (e.get("judge") or {}).get("calls")})
    return runs


def _first_gold_steps(run: Run, need: set) -> dict:
    """{gold document: step of the first search that returned it}."""
    first: dict = {}
    for s in run.searches:
        for d in (s.docs or s.ids):
            if d in need and d not in first:
                first[d] = s.step
    return first


def _persistence(run: Run, need: set, stalled_at: int | None) -> int:
    """Searches made after the first stall until one reads a gold document for the first time (or the run ends)."""
    if stalled_at is None:
        return 0
    seen: set = set()
    n = 0
    for s in run.searches:
        docs = {d for d in (s.docs or s.ids) if d in need}
        new, seen = docs - seen, seen | docs
        if s.step > stalled_at:
            if new:
                break
            n += 1
    return n


def _own_stall_config(run: Run) -> StallConfig:
    c = run.config or {}
    return StallConfig(c.get("tau_j", 0.5), c.get("tau_u", 0.0), c.get("patience", 2), c.get("window") or None)


def controller_quality(run: Run, gold: Gold) -> dict:
    """The controller measures defined at the top of this file, for one run. A run with no controller gives zeros."""
    cps, need = run.checkpoints, set(gold.supporting_idx)
    if run.controller_cost is None:
        return {}
    first = _first_gold_steps(run, need)
    gain = lambda lo, hi: any(lo <= st < hi for st in first.values())     # noqa: E731  a gold document first read in [lo, hi)

    mid = [(i, c) for i, c in enumerate(cps) if c["draft"] is None]
    quiet = lambda c: (c["decision"] == "JUDGE_FAILED"                              # noqa: E731
                       or (c["eff_support"] is not None and not c["eff_support"] and not c["eff_contradiction"]
                           and c["judge_calls"] != 0                                # a check with no paragraph read used no judge
                           and c["decision"] in ("CONTINUE", "REDIRECT") and "READY_NO_CANDIDATE" not in c["reasons"]
                           and not {"stall", "blocker"} & set(c["triggers"])))
    redirects = recovered = wrong = 0
    for i, c in enumerate(cps):
        if c["decision"] != "REDIRECT":
            continue
        redirects += 1
        wrong += gain(cps[i - 1]["step"] if i else 0, c["step"])
        later = next((x for x in cps[i + 1:] if x["eff_support"] is not None), None)
        recovered += bool(later and ((later["eff_support"] or 0) > 0 or (later["eff_contradiction"] or 0) > 0))

    ss = stall_step(run.searches, _own_stall_config(run))
    steps = run.end["steps"] if run.end else 0
    missed = ss is not None and ss < steps and not any(c["step"] in (ss, ss + 1) for c in cps)

    seen_c = cleared_c = 0
    flags: dict = {}
    for c in cps:
        for oid, st in (c["ledger"] or {}).items():
            now, was = bool(st.get("contradiction")), flags.get(oid, False)
            seen_c += now and not was
            cleared_c += was and not now
            flags[oid] = now
    led = next((c["ledger"] for c in reversed(cps) if c["ledger"]), None)
    coverage = sum(st.get("status") == "SUPPORTED" for st in led.values()) / len(led) if led else None

    doc_of = {i: d for s in run.searches for i, d in zip(s.ids, s.docs or s.ids)}
    receipts = next((c["receipts"] for c in reversed(cps) if c["receipts"] is not None), None)
    behind = {doc_of[r["paragraph"]] for r in receipts or [] if r.get("paragraph") in doc_of}
    return {"controlled": True, "midrun_checkpoints": len(mid),
            "unnecessary_checkpoints": sum(quiet(c) for _, c in mid),
            "redirects": redirects, "redirects_recovered": recovered, "redirects_wrong": wrong,
            "missed_stall": missed, "contradictions_seen": seen_c, "contradictions_cleared": cleared_c,
            "coverage": coverage,
            "receipt_precision": len(behind & need) / len(behind) if behind else None,
            "receipt_recall": len(behind & need) / len(need) if need and receipts is not None else None}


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
    cost = run.controller_cost or {}
    usable = next((step for step, answer, _ in sorted(run.drafts, key=lambda d: d[0])
                   if is_right(grades, run.task_id, answer, gold)), None)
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
        worker_latency=sum(sec for _, sec in run.latency),
        ctrl_calls=int(cost.get("calls") or 0),
        ctrl_prompt=int(cost.get("prompt") or 0),
        ctrl_completion=int(cost.get("completion") or 0),
        ctrl_latency=float(cost.get("latency_s") or 0.0),
        repair_turns=sum(1 for _, _, accepted in run.drafts if not accepted),
        first_usable_step=usable,
        persistence=_persistence(run, need, stall_step(run.searches)),
        **controller_quality(run, gold),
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
