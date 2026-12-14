"""End-to-end runs with a scripted model: what the controller does and says, from the worker's side."""
import json
import re

import fakes as F
from fakes import A, S

Q1, SUB1 = F.QUESTION, F.FIRST_SUB
INTERNAL = re.compile(r"\bo\d+\b|Search for|Try a different|\bsearch (for|the)\b", re.I)


def said(events):
    return F.notes(events) + F.refusals(events)


def test_a_stalled_worker_is_told_what_was_counted_and_nothing_more():
    res, ev, _ = F.run([[S(Q1)]] * 6, max_steps=8)
    assert res.outcome == "capped" and res.answer is None
    assert any("repeated earlier searches" in n for n in F.notes(ev))
    assert not any(INTERNAL.search(t) for t in said(ev))


def test_a_repeat_streak_fires_one_stall_even_when_every_lease_is_one_search():
    res, ev, _ = F.run([[S(Q1)]] * 8, max_steps=10)
    stalls = [e for e in ev if e["kind"] == "cglc_checkpoint" and "stall" in e["triggers"]]
    assert len(stalls) == 1 and stalls[0]["step"] == 4                  # the 2nd repeat in a row, then no more for this streak
    old = F.run([[S(Q1)]] * 8, max_steps=10, stall_across_checkpoints=False, tau_u=0.0)[1]
    assert not any("stall" in e["triggers"] for e in old if e["kind"] == "cglc_checkpoint" and e["step"] > 5)


def test_the_last_turn_offers_only_submit_answer():
    res, ev, fake = F.run([[S(Q1)], [S(SUB1)], [S("record label")]], max_steps=3)
    assert "No searches remain" in F.notes(ev)[-1]
    assert fake.requests[-1][0] == {"submit_answer"}


def test_everything_supported_and_grounded_is_released():
    res, ev, _ = F.run([[S(Q1)], [A(F.GOLD_ANSWER)]], F.judge_supported, 6)
    assert (res.outcome, res.answer, res.unverified) == ("submitted", F.GOLD_ANSWER, "")


def test_a_refused_answer_is_never_thrown_away():
    turns = [[S(Q1)], [S(Q1)], [S(Q1)], [A("X")], [S(SUB1)], [A("X")]]
    res, ev, _ = F.run(turns, F.judge_unseen, 6)
    assert (res.outcome, res.answer) == ("blocked", "X")
    assert res.unverified.startswith("NOT VERIFIED")
    assert any("Answer not accepted yet" in r and "check found no support" in r for r in F.refusals(ev))
    assert [e for e in ev if e["kind"] == "run_end"][-1]["unverified"] == res.unverified


def test_the_same_answer_on_the_same_evidence_is_not_refused_twice():
    res, ev, _ = F.run([[S(Q1)], [A("X")], [A("X")], [A("X")]], F.judge_supported, 10)
    assert (res.outcome, res.answer, res.steps) == ("blocked", "X", 3)
    assert "NOT VERIFIED" in F.refusals(ev)[-1]


def test_a_refused_worker_that_reads_more_and_answers_well_is_released():
    res, ev, _ = F.run([[S(Q1)], [A("X")], [S(SUB1)], [A(F.GOLD_ANSWER)]], F.judge_supported, 10)
    assert (res.outcome, res.answer) == ("submitted", F.GOLD_ANSWER) and len(F.refusals(ev)) == 1


def test_a_refusal_with_no_turn_left_to_repair_it_says_so_and_stops_the_run():
    res, ev, _ = F.run([[S(Q1)], [S(SUB1)], [S("record label")], [A("Y")], [A("Y")]], F.judge_unseen, 5)
    assert (res.outcome, res.answer) == ("blocked", "Y") and res.steps == 4
    assert "NOT VERIFIED" in F.refusals(ev)[-1]


def test_budget_tiers_say_how_many_turns_are_left_and_nothing_else():
    res, ev, _ = F.run([[S(Q1)], [S(SUB1)], [S("record label")], [S("performer label")]], max_steps=4)
    assert [n for n in F.notes(ev) if "Turns left, including this one" in n]
    assert not any(INTERNAL.search(t) for t in said(ev))


def test_when_every_item_is_supported_the_worker_is_told_so_without_being_told_what_to_do():
    res, ev, _ = F.run([[S(Q1)], [S(SUB1)], [S("record label")], [S("performer label")], [A("X")]],
                       F.judge_supported, 8)
    assert any("cover every required item" in n for n in F.notes(ev))
    assert not any(INTERNAL.search(t) for t in said(ev))


