"""Step 4: report on one or more traces, and compare arms question by question.

  py 04_analyze.py --trace runs/base.jsonl runs/forced.jsonl     # first = reference
  py 04_analyze.py --trace runs/base.jsonl --diagnose --failures 10

With more than one trace it also prints the doc-11 scorecard (scorecard.py): quality, process, user time and cost in the
doc's order, how the controller behaved, whether its confidence can be trusted, and the falsification conditions. Which
traces belong together is decided by 07_experiment.py, which calls this script with the reference first.
"""
import argparse
import glob
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path
from statistics import fmean, median

sys.path.insert(0, str(Path(__file__).resolve().parent))
import musique as mq  # noqa: E402
import scorecard  # noqa: E402
from diagnose import diagnose  # noqa: E402
from metrics import is_right, load_runs, run_metrics, sign_test, wilson  # noqa: E402
from policy import Config  # noqa: E402
from scorecard import Arm, holm  # noqa: E402
from scoring import score_answer  # noqa: E402
from tracelog import read_trace  # noqa: E402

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
GRADED_RATES = (       # only with --grades: the grader's verdict instead of exact match
    ("correct (graded), released", lambda m: m.correct and m.released),
    ("correct (graded), NOT verified", lambda m: m.correct and m.unverified),
    ("correct (graded), delivered either way", lambda m: m.correct),
)
UNVERIFIED_RATES = (
    ("answer delivered NOT verified (blocked)", lambda m: m.unverified),
    ("  of those, exact match", lambda m: m.unverified and m.em),
    ("exact match, released + NOT verified", lambda m: m.em),
)


def report(ms, graded=False):
    by_hops = [ms] + [[m for m in ms if m.hops == h] for h in (2, 3)] + [[m for m in ms if m.hops >= 4]]
    cell = lambda k, n: f"{k:>3}/{n:<3} {100 * k / n:5.1f}%" if n else f"{'-':<14}"  # noqa: E731
    f1 = lambda g, only_released: (  # noqa: E731
        f"{fmean(m.f1 if m.released or not only_released else 0.0 for m in g):<14.2f}" if g else f"{'-':<14}")
    print(f"  {'':<46}{'overall':<14} | {'2-hop':<14} | {'3-hop':<14} | 4-hop")
    for label, pred in RATES:
        print(f"  {label:<46}" + " | ".join(cell(sum(map(pred, g)), len(g)) for g in by_hops))
    print(f"  {'mean F1':<46}" + " | ".join(f1(g, True) for g in by_hops))
    if graded:
        for label, pred in GRADED_RATES:
            print(f"  {label:<46}" + " | ".join(cell(sum(map(pred, g)), len(g)) for g in by_hops))
    word = "correct (graded)" if graded else "exact match"
    released = lambda g: [m for m in g if m.released]  # noqa: E731
    print(f"  {'released answers: ' + word:<46}" + " | ".join(cell(sum(m.correct for m in released(g)), len(released(g)))
                                                              for g in by_hops))
    if any(m.unverified for m in ms):
        for label, pred in UNVERIFIED_RATES:
            print(f"  {label:<46}" + " | ".join(cell(sum(map(pred, g)), len(g)) for g in by_hops))
        unver = lambda g: [m for m in g if m.unverified]  # noqa: E731
        print(f"  {'NOT verified answers: ' + word:<46}" + " | ".join(cell(sum(m.correct for m in unver(g)), len(unver(g)))
                                                                    for g in by_hops))
        print(f"  {'mean F1, released + NOT verified':<46}" + " | ".join(f1(g, False) for g in by_hops))
    print(f"\n  model calls {sum(m.steps for m in ms)}   median steps {median(m.steps for m in ms):.0f}   "
          f"tokens per question: in {fmean(m.prompt_tokens for m in ms):.0f}, "
          f"out {fmean(m.completion_tokens for m in ms):.0f}")
    print("  note: the sample is stratified by hops, so 'overall' is not a dataset estimate.")


