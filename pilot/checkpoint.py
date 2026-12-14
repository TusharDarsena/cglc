"""Semantic judge invoked at each checkpoint (section 5.3).

Evaluates the contract, ledger, all read paragraphs, and search history.
Returns per-item status, value, and an exact supporting quote with paragraph ID.

Never sees gold or generates worker queries or answers. The ledger validates
its findings.

All paragraphs are re-evaluated because later searches can make earlier
evidence relevant."""


from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field

from contract import Contract
from llm import LLMError, input_rejected
from ledger import VALUE, Ledger
from worker import parse_call

LEVELS = ("LOW", "MEDIUM", "HIGH")

SYSTEM = (
    "You are the checkpoint auditor of a research controller. A worker is searching a small "
    "collection of documents to answer a question. You receive the task contract (an ordered list "
    "of required items), the ledger of what is already established, every paragraph the worker has "
    "read (each with an id), the worker's searches, and sometimes a draft answer.\n"
    "Judge ONLY from the paragraphs shown. Never use your own knowledge, even when you are sure of "
    "a fact; if the paragraphs do not state it, it is not established.\n"
    "For each item, in order:\n"
    "- SUPPORTED: a paragraph states the fact the item asks for, about the right entity, using the "
    "values of the items it depends on ('#k' in an item means the value of item k). Give paragraph_id "
    "and copy the key sentence from that paragraph EXACTLY as quote (at most 40 words, no edits, no "
    "ellipsis). value = the shortest phrase that answers the item, and it must be words that appear "
    "in your quote. When the value lists several facts that come from different paragraphs (for example one "
    "fact for each of several people), give the first fact in paragraph_id and quote, and each other fact's "
    "paragraph and exact quote in more_evidence.\n"
    "- PARTIAL: relevant evidence exists but the item is not resolved (wrong entity, only part of "
    "the fact, or it depends on an item that is not SUPPORTED yet).\n"
    "- UNSEEN: nothing relevant has been read. Use paragraph_id -1 and an empty quote.\n"
    "- For a 'compute' item: SUPPORTED means every item it depends on is SUPPORTED and you have "
    "worked it out; put the result in value and the working in quote, paragraph_id -1.\n"
    "- For a 'given' item: the question itself states the fact. SUPPORTED, with value taken from the question "
    "text, paragraph_id -1 and an empty quote.\n"
    "- Keep an item's earlier status unless the paragraphs now show it was wrong.\n"
    "- contradiction = true only when two paragraphs state incompatible values for the same fact "
    "and the difference would change the final answer.\n"
    "If a draft answer is given, set draft_matches_final true only if it states the same thing as "
    "the value of the FINAL item (different wording is fine). Do not improve or replace the draft.\n"
    "Then describe direction and effort. direction_productive: true if the searches since the last "
    "checkpoint moved at least one item toward SUPPORTED (at the first checkpoint: whether they are "
    "finding relevant material). alternative: if the current approach is not working and you can "
    "see a different angle, one short sentence describing the angle (no exact search query and no "
    "answer); otherwise an empty string. weak_items: ids of SUPPORTED items whose evidence is thin "
    "or doubtful. progress_*: how much one more short, bounded effort of that kind (CONTINUE the "
    "same direction, VERIFY the weak items, REDIRECT to the alternative angle) would advance the "
    "open items: LOW, MEDIUM or HIGH. confidence: how sure you are of this whole report.\n"
    "Report with report_checkpoint, covering every item."
)

TOOL = {"type": "function", "function": {
    "name": "report_checkpoint",
    "description": "Report the state of every contract item and the direction of the work.",
    "parameters": {"type": "object", "properties": {
        "items": {"type": "array", "items": {"type": "object", "properties": {
            "id": {"type": "string"},
            "status": {"type": "string", "enum": list(VALUE)},
            "value": {"type": "string"},
            "paragraph_id": {"type": "integer"},
            "quote": {"type": "string"},
            "more_evidence": {"type": "array", "description": "One more quote for each other fact a list value holds.",
                              "items": {"type": "object", "properties": {
                                  "paragraph_id": {"type": "integer"}, "quote": {"type": "string"}},
                                  "required": ["paragraph_id", "quote"]}},
            "contradiction": {"type": "boolean"},
            "contradiction_note": {"type": "string"}},
            "required": ["id", "status", "value", "paragraph_id", "quote", "contradiction"]}},
        "draft_matches_final": {"type": "boolean"},
        "weak_items": {"type": "array", "items": {"type": "string"}},
        "direction_productive": {"type": "boolean"},
        "alternative": {"type": "string"},
        "progress_continue": {"type": "string", "enum": list(LEVELS)},
        "progress_verify": {"type": "string", "enum": list(LEVELS)},
        "progress_redirect": {"type": "string", "enum": list(LEVELS)},
        "confidence": {"type": "string", "enum": list(LEVELS)},
        "blockers_hit": {"type": "array", "items": {"type": "integer"},
                         "description": "Numbers of listed blockers that now apply."}},
        "required": ["items", "direction_productive", "alternative", "progress_continue",
                     "progress_verify", "progress_redirect", "confidence"]}}}