def test_the_baseline_arm_sends_exactly_the_worker_requests_and_no_notes():
    res, ev, fake = F.run([[S(Q1)], [A("X")]], arm="base", max_steps=6)
    assert (res.outcome, res.answer) == ("submitted", "X") and not F.notes(ev)
    assert len(fake.requests) == 2 and all(names == {"search", "submit_answer"} for names, _ in fake.requests)


def test_the_trace_records_the_retrieval_version_and_the_prompt():
    _, ev, _ = F.run([[S(Q1)], [A("X")]], arm="base", max_steps=6)
    start = [e for e in ev if e["kind"] == "run_start"][0]
    assert start["search"] == "pool-bm25-v1" and start["prompt_id"] and start["top_k"] == 5


def test_a_refusal_limit_passes_the_answer_on_marked_not_verified_and_stops_the_run():
    turns = [[S(Q1)], [A("X")], [S(SUB1)], [A("Y")], [A("Z")], [A("Z")]]
    res, ev, _ = F.run(turns, F.judge_unseen, 12, max_refusals=2)
    assert (res.outcome, res.answer) == ("blocked", "Y") and res.unverified.startswith("NOT VERIFIED")
    assert "2 answers did not pass" in F.refusals(ev)[-1] and len(F.refusals(ev)) == 2
    assert "REFUSAL_LIMIT" in [e for e in ev if e["kind"] == "cglc_checkpoint"][-1]["reasons"]


def test_without_a_refusal_limit_the_worker_may_keep_trying():
    turns = [[S(Q1)], [A("X")], [S(SUB1)], [A("Y")], [S("record label")], [A("W")]]
    res, ev, _ = F.run(turns, F.judge_unseen, 12)
    assert len(F.refusals(ev)) >= 3 and "answers did not pass" not in " ".join(F.refusals(ev))
    assert not any("REFUSAL_LIMIT" in e.get("reasons", []) for e in ev if e["kind"] == "cglc_checkpoint")


def test_a_model_written_contract_item_that_names_outside_facts_is_refused_once_then_accepted():
    bad = {"items": [{"text": "Who is Almost Made Ya by Zorblax?", "kind": "evidence", "depends_on": []},
                     {"text": "Which label is #1 on?", "kind": "evidence", "depends_on": [1]}], "answer_form": "a label"}
    good = {"items": [{"text": "Who performs Almost Made Ya?", "kind": "evidence", "depends_on": []},
                      {"text": "Which label is #1 signed to?", "kind": "evidence", "depends_on": [1]}], "answer_form": "a label"}
    replies = iter([bad, good])
    res, ev, fake = F.run([[S(Q1)], [A("X")]], F.judge_unseen, 6, contract=None, extractor=lambda m: next(replies))
    start = [e for e in ev if e["kind"] == "cglc_start"][0]
    assert start["contract"]["source"] == "extracted" and len(start["contract_refused_replies"]) == 1
    assert "Zorblax" in start["contract_refused_replies"][0]
    assert sum("write_contract" in names for names, _ in fake.requests) == 2
    worker_calls = [msgs for names, msgs in fake.requests if names & {"search", "submit_answer"}
                    and not names & {"report_checkpoint", "write_contract"}]
    assert worker_calls and "Zorblax" not in json.dumps(worker_calls)       # the refusal text goes to the writer only


def test_the_contract_guard_can_be_switched_off():
    bad = {"items": [{"text": "Who is Almost Made Ya by Zorblax?", "kind": "evidence", "depends_on": []}], "answer_form": "x"}
    res, ev, fake = F.run([[S(Q1)], [A("X")]], F.judge_unseen, 6, contract=None, extractor=lambda m: bad,
                          contract_guard=False)
    start = [e for e in ev if e["kind"] == "cglc_start"][0]
    assert start["contract"]["source"] == "extracted" and "contract_refused_replies" not in start


def _judge_requests(fake):
    """(system text, tool, packet) of every judge call the fake model received."""
    return [(msgs[0]["content"], names, msgs[1]["content"]) for names, msgs in fake.requests
            if "report_checkpoint" in names]


def test_the_backward_check_is_off_by_default_and_changes_no_judge_request():
    import checkpoint
    _, _, fake = F.run([[S(Q1)]] * 4 + [[A(F.GOLD_ANSWER)]], F.judge_supported, 8)
    calls = _judge_requests(fake)
    assert calls and all(system == checkpoint.SYSTEM for system, _, _ in calls)