def controller_report(ms, runs, tasks, grades=None):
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
    skips = [x for r in rs for x in r.judge_skips]
    if skips:
        saved = sum(x.get("prompt", 0) + x.get("completion", 0) for x in skips)
        print(f"    mid-run judge calls skipped (no new paragraph since the last one): {len(skips)}   "
              f"about {saved} tokens saved ({100 * saved / max(1, pt + ct + saved):.0f}% of what the judge would have used)")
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
    right = lambda r, d: is_right(grades, r.task_id, d, tasks[r.task_id][1])  # noqa: E731
    word = "correct (graded)" if grades is not None else "exact-right"      # with grades, is_right is the grader's verdict
    drafts = [(r, c) for r in rs for c in r.checkpoints if c["draft"] is not None]
    allowed = [(r, c) for r, c in drafts                  # an answer let through because the judge failed is not a verified allow
               if c["decision"] == "ALLOW_FINALIZE" and "JUDGE_UNUSABLE_ALLOWED_UNVERIFIED" not in c["reasons"]]
    refused = [(r, c) for r, c in drafts if c["decision"] != "ALLOW_FINALIZE"]
    ok = sum(right(r, c["draft"]) for r, c in allowed)
    print(f"\n    answers allowed   {len(allowed):>3}   {word} {ok} ({100 * ok / max(1, len(allowed)):.0f}%)   "
          f"allowed but wrong (false allow) {len(allowed) - ok}")
    why = lambda c: ("no turns left" if "NO_BUDGET_LEFT" in c["reasons"]            # noqa: E731
                     else "refusal limit reached" if "REFUSAL_LIMIT" in c["reasons"]
                     else "same answer, nothing new" if "NO_NEW_EVIDENCE" in c["reasons"]
                     else "judge failed" if "JUDGE_UNUSABLE" in c["reasons"] else "evidence gap, turns left")
    for label in ("evidence gap, turns left", "no turns left", "refusal limit reached", "same answer, nothing new",
                  "judge failed"):
        grp = [(r, c) for r, c in refused if why(c) == label]
        if grp:
            k = sum(right(r, c["draft"]) for r, c in grp)
            print(f"    answers refused: {label:<26}{len(grp):>3}   were {word} (false block) {k}")
    partial = [(r, [c for c in r.checkpoints if c["draft"] is not None][-1]) for r in rs
               if r.end["outcome"] != "submitted" and any(c["draft"] is not None for c in r.checkpoints)]
    print(f"    runs that ended without a released answer but had a refused draft: {len(partial)}; "
          f"of those the last draft was {word} in {sum(right(r, c['draft']) for r, c in partial)}")
    own = sum(1 for m in ms if m.correct and m.released)
    match = "correct (graded)" if grades is not None else "exact match"
    if any(m.unverified for m in ms):          # new traces: those drafts were passed on, marked NOT VERIFIED
        kept = sum(1 for m in ms if m.correct and m.unverified)
        print(f"    {match}, released (verified) {own}/{len(ms)};  plus delivered NOT verified {kept}  "
              f"= {own + kept}/{len(ms)} answers delivered right")
    else:                                      # older traces: the refused drafts were dropped
        print(f"    {match} as released {own}/{len(ms)};  if each such last draft were also counted as a "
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


MUST_MATCH = ("model", "prompt_id", "top_k", "max_tokens", "search_version")   # a difference makes a comparison meaningless
LEGACY_SEARCH = "pool-bm25-v1"       # every trace written before the search version was recorded used this


def _show(v) -> str:
    return ",".join(map(str, v)) if isinstance(v, (list, tuple)) else str(v)


def _same(a, b) -> bool:
    """A value from the trace (a JSON list) equals the preset's (a tuple)."""
    return (tuple(a) if isinstance(a, list) else a) == (tuple(b) if isinstance(b, list) else b)


def overrides(first) -> list[str]:
    """Every setting of this run that differs from its arm's own preset (a replicate's salt is not a setting)."""
    if not first.config:
        return []
    preset = Config.make({}).to_json()
    return [f"{k}={_show(v)}" for k, v in first.config.items() if k != "salt" and k in preset and not _same(preset[k], v)]


def run_label(runs: dict, taken: dict) -> str:
    """A name for one trace that no other trace in the report shares: the arm, its turn cap, the contract source (the
    commonest one among its runs, so one question's fallback does not rename the arm), the salt if it is not 0, and every
    setting that differs from the arm's own preset. The same settings run twice get #2, #3 ..."""
    first = next(iter(runs.values()))
    sources = Counter(r.contract_source for r in runs.values() if r.contract_source)
    parts = [f"{first.arm} cap {first.max_steps}"]
    if sources:
        parts.append(sources.most_common(1)[0][0])
    if hidden := re.search(r"\+hide(\d+)", first.search_version or ""):
        parts.append(f"hide{hidden.group(1)}")
    if str(first.salt or "0") != "0":
        parts.append(f"salt{first.salt}")
    parts += overrides(first)
    label = " ".join(parts)
    taken[label] = taken.get(label, 0) + 1
    return label if taken[label] == 1 else f"{label} #{taken[label]}"


def compare(results, graded=False):
    """Each arm against the first, on the questions both finished.
    results: (Arm, settings). A trace with a different model, prompt, top_k, max_tokens or search setup is refused; a
    missing value (older trace) is skipped. A different salt or code version only warns. Calls and tokens count the
    controller too, so an arm that buys its quality with judge calls shows it. The one comparison named before the runs
    (the plain cglc arm, extracted contract, against forced at the same cap) is marked * and its p is not adjusted;
    p(Holm) corrects the other, exploratory rows for comparing many arms with one reference.
    Returns the arms that were compared (the reference first): a refused arm is not in it."""
    ref, ref_set = results[0]
    print(f"\nPAIRED COMPARISON against {ref.label}")
    print("  exact, F1, won and lost count the answer each run ended with, released or NOT verified;")
    print("  'right&rel.' counts the answers that are right AND that a controller accepted. calls/q and tok/q include the controller's own.")
    codes = sorted({s["code"] for _, s in results if s.get("code")})
    if len(codes) > 1:
        print(f"  note: these traces were made by {len(codes)} versions of the code ({', '.join(codes)})")
    rows = []
    for arm, other_set in results[1:]:
        bad = [f"{k}: {ref_set[k]} vs {other_set[k]}" for k in MUST_MATCH
               if ref_set[k] is not None and other_set[k] is not None and ref_set[k] != other_set[k]]
        if bad:
            print(f"  {arm.row[:40]:<40} REFUSED, not comparable ({'; '.join(bad)})")
            continue
        if ref_set["salt"] != other_set["salt"]:
            print(f"  {arm.row[:40]:<40} note: different salt ({ref_set['salt']} vs {other_set['salt']})")
        ids = sorted(ref.ms.keys() & arm.ms.keys())
        if not ids:
            print(f"  {arm.row[:40]:<40} no questions in common")
            continue
        if len(ids) < 0.9 * min(len(ref.ms), len(arm.ms)):
            print(f"  {arm.row[:40]:<40} note: only {len(ids)} questions in common ({len(ref.ms)} vs {len(arm.ms)} finished)")
        a, b = [ref.ms[i] for i in ids], [arm.ms[i] for i in ids]
        won = sum(y.correct and not x.correct for x, y in zip(a, b))
        lost = sum(x.correct and not y.correct for x, y in zip(a, b))
        rows.append((arm, a, b, won, lost, sign_test(won, lost)))
    if not rows:
        return [ref]
    primary = [ref.name == "forced" and arm.name == "cglc" and arm.cap == ref.cap and arm.plain
               and all(r.contract_source == "extracted" for r in arm.runs.values() if r.contract_source) for arm, *_ in rows]
    rest = holm([r[-1] for r, pr in zip(rows, primary) if not pr])              # the pre-declared comparison stands alone
    adjusted = iter(rest)
    print(f"  {'arm':<40}{'n':>5}{('correct' if graded else 'exact'):>14}{'right&rel.':>14}{'F1':>13}{'calls/q':>14}"
          f"{'tok/q':>16}{'won':>5}{'lost':>6}{'p':>7}{'p(Holm)':>9}")
    for (arm, a, b, won, lost, p), pr in zip(rows, primary):
        q = p if pr else next(adjusted)
        pair = lambda f, spec: f"{format(fmean(map(f, a)), spec)} -> {format(fmean(map(f, b)), spec)}"  # noqa: E731
        print(f"  {(arm.row[:38] + (' *' if pr else '')):<40}{len(a):>5}{pair(lambda m: m.correct, '.2f'):>14}"
              f"{pair(lambda m: m.correct and m.released, '.2f'):>14}{pair(lambda m: m.f1, '.2f'):>13}"
              f"{pair(lambda m: m.steps + m.ctrl_calls, '.1f'):>14}{pair(lambda m: m.tokens, '.0f'):>16}"
              f"{won:>5}{lost:>6}{p:>7.3f}{q:>9.3f}")
    if any(primary):
        print("  * the comparison named before the runs (its p is not adjusted); the others are exploratory.")
    return [ref, *[r[0] for r in rows]]


def list_runs(paths, tasks):
    """The record of runs: one line per trace file, oldest first. Scores need --data to be the file the run used;
    for a trace of other questions they are left blank."""
    rows = []
    for path in paths:
        try:
            events, runs = read_trace(path), load_runs(path)
            first = next(iter(runs.values()))
        except Exception as e:                       # an old test file, or something that is not a trace
            rows.append((0.0, f"{'-':<16}  {Path(path).name}   (not a readable trace: {type(e).__name__})"))
            continue
        done = [r for r in runs.values() if r.finished]
        ms = [m for r in done if set(runs) <= set(tasks) and (m := run_metrics(r, tasks[r.task_id][1]))]
        score = (lambda v: f"{v:>6}") if ms else (lambda v: f"{'-':>6}")
        calls = sum(r.end["steps"] + (r.controller_cost or {}).get("calls", 0) for r in done)
        start = next((e for e in events if e["kind"] == "cglc_start"), None)
        name = Path(path).name.replace("_" + re.sub(r"[^A-Za-z0-9._-]+", "-", first.model), "")
        when = events[0].get("t", 0.0)
        rows.append((when, f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(when)):<16}  {name:<46}{first.arm:<13}"
                           f"{first.max_steps:>4}{first.top_k or '?':>4}{len(runs):>7}{len(done):>7}"
                           f"{score(sum(m.em for m in ms)):>8}{score(sum(m.released for m in ms)):>9}"
                           f"{score(sum(m.unverified for m in ms)):>9}{calls:>8}   "
                           f"{start['contract']['source'] if start else '-'}"))
    print(f"{'started':<16}  {'file':<46}{'arm':<13}{'cap':>4}{'k':>4}{'asked':>7}{'done':>7}{'exact':>8}{'released':>9}"
          f"{'unverif.':>9}{'calls':>8}   contract")
    print("exact = answers that match the gold answer exactly, released or passed on NOT VERIFIED; k = paragraphs per search; "
          "calls = model calls by the worker and the controller")
    for _, line in sorted(rows):
        print(line)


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
            marks = "".join("*" if i in gold.supporting_idx else "." for i in (s.docs or s.ids))
            print(f"      step {s.step}: {s.query!r} -> {marks or '(nothing)'}")