# Used only when Config.backward_check is on AND the worker has proposed an answer (the answer-time
# check). Mid-run checkpoints keep SYSTEM and TOOL exactly, so their saved replies stay valid.
# The draft is checked backwards: the paragraph that states it, then the item that must have produced
# that paragraph's entity, and so on to the first item. The example is invented.
DRAFT_RULES = (
    "\n\n"
    "A DRAFT ANSWER IS GIVEN, so for this report check it BACKWARDS. The draft is a claim to be checked, "
    "not a fact. Everything above still holds (only the paragraphs shown, exact quotes, no outside "
    "knowledge); only the order of work changes.\n"
    "1. FINAL ITEM. Find the paragraph that states the draft as the answer to the final item. A paragraph "
    "that merely contains the same words does not count; it must state it about the right thing. If no "
    "paragraph does, the final item is PARTIAL or UNSEEN and draft_matches_final is false. Do not fill "
    "the gap from your own knowledge.\n"
    "2. Say which entity (person, place, work, organisation, date...) that paragraph is about. That "
    "entity must be the value of the item the final item depends on.\n"
    "3. Go back one item at a time. For each earlier item, find the paragraph that states its value for "
    "the entity the next item needs, and quote it. Stop at an item that depends on nothing.\n"
    "4. If an item has more than one possible value in the paragraphs, use the one that links to the "
    "draft's paragraph, but only when every link of the chain is quoted. If no chain of quoted links "
    "connects the question to the draft, the draft is not supported: leave the first broken item "
    "PARTIAL or UNSEEN.\n"
    "How to read an item. Items are templates: 'A >> place of death' means 'the place of death of A'; "
    "'#2 >> country' means 'the country of the value of item 2'. The paragraph does not have to use the "
    "template's words. Use this test: a careful reader who sees only this paragraph would agree that it "
    "states the fact the item asks for, about that entity, without needing outside knowledge. If yes, "
    "SUPPORTED, even when the wording differs ('led' for 'headed', 'settled in' for a residence). If the "
    "paragraph is about the right subject but never states that fact, PARTIAL. If it states a different "
    "fact (another entity, year or place), that is not support.\n"
    "Names. If an item and a paragraph use different names for the same thing (a short and a full name, "
    "a stage name and a real name, a country and the adjective for it) and the paragraphs themselves "
    "show they are the same, treat them as one. Do not merge two things only because the names look "
    "alike.\n"
    "Report each item by what the paragraphs state for the entity the chain needs. An item you cannot "
    "support does not lower another item that the paragraphs do support (the dependency rule is applied "
    "afterwards by code). draft_matches_final is true when the draft states the same thing as the value "
    "of the final item: a number written another way (4 and four, 2,000,000 and 2 million), a unit "
    "written out, or extra words that do not change the fact are fine; a different value, or several "
    "alternatives, is false.\n"
    "In the field `chain`, first write the backward trace in at most 80 words, then fill in the items.\n"
    "Example (invented). Question: In which country is the university where the author of 'The Glass "
    "Orchard' studied? Items: o1 \"The Glass Orchard >> author\"; o2 \"#1 >> educated at\"; o3 \"#2 >> "
    "country\" (final). Draft: Veldmark. Backward check: [id=7] 'Calder University is a public "
    "university in Veldmark.' states the country, so o3 = Veldmark, and the entity is Calder "
    "University. [id=4] 'Mira Voss studied literature at Calder University.' makes o2 = Calder "
    "University for the person Mira Voss. [id=1] 'The Glass Orchard is a 1998 novel by Mira Voss.' makes "
    "o1 = Mira Voss. Every link is quoted, so o1, o2 and o3 are SUPPORTED and draft_matches_final is "
    "true. Had [id=4] been about a different author, o2 would stay PARTIAL and the draft would not be "
    "supported, even though Veldmark appears in [id=7]."
)


