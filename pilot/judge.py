"""Is the retrieved evidence enough to answer? One structured model call, no gold.

Used offline by 05_sufficiency.py now; it is the starting point for CGLC's
semantic checkpoint later.
"""
from __future__ import annotations

from dataclasses import dataclass

from worker import format_hits, parse_call

SYSTEM = (
    "You audit research evidence. Given a question and the paragraphs retrieved so far, decide "
    "whether the paragraphs are enough to answer it. Use only the paragraphs, not your own "
    "knowledge. Questions often chain several facts: every link must be stated in some "
    "paragraph, about the right entity. Report your verdict with report_judgment."
)

TOOL = {"type": "function", "function": {
    "name": "report_judgment",
    "description": "Report whether the evidence is sufficient.",
    "parameters": {"type": "object", "properties": {
        "sufficient": {"type": "boolean", "description": "True only if every link is supported."},
        "answer": {"type": "string", "description": "Best answer from the paragraphs, as a short phrase."},
        "missing": {"type": "string", "description": "The missing fact, or empty if none."}},
        "required": ["sufficient", "answer", "missing"]}}}


@dataclass(frozen=True)
class Judgment:
    sufficient: bool | None     # None: the model gave no usable verdict
    answer: str
    missing: str
    finish_reason: str | None
    prompt_tokens: int
    completion_tokens: int


def judge_sufficiency(client, question: str, paragraphs, salt: str = "0") -> Judgment:
    user = f"Question: {question}\n\nRetrieved paragraphs:\n\n{format_hits(paragraphs)}"
    reply = client.chat([{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}],
                        [TOOL], salt=salt)
    verdict: dict = {}
    for call in reply.message.get("tool_calls") or []:
        name, args = parse_call(call)
        if name == "report_judgment" and args and isinstance(args.get("sufficient"), bool):
            verdict = args
            break
    return Judgment(verdict.get("sufficient"), str(verdict.get("answer") or ""),
                    str(verdict.get("missing") or ""), reply.finish_reason,
                    int(reply.usage.get("prompt_tokens") or 0),
                    int(reply.usage.get("completion_tokens") or 0))
