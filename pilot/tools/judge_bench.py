"""Test the checkpoint judge offline: rebuild each saved judge input (packet) from a MuSiQue `cglc` trace, call the
judge with a prompt variant on exactly that input, and score its report against gold. No worker runs.

READ-ONLY for the code under test and diagnosis only: it reads GOLD, so it lives in pilot/tools/, outside
`tracelog.code_version()`. Never import it from the worker, the controller or the judge.

Run from the `pilot` folder:
  py tools/judge_bench.py RUN.jsonl --dry                 rebuild every packet; say how many match a saved reply
  py tools/judge_bench.py RUN.jsonl --variants A,B,C       run variants (A = the current prompt, answered from cache)
  py tools/judge_bench.py RUN.jsonl --variants D --answers-only
  py tools/judge_bench.py RUN.jsonl --variants O,A --any-contract   also contracts that are not the benchmark's
                                                                     (scored by the answer-check outcome only)

Variants (plan: old archive stale odnt use/musique-full-contracts-long-plan-2026-12-14.md, section 4.2). Join letters with '+' to combine them, e.g. B+E+F.
  A  the current prompt and packet
  O  the packet as built before 2026-12-14 (old UNSEEN/PARTIAL rows shown): the baseline, and what traces made
     before that date reproduce against
  B  the line "Keep an item's earlier status unless the paragraphs now show it was wrong." removed
  C  ledger rows of items that are not SUPPORTED shown as OPEN (no old status, value or quote). Adopted in
     checkpoint.build_packet on 2026-12-14, so on packets of the current code C changes nothing and A already has it.
  H, I and D did not help (reports/judge_bench_H.txt, _I.txt, _D.txt); B, E, F, G neither (judge_bench_singles.txt).
  E  the 'X >> relation' notation explained in the prompt
  F  item texts rewritten by data/musique_relations.json (the form the MuSiQue-Full suite will use)
  G  alternative angle asked whenever an item is open; progress asked per lease size (CONTINUE = up to 3 searches,
     REDIRECT = 1 search on the angle)
  H  a paragraph that points to the value without stating it outright: SUPPORTED with that quote, listed in
     weak_items (so VERIFY can check it); UNSEEN only when no paragraph read is about the item
  I  a `chain` field first (a forward trace: for each item in order, the paragraph that states it), and per item
     the quote written before the status: the same tool shape as the backward check, run on every call
  D  backward_check (answer checks only; it already exists in policy.Config)

Each report is applied to the REAL ledger state before that call (one-step counterfactual): the ledger's code checks
run as in the controller, and the statuses after them are scored. Later turns are not simulated.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import checkpoint  # noqa: E402
import musique  # noqa: E402
from cglc import CGLC  # noqa: E402
from contract import Contract, Obligation  # noqa: E402
from decision_audit import Question, load_gold, load_runs, right_answer, value_right, pct  # noqa: E402
from ledger import Ledger, Receipt  # noqa: E402
from policy import Config  # noqa: E402
from runner import add_client_args, connect_models  # noqa: E402
from task import Hit  # noqa: E402

KEEP_LINE = "- Keep an item's earlier status unless the paragraphs now show it was wrong.\n"
TRIPLES = ("Items may be written as templates: 'A >> place of death' means 'the place of death of A'; "
           "'#2 >> country' means 'the country of the value of item 2'. The paragraph does not have to use the "
           "template's words.\n")
OLD_ALT = ("alternative: if the current approach is not working and you can "
           "see a different angle, one short sentence describing the angle (no exact search query and no "
           "answer); otherwise an empty string.")
NEW_ALT = ("alternative: if any item is not SUPPORTED and you can see a different angle on it than the searches so "
           "far, one short sentence describing the angle (no exact search query and no answer); otherwise an empty "
           "string.")
OLD_PROGRESS = ("progress_*: how much one more short, bounded effort of that kind (CONTINUE the "
                "same direction, VERIFY the weak items, REDIRECT to the alternative angle) would advance the "
                "open items: LOW, MEDIUM or HIGH.")
NEW_PROGRESS = ("progress_*: how much each option would advance the open items: CONTINUE = up to 3 more searches in "
                "the current direction, VERIFY = re-checking the weak items, REDIRECT = 1 search on the alternative "
                "angle: LOW, MEDIUM or HIGH.")

OLD_UNSEEN = "- UNSEEN: nothing relevant has been read. Use paragraph_id -1 and an empty quote.\n"
NEW_UNSEEN = ("- If a paragraph points to the value without stating it outright (for example 'the Calder drummer Mira "
              "Voss' for Mira Voss's place of birth), report the item SUPPORTED with that quote and also list its id "
              "in weak_items, so it can be checked.\n"
              "- UNSEEN: no paragraph read is about this item at all. Use paragraph_id -1 and an empty quote.\n")

CHAIN = "In the field `chain`, first write, item by item in order, which paragraph states it " \
        "and the value, at most 80 words; then fill in the items.\n"


def forward_tool() -> dict:
    tool = checkpoint._draft_tool()
    tool["function"]["parameters"]["properties"]["chain"]["description"] = (
        "The forward trace: for each item in order, the paragraph id that states it and the value, at most 80 words.")
    return tool


def system_for(flags: set[str]) -> str:
    s = checkpoint.SYSTEM
    for old in (KEEP_LINE, OLD_ALT, OLD_PROGRESS, OLD_UNSEEN):
        assert old in s, f"the judge prompt changed; this bench no longer matches it: {old[:40]!r}"
    if "B" in flags:
        s = s.replace(KEEP_LINE, "")
    if "E" in flags:
        anchor = "if the paragraphs do not state it, it is not established.\n"
        assert anchor in s
        s = s.replace(anchor, anchor + TRIPLES)
    if "G" in flags:
        s = s.replace(OLD_ALT, NEW_ALT).replace(OLD_PROGRESS, NEW_PROGRESS)
    if "H" in flags:
        s = s.replace(OLD_UNSEEN, NEW_UNSEEN)
    if "I" in flags:
        s = s.replace("Report with report_checkpoint, covering every item.",
                      CHAIN + "Report with report_checkpoint, covering every item.")
    return s


_ROW = re.compile(r"^(o\d+): (UNSEEN|PARTIAL)\b.*$")


def show_old_rows(packet: str, contract: Contract, ledger: Ledger) -> str:
    """The ledger section as checkpoint.build_packet wrote it before 2026-12-14."""
    rows = ["LEDGER SO FAR:"]
    for o in contract.obligations:
        e = ledger.entries[o.id]
        row = f"{o.id}: {e.status}"
        if e.value:
            row += f"  value={e.value!r}"
        if e.receipts:
            row += "  evidence: " + " | ".join(f"[id={r.paragraph_id}] \"{r.quote}\"" for r in e.receipts)
        if e.contradiction:
            row += f"  CONTRADICTION: {e.note}"
        rows.append(row)
    lines = packet.split("\n")
    start = next(i for i, x in enumerate(lines) if x.startswith("LEDGER SO FAR"))
    end = lines.index("", start)
    return "\n".join(lines[:start] + rows + lines[end:])


def hide_open(packet: str) -> str:
    out, in_ledger = [], False
    for line in packet.split("\n"):
        if line == "LEDGER SO FAR:":
            in_ledger = True
            out.append("LEDGER SO FAR (OPEN = not established yet; judge it from the paragraphs):")
            continue
        if in_ledger and not line:
            in_ledger = False
        out.append(_ROW.sub(r"\1: OPEN", line) if in_ledger else line)
    return "\n".join(out)


@dataclass
class Case:
    """One real judge call, rebuilt."""
    task: str
    index: int                  # position of the checkpoint record in the task's events
    record: dict
    contract: Contract
    prior: dict                 # ledger record before the call ({} = fresh)
    receipts: list              # receipts before the call
    searches: list              # (step, query, ids) read
    paragraphs: list            # Hit, in the order the controller gives them
    draft: str | None
    lease_text: str
    read: set
    prev_judged_read: set
    cfg: dict


def contract_of(start: dict) -> Contract:
    c = start["contract"]
    items = tuple(Obligation(i["id"], i["text"], i["kind"], tuple(i.get("depends") or ())) for i in c["items"])
    return Contract(c["goal"], items, c["answer_schema"], tuple(c.get("duties") or ()),
                    tuple(c.get("blockers") or ()), source=c["source"])


def build_cases(events: list[dict], task: dict) -> list[Case]:
    start = next((r for r in events if r["kind"] == "cglc_start"), None)
    if start is None:
        return []
    contract = contract_of(start)
    text = {p["idx"]: p for p in task["paragraphs"]}
    cases, prior, receipts, lease, prev_judged_read = [], {}, [], start["lease"], set()
    for i, r in enumerate(events):
        if r["kind"] != "cglc_checkpoint":
            continue
        if "ledger" in r and (r.get("judge") or {}).get("calls"):
            read_acts = [x for x in events[:i] if x["kind"] == "search" and x["step"] < r["step"]]
            paras: dict = {}
            for a in read_acts:
                for h in a["hits"]:
                    p = text[h["idx"]]
                    paras.setdefault(h["idx"], Hit(h["idx"], p["title"], p["text"], 0.0))
            lt = f"{lease['intent']} {', '.join(lease['targets']) or 'the final answer'}; up to {lease['cap']} searches"
            read = set(paras)
            cases.append(Case(r["task"], i, r, contract, prior, receipts,
                              [(a["step"], a["query"], tuple(h["idx"] for h in a["hits"])) for a in read_acts],
                              list(paras.values()), r.get("draft"), lt, read, prev_judged_read, start["config"]))
            prev_judged_read = read
        if "ledger" in r:
            prior, receipts = r["ledger"], r.get("receipts") or []
        if r.get("lease"):
            lease = r["lease"]
    return cases


def ledger_from(case: Case, contract: Contract) -> Ledger:
    cfg = case.cfg
    led = Ledger(contract, cfg["max_receipts"], cfg["quote_min_overlap"], cfg["value_min_share"])
    for oid, e in case.prior.items():
        ent = led.entries[oid]
        ent.status, ent.value, ent.contradiction = e["status"], e["value"], e["contradiction"]
    for x in case.receipts:
        led.entries[x["item"]].receipts.append(Receipt(x["item"], x["paragraph"], x["quote"], x["checkpoint"],
                                                       x.get("proposition", ""), x.get("relation", "supports"),
                                                       x.get("strength", 1.0)))
    return led


def rewritten(contract: Contract) -> Contract:
    return replace(contract, obligations=tuple(replace(o, text=musique.rewrite_item(o.text)) for o in contract.obligations))


def packet_for(case: Case, flags: set[str]) -> tuple[str, Contract]:
    contract = rewritten(case.contract) if "F" in flags else case.contract
    led = ledger_from(case, contract)
    pkt = checkpoint.build_packet(contract, led, case.searches, case.paragraphs, case.draft, case.lease_text)
    if "O" in flags:
        pkt = show_old_rows(pkt, contract, led)
    return (hide_open(pkt) if "C" in flags else pkt), contract


def cache_hit(client, case: Case, salt: str, extra: dict | None) -> bool:
    """The saved reply exists for this packet as built now or as built before 2026-12-14 (variant O)."""
    for flags in (set(), {"O"}):
        pkt, _ = packet_for(case, flags)
        messages = [{"role": "system", "content": checkpoint.SYSTEM}, {"role": "user", "content": pkt}]
        if client._cache_path(client._payload(messages, [checkpoint.TOOL], extra), salt).exists():
            return True
    return False


def judge_one(client, case: Case, flags: set[str], salt: str, extra: dict | None):
    pkt, contract = packet_for(case, flags)
    backward = "D" in flags and case.draft is not None
    return checkpoint.run_checkpoint(client, pkt, contract, has_draft=case.draft is not None, salt=salt,
                                     extra=extra, backward=backward), contract


def score(results, qs: dict) -> dict:
    """results: [(case, judgment, contract)]. Statuses are taken after the ledger's code checks."""
    m = defaultdict(Counter)
    for case, j, contract in results:
        q = qs[case.task]
        m["calls"]["n"] += 1
        if not j.ok:
            m["calls"]["unusable"] += 1
            continue
        led = ledger_from(case, contract)
        texts = {h.idx: f"{h.title}. {h.text}" for h in case.paragraphs}
        led.update(j.items, texts, case.record.get("checkpoint", 0), {h.idx: h.title for h in case.paragraphs})
        if not q.benchmark:                     # items do not line up with gold: only the answer check is scored
            if case.draft is not None:
                m["gate"][_gate(case, j, contract, led, texts, q)] += 1
            continue
        st = {o: led.entries[o].status for o in q.items}
        kind = "answer" if case.draft is not None else "mid-run"
        for pos, o in enumerate(q.items):
            if st[o] == "SUPPORTED":
                good = "right" if value_right(led.entries[o].value, q.gv[o]) else "wrong"
                m["precision"][good] += 1
                m["precision " + ("weak" if o in j.weak else "not weak")][good] += 1
            if not q.gold_read(o, case.read):
                m["false supported"]["n"] += 1
                m["false supported"]["supported"] += st[o] == "SUPPORTED"
                continue
            m[f"recall {kind}"][st[o]] += 1
            if pos == 0 or not q.deps[o]:
                where = "first"
            elif all(st.get(x) == "SUPPORTED" for x in q.deps[o]):
                where = "later, deps supported"
            else:
                where = "later, a dep not supported"
            m[f"recall {q.fmt[o]} {where}"][st[o]] += 1
            before = case.prior.get(o, {}).get("status", "UNSEEN")
            if before == "UNSEEN" and q.gp[o] in case.prev_judged_read:
                m["sticky"]["n"] += 1
                m["sticky"]["kept UNSEEN"] += st[o] == "UNSEEN"
        # the gaps the controller would name next: open items whose dependencies are supported
        ready = [o for o in q.items if st[o] != "SUPPORTED" and all(st.get(x) == "SUPPORTED" for x in q.deps[o])]
        if kind == "mid-run" and ready:
            m["gap named"]["n"] += 1
            m["gap named"]["all named gaps already read"] += all(q.gold_read(o, case.read) for o in ready)
        if kind == "mid-run":
            new_gold = any(q.gp[o] in case.read and q.gp[o] not in case.prev_judged_read for o in q.items)
            m["productive"]["n"] += 1
            m["productive"]["agrees with gold"] += bool(j.productive) == new_gold
            m["direction"]["n"] += 1
            m["direction"]["angle given"] += bool(j.alternative.strip())
            lv = {"LOW": 0, "MEDIUM": 1, "HIGH": 2}
            m["direction"]["REDIRECT rated above CONTINUE"] += lv[j.progress["REDIRECT"]] > lv[j.progress["CONTINUE"]]
        else:
            m["gate"][_gate(case, j, contract, led, texts, q)] += 1
    return m


