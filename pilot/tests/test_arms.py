"""The reference arms (closed, prompted), the prompt hook, and the rule that the baseline sends what it always sent."""
import json

import fakes as F
from fakes import A, S
from worker import PROMPT_ID, SYSTEM, TOOLS, prompt_id_of
from arms import Prompted


def system_of(fake):
    return fake.requests[0][1][0]["content"]


def test_the_baseline_sends_the_original_prompt_and_tools_and_no_suffix_id():
    res, ev, fake = F.run([[S(F.QUESTION)], [A("X")]], arm="base", max_steps=6)
    assert system_of(fake) == SYSTEM
    start = [e for e in ev if e["kind"] == "run_start"][0]
    assert start["prompt_id"] == PROMPT_ID and "prompt_suffix_id" not in start
    assert fake.requests[0][0] == {t["function"]["name"] for t in TOOLS}


def test_prompted_adds_its_text_after_the_original_prompt_and_logs_both_ids():
    res, ev, fake = F.run([[S(F.QUESTION)], [A("X")]], arm="prompted", max_steps=6)
    assert system_of(fake) == SYSTEM + Prompted.system_suffix
    start = [e for e in ev if e["kind"] == "run_start"][0]
    assert start["prompt_id"] == PROMPT_ID                       # so it can be compared with the other arms
    assert start["prompt_suffix_id"] == prompt_id_of(Prompted.system_suffix)
    assert (res.outcome, res.answer) == ("submitted", "X")


def test_prompted_is_forced_plus_a_prompt_and_nothing_more():
    res, ev, fake = F.run([[S(F.QUESTION)]] * 4, arm="prompted", max_steps=4)
    assert fake.requests[-1][0] == {"submit_answer"}              # the same last turn as `forced`
    assert [n for n in F.notes(ev)] == ["No searches remain. Call submit_answer with your best answer now."]
    suffix = Prompted.system_suffix.lower()
    assert "turn" not in suffix and "check" in suffix and "controller" not in suffix


def test_no_arm_prompt_names_a_checker_or_holds_an_answer():
    assert F.GOLD_ANSWER.lower() not in Prompted.system_suffix.lower()


def test_closed_book_offers_only_submit_answer_and_says_why():
    res, ev, fake = F.run([[A("X")]], arm="closed", max_steps=6)
    assert (res.outcome, res.answer, res.searches, res.steps) == ("submitted", "X", 0, 1)
    assert fake.requests[0][0] == {"submit_answer"}
    assert F.notes(ev) == ["No search is available for this question. Call submit_answer with your best answer."]
    assert not res.forced


def test_closed_book_gives_up_after_three_replies_without_an_answer():
    res, ev, fake = F.run([[]] * 6, arm="closed", max_steps=20)
    assert (res.outcome, res.answer, res.steps) == ("blocked", None, 3) and len(fake.requests) == 3


def test_a_closed_book_run_is_counted_by_the_analysis(tmp_path):
    from metrics import load_runs, run_metrics
    from task import Gold
    for answers, expect in (([[A(F.GOLD_ANSWER)]], True), ([[]] * 3, False)):
        _, ev, _ = F.run(answers, arm="closed", max_steps=20)
        path = tmp_path / f"{expect}.jsonl"
        path.write_text("".join(json.dumps(e) + "\n" for e in ev), encoding="utf-8")
        m = run_metrics(load_runs(path)["t1"], Gold("t1", 2, F.GOLD_ANSWER, (), (), ()))
        assert m is not None and m.em is expect
