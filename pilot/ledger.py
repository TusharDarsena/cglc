"""The bounded evidence ledger (doc section 4.3 and 14.3).

One entry per contract item: status UNSEEN / PARTIAL / SUPPORTED, a contradiction flag, and
receipts (paragraph id + quote). The semantic judge proposes statuses; this module is where code
checks them. A status of SUPPORTED survives only if
  * the quote the judge gave really is in the paragraph it names (a near-verbatim match),
  * at least `value_min_share` of the value's words are found in that quote or in the title of the
    paragraph it came from (not for 'compute' items; a name is often only in the title, or shortened
    in the sentence: 'Martin Luther' -> 'Luther'), and
  * every item it depends on is SUPPORTED too.
Anything else is lowered to PARTIAL and the reason is returned for the audit log.
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field

from contract import Contract, Obligation, contains_seq, toks

VALUE = {"UNSEEN": 0.0, "PARTIAL": 0.5, "SUPPORTED": 1.0}     # s_i(t) in doc 14.3
_REF = re.compile(r"#(\d+)")
_FILLER = frozenset({"the", "a", "an", "of", "in", "and", "to", "for", "on"})


def value_share(value: str, evidence: str) -> float:
    """Share of the value's words (filler words ignored) that appear in the evidence text."""
    words = [w for w in toks(value) if w not in _FILLER] or toks(value)
    have = set(toks(evidence))
    return sum(w in have for w in words) / len(words) if words else 0.0


def quote_in(quote: str, text: str, min_overlap: float) -> bool:
    """True if the quote is in the text: exactly, or when runs of at least 3 shared words, in order,
    cover at least `min_overlap` of the quote (tolerates a dropped word or a changed dash)."""
    q, t = toks(quote), toks(text)
    if not q or not t:
        return False
    if contains_seq(q, t):
        return True
    if len(q) < 4:
        return False
    blocks = difflib.SequenceMatcher(None, q, t, autojunk=False).get_matching_blocks()
    return sum(b.size for b in blocks if b.size >= 3) / len(q) >= min_overlap


@dataclass(frozen=True)
class Receipt:
    obligation: str
    paragraph_id: int
    quote: str
    checkpoint: int


@dataclass
class Entry:
    status: str = "UNSEEN"
    value: str = ""
    receipts: list[Receipt] = field(default_factory=list)
    contradiction: bool = False
    note: str = ""


def _as_int(x) -> int | None:
    try:
        return int(x)
    except (TypeError, ValueError):
        return None


class Ledger:
    def __init__(self, contract: Contract, max_receipts: int = 3, min_overlap: float = 0.8,
                 sticky: bool = True, value_min_share: float = 0.5):
        self.contract, self.max_receipts = contract, max_receipts
        self.min_overlap, self.sticky, self.value_min_share = min_overlap, sticky, value_min_share
        self.entries = {o.id: Entry() for o in contract.obligations}

    # ------------------------------------------------------------ reading
    def status(self, oid: str) -> str:
        return self.entries[oid].status

    def snapshot(self) -> dict[str, tuple[float, bool]]:
        """{item: (s_i, c_i)}, the state used to measure progress between checkpoints."""
        return {oid: (VALUE[e.status], e.contradiction) for oid, e in self.entries.items()}

    def unresolved(self) -> list[str]:
        return [o.id for o in self.contract.obligations if self.entries[o.id].status != "SUPPORTED"]

    def ready(self) -> list[str]:
        """Unresolved items whose dependencies are all resolved: the work that can be done now."""
        return [i for i in self.unresolved()
                if all(self.entries[d].status == "SUPPORTED" for d in self.contract.get(i).depends)]

    def contradictions(self) -> list[str]:
        return [oid for oid, e in self.entries.items() if e.contradiction]

    def display(self, o: Obligation, resolve: bool) -> str:
        """The item text for a message to the worker. A '#k' becomes the value found for item k
        when that value is SUPPORTED and `resolve` is on; otherwise it reads 'the answer to item k'."""
        def sub(m):
            e = self.entries.get(f"o{m.group(1)}")
            if resolve and e is not None and e.status == "SUPPORTED" and e.value:
                return f"[{e.value}]"
            return f"[answer to item {m.group(1)}]"
        return _REF.sub(sub, o.text)

    # ------------------------------------------------------------ updating
    def update(self, items: dict[str, dict], paragraphs: dict[int, str], checkpoint: int,
               titles: dict[int, str] | None = None) -> list[str]:
        """Apply the judge's per-item report. `paragraphs` maps id -> text the worker has read and
        `titles` id -> its title. Returns the changes code made to the judge's claims."""
        titles = titles or {}
        notes: list[str] = []
        for o in self.contract.obligations:
            e, item = self.entries[o.id], items.get(o.id)
            if item is None:
                continue
            status = item.get("status")
            if status not in VALUE:
                notes.append(f"{o.id}: unusable status {status!r}, ignored")
                continue
            value = str(item.get("value") or "").strip()
            quote = str(item.get("quote") or "").strip()
            pid = _as_int(item.get("paragraph_id"))
            raw_c = item.get("contradiction")
            contradiction = raw_c is True or (isinstance(raw_c, str) and raw_c.strip().lower() == "true")

            receipt = None
            if quote and pid in paragraphs:
                if quote_in(quote, paragraphs[pid], self.min_overlap):
                    receipt = Receipt(o.id, pid, quote, checkpoint)
                else:
                    notes.append(f"{o.id}: quote not found in paragraph {pid}")
            elif quote:
                notes.append(f"{o.id}: paragraph {pid} has not been read")

            if status == "SUPPORTED":
                if o.kind == "compute":
                    if not value:
                        status = "PARTIAL"; notes.append(f"{o.id}: no value given")
                else:
                    kept = e.receipts + ([receipt] if receipt else [])
                    carried = e.status == "SUPPORTED" and toks(value) == toks(e.value)
                    if not (receipt or carried):
                        status = "PARTIAL"; notes.append(f"{o.id}: no verified quote")
                    elif value_share(value, " ".join(f"{r.quote} {titles.get(r.paragraph_id, '')}" for r in kept)) \
                            < max(self.value_min_share, 1e-9):
                        status = "PARTIAL"; notes.append(f"{o.id}: value is not in the quoted text")
            if status == "SUPPORTED" and any(self.entries[d].status != "SUPPORTED" for d in o.depends):
                status = "PARTIAL"; notes.append(f"{o.id}: depends on an item that is not supported")

            if self.sticky and e.status == "SUPPORTED" and VALUE[status] < 1.0 and not contradiction:
                notes.append(f"{o.id}: judge lowered a supported item without a contradiction; kept")
                continue

            if receipt and receipt not in e.receipts:
                e.receipts = (e.receipts + [receipt])[-self.max_receipts:]
            e.status = status
            e.value = value if status != "UNSEEN" else ""
            e.contradiction = contradiction
            e.note = str(item.get("contradiction_note") or "")[:200]
        return notes


def effectiveness(contract: Contract, prev: dict, cur: dict) -> tuple[float, float]:
    """(Eff_support, Eff_contradiction) between two snapshots, weighted by item weight (doc 14.3)."""
    total = sum(o.weight for o in contract.obligations) or 1.0
    up = sum(o.weight * max(0.0, cur[o.id][0] - prev[o.id][0]) for o in contract.obligations) / total
    down = sum(o.weight * max(0.0, float(prev[o.id][1]) - float(cur[o.id][1]))
               for o in contract.obligations) / total
    return up, down