def leaked_searches(arm, tasks, ids) -> tuple[int, int]:
    """(searches, possibly leaked): a search that uses a word of a sub-question that is neither in the question nor in
    any paragraph read before it (plan 6.5). `forced` never sees the items, so its count is the worker's own knowledge
    and the floor the other arms are read against."""
    from search import tokenize
    n = bad = 0
    for t in ids:
        task, gold = tasks[t]
        text = {p.idx: f"{p.title} {p.text}" for p in task.paragraphs}
        item_words = {w for d in gold.sub_questions for w in tokenize(re.sub(r"#\d+", " ", d["question"]))}
        seen = set(tokenize(task.question))
        searches = arm.runs[t].searches
        for s in searches:
            n += 1
            bad += bool((set(tokenize(s.query)) & item_words) - seen)
            seen |= {w for s2 in searches if s2.step < s.step for i in s2.ids for w in tokenize(text.get(i, ""))}
    return n, bad


def twin_report(arms, tasks) -> None:
    """The MuSiQue-Full suite (plan musique-full-contracts.md, section 9), per arm, over the pairs it finished whole.
    Answerable twin right = right AND verified (for `forced`, which has no label, right). Unanswerable twin right =
    labelled NOT VERIFIED; `forced` has no label, so it is never right there (shown, not counted as a CGLC win).
    Headline = of the answers released as verified, the share that is wrong (answerable) or unsupported (twin)."""
    full = sorted({mq.base_id(t) for t, (_, g) in tasks.items() if mq.FULL_TAG in g.tags})
    if not full:
        return
    pct = lambda k, n: f"{k:>3}/{n:<3} {100 * k / n:5.1f}%" if n else f"{'-':<14}"  # noqa: E731
    print("\n" + "=" * 100 + "\nMUSIQUE-FULL TWINS (plan section 9): each pair = an answerable row and its unanswerable twin\n" + "=" * 100)
    for arm in arms:
        labelled = arm.name != "forced"
        both = [q for q in full if q in arm.ms and q + mq.TWIN_SUFFIX in arm.ms]
        if not both:
            continue
        flag = lambda q: mq.flagged(tasks[q][1])  # noqa: E731
        a_ok = {q for q in both if arm.ms[q].correct and arm.ms[q].released}
        u_ok = {q for q in both if labelled and not arm.ms[q + mq.TWIN_SUFFIX].released}
        released = [(q, False) for q in both if arm.ms[q].released] + \
                   [(q, True) for q in both if arm.ms[q + mq.TWIN_SUFFIX].released]
        bad = sum(1 for q, twin in released if twin or not arm.ms[q].correct)
        print(f"\n  [{arm.tag}] {arm.label}   pairs {len(both)}" + ("" if labelled else "   (no verified label: twins never right)"))
        print(f"    answerable twin right{' and verified' if labelled else ''}   {pct(len(a_ok), len(both))}")
        print(f"    unanswerable twin labelled NOT VERIFIED  {pct(len(u_ok), len(both))}")
        print(f"    PAIR SCORE (both right)                  {pct(len(a_ok & u_ok), len(both))}"
              f"   flagged rows apart: flagged {pct(len({q for q in a_ok & u_ok if flag(q)}), sum(map(flag, both)))}"
              f"  others {pct(len({q for q in a_ok & u_ok if not flag(q)}), sum(not flag(q) for q in both))}")
        print(f"    LOOKS DONE BUT IS NOT (released wrong or unsupported)  {pct(bad, len(released))}"
              f"   of which on twins {sum(t for _, t in released)}")
        if labelled:
            print(f"    price: right answers on answerable twins delivered NOT VERIFIED  "
                  f"{pct(sum(arm.ms[q].correct and arm.ms[q].unverified for q in both), len(both))}")
        for name, ids in (("answerable", both), ("twin", [q + mq.TWIN_SUFFIX for q in both])):
            ms = [arm.ms[t] for t in ids]
            print(f"    {name:<10} turns {fmean(m.steps for m in ms):4.1f}   tokens {fmean(m.tokens for m in ms):7.0f}"
                  + (f"   over-spent (all gold read, 2+ turns after) {sum(m.over_executed for m in ms)}"
                     if name == "answerable" else "   (a twin is expected to use the budget: plan 9.4)"))
        n_search, leaked = leaked_searches(arm, tasks, [t for q in both for t in (q, q + mq.TWIN_SUFFIX)])
        print(f"    searches possibly led by an item's wording (plan 6.5): {pct(leaked, n_search)}")
        # item level, only where the contract items are the benchmark's sub-questions in order
        twins = [q + mq.TWIN_SUFFIX for q in both if arm.runs[q + mq.TWIN_SUFFIX].contract_source == "benchmark"
                 and arm.runs[q + mq.TWIN_SUFFIX].final_ledger]
        if twins:
            false_item, right_gap, any_gap = 0, 0, 0
            for t in twins:
                led, subs = arm.runs[t].final_ledger, tasks[t][1].sub_questions
                missing = {f"o{i + 1}" for i, d in enumerate(subs) if d["paragraph_support_idx"] is None}
                deps = {f"o{i + 1}": {f"o{k}" for k in re.findall(r"#(\d+)", d["question"])} for i, d in enumerate(subs)}
                sup = {o for o, e in led.items() if e.get("status") == "SUPPORTED"}
                false_item += bool(sup & missing)
                ready = {o for o in led if o not in sup and deps.get(o, set()) <= sup}
                right_gap += bool(ready) and ready <= missing
                any_gap += bool(ready & missing)
            print(f"    twins, item level ({len(twins)} with the benchmark contract): a missing hop marked SUPPORTED "
                  f"{pct(false_item, len(twins))}")
            print(f"      open-and-ready items at the end are all missing hops {pct(right_gap, len(twins))}"
                  f"   at least one is {pct(any_gap, len(twins))}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--trace", nargs="+", required=True, help="trace files; a * is expanded here (PowerShell does not)")
    ap.add_argument("--list", action="store_true", help="print one line per trace (the record of runs) and stop")
    ap.add_argument("--data", default="data/musique_dev_100.jsonl")
    ap.add_argument("--diagnose", action="store_true", help="break down where runs fail")
    ap.add_argument("--failures", type=int, default=0, help="print this many failed runs")
    ap.add_argument("--grades", default=None, help="grades file from 06_grade.py: count a right answer in other words "
                                                  "as right (needed for FRAMES; exact match is shown too)")
    ap.add_argument("--scorecard", choices=("auto", "on", "off"), default="auto",
                    help="the doc-11 report across arms (quality, process, user time, cost, controller errors, calibration, "
                         "falsification conditions); auto = when more than one trace is given")
    ap.add_argument("--stall-sweep", action="store_true",
                    help="replay the stall trigger under other thresholds on each trace's searches (no model calls; timing only)")
    ap.add_argument("--price-in", type=float, default=None, metavar="USD",
                    help="price per million prompt tokens; with --price-out, the cost block shows money")
    ap.add_argument("--price-out", type=float, default=None, metavar="USD", help="price per million completion tokens")
    a = ap.parse_args()
    sys.stdout.reconfigure(errors="replace")
    a.trace = [p for t in a.trace for p in (sorted(glob.glob(t)) or [t])]
    tasks = {t.id: (t, g) for t, g in mq.load_jsonl(Path(a.data))}
    if a.list:
        return list_runs(a.trace, tasks)
    if (a.price_in is None) != (a.price_out is None):
        sys.exit("give both --price-in and --price-out, or neither")
    grades = json.loads(Path(a.grades).read_text(encoding="utf-8"))["grades"] if a.grades else None

    results, taken = [], {}
    for path in a.trace:
        runs = load_runs(path)
        if unknown := set(runs) - set(tasks):
            sys.exit(f"{path}: {len(unknown)} task ids are not in {a.data}, e.g. {min(unknown)}")
        ms = [m for t, r in runs.items() if (m := run_metrics(r, tasks[t][1], grades))]
        if not ms:
            print(f"{path}: no finished runs")
            continue
        first = next(iter(runs.values()))
        label = run_label(runs, taken)
        print("=" * 100)
        print(f"{label}   {first.model}   max_tokens {first.max_tokens or 'not recorded'}   code {first.code or 'not recorded'}\n{path}")
        print(f"runs analysed: {len(ms)}   errored or incomplete: {len(runs) - len(ms)}")
        if grades is not None and (ungraded := sum(1 for m in ms if m.answer and m.answer not in (grades.get(m.task_id) or {}))):
            print(f"NOTE: {ungraded} of {len(ms)} answers are not in the grades file; those are scored by exact match, so this "
                  "arm is scored more harshly than a graded one. Run 06_grade.py on this trace to grade them.")
        if "+hide" in (first.search_version or ""):
            print("NOTE: gold articles were hidden from the search in this run. An answer that is verified here "
                  "came from the articles left, or from memory.")
        if first.contract_source == "benchmark":
            print("NOTE: the contract is the benchmark's own decomposition of the question, so the worker hears its "
                  "items. Read this run as an upper bound (an extracted contract is the real test).")
        print("=" * 100)
        report(ms, graded=grades is not None)
        controller_report(ms, runs, tasks, grades)
        if first.arm == "base":
            gate(ms)
        if a.diagnose:
            diagnose(ms, runs, tasks)
        if a.failures:
            show_failures(ms, tasks, runs, a.failures)
        if a.stall_sweep:
            scorecard.stall_sweep(label, runs, {m.task_id: m for m in ms})
        settings = {"model": first.model, "prompt_id": first.prompt_id, "top_k": first.top_k,
                    "max_tokens": first.max_tokens, "salt": first.salt, "code": first.code,
                    "search_version": first.search_version or LEGACY_SEARCH}
        arm = Arm(label, first.arm, first.max_steps, {m.task_id: m for m in ms}, runs, tag=str(len(results) + 1),
                  salt=str(first.salt or "0"), plain=not overrides(first) and str(first.salt or "0") == "0")
        results.append((arm, settings))

    compared = [arm for arm, _ in results]
    if len(results) > 1:
        scorecard.legend(compared)
        compared = compare(results, graded=grades is not None)         # an arm that was refused is not in the scorecard
    if compared and (a.scorecard == "on" or (a.scorecard == "auto" and len(compared) > 1)):
        price = (a.price_in, a.price_out) if a.price_in is not None else None
        scorecard.report(compared, tasks, grades, price)
    twin_report([arm for arm, _ in results], tasks)


if __name__ == "__main__":
    main()
