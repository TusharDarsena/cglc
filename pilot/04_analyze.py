"""Step 4: report on one or more traces, and compare arms question by question.

  py 04_analyze.py --trace runs/base.jsonl runs/forced.jsonl     # first = reference
  py 04_analyze.py --trace runs/base.jsonl --diagnose --failures 10
"""
import argparse
import sys
from pathlib import Path
from statistics import fmean, median

sys.path.insert(0, str(Path(__file__).resolve().parent))
import musique as mq  # noqa: E402
from diagnose import diagnose  # noqa: E402
from metrics import load_runs, run_metrics, sign_test, wilson  # noqa: E402
from scoring import score_answer  # noqa: E402

PREMATURE_MIN, OVER_MIN = 0.15, 0.10
F1_BAND = (0.20, 0.80)
INVALID_NOISE_MAX = 0.05

# Lines about answers count RELEASED answers only (accepted ones). An answer a controller passed on
# marked NOT VERIFIED is reported on its own lines below, never mixed in. (Older traces have no such
# answers, so these lines are unchanged for them.)
RATES = (
    ("capped (never submitted)", lambda m: m.outcome == "capped"),
    ("forced answers", lambda m: m.forced),
    ("premature (chose to submit, gold missing)", lambda m: m.premature),
    ("over-executed (gold found, >=2 steps wasted)", lambda m: m.over_executed),
    ("gold never all retrieved", lambda m: m.gold_step is None),
    ("runs with a cut-off model call", lambda m: m.truncated > 0),
    ("exact match", lambda m: m.em and m.released),
    ("contains gold answer (lenient)", lambda m: m.contains and m.released),
    ("exact match WITHOUT all gold (memorised)", lambda m: m.memorized and m.released),
)
UNVERIFIED_RATES = (
    ("answer delivered NOT verified (blocked)", lambda m: m.unverified),
    ("  of those, exact match", lambda m: m.unverified and m.em),
    ("exact match, released + NOT verified", lambda m: m.em),
)


def report(ms):
    by_hops = [ms] + [[m for m in ms if m.hops == h] for h in (2, 3, 4)]
    cell = lambda k, n: f"{k:>3}/{n:<3} {100 * k / n:5.1f}%" if n else f"{'-':<14}"  # noqa: E731
    f1 = lambda g, only_released: (  # noqa: E731
        f"{fmean(m.f1 if m.released or not only_released else 0.0 for m in g):<14.2f}" if g else f"{'-':<14}")
    print(f"  {'':<46}{'overall':<14} | {'2-hop':<14} | {'3-hop':<14} | 4-hop")
    for label, pred in RATES:
        print(f"  {label:<46}" + " | ".join(cell(sum(map(pred, g)), len(g)) for g in by_hops))
    print(f"  {'mean F1':<46}" + " | ".join(f1(g, True) for g in by_hops))
    if any(m.unverified for m in ms):
        for label, pred in UNVERIFIED_RATES:
            print(f"  {label:<46}" + " | ".join(cell(sum(map(pred, g)), len(g)) for g in by_hops))
        print(f"  {'mean F1, released + NOT verified':<46}" + " | ".join(f1(g, False) for g in by_hops))
    print(f"\n  model calls {sum(m.steps for m in ms)}   median steps {median(m.steps for m in ms):.0f}   "
          f"tokens per question: in {fmean(m.prompt_tokens for m in ms):.0f}, "
          f"out {fmean(m.completion_tokens for m in ms):.0f}")
    print("  note: the sample is stratified by hops, so 'overall' is not a dataset estimate.")


