"""Demo website for CGLC: watch one question of the MuSiQue-Full dev run (stage mf-dev) step by step.

  py demo/server.py                   then open http://127.0.0.1:8000
  py demo/server.py --port 8001       another port

What this page shows, and nothing else (decision 2026-12-15): the saved MuSiQue-Full mf-dev run,
runs/musique-full-dev/*_mfdev.jsonl, the one that reports/mf-dev_20261215_085511.txt describes, and the 100-question
copy of it in runs/musique-full-dev-subset (see SHOWN). FRAMES traces are not listed. Live runs are off (start_run refuses): the FRAMES live code below is kept but nothing reaches it.
  * shows the saved traces one question at a time, forced beside one cglc arm (benchmark contract or extracted);
  * looks up paragraph text by (question id, paragraph number) in data/musique_full_dev_100.jsonl, the pool the worker
    searched: MuSiQue numbers paragraphs per question, so a number alone means nothing;
  * gives the gold answer and the grade only on Reveal;
  * exports one question as a standalone HTML file that opens with no server and no API;
  * reports on two whole run files, forced against cglc (the Report tab): the headline numbers of the saved report,
    right or wrong for every question, with a link from each question to its step-by-step view.

It writes only under runs/demo/ and demo/pinned.json. It lives in a subfolder so it is not part of
tracelog.code_version(): editing it cannot change the code version of an experiment. It listens on 127.0.0.1 only,
starts 03 with an argument list (never a shell), and accepts only a question id from the dev file, an arm from a fixed
list and a cap from a fixed list.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import importlib
import io
import json
import os
import re
import subprocess
import sys
import threading
import time
from collections import Counter
from statistics import fmean
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
PILOT = HERE.parent
sys.path.insert(0, str(PILOT))

import checkpoint  # noqa: E402
import contract  # noqa: E402
import musique as mq  # noqa: E402
import runner  # noqa: E402
import scorecard  # noqa: E402
from arms import ARMS, Prompted  # noqa: E402
from metrics import load_runs, run_metrics, sign_test  # noqa: E402
from task import load_jsonl  # noqa: E402
from tracelog import code_version  # noqa: E402
from worker import REMINDER, SYSTEM as WORKER_SYSTEM, TOOLS, prompt_id_of  # noqa: E402

grading = importlib.import_module("06_grade")          # its `mechanical` is the code-only grade; the file has a main guard
analyze = importlib.import_module("04_analyze")        # the text report: the Report tab uses its line definitions, not copies

RUNS = PILOT / "runs"
DEMO_RUNS = RUNS / "demo"
DEV_FILE = PILOT / "data" / "musique_full_dev_100.jsonl"      # 100 answerable questions and their 100 unanswerable twins
GRADES = PILOT / "grades" / "musique_full_dev_100.json"
# The only runs this page lists, in the order the picker shows them: (folder, title). The second is the 100-question
# slice that came in "musique-full-dev (2).zip": its answers, outcomes and steps equal the first's on all 100 of its
# questions (checked 2026-12-15), and its data rows and grades are a subset of the files below, so those files serve both.
SHOWN = [(RUNS / "musique-full-dev", "mf-dev, 200 questions"),
         (RUNS / "musique-full-dev-subset", "mf-dev slice, 100 questions (musique-full-dev (2).zip)")]
SHOWN_SUFFIX = "_mfdev.jsonl"                                 # stage mf-dev
SHOWN_ARMS = ("forced", "cglc")                               # the report's postcheck files carry no experiment line and are not listed
PIN = HERE / "pinned.json"
RUN_ARMS = [a for a in ("cglc", "forced", "prompted", "base", "closed") if a in ARMS]
CAPS = (10, 20, 30)
PROGRESS = re.compile(r"^\[\s*\d+/\d+\]")
GOLD_PART = re.compile(r"(bad \d+)\s+gold .*$")        # 03's progress line: '... bad 0 gold yes F1 1.00  'answer' | 'gold''
LAST_TURN_NOTE = "No searches remain. Call submit_answer with your best answer now."
CLOSED_NOTE = "No search is available for this question. Call submit_answer with your best answer."


# ------------------------------------------------------------------ the paragraphs (text by question id and number)
class Pools:
    """(question id, paragraph number) -> title and text: the question's own pool, as the worker searched it.
    MuSiQue numbers paragraphs per question, so the same number is another paragraph in every question. Read from
    the data file at start: no corpus to build, so it is ready at once."""

    def __init__(self):
        self.state, self.error, self.seconds = "ready", "", 0.0
        self.version = "pool-bm25-v1"                  # the runs' search version starts with this (+nm5+fresh0.5: its pool)
        self.by_task: dict[str, dict[int, dict]] = {}

    def fill(self, pairs):
        for t, _ in pairs:
            self.by_task[t.id] = {p.idx: {"title": p.title, "text": p.text, "doc": p.idx} for p in t.paragraphs}

    @property
    def chunks(self):
        return [p for pool in self.by_task.values() for p in pool.values()]

    def get(self, task, ids):
        pool = self.by_task.get(task, {})
        return {i: pool[i] for i in ids if i in pool}


CORPUS: Pools


# ------------------------------------------------------------------ questions and gold (gold leaves only on Reveal)
def load_dev():
    pairs = load_jsonl(DEV_FILE) if DEV_FILE.exists() else []
    lines = {}
    if DEV_FILE.exists():
        for line in DEV_FILE.open(encoding="utf-8"):
            if line.strip():
                lines[json.loads(line)["task"]["id"]] = line if line.endswith("\n") else line + "\n"
    return {t.id: (t, g) for t, g in pairs}, lines


DEV: dict = {}
DEV_LINES: dict = {}


# ------------------------------------------------------------------ traces
def trace_file(rel: str) -> Path:
    p = (PILOT / rel).resolve()
    if p.suffix != ".jsonl" or not p.is_relative_to(RUNS.resolve()) or not p.is_file():
        raise ValueError(f"not a trace under runs/: {rel}")
    return p


def rel(p: Path) -> str:
    return p.resolve().relative_to(PILOT).as_posix()


def read_from(path: Path, offset: int):
    """Complete lines from byte `offset` on. A line still being written (no newline yet) waits for the next call."""
    with path.open("rb") as f:
        f.seek(offset)
        data = f.read()
    end = data.rfind(b"\n")
    if end < 0:
        return [], offset
    events = []
    for line in data[:end + 1].decode("utf-8", errors="replace").splitlines():
        if line.strip():
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return events, offset + end + 1


def list_traces():
    """Only the saved mf-dev runs: forced and the two cglc arms of each. `tag` says which contract a cglc arm used;
    `order` and `title` come from SHOWN."""
    out = []
    for order, (folder, title) in enumerate(SHOWN):
        for p in sorted(folder.glob("*" + SHOWN_SUFFIX)):
            first = {}
            try:
                with p.open(encoding="utf-8") as f:
                    first = json.loads(f.readline() or "{}")
            except (OSError, ValueError):
                pass
            if first.get("kind") != "experiment" or first.get("arm") not in SHOWN_ARMS:
                continue
            st = p.stat()
            out.append({"path": rel(p), "folder": rel(p.parent), "name": p.name, "size": st.st_size, "mtime": st.st_mtime,
                        "arm": first["arm"], "tag": first.get("tag") or "", "contract": first.get("contract"),
                        "order": order, "title": title})
    return out


def last_attempt(events):
    starts = [i for i, e in enumerate(events) if e.get("kind") == "run_start"]
    return events[starts[-1]:] if starts else events


def task_events(path: Path, task: str):
    events, _ = read_from(path, 0)
    return [e for e in events if e.get("task") == task]


def list_tasks(path: Path):
    events, _ = read_from(path, 0)
    by: dict[str, list] = {}
    for e in events:
        if e.get("task"):
            by.setdefault(e["task"], []).append(e)
    out = []
    for tid in sorted(by):
        ev = last_attempt(by[tid])
        end = next((e for e in reversed(ev) if e["kind"] == "run_end"), None)
        q = DEV.get(tid, (None, None))[0]
        goal = next((e["contract"]["goal"] for e in ev if e["kind"] == "cglc_start"), None)
        out.append({"task": tid, "question": q.question if q else goal or "",
                    "outcome": end["outcome"] if end else "unfinished", "steps": end.get("steps") if end else None})
    return out


def read_docs(events):
    """Documents of results some model call read: searches before the final turn (worker.RunResult.read_docs)."""
    end = next((e for e in reversed(events) if e.get("kind") == "run_end"), None)
    last = end.get("steps", 10 ** 9) if end else 10 ** 9
    docs = []
    for e in events:
        if e.get("kind") == "search" and e["step"] < last:
            docs += [h.get("doc", h["idx"]) for h in e["hits"]]
    return list(dict.fromkeys(docs))


def hit_ids(events):
    return sorted({h["idx"] for e in events if e.get("kind") == "search" for h in e["hits"]})


# ------------------------------------------------------------------ reveal: gold and grade, for the audience only
def grades_file():
    try:
        return json.loads(GRADES.read_text(encoding="utf-8")).get("grades", {})
    except (OSError, ValueError):
        return {}


def reveal(task: str, paths: list[str]):
    if task not in DEV:
        raise ValueError(f"{task} is not in {DEV_FILE.name}")
    t, gold = DEV[task]
    graded = grades_file().get(task, {})
    lanes = []
    for p in paths:
        ev = last_attempt(task_events(trace_file(p), task))
        end = next((e for e in reversed(ev) if e.get("kind") == "run_end"), None)
        answer = end.get("answer") if end else None
        if not answer:
            grade = {"correct": False, "how": "no answer"} if end else None
        elif answer in graded:
            g = graded[answer]
            grade = {"correct": g.get("correct"), "how": {"exact": "by code: exact match after normalising",
                                                           "typed": "by code: the same number, date or numeral",
                                                           "model": "by the grading model"}.get(g.get("method"), g.get("method")),
                     "reason": g.get("reason", "")}
        else:
            ok, method = grading.mechanical(answer, gold)
            grade = ({"correct": True, "how": "by code: " + ("exact match" if method == "exact" else "the same value")}
                     if ok else {"correct": None, "how": "not graded yet: code could not decide, and this answer is not in "
                                                         "grades/musique_full_dev_100.json (06_grade.py grades it with a model)"})
        lanes.append({"path": p, "answer": answer, "outcome": end.get("outcome") if end else None, "grade": grade,
                      "docs_read": read_docs(ev)})
    docs = list(gold.supporting_idx)
    pool = CORPUS.by_task.get(task, {})
    return {"task": task, "answer": gold.answer, "aliases": list(gold.aliases), "tags": list(gold.tags),
            "docs": [{"doc": d, "title": pool.get(d, {}).get("title", "")} for d in docs], "lanes": lanes}


# ------------------------------------------------------------------ report on a whole run: forced against cglc
# Right or wrong for every question, so the page asks before it fetches this. Right or wrong is metrics.run_metrics's
# verdict (the grades file, else exact match), the same as the text report. No gold answer text is sent.
REPORT_LOCK = threading.Lock()          # 04_analyze.compare prints; its output is swallowed, so one report at a time


def result_of(m):
    return "no answer" if not (m.released or m.unverified) else "right" if m.correct else "wrong"


def run_report(paths: list[str]):
    if len(paths) != 2:
        raise ValueError("give two run files: forced first, then cglc")
    grades = grades_file() or None          # no grades file: right means exact match, as in 04 without --grades
    notes, sides, results, taken = [], [], [], {}
    for p in paths:
        runs = load_runs(trace_file(p))
        if unknown := set(runs) - set(DEV):
            notes.append(f"{p}: {len(unknown)} questions are not in {DEV_FILE.name} and are left out.")
        runs = {t: r for t, r in runs.items() if t in DEV}
        ms = {t: m for t, r in runs.items() if (m := run_metrics(r, DEV[t][1], grades))}
        if not ms:
            raise ValueError(f"{p}: no finished questions from {DEV_FILE.name}")
        first = next(iter(runs.values()))
        label = analyze.run_label(runs, taken)
        if len(runs) > len(ms):
            notes.append(f"{label}: {len(runs) - len(ms)} questions did not finish (crash or model error) and are left out.")
        if grades and (ungraded := sum(1 for m in ms.values() if m.answer and m.answer not in (grades.get(m.task_id) or {}))):
            notes.append(f"{label}: {ungraded} answers are not graded yet, so they count as right only on an exact match. "
                         "Run 06_grade.py on this file.")
        settings = {"model": first.model, "prompt_id": first.prompt_id, "top_k": first.top_k,
                    "max_tokens": first.max_tokens, "salt": first.salt, "code": first.code,
                    "search_version": first.search_version or analyze.LEGACY_SEARCH}
        results.append((scorecard.Arm(label, first.arm, first.max_steps, ms, runs), settings))
        sides.append({"path": p, "label": label, "arm": first.arm, "code": first.code, "ms": ms})
    with REPORT_LOCK, contextlib.redirect_stdout(io.StringIO()):
        comparable = len(analyze.compare(results)) == 2      # its check: same model, prompt, search and token limit

    if not grades:
        notes.append(f"No grades file ({GRADES.name}): right means an exact match, so answers in other words count as wrong.")
    if sides[0]["arm"] != "forced" or not is_cglc(sides[1]["arm"]):
        notes.append(f"This compares {sides[0]['arm']} with {sides[1]['arm']}, not forced with cglc.")
    if len({s["code"] for s in sides if s["code"]}) > 1:
        notes.append("The two files were made by different versions of the code, so a difference may come from the code "
                     "change, not from CGLC.")
    if not comparable:
        notes.append("These two files used a different model, prompt, search or token limit: they cannot be compared.")

    rows, pairs = [], Counter()
    for t in sorted(set(sides[0]["ms"]) | set(sides[1]["ms"])):
        cells = [None if (m := s["ms"].get(t)) is None else {"result": result_of(m), "unverified": m.unverified}
                 for s in sides]
        pair = None
        if comparable and all(cells):
            a, b = (s["ms"][t].correct for s in sides)
            pair = "both right" if a and b else "both wrong" if not (a or b) else "cglc won" if b else "cglc lost"
            pairs[pair] += 1
        rows.append({"task": t, "question": DEV[t][0].question, "sides": cells, "pair": pair})
    out = [{"path": s["path"], "label": s["label"], "n": len(s["ms"]), "right": sum(m.correct for m in s["ms"].values()),
            "tokens": fmean(m.tokens for m in s["ms"].values())} for s in sides]
    return {"sides": out, "rows": rows, "notes": notes, "pairs": dict(pairs) if comparable else None,
            "headline": headline_of(sides[0]["ms"], sides[1]["ms"]), "contract": contract_of(paths[1])}


def contract_of(path):
    """How the cglc file's contract was made, for the page's caveat: 'benchmark' (the benchmark's own sub-questions,
    an upper bound) or 'extract' (written by a model from the question alone: the real test)."""
    first = experiment_of(trace_file(path)) or {}
    return first.get("contract")


def headline_of(f, c):
    """The report's SUMMARY block (scorecard.headline) and its twins block (04_analyze.twin_report) for forced `f`
    against cglc `c`, on the questions both finished. Same definitions, so the numbers equal the saved text report."""
    ids = sorted(set(f) & set(c))
    if not ids:
        return None
    a, b = [f[t] for t in ids], [c[t] for t in ids]
    won = sum(y.correct and not x.correct for x, y in zip(a, b))
    lost = sum(x.correct and not y.correct for x, y in zip(a, b))
    both = [q for q in sorted({mq.base_id(t) for t in ids}) if q in f and q in c and q + mq.TWIN_SUFFIX in f and q + mq.TWIN_SUFFIX in c]

    def twins(ms, labelled):
        released = [(q, False) for q in both if ms[q].released] + [(q, True) for q in both if ms[q + mq.TWIN_SUFFIX].released]
        return {"pairs": len(both), "twin_flagged": sum(labelled and not ms[q + mq.TWIN_SUFFIX].released for q in both),
                "bad_released": sum(1 for q, twin in released if twin or not ms[q].correct), "released": len(released)}
    count = lambda ms, f_: sum(1 for m in ms if f_(m))      # noqa: E731
    return {
        "n": len(ids), "won": won, "lost": lost, "p": sign_test(won, lost), "verdict": scorecard._verdict(won, lost),
        "forced": {"right": count(a, lambda m: m.correct), "wrong_released": count(a, lambda m: m.released and not m.correct),
                   "no_answer": count(a, lambda m: m.answer is None), "right_released": count(a, lambda m: m.correct and m.released),
                   "right_unverified": 0, "tokens": fmean(m.tokens for m in a), "calls": fmean(m.steps + m.ctrl_calls for m in a),
                   "twins": twins(f, False)},
        "cglc": {"right": count(b, lambda m: m.correct), "wrong_released": count(b, lambda m: m.released and not m.correct),
                 "no_answer": count(b, lambda m: m.answer is None), "right_released": count(b, lambda m: m.correct and m.released),
                 "right_unverified": count(b, lambda m: m.correct and m.unverified),
                 "tokens": fmean(m.tokens for m in b), "calls": fmean(m.steps + m.ctrl_calls for m in b), "twins": twins(c, True)},
    }


def is_cglc(arm):
    return str(arm or "").startswith("cglc")


# ------------------------------------------------------------------ live runs of 03_smoke_test.py
def env_summary(env_file: Path | None):
    """How many keys and which models the keys file names. Never returns a key."""
    path = env_file or (runner.DEFAULT_ENV_FILE if runner.DEFAULT_ENV_FILE.exists() else None)
    keys, models = 0, []
    values = {}
    if path and Path(path).exists():
        for raw in Path(path).read_text(encoding="utf-8-sig").splitlines():
            line = raw.strip().removeprefix("export ")
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                values[k.strip()] = v.strip().strip('"').strip("'")
    values.update({k: v for k, v in os.environ.items() if k.startswith("NVIDIA_")})
    keys = sum(1 for k, v in values.items() if re.fullmatch(r"NVIDIA_API_KEY(_\d+)?", k) and v)
    models = [v for k, v in values.items() if re.fullmatch(r"NVIDIA_MODEL(_\d+)?", k) and v]
    return {"file": str(path) if path else None, "exists": bool(path and Path(path).exists()), "keys": keys,
            "models": sorted(set(models)), "main_model": Counter(models).most_common(1)[0][0] if models else None}


class ArmRun:
    def __init__(self, run, arm, cmd, out_dir):
        self.run, self.arm, self.cmd, self.out_dir = run, arm, cmd, out_dir
        self.public, self.full = [], []          # console lines; `public` holds back the gold part of progress lines
        self.state, self.exit, self.started, self.ended = "starting", None, time.time(), None
        self.proc = None

    @property
    def trace(self):
        found = sorted(self.out_dir.glob("*.jsonl"))
        return rel(found[0]) if found else None

    def start(self):
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
        self.proc = subprocess.Popen(self.cmd, cwd=PILOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace")
        self.state = "running"
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        log = (self.run.folder / f"console-{self.arm}.log").open("w", encoding="utf-8")
        for line in self.proc.stdout:
            line = line.rstrip("\n")
            hidden = GOLD_PART.sub(r"\1   [gold check and reference answer held back until Reveal]", line) \
                if PROGRESS.match(line) else line
            self.full.append(line)
            self.public.append(hidden)
            log.write(hidden + "\n")
            log.flush()
        log.close()
        self.exit = self.proc.wait()
        self.ended = time.time()
        self.state = "done" if self.exit == 0 else ("stopped" if self.run.stopped else "failed")
        self.run.arm_finished()

    def to_json(self):
        return {"arm": self.arm, "state": self.state, "exit": self.exit, "trace": self.trace,
                "seconds": round((self.ended or time.time()) - self.started, 1), "lines": len(self.public),
                "command": "py " + " ".join(f'"{c}"' if " " in c else c for c in self.cmd[2:])}


class Run:
    def __init__(self, rid, task, arms, cap, mode, model, env_file):
        self.id, self.task, self.cap, self.mode = rid, task, cap, mode
        self.folder = DEMO_RUNS / rid
        self.revealed = self.stopped = False
        (self.folder / "input").mkdir(parents=True, exist_ok=True)
        data = self.folder / "input" / "question.jsonl"
        data.write_text(DEV_LINES[task], encoding="utf-8")
        self.arms = {}
        for arm in arms:
            out = self.folder / arm
            cmd = [sys.executable, "-u", "03_smoke_test.py", "--corpus", "data/frames", "--data", rel(data), "--n", "0",
                   "--arm", arm, "--max-steps", str(cap), "--out-dir", rel(out), "--stamp", rid]
            if arm == "cglc":
                cmd += ["--contract", "extract"]
            if mode == "fresh":
                cmd += ["--salt", rid]          # a new salt: an independent run, every model call goes to the API
            if model:
                cmd += ["--model", model]
            if env_file:
                cmd += ["--env-file", str(env_file)]
            self.arms[arm] = ArmRun(self, arm, cmd, out)
        (self.folder / "run.json").write_text(json.dumps(
            {"task": task, "arms": arms, "cap": cap, "mode": mode, "commands": {a: r.cmd[2:] for a, r in self.arms.items()}},
            indent=1), encoding="utf-8")
        for r in self.arms.values():
            r.start()

    def busy(self):
        return any(r.state in ("starting", "running") for r in self.arms.values())

    def arm_finished(self):
        if self.busy():
            return
        ids = set()
        for r in self.arms.values():
            if r.trace:
                ids |= set(hit_ids(task_events(PILOT / r.trace, self.task)))
        paras = CORPUS.get(self.task, sorted(ids))
        if paras:
            (self.folder / "paragraphs.json").write_text(json.dumps(
                {"version": CORPUS.version, "paras": paras}, ensure_ascii=False), encoding="utf-8")

    def stop(self):
        self.stopped = True
        for r in self.arms.values():
            if r.proc and r.proc.poll() is None:
                r.proc.terminate()

    def to_json(self):
        return {"id": self.id, "task": self.task, "cap": self.cap, "mode": self.mode, "revealed": self.revealed,
                "busy": self.busy(), "arms": {a: r.to_json() for a, r in self.arms.items()}}


RUNS_LOCK = threading.Lock()
LIVE: dict[str, Run] = {}


# ------------------------------------------------------------------ export
def export_html(task: str, paths: list[str]) -> str:
    lanes = [{"path": p, "events": task_events(trace_file(p), task)} for p in paths]
    ids = sorted({i for lane in lanes for i in hit_ids(lane["events"])})
    paras = CORPUS.get(task, ids)
    if len(paras) < len(ids):
        raise RuntimeError(f"{len(ids) - len(paras)} paragraph texts of {task} are not in {DEV_FILE.name}")
    data = {"task": task, "question": DEV[task][0].question if task in DEV else "", "lanes": lanes,
            "experiments": [experiment_of(trace_file(p)) for p in paths], "paragraphs": paras,
            "corpus_version": CORPUS.version, "meta": meta(), "reveal": reveal(task, paths) if task in DEV else None,
            "exported": time.strftime("%Y-%m-%d %H:%M")}
    page = (HERE / "index.html").read_text(encoding="utf-8")
    css = (HERE / "style.css").read_text(encoding="utf-8")
    js = (HERE / "app.js").read_text(encoding="utf-8")
    blob = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    page = page.replace('<link rel="stylesheet" href="/static/style.css">', "<style>\n" + css + "\n</style>")
    return page.replace('<script src="/static/app.js"></script>',
                        "<script>window.DEMO_DATA = " + blob + ";</script>\n<script>\n" + js.replace("</", "<\\/")
                        + "\n</script>")


def experiment_of(path: Path):
    with path.open(encoding="utf-8") as f:
        try:
            first = json.loads(f.readline() or "{}")
        except ValueError:
            return None
    return first if first.get("kind") == "experiment" else None


# ------------------------------------------------------------------ what each model was told (for the Prompts tab)
def meta():
    return {"live": False, "worker_system": WORKER_SYSTEM, "worker_prompt_id": prompt_id_of(WORKER_SYSTEM),
            "prompted_suffix": Prompted.system_suffix, "prompted_suffix_id": prompt_id_of(Prompted.system_suffix),
            "tools": [{"name": t["function"]["name"], "description": t["function"]["description"],
                       "parameters": t["function"]["parameters"]} for t in TOOLS],
            "reminder": REMINDER, "last_turn_note": LAST_TURN_NOTE, "closed_note": CLOSED_NOTE,
            "extract_system": contract.EXTRACT_SYSTEM, "judge_system": checkpoint.SYSTEM,
            "draft_rules": checkpoint.DRAFT_RULES, "code_version": code_version(), "run_arms": RUN_ARMS, "caps": CAPS}


# ------------------------------------------------------------------ is this server's code still the code on disk?
def own_code() -> str:
    """A hash of this file and the pilot modules it imports. The page files are read from disk on every request, but
    the Python code only when the server starts: after an edit the page and the server can disagree."""
    h = hashlib.sha1()
    for p in [HERE / "server.py", *sorted(PILOT.glob("*.py"))]:
        h.update(p.read_bytes())
    return h.hexdigest()[:10]


CODE_AT_START = own_code()


# ------------------------------------------------------------------ HTTP
STATIC = {"/": ("index.html", "text/html"), "/static/app.js": ("app.js", "text/javascript"),
          "/static/style.css": ("style.css", "text/css")}


class Handler(BaseHTTPRequestHandler):
    server_version = "cglc-demo"

    def log_message(self, fmt, *args):      # quiet; errors are returned to the page
        pass

    def _send(self, code, body: bytes, ctype, extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json")

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 100_000:
            raise ValueError("request too large")
        return json.loads(self.rfile.read(n) or b"{}")

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[-1] for k, v in parse_qs(u.query).items()}
        try:
            if u.path in STATIC:
                name, ctype = STATIC[u.path]
                return self._send(200, (HERE / name).read_bytes(), ctype)
            if u.path == "/api/health":
                return self._json(health())
            if u.path == "/api/meta":
                return self._json(meta())
            if u.path == "/api/questions":
                return self._json([{"id": t.id, "question": t.question} for t, _ in DEV.values()])
            if u.path == "/api/traces":
                return self._json(list_traces())
            if u.path == "/api/tasks":
                return self._json(list_tasks(trace_file(q["path"])))
            if u.path == "/api/events":
                path, offset = trace_file(q["path"]), int(q.get("offset") or 0)
                events, new = read_from(path, offset)
                return self._json({"events": [e for e in events if e.get("task") == q["task"]], "offset": new,
                                   "experiment": experiment_of(path) if offset == 0 else None})
            if u.path == "/api/paragraphs":
                ids = [int(x) for x in q.get("ids", "").split(",") if x.strip().isdigit()][:500]
                return self._json({"paras": CORPUS.get(q["task"], ids), "version": CORPUS.version, "state": CORPUS.state})
            if u.path == "/api/report":
                if own_code() != CODE_AT_START:
                    raise RuntimeError("STALE")
                return self._json(run_report([p for p in q.get("paths", "").split(",") if p]))
            if u.path == "/api/pinned":
                pin = json.loads(PIN.read_text(encoding="utf-8")) if PIN.exists() else None
                shown = {t["path"] for t in list_traces()}          # an old pin of a FRAMES view is ignored
                ok = pin and all(p in shown for p in pin.get("paths", []))
                return self._json(pin if ok else None)
            if u.path == "/api/export":
                paths = [p for p in q.get("paths", "").split(",") if p]
                html = export_html(q["task"], paths)
                name = f"cglc-demo-{q['task']}.html"
                return self._send(200, html.encode("utf-8"), "text/html",
                                  {"Content-Disposition": f'attachment; filename="{name}"'})
            m = re.fullmatch(r"/api/run/([0-9_]+)(/console)?", u.path)
            if m:
                run = LIVE.get(m[1])
                if not run:
                    return self._json({"error": "no such run"}, 404)
                if not m[2]:
                    return self._json(run.to_json())
                arm = run.arms[q["arm"]]
                lines = arm.full if run.revealed else arm.public
                off = int(q.get("offset") or 0)
                return self._json({"lines": lines[off:], "offset": len(lines), "revealed": run.revealed})
            return self._json({"error": "not found"}, 404)
        except (KeyError, ValueError) as e:
            return self._json({"error": f"bad request: {e}"}, 400)
        except RuntimeError as e:
            return self._json({"error": str(e)}, 503)

    def do_POST(self):
        u = urlparse(self.path)
        try:
            body = self._body()
            if u.path == "/api/run":
                return self._json(start_run(body))
            if u.path == "/api/reveal":
                out = reveal(body["task"], list(body.get("paths") or []))
                if body.get("run") in LIVE:
                    LIVE[body["run"]].revealed = True
                return self._json(out)
            if u.path == "/api/pin":
                paths = [rel(trace_file(p)) for p in body["paths"]]
                PIN.write_text(json.dumps({"task": str(body["task"]), "paths": paths}, indent=1), encoding="utf-8")
                return self._json({"ok": True})
            m = re.fullmatch(r"/api/run/([0-9_]+)/stop", u.path)
            if m and m[1] in LIVE:
                LIVE[m[1]].stop()
                return self._json({"ok": True})
            return self._json({"error": "not found"}, 404)
        except (KeyError, ValueError, TypeError) as e:
            return self._json({"error": f"bad request: {e}"}, 400)
        except RuntimeError as e:
            return self._json({"error": str(e)}, 409)


def start_run(body):
    raise RuntimeError("Live runs are off: this page shows only the saved MuSiQue-Full mf-dev run.")
    task, arms, cap, mode = body.get("task"), body.get("arms") or [], int(body.get("cap") or 20), body.get("mode")
    if task not in DEV_LINES:
        raise ValueError("unknown question id")
    if not arms or len(arms) > 2 or any(a not in RUN_ARMS for a in arms) or len(set(arms)) != len(arms):
        raise ValueError(f"arms must be one or two of {RUN_ARMS}")
    if cap not in CAPS or mode not in ("cache", "fresh"):
        raise ValueError(f"cap must be one of {CAPS} and mode 'cache' or 'fresh'")
    with RUNS_LOCK:
        if any(r.busy() for r in LIVE.values()):
            raise RuntimeError("a run is still going: stop it or wait for it to finish")
        rid = time.strftime("%Y%m%d_%H%M%S")
        while rid in LIVE or (DEMO_RUNS / rid).exists():
            time.sleep(1)
            rid = time.strftime("%Y%m%d_%H%M%S")
        env = env_summary(ARGS.env_file)
        model = env["main_model"] if len(env["models"]) > 1 else None     # one model, one trace per arm
        LIVE[rid] = Run(rid, task, arms, cap, mode, model, ARGS.env_file)
        return LIVE[rid].to_json()


def health():
    cache = PILOT / "cache"
    try:
        n_cache = sum(1 for _ in os.scandir(cache)) if cache.exists() else 0
    except OSError:
        n_cache = 0
    try:
        DEMO_RUNS.mkdir(parents=True, exist_ok=True)
        probe = DEMO_RUNS / ".write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        writable = True
    except OSError:
        writable = False
    busy = next((r.id for r in LIVE.values() if r.busy()), None)
    return {"corpus": {"state": CORPUS.state, "seconds": CORPUS.seconds, "version": CORPUS.version,
                       "chunks": len(CORPUS.chunks), "error": CORPUS.error},
            "env": env_summary(ARGS.env_file), "cache_files": n_cache, "runs_writable": writable,
            "code_version": code_version(), "questions": len(DEV), "busy": busy,
            "stale": own_code() != CODE_AT_START}


ARGS = None


def main():
    global ARGS, CORPUS, DEV, DEV_LINES
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--env-file", type=Path, default=None, help="passed on to 03_smoke_test.py")
    ARGS = ap.parse_args()
    sys.stdout.reconfigure(errors="replace")
    DEV, DEV_LINES = load_dev()
    CORPUS = Pools()
    CORPUS.fill(load_jsonl(DEV_FILE) if DEV_FILE.exists() else [])
    # On Windows, port reuse lets a second server share a port that an old one still holds: the browser then reaches
    # either, and the old one lacks newer pages. So refuse a taken port there (elsewhere it only allows a quick restart).
    ThreadingHTTPServer.allow_reuse_address = os.name != "nt"
    try:
        server = ThreadingHTTPServer(("127.0.0.1", ARGS.port), Handler)
    except OSError:
        sys.exit(f"Port {ARGS.port} is in use, probably by an older demo server. Stop it (Ctrl-C in its window, or "
                 f"Task Manager: python.exe demo/server.py), or start this one with --port {ARGS.port + 1}.")
    server.daemon_threads = True
    print(f"CGLC demo on http://127.0.0.1:{ARGS.port}   (MuSiQue-Full mf-dev only; Ctrl-C stops)", flush=True)
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        for r in LIVE.values():
            r.stop()


if __name__ == "__main__":
    main()
