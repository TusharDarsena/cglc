"""Step 3: run the baseline worker (no controller) over the sample, on several API keys at once.

"""
import argparse
import os
import re
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import musique as mq  # noqa: E402
from llm import RateLimiter  # noqa: E402
from runner import (Pool, group_by_model, interleave_by_hops, load_env_file,  # noqa: E402
                    load_profiles, make_client, preflight)
from scoring import score_answer  # noqa: E402
from tracelog import Trace  # noqa: E402
from worker import MAX_STEPS  # noqa: E402

PRINT = threading.Lock()


def say(*args):
    with PRINT:
        print(*args, flush=True)


def scored(o):
    """(all gold retrieved?, Score) for a finished run, using gold only here, after the fact."""
    found = set(o.job.gold.supporting_idx) <= set(o.run.retrieved)
    return found, score_answer(o.run.answer, [o.job.gold.answer, *o.job.gold.aliases])


def make_progress(model, total):
    count = {"n": 0}

    def on_outcome(o):  # called by the pool under its own lock, so `count` needs none
        count["n"] += 1
        head = f"[{count['n']:>3}/{total}] {o.profile:<3}{o.job.task.id:<30}{o.job.gold.hops:>2}h "
        if o.run is None:
            say(head + f"{'ERROR' if not o.error.startswith('skipped') else 'SKIPPED'}  {o.error[:110]}")
            return
        found, sc = scored(o)
        r = o.run
        say(head + f"{r.outcome:<10}steps {r.steps:>2} srch {r.searches:>2} bad {r.invalid_turns} "
                   f"gold {'yes' if found else 'no ':<3} F1 {sc.f1:4.2f}  {r.answer!r} | {o.job.gold.answer!r}")
    return on_outcome