def controller_report(ms, runs, tasks):
    """CGLC arms: what the controller cost and did, kept apart from the worker's cost (doc 1.2).
    tasks: id -> (task, gold). Gold is used only to score the answers the controller allowed or refused."""
    rs = [runs[m.task_id] for m in ms if runs[m.task_id].controller_cost is not None]
    if not rs:
        return
    n = len(rs)
    calls = sum(r.controller_cost["calls"] for r in rs)
    pt, ct = (sum(r.controller_cost[k] for r in rs) for k in ("prompt", "completion"))
    wt = sum(m.prompt_tokens + m.completion_tokens for m in ms)
    print(f"\n  CONTROLLER (kept apart from worker cost)   runs with a controller log: {n}")
    print(f"    model calls {calls} ({calls / n:.1f}/run; worker made {sum(m.steps for m in ms) / len(ms):.1f}/run)   "
          f"tokens in {pt / n:.0f}, out {ct / n:.0f} per run   controller share of all tokens {100 * (pt + ct) / max(1, pt + ct + wt):.0f}%")
    decisions = [c["decision"] for r in rs for c in r.checkpoints]
    for kind in sorted(set(decisions)):
        print(f"    {kind:<18}{decisions.count(kind):>5}")
    rejected = sum(1 for r in rs for c in r.checkpoints if c["draft"] is not None and c["decision"] != "ALLOW_FINALIZE")
    print(f"    answers rejected   {rejected:>5}   (judge-free repeats: "
          f"{sum(1 for r in rs for c in r.checkpoints if c['reused'])})")
    trig = [t for r in rs for c in r.checkpoints for t in c["triggers"]]
    print("    checkpoint triggers: " + ", ".join(f"{t} {trig.count(t)}" for t in sorted(set(trig))))
    unverified = sum(1 for r in rs for c in r.checkpoints if "JUDGE_UNUSABLE_ALLOWED_UNVERIFIED" in c["reasons"])
    if unverified:
        print(f"    answers allowed UNVERIFIED because the judge failed: {unverified}")
    says = [k for r in rs for c in r.checkpoints for k in c["says"]]
    if says:
        print("    messages sent to the worker: " + ", ".join(f"{k} {says.count(k)}" for k in sorted(set(says)))
              + f"   ({len(says) / n:.1f} per run)")

    # Controller quality (doc 11.2): was each allow or refusal right? Exact match, scored on the draft the worker proposed.
    right = lambda r, d: score_answer(d, [tasks[r.task_id][1].answer, *tasks[r.task_id][1].aliases]).em  # noqa: E731
    drafts = [(r, c) for r in rs for c in r.checkpoints if c["draft"] is not None]
    allowed = [(r, c) for r, c in drafts                  # an answer let through because the judge failed is not a verified allow
               if c["decision"] == "ALLOW_FINALIZE" and "JUDGE_UNUSABLE_ALLOWED_UNVERIFIED" not in c["reasons"]]
    refused = [(r, c) for r, c in drafts if c["decision"] != "ALLOW_FINALIZE"]
    ok = sum(right(r, c["draft"]) for r, c in allowed)
    print(f"\n    answers allowed   {len(allowed):>3}   exact-right {ok} ({100 * ok / max(1, len(allowed)):.0f}%)   "
          f"allowed but wrong (false allow) {len(allowed) - ok}")
    why = lambda c: ("no turns left" if "NO_BUDGET_LEFT" in c["reasons"]            # noqa: E731
                     else "same answer, nothing new" if "NO_NEW_EVIDENCE" in c["reasons"]
                     else "judge failed" if "JUDGE_UNUSABLE" in c["reasons"] else "evidence gap, turns left")
    for label in ("evidence gap, turns left", "no turns left", "same answer, nothing new", "judge failed"):
        grp = [(r, c) for r, c in refused if why(c) == label]
        if grp:
            k = sum(right(r, c["draft"]) for r, c in grp)
            print(f"    answers refused: {label:<26}{len(grp):>3}   were exact-right (false block) {k}")
    partial = [(r, [c for c in r.checkpoints if c["draft"] is not None][-1]) for r in rs
               if r.end["outcome"] != "submitted" and any(c["draft"] is not None for c in r.checkpoints)]
    print(f"    runs that ended without a released answer but had a refused draft: {len(partial)}; "
          f"of those the last draft was exact-right in {sum(right(r, c['draft']) for r, c in partial)}")
    own = sum(1 for m in ms if m.em and m.released)
    if any(m.unverified for m in ms):          # new traces: those drafts were passed on, marked NOT VERIFIED
        kept = sum(1 for m in ms if m.em and m.unverified)
        print(f"    exact match, released (verified) {own}/{len(ms)};  plus delivered NOT verified {kept}  "
              f"= {own + kept}/{len(ms)} answers delivered right")
    else:                                      # older traces: the refused drafts were dropped
        print(f"    exact match as released {own}/{len(ms)};  if each such last draft were also counted as a "
              f"partial answer: {own + sum(right(r, c['draft']) for r, c in partial)}/{len(ms)}  (partial answers are NOT released answers)")


def gate(ms):
    """The pre-registered go/no-go check. Meaningful for the baseline only."""
    n = len(ms)
    kp, ko = sum(m.premature for m in ms), sum(m.over_executed for m in ms)
    f1 = fmean(m.f1 for m in ms)
    invalid = sum(m.invalid_turns for m in ms) / max(1, sum(m.steps for m in ms))
    head = kp / n >= PREMATURE_MIN or ko / n >= OVER_MIN
    band = F1_BAND[0] <= f1 <= F1_BAND[1]
    yn = lambda ok: "PASS" if ok else "fail"  # noqa: E731
    print("\n  GATE (pre-registered)")
    print("    note: thresholds were set on the 100-question cap-8 pilot; on any other run they are post-hoc")
    for label, k, need in (("premature", kp, PREMATURE_MIN), ("over-executed", ko, OVER_MIN)):
        lo, hi = wilson(k, n)
        print(f"    {label:<14}{100 * k / n:5.1f}%  95% CI [{100 * lo:.0f}, {100 * hi:.0f}]   need >= {100 * need:.0f}%")
    print(f"    headroom (either)  {yn(head)}")
    print(f"    mean F1 {f1:.2f} in [{F1_BAND[0]}, {F1_BAND[1]}]   {yn(band)}")
    print(f"    invalid turns {100 * invalid:.1f}% of model calls   (> {100 * INVALID_NOISE_MAX:.0f}% must be reported)")
    print(f"    ELIGIBLE: {'YES' if head and band else 'NO'}")


