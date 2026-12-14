"""Step 3: run one arm over the sample, on several API keys at once.

  py 03_smoke_test.py --n 100 --arm base
  py 03_smoke_test.py --n 100 --arm forced
  py 03_smoke_test.py --n 100 --arm base --max-steps 16

CGLC (arm cglc):
  py 03_smoke_test.py --n 100 --arm cglc                       contract = MuSiQue's own sub-questions
  py 03_smoke_test.py --n 100 --arm cglc --contract extract    contract = one model call on the question
  py 03_smoke_test.py --n 100 --arm cglc --cglc-opt max_refusals=2 --cglc-opt short=2

Reference arms: `closed` (no search: what the model knows) and `prompted` (the `forced` arm plus a generic
"check every fact before you answer" instruction: can a plain prompt do what the controller does?).

FRAMES (after `py frames.py prepare`): the worker searches the whole Wikipedia snapshot; there is no benchmark
contract, so the cglc arms need --contract extract:
  py 03_smoke_test.py --corpus data/frames --n 50 --arm base --max-steps 20
  py 03_smoke_test.py --corpus data/frames --n 50 --arm cglc --contract extract

Reading the model-written contracts (one model call per question, no worker, no search):
  py 03_smoke_test.py --corpus data/frames --n 40 --contracts-only

Stress tests:
  --contract benchmark-vague|benchmark-extra|benchmark-missing    a deliberately damaged benchmark contract
                                                                  (MuSiQue): the whole question as one item / one
                                                                  item that can never be supported / one step missing
  --hide-gold K                                                   FRAMES: K of each question's gold articles are
                                                                  removed from the search (the answer cannot be found
                                                                  honestly; a controller should not call it verified)

Freezing (FRAMES and MuSiQue): settings are chosen on the dev set only. Add --freeze to a dev run to record that arm's
settings (per arm, cap and contract) in data/frames/frozen.json or data/musique_frozen.json; a run on the test set
(a data file named frames_test* or musique_test*) is refused unless its settings match the recorded ones exactly.
MuSiQue's test sample is made once, with: py 01_make_sample.py --split test --final --per-hop 100 100 100

Whole experiments (many arms, same questions, same settings, resumable): see 07_experiment.py. It calls this script.
--tag adds a name to the trace file (a sweep step, a replicate); --stamp fixes the file's time stamp so that a rerun of
the same command continues the same trace.
"""
import argparse
import hashlib
import json
import re
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frames  # noqa: E402
import musique as mq  # noqa: E402
from arms import ARMS  # noqa: E402
from contract import ContractError, check_no_answers, extract_contract, from_texts  # noqa: E402
from policy import Config  # noqa: E402
from runner import (Pool, add_client_args, connect_models, interleave_by_hops, key_use, key_use_lines,  # noqa: E402
                    run_pools, trace_path)
from scoring import score_answer  # noqa: E402
from search import FreshSearch, PoolSearch  # noqa: E402
from tracelog import Trace, code_version  # noqa: E402
from worker import MAX_STEPS, SYSTEM as MUSIQUE_SYSTEM, TOP_K, prompt_id_of, run_worker  # noqa: E402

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
        found = set(gold.supporting_idx) <= set(r.read_docs or r.read)
        f1 = score_answer(r.answer, [gold.answer, *gold.aliases]).f1
        say(head + f"{r.outcome:<10}steps {r.steps:>2} srch {r.searches:>2} bad {r.invalid_turns} "
                   f"gold {'yes' if found else 'no ':<3} F1 {f1:4.2f}  {r.answer!r} | {gold.answer!r}")
    return on_outcome


def summarize(pool, path):
    say(f"\n=== {pool.model}: {sum(o.result is not None for o in pool.outcomes)}/{pool.total} finished, "
        f"{pool.elapsed / 60:.1f} min")
    for name, client in pool.clients.items():
        state = pool.state[name]
        lanes = getattr(client, "lanes", None)       # a client over several keys counts per key; a fake does not
        sent = sum(lane.attempts for lane in lanes) if lanes else client.calls_made
        limited = sum(lane.failures.get("429", 0) for lane in lanes) if lanes else client.rate_limited
        say(f"  {name}: {state.done} questions, {state.errors} errors, {sent} HTTP requests, "
            f"{limited} rate-limited (429){', RETIRED: ' + state.retired if state.retired else ''}")
        if limited > 0.10 * max(1, sent):
            say("     >> over 10% of requests were 429: lower --rpm or add --global-rpm")
    if use := key_use(pool):
        say("")
        for line in key_use_lines(use):
            say(line)
    say(f'  analyse: py 04_analyze.py --trace "{path}" --diagnose')