def summarize(pool, profiles, trace_path):
    done = [o for o in pool.outcomes if o.run is not None]
    bad = [o for o in pool.outcomes if o.run is None]
    say(f"\n=== {pool.model}   ({len(done)} finished, "
        f"{sum(not o.error.startswith('skipped') for o in bad)} errors, "
        f"{sum(o.error.startswith('skipped') for o in bad)} skipped)   wall time {pool.elapsed / 60:.1f} min")
    if done:
        sub = [o for o in done if o.run.outcome == "submitted"]
        rs = [o.run for o in done]
        sc = [scored(o) for o in done]
        say(f"submitted {len(sub)}   capped {len(done) - len(sub)}   runs with zero searches "
            f"{sum(r.searches == 0 for r in rs)}   invalid turns {sum(r.invalid_turns for r in rs)}")
        say(f"mean steps {sum(r.steps for r in rs) / len(rs):.1f}   tokens in/out "
            f"{sum(r.prompt_tokens for r in rs)}/{sum(r.completion_tokens for r in rs)}   "
            f"all gold retrieved {sum(f for f, _ in sc)}/{len(done)}   "
            f"mean F1 {sum(s.f1 for _, s in sc) / len(sc):.2f}   "
            f"correct without all gold {sum(s.em and not f for f, s in sc)}")
    for msg in sorted({o.error[:140] for o in bad if not o.error.startswith("skipped")})[:5]:
        say(f"  error: {msg}")

    say(f"\n  {'key':<5}{'threads':>8}{'rpm cap':>9}{'questions':>11}{'errors':>8}{'HTTP calls':>12}"
        f"{'429s':>6}{'calls/min':>11}   status")
    throttled = False
    for p in profiles:
        c, st = pool.clients[p.name], pool.state[p.name]
        per_min = c.calls_made / max(pool.elapsed, 1e-9) * 60
        throttled |= c.rate_limited > 0.10 * max(1, c.calls_made)
        say(f"  {p.name:<5}{p.concurrency:>8}{p.rpm:>9}{st.done:>11}{st.errors:>8}{c.calls_made:>12}"
            f"{c.rate_limited:>6}{per_min:>11.1f}   {'RETIRED: ' + st.retired if st.retired else 'ok'}")
    if throttled:
        say("  >> Over 10% of requests were 429. These keys probably share one quota: lower --rpm or "
            "add --global-rpm.")
    say(f"  trace: {trace_path}\n  analyse: py 04_analyze.py --trace \"{trace_path}\" --failures 10")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/musique_dev_100.jsonl")
    ap.add_argument("--n", type=int, default=10)
    ap.add_argument("--rpm", type=int, default=30, help="requests/minute cap PER KEY")
    ap.add_argument("--concurrency", type=int, default=3, help="questions in flight PER KEY")
    ap.add_argument("--global-rpm", type=int, default=None, help="extra cap shared by ALL keys")
    ap.add_argument("--max-steps", type=int, default=MAX_STEPS)
    ap.add_argument("--salt", default="0", help="change for an independent replicate instead of cached replies")
    ap.add_argument("--out-dir", default="runs")
    ap.add_argument("--cache-dir", default="cache")
    ap.add_argument("--name", default="smoke", help="trace file prefix, e.g. 'base' for a baseline run")
    ap.add_argument("--env-file", default=None, help="KEY=VALUE file with the NVIDIA_* variables")
    a = ap.parse_args()
    try:
        sys.stdout.reconfigure(errors="replace")  # a stray unicode hyphen in an answer must not crash printing
    except Exception:
        pass

    if a.env_file:
        say(f"loaded {load_env_file(a.env_file)} variables from {a.env_file}")
    try:
        profiles = load_profiles(os.environ, default_rpm=a.rpm, default_concurrency=a.concurrency)
    except ValueError as e:
        sys.exit(f"configuration error: {e}")

    pairs = mq.load_jsonl(Path(a.data))
    pairs = pairs[:: max(1, len(pairs) // a.n)][: a.n]
    ordered = interleave_by_hops(pairs)
    shared = RateLimiter(a.global_rpm) if a.global_rpm else None

    pools, stamp = [], time.strftime("%Y%m%d_%H%M%S")
    for model, group in group_by_model(profiles).items():
        say(f"\nmodel {model}: checking {len(group)} key(s) ...")
        clients = {p.name: make_client(p, a.cache_dir, shared) for p in group}
        live = []
        for p in group:
            problem = preflight(clients[p.name])
            say(f"  {p.name}: {'ok' if problem is None else 'REJECTED - ' + problem}")
            if problem is None:
                live.append(p)
        if not live:
            say(f"  no usable key for {model}; skipping this model")
            continue
        slug = re.sub(r"[^A-Za-z0-9._-]+", "-", model)
        path = Path(a.out_dir) / f"{a.name}_{slug}_{stamp}.jsonl"
        trace = Trace(path)
        pool = Pool(model, {p.name: clients[p.name] for p in live}, {p.name: p.concurrency for p in live},
                    ordered, trace, salt=a.salt, max_steps=a.max_steps,
                    on_outcome=make_progress(model, len(ordered)), log=say)
        pools.append((pool, live, path))

    if not pools:
        sys.exit("nothing to run: no model has a usable key")
    say(f"\nrunning {len(ordered)} questions on {len(pools)} model(s), "
        f"{sum(len(l) for _, l, _ in pools)} key(s) ...\n")

    try:
        for pool, _, _ in pools:
            pool.start()
        while not all(pool.finished() for pool, _, _ in pools):
            time.sleep(0.5)  # short sleeps keep Ctrl-C responsive on Windows
    except KeyboardInterrupt:
        say("\ninterrupted: finishing questions already in flight. Rerun the same command to resume; "
            "everything already answered comes from the cache for free.")
        for pool, _, _ in pools:
            pool.stop()
        while not all(pool.finished() for pool, _, _ in pools):
            time.sleep(0.5)
    finally:
        for pool, _, _ in pools:
            pool.join(timeout=5)
            pool.trace.close()

    for pool, live, path in pools:
        summarize(pool, live, path)


if __name__ == "__main__":
    main()