MUST_MATCH = ("model", "prompt_id", "top_k", "max_tokens")   # a difference makes a comparison meaningless


def compare(results):
    """Each arm against the first, on the questions both finished.
    results: (label, metrics by task, settings). A trace with a different model, prompt, top_k or
    max_tokens is refused; a missing value (older trace) is skipped. A different salt only warns."""
    ref_label, ref, ref_set = results[0]
    print(f"\nPAIRED COMPARISON against {ref_label}")
    print("  exact, F1, won and lost count the answer each run ended with, released or NOT verified;")
    print("  'released' counts only answers a controller accepted.")
    print(f"  {'arm':<28}{'n':>5}{'exact':>14}{'released':>14}{'F1':>13}{'calls/q':>14}{'won':>5}{'lost':>6}{'p':>7}")
    for label, other, other_set in results[1:]:
        bad = [f"{k}: {ref_set[k]} vs {other_set[k]}" for k in MUST_MATCH
               if ref_set[k] is not None and other_set[k] is not None and ref_set[k] != other_set[k]]
        if bad:
            print(f"  {label:<28} REFUSED, not comparable ({'; '.join(bad)})")
            continue
        if ref_set["salt"] != other_set["salt"]:
            print(f"  {label:<28} note: different salt ({ref_set['salt']} vs {other_set['salt']})")
        ids = sorted(ref.keys() & other.keys())
        if not ids:
            print(f"  {label:<28} no questions in common")
            continue
        a, b = [ref[i] for i in ids], [other[i] for i in ids]
        won = sum(y.em and not x.em for x, y in zip(a, b))
        lost = sum(x.em and not y.em for x, y in zip(a, b))
        pair = lambda f, spec: f"{format(fmean(map(f, a)), spec)} -> {format(fmean(map(f, b)), spec)}"  # noqa: E731
        print(f"  {label:<28}{len(ids):>5}{pair(lambda m: m.em, '.2f'):>14}{pair(lambda m: m.em and m.released, '.2f'):>14}"
              f"{pair(lambda m: m.f1, '.2f'):>13}{pair(lambda m: m.steps, '.1f'):>14}{won:>5}{lost:>6}"
              f"{sign_test(won, lost):>7.3f}")


def show_failures(ms, tasks, runs, limit):
    bad = [m for m in ms if m.outcome != "submitted" or m.premature or m.over_executed or m.f1 < 0.5][:limit]
    print(f"\n  FAILURES TO READ BY HAND ({len(bad)}).  * = gold paragraph, . = other")
    for m in bad:
        task, gold = tasks[m.task_id]
        print(f"\n  [{m.hops}-hop] {m.task_id}   {m.outcome}{' (forced)' if m.forced else ''}")
        print(f"    Q: {task.question}")
        print(f"    gold: {gold.answer!r}   answer: {m.answer!r}   all gold at step: {m.gold_step}   "
              f"stall at step: {m.stall_step}")
        for s in runs[m.task_id].searches:
            marks = "".join("*" if i in gold.supporting_idx else "." for i in s.ids)
            print(f"      step {s.step}: {s.query!r} -> {marks or '(nothing)'}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--trace", nargs="+", required=True)
    ap.add_argument("--data", default="data/musique_dev_100.jsonl")
    ap.add_argument("--diagnose", action="store_true", help="break down where runs fail")
    ap.add_argument("--failures", type=int, default=0, help="print this many failed runs")
    a = ap.parse_args()
    sys.stdout.reconfigure(errors="replace")
    tasks = {t.id: (t, g) for t, g in mq.load_jsonl(Path(a.data))}

    results = []
    for path in a.trace:
        runs = load_runs(path)
        if unknown := set(runs) - set(tasks):
            sys.exit(f"{path}: {len(unknown)} task ids are not in {a.data}, e.g. {min(unknown)}")
        ms = [m for t, r in runs.items() if (m := run_metrics(r, tasks[t][1]))]
        if not ms:
            print(f"{path}: no finished runs")
            continue
        first = next(iter(runs.values()))
        label = f"{first.arm} cap {first.max_steps}"
        print("=" * 100)
        print(f"{label}   {first.model}   max_tokens {first.max_tokens or 'not recorded'}\n{path}")
        print(f"runs analysed: {len(ms)}   errored or incomplete: {len(runs) - len(ms)}")
        print("=" * 100)
        report(ms)
        controller_report(ms, runs, tasks)
        if first.arm == "base":
            gate(ms)
        if a.diagnose:
            diagnose(ms, runs, tasks)
        if a.failures:
            show_failures(ms, tasks, runs, a.failures)
        settings = {"model": first.model, "prompt_id": first.prompt_id, "top_k": first.top_k,
                    "max_tokens": first.max_tokens, "salt": first.salt}
        results.append((label, {m.task_id: m for m in ms}, settings))

    if len(results) > 1:
        compare(results)


if __name__ == "__main__":
    main()