DAMAGE = ("vague", "extra", "missing")


def _draw(task_id: str, salt: str) -> int:
    return int(hashlib.md5(f"{salt}:{task_id}".encode()).hexdigest(), 16)


def damaged(question: str, texts: list[str], kind: str, task_id: str, stranger: str) -> list[str]:
    """Item texts after one deliberate defect, for the contract stress test (what a wrong contract costs):
      vague    the whole question as the only item: a contract that says nothing
      extra    one item about something else (`stranger`, a sub-question of another task) before the last one:
               it can never be supported, so a gate that trusts the contract refuses every answer
      missing  one step left out (a middle one if there are three or more, else the first); '#k' pointers are
               renumbered, and a pointer to the missing step becomes 'the earlier answer'
    The last item is always kept: it is the one that asks for the answer."""
    if kind == "vague":
        return [question]
    if kind == "extra":
        return [*texts[:-1], stranger, texts[-1]]
    if len(texts) < 2:
        return list(texts)
    gone = 1 + _draw(task_id, "missing") % (len(texts) - 2) if len(texts) >= 3 else 0     # 0-based
    out = []
    for i, text in enumerate(texts):
        if i == gone:
            continue
        out.append(re.sub(r"#(\d+)", lambda m: "the earlier answer" if int(m.group(1)) == gone + 1
                          else f"#{int(m.group(1)) - (int(m.group(1)) > gone + 1)}", text))
    return out


def benchmark_contracts(pairs, damage: str | None = None):
    """{task id: Contract} built from the sub-question TEXTS only; no answer is read from Gold.
    Stops the run if any item text contains the final answer, an alias or an intermediate answer.
    An answer string that is already part of the question (the worker sees the question anyway) cannot
    be a leak through a sub-question, so it is not counted: without this, an alias such as 'in' or
    'India' for a question that contains those words would stop every run."""
    contracts, leaks = {}, []
    for n, (task, gold) in enumerate(pairs):
        texts = [d["question"] for d in gold.sub_questions]
        if mq.FULL_TAG in gold.tags:         # the suite's contract (plan section 6): triples rewritten, answer form set
            if damage:
                raise SystemExit("the damaged contracts are not defined for the MuSiQue-Full suite")
            contract = mq.suite_contract(task.question, texts)
        else:
            contract = from_texts(task.question, texts, source="benchmark")
        answers = mq.contract_answers(task, gold)
        leaks += [f"{task.id}:{oid}" for oid in check_no_answers(contract, answers)]
        if damage:                           # the leak check above ran on the intact contract; damage adds no answer
            stranger = next((d["question"] for _, g in pairs[n + 1:] + pairs[:n] for d in g.sub_questions[:1]),
                            "Who founded the city of Atlantis?")
            contract = from_texts(task.question, damaged(task.question, texts, damage, task.id, stranger),
                                  source=f"benchmark-{damage}")
        contracts[task.id] = contract
    n_items = sum(len(c.obligations) for c in contracts.values())
    say(f"contract leak check: {len(leaks)} of {n_items} sub-questions contain an answer string")
    if leaks:
        raise SystemExit(f"stopping: a contract would hand the controller an answer: {leaks[:10]}")
    return contracts


def hidden_docs(gold, k: int, seed: str = "hide-gold") -> frozenset:
    """k of the question's gold articles, chosen by a seeded hash: the same ones in every arm, so arms stay
    comparable. Only the harness knows them; the search tool leaves them out and nobody tells the worker."""
    order = sorted(gold.supporting_idx, key=lambda d: hashlib.md5(f"{seed}:{gold.id}:{d}".encode()).hexdigest())
    return frozenset(order[:k])


FROZEN = "frozen.json"
NOT_SETTINGS = {"salt"}      # a replicate is not a setting


def frozen_file(a) -> Path:
    """Where this dataset's frozen settings live: next to FRAMES' data, or data/musique_frozen.json for MuSiQue."""
    return Path(a.corpus) / FROZEN if a.corpus else Path("data") / "musique_frozen.json"


def is_test_file(data: str, fr) -> bool:
    return Path(data).name.lower().startswith(("frames_test", "musique_test", "musique_full_test"))  # whatever --corpus says