def test_the_backward_check_applies_only_to_the_answer_time_judge_call():
    import checkpoint
    _, _, fake = F.run([[S(Q1)]] * 4 + [[A(F.GOLD_ANSWER)]], F.judge_supported, 8, backward_check=True)
    calls = _judge_requests(fake)
    midrun = [system for system, _, packet in calls if "DRAFT ANSWER" not in packet]
    answer_time = [system for system, _, packet in calls if "DRAFT ANSWER" in packet]
    assert midrun and all(system == checkpoint.SYSTEM for system in midrun)       # unchanged, so its cache holds
    assert answer_time and all(system == checkpoint.SYSTEM + checkpoint.DRAFT_RULES for system in answer_time)


def test_the_backward_check_leaves_the_report_fields_the_code_reads_unchanged():
    import checkpoint
    old = checkpoint.TOOL["function"]["parameters"]
    new = checkpoint.TOOL_DRAFT["function"]["parameters"]
    old_item, new_item = old["properties"]["items"]["items"], new["properties"]["items"]["items"]
    assert new["required"] == old["required"] and new_item["required"] == old_item["required"]
    assert set(new["properties"]) == set(old["properties"]) | {"chain"}
    assert set(new_item["properties"]) == set(old_item["properties"]) and new_item["properties"] == {
        k: old_item["properties"][k] for k in new_item["properties"]}
    keys = list(new_item["properties"])
    assert list(new["properties"])[0] == "chain" and keys.index("quote") < keys.index("status")
    assert "chain" not in old["properties"]            # the mid-run schema is untouched


def test_a_report_with_a_chain_field_is_read_like_any_other():
    def judge(packet):
        rep = F.judge_supported(packet)
        return {**rep, "chain": "draft <- [id=1] states the label for the duo <- item o1"} if "DRAFT ANSWER" in packet else rep
    res, _, _ = F.run([[S(Q1)], [A(F.GOLD_ANSWER)]], judge, 6, backward_check=True)
    assert (res.outcome, res.answer, res.unverified) == ("submitted", F.GOLD_ANSWER, "")


def test_a_list_answer_must_be_made_of_verified_values_and_include_the_final_one():
    import cglc as C
    from contract import from_texts
    from ledger import Ledger
    c = C.CGLC(None, contract=from_texts("Who were the mayors?", ["First mayor?", "Second mayor?"], source="benchmark"))
    c.ledger = Ledger(c.contract)
    for oid, name in (("o1", "Henry O. Fairbanks"), ("o2", "Thomas P. Koch")):
        c.ledger.entries[oid].status, c.ledger.entries[oid].value = "SUPPORTED", name
    ok = c._says_verified
    assert ok("Thomas P. Koch") and ok("Henry O. Fairbanks and Thomas P. Koch") and ok("Henry O. Fairbanks, Thomas P. Koch")
    assert not ok("Thomas P. Koch, wrong Name")                        # a part no item states
    assert not ok("Henry O. Fairbanks and Henry O. Fairbanks")         # the final item's value is missing
    c.ledger.entries["o2"].status = "PARTIAL"
    assert not ok("Thomas P. Koch")


def test_a_mid_run_check_with_no_new_paragraph_reuses_the_last_report_and_an_answer_check_never_does():
    res, ev, fake = F.run([[S(Q1)]] * 4 + [[A(F.GOLD_ANSWER)]], F.judge_unseen, 8)
    skips = [e for e in ev if e["kind"] == "cglc_judge_skipped"]
    checks = [e for e in ev if e["kind"] == "cglc_checkpoint"]
    judge_calls = len(_judge_requests(fake))
    assert skips and judge_calls == sum(e["judge"]["calls"] for e in checks if "judge" in e)   # a skipped check made no model call
    assert all(e["saved"]["calls"] == 1 and e["saved"]["prompt"] == 10 for e in skips)
    skipped = {e["checkpoint"] for e in skips}
    assert all(e["draft"] is None and e["judge"]["calls"] == 0 for e in checks if e["checkpoint"] in skipped)
    drafts = [e for e in checks if e["draft"] is not None]
    assert drafts[0]["judge"]["calls"] == 1 and not {e["checkpoint"] for e in drafts} & skipped   # an answer check is never skipped
    assert checks[-1]["cost"]["calls"] == judge_calls


def test_a_mid_run_check_that_read_a_new_paragraph_asks_the_judge():
    _, ev, _ = F.run([[S(Q1)], [S("Ali & Gipp signed label")], [S("Derrty Entertainment founded")], [S("Nelly debut album")]], F.judge_unseen, 8)
    steps_with_new = [e for e in ev if e["kind"] == "cglc_checkpoint" and e["judge"]["calls"] == 1]
    assert len(steps_with_new) >= 2
