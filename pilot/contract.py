"""The task contract K: what must be established before the worker may finish.

Two ways to get one:
  from_texts       the benchmark's own sub-question texts, answers removed (MuSiQue)
  extract_contract one model call that sees the question text and nothing else

A contract never holds an answer. `check_no_answers` is how a benchmark contract
proves it, and the caller must stop if it finds one.

Item kinds (an obligation is one required fact):
  evidence    a fact to look up in the documents
  compute     arithmetic, counting, date math or a format change on earlier items
  constraint  a condition the unknown answer must satisfy
  given       a fact the question itself states (its value is read from the question; no document can state it)
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass

import values
from llm import LLMError, input_rejected
from worker import parse_call

KINDS = ("evidence", "compute", "constraint", "given")
MAX_ITEMS = 8
ANSWER_SCHEMA = "The shortest phrase that answers the question: a name, place, date or number."

_REF = re.compile(r"#(\d+)")
DUTY = re.compile(r"^min_searches=(\d+)$")      # the only process duty the controller can check by itself


class ContractError(ValueError):
    used = (0, 0, 0)        # (calls, prompt tokens, completion tokens) spent before the failure


def toks(text: str | None) -> list[str]:
    """Lower-case word tokens, every number one token (values.tokens). The one tokenizer for every text
    comparison in CGLC."""
    return values.tokens(text)


def contains_seq(needle: list[str], hay: list[str]) -> bool:
    n = len(needle)
    return n > 0 and any(hay[i:i + n] == needle for i in range(len(hay) - n + 1))


@dataclass(frozen=True)
class Obligation:
    id: str                          # "o1", "o2", ...
    text: str                        # may refer to earlier items as #1, #2, ...
    kind: str = "evidence"
    depends: tuple[str, ...] = ()    # ids of earlier items whose value this one needs
    weight: float = 1.0


@dataclass(frozen=True)
class Contract:
    goal: str                                    # g
    obligations: tuple[Obligation, ...]          # H_evid; the last one's value is the answer
    answer_schema: str = ANSWER_SCHEMA           # A_schema
    process_duties: tuple[str, ...] = ()         # H_proc
    blockers: tuple[str, ...] = ()               # B_mat
    soft: tuple[str, ...] = ("concise answer",)  # S_soft
    source: str = "benchmark"                    # benchmark | extracted | fallback

    @property
    def final(self) -> Obligation:
        return self.obligations[-1]

    def get(self, oid: str) -> Obligation:
        return next(o for o in self.obligations if o.id == oid)

    @property
    def contract_id(self) -> str:
        blob = json.dumps([self.goal, [(o.id, o.text, o.kind, o.depends) for o in self.obligations]])
        return hashlib.sha1(blob.encode()).hexdigest()[:8]

    def validate(self) -> "Contract":
        if not self.obligations:
            raise ContractError("a contract needs at least one item")
        seen: set[str] = set()
        for o in self.obligations:
            if o.kind not in KINDS:
                raise ContractError(f"{o.id}: unknown kind {o.kind!r}")
            if not o.text.strip():
                raise ContractError(f"{o.id}: empty text")
            if o.id in seen:
                raise ContractError(f"duplicate id {o.id}")
            if any(d not in seen for d in o.depends):
                raise ContractError(f"{o.id} depends on an item that does not come before it")
            if o.weight < 0:
                raise ContractError(f"{o.id}: negative weight")
            seen.add(o.id)
        if sum(o.weight for o in self.obligations) <= 0:
            raise ContractError("all item weights are zero")
        for duty in self.process_duties:
            if not DUTY.match(duty):
                raise ContractError(f"unknown process duty {duty!r}")
        return self

    def describe(self) -> dict:
        """What the audit log records about the contract."""
        return {"id": self.contract_id, "source": self.source, "goal": self.goal,
                "answer_schema": self.answer_schema, "duties": list(self.process_duties),
                "blockers": list(self.blockers),
                "items": [{"id": o.id, "kind": o.kind, "text": o.text, "depends": list(o.depends)}
                          for o in self.obligations]}


def from_texts(goal: str, texts: list[str], *, source: str,
               kinds: list[str] | None = None, depends: list[list[int]] | None = None,
               answer_schema: str = ANSWER_SCHEMA) -> Contract:
    """Build a contract from item texts. '#k' inside a text means 'the value of item k'."""
    items = []
    for i, text in enumerate(texts, 1):
        refs = [int(m) for m in _REF.findall(text)] + list(depends[i - 1] if depends else [])
        deps = tuple(f"o{k}" for k in dict.fromkeys(refs))
        items.append(Obligation(f"o{i}", text.strip(), kinds[i - 1] if kinds else "evidence", deps))
    return Contract(goal, tuple(items), answer_schema, source=source).validate()


_ABBREVIATIONS = {                  # a word in the question -> the words that spell it out (all lower case)
    "wwii": "world war ii second", "wwi": "world war i first", "ww2": "world war ii second", "ww1": "world war i first",
    "us": "united states america american", "usa": "united states america american", "uk": "united kingdom britain british",
    "un": "united nations", "eu": "european union", "ussr": "soviet union", "nyc": "new york city",
    "nba": "national basketball association", "nfl": "national football league", "mlb": "major league baseball",
    "nhl": "national hockey league", "fbi": "federal bureau investigation", "cia": "central intelligence agency",
    "nasa": "national aeronautics space administration", "mit": "massachusetts institute technology",
}


def known_words(question: str) -> set[str]:
    """The words an item may use because the question does: its own words, plus the common spelled-out forms of
    what it abbreviates ("WWII" and "World War II", "U.S." and "United States") and the other way to write a decade
    ("90's", "90s" and "1990s"). Without these a faithful re-wording would count as the model's own knowledge."""
    words = toks(question)
    known = set(words)
    for i, w in enumerate(words):
        if w == "u" and words[i + 1:i + 2] == ["s"]:
            w = "us"
        known |= set(_ABBREVIATIONS.get(w, "").split())
        if (m := re.fullmatch(r"(\d{2})(s?)", w)) and words[i + 1:i + 2] == ["s"] or (m := re.fullmatch(r"(\d{2})s", w)):
            yy = m.group(1)
            known |= {f"{yy}s", f"19{yy}s", f"20{yy}s"}
        elif m := re.fullmatch(r"(?:19|20)(\d{2})s", w):
            known |= {f"{m.group(1)}s", w}
    return known


