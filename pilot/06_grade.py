"""Step 6: grade the answers in one or more traces, for datasets whose answers are free-form (FRAMES).

  py 06_grade.py --trace runs/frames-base20_....jsonl runs/frames-cglc20_....jsonl --data data/frames/frames_dev_100.jsonl
  py 04_analyze.py --trace ... --data ... --grades grades/frames_dev_100.json

Every distinct (question, answer) in the traces is graded once, whether it was the final answer or a draft a
controller refused. Two stages:
  1. by code: no answer is wrong; an exact match after normalising, or the same number, date or Roman numeral
     written another way (values.same), is right. These never reach a model.
  2. by a model: everything else, given ONLY the question, the reference answer and the submitted answer.
     It is scoring, not part of any arm: it never sees an article, a trace, a controller message or which arm
     produced the answer.

Why a model at all: about half of FRAMES answers are a calculation or a sentence ("12 years", "Three. Spielberg,
Demme, Eastwood."), so exact match calls right answers wrong. Why it is audited: the grader is a model too.
  --audit-positives N   also send N answers the code called right to the model; any disagreement is a code bug
  --sheet N             write N cases to read by hand, oversampling numbers, code-vs-model disagreements and the
                        code's own "right" calls, the places where a grader is most likely to be wrong
  --model TEXT          which model in the keys file grades (the first one if omitted); a different model from the
                        worker's gives an independent grader
Grades are saved after every batch, so an interrupted run resumes and a rerun costs nothing.
"""
import argparse
import hashlib
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import musique as mq  # noqa: E402
import values  # noqa: E402
from policy import Config  # noqa: E402
from runner import Pool, add_client_args, connect_models, run_pools  # noqa: E402
from scoring import score_answer  # noqa: E402
from task import Gold, Task  # noqa: E402
from tracelog import read_trace  # noqa: E402
from worker import parse_call  # noqa: E402

SYSTEM = (
    "You grade one answer to a question against a reference answer. Say whether the submitted answer is "
    "correct: it must state the same fact as the reference. Different wording, a unit written out, a "
    "different format of the same number or date, or extra words that do not change the meaning are fine. "
    "If the question asks for a particular rounding or form (a year in Roman numerals, to the nearest "
    "thousand), the answer must follow it. A number must have the same value. An answer that lists several "
    "alternatives, hedges between them, or states something that contradicts the reference is incorrect. "
    "Judge only from the question, the reference and the submitted answer: do not look anything up and do not "
    "use your own opinion of what is true. Report with grade."
)
TOOL = {"type": "function", "function": {
    "name": "grade", "description": "Report the verdict.",
    "parameters": {"type": "object", "properties": {
        "correct": {"type": "boolean"},
        "reason": {"type": "string", "description": "One short sentence."}},
        "required": ["correct", "reason"]}}}
GRADER_ID = hashlib.sha1((SYSTEM + json.dumps(TOOL, sort_keys=True)).encode()).hexdigest()[:8]


# ------------------------------------------------------------------ what to grade
def collect(paths: list[str]) -> dict[str, set[str]]:
    """{task id: every distinct answer text the traces contain for it}: final answers, submissions, drafts."""
    out: dict[str, set[str]] = {}
    for path in paths:
        for e in read_trace(path):
            task = e.get("task")
            if task is None:
                continue
            field = {"run_end": "answer", "submit": "answer", "answer_rejected": "answer",
                     "cglc_checkpoint": "draft"}.get(e["kind"])
            if field and isinstance(e.get(field), str) and e[field].strip():
                out.setdefault(task, set()).add(e[field])
    return out


def mechanical(answer: str, gold: Gold) -> tuple[bool | None, str]:
    """(verdict, method) decided by code, or (None, "") when a model has to decide."""
    refs = [gold.answer, *gold.aliases]
    if score_answer(answer, refs).em:
        return True, "exact"
    if any(values.same(answer, r) for r in refs):
        return True, "typed"
    return None, ""


def ask(question: str, gold: Gold, answer: str) -> str:
    refs = " | ".join([gold.answer, *gold.aliases])
    return f"QUESTION: {question}\nREFERENCE ANSWER: {refs}\nSUBMITTED ANSWER: {answer}"


def model_grade(client, question: str, gold: Gold, answer: str, salt: str = "0") -> tuple[bool | None, str]:
    """(verdict, reason); verdict is None when the model gave no usable grade."""
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": ask(question, gold, answer)}]
    reply = client.chat(messages, [TOOL], salt=salt, extra=Config().judge_extra())
    for call in reply.message.get("tool_calls") or []:
        name, args = parse_call(call)
        if name == "grade" and args and isinstance(args.get("correct"), bool):
            return args["correct"], str(args.get("reason") or "")[:200]
    return None, "no usable grade"