def _gate(case, j, contract, led, texts, q) -> str:
    ctl = CGLC(None, contract)
    ctl.ledger = led
    passes = (not led.unresolved() and not led.contradictions() and j.draft_matches_final is True
              and ctl._grounded(case.draft, texts))
    ok = right_answer(q.gold, case.draft)
    return ("allow" if passes else "refuse") + (" a right answer" if ok else " a wrong answer")


def report(name: str, m: dict) -> None:
    def rec(key):
        c = m.get(key, Counter())
        n = sum(c.values())
        return f"{100 * c['SUPPORTED'] / n:3.0f}% sup {100 * c['UNSEEN'] / n:3.0f}% unseen (n={n})" if n else "-"
    print(f"\n--- variant {name}: {m['calls']['n']} calls, {m['calls']['unusable']} unusable")
    print(f"  recall, gold read      mid-run: {rec('recall mid-run')}    answer checks: {rec('recall answer')}")
    for fmt in ("question", "triple"):
        print(f"  {fmt:8} first: {rec(f'recall {fmt} first')}   later, deps supported: {rec(f'recall {fmt} later, deps supported')}")
    s, p, f = m["sticky"], m["precision"], m["false supported"]
    print(f"  sticky (UNSEEN kept, gold read at the last call): {pct(s['kept UNSEEN'], s['n'])}   "
          f"precision of SUPPORTED values: {pct(p['right'], p['right'] + p['wrong'])}   "
          f"SUPPORTED without gold read: {pct(f['supported'], f['n'])}")
    w, nw = m["precision weak"], m["precision not weak"]
    print(f"  precision, items listed weak: {pct(w['right'], w['right'] + w['wrong'])}   "
          f"not listed weak: {pct(nw['right'], nw['right'] + nw['wrong'])}")
    g, pr, d = m["gap named"], m["productive"], m["direction"]
    print(f"  mid-run: next gap note would name only already-read items: {pct(g['all named gaps already read'], g['n'])}   "
          f"'productive' agrees with gold: {pct(pr['agrees with gold'], pr['n'])}")
    print(f"           angle given: {pct(d['angle given'], d['n'])}   REDIRECT rated above CONTINUE: "
          f"{pct(d['REDIRECT rated above CONTINUE'], d['n'])}")
    gt = m["gate"]
    if gt:
        print("  answer checks: " + ", ".join(f"{k} {v}" for k, v in sorted(gt.items())))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run")
    ap.add_argument("--data", default="data/musique_dev_100.jsonl")
    ap.add_argument("--variants", default="A")
    ap.add_argument("--dry", action="store_true", help="rebuild the packets and check them against the cache only")
    ap.add_argument("--answers-only", action="store_true", help="only the answer checks (for variant D)")
    ap.add_argument("--any-contract", action="store_true",
                    help="also contracts that are not the benchmark's (answer-check outcome only)")
    ap.add_argument("--workers", type=int, default=12)
    ap.add_argument("--save", default="", help="write the scores of every variant to this JSON file")
    add_client_args(ap)
    a = ap.parse_args()

    data = load_gold(a.data)
    runs = load_runs(a.run)
    qs = {t: Question(*data[t], ev) for t, ev in runs.items() if t in data}
    cases = [c for t, ev in runs.items() if t in qs and (qs[t].benchmark or a.any_contract)
             for c in build_cases(ev, data[t][0])]
    if a.answers_only:
        cases = [c for c in cases if c.draft is not None]
    judge_model = next(r["judge_model"] for ev in runs.values() for r in ev if r["kind"] == "run_start")
    cfg = Config.make({})
    salt, extra = cfg.salt, cfg.judge_extra()
    print(f"{len(cases)} judge calls rebuilt from {a.run} ({sum(c.draft is not None for c in cases)} answer checks); "
          f"judge model in the trace: {judge_model}")

    keys = connect_models(a, print)
    client = next((c.judge for k in keys for c in k.clients.values() if getattr(c, "judge", None)), None)
    if client is None or client.model != judge_model:
        raise SystemExit(f"no client for the trace's judge model {judge_model}")
    hits = sum(cache_hit(client, c, salt, extra) for c in cases)
    print(f"reproduction: {hits} of {len(cases)} rebuilt packets match a saved judge reply exactly")
    if a.dry:
        return
    if hits < 0.9 * len(cases):
        raise SystemExit("stopping: fewer than 90% of the packets reproduce, so the rebuild is not trustworthy")

    saved = {}
    for name in a.variants.split(","):
        flags = set(name.split("+"))
        unknown = flags - set("ABCDEFGHIO")
        if unknown:
            raise SystemExit(f"unknown variant letter(s) {sorted(unknown)}")
        sysmsg = system_for(flags)
        old, old_tool = checkpoint.SYSTEM, checkpoint.TOOL
        checkpoint.SYSTEM = sysmsg              # run_checkpoint reads both at call time; variants run one after another
        if "I" in flags:
            checkpoint.TOOL = forward_tool()
        t0 = time.time()
        try:
            with ThreadPoolExecutor(a.workers) as pool:
                out = list(pool.map(lambda c: (c, *judge_one(client, c, flags, salt, extra)), cases))
        finally:
            checkpoint.SYSTEM, checkpoint.TOOL = old, old_tool
        results = [(c, j, k) for c, j, k in out]
        m = score(results, qs)
        report(f"{name}  ({time.time() - t0:.0f} s)", m)
        saved[name] = {k: dict(v) for k, v in m.items()}
    if a.save:
        Path(a.save).write_text(json.dumps(saved, indent=1, default=str), encoding="utf-8")
        print(f"\nscores written to {a.save}")


if __name__ == "__main__":
    main()
