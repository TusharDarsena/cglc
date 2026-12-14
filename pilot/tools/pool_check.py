"""Does pooling paragraphs from many questions make the question's own search harder?

For each question we search with its raw text (same BM25 as the worker, PoolSearch) and ask: are ALL its gold
paragraphs in the top 5?  First against its own 20 paragraphs, then against a pool made of the paragraphs of N
questions (same paragraph text seen twice is kept once).  Gold is read for scoring only (diagnosis tool).

Run from pilot:  py tools/pool_check.py [--n 20] [--also-pool 100]
"""
import argparse
import sys
from collections import defaultdict
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import musique as mq  # noqa: E402
from search import PoolSearch  # noqa: E402
from task import Paragraph  # noqa: E402

K = 5


def pick(pairs, n):
    """n questions, spread evenly over 2/3/4 hops, first ones of each in file order."""
    by = defaultdict(list)
    for p in pairs:
        by[p[1].hops].append(p)
    hops = sorted(by)
    out = []
    for i, h in enumerate(hops):
        take = n // len(hops) + (1 if i < n % len(hops) else 0)
        out += by[h][:take]
    return out


def build_pool(pairs):
    """one Task holding every distinct paragraph of these questions; key -> new idx"""
    key_to_idx, paras = {}, []
    for t, _ in pairs:
        for p in t.paragraphs:
            k = (p.title, p.text)
            if k not in key_to_idx:
                key_to_idx[k] = len(paras)
                paras.append(Paragraph(len(paras), p.title, p.text))
    return replace(pairs[0][0], id="pool", paragraphs=tuple(paras)), key_to_idx


def evaluate(targets, pool_pairs):
    pool_task, key_to_idx = build_pool(pool_pairs)
    s = PoolSearch(pool_task)
    res = defaultdict(lambda: [0, 0])   # hops -> [all gold in top5, n]
    for t, g in targets:
        gold_keys = {key_to_idx[(p.title, p.text)] for p in t.paragraphs if p.idx in g.supporting_idx}
        top = {h.idx for h in s.search(t.question, K)}
        res[g.hops][1] += 1
        res[g.hops][0] += gold_keys <= top
    return len(pool_task.paragraphs), res


def own20(targets):
    res = defaultdict(lambda: [0, 0])
    for t, g in targets:
        s = PoolSearch(t)
        top = {h.idx for h in s.search(t.question, K)}
        res[g.hops][1] += 1
        res[g.hops][0] += set(g.supporting_idx) <= top
    return res


def show(label, size, res):
    tot = sum(v[0] for v in res.values())
    n = sum(v[1] for v in res.values())
    per = "  ".join(f"{h}-hop {res[h][0]}/{res[h][1]}" for h in sorted(res))
    print(f"{label:<28} paras={size:<5} all gold in top {K}: {tot}/{n}   ({per})")


def load_raw(path, hops):
    """answerable rows of the full dev file with the wanted hop counts (id says the hop count)"""
    import json
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            row = json.loads(line)
            if row["answerable"] is True and mq.hops_of(row["id"]) in hops:
                out.append(mq.split_row(row))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/musique_dev_100.jsonl")
    ap.add_argument("--raw", help="full dev jsonl; use instead of --data")
    ap.add_argument("--hops", type=int, nargs="*", default=[2, 3, 4])
    ap.add_argument("--n", type=int, default=20, help="questions searched, and pooled")
    ap.add_argument("--also-pool", type=int, default=100, help="second, bigger pool (0 = skip, -1 = every row loaded)")
    a = ap.parse_args()
    if a.raw:
        pairs = load_raw(a.raw, set(a.hops))
    else:
        pairs = [p for p in mq.load_jsonl(Path(a.data)) if p[1].hops in a.hops]
    targets = pick(pairs, a.n)
    print(f"{len(pairs)} questions of hops {a.hops} loaded; searching {len(targets)}\n")
    show("own 20 paragraphs", 20, own20(targets))
    size, res = evaluate(targets, targets)
    show(f"pool of {len(targets)} questions", size, res)
    if a.also_pool != 0:
        big = pairs if a.also_pool < 0 else pairs[:a.also_pool]
        if len(big) > len(targets):
            size, res = evaluate(targets, big)
            show(f"pool of {len(big)} questions", size, res)


if __name__ == "__main__":
    main()
