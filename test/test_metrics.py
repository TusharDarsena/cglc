import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from metrics import load_runs, run_metrics, wilson  # noqa: E402
from musique import Gold  # noqa: E402
from tracelog import Trace  # noqa: E402

GOLD = Gold("2hop__1_2", 2, "Paris", ("The Paris",), (10, 11), ())


def run(searches, outcome="submitted", answer="Paris", steps=None, invalid=0):
    """searches: [(step, [idx, ...])]"""
    steps = steps if steps is not None else (max(s for s, _ in searches) + 1 if searches else 1)
    return {"model": "m", "searches": [(s, "q", i) for s, i in searches],
            "end": {"outcome": outcome, "answer": answer, "steps": steps, "searches": len(searches),
                    "invalid_turns": invalid, "prompt_tokens": 100, "completion_tokens": 10}}


def m(r, gold=GOLD):
    return run_metrics(gold.id, r, gold)


def test_efficient_run_has_no_waste_and_is_neither_premature_nor_over():
    x = m(run([(1, [10]), (2, [11])]))            # all gold at step 2, submit at step 3
    assert (x.gold_step, x.waste, x.premature, x.over_executed) == (2, 0, False, False)
    assert x.em and x.f1 == 1.0


def test_extra_steps_after_gold_found_are_waste_and_two_make_it_over_execution():
    one = m(run([(1, [10, 11])], steps=3))        # earliest finish is step 2, used 3
    assert (one.waste, one.over_executed) == (1, False)
    two = m(run([(1, [10, 11])], steps=4))
    assert (two.waste, two.over_executed) == (2, True)


def test_gold_is_cumulative_across_searches_and_order_does_not_matter():
    assert m(run([(1, [11]), (2, [12]), (3, [10])])).gold_step == 3


def test_submitting_without_all_gold_is_premature_and_correct_answers_there_are_memorised():
    wrong = m(run([(1, [10])], answer="Rome"))
    assert (wrong.premature, wrong.gold_step, wrong.memorized, wrong.over_executed) == (True, None, False, False)
    lucky = m(run([(1, [10])], answer="paris"))
    assert lucky.premature and lucky.memorized


def test_capped_run_with_gold_found_counts_as_over_executed_and_has_no_answer():
    x = m(run([(2, [10, 11])], outcome="capped", answer=None, steps=8))
    assert (x.over_executed, x.waste, x.premature, x.em, x.f1) == (True, 5, False, False, 0.0)


def test_capped_run_that_never_found_gold_is_neither_premature_nor_over_executed():
    x = m(run([(1, [12]), (2, [12])], outcome="capped", answer=None, steps=8))
    assert (x.premature, x.over_executed, x.gold_step) == (False, False, None)


def test_parallel_search_and_submit_in_one_step_cannot_produce_negative_waste():
    x = m(run([(2, [10, 11])], steps=2))
    assert (x.gold_step, x.waste) == (2, 0)


def test_alias_counts_for_exact_match():
    assert m(run([(1, [10, 11])], answer="The Paris")).em


def test_error_and_unfinished_runs_are_excluded():
    assert m({"model": "m", "searches": [], "end": {"outcome": "error", "steps": 1}}) is None
    assert m({"model": "m", "searches": [], "end": None}) is None


def test_load_runs_reads_a_real_trace_and_latest_duplicate_run_wins(tmp_path):
    p = tmp_path / "t.jsonl"
    with Trace(p) as t:
        t.event("run_start", task="a", model="M1")
        t.event("search", task="a", step=1, query="old", hits=[{"idx": 10, "score": 1.0}])
        t.event("run_end", task="a", outcome="capped", answer=None, steps=8, searches=1,
                invalid_turns=0, prompt_tokens=1, completion_tokens=1)
        t.event("run_start", task="a", model="M2")        # same task run again in the same file
        t.event("search", task="a", step=1, query="new", hits=[{"idx": 11, "score": 1.0}])
        t.event("run_end", task="a", outcome="submitted", answer="x", steps=2, searches=1,
                invalid_turns=0, prompt_tokens=1, completion_tokens=1)
    runs = load_runs(p)
    assert runs["a"]["model"] == "M2"
    assert runs["a"]["searches"] == [(1, "new", [11])] and runs["a"]["end"]["outcome"] == "submitted"


def test_wilson_matches_known_values_and_stays_in_bounds():
    lo, hi = wilson(5, 10)
    assert (lo, hi) == (pytest.approx(0.2366, abs=1e-3), pytest.approx(0.7634, abs=1e-3))
    lo, hi = wilson(0, 10)
    assert lo == 0.0 and hi == pytest.approx(0.2775, abs=1e-3)
    assert wilson(0, 0) == (0.0, 0.0)
    assert wilson(10, 10)[1] == 1.0
