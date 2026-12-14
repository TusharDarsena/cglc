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

import duckdb
import requests

import values

from task import Gold, Paragraph, Task, load_jsonl, save_jsonl  # noqa: F401  (re-exported)

# Mirrors the "musique" entry in registry.py (repo / config / split).
REPO, CONFIG, SPLIT = "dgslibisey/MuSiQue", "default", "validation"

# Columns recorded as VERIFIED in DATASET_SEARCH_NOTES.md section 3.1.
COLUMNS = ("id", "paragraphs", "question", "question_decomposition",
           "answer", "answer_aliases", "answerable")

DEV_PERCENT = 30  # ids with md5 bucket < 30 are dev, the rest are the frozen test set


# The types (Paragraph, Task, Gold) and the local cache (save_jsonl, load_jsonl) live in task.py, shared with
# every other dataset; they are re-exported here so `musique.Task` and `mq.load_jsonl` keep working.


# ----------------------------------------------------- split and sampling
def _bucket(qid: str) -> int:
    return int(hashlib.md5(qid.encode()).hexdigest(), 16) % 100


def split_of(qid: str) -> str:
    """From the shared MuSiQue id, so both twins of a MuSiQue-Full pair always land in the same split."""
    return "dev" if _bucket(base_id(qid)) < DEV_PERCENT else "test"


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


# ------------------------------------------- contract wording (MuSiQue-Full plan, sections 6.1 and 6.3)
# A fixed table, not a model: a rewrite can add no knowledge. The table is data/musique_relations.json; a relation
# that is not in it raises, so a new relation is never rewritten silently.
RELATIONS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "musique_relations.json")
_relations: dict | None = None


def relations() -> dict:
    global _relations
    if _relations is None:
        with open(RELATIONS_FILE, encoding="utf-8") as f:
            _relations = json.load(f)
    return _relations


def split_triple(text: str) -> tuple[str, str] | None:
    """('X', 'relation') for a sub-question written as 'X >> relation', else None."""
    if ">>" not in text:
        return None
    subject, relation = text.split(">>", 1)
    return subject.strip(), relation.strip()


def rewrite_item(text: str) -> str:
    """'X >> relation' -> the table's question for it, X kept exactly as written ('#k' stays '#k').
    A natural-language sub-question is returned unchanged, typos included."""
    triple = split_triple(text)
    if triple is None:
        return text
    subject, relation = triple
    table = relations()
    if relation in table["special"]:
        return table["special"][relation].format(X=subject)
    if relation in table["person"]:
        return f"Who is the {relation} of {subject}?"
    if relation in table["default"]:
        return f"What is the {relation} of {subject}?"
    raise ValueError(f"relation {relation!r} is not in {RELATIONS_FILE}")


def answer_form(last_item: str) -> str:
    """The contract's answer form, from the wording of the LAST sub-question only (never from the gold answer).
    A triple: by its relation. A question: by its earliest question word. Anything else: the generic form."""
    from contract import ANSWER_SCHEMA      # local import: contract imports llm, which musique does not need
    table = relations()
    triple = split_triple(last_item)
    if triple is not None:
        relation = triple[1]
        rewrite_item(last_item)                         # raises on an unknown relation
        if relation in table["person"] or table["special"].get(relation, "").startswith("Who "):
            return table["forms"]["person"]
        for form, rels in table["relation_forms"].items():
            if relation in rels:
                return table["forms"][form]
        return ANSWER_SCHEMA
    low = last_item.lower()
    found = [(m.start(), -len(cue), form) for cue, form in table["question_cues"]
             for m in [re.search(rf"\b{re.escape(cue)}\b", low)] if m]
    return table["forms"][min(found)[2]] if found else ANSWER_SCHEMA


