"""Step 1: pull a stratified sample out of the remote file into a small local JSONL.

Default: 100 dev questions, 34 two-hop / 33 three-hop / 33 four-hop.

"""
import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import musique as mq  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--path", nargs="+", default=None,
                    help="override the parquet path(s); default is resolved from the HF datasets-server")
    ap.add_argument("--split", choices=["dev", "test"], default="dev")
    ap.add_argument("--per-hop", nargs=3, type=int, default=[34, 33, 33], metavar=("H2", "H3", "H4"))
    ap.add_argument("--seed", default="cglc-pilot-v1")
    ap.add_argument("--out", default=None)
    ap.add_argument("--final", action="store_true", help="required to touch the test split")
    a = ap.parse_args()

    if a.split == "test" and not a.final:
        sys.exit("Refusing: the test split is frozen. Pass --final only for the final study run.")

    per_hop = dict(zip((2, 3, 4), a.per_hop))
    out = Path(a.out or f"data/musique_{a.split}_{sum(per_hop.values())}.jsonl")
    out.parent.mkdir(parents=True, exist_ok=True)

    paths = a.path or mq.resolve_paths()
    print("source files:", *paths, sep="\n  ")
    con = mq.connect()
    all_ids = mq.fetch_ids(con, paths)
    if len(set(all_ids)) != len(all_ids):
        sys.exit("duplicate ids in the source file; the split would be ambiguous")
    split_sizes = Counter(mq.split_of(q) for q in all_ids)
    print(f"source rows: {len(all_ids)}  dev: {split_sizes['dev']}  test: {split_sizes['test']}")

    ids = mq.pick_ids(all_ids, a.split, per_hop, a.seed)
    pairs = [mq.split_row(r) for r in mq.fetch_rows(con, paths, ids)]
    pairs.sort(key=lambda p: ids.index(p[0].id))  # keep the deterministic order

    mq.save_jsonl(out, pairs)
    meta = {
        "created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": paths, "split": a.split, "per_hop": per_hop, "seed": a.seed,
        "dev_percent": mq.DEV_PERCENT, "n": len(pairs), "duckdb": mq.duckdb.__version__,
        "hops_actual": dict(Counter(g.hops for _, g in pairs)),
    }
    out.with_suffix(".meta.json").write_text(json.dumps(meta, indent=2))
    print(f"wrote {out} ({out.stat().st_size/1e6:.2f} MB), n={len(pairs)}, hops={meta['hops_actual']}")


if __name__ == "__main__":
    main()
