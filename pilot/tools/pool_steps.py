"""Does a bigger pool make the worker's later searches harder?  (follow-up to pool_check.py)

pool_check.py only looked at the first search with the raw question, which already fails almost always, so
pooling had nothing left to lower.  Here we follow each hop: the query is the hop's sub-question with ">>" turned
into a space and "#k" replaced by the true answer of hop k (a PERFECT worker that never goes wrong; this reads gold,
so it is diagnosis only).  For each hop we ask where that hop's gold paragraph ranks.

Run from pilot:  py tools/pool_steps.py --raw C:/.../musique_full_v1.0_dev.jsonl --hops 3 4 --n 100
"""
import argparse
import re
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from pool_check import build_pool, load_raw, pick  # noqa: E402
from search import PoolSearch  # noqa: E402

INF = 10 ** 9


def step_queries(gold):
    subs = gold.sub_questions
    out = []
    for d in subs:
        q = d["question"]
        q = re.sub(r"#(\d+)", lambda m: subs[int(m.group(1)) - 1]["answer"], q).replace(">>", " ")
        out.append((q, d["paragraph_support_idx"]))
    return out


def run(targets, pool_pairs, label):
    """pool_pairs None = each question's own 20 paragraphs"""
    if pool_pairs is not None:
        pool_task, key_to_idx = build_pool(pool_pairs)
        s_pool = PoolSearch(pool_task)
    ranks, foreign, size = [], [], 20
    for t, g in targets:
        if pool_pairs is None:
            s, to_new = PoolSearch(t), {p.idx: p.idx for p in t.paragraphs}
            own = set(to_new.values())
        else:
            s = s_pool
            to_new = {p.idx: key_to_idx[(p.title, p.text)] for p in t.paragraphs}
            own = set(to_new.values())
            size = len(pool_task.paragraphs)
        for q, gold_idx in step_queries(g):
            full = [h.idx for h in s.search(q, 10 ** 6)]
            gi = to_new[gold_idx]
            ranks.append(full.index(gi) + 1 if gi in full else INF)
            foreign.append(sum(i not in own for i in full[:5]))
    n = len(ranks)
    top = lambda k: 100 * sum(r <= k for r in ranks) / n
    found = [r for r in ranks if r < INF]
    print(f"{label:<26} paras={size:<5} hops={n}  gold in top1 {top(1):4.1f}%  top5 {top(5):4.1f}%  top10 {top(10):4.1f}%  "
          f"median rank {statistics.median(ranks) if statistics.median(ranks) < INF else 'none'}  "
          f"mean rank(found) {statistics.mean(found):.1f}  other-questions' paragraphs in top5 {sum(foreign) / n:.2f}/5")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", required=True)
    ap.add_argument("--hops", type=int, nargs="*", default=[3, 4])
    ap.add_argument("--n", type=int, default=100)
    a = ap.parse_args()
    pairs = load_raw(a.raw, set(a.hops))
    targets = pick(pairs, a.n)
    print(f"{len(targets)} questions, one query per hop (perfect worker)\n")
    run(targets, None, "own 20")
    run(targets, targets, f"pool of {len(targets)} questions")
    run(targets, pairs, f"pool of {len(pairs)} questions")


if __name__ == "__main__":
    main()