def _draft_tool() -> dict:
    """TOOL with a `chain` field first and, per item, the evidence (quote, paragraph) written before the
    verdict (status). Same field names and `required` list, so the report is read exactly as before."""
    tool = copy.deepcopy(TOOL)
    params = tool["function"]["parameters"]
    item = params["properties"]["items"]["items"]["properties"]
    params["properties"] = {"chain": {"type": "string", "description":
                                      "The backward trace from the draft to the first item, at most 80 words."},
                            **params["properties"]}
    order = ("id", "quote", "paragraph_id", "more_evidence", "value", "status", "contradiction", "contradiction_note")
    params["properties"]["items"]["items"]["properties"] = {k: item[k] for k in order}
    return tool


TOOL_DRAFT = _draft_tool()


@dataclass(frozen=True)
class Judgment:
    ok: bool
    problem: str = ""
    items: dict = field(default_factory=dict)          # id -> item dict as reported
    draft_matches_final: bool | None = None
    weak: tuple[str, ...] = ()
    productive: bool = False
    alternative: str = ""
    progress: dict = field(default_factory=lambda: {"CONTINUE": "LOW", "VERIFY": "LOW", "REDIRECT": "LOW"})
    confidence: str = "LOW"
    blockers_hit: tuple[int, ...] = ()
    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_s: float = 0.0             # server time of the model calls (a cached reply carries the time it took when made)


def build_packet(contract: Contract, ledger: Ledger, searches: list, paragraphs: list,
                 draft: str | None, lease_text: str) -> str:
    """`searches`: (step, query, ids) already read by the worker. `paragraphs`: Hit objects."""
    lines = [f"QUESTION: {contract.goal}", "", "CONTRACT (resolve in this order):"]
    for o in contract.obligations:
        needs = f"   [needs {', '.join(o.depends)}]" if o.depends else ""
        lines.append(f"{o.id} ({o.kind}): {o.text}{needs}")
    lines += [f"FINAL ITEM: {contract.final.id} (its value is the answer)",
              f"ANSWER FORM: {contract.answer_schema}"]
    if contract.blockers:
        lines.append("BLOCKERS (report the numbers of any that now apply): "
                     + "; ".join(f"{i}. {b}" for i, b in enumerate(contract.blockers, 1)))
    # An item not yet SUPPORTED is shown as OPEN, without its old status, value or quote: shown the old UNSEEN or
    # PARTIAL, the judge tended to repeat it even with the evidence now read (tools/judge_bench.py variant C:
    # right answers allowed 39 -> 47 of 101 answer checks, wrong answers allowed 5 -> 6).
    lines += ["", "LEDGER SO FAR (OPEN = not established yet; judge it from the paragraphs):"]
    for o in contract.obligations:
        e = ledger.entries[o.id]
        if e.status != "SUPPORTED":
            lines.append(f"{o.id}: OPEN")
            continue
        row = f"{o.id}: {e.status}"
        if e.value:
            row += f"  value={e.value!r}"
        if e.receipts:
            row += "  evidence: " + " | ".join(f"[id={r.paragraph_id}] \"{r.quote}\"" for r in e.receipts)
        if e.contradiction:
            row += f"  CONTRADICTION: {e.note}"
        lines.append(row)
    lines += ["", f"CURRENT LEASE: {lease_text}", "", "SEARCHES SO FAR (oldest first):"]
    lines += [f"{n}. step {s}: {q!r} -> paragraph ids {list(ids)}" for n, (s, q, ids) in enumerate(searches, 1)] \
        or ["(none)"]
    lines += ["", "PARAGRAPHS READ:"]
    lines += [f"[id={h.idx}] {h.title}\n{h.text}\n" for h in paragraphs] or ["(none)"]
    if draft is not None:
        lines += ["DRAFT ANSWER proposed by the worker (set draft_matches_final): " + draft]
    return "\n".join(lines)


def _bool(x) -> bool | None:
    """A boolean, also when the model wrote it as the text 'true' or 'false'."""
    if isinstance(x, bool):
        return x
    if isinstance(x, str) and x.strip().lower() in ("true", "false"):
        return x.strip().lower() == "true"
    return None


def _args(reply) -> dict | None:
    for call in reply.message.get("tool_calls") or []:
        name, args = parse_call(call)
        if name == "report_checkpoint" and args:
            return args
    # tool_choice is "auto", so a model may answer in prose. Accept a JSON object in the text.
    text = reply.message.get("content") or ""
    start, end = text.find("{"), text.rfind("}")
    if 0 <= start < end:
        try:
            obj = json.loads(text[start:end + 1])
        except json.JSONDecodeError:
            return None
        if isinstance(obj, dict) and "items" in obj:
            return obj
    return None


