"""MuSiQue access for the CGLC pilot.

Why this file looks the way it does:

* Remote, not downloaded. DuckDB reads the file over hf:// and we pull only the
  rows we ask for. Locally we keep a few hundred rows, not the dataset.
* Split and stratum are computed here with md5 of the question id, NOT with
  DuckDB's hash(). The dev/test split is a project invariant; a library upgrade
  must not be able to move a question from dev to test.
* The worker/controller see `Task`. Scoring sees `Gold`. They are different types
  on purpose: `is_supporting` and the sub-questions live only in `Gold`, so
  leaking them to the worker needs an explicit, visible line of code.
* Every shape assumption is checked and raises with the offending id. The 2Wiki
  loader in the notes died deep inside the code on a wrong guess about column
  shape; here a wrong guess dies at the boundary with a readable message.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, asdict
from pathlib import Path

import duckdb
import requests

# Mirrors the "musique" entry in registry.py (repo / config / split).
REPO, CONFIG, SPLIT = "dgslibisey/MuSiQue", "default", "validation"

# Columns recorded as VERIFIED in DATASET_SEARCH_NOTES.md section 3.1.
COLUMNS = ("id", "paragraphs", "question", "question_decomposition",
           "answer", "answer_aliases", "answerable")

DEV_PERCENT = 30  # ids with md5 bucket < 30 are dev, the rest are the frozen test set


# ----------------------------------------------------------------- types
@dataclass(frozen=True)
class Paragraph:
    idx: int          # per-question 0-19, NOT a global id; key on (task id, idx)
    title: str
    text: str


@dataclass(frozen=True)
class Task:
    """Everything the worker (and the controller) may see."""
    id: str
    question: str
    paragraphs: tuple[Paragraph, ...]


@dataclass(frozen=True)
class Gold:
    """Scoring only. Never pass this to the worker or the controller."""
    id: str
    hops: int
    answer: str
    aliases: tuple[str, ...]
    supporting_idx: tuple[int, ...]
    sub_questions: tuple[dict, ...]


# ----------------------------------------------------- split and sampling
def _bucket(qid: str) -> int:
    return int(hashlib.md5(qid.encode()).hexdigest(), 16) % 100


def split_of(qid: str) -> str:
    return "dev" if _bucket(qid) < DEV_PERCENT else "test"


def hops_of(qid: str) -> int:
    # Notes: shapes by id prefix are 2hop, 3hop1, 3hop2, 4hop1, 4hop2, 4hop3.
    m = re.match(r"^(\d)hop", qid)
    if not m:
        raise ValueError(f"id does not start with '<n>hop': {qid!r}")
    return int(m.group(1))


def pick_ids(ids: list[str], split: str, per_hop: dict[int, int], seed: str) -> list[str]:
    """Stratified, reproducible. Ordering inside a stratum is by md5(seed:id), so a
    bigger sample with the same seed contains the smaller one: the 100-question
    pilot stays inside a later 300-question run and no result gets orphaned."""
    pools: dict[int, list[str]] = {h: [] for h in per_hop}
    for q in ids:
        h = hops_of(q)
        if h in pools and split_of(q) == split:
            pools[h].append(q)
    chosen: list[str] = []
    for h, n in per_hop.items():
        pool = sorted(pools[h], key=lambda q: hashlib.md5(f"{seed}:{q}".encode()).hexdigest())
        if len(pool) < n:
            raise ValueError(f"{split} split has {len(pool)} {h}-hop questions, asked for {n}")
        chosen += pool[:n]
    return chosen


# --------------------------------------------------------- remote access
# Same mechanism as check_all.py: ask the HF datasets-server which parquet files
# exist and build hf://...@~parquet/ paths from its answer, instead of guessing
# file names. check_all.py ran this against MuSiQue and read all 2,417 rows.
_MARKER = "refs%2Fconvert%2Fparquet/"


def _paths_from_listing(listing: dict, repo: str, config: str, split: str) -> list[str]:
    paths = [f"hf://datasets/{repo}@~parquet/{f['url'].split(_MARKER)[1]}"
             for f in listing["parquet_files"] if f["config"] == config and f["split"] == split]
    if not paths:
        seen = sorted({(f["config"], f["split"]) for f in listing["parquet_files"]})
        raise RuntimeError(f"no parquet for config={config} split={split}. Available: {seen}")
    return sorted(paths)


def resolve_paths(repo: str = REPO, config: str = CONFIG, split: str = SPLIT) -> list[str]:
    r = requests.get("https://datasets-server.huggingface.co/parquet",
                     params={"dataset": repo}, headers=_hf_headers(), timeout=60)
    r.raise_for_status()
    return _paths_from_listing(r.json(), repo, config, split)


def _hf_token() -> str | None:
    t = os.environ.get("HF_TOKEN")
    if t:
        return t
    try:  # optional: only if huggingface_hub happens to be installed and logged in
        from huggingface_hub import get_token
        return get_token()
    except Exception:
        return None


def _hf_headers() -> dict:
    t = _hf_token()
    return {"Authorization": f"Bearer {t}"} if t else {}


def connect() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute("INSTALL httpfs; LOAD httpfs;")  # needed for hf:// paths
    t = _hf_token()
    if t:  # public data works without it; a token only avoids anonymous rate limits
        con.execute(f"CREATE SECRET hf (TYPE HUGGINGFACE, TOKEN '{t}')")
    return con


def source_sql(paths: str | list[str]) -> str:
    """hf:// parquet path(s), or local parquet path(s), which the tests use."""
    paths = [paths] if isinstance(paths, str) else list(paths)
    if not paths or not all(p.endswith(".parquet") for p in paths):
        raise ValueError(f"expected parquet paths, got {paths}")
    return "read_parquet([" + ", ".join(f"'{p}'" for p in paths) + "])"


