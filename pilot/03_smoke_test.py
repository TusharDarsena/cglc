"""Step 3: run one arm over the sample, on several API keys at once.

  py 03_smoke_test.py --n 100 --arm base
  py 03_smoke_test.py --n 100 --arm budget
  py 03_smoke_test.py --n 100 --arm forced
  py 03_smoke_test.py --n 100 --arm base --max-steps 16

CGLC arms (cglc, cglc-nostall, cglc-noscore, cglc-gate, cglc-fixed, cglc-always):
  py 03_smoke_test.py --n 100 --arm cglc                       contract = MuSiQue's own sub-questions
  py 03_smoke_test.py --n 100 --arm cglc --contract extract    contract = one model call on the question
  py 03_smoke_test.py --n 100 --arm cglc --cglc-opt notes=false --cglc-opt short=2
"""
import argparse
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import musique as mq  # noqa: E402
from arms import ARMS  # noqa: E402
from contract import check_no_answers, contains_seq, from_texts, toks  # noqa: E402
from policy import Config  # noqa: E402
from runner import (Pool, add_client_args, connect_models, interleave_by_hops,  # noqa: E402
                    run_pools, trace_path)
from scoring import score_answer  # noqa: E402
from tracelog import Trace  # noqa: E402
from worker import MAX_STEPS, run_worker  # noqa: E402

PRINT = threading.Lock()


def say(*args):
    with PRINT:
        print(*args, flush=True)


def progress(total):
    done = 0

    def on_outcome(o):  # called by the pool under its own lock
        nonlocal done
        done += 1
        head = f"[{done:>3}/{total}] {o.profile:<3}{o.job.task.id:<30}"
        if o.result is None:
            say(head + f"ERROR  {o.error[:110]}")
            return
        r, gold = o.result, o.job.gold
        found = set(gold.supporting_idx) <= set(r.read)
        f1 = score_answer(r.answer, [gold.answer, *gold.aliases]).f1
        say(head + f"{r.outcome:<10}steps {r.steps:>2} srch {r.searches:>2} bad {r.invalid_turns} "
                   f"gold {'yes' if found else 'no ':<3} F1 {f1:4.2f}  {r.answer!r} | {gold.answer!r}")
    return on_outcome


def summarize(pool, path):
    say(f"\n=== {pool.model}: {sum(o.result is not None for o in pool.outcomes)}/{pool.total} finished, "
        f"{pool.elapsed / 60:.1f} min")
    for name, client in pool.clients.items():
        state = pool.state[name]
        say(f"  {name}: {state.done} questions, {state.errors} errors, {client.calls_made} HTTP calls, "
            f"{client.rate_limited} rate-limited{', RETIRED: ' + state.retired if state.retired else ''}")
        if client.rate_limited > 0.10 * max(1, client.calls_made):
            say("     >> over 10% of requests were 429: lower --rpm or add --global-rpm")
    say(f'  analyse: py 04_analyze.py --trace "{path}" --diagnose')


def benchmark_contracts(pairs):
    """{task id: Contract} built from the sub-question TEXTS only; no answer is read from Gold.
    Stops the run if any item text contains the final answer, an alias or an intermediate answer.
    An answer string that is already part of the question (the worker sees the question anyway) cannot
    be a leak through a sub-question, so it is not counted: without this, an alias such as 'in' or
    'India' for a question that contains those words would stop every run."""
    contracts, leaks = {}, []
    for task, gold in pairs:
        contract = from_texts(task.question, [d["question"] for d in gold.sub_questions], source="benchmark")
        in_question = toks(task.question)
        answers = [a for a in (gold.answer, *gold.aliases, *(d["answer"] for d in gold.sub_questions))
                   if not contains_seq(toks(a), in_question)]
        leaks += [f"{task.id}:{oid}" for oid in check_no_answers(contract, answers)]
        contracts[task.id] = contract
    n_items = sum(len(c.obligations) for c in contracts.values())
    say(f"contract leak check: {len(leaks)} of {n_items} sub-questions contain an answer string")
    if leaks:
        raise SystemExit(f"stopping: a contract would hand the controller an answer: {leaks[:10]}")
    return contracts


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", default="data/musique_dev_100.jsonl")
    ap.add_argument("--n", type=int, default=10, help="questions to run; 0 = all in --data")
    ap.add_argument("--arm", choices=sorted(ARMS), default="base")
    ap.add_argument("--max-steps", type=int, default=MAX_STEPS)
    ap.add_argument("--out-dir", default="runs")
    ap.add_argument("--contract", choices=("benchmark", "extract"), default="benchmark",
                    help="cglc arms only: benchmark = MuSiQue's sub-questions, extract = one model call per question")
    ap.add_argument("--cglc-opt", action="append", default=[], metavar="KEY=VALUE",
                    help="cglc arms only: override one setting from policy.Config (repeatable)")
    add_client_args(ap)
    a = ap.parse_args()
    sys.stdout.reconfigure(errors="replace")  # a stray unicode hyphen must not crash printing
    is_cglc = a.arm.startswith("cglc")
    if (a.cglc_opt or a.contract != "benchmark") and not is_cglc:
        raise SystemExit("--contract and --cglc-opt only apply to the cglc arms")
    options = dict(o.split("=", 1) for o in a.cglc_opt)
    if is_cglc:
        options.setdefault("salt", a.salt)   # the checkpoint calls follow the worker's replicate
        try:                                  # a typo in --cglc-opt should stop the run now, not fail every question
            Config.make({**ARMS[a.arm].defaults, **options})
        except ValueError as e:
            raise SystemExit(f"bad --cglc-opt: {e}")

    pairs = mq.load_jsonl(Path(a.data))
    if 0 < a.n < len(pairs):  # evenly spread over the whole file; --n 0 (or >= file size) means all
        pairs = [pairs[i * len(pairs) // a.n] for i in range(a.n)]
    pairs = interleave_by_hops(pairs)
    contracts = benchmark_contracts(pairs) if is_cglc and a.contract == "benchmark" else {}
    stamp = time.strftime("%Y%m%d_%H%M%S")

    jobs = []
    for keys in connect_models(a, say):
        path = trace_path(a.out_dir, f"{a.arm}{a.max_steps}", keys.model, stamp)
        trace = Trace(path)

        def run(task, client, trace=trace):
            controller = (ARMS[a.arm](client, contract=contracts.get(task.id), **options)
                          if is_cglc else ARMS[a.arm](client))
            return run_worker(task, client, trace, controller=controller,
                              max_steps=a.max_steps, salt=a.salt)

        pool = Pool(keys.model, keys.clients, keys.concurrency, pairs, run,
                    on_outcome=progress(len(pairs)), log=say)
        jobs.append((pool, trace, path))

    say(f"\nrunning {len(pairs)} questions, arm '{a.arm}', cap {a.max_steps} ...\n")
    try:
        run_pools([pool for pool, _, _ in jobs], say)
    finally:
        for _, trace, _ in jobs:
            trace.close()
    for pool, _, path in jobs:
        summarize(pool, path)


if __name__ == "__main__":
    main()
