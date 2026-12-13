"""The cross-arm report for doc section 11: quality, process, user time and cost in the doc's order (1.1: the
objective is lexicographic, so a cheaper arm is not better if it is worse on an earlier line), the controller's own
errors, calibration, the six falsification conditions (11.3) and an offline sweep of the stall trigger (14.7).

Everything here reads traces that already exist: no model calls. Gold is used to score, never by a controller.
Printing only; the numbers come from metrics.py, whose docstring defines every measure the doc leaves undefined.

What this report cannot say, and does not pretend to: with 100 paired questions an interval of about +-10 points is
normal, so "no detectable advantage" is not "matches". Falsification condition 5 (held-out task families) needs a
separate dataset and the frozen test set, so it is a reminder here, not a number.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import fmean

from metrics import is_right, sign_test, wilson
from signals import StallConfig, stall_step

LABEL_W = 44
SIMPLE = ("base", "forced", "prompted")      # the comparators of falsification condition 1


@dataclass
class Arm:
    label: str          # unique per trace: arm, cap, contract and any setting that differs from the arm's preset
    name: str           # the arm: base, forced, prompted, closed or cglc
    cap: int
    ms: dict            # task id -> metrics.RunMetrics (finished runs only)
    runs: dict          # task id -> metrics.Run
    tag: str = ""       # short number shown in every table row; the full label is listed once in `legend`
    salt: str = "0"     # a replicate is compared only with arms of the same salt
    plain: bool = False  # the arm exactly as its preset says, salt 0: the only kind the pre-declared comparison uses

    @property
    def controlled(self) -> bool:
        return self.name.startswith("cglc")

    @property
    def row(self) -> str:
        return f"[{self.tag}] {self.label}" if self.tag else self.label


# ------------------------------------------------------------------ small statistics
def holm(ps: list[float]) -> list[float]:
    """Holm-Bonferroni adjusted p-values, in the order given. Many arms are compared with one reference, so an
    unadjusted p of 0.04 among twelve is not evidence."""
    order = sorted(range(len(ps)), key=lambda i: ps[i])
    out, running = [1.0] * len(ps), 0.0
    for rank, i in enumerate(order):
        running = max(running, min(1.0, (len(ps) - rank) * ps[i]))
        out[i] = running
    return out


MIN_DIFFER = 10      # below this many questions on which the two arms differ, the normal-approximation interval is not trusted


def paired(a: list[bool], b: list[bool]) -> tuple[float, float, float, int, int]:
    """b minus a, as a share of the questions, with an approximate 95% interval, then b's wins and losses.
    (The standard interval for two proportions measured on the same questions.) With fewer than MIN_DIFFER questions on
    which the arms differ the interval is nan: it would print a zero-width "tie" or a bound that the exact sign test
    contradicts. Read the sign test (_verdict) then."""
    n = len(a)
    wins = sum(y and not x for x, y in zip(a, b))
    losses = sum(x and not y for x, y in zip(a, b))
    d = (wins - losses) / n if n else 0.0
    if wins + losses < MIN_DIFFER:
        return d, math.nan, math.nan, wins, losses
    var = max(0.0, wins + losses - (wins - losses) ** 2 / n) / n ** 2
    half = 1.96 * math.sqrt(var)
    return d, d - half, d + half, wins, losses


def _ci_text(lo: float, hi: float) -> str:
    return "95% [n/a: too few questions differ]" if math.isnan(lo) else f"95% [{100 * lo:+.1f}, {100 * hi:+.1f}]"


def _verdict(wins: int, losses: int) -> str:
    """Who is ahead, by the exact sign test on the questions where the arms differ (the same test 04's table prints)."""
    p = sign_test(wins, losses)
    side = "ahead" if wins > losses else "behind"
    return f"{side} (p={p:.3f})" if p < 0.05 else f"no detectable difference (p={p:.3f})"


def _pct(k: float, n: float) -> str:
    return f"{100 * k / n:.1f}%" if n else "-"


def _avg(xs, spec: str = ".2f") -> str:
    xs = [x for x in xs if x is not None]
    return format(fmean(xs), spec) if xs else "-"


def _table(title: str, head: list[tuple[str, int]], rows: list[tuple[str, list[str]]]) -> None:
    print(f"\n  {title}")
    print("  " + f"{'arm':<{LABEL_W}}" + "".join(f"{h:>{w}}" for h, w in head))
    for label, cells in rows:
        print("  " + f"{label[:LABEL_W]:<{LABEL_W}}" + "".join(f"{c:>{w}}" for c, (_, w) in zip(cells, head)))


def legend(arms: list[Arm]) -> None:
    """The full label of every arm once, under the short number the tables show in each row."""
    print("\n  ARMS (the number in [ ] is what the tables use)")
    for a in arms:
        print(f"    {a.row}")


def common_ids(arms: list[Arm]) -> list[str]:
    return sorted(set.intersection(*(set(a.ms) for a in arms))) if arms else []


# ------------------------------------------------------------------ the four blocks, in the doc's order
def blocks(arms: list[Arm], ids: list[str], price: tuple[float, float] | None = None) -> None:
    n = len(ids)
    ms = {a.label: [a.ms[i] for i in ids] for a in arms}
    print(f"\n  SCORECARD over the {n} questions every arm finished (doc 1.1 order: quality, process, user time, cost)")

    _table("1. QUALITY", [("correct", 9), ("(95% CI)", 14), ("right+rel.", 11), ("F1", 7), ("answered", 10)],
           [(a.row, [_pct(sum(m.correct for m in ms[a.label]), n), _wilson_text(sum(m.correct for m in ms[a.label]), n),
                       _pct(sum(m.correct and m.released for m in ms[a.label]), n),
                       _avg(m.f1 for m in ms[a.label]), _pct(sum(m.answer is not None for m in ms[a.label]), n)])
            for a in arms])

    _table("2. PROCESS (compliance, premature completion, grounding)",
           [("premature", 11), ("gold read", 11), ("wrong+rel.", 12), ("coverage", 10), ("rcpt prec", 11), ("rcpt rec", 10)],
           [(a.row, [_pct(sum(m.premature for m in ms[a.label]), n),
                       _pct(sum(m.gold_step is not None for m in ms[a.label]), n),
                       _pct(sum(m.released and not m.correct for m in ms[a.label]), n),
                       _avg(m.coverage for m in ms[a.label]), _avg(m.receipt_precision for m in ms[a.label]),
                       _avg(m.receipt_recall for m in ms[a.label])]) for a in arms])
    print("    wrong+rel. = answers a controller (or the worker) released that were wrong. coverage = share of contract items "
          "SUPPORTED at the last check;\n    rcpt prec/rec = documents behind the receipts that are gold / gold documents behind a receipt. "
          "Hard duties: none are declared by MuSiQue or FRAMES, so that gate is not exercised.")

    _table("3. USER TIME", [("repair/q", 10), ("steps/q", 9), ("1st usable", 12), ("never", 8)],
           [(a.row, [_avg(m.repair_turns for m in ms[a.label]), _avg((m.steps for m in ms[a.label]), ".1f"),
                       _avg((m.first_usable_step for m in ms[a.label]), ".1f"),
                       _pct(sum(m.first_usable_step is None for m in ms[a.label]), n)]) for a in arms])
    print("    repair/q = answers refused per question; 1st usable = step of the first right answer (when there was one); "
          "never = no proposed answer was right.")

    head = [("wkr calls", 10), ("ctl calls", 10), ("tok/q", 9), ("ctl share", 10), ("wkr s/q", 9), ("ctl s/q", 9)]
    if price:
        head.append(("$/q", 9))
    rows, pts = [], {}
    for a in arms:
        g = ms[a.label]
        tok = fmean(m.tokens for m in g)
        pts[a.label] = (sum(m.correct for m in g), tok)
        cells = [_avg((m.steps for m in g), ".1f"), _avg((m.ctrl_calls for m in g), ".1f"), f"{tok:.0f}",
                 _pct(sum(m.ctrl_tokens for m in g), sum(m.tokens for m in g)),
                 _avg((m.worker_latency for m in g), ".0f"), _avg((m.ctrl_latency for m in g), ".0f")]
        if price:
            cells.append(f"{fmean((m.prompt_tokens + m.ctrl_prompt) * price[0] + (m.completion_tokens + m.ctrl_completion) * price[1] for m in g) / 1e6:.4f}")
        rows.append((a.row, cells))
    _table("4. COST (worker and controller apart; tokens are worker + controller)", head, rows)
    front = [lab for lab, (c, t) in pts.items()
             if not any((c2 >= c and t2 <= t) and (c2 > c or t2 < t) for l2, (c2, t2) in pts.items() if l2 != lab)]
    print(f"    on the quality-vs-tokens frontier (no other arm is at least as right with fewer tokens): {', '.join(front)}")
    print("    latency is server time per call (a cached reply keeps the time it took when made); the rate limiter's waiting "
          "is not in it. Money: "
          + ("priced at the rates given." if price else "not computed (the hosted API is free); tokens are the cost measure."))


def _wilson_text(k: int, n: int) -> str:
    lo, hi = wilson(k, n)
    return f"[{100 * lo:.0f},{100 * hi:.0f}]"


# ------------------------------------------------------------------ behaviour and the controller's own errors
def behaviour(arms: list[Arm], ids: list[str]) -> None:
    ms = {a.label: [a.ms[i] for i in ids] for a in arms}
    n = len(ids)
    _table("5. BEHAVIOUR", [("over-exec", 11), ("stalled", 9), ("persist", 9)],
           [(a.row, [_pct(sum(m.over_executed for m in ms[a.label]), n),
                       _pct(sum(m.stall_step is not None for m in ms[a.label]), n),
                       _avg((m.persistence for m in ms[a.label]), ".1f")]) for a in arms])
    print("    over-exec = all gold read and 2+ steps spent after; stalled = a structural stall occurred (default thresholds); "
          "persist = searches after the first stall before a gold document was first read.")
    ctl = [a for a in arms if a.controlled]
    if not ctl:
        return
    rows = []
    for a in ctl:
        g = ms[a.label]
        mid = sum(m.midrun_checkpoints for m in g)
        red = sum(m.redirects for m in g)
        rows.append((a.row, [_avg((m.midrun_checkpoints for m in g), ".1f"),
                               _pct(sum(m.unnecessary_checkpoints for m in g), mid),
                               f"{sum(m.redirects_recovered for m in g)}/{red}", f"{sum(m.redirects_wrong for m in g)}/{red}",
                               _pct(sum(m.missed_stall for m in g), n),
                               f"{sum(m.contradictions_cleared for m in g)}/{sum(m.contradictions_seen for m in g)}"]))
    _table("6. CONTROLLER ERRORS (false allow and false block are in the per-arm report above)",
           [("mid chk/q", 11), ("unneeded", 10), ("redir ok", 10), ("redir bad", 11), ("missed st.", 12), ("confl clr", 11)], rows)
    print("    unneeded = mid-run checkpoints that used the judge, raised no item and resolved no conflict, and were a plain "
          "CONTINUE or REDIRECT with no stall or blocker behind them; redir ok = a later checkpoint showed progress;\n"
          "    redir bad = the direction had just read new gold; missed st. = share of all questions in which a stall (the "
          "run's own thresholds) had no checkpoint at or just after it; confl clr = conflicts cleared / raised.")


# ------------------------------------------------------------------ calibration
def calibration(arms: list[Arm], tasks: dict, grades: dict | None, ids: list[str]) -> None:
    for a in (x for x in arms if x.controlled):
        conf = {k: [0, 0] for k in ("LOW", "MEDIUM", "HIGH")}
        act = {0.0: [0, 0], 0.5: [0, 0], 1.0: [0, 0]}
        for tid, run in a.runs.items():
            if tid not in ids:
                continue
            gold, cps = tasks[tid][1], run.checkpoints
            for i, c in enumerate(cps):
                if (c["draft"] is not None and c["decision"] == "ALLOW_FINALIZE" and c["confidence"] in conf
                        and "JUDGE_UNUSABLE_ALLOWED_UNVERIFIED" not in c["reasons"]):
                    conf[c["confidence"]][0] += 1
                    conf[c["confidence"]][1] += is_right(grades, tid, c["draft"], gold)
                if c["draft"] is None and c["decision"] in ("CONTINUE", "VERIFY", "REDIRECT") and c["scores"]:
                    delta = (c["scores"].get(c["decision"]) or {}).get("delta")
                    later = next((x for x in cps[i + 1:] if x["eff_support"] is not None), None)
                    if delta in act and later is not None:
                        act[delta][0] += 1
                        act[delta][1] += (later["eff_support"] or 0) > 0 or (later["eff_contradiction"] or 0) > 0
        print(f"\n  CALIBRATION  {a.label}")
        print("    judge confidence on allowed answers -> share of those answers that were right:  "
              + "   ".join(f"{k} {_pct(r, n)} (n={n})" for k, (n, r) in conf.items()))
        print("    predicted progress of the chosen action -> share of those leases after which an item rose or a conflict cleared:  "
              + "   ".join(f"{k} {_pct(r, n)} (n={n})" for k, (n, r) in act.items()))
    if any(a.controlled for a in arms):
        print("    A calibrated judge would show the share rising from LOW to HIGH. Answers allowed without a new judge call "
              "carry no confidence and are not counted; a repeated answer on unchanged evidence reuses the earlier judgment and is.")


# ------------------------------------------------------------------ the six falsification conditions (doc 11.3)
def falsification(arms: list[Arm], ids: list[str]) -> None:
    ctl = [a for a in arms if a.name == "cglc"]
    print("\n  FALSIFICATION CONDITIONS (doc 11.3). Each line is a number to read, not a verdict: "
          "'no detectable difference' with 100 questions is weak evidence either way.")
    if not ctl:
        print("    needs a cglc arm in the same report.")
        return
    right = lambda a: [a.ms[i].correct for i in ids]               # noqa: E731
    tokens = lambda a: fmean(a.ms[i].tokens for i in ids)          # noqa: E731
    calls = lambda a: fmean(a.ms[i].steps + a.ms[i].ctrl_calls for i in ids)   # noqa: E731
    for c in ctl:
        simple = [a for a in arms if a.name in SIMPLE and a.salt == c.salt]     # a replicate meets its own salt only
        same = next((o for o in simple if o.name == "forced" and o.cap == c.cap), None)
        if not simple:
            print(f"\n    {c.row}: no base / forced / prompted arm with salt {c.salt} in this report, so conditions "
                  "1, 2, 3 and 6 are not computed for it.")
            continue
        best = max(simple, key=lambda a: (sum(right(a)), -tokens(a)))      # may be at another cap: its row says which
        if same is None:
            print(f"\n    {c.row}: no forced arm at cap {c.cap} in this report, so there is no same-cap comparison; "
                  "the best simple arm is shown (it may have a different budget).")
        comparators = ([("same-cap forced", same)] if same else []) + ([("best simple arm", best)] if best is not same else [])
        for tag, o in comparators:
            d, lo, hi, w, l = paired(right(o), right(c))
            g = [c.ms[i] for i in ids]
            h = [o.ms[i] for i in ids]
            print(f"\n    {c.row}  vs  {o.row}  ({tag})")
            print(f"      correct {100 * d:+.1f} pts  {_ci_text(lo, hi)}   CGLC won {w}, lost {l}")
            print(f"      1. does a simple prompt or fixed budget match CGLC?   CGLC {_verdict(w, l)}")
            ratio = tokens(c) / tokens(o) if tokens(o) else float("nan")
            ahead = w > l and sign_test(w, l) < 0.05
            print(f"      2. does controller overhead cancel the saving?        tokens/q {tokens(c):.0f} vs {tokens(o):.0f} "
                  f"({100 * (ratio - 1):+.0f}%), calls/q {calls(c):.1f} vs {calls(o):.1f}"
                  + ("   -> costs more and is not detectably better" if ratio > 1 and not ahead else ""))
            print(f"      3. premature or unsupported answers up?               premature {_pct(sum(m.premature for m in g), len(g))} "
                  f"vs {_pct(sum(m.premature for m in h), len(h))}; released but wrong {_pct(sum(m.released and not m.correct for m in g), len(g))} "
                  f"vs {_pct(sum(m.released and not m.correct for m in h), len(h))}")
            tot = sum(m.tokens for m in g)
            print(f"      6. does the controller duplicate worker effort?       controller is {_pct(sum(m.ctrl_tokens for m in g), tot)} of all tokens, "
                  f"{_avg((m.ctrl_calls for m in g), '.1f')} calls/q beside the worker's {_avg((m.steps for m in g), '.1f')}")
    for c in ctl:
        print(f"\n    4. REDIRECT versus extra budget in the same direction: not measured (no run switches REDIRECT off); "
              f"REDIRECT chosen {sum(c.ms[i].redirects for i in ids)} times in {c.label}")
    print("\n    5. benefits vanish on held-out task families or depend on easy contract cues?   not computable inside one report: "
          "compare the MuSiQue benchmark-contract runs (the contract is the benchmark's own decomposition: an upper bound) with "
          "the extracted-contract runs, FRAMES, and the frozen test sets.")


# ------------------------------------------------------------------ offline stall sweep (doc 14.7)
def stall_sweep(label: str, runs: dict, ms: dict) -> None:
    """When would the structural stall trigger have fired under other thresholds, on the searches this trace
    already made? This is timing only: a trigger that fires earlier would also change what the worker does next, which
    only a new run can show."""
    print(f"\n  STALL SWEEP (offline replay, timing only)  {label}   {len(ms)} runs")
    print(f"    {'tau_j':>6}{'tau_u':>7}{'p':>3}{'window':>8}{'fires in':>11}{'mean step':>11}{'gold done':>11}{'gold not yet':>14}")
    for tj in (0.3, 0.5, 0.7):
        for tu in (0.0, 0.2):
            for p in (1, 2, 3):
                for w in (None, 3):
                    fired = []
                    for tid, m in ms.items():
                        ss = stall_step(runs[tid].searches, StallConfig(tj, tu, p, w))
                        if ss is not None:
                            fired.append((ss, m.gold_step))
                    done = sum(g is not None and ss >= g for ss, g in fired)
                    print(f"    {tj:>6}{tu:>7}{p:>3}{str(w or 'all'):>8}{_pct(len(fired), len(ms)):>11}"
                          f"{_avg((ss for ss, _ in fired), '.1f'):>11}{done:>11}{len(fired) - done:>14}")
    print("    gold done = it fired after every gold document was already read (stopping there saves searches); "
          "gold not yet = it fired while a gold document was still missing (a redirect case).")


def headline(arms: list[Arm], ids: list[str]) -> None:
    """The short version, printed last: each cglc arm beside its same-cap forced arm. Same numbers as the tables above."""
    n = len(ids)
    for c in (a for a in arms if a.name == "cglc"):
        f = next((a for a in arms if a.name == "forced" and a.cap == c.cap and a.salt == c.salt), None)
        if f is None:
            continue
        g, h = [c.ms[i] for i in ids], [f.ms[i] for i in ids]
        d, lo, hi, w, l = paired([m.correct for m in h], [m.correct for m in g])
        tok_c, tok_f = fmean(m.tokens for m in g), fmean(m.tokens for m in h)
        rows = [("answers right (any answer given)", sum(m.correct for m in h), sum(m.correct for m in g)),
                ("right AND released as verified", sum(m.correct and m.released for m in h), sum(m.correct and m.released for m in g)),
                ("released but WRONG", sum(m.released and not m.correct for m in h), sum(m.released and not m.correct for m in g)),
                ("no answer at all", sum(m.answer is None for m in h), sum(m.answer is None for m in g))]
        print("\n" + "=" * 70)
        print(f"  SUMMARY  forced vs cglc   ({n} questions both finished)")
        print("=" * 70)
        print(f"  {'':36}{'forced':>10}{'cglc':>10}")
        for name, a, b in rows:
            print(f"  {name:36}{f'{a}/{n}':>10}{f'{b}/{n}':>10}")
        print(f"  {'tokens per question':36}{tok_f:>10.0f}{tok_c:>10.0f}   ({100 * (tok_c / tok_f - 1):+.0f}% for cglc)")
        print(f"  {'model calls per question':36}{fmean(m.steps + m.ctrl_calls for m in h):>10.1f}"
              f"{fmean(m.steps + m.ctrl_calls for m in g):>10.1f}")
        print(f"\n  Questions where only ONE arm was right:  cglc {w}, forced {l}  -> {_verdict(w, l)}")
        print("  One run per arm: a hint, not a finding. Check the hop columns above before trusting a gap.")
        print("=" * 70)


def report(arms: list[Arm], tasks: dict, grades: dict | None, price: tuple[float, float] | None = None) -> None:
    ids = common_ids(arms)
    if not ids:
        print("\n  SCORECARD: the arms have no question in common.")
        return
    blocks(arms, ids, price)
    behaviour(arms, ids)
    calibration(arms, tasks, grades, set(ids))
    falsification(arms, ids)
    headline(arms, ids)
