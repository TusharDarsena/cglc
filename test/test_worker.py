import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from llm import LLMError, Reply  # noqa: E402
from musique import Paragraph, Task  # noqa: E402
from tracelog import Trace, read_trace  # noqa: E402
from worker import REMINDER, SYSTEM, TOOLS, format_hits, run_worker  # noqa: E402

TASK = Task("2hop__1_2", "Who is the spouse of the Green performer?", (
    Paragraph(10, "Green", "Green is performed by Steve Hillage."),
    Paragraph(11, "Steve Hillage", "Steve Hillage is married to Miquette Giraudy."),
    Paragraph(12, "Noise", "Unrelated text about rocks."),
))


def call(name, args, cid="c1"):
    return {"id": cid, "type": "function",
            "function": {"name": name, "arguments": args if isinstance(args, str) else json.dumps(args)}}


def reply(*calls, content=None, usage=None):
    msg = {"role": "assistant", "content": content}
    if calls:
        msg["tool_calls"] = list(calls)
    return Reply(msg, "tool_calls" if calls else "stop", usage or {"prompt_tokens": 10, "completion_tokens": 3}, False, 0.1)


class Scripted:
    model = "fake-model"

    def __init__(self, *replies):
        self.replies, self.seen = list(replies), []

    def chat(self, messages, tools=None, salt="0"):
        self.seen.append([dict(m) for m in messages])
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


@pytest.fixture
def trace(tmp_path):
    t = Trace(tmp_path / "t.jsonl")
    yield t
    t.close()


def kinds(trace):
    return [e["kind"] for e in read_trace(trace.path)]


def test_search_then_submit(trace):
    c = Scripted(reply(call("search", {"query": "Green performer"})),
                 reply(call("search", {"query": "Hillage spouse"}, "c2")),
                 reply(call("submit_answer", {"answer": " Miquette Giraudy "}, "c3")))
    r = run_worker(TASK, c, trace)
    assert (r.outcome, r.answer, r.steps, r.searches, r.invalid_turns) == ("submitted", "Miquette Giraudy", 3, 2, 0)
    assert set(r.retrieved) <= {10, 11, 12} and 10 in r.retrieved and 11 in r.retrieved
    assert (r.prompt_tokens, r.completion_tokens) == (30, 9)
    assert kinds(trace) == ["run_start", "model_call", "search", "model_call", "search",
                            "model_call", "submit", "run_end"]
    # the tool result goes back to the model, tied to the right call id
    second_request = c.seen[1]
    assert second_request[-1]["role"] == "tool" and second_request[-1]["tool_call_id"] == "c1"
    assert "[id=" in second_request[-1]["content"]


def test_worker_is_not_told_the_budget_or_given_depth_advice():
    low = SYSTEM.lower()
    for word in ("step", "budget", "limit", "verify", "carefully", "thorough", "at most"):
        assert word not in low
    assert [t["function"]["name"] for t in TOOLS] == ["search", "submit_answer"]


def test_immediate_submit_is_one_step_with_no_retrieval(trace):
    r = run_worker(TASK, Scripted(reply(call("submit_answer", {"answer": "Paris"}))), trace)
    assert (r.steps, r.searches, r.retrieved, r.outcome) == (1, 0, (), "submitted")


def test_no_tool_call_is_an_invalid_turn_with_one_reminder_and_costs_a_step(trace):
    c = Scripted(reply(content="I think it is Paris"), reply(call("submit_answer", {"answer": "Paris"})))
    r = run_worker(TASK, c, trace)
    assert (r.invalid_turns, r.steps) == (1, 2)
    assert c.seen[1][-1] == {"role": "user", "content": REMINDER}
    assert "invalid_turn" in kinds(trace)


def test_cap_ends_the_run_without_an_answer(trace):
    c = Scripted(*[reply(call("search", {"query": f"q{i}"}, f"c{i}")) for i in range(5)])
    r = run_worker(TASK, c, trace, max_steps=5)
    assert (r.outcome, r.answer, r.steps) == ("capped", None, 5)
    assert read_trace(trace.path)[-1]["outcome"] == "capped"


def test_bad_arguments_and_unknown_tools_get_an_error_and_the_run_continues(trace):
    c = Scripted(reply(call("search", "{not json")),
                 reply(call("lookup", {"x": 1}, "c2")),
                 reply(call("search", {"query": "   "}, "c3")),
                 reply(call("submit_answer", {"answer": ""}, "c4")),   # empty answer is not a submission
                 reply(call("submit_answer", {"answer": "ok"}, "c5")))
    r = run_worker(TASK, c, trace)
    assert (r.outcome, r.answer, r.steps, r.searches) == ("submitted", "ok", 5, 0)
    assert kinds(trace).count("tool_error") == 4
    assert all(m["content"].startswith("Error:") for m in c.seen[-1] if m["role"] == "tool")


def test_dict_arguments_are_accepted(trace):
    c = Scripted(reply({"id": "c1", "function": {"name": "submit_answer", "arguments": {"answer": "x"}}}))
    assert run_worker(TASK, c, trace).answer == "x"


def test_search_in_the_same_message_before_submit_is_recorded_then_submit_ends_the_run(trace):
    c = Scripted(reply(call("search", {"query": "Hillage"}, "c1"), call("submit_answer", {"answer": "A"}, "c2"),
                       call("search", {"query": "ignored"}, "c3")))
    r = run_worker(TASK, c, trace)
    assert (r.outcome, r.answer, r.searches, r.steps) == ("submitted", "A", 1, 1)


def test_assistant_extras_are_not_echoed_back(trace):
    msg_reply = reply(call("search", {"query": "Green"}))
    msg_reply.message["reasoning_content"] = "hidden chain of thought"
    c = Scripted(msg_reply, reply(call("submit_answer", {"answer": "A"}, "c2")))
    run_worker(TASK, c, trace)
    echoed = [m for m in c.seen[1] if m["role"] == "assistant"][0]
    assert set(echoed) <= {"role", "content", "tool_calls"} and echoed["content"] == ""


def test_trace_never_contains_gold_or_paragraph_text(trace):
    run_worker(TASK, Scripted(reply(call("search", {"query": "Hillage"})),
                              reply(call("submit_answer", {"answer": "A"}, "c2"))), trace)
    raw = trace.path.read_text()
    assert "is_supporting" not in raw and "married" not in raw  # ids and scores only
    search = [e for e in read_trace(trace.path) if e["kind"] == "search"][0]
    assert all(set(h) == {"idx", "score"} for h in search["hits"])


def test_llm_failure_is_traced_and_reraised(trace):
    with pytest.raises(LLMError):
        run_worker(TASK, Scripted(reply(call("search", {"query": "Green"})), LLMError("HTTP 401")), trace)
    last = read_trace(trace.path)[-1]
    assert last["kind"] == "run_end" and last["outcome"] == "error" and last["steps"] == 2


def test_format_hits_shows_ids_and_handles_empty():
    assert format_hits([]) == "No paragraphs matched this query."
    from search import PoolSearch
    out = format_hits(PoolSearch(TASK).search("Hillage", k=2))
    assert out.startswith("[id=") and "Steve Hillage" in out
