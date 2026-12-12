"""Where do runs fail, and could a controller have helped? Offline; uses gold."""
from __future__ import annotations

from collections import Counter
from statistics import fmean

from search import PoolSearch
from task import Gold, Task
from worker import TOP_K


def oracle_queries(gold: Gold):
    """Yield (query, gold paragraph id) per hop, with earlier gold answers filled in."""
    answers: list[str] = []
    for sub in gold.sub_questions:
        query = sub["question"]
        for number, answer in enumerate(answers, 1):
            query = query.replace(f"#{number}", answer)
        yield query, sub["paragraph_support_idx"]
        answers.append(sub["answer"])


def reachable(task: Task, gold: Gold, retrieved, k: int = TOP_K) -> bool:
    """Could ideal queries have returned every gold paragraph the worker missed? `k` is the number of
    paragraphs per search the run used (a trace records it; the default is today's setting)."""
    index, seen = PoolSearch(task), set(retrieved)
    return all(idx in {h.idx for h in index.search(query, k=k)}
               for query, idx in oracle_queries(gold) if idx not in seen)


def diagnose(metrics, runs, tasks) -> None:
    groups: dict[tuple[str, bool], list] = {}
    for m in metrics:
        groups.setdefault((m.outcome, m.gold_step is not None), []).append(m)

    print("\n  WHERE RUNS END UP")
    print(f"    {'outcome':<11}{'all gold':<10}{'runs':>5}{'exact':>7}{'F1':>6}{'cut off':>9}{'stalled':>9}")
    for (outcome, found), g in sorted(groups.items()):
        print(f"    {outcome:<11}{'found' if found else 'missed':<10}{len(g):>5}{sum(m.em for m in g):>7}"
              f"{fmean(m.f1 for m in g):>6.2f}{sum(m.truncated > 0 for m in g):>9}"
              f"{sum(m.stall_step is not None for m in g):>9}")

    # "could ideal queries have reached it" needs the benchmark's own sub-questions; a dataset without them skips it
    missed = [m for m in metrics if m.gold_step is None and tasks[m.task_id][1].sub_questions]
    can = Counter((m.outcome, reachable(*tasks[m.task_id], runs[m.task_id].seen_docs(),
                                        runs[m.task_id].top_k or TOP_K)) for m in missed)
    print("\n  MISSED GOLD: could ideal queries have reached it? (a controller cannot help if not)")
    for (outcome, ok), n in sorted(can.items()):
        print(f"    {outcome:<11}{'reachable' if ok else 'unreachable':<13}{n:>4}")

    wrong = [m for m in metrics if m.outcome == "submitted" and m.gold_step is not None and not m.em]
    print(f"\n  SUBMITTED WITH ALL GOLD BUT NOT AN EXACT MATCH ({len(wrong)})")
    for m in wrong:
        print(f"    F1 {m.f1:.2f}  gold {tasks[m.task_id][1].answer!r}  answer {m.answer!r}")
