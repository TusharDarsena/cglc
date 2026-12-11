"""Step 2: does the search tool behave like the proxy already measured in the notes?

"""
import argparse
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import musique as mq  # noqa: E402
from search import PoolSearch  # noqa: E402

KS = (1, 3, 5)
# analyze.py output, full dev set (n = 1252 / 760 / 405): all gold found by ONE retrieval.
NOTES = {2: {1: 0.0, 3: 19.6, 5: 30.8}, 3: {1: 0.0, 3: 2.5, 5: 11.7}, 4: {1: 0.0, 3: 0.0, 5: 2.2}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/musique_dev_100.jsonl")
    a = ap.parse_args()
    pairs = mq.load_jsonl(Path(a.data))

    idx_ne_pos = sum([p.idx for p in t.paragraphs] != list(range(len(t.paragraphs))) for t, _ in pairs)
    print(f"tasks: {len(pairs)}   idx != list position in {idx_ne_pos} of them")

    found = defaultdict(lambda: {k: 0 for k in KS})
    count = defaultdict(int)
    short = 0  # searches that returned fewer than 5 hits (positive-score filter at work)
    for task, gold in pairs:
        s = PoolSearch(task)
        top = s.search(task.question, k=max(KS))
        assert top == s.search(task.question, k=max(KS)), f"non-deterministic search for {task.id}"
        short += len(top) < max(KS)
        count[gold.hops] += 1
        for k in KS:
            if set(gold.supporting_idx) <= {h.idx for h in top[:k]}:
                found[gold.hops][k] += 1

    print("\nALL gold paragraphs found by one retrieval (question as query), % of questions")
    print("hops    n |  top-1  top-3  top-5 |  notes top-1/3/5 (full dev)")
    for h in sorted(count):
        mine = "  ".join(f"{100 * found[h][k] / count[h]:5.1f}" for k in KS)
        ref = "/".join(f"{NOTES[h][k]:.1f}" for k in KS)
        print(f"{h:>4} {count[h]:>4} | {mine} |  {ref}")
    print(f"\nsearches returning fewer than 5 hits: {short} of {len(pairs)}")
    print("determinism check passed (every search repeated once, identical)")


if __name__ == "__main__":
    main()
