"""Gold never reaches the worker, the controller or the judge. (Retrieved article text may contain the answer:
that is evidence, not leakage, so the judge's packet is not searched.)"""
import fakes as F
from fakes import A, S
from task import Gold

GOLD = Gold("t1", 2, F.GOLD_ANSWER, ("DE",), (1, 2), tuple({"question": q, "answer": "x"} for q in F.SUB))


def texts_of(messages):
    return " ".join(m.get("content") or "" for m in messages)


def test_the_contract_the_notes_and_the_instructions_hold_no_gold_answer():
    turns = [[S(F.QUESTION)], [A("X")], [S(F.FIRST_SUB)], [A("Y")], [A("Y")]]
    res, ev, fake = F.run(turns, F.judge_unseen, 8)
    answer = F.GOLD_ANSWER.lower()
    assert answer not in " ".join(o.text for o in F.CONTRACT.obligations).lower()
    assert answer not in " ".join(F.notes(ev) + F.refusals(ev)).lower()
    for names, messages in fake.requests:
        system = messages[0]["content"].lower()
        assert answer not in system
        if "report_checkpoint" not in names:                         # the worker's own requests
            sent = texts_of(m for m in messages if m["role"] in ("system", "user")).lower()
            assert answer not in sent


def test_the_controller_and_the_run_hold_no_gold_object():
    from arms import ARMS
    ctl = ARMS["cglc"](None, contract=F.CONTRACT)

    def holds_gold(obj, depth=0):
        if isinstance(obj, Gold):
            return True
        if depth > 3:
            return False
        items = vars(obj).values() if hasattr(obj, "__dict__") else (obj if isinstance(obj, (list, tuple, set)) else
                                                                     obj.values() if isinstance(obj, dict) else ())
        return any(holds_gold(v, depth + 1) for v in items)

    assert not holds_gold(ctl) and not holds_gold(F.TASK)


def test_the_task_type_cannot_carry_gold():
    from dataclasses import fields
    from task import Task
    assert {f.name for f in fields(Task)} == {"id", "question", "paragraphs"}
