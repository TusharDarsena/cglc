"""Failure injection: a bad judge, a rejected request and a confused worker must degrade safely, never crash a
question and never let an answer through as verified on a guess."""
import json

import pytest

import fakes as F
from fakes import A, S
from llm import LLMError

Q1 = F.QUESTION


def garbage(packet):
    return {"items": "not a list", "direction_productive": "maybe"}


@pytest.mark.parametrize("judge", [lambda p: None, garbage], ids=["no report", "garbage report"])
def test_a_judge_that_gives_no_usable_report_never_verifies_an_answer(judge):
    res, ev, _ = F.run([[S(Q1)], [A("X")], [A("X")]], judge, 6)
    assert res.outcome == "blocked" and res.answer == "X" and res.unverified.startswith("NOT VERIFIED")


def test_a_request_the_server_rejects_is_an_unusable_report_not_a_lost_run():
    res, ev, _ = F.run([[S(Q1)], [A("X")], [A("X")]], lambda p: LLMError("context too long", 400), 6)
    assert res.outcome == "blocked" and res.answer == "X"
    assert "evidence check could not be completed" in res.unverified


@pytest.mark.parametrize("status", [401, 429, 500, None])
def test_a_key_or_network_problem_still_raises_so_the_runner_can_handle_the_key(status):
    with pytest.raises(LLMError):
        F.run([[S(Q1)], [A("X")]], lambda p: LLMError("boom", status), 6)


def test_a_rejected_contract_request_falls_back_to_a_one_item_contract():
    res, ev, _ = F.run([[S(Q1)], [A("X")]], F.judge_unseen, 6, contract=None,
                       extractor=lambda m: LLMError("too long", 400))
    start = [e for e in ev if e["kind"] == "cglc_start"][0]
    assert start["contract"]["source"] == "fallback" and len(start["contract"]["items"]) == 1
    assert any(e["kind"] == "cglc_contract_fallback" for e in ev)


def test_an_extracted_contract_is_used_and_logged():
    good = {"items": [{"text": "Who performs Almost Made Ya?", "kind": "evidence", "depends_on": []},
                      {"text": "Which record label is #1 signed to?", "kind": "evidence", "depends_on": [1]}],
            "answer_form": "a company name"}
    res, ev, _ = F.run([[S(Q1)], [A("X")]], F.judge_unseen, 6, contract=None, extractor=lambda m: good)
    start = [e for e in ev if e["kind"] == "cglc_start"][0]
    assert start["contract"]["source"] == "extracted" and len(start["contract"]["items"]) == 2


def test_a_worker_reply_with_no_tool_call_costs_a_turn_and_is_reminded():
    res, ev, fake = F.run([[], [S(Q1)], [A("X")]], arm="base", max_steps=6)
    assert res.invalid_turns == 1 and res.outcome == "submitted"
    assert any(m["content"].startswith("No tool was called") for _, msgs in fake.requests for m in msgs
               if m["role"] == "user")


def test_unknown_tools_and_empty_arguments_are_reported_to_the_worker_not_raised():
    res, ev, _ = F.run([[("browse", {"url": "x"}), ("search", {"query": ""})], [A("X")]], arm="base", max_steps=6)
    assert res.outcome == "submitted" and sum(e["kind"] == "tool_error" for e in ev) == 2


def test_a_huge_paragraph_does_not_break_the_run():
    from task import Paragraph, Task
    big = Task("big", Q1, (Paragraph(0, "Almost Made Ya", "Almost Made Ya record label performer " + "word " * 50000),))
    res, ev, _ = F.run([[S(Q1)], [A("X")], [A("X")]], F.judge_supported, 6, task=big)
    assert res.outcome in ("blocked", "submitted") and res.answer == "X"
