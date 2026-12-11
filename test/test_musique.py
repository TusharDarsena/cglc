"""Tests run against a synthetic file that mimics the VERIFIED MuSiQue schema.
They check our logic. They cannot tell us whether the real remote file has this
shape; that is what scripts/00_inspect_remote.py is for."""
import sys
from pathlib import Path

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import musique as mq  # noqa: E402


def fake_row(qid, hops, n_para=20, answerable=True):
    paras = [{"idx": i, "title": f"T{i}", "paragraph_text": f"text {i}", "is_supporting": i < hops}
             for i in range(n_para)]
    decomp = [{"id": i, "question": f"sub {i}", "answer": f"a{i}", "paragraph_support_idx": i}
              for i in range(hops)]
    return {"id": qid, "paragraphs": paras, "question": f"q {qid}",
            "question_decomposition": decomp, "answer": "ans",
            "answer_aliases": ["alias"] if hops == 3 else None, "answerable": answerable}


@pytest.fixture
def parquet(tmp_path):
    rows = []
    for h, shape in ((2, "2hop"), (3, "3hop1"), (4, "4hop2")):
        for i in range(120):
            rows.append(fake_row(f"{shape}__{i}_{i+7}", h))
    con = duckdb.connect()
    con.execute("CREATE TABLE t (id VARCHAR, paragraphs STRUCT(idx BIGINT, title VARCHAR, "
                "paragraph_text VARCHAR, is_supporting BOOLEAN)[], question VARCHAR, "
                "question_decomposition STRUCT(id BIGINT, question VARCHAR, answer VARCHAR, "
                "paragraph_support_idx BIGINT)[], answer VARCHAR, answer_aliases VARCHAR[], "
                "answerable BOOLEAN)")
    for r in rows:
        con.execute("INSERT INTO t VALUES (?,?,?,?,?,?,?)", [r[c] for c in mq.COLUMNS])
    p = tmp_path / "val.parquet"
    con.execute(f"COPY t TO '{p}' (FORMAT parquet)")
    return str(p)


def test_split_is_stable_and_roughly_30_percent():
    ids = [f"2hop__{i}" for i in range(5000)]
    assert [mq.split_of(q) for q in ids] == [mq.split_of(q) for q in ids]
    frac = sum(mq.split_of(q) == "dev" for q in ids) / len(ids)
    assert 0.27 < frac < 0.33
    # Pinned values: if these fail, the dev/test split moved. Never let that happen quietly.
    assert [mq._bucket(q) for q in ("2hop__0", "3hop1__1", "4hop2__2")] == [84, 18, 59]
    assert [mq.split_of(q) for q in ("2hop__0", "3hop1__1", "4hop2__2")] == ["test", "dev", "test"]


def test_hops_of():
    assert [mq.hops_of(x) for x in ("2hop__1", "3hop1__1", "4hop3__9")] == [2, 3, 4]
    with pytest.raises(ValueError):
        mq.hops_of("weird__1")


def test_pick_ids_stratified_reproducible_and_nested(parquet):
    con = duckdb.connect()  # local file, so no httpfs needed
    ids = mq.fetch_ids(con, parquet)
    small = mq.pick_ids(ids, "dev", {2: 5, 3: 5, 4: 5}, "s")
    big = mq.pick_ids(ids, "dev", {2: 10, 3: 10, 4: 10}, "s")
    assert small == mq.pick_ids(ids, "dev", {2: 5, 3: 5, 4: 5}, "s")
    assert all(mq.split_of(q) == "dev" for q in small)
    for h in (2, 3, 4):
        assert [q for q in small if mq.hops_of(q) == h] == [q for q in big if mq.hops_of(q) == h][:5]
    with pytest.raises(ValueError):
        mq.pick_ids(ids, "dev", {2: 10_000}, "s")


def test_fetch_and_split_row_end_to_end(parquet, tmp_path):
    con = duckdb.connect()
    ids = mq.pick_ids(mq.fetch_ids(con, parquet), "dev", {2: 3, 3: 3, 4: 3}, "s")
    pairs = [mq.split_row(r) for r in mq.fetch_rows(con, parquet, ids)]
    assert len(pairs) == 9
    task, gold = pairs[0]
    assert len(task.paragraphs) == 20 and len(gold.supporting_idx) == gold.hops
    # the worker-visible type must not carry gold
    assert not hasattr(task.paragraphs[0], "is_supporting")
    assert not hasattr(task, "answer") and not hasattr(task, "sub_questions")
    out = tmp_path / "s.jsonl"
    mq.save_jsonl(out, pairs)
    assert mq.load_jsonl(out) == pairs


def test_shape_violations_raise_with_the_id():
    bad = fake_row("3hop1__1_2", 3)
    bad["question_decomposition"] = bad["question_decomposition"][:2]
    with pytest.raises(ValueError, match="3hop1__1_2"):
        mq.split_row(bad)
    with pytest.raises(ValueError, match="answerable"):
        mq.split_row(fake_row("2hop__1_2", 2, answerable=False))
    dup = fake_row("2hop__3_4", 2)
    dup["paragraphs"][1]["idx"] = 0
    with pytest.raises(ValueError, match="unique"):
        mq.split_row(dup)


def test_paths_from_listing_matches_check_all_behaviour():
    url = "https://huggingface.co/datasets/dgslibisey/MuSiQue/resolve/refs%2Fconvert%2Fparquet/default/validation/0000.parquet"
    listing = {"parquet_files": [
        {"config": "default", "split": "validation", "url": url},
        {"config": "default", "split": "train", "url": url.replace("validation", "train")},
    ]}
    assert mq._paths_from_listing(listing, mq.REPO, "default", "validation") == [
        "hf://datasets/dgslibisey/MuSiQue@~parquet/default/validation/0000.parquet"]
    with pytest.raises(RuntimeError, match="Available"):
        mq._paths_from_listing(listing, mq.REPO, "default", "test")


def test_source_sql_accepts_several_shards_and_rejects_other_types():
    assert mq.source_sql(["a.parquet", "b.parquet"]) == "read_parquet(['a.parquet', 'b.parquet'])"
    with pytest.raises(ValueError):
        mq.source_sql("data.jsonl")
