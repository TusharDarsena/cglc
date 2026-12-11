"""Step 4: does the no-controller baseline leave anything for a controller to fix?


"""
import argparse
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import musique as mq  # noqa: E402
from metrics import load_runs, run_metrics, wilson  # noqa: E402

PREMATURE_MIN, OVER_MIN = 0.15, 0.10
F1_BAND = (0.20, 0.80)
INVALID_NOISE_MAX = 0.05


def pct(k, n):
    return f"{k:>3}/{n:<3} {100 * k / n:5.1f}%" if n else "  -"


def rate_line(label, ms, pred):
    cells = []
    for h in (None, 2, 3, 4):
        g = [m for m in ms if h is None or m.hops == h]
        cells.append(pct(sum(pred(m) for m in g), len(g)))
    print(f"  {label:<44}" + " | ".join(cells))


def report(path, ms, errors, incomplete, model):
    print("=" * 100)
    print(f"{model}   trace: {path}")
    print(f"runs analysed: {len(ms)}   errors: {errors}   incomplete: {incomplete}")
    print("=" * 100)
    print(f"  {'':<44}{'overall':<14} | {'2-hop':<14} | {'3-hop':<14} | {'4-hop':<14}")
    rate_line("capped (never submitted)", ms, lambda m: m.outcome == "capped")
    rate_line("premature (submitted, gold never all found)", ms, lambda m: m.premature)
    rate_line("over-executed (gold found, >=2 steps wasted)", ms, lambda m: m.over_executed)
    rate_line("gold never all retrieved (any outcome)", ms, lambda m: m.gold_step is None)
    rate_line("exact match", ms, lambda m: m.em)
    rate_line("exact match WITHOUT all gold (memorised)", ms, lambda m: m.memorized)
    f1 = [statistics.fmean(m.f1 for m in ms if h is None or m.hops == h) if any(h is None or m.hops == h for m in ms) else float("nan")
          for h in (None, 2, 3, 4)]
    print(f"  {'mean F1':<44}" + " | ".join(f"{x:<14.2f}" for x in f1))
    steps = [m.steps for m in ms]
    calls = sum(steps)
    print(f"\n  median steps {statistics.median(steps):.0f}   mean steps {statistics.fmean(steps):.1f}   "
          f"mean wasted steps {statistics.fmean(m.waste for m in ms):.2f}")
    print(f"  tokens per question: in {statistics.fmean(m.prompt_tokens for m in ms):.0f}  "
          f"out {statistics.fmean(m.completion_tokens for m in ms):.0f}   model calls: {calls}")
    print("  note: this sample is stratified 34/33/33 by hops, not the dataset's 52/31/17 mix;")
    print("        the overall column is a sample average, not a dataset estimate.")


def gate(ms):
    n = len(ms)
    kp, ko = sum(m.premature for m in ms), sum(m.over_executed for m in ms)
    f1 = statistics.fmean(m.f1 for m in ms)
    invalid = sum(m.invalid_turns for m in ms) / max(1, sum(m.steps for m in ms))
    lo_p, hi_p = wilson(kp, n)
    lo_o, hi_o = wilson(ko, n)
    head = kp / n >= PREMATURE_MIN or ko / n >= OVER_MIN
    band = F1_BAND[0] <= f1 <= F1_BAND[1]
    yn = lambda ok: "PASS" if ok else "fail"  # noqa: E731
    print("\n  GATE (pre-registered)")
    print(f"    premature     {100*kp/n:5.1f}%  95% CI [{100*lo_p:.0f}, {100*hi_p:.0f}]   need >= {100*PREMATURE_MIN:.0f}%")
    print(f"    over-executed {100*ko/n:5.1f}%  95% CI [{100*lo_o:.0f}, {100*hi_o:.0f}]   need >= {100*OVER_MIN:.0f}%")
    print(f"    headroom (either)  {yn(head)}")
    print(f"    mean F1 {f1:.2f} in [{F1_BAND[0]}, {F1_BAND[1]}]   {yn(band)}")
    print(f"    invalid turns {100*invalid:.1f}% of model calls   (tie-break among eligible models; > {100*INVALID_NOISE_MAX:.0f}% must be reported)")
    print(f"    ELIGIBLE: {'YES' if head and band else 'NO'}")


def show_failures(ms, tasks, runs, n):
    bad = [m for m in ms if m.outcome == "capped" or m.premature or m.over_executed or m.f1 < 0.5][:n]
    print(f"\n  FAILURES TO READ BY HAND ({len(bad)} shown). Ask of each: could more searching have fixed it,")
    print("  or was the evidence unreachable for BM25 top-3 (then a controller cannot help)?")
    print("  In each search line: * = gold paragraph returned, . = other paragraph returned.")
    for m in bad:
        task, gold = tasks[m.task_id]
        tags = [t for t, on in (("CAPPED", m.outcome == "capped"), ("PREMATURE", m.premature),
                                ("OVER-EXECUTED", m.over_executed), ("LOW-F1", m.f1 < 0.5)) if on]
        end = runs[m.task_id]["end"]
        print(f"\n  [{m.hops}-hop] {m.task_id}   {' '.join(tags)}")
        print(f"    Q: {task.question}")
        print(f"    gold: {gold.answer!r}   answer: {end.get('answer')!r}   all-gold-found at step: {m.gold_step}   steps: {m.steps}")
        for step, query, idxs in runs[m.task_id]["searches"]:
            hit = "".join("*" if i in gold.supporting_idx else "." for i in idxs)
            print(f"      step {step}: {query!r} -> {hit or '(nothing)'}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--trace", nargs="+", required=True)
    ap.add_argument("--data", default="data/musique_dev_100.jsonl")
    ap.add_argument("--failures", type=int, default=0, help="print this many failed runs for manual reading")
    a = ap.parse_args()
    tasks = {t.id: (t, g) for t, g in mq.load_jsonl(Path(a.data))}

    for path in a.trace:
        runs = load_runs(path)
        unknown = set(runs) - set(tasks)
        if unknown:
            sys.exit(f"{path}: {len(unknown)} task ids are not in {a.data}, e.g. {sorted(unknown)[0]}")
        ms = [m for t, r in runs.items() if (m := run_metrics(t, r, tasks[t][1]))]
        model = next(iter(runs.values()))["model"] if runs else "?"
        errors = sum(1 for r in runs.values() if r["end"] and r["end"]["outcome"] == "error")
        incomplete = sum(1 for r in runs.values() if r["end"] is None)
        if not ms:
            print(f"{path}: no finished runs")
            continue
        report(path, ms, errors, incomplete, model)
        gate(ms)
        if a.failures:
            show_failures(ms, tasks, runs, a.failures)
        print()


if __name__ == "__main__":
    main()