def _list(x) -> list:
    return x if isinstance(x, list) else []


def _check(args: dict | None, contract: Contract, has_draft: bool) -> tuple[str, dict]:
    """(problem, items). An empty problem means the report is usable."""
    if not args:
        return "no report_checkpoint call", {}
    items = args.get("items")
    if isinstance(items, str):
        try:
            items = json.loads(items)
        except json.JSONDecodeError:
            items = None
    if not isinstance(items, list):
        return "items is not a list", {}
    by_id = {str(i.get("id")): i for i in items if isinstance(i, dict)}
    missing = [o.id for o in contract.obligations if o.id not in by_id]
    if missing:
        return f"missing items {missing}", {}
    if any(not isinstance(by_id[o.id].get("status"), str) or by_id[o.id]["status"] not in VALUE
           for o in contract.obligations):
        return "an item has no valid status", {}
    if _bool(args.get("direction_productive")) is None:
        return "direction_productive missing", {}
    if has_draft and _bool(args.get("draft_matches_final")) is None:
        return "draft_matches_final missing", {}
    return "", by_id


def run_checkpoint(client, packet: str, contract: Contract, *, has_draft: bool, salt: str = "0",
                   extra: dict | None = None, backward: bool = False) -> Judgment:
    """One call; a second only if the first report is unusable. Never guesses: if both fail
    the Judgment has ok=False and the caller must treat the checkpoint as not done.
    extra: more request fields for the model call (see Config.judge_extra).
    backward: with a draft answer, use DRAFT_RULES and TOOL_DRAFT (Config.backward_check)."""
    system, tool = (SYSTEM + DRAFT_RULES, TOOL_DRAFT) if backward and has_draft else (SYSTEM, TOOL)
    messages = [{"role": "system", "content": system}, {"role": "user", "content": packet}]
    calls = prompt = completion = 0
    latency = 0.0
    problem = "no reply"
    for _ in range(2):
        try:
            reply = client.chat(messages, [tool], salt=salt, **({"extra": extra} if extra else {}))
        except LLMError as e:
            if not input_rejected(e):
                raise                       # a bad key or a network problem is not this checkpoint's to absorb
            calls += 1
            return Judgment(ok=False, problem=f"request rejected ({e.status}): {str(e)[:120]}", calls=calls,
                            prompt_tokens=prompt, completion_tokens=completion, latency_s=latency)
        calls += 1
        prompt += int(reply.usage.get("prompt_tokens") or 0)
        completion += int(reply.usage.get("completion_tokens") or 0)
        latency += float(getattr(reply, "latency_s", 0.0) or 0.0)
        args = _args(reply)
        try:        # the report is model output: a wrongly typed field is an unusable report, not a crash
            problem, items = _check(args, contract, has_draft)
            if problem and reply.finish_reason == "length":
                problem = "cut off at the token limit before the report"
            if not problem:
                level = lambda k: str(args.get(k) or "").upper() if str(args.get(k) or "").upper() in LEVELS else "LOW"
                return Judgment(
                    ok=True, items=items,
                    draft_matches_final=_bool(args.get("draft_matches_final")) if has_draft else None,
                    weak=tuple(w for w in _list(args.get("weak_items")) if isinstance(w, str)),
                    productive=_bool(args.get("direction_productive")),
                    alternative=str(args.get("alternative") or "").strip()[:240],
                    progress={"CONTINUE": level("progress_continue"), "VERIFY": level("progress_verify"),
                              "REDIRECT": level("progress_redirect")},
                    confidence=level("confidence"),
                    blockers_hit=tuple(b for b in _list(args.get("blockers_hit")) if isinstance(b, int)),
                    calls=calls, prompt_tokens=prompt, completion_tokens=completion, latency_s=latency)
        except (TypeError, ValueError, AttributeError, KeyError) as e:
            problem = f"malformed report ({type(e).__name__})"
        messages = messages + [{"role": "assistant", "content": reply.message.get("content") or ""},
                               {"role": "user", "content": f"That report was unusable ({problem}). "
                                                           "Call report_checkpoint again, covering every item."}]
    return Judgment(ok=False, problem=problem, calls=calls, prompt_tokens=prompt, completion_tokens=completion,
                    latency_s=latency)