# -------------------------------------------------- row -> Task + Gold
FULL_TAG, TWIN_TAG, OUTSIDE_TAG = "musique-full", "unanswerable", "outside_facts"   # Gold.tags of the MuSiQue-Full suite
ANSWER_WORDS_TAG = "answer_words"   # an item uses a word of a gold answer that the question does not
FLAG_TAGS = (OUTSIDE_TAG, ANSWER_WORDS_TAG)   # a flagged pair runs apart (decision 2026-12-14: about half the flags are real)
TWIN_SUFFIX = "~u"          # the unanswerable twin's task id is "<id>~u"; the worker and the judge never see an id


def base_id(task_id: str) -> str:
    return task_id.removesuffix(TWIN_SUFFIX)


def split_row(row: dict, *, twins: bool = False) -> tuple[Task, Gold]:
    """An answerable row, checked strictly: one gold paragraph per hop. With twins=True an unanswerable row
    (MuSiQue-Full) is accepted too: its missing hops have paragraph_support_idx None and no gold paragraph, every
    other hop has exactly one; its id gets TWIN_SUFFIX and its Gold the TWIN_TAG."""
    qid = row["id"]
    hops = hops_of(qid)
    answerable = row["answerable"] is True
    if not answerable and not (twins and row["answerable"] is False):
        raise ValueError(f"{qid}: answerable={row['answerable']!r}; the pilot uses answerable rows only")

    paras = row["paragraphs"]
    decomp = row["question_decomposition"]
    supporting = tuple(sorted(p["idx"] for p in paras if p["is_supporting"]))
    present = sorted(d["paragraph_support_idx"] for d in decomp if d["paragraph_support_idx"] is not None)

    # Verified for all 2,417 dev rows in the notes. If this fires, we are reading
    # a different file or misreading a column; stop here, do not continue.
    if len(decomp) != hops or len(supporting) != (hops if answerable else len(present)):
        raise ValueError(f"{qid}: {hops} hops but {len(decomp)} sub-questions and "
                         f"{len(supporting)} gold paragraphs")
    if not answerable and (len(present) == hops or tuple(present) != supporting):
        raise ValueError(f"{qid}: an unanswerable row must miss a hop, and its other hops must point at its gold paragraphs")
    if len({p["idx"] for p in paras}) != len(paras):
        raise ValueError(f"{qid}: paragraph idx values are not unique")

    task = Task(
        id=qid if answerable else qid + TWIN_SUFFIX,
        question=row["question"],
        paragraphs=tuple(Paragraph(p["idx"], p["title"], p["paragraph_text"]) for p in paras),
    )
    gold = Gold(
        id=task.id,
        hops=hops,
        answer=row["answer"],
        aliases=tuple(row["answer_aliases"] or ()),  # only ~28% of rows have any
        supporting_idx=supporting,
        sub_questions=tuple(dict(d) for d in decomp),
        tags=() if answerable else (TWIN_TAG,),
    )
    return task, gold


# -------------------------------------------------- MuSiQue-Full: the twin suite
# Plan: musique-full-contracts.md, section 7. Gold is read here ONLY to build a fixed collection before any run, the
# same for every arm. The worker and the controller get Task (question + paragraphs); Gold stays for scoring.
NEAR_MISSES_PER_HOP = 5
MAX_POOL = 40               # policy.Config.max_packet_paragraphs: the judge must be able to see a whole pool
AUDIT_TOP = 10              # a twin is dropped if a missing hop's answer is in the top 10 of its gold-filled query
LAST_DROPPED = ("shares border with",)      # many right answers, gold names one


def load_raw(path) -> list[dict]:
    """The rows of a local MuSiQue jsonl file (musique_full_v1.0_dev.jsonl), as they are."""
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def shape_of(qid: str) -> str:
    """'3hop1', '4hop2', ...: the id's prefix."""
    return base_id(qid).split("__")[0]


def hop_query(decomp: list[dict], i: int) -> str:
    """Hop i's sub-question with '>>' removed and each '#k' replaced by hop k's gold answer (tools/pool_steps.py)."""
    return re.sub(r"#(\d+)", lambda m: decomp[int(m.group(1)) - 1]["answer"], decomp[i]["question"]).replace(">>", " ")


