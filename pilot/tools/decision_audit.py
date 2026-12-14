"""Was each controller decision right? Score a MuSiQue `cglc` trace against gold, decision by decision.

READ-ONLY and diagnosis only: it reads GOLD (gold paragraphs and sub-answers), so it lives in pilot/tools/, outside
`tracelog.code_version()`. Never import it from the worker, the controller or the judge. No model calls.

Run from the `pilot` folder:
  py tools/decision_audit.py RUN.jsonl [RUN...] [--data data/musique_dev_100.jsonl]

What "right" means (plan: old archive stale odnt use/musique-full-contracts-long-plan-2026-12-14.md, sections 2.6, 2.9, 4.1):
  * An item's gold is READ when its gold paragraph and the gold paragraphs of every item it depends on (through '#k')
    were in the top 5 of a search before the check. A near-proxy for "the evidence was there": a hop with several
    values or a skipped step can still be hard.
  * An answer is RIGHT when it matches gold or an alias exactly, or with token F1 >= 0.5 (lenient, because exact
    match calls "four" and "4" different).
  * ALLOW is right if the answer is right. A refusal is right if the answer is wrong.
  * "Answer now" (READY_NO_CANDIDATE) is right if every item's gold is read.
  * A lease that names a gap (CONTINUE / REDIRECT with targets) is right if at least one named item's gold is NOT read.
  * VERIFY is right if a doubted item's value is wrong against its gold sub-answer.
Item-level parts need the benchmark contract (one item per sub-question). Runs with an extracted contract get the
answer-level parts only.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scoring import score_answer  # noqa: E402
from signals import jaccard, query_tokens  # noqa: E402



def load_gold(path: str) -> dict:
    out = {}
    for line in open(path, encoding="utf-8"):
        r = json.loads(line)
        out[r["task"]["id"]] = (r["task"], r["gold"])
    return out


def load_runs(path: str) -> dict[str, list[dict]]:
    """task -> its events, last attempt only (a resumed run appends a second run_start)."""
    ev = defaultdict(list)
    for line in open(path, encoding="utf-8"):
        r = json.loads(line)
        if r.get("task"):
            ev[r["task"]].append(r)
    out = {}
    for t, lst in ev.items():
        starts = [i for i, r in enumerate(lst) if r["kind"] == "run_start"]
        out[t] = lst[starts[-1]:] if starts else lst
    return out


def right_answer(gold: dict, answer: str | None) -> bool:
    if not answer:
        return False
    s = score_answer(answer, [gold["answer"], *gold["aliases"]])
    return bool(s.em or s.f1 >= 0.5)


def value_right(value: str, gold_value: str) -> bool:
    s = score_answer(value, [gold_value])
    return bool(s.em or s.f1 >= 0.5)


class Question:
    """One question's gold, aligned to the contract items when the contract is the benchmark's."""

    def __init__(self, task: dict, gold: dict, events: list[dict]):
        self.task, self.gold, self.events = task, gold, events
        start = next((r for r in events if r["kind"] == "cglc_start"), None)
        items = (start or {}).get("contract", {}).get("items", [])
        subs = gold["sub_questions"]
        self.benchmark = bool(start) and start["contract"].get("source", "").startswith("benchmark") \
            and len(items) == len(subs)
        self.items = [i["id"] for i in items]
        self.gp = {i["id"]: s["paragraph_support_idx"] for i, s in zip(items, subs)} if self.benchmark else {}
        self.gv = {i["id"]: s["answer"] for i, s in zip(items, subs)} if self.benchmark else {}
        self.fmt = {i["id"]: ("triple" if ">>" in s["question"] else "question")
                    for i, s in zip(items, subs)} if self.benchmark else {}
        self.deps = {i["id"]: list(i.get("depends") or []) for i in items}

    def closure(self, oid: str) -> set[str]:
        out, todo = set(), [oid]
        while todo:
            o = todo.pop()
            if o not in out:
                out.add(o)
                todo += self.deps.get(o, [])
        return out

    def read_before(self, idx: int, step: int) -> set[int]:
        """Paragraph ids shown by searches logged before event `idx` and made before turn `step`."""
        return {h["idx"] for r in self.events[:idx] if r["kind"] == "search" and r["step"] < step for h in r["hits"]}

    def gold_read(self, oid: str, read: set[int]) -> bool:
        return all(self.gp.get(o) in read for o in self.closure(oid))


def pct(a: int, n: int) -> str:
    return f"{a}/{n} ({100 * a / n:.0f}%)" if n else "0/0"


def audit(path: str, data: dict) -> None:
    runs = load_runs(path)
    qs = {t: Question(*data[t], lst) for t, lst in runs.items() if t in data}
    bench = sum(q.benchmark for q in qs.values())
    print(f"\n{'=' * 100}\n{path}\n  questions {len(qs)}, with item-level gold (benchmark contract) {bench}\n{'=' * 100}")

    dec = Counter()
    leases = defaultdict(Counter)
    missing_lease = defaultdict(Counter)
    items = defaultdict(Counter)
    sticky = Counter()
    prec = Counter()
    false_sup = Counter()
    after_gap = Counter()
    replay = Counter()
    totals = Counter()

    for t, q in qs.items():
        ev, gold = q.events, q.gold
        prev_ledger = None
        prev_judged_read: set[int] = set()
        for i, r in enumerate(ev):
            k = r["kind"]
            if k == "search":
                totals["searches"] += 1
            if k == "cglc_judge_skipped":
                totals["judge calls skipped (nothing new read)"] += 1
            if k == "cglc_start":
                lease = r["lease"]
                totals["leases"] += 1
                totals["1-search leases"] += lease["cap"] == 1
                _lease_outcome(q, i, ("first lease", lease["cap"]), lease["targets"], leases, missing_lease)
            if k != "cglc_checkpoint":
                continue
            totals["checkpoints"] += 1
            if (r.get("judge") or {}).get("calls"):
                totals["judge calls made"] += 1
            d, reasons, draft = r["decision"], r.get("reasons") or [""], r.get("draft")
            read = q.read_before(i, r["step"])

            # --- the decision itself
            if draft:
                ok = right_answer(gold, draft)
                if d == "ALLOW_FINALIZE":
                    dec[("ALLOW an answer", "right" if ok else "WRONG")] += 1
                else:
                    dec[(f"refuse an answer (then {d})", "right (answer was wrong)" if not ok else "WRONG (answer was right)")] += 1
            elif q.benchmark and d == "CONTINUE" and reasons[0] == "READY_NO_CANDIDATE":
                ok = all(q.gold_read(o, read) for o in q.items)
                dec[('"you have every item, answer now"', "right" if ok else "WRONG (some gold not read)")] += 1
            elif reasons[0] == "NOTHING_NEW_READ":
                dec[("lease renewed, nothing new read (no note)", "not scored")] += 1
            elif q.benchmark and d in ("CONTINUE", "REDIRECT") and r.get("lease") and r["lease"]["targets"]:
                ok = any(not q.gold_read(o, read) for o in r["lease"]["targets"])
                dec[(f"{d} naming a gap", "right (a named item is missing)" if ok else "WRONG (all named items' gold read)")] += 1
                nxt = next((x for x in ev[i + 1:] if x["kind"] == "search"), None)
                earlier = [query_tokens(x["query"]) for x in ev[:i] if x["kind"] == "search"]
                if nxt and earlier:
                    rep = any(jaccard(query_tokens(nxt["query"]), e) >= 0.5 for e in earlier)
                    after_gap[("note was right" if ok else "note was WRONG",
                               "next search repeats an earlier query" if rep else "next search is new")] += 1
            elif q.benchmark and d == "VERIFY":
                vs = [o for o in (r.get("verify") or []) if o in q.gv]
                ok = any(not value_right(r["ledger"][o]["value"], q.gv[o]) for o in vs)
                dec[("VERIFY (mid-run)", "right (a doubted value is wrong)" if ok else "WRONG (doubted values are right)")] += 1
            elif d in ("REPORT_BLOCKED", "ASK_USER", "JUDGE_FAILED"):
                dec[(f"{d} (mid-run)", "WRONG on an answerable question" if d != "JUDGE_FAILED" else "judge unusable")] += 1

            if r.get("lease"):
                totals["leases"] += 1
                totals["1-search leases"] += r["lease"]["cap"] == 1
                _lease_outcome(q, i, (d, r["lease"]["cap"]), r["lease"]["targets"], leases, missing_lease)

            # --- score replay: CONTINUE's loop penalty only when stalled (plan fix 2, code part)
            s = r.get("scores") or {}
            if d == "REDIRECT" and s.get("CONTINUE", {}).get("feasible"):
                replay[_replay(s, r.get("stalled", False))] += 1

            # --- the judge's item reports (only where a judge call was really made)
            if not q.benchmark or "ledger" not in r or not (r.get("judge") or {}).get("calls"):
                if "ledger" in r:
                    prev_ledger = r["ledger"]
                continue
            kind = "answer check" if draft else "mid-run check"
            led = r["ledger"]
            for pos, o in enumerate(q.items):
                st = led[o]["status"]
                if st == "SUPPORTED":
                    prec["value right" if value_right(led[o]["value"], q.gv[o]) else "value WRONG"] += 1
                if not q.gold_read(o, read):
                    if st == "SUPPORTED":
                        false_sup["SUPPORTED although its gold was not read"] += 1
                    continue
                items[(kind, "all")][st] += 1
                if pos == 0 or not q.deps[o]:
                    where = "first / independent item"
                elif all(led.get(x, {}).get("status") == "SUPPORTED" for x in q.deps[o]):
                    where = "later item, dependencies SUPPORTED"
                else:
                    where = "later item, a dependency NOT supported"
                items[(q.fmt[o], where)][st] += 1
                before = prev_ledger[o]["status"] if prev_ledger else "none (first look)"
                seen_before = q.gp[o] in prev_judged_read
                if before == "UNSEEN" and seen_before:
                    sticky["UNSEEN before, gold already read at the last judge call"] += st == "UNSEEN"
                    sticky["  n"] += 1
                elif before in ("none (first look)", "UNSEEN") and not seen_before:
                    sticky["first time the gold is shown to the judge"] += st == "UNSEEN"
                    sticky["  n first"] += 1
            prev_ledger = led
            prev_judged_read = read

    print("\n1. DECISIONS AGAINST GOLD")
    groups = defaultdict(dict)
    for (what, verdict), n in dec.items():
        groups[what][verdict] = n
    for what in sorted(groups):
        tot = sum(groups[what].values())
        parts = ", ".join(f"{v} {n}" for v, n in sorted(groups[what].items()))
        print(f"  {what:44} n={tot:4}   {parts}")

    print("\n2. LEASES (window = until the next checkpoint)")
    print(f"  {'lease':34} {'n':>4}  searches  target gold read  item rose next  answer next")
    for lab, o in sorted(leases.items(), key=lambda x: -x[1]["n"]):
        n = o["n"]
        gold = pct(o['gold'], o['bench']) if o['bench'] else "-"
        print(f"  {str(lab):34} {n:4}  {o['searches'] / n:8.2f}  {gold:>16}  {pct(o['rose'], n):>14}  {pct(o['answer'], n):>11}")
    if missing_lease:
        print("  leases whose named target really was missing: did the lease read its gold?")
        for lab, o in sorted(missing_lease.items()):
            print(f"    {str(lab):32} {pct(o['found'], o['n'])}")
    print(f"  1-search leases: {pct(totals['1-search leases'], totals['leases'])};  checkpoints {totals['checkpoints']}, "
          f"judge calls made {totals['judge calls made']}, skipped {totals['judge calls skipped (nothing new read)']}, "
          f"searches {totals['searches']}")

    if items:
        print("\n3. JUDGE: items whose gold was read (status after the ledger's code checks)")
        for key in sorted(items):
            c = items[key]
            n = sum(c.values())
            print(f"  {' / '.join(key):58} n={n:4}  " + "  ".join(f"{s} {100 * c[s] / n:.0f}%" for s in ("SUPPORTED", "PARTIAL", "UNSEEN")))
        print(f"  stickiness: UNSEEN kept although gold was already read at the last judge call: "
              f"{pct(sticky['UNSEEN before, gold already read at the last judge call'], sticky['  n'])};  "
              f"UNSEEN on the first look at the gold: {pct(sticky['first time the gold is shown to the judge'], sticky['  n first'])}")
        print(f"  precision of SUPPORTED values: {pct(prec['value right'], prec['value right'] + prec['value WRONG'])};  "
              f"SUPPORTED although its gold was not read: {false_sup['SUPPORTED although its gold was not read']}")

    if after_gap:
        print("\n4. WHAT THE WORKER DID AFTER A GAP NOTE")
        for k, n in sorted(after_gap.items()):
            print(f"  {n:4}  {k[0]:16} {k[1]}")

    if replay:
        print("\n5. SCORE REPLAY: REDIRECT decisions if CONTINUE's -0.3 applied only when stalled (code-only part of fix 2)")
        for k, n in sorted(replay.items()):
            print(f"  {n:4}  would be {k}")


def _lease_outcome(q: Question, i: int, label, targets, leases, missing_lease) -> None:
    ev = q.events
    j = next((x for x in range(i + 1, len(ev)) if ev[x]["kind"] == "cglc_checkpoint"), len(ev))
    before = {h["idx"] for r in ev[:i] if r["kind"] == "search" for h in r["hits"]}
    searches = [r for r in ev[i + 1:j] if r["kind"] == "search"]
    new = {h["idx"] for r in searches for h in r["hits"]} - before
    nxt = ev[j] if j < len(ev) else None
    o = leases[label]
    o["n"] += 1
    o["searches"] += len(searches)
    o["answer"] += bool(nxt and nxt.get("draft"))
    o["rose"] += bool(nxt and (nxt.get("eff_support") or 0) > 0)
    if q.benchmark:
        o["bench"] += 1
        tg = {q.gp[t] for t in targets if t in q.gp}
        o["gold"] += bool(new & tg)
        step = ev[i].get("step", 0)
        read = q.read_before(i, step + 1)
        miss = [t for t in targets if t in q.gp and q.gp[t] not in read]
        if miss and label[0] != "first lease":
            m = missing_lease[label]
            m["n"] += 1
            m["found"] += bool(new & {q.gp[t] for t in miss})


def _replay(s: dict, stalled: bool) -> str:
    """The decision `policy.decide` would make from the logged score terms, with L = stalled only."""
    eps = 0.05
    r = lambda u, d: max(0.0, u) / (d + eps)  # noqa: E731
    out = {}
    for a in ("VERIFY", "REDIRECT", "CONTINUE"):
        x = s.get(a) or {}
        if not x.get("feasible"):
            continue
        u = x["u"]
        if a == "CONTINUE":
            u = u + 0.3 * x.get("L", 0) - 0.3 * (1.0 if stalled else 0.0)
        out[a] = r(u, x["d"])
    if not out:
        return "no feasible action"
    best = max(out, key=lambda a: (out[a], -("VERIFY", "REDIRECT", "CONTINUE").index(a)))
    if out[best] > 0:
        return best
    if "VERIFY" in out:
        return "VERIFY (fallback)"
    if "REDIRECT" in out and stalled:
        return "REDIRECT (fallback)"
    return "CONTINUE (fallback)"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("runs", nargs="+")
    ap.add_argument("--data", default="data/musique_dev_100.jsonl")
    a = ap.parse_args()
    data = load_gold(a.data)
    for path in a.runs:
        audit(path, data)


if __name__ == "__main__":
    main()
