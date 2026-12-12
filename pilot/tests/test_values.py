"""Golden table for values.py: what counts as the same number, date or numeral, and what must not."""
from decimal import Decimal

import pytest

import values as V


@pytest.mark.parametrize("text, expected", [
    ("506,000", ["506000"]),
    ("3.5", ["3.5"]),
    ("-5", ["-5"]),
    ("1990-1995", ["1990", "1995"]),                       # a range is two numbers, not a negative
    ("1,234.56 km", ["1234.56", "km"]),
    ("The 3rd of May", ["the", "3rd", "of", "may"]),
    ("U.S. 3.5.", ["u", "s", "3.5"]),
    ("x-5", ["x", "5"]),
    ("−5 degrees", ["-5", "degrees"]),                # a real minus sign
    ("Beyoncé", ["beyoncé"]),
    ("", []),
    (None, []),
])
def test_tokens(text, expected):
    assert V.tokens(text) == expected


@pytest.mark.parametrize("text, expected", [
    ("The town had 506,000 people", [506000]),
    ("about 1.2 million voters", [1200000]),
    ("forty-two years", [42]),
    ("one hundred eighty four billion nine hundred fifty nine million", [184959000000]),
    ("born in 1990 and died in 1995", [1990, 1995]),
    ("no numbers here", []),
    ("temperature fell to -5 overnight", [-5]),
    ("the 3rd edition", []),
])
def test_numbers_in(text, expected):
    assert V.numbers_in(text) == [Decimal(x) for x in expected]


SAME = [
    ("506,000", "506000"), ("506000", "506,000.0"), ("3.50", "3.5"), ("-5", "−5"),
    ("12 years", "12 years."), ("331", "331 feet"), ("12 years", "12"), ("$5", "5 dollars"),
    ("50%", "50 percent"), ("2 million", "2,000,000"), ("two", "2"), ("forty-two", "42"),
    ("5 February 2011", "February 5, 2011"), ("2011-02-05", "Feb 5th, 2011"), ("March 2011", "march, 2011"),
    ("MMXXIV", "MMXXIV"), ("XIV", "xiv".upper()),
]
NOT_SAME = [
    ("3.5", "35"), ("-5", "5"), ("12 years", "12 months"), ("12", "13"), ("1.5", "1,5"),
    ("2024", "MMXXIV"),                                      # different form: left for a grader
    ("February 2011", "February 5, 2011"), ("5 February 2011", "6 February 2011"),
    ("Paris", "paris"),                                      # text is not typed: the string scorer handles it
    ("about 12 years", "12 years"), ("", ""), (None, None),
    ("2,000", "2.000"),
]


@pytest.mark.parametrize("a, b", SAME)
def test_same(a, b):
    assert V.same(a, b) and V.same(b, a)


@pytest.mark.parametrize("a, b", NOT_SAME)
def test_not_same(a, b):
    assert not V.same(a, b)


def test_parse_kinds():
    assert V.parse("MMXXIV").kind == "roman" and V.parse("MMXXIV").number == 2024
    assert V.parse("IIII").kind == "text"                    # not a valid numeral
    assert V.parse("I").kind == "text"                       # one letter is a letter
    assert V.parse("The Sea of Trolls trilogy").kind == "text"
    assert V.parse("Three. Steven Spielberg, Jonathan Demme, Clint Eastwood.").kind == "text"
    assert V.parse("6 (Boston)").kind == "text"
    d = V.parse("5th of February, 2011")
    assert d.kind == "date" and d.date == (2011, 2, 5)


def test_in_text():
    assert V.in_text("506000", "the census counted 506,000 residents")
    assert V.in_text("2 million", "a population of 2,000,000")
    assert not V.in_text("35", "the rate was 3.5 percent")
    assert not V.in_text("Paris", "Paris is the capital")    # only numbers are typed


def test_protect_keeps_decimals_and_minus():
    s = V.restore("".join(c for c in V.protect("-3.5 and 1,000") if c not in ",.-"))
    assert s == "-3.5 and 1000"
