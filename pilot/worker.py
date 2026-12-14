"""The agent loop, and the one seam where an arm (or CGLC) plugs into it.

The worker chooses queries and drafts the answer. A Controller may only:
  * shape the next turn (add a note, restrict the tools, or end the run), and
  * accept or reject a proposed answer.
It sees RunState, which holds what the worker has retrieved so far and never gold.

The base Controller does nothing, so the baseline sends exactly the requests it
always sent.

The worker does not know which dataset it is on. It is given a Task (the question), a Searcher (the
search tool; by default BM25 over the task's own paragraph pool) and a system prompt (by default SYSTEM
below). A dataset with its own corpus or wording passes its own.

An answer is never thrown away. If a controller refuses the worker's answer and the run then
ends without an accepted one (no turns left, or the controller stops the run), the worker's last
refused answer is still returned, with outcome "blocked" and the controller's reason in
`unverified`. The same holds for an answer the controller accepts but cannot verify.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

from llm import LLMError
from search import PoolSearch
from task import Hit, Searcher, Task
from tracelog import Trace, code_version

MAX_STEPS = 20
TOP_K = 5
# Every way a run can finish cleanly:
#   submitted  an answer was accepted (and, if a controller checks, verified)
#   blocked    ended without a verified answer; `answer` is the worker's best unverified answer, if it gave one
#   capped     the turns ran out and the worker never proposed an answer
OUTCOMES = ("submitted", "capped", "blocked")
ALL_TOOLS = ("search", "submit_answer")

SYSTEM = (
    "You answer factual questions using a search tool over a small "
    "collection of documents. Call search(query) to find paragraphs; each result "
    "shows a paragraph id, a title and the text. When you are confident of the "
    "answer, call submit_answer. Submit only the answer itself: the shortest phrase "
    "that answers the question (a name, place, date or number), with no extra "
    "qualifiers or explanation."
)


def prompt_id_of(system: str) -> str:
    return hashlib.sha1(system.encode()).hexdigest()[:8]


PROMPT_ID = prompt_id_of(SYSTEM)
REMINDER = ("No tool was called. Call search(query) to look for information, or "
            "submit_answer(answer) when you are confident of the answer.")
SIGNATURES = {"search": "search(query)", "submit_answer": "submit_answer(answer)"}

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


# ------------------------------------------------------------------ the seam
@dataclass(frozen=True)
class Action:
    """One executed search. Leases and stall detection count these, not model turns."""
    step: int
    query: str
    hits: tuple[Hit, ...]

    @property
    def ids(self) -> tuple[int, ...]:
        return tuple(h.idx for h in self.hits)

    @property
    def docs(self) -> tuple[int, ...]:
        return tuple(h.doc_id for h in self.hits)


@dataclass
class RunState:
    task_id: str
    question: str
    max_steps: int
    step: int = 0
    actions: list[Action] = field(default_factory=list)

    @property
    def turns_left(self) -> int:
        """Turns remaining, counting the current one."""
        return self.max_steps - self.step + 1

    @property
    def retrieved(self) -> tuple[int, ...]:
        """Distinct paragraph ids, in first-seen order."""
        return tuple(dict.fromkeys(i for a in self.actions for i in a.ids))


@dataclass(frozen=True)
class Turn:
    """How the controller wants the next model call to be made."""
    note: str | None = None             # extra message shown to the worker
    tools: tuple[str, ...] = ALL_TOOLS  # which tools are offered
    forced: bool = False                # an answer given now was demanded, not chosen
    stop: bool = False                  # end the run now (outcome "blocked"; a refused answer is still returned)


class Controller:
    """No-op controller: the uncontrolled baseline. Subclass it per arm.

    One instance is created per run, so subclasses may keep state (ledger, lease).
    `client` is there for controllers that make their own model calls.
    """
    name = "base"
    system_suffix = ""          # text an arm adds to the system prompt; "" = the baseline's prompt, byte for byte

    def __init__(self, client=None, contract=None):
        self.client = client
        self.contract = contract    # the task contract (contract.py); arms that do not use one ignore it

    def log(self, kind: str, **fields) -> None:
        """Write a trace event. run_worker swaps in the run's own logger; until then it does nothing."""

    def before_turn(self, state: RunState) -> Turn:
        return Turn()

    def review_answer(self, state: RunState, answer: str) -> str | None:
        """None accepts the answer. A string rejects it and is shown to the worker."""
        return None

    def unverified_reason(self) -> str:
        """Why the answer in hand could not be verified, or "" if nothing is wrong with it. Read when the run
        ends: after an accepted answer (a controller may accept one it could not check) and after a refused
        one. A non-empty reason makes the run's outcome "blocked", and the reason is recorded with it."""
        return ""


