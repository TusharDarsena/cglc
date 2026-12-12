"""Step 5: can a model tell, without gold, whether the evidence is sufficient?

Replays a saved trace: no new worker runs, one judge call per question.
Truth label = all gold paragraphs were among those shown to the judge.

  py 05_sufficiency.py --trace runs/base8_....jsonl              # evidence at end of run
  py 05_sufficiency.py --trace runs/base8_....jsonl --at stall   # evidence when the stall fired
"""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import musique as mq  # noqa: E402
from judge import judge_sufficiency  # noqa: E402
from metrics import load_runs  # noqa: E402
from runner import Pool, add_client_args, connect_models, run_pools, trace_path  # noqa: E402
from scoring import score_answer  # noqa: E402
from signals import stall_step  # noqa: E402
from tracelog import Trace  # noqa: E402


def evidence(runs, tasks, at):
    """task id -> (paragraphs the judge sees, run outcome)."""
    out = {}
    for task_id, run in runs.items():
        if not run.finished:
            continue
        last_read = run.end["steps"] - 1   # a search in the final turn is never read by the worker
        cut = last_read
        if at == "stall":
            if (cut := stall_step(run.searches)) is None:
                continue
            cut = min(cut, last_read)
        paragraphs = {p.idx: p for p in tasks[task_id][0].paragraphs}
        out[task_id] = ([paragraphs[i] for i in run.retrieved(cut)], run.end["outcome"])
    return out


def report(rows):
    """rows: (truth, Judgment, gold, outcome)."""
    judged = [r for r in rows if r[1].sufficient is not None]
    print(f"\njudged {len(judged)}/{len(rows)}   no usable verdict: {len(rows) - len(judged)}")
    if not judged:
        return
    for label, group in [("all", judged)] + [(o, [r for r in judged if r[3] == o])
                                             for o in sorted({r[3] for r in judged})]:
        tp = sum(t and j.sufficient for t, j, _, _ in group)
        fp = sum(not t and j.sufficient for t, j, _, _ in group)
        fn = sum(t and not j.sufficient for t, j, _, _ in group)
        tn = len(group) - tp - fp - fn
        majority = max(tp + fn, fp + tn)
        print(f"\n  {label} (n={len(group)})")
        print(f"    said enough, was enough       {tp:>4}")
        print(f"    said enough, gold missing     {fp:>4}   <- would let a bad stop through")
        print(f"    said not enough, was enough   {fn:>4}   <- would waste effort")
        print(f"    said not enough, gold missing {tn:>4}")
        print(f"    accuracy {(tp + tn) / len(group):.2f}   (always guessing the commoner label: "
              f"{majority / len(group):.2f})")
    usable = [(j, g) for t, j, g, _ in judged if t and j.sufficient]
    if usable:
        exact = sum(score_answer(j.answer, [g.answer, *g.aliases]).em for j, g in usable)
        print(f"\n  judge's own answer when it was right to say enough: {exact}/{len(usable)} exact")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--trace", required=True)
    ap.add_argument("--at", choices=("end", "stall"), default="end")
    ap.add_argument("--data", default="data/musique_dev_100.jsonl")
    ap.add_argument("--out-dir", default="runs")
    add_client_args(ap)
    a = ap.parse_args()
    sys.stdout.reconfigure(errors="replace")

    tasks = {t.id: (t, g) for t, g in mq.load_jsonl(Path(a.data))}
    runs = load_runs(a.trace)
    if unknown := set(runs) - set(tasks):
        sys.exit(f"{a.trace}: {len(unknown)} task ids are not in {a.data}, e.g. {min(unknown)}. "
                 "Pass the same --data used for the run.")
    items = evidence(runs, tasks, a.at)
    if not items:
        sys.exit("nothing to judge in this trace")
    pairs = [tasks[t] for t in items]

    # One judge model is enough; use the first one configured.
    keys = connect_models(a)[0]
    path = trace_path(a.out_dir, f"judge-{a.at}", keys.model, time.strftime("%Y%m%d_%H%M%S"))
    with Trace(path) as trace:
        def run(task, client):
            judgment = judge_sufficiency(client, task.question, items[task.id][0], a.salt)
            trace.event("judgment", task=task.id, source=str(a.trace), at=a.at, model=client.model,
                        shown=[p.idx for p in items[task.id][0]], **vars(judgment))
            return judgment

        pool = Pool(keys.model, keys.clients, keys.concurrency, pairs, run)
        run_pools([pool])

    rows = []
    for o in pool.outcomes:
        if o.result is not None:
            shown, outcome = items[o.job.task.id]
            truth = set(o.job.gold.supporting_idx) <= {p.idx for p in shown}
            rows.append((truth, o.result, o.job.gold, outcome))
    report(rows)
    if len(rows) < len(pairs):
        print(f"\n{len(pairs) - len(rows)} questions errored; rerun to fill them in")
    print(f"\nsaved: {path}")


if __name__ == "__main__":
    main()
