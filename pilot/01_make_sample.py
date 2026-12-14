"""Step 1: pull a stratified sample out of the remote file into a small local JSONL.

Default: 100 dev questions, 34 two-hop / 33 three-hop / 33 four-hop.

  --full PATH   the MuSiQue-Full twin suite from a local file (plan musique-full-contracts.md, section 7): 3-4 hop
                pairs, each as its answerable row and its unanswerable twin, with near-miss paragraphs added. --n is
                the number of PAIRS (default 100, so 200 rows). Also writes <out>.audit.json (what was kept, dropped
                and why) and <out>.outside_facts.jsonl (20 flagged rows to check by hand).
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
    ap.add_argument("--full", default=None, metavar="PATH", help="build the MuSiQue-Full suite from this local file")
    ap.add_argument("--n", type=int, default=100, help="--full only: number of pairs")
    a = ap.parse_args()

    if a.split == "test" and not a.final:
        sys.exit("Refusing: the test split is frozen. Pass --final only for the final study run.")
    if a.full:
        return make_full(a)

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


def make_full(a) -> None:
    seed = "mf-v1" if a.seed == "cglc-pilot-v1" else a.seed
    rows = mq.load_raw(a.full)
    pairs, audit = mq.build_full(rows, seed=seed)
    # Flagged pairs (an item names something the question hides, or uses part of a gold answer) run apart: the hand
    # check of 2026-12-14 found about half of the flags real, and a real one helps the benchmark-contract arm.
    clean = [(t, g) for t, g in pairs if not mq.flagged(g)]
    sample = mq.pick_pairs(clean, a.split, a.n, seed)
    out = Path(a.out or f"data/musique_full_{a.split}_{a.n}.jsonl")
    out.parent.mkdir(parents=True, exist_ok=True)
    mq.save_jsonl(out, sample)
    apart = [(t, g) for t, g in pairs if mq.flagged(g) and mq.split_of(t.id) == a.split]
    apart_out = out.with_name(f"musique_full_{a.split}_flagged.jsonl")
    mq.save_jsonl(apart_out, apart)

    in_split = sorted({mq.base_id(t.id) for t, _ in pairs if mq.split_of(t.id) == a.split})
    audit.update({"created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "source": a.full,
                  "split": a.split, "pairs_in_split": len(in_split), "sample_pairs": len(sample) // 2,
                  "sample_shapes": dict(Counter(mq.shape_of(t.id) for t, _ in sample if mq.TWIN_SUFFIX not in t.id)),
                  "clean_pairs_in_split": len({mq.base_id(t.id) for t, _ in clean if mq.split_of(t.id) == a.split}),
                  "flagged_pairs_in_split": len(apart) // 2, "flagged_file": str(apart_out)})
    out.with_suffix(".audit.json").write_text(json.dumps(audit, indent=2, default=str), encoding="utf-8")

    # 20 flagged pairs of this split, md5 order, for the hand check (plan section 12, decision 5)
    flagged = [(t, g) for t, g in pairs if mq.OUTSIDE_TAG in g.tags and mq.split_of(t.id) == a.split
               and mq.TWIN_SUFFIX not in t.id]
    flagged.sort(key=lambda p: mq.hashlib.md5(f"{seed}:{p[0].id}".encode()).hexdigest())
    from contract import known_words, outside_facts
    sheet = [{"id": t.id, "question": t.question,
              "items": [{"text": d["question"], "flagged": outside_facts(d["question"], known_words(t.question))}
                        for d in g.sub_questions],
              "real": None, "note": ""} for t, g in flagged[:20]]
    side = out.with_suffix(".outside_facts.jsonl")
    side.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in sheet), encoding="utf-8")
    print(f"pairs built {audit['kept']} of {audit['pairs']} ids (3-4 hop kept; dropped: {audit['dropped']})")
    print(f"{a.split} split: {len(in_split)} pairs; wrote {out} with {len(sample) // 2} pairs ({len(sample)} rows), "
          f"shapes {audit['sample_shapes']}")
    print(f"flagged pairs, run apart: {len(apart) // 2} in {apart_out}")
    print(f"audit: {out.with_suffix('.audit.json')}   hand-check sheet: {side} ({len(sheet)} rows)")


if __name__ == "__main__":
    main()
