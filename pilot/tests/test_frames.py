"""The FRAMES side: chunker, dev split, answer status, hiding documents, and (when the data is downloaded) the
real corpus."""
import json
from pathlib import Path

import pytest

import frames
from frames import CHUNK_MAX, CHUNK_TARGET, answer_status, chunk_article, pick_dev, stratum
from search import Corpus
from task import Gold, Hit, Task


def words(chunk: str) -> int:
    return len(chunk.split())


PROSE = " ".join(f"Sentence number {i} says something about the topic." for i in range(120))
ARTICLE = f"""Lead paragraph of the article.

## History

{PROSE}

### Early years

Short text.

## Records

| Year | Winner | Score |
| 1990 | Alice | 12 |
""" + "\n".join(f"| {1991 + i} | Person {i} | {i} |" for i in range(400)) + "\n\n## Legacy\n\nThe end.\n"


def test_chunks_carry_their_section_and_never_cross_a_heading():
    parts = chunk_article("Example", ARTICLE)
    sections = [s for s, _ in parts]
    assert sections[0] == "" and "History" in sections and "History › Early years" in sections
    assert "Legacy" in sections
    legacy = [c for s, c in parts if s == "Legacy"]
    assert legacy == ["The end."]                          # nothing before the heading leaked into it
    assert not any("## " in c or "Legacy" in c for s, c in parts if s != "Legacy")


def test_a_table_cut_across_chunks_repeats_its_header_row_in_every_piece():
    parts = [c for s, c in chunk_article("Example", ARTICLE) if s == "Records"]
    assert len(parts) > 2
    assert all(c.startswith("| Year | Winner | Score |") for c in parts)
    rows = [line for c in parts for line in c.split("\n") if line.startswith("| 19") or line.startswith("| 2")]
    assert sum(1 for r in rows if "Person" in r) == 400   # every data row survives exactly once
    assert sum(1 for r in rows if "Alice" in r) == 1


def test_long_prose_is_cut_at_sentences_into_chunks_near_the_target():
    parts = [c for s, c in chunk_article("Example", ARTICLE) if s == "History"]
    assert len(parts) > 1 and all(words(c) <= CHUNK_MAX for c in parts)
    assert all(c.rstrip().endswith(".") for c in parts)     # cut between sentences, not inside one
    assert max(words(c) for c in parts) <= CHUNK_TARGET + 40


def test_a_whole_table_written_on_one_line_is_cut_by_words():
    one_line = "| a | b | " + " ".join("cell" for _ in range(2000))
    parts = chunk_article("T", "## Table\n\n" + one_line)
    assert len(parts) >= 7 and all(words(c) <= CHUNK_MAX for _, c in parts)
    assert sum(words(c) for _, c in parts) == words(one_line)


def test_empty_and_heading_only_articles_give_no_chunks():
    assert chunk_article("T", "") == []
    assert chunk_article("T", "## Only a heading\n") == []


# --------------------------------------------------------------- the dev split
def pairs(n=400):
    out = []
    for i in range(n):
        hops = 2 + (i % 5 == 0) + 2 * (i % 7 == 0)
        tags = ("Numerical reasoning",) if i % 3 == 0 else ("Multiple constraints",)
        out.append((Task(f"q{i}", "?"), Gold(f"q{i}", hops, "a", (), (), (), tags)))
    return out


def test_pick_dev_has_the_right_size_is_repeatable_and_nested():
    p = pairs()
    a = pick_dev(p, 100, "s")
    assert len(a) == len(set(a)) == 100
    assert pick_dev(p, 100, "s") == a
    assert pick_dev(p, 100, "other") != a
    assert set(pick_dev(p, 50, "s")) <= set(a)


def test_pick_dev_keeps_every_stratum_in_proportion():
    p = pairs()
    size = {}
    by_id = {t.id: stratum(t, g) for t, g in p}
    for s in by_id.values():
        size[s] = size.get(s, 0) + 1
    picked = {}
    for i in pick_dev(p, 100, "s"):
        picked[by_id[i]] = picked.get(by_id[i], 0) + 1
    assert set(picked) == set(size)
    for s, c in size.items():
        assert abs(picked[s] - 100 * c / len(p)) <= 1