# ------------------------------------------------------------------ the hand-check sheet
def build_sheet(grades: dict, tasks: dict, n: int, seed: str = "sheet") -> list[dict]:
    """About n cases for a person to read. Strata, in order of how likely the grader is to be wrong: the code and
    the model disagree; the answer or the reference is a number; the code said right; the model said right;
    the model said wrong. Each stratum gets an equal share; a short one gives its share to the next."""
    rows = []
    for task_id, per_answer in grades.items():
        task, gold = tasks[task_id]
        for answer, g in per_answer.items():
            kind = values.parse(gold.answer).kind
            rows.append({"task": task_id, "question": task.question, "reference": gold.answer, "answer": answer,
                         "method": g["method"], "correct": g["correct"], "reason": g.get("reason", ""),
                         "model_check": g.get("model_check"), "numeric": kind in ("number", "date", "roman")})
    disagree = [r for r in rows if r["model_check"] is not None and r["model_check"] != r["correct"]]
    strata = [disagree,
              [r for r in rows if r["numeric"] and r not in disagree],
              [r for r in rows if r["method"] in ("exact", "typed") and r not in disagree],
              [r for r in rows if r["method"] == "model" and r["correct"]],
              [r for r in rows if r["method"] == "model" and not r["correct"]]]
    rng, picked, seen = random.Random(seed), [], set()
    quota = n // len(strata)
    for i, group in enumerate(strata):
        rng.shuffle(group)
        fresh = [r for r in group if (r["task"], r["answer"]) not in seen]
        take = fresh[:quota + (n - quota * len(strata) if i == len(strata) - 1 else 0)]
        picked += take
        seen |= {(r["task"], r["answer"]) for r in take}
    for r in rows:                                   # top up from whatever is left
        if len(picked) >= n:
            break
        if (r["task"], r["answer"]) not in seen:
            picked.append(r); seen.add((r["task"], r["answer"]))
    return [{**r, "human": None} for r in picked[:n]]


# ------------------------------------------------------------------ the run
def save(path: Path, grades: dict, meta: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"meta": meta, "grades": grades}, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--trace", nargs="+", required=True)
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", default=None, help="grades file (default grades/<data file name>.json)")
    ap.add_argument("--audit-positives", type=int, default=30, metavar="N")
    ap.add_argument("--sheet", type=int, default=0, metavar="N")
    add_client_args(ap)
    a = ap.parse_args()
    sys.stdout.reconfigure(errors="replace")
    tasks = {t.id: (t, g) for t, g in mq.load_jsonl(Path(a.data))}
    out = Path(a.out or f"grades/{Path(a.data).stem}.json")
    old = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
    grades: dict = old.get("grades", {})
    meta = {"grader": GRADER_ID, "data": a.data}
    if old and old.get("meta", {}).get("grader") not in (None, GRADER_ID):
        sys.exit(f"{out} was graded with a different grader prompt ({old['meta']['grader']}); use another --out")

    wanted = collect(a.trace)
    if unknown := set(wanted) - set(tasks):
        sys.exit(f"{len(unknown)} task ids in the traces are not in {a.data}, e.g. {min(unknown)}")
    todo, by_code = [], 0
    rng = random.Random("audit")
    for task_id, answers in sorted(wanted.items()):
        for answer in sorted(answers):
            if answer in grades.get(task_id, {}):
                continue
            verdict, method = mechanical(answer, tasks[task_id][1])
            if verdict is not None:
                grades.setdefault(task_id, {})[answer] = {"correct": True, "method": method}
                by_code += 1
                if rng.random() < a.audit_positives / max(1, sum(len(v) for v in wanted.values())):
                    todo.append((task_id, answer, "audit"))
            else:
                todo.append((task_id, answer, "grade"))
    print(f"answers to grade: {sum(len(v) for v in wanted.values())}; already graded {sum(len(v) for v in grades.values()) - by_code}; "
          f"right by code {by_code}; to ask the model {len(todo)}")

    if todo:
        jobs = {f"{t}\x1f{i}": (t, ans, kind) for i, (t, ans, kind) in enumerate(todo)}
        pairs = [(Task(k, tasks[t][0].question), tasks[t][1]) for k, (t, _, _) in jobs.items()]

        def run(task, client):
            t, ans, kind = jobs[task.id]
            return model_grade(client, task.question, tasks[t][1], ans, a.salt)

        def on_outcome(o):
            if o.result is None or o.result[0] is None:
                return
            t, ans, kind = jobs[o.job.task.id]
            verdict, reason = o.result
            if kind == "audit":
                grades[t][ans]["model_check"] = verdict
            else:
                grades.setdefault(t, {})[ans] = {"correct": verdict, "method": "model", "reason": reason}

        for keys in connect_models(a, print):
            pool = Pool(keys.model, keys.clients, keys.concurrency, pairs, run, on_outcome=on_outcome, log=print)
            try:
                run_pools([pool], print)
            finally:
                meta["model"] = keys.model
            break                                    # one model grades; the rest of the keys are for the same model
        save(out, grades, meta)
    else:
        save(out, grades, meta)

    flat = [(t, ans, g) for t, per in grades.items() for ans, g in per.items()]
    missing = sum(1 for t, answers in wanted.items() for ans in answers if ans not in grades.get(t, {}))
    print(f"saved {out}: {len(flat)} grades; still ungraded {missing} (rerun to retry them)")
    checked = [g for _, _, g in flat if g.get("model_check") is not None]
    if checked:
        bad = sum(1 for g in checked if g["model_check"] is not True)
        print(f"audit of the code's 'right' calls: the model disagreed with {bad} of {len(checked)}")
    if a.sheet:
        sheet = build_sheet(grades, tasks, a.sheet)
        sp = out.with_name(out.stem + "_handcheck.jsonl")
        sp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in sheet), encoding="utf-8")
        print(f"wrote {len(sheet)} cases to read by hand: {sp}")


if __name__ == "__main__":
    main()