MF_POOL_TAG = "+nm5"            # MuSiQue-Full: the own 20 plus 5 near-misses per hop


def musique_searcher(task, full: bool):
    """MuSiQue's own pool; for the MuSiQue-Full suite the built pool, searched with FreshSearch (decision 2026-12-14:
    a repeated query returns paragraphs not shown yet, the same for every arm)."""
    return FreshSearch(PoolSearch(task, MF_POOL_TAG)) if full else None


def settings_of(a, fr, options, search_version: str | None = None) -> dict:
    """Everything chosen on the dev set that a test run must repeat exactly. `fr` is the FRAMES data, or None for MuSiQue."""
    cglc = Config.make(options).to_json() if a.arm.startswith("cglc") else None
    suffix = ARMS[a.arm].system_suffix
    found = {"max_steps": a.max_steps, "top_k": TOP_K, "max_tokens": a.max_tokens,
             "corpus": fr.corpus.version if fr else (search_version or PoolSearch.version),
             "system": prompt_id_of(frames.SYSTEM if fr else MUSIQUE_SYSTEM),
             "arm_prompt": prompt_id_of(suffix) if suffix else "",
             "contract": a.contract if a.arm.startswith("cglc") else None, "hide_gold": a.hide_gold,
             "cglc": {k: v for k, v in cglc.items() if k not in NOT_SETTINGS} if cglc else None}
    return json.loads(json.dumps(found))      # the form it has in the file (a tuple is a list there)


def check_frozen(path: Path, arm: str, now: dict) -> str | None:
    """None if the arm's settings equal the frozen ones; otherwise what is wrong, in words."""
    if not path.exists():
        return f"{path} does not exist: freeze the dev settings first (a dev run with --freeze)"
    frozen = json.loads(path.read_text(encoding="utf-8")).get("arms", {}).get(arm)
    if frozen is None:
        return f"arm '{arm}' has no frozen settings in {path} (a dev run with --freeze records them)"
    diff = [f"{k}: frozen {frozen.get(k)!r}, now {now.get(k)!r}" for k in sorted(set(frozen) | set(now))
            if frozen.get(k) != now.get(k)]
    return ("the test set may only be run with the settings frozen on the dev set; differences: "
            + "; ".join(diff)) if diff else None


def freeze(path: Path, arm: str, now: dict, dev_file: str) -> None:
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"arms": {}}
    data["arms"][arm] = now
    data["dev_file"] = dev_file
    path.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")


