"""06_grade.py: the code grader, the model grader's parsing, the hand-check sheet, and a whole run with a fake
grading model (no network)."""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

import fakes as F
from fakes import A, S
from llm import LLMError, Reply
from task import Gold, Task, save_jsonl

spec = importlib.util.spec_from_file_location("grade06", Path(__file__).resolve().parent.parent / "06_grade.py")
grade = importlib.util.module_from_spec(spec)
spec.loader.exec_module(grade)


def G(answer, aliases=()):
    return Gold("t", 2, answer, tuple(aliases), (), ())


# --------------------------------------------------------------- stage 1: code
@pytest.mark.parametrize("answer, gold, verdict, method", [
    ("Derrty Entertainment", "Derrty Entertainment", True, "exact"),
    ("derrty entertainment.", "Derrty Entertainment", True, "exact"),
    ("1,200", "1200", True, "exact"),
    ("1200 dollars", "1200", True, "typed"),
    ("four", "4", True, "typed"),
    ("1.2 million", "1,200,000", True, "typed"),
    ("3.5", "35", None, ""),                      # the old normaliser called this right
    ("1995", "1996", None, ""),
    ("The answer is Kyoto", "Kyoto", None, ""),   # a sentence is the model's job
    ("", "x", None, ""),
])
def test_code_grading_only_says_right_when_it_is_sure(answer, gold, verdict, method):
    assert grade.mechanical(answer, G(gold)) == (verdict, method)


def test_code_grading_never_says_wrong():
    for answer in ("totally different", "42", "", "Kyoto or Osaka"):
        assert grade.mechanical(answer, G("Tokyo"))[0] is not False


def test_an_alias_counts():
    assert grade.mechanical("USA", G("United States", ["USA"]))[0] is True


# --------------------------------------------------------------- stage 2: the model
class Grader:
    def __init__(self, reply):
        self.reply, self.seen = reply, []

    def chat(self, messages, tools=None, salt="0", use_cache=True, extra=None):
        self.seen.append((messages, tools, extra))
        r = self.reply(messages) if callable(self.reply) else self.reply
        if isinstance(r, Exception):
            raise r
        calls = [] if r is None else [F.call("grade", **r)]
        return Reply({"role": "assistant", "content": "", "tool_calls": calls}, "stop", {}, False, 0.0)


def test_the_grader_sees_only_the_question_the_reference_and_the_answer():
    g = Grader({"correct": True, "reason": "same"})
    assert grade.model_grade(g, "Who?", G("Kyoto", ["Miyako"]), "It is Kyoto") == (True, "same")
    messages, tools, extra = g.seen[0]
    user = messages[1]["content"]
    assert user == "QUESTION: Who?\nREFERENCE ANSWER: Kyoto | Miyako\nSUBMITTED ANSWER: It is Kyoto"
    assert messages[0]["content"] == grade.SYSTEM and len(messages) == 2
    assert [t["function"]["name"] for t in tools] == ["grade"]
    assert extra == {"chat_template_kwargs": {"enable_thinking": False}}


@pytest.mark.parametrize("reply", [None, {"correct": "yes", "reason": "?"}])
def test_an_unusable_grade_is_none_not_wrong(reply):
    assert grade.model_grade(Grader(reply), "Q", G("a"), "b")[0] is None


def test_a_rejected_request_is_not_swallowed_here():
    with pytest.raises(LLMError):
        grade.model_grade(Grader(LLMError("bad", 500)), "Q", G("a"), "b")


# --------------------------------------------------------------- what gets graded
def write_trace(path, events):
    path.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")


def test_every_distinct_answer_in_the_traces_is_collected_once(tmp_path):
    _, ev, _ = F.run([[S(F.QUESTION)], [A("X")], [S(F.FIRST_SUB)], [A("Y")], [A("Y")]], F.judge_unseen, 8)
    write_trace(tmp_path / "a.jsonl", ev)
    write_trace(tmp_path / "b.jsonl", ev)
    got = grade.collect([str(tmp_path / "a.jsonl"), str(tmp_path / "b.jsonl")])
    assert set(got) == {"t1"} and got["t1"] >= {"X", "Y"}


def test_collect_ignores_runs_without_an_answer(tmp_path):
    write_trace(tmp_path / "a.jsonl", [{"kind": "run_end", "task": "t1", "answer": None},
                                       {"kind": "run_end", "task": "t2", "answer": "  "}, {"kind": "note", "task": "t1"}])
    assert grade.collect([str(tmp_path / "a.jsonl")]) == {}


# --------------------------------------------------------------- the hand-check sheet
def grades_for(n):
    out, tasks = {}, {}
    for i in range(n):
        tid = f"q{i}"
        tasks[tid] = (Task(tid, f"question {i}?"), Gold(tid, 2, "1995" if i % 4 == 0 else "Kyoto", (), (), ()))
        kind = ["exact", "typed", "model", "model"][i % 4]
        out[tid] = {f"ans{i}": {"correct": kind != "model" or i % 8 < 4, "method": kind, "reason": "",
                                **({"model_check": False} if i % 11 == 0 else {})}}
    return out, tasks


