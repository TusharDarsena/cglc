import hashlib
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from musique import Paragraph, Task  # noqa: E402
from scoring import normalize, score_answer  # noqa: E402
from search import PoolSearch, tokenize  # noqa: E402


def task(*docs, tid="2hop__1_2"):
    """docs are (title, text); idx deliberately NOT equal to list position."""
    return Task(tid, "q", tuple(Paragraph(100 + i, t, x) for i, (t, x) in enumerate(docs)))


# ------------------------------------------------------------------ scoring
def test_normalize_follows_squad_recipe():
    assert normalize("The  Eiffel Tower!") == "eiffel tower"
    assert normalize("U.S.A.") == "usa"
    assert normalize("An apple, a day") == "apple day"
    assert normalize(None) == "" and normalize("") == ""


def test_exact_match_uses_aliases():
    s = score_answer("Giraudy", ["Miquette Giraudy", "Giraudy"])
    assert s.em and s.f1 == 1.0


def test_f1_partial_credit_and_max_over_references():
    s = score_answer("Miquette", ["Miquette Giraudy"])
    assert not s.em
    assert s.f1 == pytest.approx(2 * 1.0 * 0.5 / 1.5)  # precision 1, recall 1/2
    assert score_answer("Miquette", ["Miquette Giraudy", "Miquette"]).f1 == 1.0


def test_wrong_empty_and_missing_predictions():
    assert score_answer("Paris", ["London"]).f1 == 0.0
    assert score_answer("", ["London"]).f1 == 0.0
    assert score_answer(None, ["London"]).em is False
    with pytest.raises(ValueError):
        score_answer("x", [])


def test_repeated_tokens_are_counted_once_per_occurrence():
    # pred has 'new' twice, ref once: only one overlap token counts
    s = score_answer("new new york", ["new york"])
    assert s.f1 == pytest.approx(2 * (2 / 3) * 1.0 / ((2 / 3) + 1.0))


# ------------------------------------------------------------------- search
def test_tokenize_drops_stopwords_and_punctuation():
    assert tokenize("Who is the spouse of Grant's performer?") == ["spouse", "grant", "s", "performer"]


def test_ranks_the_matching_paragraph_first_and_returns_idx_not_position():
    t = task(("Cats", "cats purr and sleep"), ("Jazz", "jazz guitarist grant green"), ("Rocks", "granite"))
    hits = PoolSearch(t).search("grant green jazz", k=3)
    assert [h.idx for h in hits] == [101]  # only one paragraph shares a token; idx, not position 1


def test_zero_overlap_returns_nothing_instead_of_padding():
    t = task(("A", "alpha beta"), ("B", "gamma delta"))
    assert PoolSearch(t).search("zeta", k=3) == []
    assert PoolSearch(t).search("the of and", k=3) == []  # all stopwords -> no terms


def test_k_limits_results_and_validates():
    t = task(*[(f"T{i}", "shared word") for i in range(6)])
    s = PoolSearch(t)
    assert len(s.search("shared", k=3)) == 3
    with pytest.raises(ValueError):
        s.search("shared", k=0)


def test_rare_term_outweighs_common_term():
    docs = [("D0", "common common rare"), ("D1", "common"), ("D2", "common"), ("D3", "common")]
    hits = PoolSearch(task(*docs)).search("common rare", k=4)
    assert hits[0].idx == 100


def test_length_normalisation_prefers_the_shorter_paragraph():
    long_doc = ("L", "match " + "filler " * 60)
    short_doc = ("S", "match filler")
    hits = PoolSearch(task(long_doc, short_doc, ("X", "other"))).search("match", k=2)
    assert hits[0].idx == 101


def test_ties_are_deterministic_and_follow_the_documented_hash():
    t = task(*[(f"T{i}", "same text") for i in range(5)])
    s = PoolSearch(t)
    first = [h.idx for h in s.search("same", k=5)]
    assert first == [h.idx for h in PoolSearch(t).search("same", k=5)]
    expected = sorted(range(100, 105), key=lambda i: hashlib.md5(f"{t.id}:same:{i}".encode()).hexdigest())
    assert first == expected
    # a different query string reshuffles ties: not a fixed bias toward low idx
    orders = {tuple(h.idx for h in s.search(q, k=5)) for q in ("same", "same ", "same text", "text")}
    assert len(orders) > 1


def test_hits_do_not_carry_gold():
    t = task(("A", "alpha"))
    assert not hasattr(PoolSearch(t).search("alpha")[0], "is_supporting")