# ------------------------------------------------------------------ the loop
@dataclass(frozen=True)
class RunResult:
    task_id: str
    outcome: str                  # one of OUTCOMES
    answer: str | None
    steps: int                    # model calls made by the worker
    searches: int
    invalid_turns: int
    retrieved: tuple[int, ...]
    prompt_tokens: int
    completion_tokens: int
    forced: bool = False
    read: tuple[int, ...] = ()    # `retrieved` minus searches from the final turn, which no model call read
    read_docs: tuple[int, ...] = ()   # the documents (Hit.doc_id) those results belong to; gold is stated in these
    unverified: str = ""          # outcome "blocked" with an answer: why it is not verified


def format_hits(hits) -> str:
    """Render anything with .idx, .title and .text."""
    if not hits:
        return "No paragraphs matched this query."
    return "\n\n".join(f"[id={h.idx}] {h.title}\n{h.text}" for h in hits)


def parse_call(call: dict) -> tuple[str | None, dict | None]:
    """(tool name, arguments). Arguments are None when they are not a JSON object."""
    fn = call.get("function") or {}
    args = fn.get("arguments")
    if not isinstance(args, dict):
        try:
            args = json.loads(args or "{}")
        except (TypeError, json.JSONDecodeError):
            args = None
    return fn.get("name"), args if isinstance(args, dict) else None


def _text_arg(args: dict | None, key: str) -> str | None:
    value = (args or {}).get(key)
    return value.strip() if isinstance(value, str) and value.strip() else None


def _assistant_message(msg: dict) -> dict:
    # Send back only the standard fields; extras such as reasoning_content can make
    # a strict server reject the next request.
    out = {"role": "assistant", "content": msg.get("content") or ""}
    if msg.get("tool_calls"):
        out["tool_calls"] = msg["tool_calls"]
    return out


