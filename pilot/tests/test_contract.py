"""Contracts: building, the no-answer check, reading what the model writes, and the extraction calls."""
from pathlib import Path

import pytest

import fakes as F
from contract import (ContractError, _parse_extraction, check_no_answers, extract_contract, from_texts,
                      outside_facts, toks, known_words)
from llm import LLMError
from task import load_jsonl


# --------------------------------------------------------------- building
def test_hash_markers_become_dependencies_in_order_without_duplicates():
    c = from_texts("goal", ["A >> b", "#1 >> c", "#1 and #2 >> d"], source="benchmark")
    assert [o.depends for o in c.obligations] == [(), ("o1",), ("o1", "o2")]
    assert c.final.id == "o3" and c.source == "benchmark"


@pytest.mark.parametrize("texts, kinds", [
    ([], None),
    (["a", "  "], None),
    (["a", "b"], ["evidence", "guess"]),
    (["#2 >> x", "y"], None),                 # depends on a later item
    (["#1 >> x"], None),                      # depends on itself
])
def test_a_contract_that_cannot_be_followed_is_refused(texts, kinds):
    with pytest.raises(ContractError):
        from_texts("g", texts, source="extracted", kinds=kinds)


def test_the_contract_id_changes_with_the_items_not_with_the_source():
    a = from_texts("g", ["x", "y"], source="benchmark")
    assert a.contract_id == from_texts("g", ["x", "y"], source="extracted").contract_id
    assert a.contract_id != from_texts("g", ["x", "z"], source="benchmark").contract_id


# --------------------------------------------------------------- the no-answer check
def test_an_answer_inside_an_item_is_found_as_a_whole_word_only():
    c = from_texts("g", ["Who signed Nelly?", "Where is Derrty Entertainment based?", "#1 >> year"], source="benchmark")
    assert check_no_answers(c, ["Derrty Entertainment"]) == ["o2"]
    assert check_no_answers(c, ["Derrty"]) == ["o2"]
    assert check_no_answers(c, ["Derr"]) == []          # a piece of a word is not the word
    assert check_no_answers(c, ["1"]) == []             # '#1' is a pointer, not the number 1
    assert check_no_answers(c, ["", "  "]) == []


def test_numbers_in_items_match_however_they_are_written():
    c = from_texts("g", ["Which team won in 1,200 games?"], source="benchmark")
    assert check_no_answers(c, ["1200"]) == ["o1"]
    assert toks("506,000 and 3.5 and -5") == ["506000", "and", "3.5", "and", "-5"]


PILOT = Path(__file__).resolve().parent.parent / "data" / "musique_dev_100.jsonl"


def smoke():
    import importlib.util
    spec = importlib.util.spec_from_file_location("smoke03", Path(__file__).resolve().parent.parent / "03_smoke_test.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.skipif(not PILOT.exists(), reason="pilot data not present")
def test_no_benchmark_sub_question_of_the_pilot_questions_contains_an_answer():
    pairs = load_jsonl(PILOT)
    contracts = smoke().benchmark_contracts(pairs)           # stops the run (SystemExit) on any leak
    assert len(contracts) == len(pairs) and sum(len(c.obligations) for c in contracts.values()) >= 250


def test_a_sub_question_that_holds_an_answer_stops_the_run():
    from task import Gold, Task
    gold = Gold("t", 2, "Derrty Entertainment", (), (),
                ({"question": "Almost Made Ya >> performer", "answer": "Ali & Gipp"},
                 {"question": "Which label, Derrty Entertainment or another, did #1 sign with?", "answer": "x"}))
    with pytest.raises(SystemExit):
        smoke().benchmark_contracts([(Task("t", "What label is the performer of Almost Made Ya on?"), gold)])


# --------------------------------------------------------------- reading what the model wrote
QUESTION = "What record label is the performer of Almost Made Ya signed to?"
GOOD = {"items": [{"text": "Who performs Almost Made Ya?", "kind": "evidence", "depends_on": []},
                  {"text": "Which label is #1 signed to?", "kind": "evidence", "depends_on": [1]}],
        "answer_form": "a company name"}


def test_a_good_extraction_becomes_a_contract_with_the_answer_form():
    c = _parse_extraction(GOOD, QUESTION)
    assert c.source == "extracted" and len(c.obligations) == 2 and c.obligations[1].depends == ("o1",)
    assert c.answer_schema.startswith("a company name.")


def test_items_sent_as_a_json_string_are_accepted():
    import json
    assert len(_parse_extraction({**GOOD, "items": json.dumps(GOOD["items"])}, QUESTION).obligations) == 2


def test_an_unknown_kind_becomes_evidence_and_a_bad_form_is_ignored():
    items = [{"text": "t", "kind": "magic", "depends_on": []}]
    c = _parse_extraction({"items": items, "answer_form": 5}, QUESTION)
    assert c.obligations[0].kind == "evidence" and c.answer_schema.startswith("The shortest phrase")


@pytest.mark.parametrize("args", [
    None, {}, {"items": []}, {"items": "not json"}, {"items": ["text"]},
    {"items": [{"text": "  "}]}, {"items": [{"text": "a", "depends_on": [1]}]},
    {"items": [{"text": "a", "depends_on": []}] * 9},
])
def test_unusable_extractions_are_refused(args):
    with pytest.raises(ContractError):
        _parse_extraction(args, QUESTION)


# --------------------------------------------------------------- the extraction call
class Writer:
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), 0

    def chat(self, messages, tools=None, salt="0", use_cache=True, extra=None):
        self.calls += 1
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        calls = [F.call("write_contract", **r)] if r else []
        return F.Reply({"role": "assistant", "content": "", "tool_calls": calls}, "stop",
                       {"prompt_tokens": 7, "completion_tokens": 3}, False, 0.0)


