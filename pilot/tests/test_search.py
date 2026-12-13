"""Search: MuSiQue retrieval is frozen (v1) and replays exactly; the corpus search is shared, scoped and reproducible."""
from pathlib import Path

import pytest

import search as S
from task import Hit, Paragraph, Task, load_jsonl
from tracelog import read_trace

PILOT = Path(__file__).resolve().parent.parent
DATA, RUNS = PILOT / "data" / "musique_dev_100.jsonl", PILOT / "runs"


@pytest.mark.skipif(not DATA.exists() or not list(RUNS.glob("*8_*.jsonl")), reason="pilot data or traces not present")
def test_every_recorded_musique_search_is_reproduced_exactly():
    tasks = {t.id: t for t, _ in load_jsonl(DATA)}
    n = bad = 0
    for path in sorted(RUNS.glob("*8_*.jsonl")):
        k = {}
        for e in read_trace(path):
            if e["kind"] == "run_start":
                k[e["task"]] = e.get("top_k") or 3
            elif e["kind"] == "search" and e["task"] in tasks:
                got = [h.idx for h in S.PoolSearch(tasks[e["task"]]).search(e["query"], k=k[e["task"]])]
                n += 1; bad += got != [h["idx"] for h in e["hits"]]
    assert n > 3000 and bad == 0, f"{bad} of {n} recorded searches changed"


def test_the_two_tokenizers():
    assert S.tokenize("Beyoncé Škoda 506,000") == ["beyonc", "koda", "506", "000"]            # v1, frozen
    assert S.tokenize_v2("Beyoncé Škoda 506,000") == ["beyonce", "skoda", "506000"]
    assert S.PoolSearch.version == "pool-bm25-v1"


def chunk(idx, doc, title, text):
    return Hit(idx, title, text, 0.0, doc)


CHUNKS = [
    chunk(0, 0, "Paris", "Paris is the capital and largest city of France."),
    chunk(1, 0, "Paris › History", "The city was founded in the third century BC by a Celtic people."),
    chunk(2, 1, "Lyon", "Lyon is a city in France on the Rhône river."),
    chunk(3, 2, "Beyoncé", "Beyoncé is an American singer and songwriter."),
    chunk(4, 3, "Texas", "Austin is the capital of Texas. The population was 506,000."),
]


def test_corpus_search_finds_ranks_and_reports_the_document():
    c = S.Corpus(CHUNKS, "v2")
    hits = c.search("capital of France", 3)
    assert hits[0].idx == 0 and hits[0].doc_id == 0 and hits[0].score > 0
    assert [h.idx for h in c.search("beyonce singer", 2)][0] == 3        # v2 folds the accent
    assert c.search("506000 population", 1)[0].idx == 4                  # a number matches however written there
    assert c.search("zzzz", 3) == []


def test_scope_and_exclude():
    c = S.Corpus(CHUNKS, "v2")
    assert {h.doc_id for h in c.search("city", 5, exclude=frozenset({0}))} <= {1, 2, 3}
    assert {h.doc_id for h in c.search("city", 5, scope=frozenset({1}))} == {1}
    s = c.searcher("task-1", exclude=frozenset({0}))
    assert "+hide1" in s.version and all(h.doc_id != 0 for h in s.search("capital", 5))


def test_ties_are_broken_the_same_way_every_time_and_differently_per_salt():
    same = [chunk(i, i, f"T{i}", "alpha beta gamma") for i in range(6)]
    c = S.Corpus(same, "v2")
    order = lambda salt: tuple(h.idx for h in c.search("alpha", 3, salt=salt))  # noqa: E731
    assert order("x") == order("x")
    assert len({order(str(k)) for k in range(8)}) > 1          # the salt (the task id) really does vary the tie-break


def test_the_version_changes_when_the_corpus_changes():
    a, b = S.Corpus(CHUNKS, "v2"), S.Corpus(CHUNKS[:-1], "v2")
    assert a.version != b.version and a.version == S.Corpus(CHUNKS, "v2").version


def test_chunk_ids_must_be_unique():
    with pytest.raises(ValueError):
        S.Corpus([chunk(0, 0, "a", "x"), chunk(0, 1, "b", "y")])


def test_a_pool_task_still_works():
    t = Task("q", "who", (Paragraph(0, "A", "alpha beta"), Paragraph(1, "B", "gamma delta")))
    assert [h.idx for h in S.PoolSearch(t).search("alpha", 3)] == [0]


def test_a_repeated_query_gets_new_chunks_and_a_new_query_is_answered_as_before():
    plain = S.Corpus(CHUNKS, "v2").searcher("t")
    fresh = S.FreshSearch(S.Corpus(CHUNKS, "v2").searcher("t"))
    assert fresh.version == plain.version + "+fresh0.5"
    first = [h.idx for h in fresh.search("city in France", 2)]
    assert first == [h.idx for h in plain.search("city in France", 2)]          # nothing earlier: unchanged
    again = [h.idx for h in fresh.search("France city", 2)]                     # same words: next chunks
    assert again and not set(again) & set(first)
    other = [h.idx for h in fresh.search("Texas population", 1)]                # different words: unchanged
    assert other == [h.idx for h in plain.search("Texas population", 1)]


def test_a_repeat_returns_fewer_only_when_the_corpus_has_no_more():
    fresh = S.FreshSearch(S.Corpus(CHUNKS, "v2").searcher("t"))
    fresh.search("capital", 5)
    assert fresh.search("capital", 5) == []