def _states(answers: list[str], text: str) -> bool:
    """The text contains one of the answers: as a whole-word run, or (a number) in any writing ('4', 'four')."""
    from contract import contains_seq, toks
    hay = toks(text)
    return any(contains_seq(toks(a), hay) or values.in_text(a, text) for a in answers if toks(a))


def _key(p: dict) -> tuple[str, str]:
    return p["title"], p["paragraph_text"]


def answer_words(question: str, texts: list[str], answers: list[str]) -> list[str]:
    """Words of any gold answer (every hop's, the final one and its aliases) that an item uses and the question does
    not (stopwords dropped, search tokenizer v1). contract.check_no_answers catches only a WHOLE answer string; this
    catches part of one ("League" from "Major League Baseball"). Hidden entities that are no answer ("Cleveland" for
    the answer "Indians") are left to contract.outside_facts."""
    from search import tokenize
    known = set(tokenize(question))
    words = {w for a in answers for w in tokenize(a)} - known
    return sorted({w for t in texts for w in tokenize(re.sub(r"#\d+", " ", t))} & words)


def suite_contract(goal: str, texts: list[str]):
    """The suite's benchmark contract (plan section 6): the question word for word, one item per sub-question with
    triples rewritten by data/musique_relations.json, the answer form from the last item, no duties, no blockers."""
    from contract import from_texts
    return from_texts(goal, [rewrite_item(t) for t in texts], source="benchmark", answer_schema=answer_form(texts[-1]))


def contract_answers(task: Task, gold: Gold) -> list[str]:
    """The answer strings a contract item must not contain: final answer, aliases and every hop's answer, except one
    the question already states (the worker sees the question anyway; 03_smoke_test.benchmark_contracts)."""
    from contract import contains_seq, toks
    in_question = toks(task.question)
    return [a for a in (gold.answer, *gold.aliases, *(d["answer"] for d in gold.sub_questions))
            if not contains_seq(toks(a), in_question)]