def contracts_only(a, pairs, options, fr) -> None:
    """Write the contract the model makes for each question, for a person to read: no worker, no search.
    Next to each one the benchmark's own sub-questions are printed (MuSiQue only), to read side by side."""
    cfg = Config.make(options)
    reference = {t.id: [d["question"] for d in g.sub_questions] for t, g in pairs}
    stamp = time.strftime("%Y%m%d_%H%M%S")
    for keys in connect_models(a, say):
        # its own folder: these lines are not a run trace, and a glob over runs/ must not pick them up
        path = trace_path(Path(a.out_dir) / "contracts", f"{'frames-' if fr else ''}contracts", keys.model, stamp)
        path.parent.mkdir(parents=True, exist_ok=True)
        out = path.open("a", encoding="utf-8")

        def run(task, client):
            problems = []
            try:
                c, used = extract_contract(client, task.question, a.salt, extra=cfg.judge_extra(),
                                           guard=cfg.contract_guard, problems=problems)
                made = {"source": c.source, "answer_schema": c.answer_schema, "items": c.describe()["items"]}
            except ContractError as e:
                used, made = e.used, {"source": "fallback", "reason": str(e), "items": []}
            return {"task": task.id, "question": task.question, **made, "refused_replies": problems,
                    "calls": used[0], "tokens": used[1] + used[2], "reference": reference.get(task.id) or []}

        def on_outcome(o):
            if o.result is None:
                say(f"{o.job.task.id}  ERROR  {o.error[:110]}")
                return
            r = o.result
            out.write(json.dumps(r, ensure_ascii=False) + "\n")
            out.flush()
            say(f"\n{r['task']}  [{r['source']}]  {r['question']}")
            for i, it in enumerate(r["items"], 1):
                say(f"   {i}. ({it['kind']}) {it['text']}")
            for problem in r["refused_replies"]:
                say(f"   refused reply: {problem}")
            if r["reference"]:
                say("   benchmark: " + " | ".join(r["reference"]))

        pool = Pool(keys.model, keys.clients, keys.concurrency, pairs, run, on_outcome=on_outcome, log=say)
        say(f"\nwriting model-made contracts for {len(pairs)} questions, no worker runs ...")
        try:
            run_pools([pool], say)
        finally:
            out.close()
        done = [o.result for o in pool.outcomes if o.result is not None]
        sizes = [len(r["items"]) for r in done if r["source"] == "extracted"]
        say(f"\n=== {keys.model}: {len(done)}/{len(pairs)} done, {sum(r['source'] == 'fallback' for r in done)} fell back to "
            f"one item, {sum(bool(r['refused_replies']) for r in done)} had a reply refused, "
            f"{sum(r['calls'] for r in done)} model calls; items per contract {sorted(sizes)[:1] + sorted(sizes)[-1:]}\n    {path}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", default=None, help="default: data/musique_dev_100.jsonl, or the dev set in --corpus")
    ap.add_argument("--corpus", default=None, metavar="DIR",
                    help="run on FRAMES: the folder `frames.py prepare` wrote (data/frames). Omit for MuSiQue.")
    ap.add_argument("--n", type=int, default=10, help="questions to run; 0 = all in --data")
    ap.add_argument("--arm", choices=sorted(ARMS), default="base")
    ap.add_argument("--max-steps", type=int, default=MAX_STEPS)
    ap.add_argument("--out-dir", default="runs")
    ap.add_argument("--contract", choices=("benchmark", "extract", *(f"benchmark-{d}" for d in DAMAGE)),
                    default="benchmark",
                    help="cglc arms only: benchmark = MuSiQue's sub-questions, extract = one model call per question, "
                         "benchmark-vague|extra|missing = the benchmark contract with one deliberate defect")
    ap.add_argument("--contracts-only", action="store_true",
                    help="write and print the model-made contract for each question, then stop (no worker runs)")
    ap.add_argument("--hide-gold", type=int, default=0, metavar="K",
                    help="FRAMES: remove K of each question's gold articles from the search (harness-side; "
                         "the worker is not told)")
    ap.add_argument("--freeze", action="store_true",
                    help="dev run: record this arm's settings as the ones the test run must use "
                         "(FRAMES: data/frames/frozen.json; MuSiQue: data/musique_frozen.json)")
    ap.add_argument("--cglc-opt", action="append", default=[], metavar="KEY=VALUE",
                    help="cglc arms only: override one setting from policy.Config (repeatable)")
    ap.add_argument("--tag", default="", metavar="TEXT",
                    help="a name added to the trace file and recorded in it, e.g. a sweep step or a replicate")
    ap.add_argument("--stamp", default=None, metavar="TEXT",
                    help="use this instead of the clock in the trace file name: rerunning the same command with the same "
                         "stamp continues the same file (answered questions come from the cache), so a stopped stage resumes")
    add_client_args(ap)
    a = ap.parse_args()
    sys.stdout.reconfigure(errors="replace")  # a stray unicode hyphen must not crash printing
    is_cglc = a.arm.startswith("cglc")
    if (a.cglc_opt or a.contract != "benchmark") and not is_cglc and not a.contracts_only:
        raise SystemExit("--contract and --cglc-opt only apply to the cglc arms")
    if a.hide_gold and not a.corpus:
        raise SystemExit("--hide-gold is for FRAMES: add --corpus data/frames")
    if a.hide_gold < 0:
        raise SystemExit("--hide-gold must be 0 or more")
    if a.tag and not re.fullmatch(r"[A-Za-z0-9._=,+-]+", a.tag):
        raise SystemExit("--tag may use letters, digits and . _ = , + - only (it becomes part of a file name)")
    options = dict(o.split("=", 1) for o in a.cglc_opt)
    if is_cglc or a.contracts_only:
        options.setdefault("salt", a.salt)   # the checkpoint calls follow the worker's replicate
        try:                                  # a typo in --cglc-opt should stop the run now, not fail every question
            Config.make(options)
        except ValueError as e:
            raise SystemExit(f"bad --cglc-opt: {e}")

    if a.corpus and is_cglc and a.contract.startswith("benchmark") and not a.contracts_only:
        raise SystemExit("FRAMES has no benchmark contract: use --contract extract")
    fr = frames.build(Path(a.corpus)) if a.corpus else None
    data = a.data or (str(Path(a.corpus) / "frames_dev_100.jsonl") if a.corpus else "data/musique_dev_100.jsonl")
    pairs = mq.load_jsonl(Path(data))
    full = any(mq.FULL_TAG in g.tags for _, g in pairs)
    if full and not all(mq.FULL_TAG in g.tags for _, g in pairs):
        raise SystemExit(f"{data} mixes MuSiQue-Full suite rows with other rows")
    if full and 0 < a.n < len(pairs):    # whole pairs only: a twin is never run without its answerable row
        groups = list({mq.base_id(t.id): [p for p in pairs if mq.base_id(p[0].id) == mq.base_id(t.id)]
                       for t, _ in pairs}.values())
        k = max(1, a.n // 2)
        pairs = [p for i in range(k) for p in groups[i * len(groups) // k]]
    elif 0 < a.n < len(pairs):  # evenly spread over the whole file; --n 0 (or >= file size) means all
        pairs = [pairs[i * len(pairs) // a.n] for i in range(a.n)]
    pairs = interleave_by_hops(pairs)
    if a.contracts_only:
        if is_test_file(data, fr):
            raise SystemExit("--contracts-only is not run on a test file: the test set is used once, in the frozen test run")
        return contracts_only(a, pairs, options, fr)
    now = settings_of(a, fr, options, musique_searcher(pairs[0][0], True).version if full else None)
    key = (f"{a.arm}@{a.max_steps}" + (f"/{a.contract}" if is_cglc else "")      # one record per arm, cap, contract
           + (f"+hide{a.hide_gold}" if a.hide_gold else ""))                     # and number of hidden gold articles
    if is_test_file(data, fr):
        if a.freeze:
            raise SystemExit("settings are frozen on the dev set: run --freeze on the dev file, not the test file")
        if problem := check_frozen(frozen_file(a), key, now):
            raise SystemExit(f"stopping: {problem}")
    elif a.freeze:
        freeze(frozen_file(a), key, now, Path(data).name)
        say(f"froze the settings of '{key}' in {frozen_file(a)}")
    contracts = (benchmark_contracts(pairs, a.contract.removeprefix("benchmark-") if "-" in a.contract else None)
                 if is_cglc and a.contract.startswith("benchmark") else {})
    hidden = {t.id: hidden_docs(g, a.hide_gold) for t, g in pairs} if a.hide_gold else {}
    stamp = a.stamp or time.strftime("%Y%m%d_%H%M%S")

    jobs = []
    for keys in connect_models(a, say):
        label = (f"{'frames-' if fr else ''}{a.arm}{a.max_steps}{f'-hide{a.hide_gold}' if a.hide_gold else ''}"
                 f"{'-' + a.tag if a.tag else ''}")
        path = trace_path(a.out_dir, label, keys.model, stamp)
        trace = Trace(path)
        # The first line of the trace says what this run was meant to be, so a file can be audited on its own (doc 14.7).
        trace.event("experiment", tag=a.tag, argv=sys.argv[1:], code=code_version(), arm=a.arm, max_steps=a.max_steps,
                    contract=a.contract if is_cglc else None, data=Path(data).name, hide_gold=a.hide_gold,
                    options=options, settings=now, questions=[t.id for t, _ in pairs])

        def run(task, client, trace=trace):
            controller = (ARMS[a.arm](client, contract=contracts.get(task.id), judge_client=getattr(client, "judge", None), **options)
                          if is_cglc else ARMS[a.arm](client))
            return run_worker(task, client, trace, controller=controller, max_steps=a.max_steps, salt=a.salt,
                              searcher=(fr.searcher(task.id, hidden.get(task.id, frozenset())) if fr
                                        else musique_searcher(task, full)),
                              system=frames.SYSTEM if fr else None)

        pool = Pool(keys.model, keys.clients, keys.concurrency, pairs, run,
                    on_outcome=progress(len(pairs)), log=say)
        jobs.append((pool, trace, path))

    say(f"\nrunning {len(pairs)} questions, arm '{a.arm}', cap {a.max_steps}"
        f"{', contract ' + a.contract if is_cglc else ''}{f', {a.hide_gold} gold article(s) hidden' if a.hide_gold else ''}"
        " ...\n")
    try:
        run_pools([pool for pool, _, _ in jobs], say)
    finally:
        for pool, trace, _ in jobs:
            if use := key_use(pool):
                trace.event("key_use", **use)      # what each key did, minute by minute, kept with the answers
            trace.close()
    for pool, _, path in jobs:
        summarize(pool, path)


if __name__ == "__main__":
    main()