def test_one_good_reply_costs_one_call():
    w = Writer(GOOD)
    c, used = extract_contract(w, QUESTION)
    assert len(c.obligations) == 2 and used == (1, 7, 3) and w.calls == 1


def test_an_unusable_first_reply_gets_one_more_try_and_the_cost_is_counted():
    w = Writer(None, GOOD)
    c, used = extract_contract(w, QUESTION)
    assert used == (2, 14, 6) and w.calls == 2


def test_two_unusable_replies_raise_with_the_cost_attached():
    w = Writer(None, {"items": []})
    with pytest.raises(ContractError) as e:
        extract_contract(w, QUESTION)
    assert e.value.used == (2, 14, 6)


def test_a_rejected_request_stops_at_once_and_other_errors_propagate():
    with pytest.raises(ContractError) as e:
        extract_contract(Writer(LLMError("too long", 413)), QUESTION)
    assert "rejected" in str(e.value) and e.value.used == (0, 0, 0)
    with pytest.raises(LLMError):
        extract_contract(Writer(LLMError("down", 503)), QUESTION)


def test_the_extraction_sees_only_the_question():
    seen = []

    class Spy(Writer):
        def chat(self, messages, *a, **k):
            seen.append(messages)
            return super().chat(messages, *a, **k)

    extract_contract(Spy(GOOD), QUESTION)
    assert [m["role"] for m in seen[0]] == ["system", "user"]
    assert seen[0][1]["content"] == QUESTION


# --------------------------------------------------------------- the outside-facts guard
Q = "Who is the father of the 44th president of the United States?"


@pytest.mark.parametrize("text, kind, flagged", [
    ("Who is the 44th president of the United States?", "evidence", []),
    ("Who is Barack Obama's father?", "evidence", ["Barack", "Obama"]),
    ("Which year was #1 born in 1961?", "evidence", ["1961"]),
    ("Which university did #2 attend?", "evidence", []),                  # '#2' is a pointer, not a name
    ("Divide #1 by 2", "compute", []),                                    # a constant in a calculation
    ("Divide #1 by 2", "evidence", ["2"]),
    ("Who is the father of #1 in Hawaii?", "evidence", ["Hawaii"]),
    ("Which father is it?", "evidence", []),                              # a capital at the start of the item is a sentence start
])
def test_outside_facts(text, kind, flagged):
    assert outside_facts(text, set(toks(Q)), numbers=kind != "compute") == flagged


def test_a_number_the_question_gives_is_known_however_it_is_written():
    assert outside_facts("Games over 1,200?", set(toks("more than 1200 games")), numbers=True) == []


def test_the_guard_refuses_an_item_that_brings_its_own_facts_and_can_be_switched_off():
    args = {"items": [{"text": "Who is Barack Obama's father?", "kind": "evidence", "depends_on": []}],
            "answer_form": "a name"}
    with pytest.raises(ContractError, match="Barack"):
        _parse_extraction(args, Q)
    assert len(_parse_extraction(args, Q, guard=False).obligations) == 1


def test_a_refused_reply_is_told_why_and_recorded():
    bad = {"items": [{"text": "Who is Barack Obama's father?", "kind": "evidence", "depends_on": []}], "answer_form": "x"}
    good = {"items": [{"text": "Who is the 44th president of the United States?", "kind": "evidence", "depends_on": []},
                      {"text": "Who is the father of #1?", "kind": "evidence", "depends_on": [1]}], "answer_form": "a name"}
    w, problems, seen = Writer(bad, good), [], []
    chat = w.chat
    w.chat = lambda messages, *a, **k: (seen.append(messages), chat(messages, *a, **k))[1]
    c, used = extract_contract(w, Q, problems=problems)
    assert len(c.obligations) == 2 and used[0] == 2 and len(problems) == 1 and "Obama" in problems[0]
    assert "unusable" in seen[1][-1]["content"] and "Obama" in seen[1][-1]["content"]


def test_two_refused_replies_end_in_a_contract_error():
    bad = {"items": [{"text": "Who is Barack Obama's father?", "kind": "evidence", "depends_on": []}], "answer_form": "x"}
    with pytest.raises(ContractError) as e:
        extract_contract(Writer(bad, bad), Q)
    assert e.value.used[0] == 2


@pytest.mark.skipif(not PILOT.exists(), reason="pilot data not present")
def test_the_guard_leaves_almost_all_benchmark_items_alone():
    """The benchmark's sub-questions are not model-written, so this is the false-alarm rate on good items."""
    n = flagged = 0
    for task, gold in load_jsonl(PILOT):
        known = set(toks(task.question))
        for d in gold.sub_questions:
            n += 1
            flagged += bool(outside_facts(d["question"], known))
    assert n >= 250 and flagged / n < 0.05


@pytest.mark.parametrize("question, item", [
    ("Which WWII general later became envoy?", "Which general of World War II later became envoy?"),
    ("Who won the Cup in the 90's?", "Who won the Cup in 1990s?"),
    ("Which U.S. state is largest?", "Which state of the United States is largest?"),
])
def test_the_guard_accepts_a_spelled_out_form_of_what_the_question_says(question, item):
    assert outside_facts(item, known_words(question)) == []
    assert outside_facts("Which general of the Korean War?", known_words(question)) != []
