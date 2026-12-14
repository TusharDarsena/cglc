"""Step 8: the post-check arm, computed from a finished `forced` trace (plan musique-full-contracts.md, section 8).

  py 08_postcheck.py --trace runs/mf-dev/forced16_..._mfdev.jsonl --data data/musique_full_dev_100.jsonl
  py 08_postcheck.py --trace ... --data ... --contracts-from runs/mf-dev/cglc16-extract_..._mfdev.jsonl --tag extract

What it is: the `forced` run, then ONE call to the same judge model CGLC uses, on the run's final state (the
question, the contract, every paragraph the worker read and its final answer), with the same packet, prompt and
gate as CGLC's own answer check. The answer is labelled verified or NOT VERIFIED; the worker is never told.
Why: CGLC's notes carry the 120B judge's reading to a 30B worker, so part of a CGLC gain could be "a bigger model
read it too". This arm is that bigger model, read once at the end. If it matches CGLC, the mid-run work adds nothing.

The contract is the benchmark's (the suite's for MuSiQue-Full rows, as the cglc-benchmark arm gets), or, with
--contracts-from, the one a cglc trace logged per question (so post-check and cglc-extract use the same items).
Output: a trace like any arm's (arm "postcheck"), the forced run's events with its run_end relabelled, plus one
`postcheck` event per question carrying the judge's report and cost. 04_analyze reads it like any other arm.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import musique as mq  # noqa: E402
from cglc import CGLC  # noqa: E402
from checkpoint import build_packet, run_checkpoint  # noqa: E402
from contract import Contract, Obligation, from_texts  # noqa: E402
from ledger import Ledger  # noqa: E402
from policy import Config  # noqa: E402
from runner import Pool, add_client_args, connect_models, run_pools, trace_path  # noqa: E402
from task import Hit  # noqa: E402
from tracelog import Trace, read_trace  # noqa: E402

LEASE_TEXT = "none: the run has ended; check its final answer"


def last_runs(path: str) -> dict[str, list[dict]]:
    """{task: the events of its latest run}. A task run again in the same file (a resumed stage): the later run wins."""
    runs: dict[str, list[dict]] = {}
    for e in read_trace(path):
        task = e.get("task")
        if task is None:
            continue
        if e["kind"] == "run_start":
            runs[task] = []
        if task in runs:
            runs[task].append(e)
    return {t: ev for t, ev in runs.items() if any(e["kind"] == "run_end" for e in ev)}


def logged_contracts(path: str) -> dict[str, Contract]:
    out = {}
    for e in read_trace(path):
        if e["kind"] == "cglc_start":
            c = e["contract"]
            out[e["task"]] = Contract(c["goal"], tuple(Obligation(i["id"], i["text"], i["kind"], tuple(i.get("depends") or ()))
                                                       for i in c["items"]),
                                      c["answer_schema"], tuple(c.get("duties") or ()), tuple(c.get("blockers") or ()),
                                      source=c["source"])
    return out


def benchmark_contract(task, gold) -> Contract:
    texts = [d["question"] for d in gold.sub_questions]
    if mq.FULL_TAG in gold.tags:
        return mq.suite_contract(task.question, texts)
    return from_texts(task.question, texts, source="benchmark")


def check(judge, task, contract: Contract, events: list[dict], cfg: Config) -> dict:
    """The verdict on the run's final answer, by CGLC's own gate on one judge call."""
    end = next(e for e in reversed(events) if e["kind"] == "run_end")
    answer = end.get("answer")
    if not answer:
        return {"verified": False, "reasons": ["NO_ANSWER"], "calls": 0, "prompt": 0, "completion": 0, "latency_s": 0.0}
    text = {p.idx: p for p in task.paragraphs}
    read = [e for e in events if e["kind"] == "search" and e["step"] < end["steps"]]      # what a model call read
    paras: dict = {}
    for s in read:
        for h in s["hits"]:
            p = text[h["idx"]]
            paras.setdefault(h["idx"], Hit(p.idx, p.title, p.text, 0.0))
    ctl = CGLC(None, contract)                  # only for its ledger settings and its grounding test
    led = Ledger(contract, cfg.max_receipts, cfg.quote_min_overlap, cfg.value_min_share)
    ctl.ledger = led
    hits = list(paras.values())[-cfg.max_packet_paragraphs:]
    packet = build_packet(contract, led, [(s["step"], s["query"], tuple(h["idx"] for h in s["hits"])) for s in read],
                          hits, answer, LEASE_TEXT)
    j = run_checkpoint(judge, packet, contract, has_draft=True, salt=cfg.salt, extra=cfg.judge_extra(),
                       backward=cfg.backward_check)
    cost = {"calls": j.calls, "prompt": j.prompt_tokens, "completion": j.completion_tokens, "latency_s": j.latency_s}
    if not j.ok:
        return {"verified": False, "reasons": ["JUDGE_FAILED"], "problem": j.problem, **cost}
    texts = {h.idx: f"{h.title}. {h.text}" for h in hits}
    led.update(j.items, texts, 1, {h.idx: h.title for h in hits})
    reasons = ((["EVIDENCE_GAP"] if led.unresolved() else []) + (["CONTRADICTION"] if led.contradictions() else [])
               + ([] if j.draft_matches_final is True else ["ANSWER_MISMATCH"])
               + ([] if ctl._grounded(answer, texts) else ["ANSWER_UNGROUNDED"]))
    return {"verified": not reasons, "reasons": reasons, "unresolved": led.unresolved(),
            "ledger": {o.id: {"status": led.status(o.id), "value": led.entries[o.id].value} for o in contract.obligations},
            **cost}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--trace", required=True, help="a finished `forced` trace")
    ap.add_argument("--data", required=True)
    ap.add_argument("--contracts-from", default=None, help="a cglc trace whose logged contracts to use (e.g. extract)")
    ap.add_argument("--tag", default="benchmark", help="names the output file, as 03_smoke_test --tag does")
    ap.add_argument("--out-dir", default=None, help="default: the forced trace's folder")
    ap.add_argument("--stamp", default=None, help="default: the forced trace's stamp")
    add_client_args(ap)
    a = ap.parse_args()
    sys.stdout.reconfigure(errors="replace")

    runs = last_runs(a.trace)
    starts = {t: next(e for e in ev if e["kind"] == "run_start") for t, ev in runs.items()}
    if {s.get("arm") for s in starts.values()} != {"forced"}:
        sys.exit("--trace must be a `forced` trace")
    tasks = {t.id: (t, g) for t, g in mq.load_jsonl(Path(a.data))}
    if missing := set(runs) - set(tasks):
        sys.exit(f"{len(missing)} task ids in the trace are not in {a.data}, e.g. {min(missing)}")
    contracts = logged_contracts(a.contracts_from) if a.contracts_from else \
        {t: benchmark_contract(*tasks[t]) for t in runs}
    if missing := set(runs) - set(contracts):
        sys.exit(f"{len(missing)} questions have no contract in {a.contracts_from}, e.g. {min(missing)}")
    cfg = Config.make({"salt": next(iter(starts.values())).get("salt") or "0"})
    cap = next(iter(starts.values()))["max_steps"]
    stem = Path(a.trace).stem
    stamp = a.stamp or stem.rsplit("_", 1)[-1]
    model = next(iter(starts.values()))["model"]
    out = trace_path(a.out_dir or Path(a.trace).parent, f"postcheck{cap}-{a.tag}", model, stamp)
    if out.exists():
        out.unlink()                            # rebuilt from the forced trace each time; the judge replies come from the cache
    trace = Trace(out)
    results: dict[str, dict] = {}

    def run(task, client):
        judge = getattr(client, "judge", None)
        if judge is None:
            raise SystemExit("no judge model configured (NVIDIA_MODEL_judge): the post-check must use CGLC's judge")
        return check(judge, task, contracts[task.id], runs[task.id], cfg)

    def on_outcome(o):
        if o.result is not None:
            results[o.job.task.id] = o.result

    keys = connect_models(a, print)[0]
    judge_model = getattr(next(iter(keys.clients.values())), "judge", None)
    pool = Pool(keys.model, keys.clients, keys.concurrency, [tasks[t] for t in runs], run, on_outcome=on_outcome, log=print)
    run_pools([pool], print)

    for t, ev in runs.items():
        r = results.get(t)
        for e in ev:
            fields = {k: v for k, v in e.items() if k not in ("t", "kind")}
            if e["kind"] == "run_start":
                fields.update(arm="postcheck", judge_model=getattr(judge_model, "model", None))
            if e["kind"] == "run_end":
                trace.event("postcheck", task=t, contract=contracts[t].describe(),
                            **({k: v for k, v in r.items() if k not in ("calls", "prompt", "completion", "latency_s")}
                               if r else {"verified": False, "reasons": ["NOT_CHECKED"]}),
                            cost={k: r[k] for k in ("calls", "prompt", "completion", "latency_s")} if r else None)
                if fields.get("outcome") != "error":
                    ok = bool(r and r["verified"])
                    fields["outcome"] = "submitted" if ok else ("blocked" if fields.get("answer") else fields["outcome"])
                    if not ok and fields.get("answer"):
                        fields["unverified"] = "post-check: " + ", ".join(r["reasons"] if r else ["NOT_CHECKED"])
            trace.event(e["kind"], **fields)
    n_ok = sum(bool(r["verified"]) for r in results.values())
    print(f"post-check: {len(results)} of {len(runs)} runs checked, {n_ok} verified; wrote {out}")


if __name__ == "__main__":
    main()