def _rows(con, sql: str, params: list | None = None) -> list[dict]:
    cur = con.execute(sql, params or [])
    names = [d[0] for d in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


def fetch_ids(con, path: str | list[str]) -> list[str]:
    # Only the id column is read, so this is cheap even for a remote file.
    return [r["id"] for r in _rows(con, f"SELECT id FROM {source_sql(path)}")]


def fetch_rows(con, path: str | list[str], ids: list[str]) -> list[dict]:
    marks = ",".join("?" * len(ids))
    cols = ", ".join(COLUMNS)
    rows = _rows(con, f"SELECT {cols} FROM {source_sql(path)} WHERE id IN ({marks})", ids)
    if len(rows) != len(ids):
        raise ValueError(f"asked for {len(ids)} ids, got {len(rows)} rows "
                         "(duplicate ids in the file, or ids missing)")
    return rows


# -------------------------------------------------- row -> Task + Gold
def split_row(row: dict) -> tuple[Task, Gold]:
    qid = row["id"]
    hops = hops_of(qid)
    if row["answerable"] is not True:
        raise ValueError(f"{qid}: answerable={row['answerable']!r}; the pilot uses answerable rows only")

    paras = row["paragraphs"]
    decomp = row["question_decomposition"]
    supporting = tuple(sorted(p["idx"] for p in paras if p["is_supporting"]))

    # Verified for all 2,417 dev rows in the notes. If this fires, we are reading
    # a different file or misreading a column; stop here, do not continue.
    if len(decomp) != hops or len(supporting) != hops:
        raise ValueError(f"{qid}: {hops} hops but {len(decomp)} sub-questions and "
                         f"{len(supporting)} gold paragraphs")
    if len({p["idx"] for p in paras}) != len(paras):
        raise ValueError(f"{qid}: paragraph idx values are not unique")

    task = Task(
        id=qid,
        question=row["question"],
        paragraphs=tuple(Paragraph(p["idx"], p["title"], p["paragraph_text"]) for p in paras),
    )
    gold = Gold(
        id=qid,
        hops=hops,
        answer=row["answer"],
        aliases=tuple(row["answer_aliases"] or ()),  # only ~28% of rows have any
        supporting_idx=supporting,
        sub_questions=tuple(dict(d) for d in decomp),
    )
    return task, gold


# ------------------------------------------------------------ local cache
def save_jsonl(path: Path, pairs: list[tuple[Task, Gold]]) -> None:
    with path.open("w", encoding="utf-8") as f:
        for t, g in pairs:
            f.write(json.dumps({"task": asdict(t), "gold": asdict(g)}, ensure_ascii=False) + "\n")


def load_jsonl(path: Path) -> list[tuple[Task, Gold]]:
    out = []
    with path.open(encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            t = d["task"]
            task = Task(t["id"], t["question"], tuple(Paragraph(**p) for p in t["paragraphs"]))
            g = d["gold"]
            gold = Gold(g["id"], g["hops"], g["answer"], tuple(g["aliases"]),
                        tuple(g["supporting_idx"]), tuple(g["sub_questions"]))
            out.append((task, gold))
    return out
