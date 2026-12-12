"""Typed values: the one place that knows how numbers, dates and Roman numerals are written.

Three jobs, one set of rules:
  tokens     split text into comparable words. A number is ONE token, however it is written:
             "506,000" -> "506000", "3.5" -> "3.5" (it used to become "3" and "5"), "-5" stays negative.
  numbers_in every number a text states: digits, "1.2 million", "forty-two".
  parse/same read a whole answer as a number (with a unit), a date or a Roman numeral, and say whether
             two answers are the same value ("506,000" and "506000", "5 February 2011" and "February 5, 2011").
             Two answers of different kinds are never the same ("2024" and "MMXXIV"): the form may be the point
             of the question, so that case is left for a human or a model grader to decide.

No model calls, no gold, no dependency on the rest of the pilot.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal

_NUM = r"(?:\d{1,3}(?:,\d{3})+(?!\d)(?:\.\d+)?|\d+(?:\.\d+)?)"
NUMBER = re.compile(rf"(?<!\w)-?{_NUM}(?!\w)")          # a whole number as written in text
_TOKEN = re.compile(rf"{NUMBER.pattern}|\w+")

SCALES = {"thousand": 10 ** 3, "million": 10 ** 6, "billion": 10 ** 9, "trillion": 10 ** 12}
_SMALL = {w: n for n, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
    "sixteen seventeen eighteen nineteen".split())}
_TENS = {w: 10 * n for n, w in enumerate("_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()) if w != "_"}
_NUMBER_WORDS = set(_SMALL) | set(_TENS) | {"hundred", "and"} | set(SCALES)

_MONTHS = {}
for _i, _name in enumerate("january february march april may june july august september october "
                           "november december".split(), 1):
    _MONTHS[_name] = _i
    _MONTHS[_name[:3]] = _i
_MONTHS["sept"] = 9
_MON = "|".join(sorted(_MONTHS, key=len, reverse=True))
_DATES = (
    re.compile(rf"(?P<mon>{_MON})\.?\s+(?P<d>\d{{1,2}})(?:st|nd|rd|th)?,?\s+(?P<y>\d{{3,4}})"),
    re.compile(rf"(?P<d>\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?(?P<mon>{_MON})\.?,?\s+(?P<y>\d{{3,4}})"),
    re.compile(rf"(?P<mon>{_MON})\.?,?\s+(?P<y>\d{{3,4}})"),
    re.compile(r"(?P<y>\d{4})-(?P<m>\d{2})-(?P<d>\d{2})"),
)
_ROMAN = re.compile(r"M{0,4}(?:CM|CD|D?C{0,3})(?:XC|XL|L?X{0,3})(?:IX|IV|V?I{0,3})")
_WITH_UNIT = re.compile(
    rf"(?P<cur>[$€£])?\s*(?P<num>-?{_NUM})\s*(?P<scale>thousand|million|billion|trillion)?\s*"
    r"(?P<unit>[a-z%][a-z%/'\-]*(?:\s+[a-z%][a-z%/'\-]*){0,2})?")
_CURRENCY = {"$": "dollar", "€": "euro", "£": "pound"}


# ------------------------------------------------------------------ tokens and numbers in text
def tokens(text: str | None) -> list[str]:
    """Lower-case word tokens; every number is one token (thousands commas removed, a decimal point and a
    leading minus kept). The one tokenizer for every text comparison in CGLC."""
    out = []
    for m in _TOKEN.finditer((text or "").replace("−", "-").lower()):
        t = m.group()
        out.append(t.replace(",", "") if t[0] in "-0123456789" else t)
    return out


def raw_tokens(text: str | None) -> list[str]:
    """The same tokens as `tokens`, with the case the text had (for telling a name from a common word)."""
    return [m.group() for m in _TOKEN.finditer((text or "").replace("−", "-"))]


def _words_to_number(words: list[str]) -> Decimal | None:
    """'one hundred eighty four billion nine hundred' -> 184000000900. None unless every word is a number word."""
    total = current = 0
    seen = False
    for w in words:
        if w == "and":
            continue
        if w in _SMALL:
            current += _SMALL[w]
        elif w in _TENS:
            current += _TENS[w]
        elif w == "hundred":
            current = max(current, 1) * 100
        elif w in SCALES:
            total += max(current, 1) * SCALES[w]
            current = 0
        else:
            return None
        seen = True
    return Decimal(total + current) if seen else None


def numbers_in(text: str | None) -> list[Decimal]:
    """Every number the text states, in order: digits (with an optional scale word after them) and
    spelled-out numbers."""
    toks, out, i = tokens(text), [], 0
    while i < len(toks):
        t = toks[i]
        if t[0] in "-0123456789" and re.fullmatch(r"-?\d+(?:\.\d+)?", t):
            n = Decimal(t)
            if i + 1 < len(toks) and toks[i + 1] in SCALES:
                n, i = n * SCALES[toks[i + 1]], i + 1
            out.append(n)
        elif t in _NUMBER_WORDS and t != "and":
            j = i
            while j < len(toks) and toks[j] in _NUMBER_WORDS:
                j += 1
            run = toks[i:j]
            while run and run[-1] == "and":
                run = run[:-1]
            if (n := _words_to_number(run)) is not None:
                out.append(n)
            i = j - 1
        i += 1
    return out


# ------------------------------------------------------------------ whole answers
@dataclass(frozen=True)
class Value:
    kind: str                                   # number | date | roman | text
    number: Decimal | None = None               # number, roman
    unit: str = ""                              # number: normalised unit words, "" if none
    date: tuple | None = None                   # date: (year, month, day); month and day may be None


def _unit(raw: str, cur: str | None) -> str:
    words = [w for w in re.split(r"\s+", (raw or "").strip(" .")) if w]
    if cur and not words:
        return _CURRENCY[cur]
    out = []
    for w in words:
        w = {"%": "percent", "per": "per"}.get(w, w)
        if w == "cent" and out and out[-1] == "per":
            out[-1] = "percent"
            continue
        if w.endswith("ies") and len(w) > 4:
            w = w[:-3] + "y"
        elif w.endswith("s") and len(w) > 3 and not w.endswith("ss"):
            w = w[:-1]
        out.append(w)
    return " ".join(out)


def _roman_value(s: str) -> int:
    vals = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}
    total = 0
    for a, b in zip(s, s[1:] + " "):
        total += -vals[a] if b in vals and vals[a] < vals[b] else vals[a]
    return total


def parse(text: str | None) -> Value:
    """Read a whole answer. Anything that is not wholly a number, date or Roman numeral is 'text'
    (a sentence, a name, a number buried in words)."""
    raw = (text or "").strip().replace("−", "-")
    if not raw:
        return Value("text")
    if len(raw) > 1 and re.fullmatch(r"[IVXLCDM]+", raw) and _ROMAN.fullmatch(raw):
        return Value("roman", Decimal(_roman_value(raw)))
    s = raw.lower().rstrip(". ").strip()
    for k, pat in enumerate(_DATES):
        if m := pat.fullmatch(s):
            g = m.groupdict()
            month = _MONTHS[g["mon"]] if g.get("mon") else int(g["m"]) if g.get("m") else None
            day = int(g["d"]) if g.get("d") else None
            return Value("date", date=(int(g["y"]), month, day))
    if m := _WITH_UNIT.fullmatch(s):
        number = Decimal(m["num"].replace(",", ""))
        if m["scale"]:
            number *= SCALES[m["scale"]]
        return Value("number", number, _unit(m["unit"], m["cur"]))
    words = re.findall(r"[a-z]+", s)
    k = 0
    while k < len(words) and words[k] in _NUMBER_WORDS:
        k += 1
    if k and len(words) - k <= 3 and re.fullmatch(r"[a-z\s\-]+", s):
        number = _words_to_number([w for w in words[:k]])
        if number is not None:
            return Value("number", number, _unit(" ".join(words[k:]), None))
    return Value("text")


def same(a: str | None, b: str | None) -> bool:
    """The two answers state the same value. A missing unit on one side is allowed ('331' and '331 feet');
    two different units are not ('12 years' and '12 months'). Different kinds are never the same."""
    x, y = parse(a), parse(b)
    if x.kind != y.kind or x.kind == "text":
        return False
    if x.kind == "date":
        return x.date == y.date
    if x.kind == "roman":
        return x.number == y.number
    return x.number == y.number and (not x.unit or not y.unit or x.unit == y.unit)


def in_text(value: str | None, text: str | None) -> bool:
    """The value is a number and the text states that number (in digits or words, any formatting)."""
    v = parse(value)
    return v.kind == "number" and any(n == v.number for n in numbers_in(text))


# ------------------------------------------------------------------ for the scorer
_DOT, _MINUS = "․", "−"       # stand-ins that survive punctuation stripping


def protect(text: str) -> str:
    """Lower-cased text with each number written canonically, its decimal point and minus sign protected
    from a later 'strip all punctuation' step."""
    t = text.replace(_MINUS, "-")
    return NUMBER.sub(lambda m: m.group().replace(",", "").replace(".", _DOT).replace("-", _MINUS), t)


def restore(text: str) -> str:
    return text.replace(_DOT, ".").replace(_MINUS, "-")
