"""A scripted model and a small synthetic task, so the tests need no network and no dataset files."""
import json
import re
import tempfile
from pathlib import Path

from arms import ARMS
from contract import from_texts
from llm import Reply
from task import Paragraph, Task
from tracelog import Trace, read_trace
from worker import run_worker

GOLD_ANSWER = "Derrty Entertainment"
QUESTION = "What record label is the performer of Almost Made Ya signed to?"
SUB = ["Almost Made Ya >> performer", "#1 >> record label"]
PARAGRAPHS = (
    Paragraph(0, "Almost Made Ya", "Almost Made Ya is an R&B song by American duo Ali & Gipp, for the debut album "
                                   "Kinfolk (2007). The song samples Almost Doesn't Count."),
    Paragraph(1, "Ali & Gipp", "Ali & Gipp is an American hip hop duo from St. Louis, Missouri. The duo is signed to "
                               "Derrty Entertainment, a label founded by Nelly."),
    Paragraph(2, "Derrty Entertainment", "Derrty Entertainment is an American record label founded by rapper Nelly in 2001."),
    Paragraph(3, "Nelly", "Nelly is an American rapper from St. Louis. His debut album was released in 2000."),
    Paragraph(4, "Kinfolk", "Kinfolk is the debut studio album of Ali & Gipp, released in 2007."),
    Paragraph(5, "St. Louis", "St. Louis is a city in Missouri on the Mississippi River."),
)
TASK = Task("t1", QUESTION, PARAGRAPHS)
CONTRACT = from_texts(QUESTION, SUB, source="benchmark")
FIRST_SUB = SUB[0]


def call(name, **args):
    return {"id": "c", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


def report(items, matches=True):
    return {"items": items, "direction_productive": False, "alternative": "", "progress_continue": "LOW",
            "progress_verify": "LOW", "progress_redirect": "LOW", "confidence": "MEDIUM",
            "draft_matches_final": matches, "weak_items": []}


def judge_unseen(packet):
    return report([{"id": o.id, "status": "UNSEEN", "value": "", "paragraph_id": -1, "quote": "", "contradiction": False}
                   for o in CONTRACT.obligations], matches=False)


def judge_supported(packet):
    """Every item SUPPORTED by the first paragraph the worker has read (quote and value really are in it)."""
    ids = [int(x) for x in re.findall(r"^\[id=(\d+)\]", packet, re.M)]
    if not ids:
        return judge_unseen(packet)
    p = next(p for p in PARAGRAPHS if p.idx == ids[0])
    return report([{"id": o.id, "status": "SUPPORTED", "value": p.title.split()[0], "paragraph_id": ids[0],
                    "quote": re.split(r"(?<=[.!?]) ", p.text)[0], "contradiction": False}
                   for o in CONTRACT.obligations], matches=True)


class Fake:
    """turns: one list of (tool, args) per worker call. judge: packet -> report dict, None for 'no report', or an
    exception instance to raise. Everything sent to the model is kept in `requests`."""
    model, max_tokens, name, calls_made = "fake", 8192, "fake", 0

    def __init__(self, turns, judge=judge_unseen, extractor=None):
        self.turns, self.judge, self.extractor, self.i = list(turns), judge, extractor, 0
        self.requests = []

    def chat(self, messages, tools=None, salt="0", use_cache=True, extra=None):
        names = {t["function"]["name"] for t in tools or []}
        self.requests.append((names, json.loads(json.dumps(messages))))
        usage = {"prompt_tokens": 10, "completion_tokens": 5}
        if "report_checkpoint" in names:
            rep = self.judge(messages[1]["content"])
            if isinstance(rep, Exception):
                raise rep
            msg = {"role": "assistant", "content": "", "tool_calls": [call("report_checkpoint", **rep)] if rep else []}
            return Reply(msg, "stop", usage, False, 0.0)
        if "write_contract" in names:
            out = self.extractor(messages) if self.extractor else None
            if isinstance(out, Exception):
                raise out
            msg = {"role": "assistant", "content": "", "tool_calls": [call("write_contract", **out)] if out else []}
            return Reply(msg, "stop", usage, False, 0.0)
        step = self.turns[min(self.i, len(self.turns) - 1)]
        self.i += 1
        msg = {"role": "assistant", "content": "", "tool_calls": [call(n, **a) for n, a in step]}
        return Reply(msg, "stop", usage, False, 0.0)


S = lambda q: ("search", {"query": q})  # noqa: E731
A = lambda a: ("submit_answer", {"answer": a})  # noqa: E731


def run(turns, judge=judge_unseen, max_steps=8, arm="cglc", contract=CONTRACT, extractor=None, task=TASK, **opts):
    """Run one scripted question. Returns (result, trace events, the fake model)."""
    fake = Fake(turns, judge, extractor)
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "t.jsonl"
        trace = Trace(path)
        ctl = ARMS[arm](fake, contract=contract, **opts) if arm.startswith("cglc") else ARMS[arm](fake)
        try:
            res = run_worker(task, fake, trace, controller=ctl, max_steps=max_steps)
        finally:
            trace.close()
        return res, read_trace(path), fake


def notes(events):
    return [e["text"] for e in events if e["kind"] == "note"]


def refusals(events):
    return [e["feedback"] for e in events if e["kind"] == "answer_rejected"]