def outside_facts(text: str, known: set[str], *, numbers: bool = True) -> list[str]:
    """The names and numbers in `text` that `known` (a set of toks) does not contain. A name is a capitalised
    word that does not start the text; '#k' markers are ignored. It keeps a model-written item, or a 'different
    angle', from carrying the model's own knowledge into the task. numbers=False skips numbers (the constants in
    a calculation, such as 'divide by 2', are not facts)."""
    out = []
    stem = lambda t: t[:-1] if len(t) > 3 and t.endswith("s") else t        # noqa: E731  "Katahdins" is not new knowledge
    known_names = {stem(k) for k in known}
    for i, w in enumerate(values.raw_tokens(_REF.sub(" ", text))):
        is_number = w[0] in "-0123456789"
        t = values.tokens(w)[0]
        if is_number and numbers:
            if t not in known:
                out.append(w)
        elif not is_number and i > 0 and w[0].isupper() and t not in known and stem(t) not in known_names:
            out.append(w)
    return out


def check_no_answers(contract: Contract, answers: list[str]) -> list[str]:
    """Ids of items whose text contains any of the given answer strings (as whole words).
    '#k' markers are blanked first, so a numeric answer cannot match a placeholder."""
    bad = []
    for o in contract.obligations:
        hay = toks(_REF.sub(" ", o.text))
        if any(contains_seq(t, hay) for t in (toks(a) for a in answers) if t):
            bad.append(o.id)
    return bad


# ------------------------------------------------------------------ extraction
EXTRACT_SYSTEM = (
    "You write the contract for a question-answering task: the ordered list of facts that must each "
    "be established from documents before the question can be answered.\n"
    "Rules:\n"
    "- Use only the question. You have no documents: never fill in a name, number or date from your "
    "own knowledge, and do not answer the question.\n"
    f"- One item per fact that has to be looked up or worked out. Fewer is better; at most {MAX_ITEMS}.\n"
    "- Write each item as a short self-contained question. When an item needs the value found by an "
    "earlier item, write that item's number as #k, for example 'Which record label is #1 signed to?'.\n"
    "- kind: 'evidence' is a fact to look up in the documents; 'compute' is arithmetic, counting, date "
    "arithmetic or a format change applied to earlier items (needs no document); 'constraint' is a "
    "condition the unknown answer must satisfy, used only when the question describes the answer by "
    "several conditions; 'given' is a fact the question itself states that later items need (for example "
    "'Alice is 36' in 'If Alice is 36 when ...'), whose value is read from the question and needs no document.\n"
    "- The last item's value must be the answer to the whole question.\n"
    "- answer_form: a short phrase for the shape of the answer, such as 'a person's name', 'a year' or "
    "'an integer'.\n"
    "Report with write_contract."
)