class _Run:
    def __init__(self, task: Task, client, trace: Trace, controller: Controller,
                 max_steps: int, top_k: int, salt: str, searcher: Searcher | None, system: str):
        self.client, self.trace, self.controller = client, trace, controller
        self.top_k, self.salt, self.system = top_k, salt, system
        self.index = searcher or PoolSearch(task)
        self.state = RunState(task.id, task.question, max_steps)
        self.messages = [{"role": "system", "content": system},
                         {"role": "user", "content": task.question}]
        self.invalid = self.prompt_tokens = self.completion_tokens = 0
        self.refused: str | None = None      # the worker's latest answer that the controller refused

    def log(self, kind: str, **fields) -> None:
        self.trace.event(kind, task=self.state.task_id, **fields)

    def execute(self) -> RunResult:
        for step in range(1, self.state.max_steps + 1):
            self.state.step = step
            turn = self.controller.before_turn(self.state)
            if turn.stop:
                self.state.step = step - 1
                return self.finish_refused("blocked") if self.refused else self.finish("blocked")
            if turn.note:
                self.messages.append({"role": "user", "content": turn.note})
                self.log("note", step=step, text=turn.note)
            answer = self.take_turn(turn)
            if answer is not None:
                self.log("submit", step=step, answer=answer)
                reason = self.controller.unverified_reason()
                return self.finish("blocked" if reason else "submitted", answer, forced=turn.forced,
                                   unverified=reason)
        return self.finish_refused("blocked") if self.refused else self.finish("capped")

    def finish_refused(self, outcome: str) -> RunResult:
        """The run ends with no accepted answer. The worker's last refused answer is not dropped: it is
        returned, marked unverified, with the controller's reason."""
        reason = self.controller.unverified_reason() or "the controller refused this answer"
        return self.finish(outcome, self.refused, unverified=reason)

    def take_turn(self, turn: Turn) -> str | None:
        """One model call plus its tool calls. Returns an accepted answer, if any."""
        step = self.state.step
        tools = [t for t in TOOLS if t["function"]["name"] in turn.tools]
        reply = self.client.chat(self.messages, tools, salt=self.salt)
        calls = reply.message.get("tool_calls") or []
        self.prompt_tokens += int(reply.usage.get("prompt_tokens") or 0)
        self.completion_tokens += int(reply.usage.get("completion_tokens") or 0)
        self.log("model_call", step=step, finish_reason=reply.finish_reason, cached=reply.cached,
                 latency_s=round(reply.latency_s, 2), usage=reply.usage, n_tool_calls=len(calls))
        self.messages.append(_assistant_message(reply.message))

        if not calls:
            text = (reply.message.get("content") or "").strip()
            if text and turn.forced and turn.tools == ("submit_answer",):
                # An answer was demanded and only submit_answer was offered, but the worker wrote it as plain
                # text. Read it as the answer, for every arm (decision 2026-12-14: 7 of 13 `forced` runs with no
                # answer on the MuSiQue dev run were this). Only how the reply is read changes, not the request.
                self.log("text_answer", step=step, text=text[:300])
                answer, feedback = self.review(text)
                if feedback is None:
                    return answer
                self.messages.append({"role": "user", "content": feedback})
                return None
            self.invalid += 1
            self.log("invalid_turn", step=step, text=text[:300])
            self.messages.append({"role": "user", "content": REMINDER})
            return None

        for call in calls:
            name, args = parse_call(call)
            answer = _text_arg(args, "answer")
            if name == "submit_answer" and name in turn.tools and answer:
                answer, result = self.review(answer)
                if result is None:
                    return answer
            else:
                result = self.run_tool(name, args, turn.tools)
            self.messages.append({"role": "tool", "tool_call_id": call.get("id", ""), "content": result})
        return None

    def review(self, answer: str) -> tuple[str, str | None]:
        """The controller's verdict on a proposed answer: (answer, None) accepts it, (answer, feedback) refuses."""
        feedback = self.controller.review_answer(self.state, answer)
        if feedback is not None:
            self.refused = answer
            self.log("answer_rejected", step=self.state.step, answer=answer, feedback=feedback)
        return answer, feedback

    def run_tool(self, name: str | None, args: dict | None, offered: tuple[str, ...]) -> str:
        step, query = self.state.step, _text_arg(args, "query")
        if name == "search" and name in offered and query:
            action = Action(step, query, tuple(self.index.search(query, k=self.top_k)))
            self.state.actions.append(action)
            self.log("search", step=step, query=query,
                     hits=[{"idx": h.idx, "score": round(h.score, 4), **({"doc": h.doc} if h.doc is not None else {})}
                           for h in action.hits])
            return format_hits(action.hits)
        reason = "unknown tool" if name not in offered else "invalid or empty arguments"
        self.log("tool_error", step=step, tool=name, reason=reason)
        return f"Error: {reason}. Available tools: {', '.join(SIGNATURES[t] for t in offered)}."

    def finish(self, outcome: str, answer: str | None = None, *, forced: bool = False,
               unverified: str = "") -> RunResult:
        s = self.state
        r = RunResult(s.task_id, outcome, answer, s.step, len(s.actions), self.invalid,
                      s.retrieved, self.prompt_tokens, self.completion_tokens, forced,
                      tuple(dict.fromkeys(i for a in s.actions if a.step < s.step for i in a.ids)),
                      tuple(dict.fromkeys(i for a in s.actions if a.step < s.step for i in a.docs)), unverified)
        self.log("run_end", outcome=outcome, answer=answer, forced=forced, steps=r.steps,
                 searches=r.searches, invalid_turns=r.invalid_turns,
                 prompt_tokens=r.prompt_tokens, completion_tokens=r.completion_tokens,
                 **({"unverified": unverified} if unverified else {}))
        return r


def run_worker(task: Task, client, trace: Trace, *, controller: Controller | None = None,
               max_steps: int = MAX_STEPS, top_k: int = TOP_K, salt: str = "0",
               searcher: Searcher | None = None, system: str | None = None) -> RunResult:
    controller = controller or Controller(client)
    base = system or SYSTEM
    run = _Run(task, client, trace, controller, max_steps, top_k, salt, searcher, base + controller.system_suffix)
    controller.log = run.log
    # prompt_id names the dataset's prompt, so an arm that only adds text (`prompted`) stays comparable with
    # the others; the added text has its own id.
    run.log("run_start", model=client.model, arm=controller.name, max_steps=max_steps,
            judge_model=getattr(getattr(controller, "judge", None), "model", None),
            max_tokens=getattr(client, "max_tokens", None), top_k=top_k, salt=salt,
            prompt_id=PROMPT_ID if base == SYSTEM else prompt_id_of(base),
            **({"prompt_suffix_id": prompt_id_of(controller.system_suffix)} if controller.system_suffix else {}),
            search=run.index.version, profile=getattr(client, "name", None), code=code_version())
    try:
        return run.execute()
    except LLMError as e:
        run.log("run_end", outcome="error", error=str(e)[:300], steps=run.state.step)
        raise