def test_the_sheet_has_n_distinct_cases_and_includes_every_disagreement_it_can():
    g, tasks = grades_for(80)
    sheet = grade.build_sheet(g, tasks, 20)
    assert len(sheet) == 20 and len({(r["task"], r["answer"]) for r in sheet}) == 20
    assert all(r["human"] is None for r in sheet)
    disagreements = [r for r in sheet if r["model_check"] is not None and r["model_check"] != r["correct"]]
    assert len(disagreements) >= 3
    assert any(r["numeric"] for r in sheet) and any(r["method"] == "model" and not r["correct"] for r in sheet)


def test_the_sheet_is_the_same_every_time_and_a_small_pool_is_returned_whole():
    g, tasks = grades_for(80)
    assert grade.build_sheet(g, tasks, 20) == grade.build_sheet(g, tasks, 20)
    g, tasks = grades_for(6)
    assert len(grade.build_sheet(g, tasks, 20)) == 6


# --------------------------------------------------------------- a whole run with a fake grading model
@pytest.fixture
def world(tmp_path, monkeypatch):
    data = tmp_path / "d.jsonl"
    save_jsonl(data, [(Task("t1", F.QUESTION), Gold("t1", 2, F.GOLD_ANSWER, (), (), ()))])
    _, ev, _ = F.run([[S(F.QUESTION)], [A("X")], [A(F.GOLD_ANSWER)], [A("Derrty Entertainment Inc, the label")]],
                     F.judge_supported, 8)
    ev += [{"kind": "run_end", "task": "t1", "answer": "Derrty Entertainment Inc, the label"},
           {"kind": "run_end", "task": "t1", "answer": "A wrong thing"}]
    write_trace(tmp_path / "run.jsonl", ev)
    grader = Grader(lambda m: {"correct": "Inc" in m[1]["content"].split("SUBMITTED ANSWER:")[1], "reason": "r"})

    class Keys:
        model, clients, concurrency = "fake", {"k": grader}, {"k": 2}

    monkeypatch.setattr(grade, "connect_models", lambda a, log=print: [Keys])
    return tmp_path, data, grader


def run_main(monkeypatch, tmp_path, data, *extra):
    monkeypatch.setattr(sys, "argv", ["06_grade.py", "--trace", str(tmp_path / "run.jsonl"), "--data", str(data),
                                      "--out", str(tmp_path / "g.json"), *extra])
    grade.main()
    return json.loads((tmp_path / "g.json").read_text(encoding="utf-8"))


def test_a_whole_grading_run_grades_by_code_first_and_resumes_for_free(world, monkeypatch):
    tmp_path, data, grader = world
    out = run_main(monkeypatch, tmp_path, data, "--audit-positives", "0")
    g = out["grades"]["t1"]
    assert g[F.GOLD_ANSWER] == {"correct": True, "method": "exact"}
    assert g["Derrty Entertainment Inc, the label"]["method"] == "model" and g["Derrty Entertainment Inc, the label"]["correct"]
    assert g["A wrong thing"]["correct"] is False and g["X"]["correct"] is False
    asked = len(grader.seen)
    assert asked == 3 and out["meta"]["grader"] == grade.GRADER_ID and out["meta"]["model"] == "fake"
    run_main(monkeypatch, tmp_path, data, "--audit-positives", "0")
    assert len(grader.seen) == asked                                    # nothing graded twice


def test_a_grader_that_returns_nothing_leaves_the_answer_ungraded_not_wrong(world, monkeypatch):
    tmp_path, data, grader = world
    grader.reply = None
    out = run_main(monkeypatch, tmp_path, data, "--audit-positives", "0")
    assert set(out["grades"]["t1"]) == {F.GOLD_ANSWER}                  # only the code's verdict was saved


def test_the_audit_sends_some_of_the_codes_right_answers_to_the_model(world, monkeypatch):
    tmp_path, data, grader = world
    out = run_main(monkeypatch, tmp_path, data, "--audit-positives", "100", "--sheet", "3")
    assert out["grades"]["t1"][F.GOLD_ANSWER]["model_check"] in (True, False)
    assert (tmp_path / "g_handcheck.jsonl").exists()


def test_a_grades_file_from_another_grader_prompt_is_refused(world, monkeypatch):
    tmp_path, data, _ = world
    (tmp_path / "g.json").write_text(json.dumps({"meta": {"grader": "00000000"}, "grades": {}}), encoding="utf-8")
    with pytest.raises(SystemExit):
        run_main(monkeypatch, tmp_path, data)


def test_traces_for_questions_missing_from_the_data_stop_the_run_before_any_call(world, monkeypatch):
    tmp_path, data, grader = world
    write_trace(tmp_path / "run.jsonl", [{"kind": "run_end", "task": "zzz", "answer": "x"}])
    with pytest.raises(SystemExit):
        run_main(monkeypatch, tmp_path, data)
    assert not grader.seen
