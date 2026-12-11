"""Baseline worker (no controller): the arm every later arm is compared against.

Decisions, and why:

"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from llm import LLMError
from musique import Task
from search import Hit, PoolSearch
from tracelog import Trace

MAX_STEPS = 8
TOP_K = 3

SYSTEM = (
    "You answer factual questions using a search tool over a small "
    "collection of documents. Call search(query) to find paragraphs; each result "
    "shows a paragraph id, a title and the text. When you are confident of the "
    "answer, call submit_answer. Submit only the answer itself: the shortest phrase "
    "that answers the question (a name, place, date or number), with no extra "
    "qualifiers or explanation."
)
# Logged with every run so a trace says which prompt produced it. The answer-form
# sentence is part of the task statement (CGLC's A_schema), so every arm gets it;
# it says nothing about how much to search.
PROMPT_ID = hashlib.sha1(SYSTEM.encode()).hexdigest()[:8]
REMINDER = ("No tool was called. Call search(query) to look for information, or "
            "submit_answer(answer) when you are confident of the answer.")

TOOLS = [
    {"type": "function", "function": {
        "name": "search",
        "description": "Search the document collection. Returns the best-matching paragraphs.",
        "parameters": {"type": "object",
                       "properties": {"query": {"type": "string", "description": "Keywords to search for."}},
                       "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "submit_answer",
        "description": "Submit your final answer. This ends the task.",
        "parameters": {"type": "object",
                       "properties": {"answer": {"type": "string",
                                                 "description": "The answer only: the shortest phrase that answers the question."}},
                       "required": ["answer"]}}},
]


@dataclass(frozen=True)
class RunResult:
    task_id: str
    outcome: str                  # "submitted" | "capped"
    answer: str | None
    steps: int                    # model calls made
    searches: int
    invalid_turns: int
    retrieved: tuple[int, ...]    # distinct paragraph idx, in first-seen order
    prompt_tokens: int
    completion_tokens: int


def format_hits(hits: list[Hit]) -> str:
    if not hits:
        return "No paragraphs matched this query."
    return "\n\n".join(f"[id={h.idx}] {h.title}\n{h.text}" for h in hits)


def _parse_args(call: dict) -> dict | None:
    raw = (call.get("function") or {}).get("arguments")
    if isinstance(raw, dict):
        return raw
    try:
        obj = json.loads(raw or "{}")
    except (TypeError, json.JSONDecodeError):
        return None
    return obj if isinstance(obj, dict) else None


def _assistant_message(msg: dict) -> dict:
    # Send back only the standard fields; extras such as reasoning_content can make
    # a strict server reject the next request.
    out = {"role": "assistant", "content": msg.get("content") or ""}
    if msg.get("tool_calls"):
        out["tool_calls"] = msg["tool_calls"]
    return out


def run_worker(task: Task, client, trace: Trace, *, max_steps: int = MAX_STEPS,
               top_k: int = TOP_K, salt: str = "0") -> RunResult:
    index = PoolSearch(task)
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": task.question}]
    seen: dict[int, None] = {}  # insertion-ordered set
    n = {"searches": 0, "invalid": 0, "p_tok": 0, "c_tok": 0}
    trace.event("run_start", task=task.id, model=client.model, max_steps=max_steps,
                top_k=top_k, salt=salt, prompt_id=PROMPT_ID,
                profile=getattr(client, "name", None))  # which API key served this run

    def result(outcome: str, answer: str | None, steps: int) -> RunResult:
        r = RunResult(task.id, outcome, answer, steps, n["searches"], n["invalid"],
                      tuple(seen), n["p_tok"], n["c_tok"])
        trace.event("run_end", task=task.id, outcome=outcome, answer=answer, steps=steps,
                    searches=r.searches, invalid_turns=r.invalid_turns,
                    prompt_tokens=r.prompt_tokens, completion_tokens=r.completion_tokens)
        return r

    def run_tool(step: int, name: str | None, args: dict | None) -> str:
        if name == "search" and args is not None and isinstance(args.get("query"), str) and args["query"].strip():
            query = args["query"].strip()
            hits = index.search(query, k=top_k)
            n["searches"] += 1
            seen.update((h.idx, None) for h in hits)
            trace.event("search", task=task.id, step=step, query=query,
                        hits=[{"idx": h.idx, "score": round(h.score, 4)} for h in hits])
            return format_hits(hits)
        reason = ("unknown tool" if name not in ("search", "submit_answer")
                  else "invalid or empty arguments")
        trace.event("tool_error", task=task.id, step=step, tool=name, reason=reason)
        return f"Error: {reason}. Available tools: search(query), submit_answer(answer)."

    steps = 0
    try:
        for steps in range(1, max_steps + 1):
            reply = client.chat(messages, TOOLS, salt=salt)
            msg = reply.message
            calls = msg.get("tool_calls") or []
            n["p_tok"] += int(reply.usage.get("prompt_tokens") or 0)
            n["c_tok"] += int(reply.usage.get("completion_tokens") or 0)
            trace.event("model_call", task=task.id, step=steps, finish_reason=reply.finish_reason,
                        cached=reply.cached, latency_s=round(reply.latency_s, 2),
                        usage=reply.usage, n_tool_calls=len(calls))
            messages.append(_assistant_message(msg))

            if not calls:
                n["invalid"] += 1
                trace.event("invalid_turn", task=task.id, step=steps,
                            text=(msg.get("content") or "")[:300])
                messages.append({"role": "user", "content": REMINDER})
                continue

            for call in calls:
                name = (call.get("function") or {}).get("name")
                args = _parse_args(call)
                if name == "submit_answer" and args is not None \
                        and isinstance(args.get("answer"), str) and args["answer"].strip():
                    answer = args["answer"].strip()
                    trace.event("submit", task=task.id, step=steps, answer=answer)
                    return result("submitted", answer, steps)
                messages.append({"role": "tool", "tool_call_id": call.get("id", ""),
                                 "content": run_tool(steps, name, args)})
    except LLMError as e:
        trace.event("run_end", task=task.id, outcome="error", error=str(e)[:300], steps=steps)
        raise
    return result("capped", None, steps)