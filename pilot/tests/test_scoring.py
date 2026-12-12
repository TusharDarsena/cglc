"""Scoring: numbers are never taken apart, and everything that used to match still matches."""
import pytest

from scoring import normalize, score_answer


def test_numbers_keep_their_decimal_point_and_sign():
    assert normalize("3.5") == "3.5" and normalize("-5") == "-5"
    assert not score_answer("3.5", ["35"]).em        # used to be True: "3.5" became "35"
    assert not score_answer("-5", ["5"]).em          # used to be True
    assert not score_answer("3.5", ["35"]).typed


def test_thousands_commas_are_dropped():
    assert score_answer("506,000", ["506000"]).em
    assert score_answer("1,234.50", ["1234.50"]).em


@pytest.mark.parametrize("pred, ref", [("U.S.", "US"), ("The Beatles", "beatles"), ("Saxony-Anhalt", "SaxonyAnhalt"),
                                       ("1990-1995", "19901995")])
def test_old_behaviour_is_kept(pred, ref):
    assert score_answer(pred, [ref]).em


def test_typed_catches_other_written_forms_without_changing_em():
    s = score_answer("5 February 2011", ["February 5, 2011"])
    assert s.typed and not s.em
    assert score_answer("12 years", ["12"]).typed
    assert not score_answer("12 months", ["12 years"]).typed


def test_f1_and_contains_unchanged():
    s = score_answer("the city of Paris, France", ["Paris"])
    assert s.contains and 0 < s.f1 < 1 and not s.em
    with pytest.raises(ValueError):
        score_answer("x", [])