def test_stratum_separates_article_count_and_calculation():
    t = Task("x", "?")
    assert stratum(t, Gold("x", 2, "a", (), (), (), ())) == ("2", False)
    assert stratum(t, Gold("x", 7, "a", (), (), (), ("Temporal reasoning",))) == ("4+", True)
    assert stratum(t, Gold("x", 3, "a", (), (), (), ("Multiple constraints",))) == ("3", False)


# --------------------------------------------------------------- answer status
@pytest.mark.parametrize("answer, texts, expected", [
    ("Kyoto", ["He was born in Kyoto, Japan."], "literal"),
    ("1,200", ["It cost 1200 dollars."], "literal"),         # the same number is one token however it is written
    ("1.2 million", ["It had 1,200,000 people."], "number"),   # the same value, a different written form
    ("12", ["twelve of them"], "number"),
    ("34", ["He was 12 then and 22 now."], "computed-or-free"),
    ("Derrty Entertainment", ["Nelly signed with Derrty Entertainment."], "literal"),
    ("kyot", ["Kyoto"], "computed-or-free"),
])
def test_answer_status(answer, texts, expected):
    assert answer_status(answer, texts) == expected


# --------------------------------------------------------------- hiding documents
def small_frames():
    chunks = [Hit(0, "Rivers", "The Danube is a river in Europe", 0.0, 0),
              Hit(1, "Rivers", "The Danube flows to the Black Sea", 0.0, 1),
              Hit(2, "Lakes", "Lake Geneva borders Switzerland", 0.0, 2)]
    return frames.Frames(Corpus(chunks, tokenizer="v2", name="t"), [], {})


def test_hidden_documents_never_come_back_and_the_version_says_so():
    fr = small_frames()
    s = fr.searcher("q", hide=frozenset({0}))
    got = s.search("Danube river", 5)
    assert {h.doc for h in got} == {1}
    assert "+hide1" in s.version and "+hide" not in fr.searcher("q").version
    assert {h.doc for h in fr.searcher("q").search("Danube river", 5)} == {0, 1}


def test_a_hit_knows_its_document_so_the_trace_can_score_coverage():
    hit = small_frames().searcher("q").search("Geneva", 1)[0]
    assert hit.doc == 2 and hit.title == "Lakes"


# --------------------------------------------------------------- the real corpus (skipped if not downloaded)
DATA = Path(__file__).resolve().parent.parent / "data" / "frames"
real = pytest.mark.skipif(not (DATA / "articles.jsonl").exists(), reason="FRAMES data not downloaded")


@pytest.fixture(scope="module")
def built():
    return frames.build(DATA)


@real
def test_the_real_corpus_has_the_measured_shape(built):
    assert len(built.pairs) == 824
    assert max(words(h.text) for h in built.corpus.chunks) <= CHUNK_MAX
    assert all(h.doc is not None for h in built.corpus.chunks)
    for t, g in built.pairs:
        assert g.supporting_idx and all(0 <= d < 2521 for d in g.supporting_idx) or built.audit[t.id]["missing_article"]
        assert g.answer.strip()


@real
def test_the_dev_file_on_disk_is_what_pick_dev_gives_today(built):
    meta = json.loads((DATA / "meta.json").read_text(encoding="utf-8"))
    on_disk = [json.loads(line)["task"]["id"] for line in
               (DATA / f"frames_dev_{meta['dev_n']}.jsonl").read_text(encoding="utf-8").splitlines()]
    assert sorted(on_disk) == sorted(pick_dev(built.pairs, meta["dev_n"], meta["seed"]))
    assert meta["corpus"] == built.corpus.version


@real
def test_the_worker_search_finds_the_gold_article_for_an_easy_question(built):
    """Not a recall claim: a question that names its article should surface it, or the chunker lost the title."""
    task, gold = next((t, g) for t, g in built.pairs if g.hops == 2)
    s = built.searcher(task.id)
    seen = {h.doc for q in (task.question,) for h in s.search(q, 50)}
    assert seen & set(gold.supporting_idx)