def build_full(rows: list[dict], seed: str = "mf-v1") -> tuple[list[tuple[Task, Gold]], dict]:
    """Every 3-4 hop pair of the file as two Task/Gold rows (answerable first, then its twin), and the audit counts.

    Per pair: the own 20 paragraphs of each twin, plus near-misses: for each hop, the best NEAR_MISSES_PER_HOP
    paragraphs of the whole file by BM25 (tokenizer v1, the worker's) for the hop's gold-filled query that are not gold
    in this row, not gold in any row for the same single-hop question, and do not contain ANY gold answer of this row
    (every hop's, the final one and its aliases). The twin gets the same near-misses minus every paragraph that is
    gold for a missing hop in any row. Paragraph ids are renumbered by a seeded hash so a position says nothing."""
    from contract import check_no_answers, known_words, outside_facts
    from search import Corpus, PoolSearch
    from task import Hit

    pairs: dict[str, dict[bool, dict]] = {}
    for r in rows:
        pairs.setdefault(r["id"], {})[r["answerable"] is True] = r
    keys = sorted({_key(p) for r in rows for p in r["paragraphs"]})
    gold_of: dict[str, set] = {}             # single-hop id -> paragraphs that are its gold in some row
    for r in rows:
        by_idx = {p["idx"]: _key(p) for p in r["paragraphs"]}
        for d in r["question_decomposition"]:
            if d["paragraph_support_idx"] is not None:
                gold_of.setdefault(d["id"], set()).add(by_idx[d["paragraph_support_idx"]])
    corpus = Corpus([Hit(i, t, x, 0.0) for i, (t, x) in enumerate(keys)], tokenizer="v1", name="musique-full")

    out, audit = [], {"seed": seed, "rows": len(rows), "distinct_paragraphs": len(keys), "pairs": len(pairs),
                      "dropped": {}, "kept": 0, "shapes": {}, "pool_sizes": {}, "near_misses_per_pair": {},
                      "twin_near_misses_removed": 0, "outside_facts_pairs": 0, "gold_top5_own20": [0, 0],
                      "gold_top5_pool": [0, 0], "twin_missing_hops": {}, "dropped_ids": {}}

    def drop(why: str, detail: str = "") -> None:
        audit["dropped"][why] = audit["dropped"].get(why, 0) + 1
        audit["dropped_ids"].setdefault(why, []).append(f"{qid} {detail}".strip())
    for qid in sorted(pairs):
        if hops_of(qid) < 3:
            continue
        if set(pairs[qid]) != {True, False}:
            raise ValueError(f"{qid}: expected one answerable row and one unanswerable twin")
        ans_row, twin_row = pairs[qid][True], pairs[qid][False]
        decomp = ans_row["question_decomposition"]
        texts = [d["question"] for d in decomp]
        if (twin_row["question"] != ans_row["question"] or [d["question"] for d in twin_row["question_decomposition"]] != texts
                or twin_row["answer"] != ans_row["answer"]):
            raise ValueError(f"{qid}: the twins differ in question, sub-questions or answer")
        last = split_triple(texts[-1])
        if last and last[1] in LAST_DROPPED:
            drop(f"last item '{last[1]}'")
            continue
        (task_a, gold_a), (task_u, gold_u) = split_row(ans_row), split_row(twin_row, twins=True)

        # the contract: the same for both twins, and it must hold no answer
        contract = suite_contract(task_a.question, texts)
        if bad := check_no_answers(contract, contract_answers(task_a, gold_a)):
            raise ValueError(f"{qid}: contract items {bad} contain an answer string")
        answers = [gold_a.answer, *gold_a.aliases, *(d["answer"] for d in decomp)]
        flags = (((OUTSIDE_TAG,) if any(outside_facts(t, known_words(task_a.question)) for t in texts) else ())
                 + ((ANSWER_WORDS_TAG,) if answer_words(task_a.question, texts, answers) else ()))
        own_a = {_key(p) for p in ans_row["paragraphs"]}
        near: list[tuple[str, str]] = []
        for i, d in enumerate(decomp):
            taken = 0
            for h in corpus.search(hop_query(decomp, i), 400):
                k = (h.title, h.text)
                if k in own_a or k in near or k in gold_of.get(d["id"], ()) or _states(answers, f"{h.title} {h.text}"):
                    continue
                near.append(k)
                taken += 1
                if taken == NEAR_MISSES_PER_HOP:
                    break
        missing = [d for d in twin_row["question_decomposition"] if d["paragraph_support_idx"] is None]
        banned = set().union(*(gold_of.get(d["id"], set()) for d in missing))
        near_u = [k for k in near if k not in banned]
        audit["twin_near_misses_removed"] += len(near) - len(near_u)

        built = []
        for row, task, gold, extra in ((ans_row, task_a, gold_a, near), (twin_row, task_u, gold_u, near_u)):
            own = [_key(p) for p in row["paragraphs"]]
            pool = own + [k for k in extra if k not in set(own)]
            if len(pool) > MAX_POOL:
                raise ValueError(f"{task.id}: pool of {len(pool)} paragraphs is over {MAX_POOL}")
            order = sorted(pool, key=lambda k: hashlib.md5(f"{seed}:{qid}:{k[0]}\x1f{k[1]}".encode()).hexdigest())
            new = {k: i for i, k in enumerate(order)}
            old = {p["idx"]: new[_key(p)] for p in row["paragraphs"]}
            subs = tuple({**d, "paragraph_support_idx": None if d["paragraph_support_idx"] is None
                          else old[d["paragraph_support_idx"]]} for d in row["question_decomposition"])
            task = Task(task.id, task.question, tuple(Paragraph(new[k], k[0], k[1]) for k in order))
            gold = Gold(gold.id, gold.hops, gold.answer, gold.aliases, tuple(sorted(old[i] for i in gold.supporting_idx)),
                        subs, (FULL_TAG, *gold.tags, *flags))
            built.append((task, gold, len(own)))

        # audit: on the twin, no missing hop may be findable with a perfect query
        (task_a, gold_a, _), (task_u, gold_u, _) = built
        search_u = PoolSearch(task_u)
        leak = []
        for i, d in enumerate(gold_u.sub_questions):
            if d["paragraph_support_idx"] is None:
                said = [d["answer"]] + ([gold_u.answer, *gold_u.aliases] if i == len(decomp) - 1 else [])
                leak += [f"o{i + 1}={d['answer']!r} in [{h.idx}] {h.title!r}"
                         for h in search_u.search(hop_query(decomp, i), AUDIT_TOP) if _states(said, f"{h.title} {h.text}")]
        if leak:
            drop("twin: a missing hop's answer is in the top 10 of its gold-filled query", "; ".join(leak[:2]))
            continue

        # how much harder finding became: perfect hop queries, gold in the top 5, own 20 against the built pool
        own_search, pool_search = PoolSearch(split_row(ans_row)[0]), PoolSearch(task_a)
        for i, d in enumerate(decomp):
            q = hop_query(decomp, i)
            audit["gold_top5_own20"][0] += d["paragraph_support_idx"] in [h.idx for h in own_search.search(q, 5)]
            audit["gold_top5_pool"][0] += gold_a.sub_questions[i]["paragraph_support_idx"] in [h.idx for h in pool_search.search(q, 5)]
            audit["gold_top5_own20"][1] += 1
            audit["gold_top5_pool"][1] += 1
        for task, gold, n_own in built:
            out.append((task, gold))
            audit["pool_sizes"][len(task.paragraphs)] = audit["pool_sizes"].get(len(task.paragraphs), 0) + 1
        audit["near_misses_per_pair"][len(near)] = audit["near_misses_per_pair"].get(len(near), 0) + 1
        n_missing = sum(d["paragraph_support_idx"] is None for d in gold_u.sub_questions)
        audit["twin_missing_hops"][n_missing] = audit["twin_missing_hops"].get(n_missing, 0) + 1
        audit["shapes"][shape_of(qid)] = audit["shapes"].get(shape_of(qid), 0) + 1
        audit["outside_facts_pairs"] += OUTSIDE_TAG in flags
        audit["answer_words_pairs"] = audit.get("answer_words_pairs", 0) + (ANSWER_WORDS_TAG in flags)
        audit["flagged_pairs"] = audit.get("flagged_pairs", 0) + bool(flags)
        audit["kept"] += 1
    return out, audit


def flagged(gold: Gold) -> bool:
    return any(t in gold.tags for t in FLAG_TAGS)


def pick_pairs(pairs: list[tuple[Task, Gold]], split: str, n: int, seed: str) -> list[tuple[Task, Gold]]:
    """n pairs (2n rows) of one split, stratified by shape in proportion to the split, each shape in md5(seed:id)
    order, so a bigger sample with the same seed contains the smaller one (as pick_ids)."""
    ids = sorted({base_id(t.id) for t, _ in pairs if split_of(t.id) == split})
    by_shape: dict[str, list[str]] = {}
    for q in ids:
        by_shape.setdefault(shape_of(q), []).append(q)
    n = min(n, len(ids))
    share = {s: n * len(v) / len(ids) for s, v in by_shape.items()}
    take = {s: int(x) for s, x in share.items()}
    for s in sorted(share, key=lambda s: (take[s] - share[s], s))[:n - sum(take.values())]:   # largest remainder
        take[s] += 1
    chosen = {q for s, v in by_shape.items()
              for q in sorted(v, key=lambda q: hashlib.md5(f"{seed}:{q}".encode()).hexdigest())[:take[s]]}
    return [(t, g) for t, g in pairs if base_id(t.id) in chosen]
