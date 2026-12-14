"""The ledger: what code believes of the judge's report."""
import json
from pathlib import Path

import pytest

import ledger as L
from contract import from_texts, toks
from scoring import score_answer

CONTRACT = from_texts("q?", ["first fact", "second fact about #1"], source="benchmark")
Q = "The river Orwell flows through Alpha Town and into the sea near the old harbour."
PARAS = {3: "Alpha Town. " + Q, 7: "Beta City. " + Q, 9: "Gamma. Paris is nice.",
         11: "Census. The town had 2,000,000 residents in 2020."}


def rep(oid, status, value, pid, quote):
    return {oid: {"id": oid, "status": status, "value": value, "paragraph_id": pid, "quote": quote, "contradiction": False}}


def test_quote_under_the_wrong_id_is_filed_under_the_right_one_and_a_tie_goes_to_the_lowest():
    led = L.Ledger(CONTRACT)
    notes = led.update(rep("o1", "SUPPORTED", "Orwell", 9, Q), PARAS, 1, {})
    assert led.status("o1") == "SUPPORTED" and [r.paragraph_id for r in led.entries["o1"].receipts] == [3]
    assert any("filed under 3" in n for n in notes)


def test_a_short_quote_is_never_moved():
    led = L.Ledger(CONTRACT)
    led.update(rep("o1", "SUPPORTED", "Paris", 3, "Paris is nice"), PARAS, 1, {})
    assert led.status("o1") == "PARTIAL"


def test_a_value_that_is_not_in_the_paragraph_fails():
    led = L.Ledger(CONTRACT)
    led.update(rep("o1", "SUPPORTED", "Atlantis", 3, Q), PARAS, 1, {})
    assert led.status("o1") == "PARTIAL"


def test_a_value_in_the_paragraph_but_not_the_quote_passes():
    led = L.Ledger(CONTRACT)
    led.update(rep("o1", "SUPPORTED", "old harbour", 3, "flows through Alpha Town and into the sea"), PARAS, 1, {})
    assert led.status("o1") == "SUPPORTED"


@pytest.mark.parametrize("value", ["2000000", "2 million", "two million"])
def test_a_number_passes_in_any_written_form(value):
    led = L.Ledger(CONTRACT)
    led.update(rep("o1", "SUPPORTED", value, 11, "The town had 2,000,000 residents in 2020"), PARAS, 1, {})
    assert led.status("o1") == "SUPPORTED"


def test_a_different_number_fails():
    led = L.Ledger(CONTRACT)
    led.update(rep("o1", "SUPPORTED", "20000", 11, "The town had 2,000,000 residents in 2020"), PARAS, 1, {})
    assert led.status("o1") == "PARTIAL"


def test_repeating_a_quote_does_not_push_out_other_evidence():
    led = L.Ledger(CONTRACT, max_receipts=3)
    for k in range(1, 5):
        led.update(rep("o1", "SUPPORTED", "Orwell", 3, Q), PARAS, k, {})
    led.update(rep("o1", "SUPPORTED", "Orwell", 3, "The river Orwell flows through Alpha Town"), PARAS, 5, {})
    assert len(led.entries["o1"].receipts) == 2


def test_an_item_whose_dependency_is_not_supported_is_partial():
    led = L.Ledger(CONTRACT)
    led.update({**rep("o1", "PARTIAL", "", -1, ""), **rep("o2", "SUPPORTED", "Orwell", 3, Q)}, PARAS, 1, {})
    assert led.status("o2") == "PARTIAL"


def test_a_supported_item_is_not_lowered_without_a_contradiction():
    led = L.Ledger(CONTRACT)
    led.update(rep("o1", "SUPPORTED", "Orwell", 3, Q), PARAS, 1, {})
    notes = led.update(rep("o1", "UNSEEN", "", -1, ""), PARAS, 2, {})
    assert led.status("o1") == "SUPPORTED" and any("kept" in n for n in notes)


# ---- the judge's real reports from the pilot (a local fixture: it holds dataset text, so it is not in git)
FROZEN = Path(__file__).parent / "data" / "frozen_reports.json"


@pytest.mark.skipif(not FROZEN.exists(), reason="tests/data/frozen_reports.json is not present")
def test_the_ledger_on_319_saved_judge_reports():
    right_pass = right_all = wrong_pass = wrong_all = 0
    for q in json.loads(FROZEN.read_text(encoding="utf-8")):
        contract = from_texts(q["question"], q["texts"], source="benchmark")
        led = L.Ledger(contract)
        for c in q["calls"]:
            led.update(json.loads(json.dumps(c["items"])), {int(k): v for k, v in c["paragraphs"].items()},
                       c["checkpoint"], {int(k): v for k, v in c["titles"].items()})
            if c["finalizing"] and c["draft"]:
                right = score_answer(c["draft"], q["refs"]).em
                ok = not led.unresolved() and not led.contradictions()
                right_all += right; right_pass += right and ok
                wrong_all += not right; wrong_pass += (not right) and ok
    # measured when the ledger was last changed: right drafts 30 of 51, wrong drafts 14 of 58
    assert (right_all, wrong_all) == (51, 58)
    assert right_pass >= 30 and wrong_pass <= 14, (right_pass, wrong_pass)


def test_toks_keeps_numbers_whole():
    assert toks("506,000 people, 3.5 percent, -5 degrees") == ["506000", "people", "3.5", "percent", "-5", "degrees"]


def test_a_list_value_is_supported_by_one_quote_per_part():
    led = L.Ledger(CONTRACT)
    item = rep("o1", "SUPPORTED", "Orwell; Paris; nice", 3, Q)["o1"]
    led.update({"o1": item}, PARAS, 1, {})
    assert led.status("o1") == "PARTIAL"                          # one quote cannot back all three parts
    led = L.Ledger(CONTRACT)
    item["more_evidence"] = [{"paragraph_id": 9, "quote": "Paris is nice"}, "junk"]
    led.update({"o1": item}, PARAS, 1, {})
    assert led.status("o1") == "SUPPORTED" and {r.paragraph_id for r in led.entries["o1"].receipts} == {3, 9}


def test_a_given_item_is_supported_by_the_question_and_only_when_the_value_is_in_it():
    given = from_texts("If Alice is 36 when it happens, how old is she?", ["How old is Alice?", "Her age plus #1?"],
                       source="extracted", kinds=["given", "compute"])
    led = L.Ledger(given)
    led.update(rep("o1", "SUPPORTED", "36", -1, ""), {}, 1, {})
    assert led.status("o1") == "SUPPORTED"
    led = L.Ledger(given)
    led.update(rep("o1", "SUPPORTED", "41", -1, ""), {}, 1, {})
    assert led.status("o1") == "PARTIAL"