EXTRACT_TOOL = {"type": "function", "function": {
    "name": "write_contract",
    "description": "Report the contract for the question.",
    "parameters": {"type": "object", "properties": {
        "items": {"type": "array", "description": "Items in the order they are resolved.",
                  "items": {"type": "object", "properties": {
                      "text": {"type": "string"},
                      "kind": {"type": "string", "enum": list(KINDS)},
                      "depends_on": {"type": "array", "items": {"type": "integer"},
                                     "description": "Numbers of earlier items this one needs."}},
                      "required": ["text", "kind", "depends_on"]}},
        "answer_form": {"type": "string"}},
        "required": ["items", "answer_form"]}}}


def _parse_extraction(args: dict | None, question: str, guard: bool = True) -> Contract:
    items = (args or {}).get("items")
    if isinstance(items, str):
        # The model sometimes writes the list as text with the next field glued after it (or cut short).
        # Read the first complete JSON list in the text instead of requiring the whole text to be JSON.
        start = items.find("[")
        try:
            items = json.JSONDecoder().raw_decode(items[start:])[0] if start >= 0 else None
        except json.JSONDecodeError:
            items = None
    if not isinstance(items, list) or not items or len(items) > MAX_ITEMS:
        raise ContractError(f"expected 1 to {MAX_ITEMS} items")
    texts, kinds, depends = [], [], []
    known = known_words(question)
    for k, it in enumerate(items, 1):
        if not isinstance(it, dict) or not isinstance(it.get("text"), str) or not it["text"].strip():
            raise ContractError(f"item {k} has no text")
        kind = it.get("kind") if it.get("kind") in KINDS else "evidence"
        if guard and (extra := outside_facts(it["text"], known, numbers=kind != "compute")):
            raise ContractError(f"item {k} names {', '.join(map(repr, extra[:3]))}, which the question does not "
                                "say: an item may use only what the question says, and refer to earlier items "
                                "as #1, #2, ...")
        deps = [d for d in (it.get("depends_on") or []) if isinstance(d, int)]
        if any(not 1 <= d < k for d in deps):
            raise ContractError(f"item {k} depends on an item that does not come before it")
        texts.append(it["text"]); kinds.append(kind); depends.append(deps)
    form = args.get("answer_form")
    schema = f"{form.strip()}. {ANSWER_SCHEMA}" if isinstance(form, str) and form.strip() else ANSWER_SCHEMA
    return from_texts(question, texts, source="extracted", kinds=kinds, depends=depends, answer_schema=schema)


def extract_contract(client, question: str, salt: str = "0", extra: dict | None = None, *,
                     guard: bool = True, problems: list | None = None,
                     timing: list | None = None) -> tuple[Contract, tuple[int, int, int]]:
    """One model call (a second only if the first reply is unusable) on the question text alone.
    Returns the contract and (calls, prompt_tokens, completion_tokens). Raises ContractError.
    extra: more request fields for the model call (see policy.Config.judge_extra).
    guard: refuse an item that names something the question does not (see outside_facts).
    problems: if given, every reason a reply was refused is appended, so the audit log can show it.
    timing: if given, the server time of each model call is appended (seconds), so the cost log can show it."""
    messages = [{"role": "system", "content": EXTRACT_SYSTEM}, {"role": "user", "content": question}]
    calls = prompt = completion = 0
    problem = "no write_contract call"
    for _ in range(2):
        try:
            reply = client.chat(messages, [EXTRACT_TOOL], salt=salt, **({"extra": extra} if extra else {}))
        except LLMError as e:
            if not input_rejected(e):
                raise
            problem = f"request rejected ({e.status})"
            break
        calls += 1
        prompt += int(reply.usage.get("prompt_tokens") or 0)
        completion += int(reply.usage.get("completion_tokens") or 0)
        if timing is not None:
            timing.append(float(getattr(reply, "latency_s", 0.0) or 0.0))
        args = next((a for n, a in map(parse_call, reply.message.get("tool_calls") or [])
                     if n == "write_contract" and a), None)
        try:
            return _parse_extraction(args, question, guard), (calls, prompt, completion)
        except ContractError as e:
            problem = str(e)
            if problems is not None:
                problems.append(problem)
        messages = messages + [{"role": "assistant", "content": reply.message.get("content") or ""},
                               {"role": "user", "content": f"That contract was unusable ({problem}). "
                                                           "Call write_contract again."}]
    error = ContractError(problem)
    error.used = (calls, prompt, completion)
    raise error
