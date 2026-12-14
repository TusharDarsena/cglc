"""Step 7: run one experiment stage: every arm on the same questions with the same settings, then grade and report.

  py 07_experiment.py all    f-main      run, grade and report: the usual command
  py 07_experiment.py list               the stages and what each is for
  py 07_experiment.py plan   m-extract   print the commands of a stage; runs nothing
  py 07_experiment.py run    m-extract   run the arms (resumable: finished arms are skipped)
  py 07_experiment.py grade  f-main      grade the answers with the model grader (FRAMES and MuSiQue; needs a model)
  py 07_experiment.py report f-main      paired comparison and scorecard (no model calls)
  py 07_experiment.py freeze m-extract   record the dev settings for the test run (f-main -> f-test)
  py 07_experiment.py run    m-test      the frozen test run (refused unless the settings match)

Options: --tier core|full (default core: `forced` and `cglc`; full adds `prompted`, `closed` and the sweeps),
--only ARM,ARM (`report` still adds the reference arm), --n N (default: all questions), --redo, --keep-going,
--rpm N (per key, default 50), --concurrency N (questions in flight per key),
--scratch (write to runs/<dataset>-scratch/ so a trial run such as --n 8 never mixes with a real one).
Any other option goes to the script the command calls: 03_smoke_test.py (run, freeze), 06_grade.py (grade),
04_analyze.py (report).

Why: with one hand-typed command per arm, arms can differ in cap, contract or question list without anyone
noticing. A stage fixes all of it, and traces go to runs/<dataset>/ so a stopped stage resumes where it stopped.

Stages: m-* is MuSiQue, f-* is FRAMES. m-bench gives the worker the benchmark's own sub-questions, so read it as
an upper bound, not a realistic result.
"""
from __future__ import annotations

import argparse
import glob
import json
import math
import subprocess
import sys
import time
from dataclasses import dataclass, field, replace
from pathlib import Path

HERE = Path(__file__).resolve().parent


# ------------------------------------------------------------------ datasets
@dataclass(frozen=True)
class Dataset:
    name: str                  # folder under runs/
    data: str                  # the questions
    corpus: str | None         # FRAMES: the folder `frames.py prepare` wrote
    cap: int                   # the turn cap every arm of a stage runs at
    stamp: str
    make: str                  # how to create `data` if it is missing
    test: bool = False


DATASETS = {d.name: d for d in (
    Dataset("musique-dev", "data/musique_dev_100.jsonl", None, 16, "mdev", "py 01_make_sample.py"),
    Dataset("musique-test", "data/musique_test_300.jsonl", None, 16, "mtest",
            "py 01_make_sample.py --split test --final --per-hop 100 100 100", test=True),
    # MuSiQue-Full twin suite (plan musique-full-contracts.md): 100 pairs = 200 rows. The cap is set by the forced-only
    # budget pilot (plan section 7, step 8) before any CGLC run, then frozen.
    # Cap 24 from the pilot of 2026-12-14 (runs/mf-pilot, 20 pairs): forced ran out of turns on 4 of 20 answerable rows
    # at 20 and 2 of 19 at 24 (rule: the smallest cap with at most about 15%).
    Dataset("musique-full-dev", "data/musique_full_dev_100.jsonl", None, 24, "mfdev",
            "py 01_make_sample.py --full ../musique_full_v1.0_dev.jsonl"),
    # Pairs whose items name something the question hides or use part of a gold answer: run apart (hand check 2026-12-14).
    Dataset("musique-full-flagged", "data/musique_full_dev_flagged.jsonl", None, 24, "mfflag",
            "py 01_make_sample.py --full ../musique_full_v1.0_dev.jsonl"),
    Dataset("musique-full-test", "data/musique_full_test_all.jsonl", None, 24, "mftest",
            "py 01_make_sample.py --full ../musique_full_v1.0_dev.jsonl --split test --final --n 10000 "
            "--out data/musique_full_test_all.jsonl", test=True),
    Dataset("frames-dev", "data/frames/frames_dev_100.jsonl", "data/frames", 20, "fdev", "py frames.py prepare"),
    Dataset("frames-test", "data/frames/frames_test.jsonl", "data/frames", 20, "ftest",
            "py frames.py prepare --final", test=True),
)}


# ------------------------------------------------------------------ one run
@dataclass(frozen=True)
class Spec:
    arm: str
    cap: int
    contract: str | None = None          # cglc arms: benchmark | extract | benchmark-vague | benchmark-extra | benchmark-missing
    hide: int = 0                        # FRAMES: gold articles removed from the search
    opts: tuple[str, ...] = ()           # --cglc-opt KEY=VALUE
    salt: str = "0"
    tier: str = "core"                   # core = doc 11.1 comparators, the controller and the named ablations; full = the rest
    ref: bool = False                    # the reference the others are compared with (forced at the main cap)

    @property
    def tag(self) -> str:
        parts = [self.contract or "", "+".join(self.opts), f"salt{self.salt}" if self.salt != "0" else ""]
        return "-".join(p for p in parts if p)

    def label(self, ds: Dataset) -> str:
        """The trace file's label: the same text 03_smoke_test.py builds from the same flags."""
        return (f"{'frames-' if ds.corpus else ''}{self.arm}{self.cap}{f'-hide{self.hide}' if self.hide else ''}"
                f"{'-' + self.tag if self.tag else ''}")

    def command(self, ds: Dataset, n: int, extra: list[str]) -> list[str]:
        if self.arm == "postcheck":          # computed from the stage's forced trace (08_postcheck.py), no worker runs
            # The traces it reads are made earlier in the same stage; `plan` shows a placeholder until they exist.
            forced = Spec("forced", self.cap, salt=self.salt).traces(ds) or ["<the stage's forced trace>"]
            c = [sys.executable, str(HERE / "08_postcheck.py"), "--trace", forced[-1], "--data", ds.data,
                 "--tag", self.tag]
            if self.contract != "benchmark":
                cglc = Spec("cglc", self.cap, self.contract, salt=self.salt).traces(ds) or [f"<the cglc-{self.contract} trace>"]
                c += ["--contracts-from", cglc[-1]]
            return c + extra
        c = [sys.executable, str(HERE / "03_smoke_test.py"), "--arm", self.arm, "--max-steps", str(self.cap),
             "--n", str(n), "--data", ds.data, "--out-dir", f"runs/{ds.name}", "--stamp", ds.stamp]
        if ds.corpus:
            c += ["--corpus", ds.corpus]
        if self.contract:
            c += ["--contract", self.contract]
        for o in self.opts:
            c += ["--cglc-opt", o]
        if self.hide:
            c += ["--hide-gold", str(self.hide)]
        if self.tag:
            c += ["--tag", self.tag]
        if self.salt != "0":
            c += ["--salt", self.salt]
        return c + extra

    def traces(self, ds: Dataset) -> list[str]:
        return sorted(glob.glob(str(HERE / "runs" / ds.name / f"{self.label(ds)}_*_{ds.stamp}.jsonl")))


# ------------------------------------------------------------------ the stages
# One setting at a time around the full controller (doc 14.7). Each entry is the --cglc-opt list of one run.
SWEEP = (
    ("patience=1",), ("patience=3",), ("tau_j=0.3",), ("tau_j=0.7",), ("tau_u=0.2",), ("window=3",),
    ("short=1", "standard=2", "extended=3"), ("short=2", "standard=4", "extended=6"),
    ("tiers=0.3,0.6,0.9",), ("tiers=0.75",), ("max_silence=6",), ("max_silence=12",),
    ("lam_verify=0.15", "lam_redirect=0.15", "lam_gap=0.15", "lam_loop=0.15"),
    ("lam_verify=0.6", "lam_redirect=0.6", "lam_gap=0.6", "lam_loop=0.6"),
    ("lam_budget=0.5",), ("lam_budget=2.0",), ("max_refusals=2",), ("max_refusals=4",),
)


def references(ds: Dataset) -> list[Spec]:
    """Without CGLC: `forced`, the same worker and the same cap, but the last turn offers only submit_answer (`base` returns
    no answer when it runs out of turns, so it is not the fair comparator). `prompted` (a generic "check every fact"
    instruction) and `closed` (no search: the floor, and on FRAMES a memorisation check) are extra, in the full tier."""
    return [Spec("forced", ds.cap, ref=True), Spec("prompted", ds.cap, tier="full"), Spec("closed", ds.cap, tier="full")]


def controllers(ds: Dataset, contract: str) -> list[Spec]:
    """With CGLC."""
    return [Spec("cglc", ds.cap, contract)]


def sweep(ds: Dataset, contract: str) -> list[Spec]:
    return [Spec("forced", ds.cap, ref=True), Spec("cglc", ds.cap, contract)] + \
           [Spec("cglc", ds.cap, contract, opts=o, tier="full") for o in SWEEP]


def replicates(ds: Dataset, contract: str | None) -> list[Spec]:
    return [Spec("forced", ds.cap, ref=True), Spec("cglc", ds.cap, contract)] + \
           [Spec(a, ds.cap, c, salt=s) for s in ("1", "2") for a, c in (("forced", None), ("cglc", contract))]


def mf_arms(cap: int, salt: str = "0") -> list[Spec]:
    """The MuSiQue-Full arms, in the order they must run: the post-checks read the forced and cglc-extract traces."""
    return [Spec("forced", cap, salt=salt, ref=salt == "0"), Spec("cglc", cap, "benchmark", salt=salt),
            Spec("cglc", cap, "extract", salt=salt), Spec("postcheck", cap, "benchmark", salt=salt),
            Spec("postcheck", cap, "extract", salt=salt)]


def stages() -> dict[str, tuple[Dataset, list[Spec], str]]:
    m, mt, f, ft = (DATASETS[k] for k in ("musique-dev", "musique-test", "frames-dev", "frames-test"))
    mf, mft, mff = DATASETS["musique-full-dev"], DATASETS["musique-full-test"], DATASETS["musique-full-flagged"]
    mmain, fmain = m.cap, f.cap
    return {
        "m-bench": (m, references(m) + controllers(m, "benchmark"),
                    "MuSiQue, benchmark contract: an upper bound (the worker hears the benchmark's sub-questions)"),
        "m-extract": (m, references(m) + controllers(m, "extract"), "MuSiQue, contract written by the model from the question"),
        "m-stress": (m, [Spec("forced", mmain, ref=True), Spec("cglc", mmain, "benchmark")]
                     + [Spec("cglc", mmain, f"benchmark-{d}") for d in ("vague", "extra", "missing")],
                     "MuSiQue, damaged contracts: what a wrong contract costs"),
        "m-sweep": (m, sweep(m, "extract"), "MuSiQue, one setting at a time around the full controller"),
        "m-replicates": (m, replicates(m, "extract"), "MuSiQue, same arms with other salts: the noise floor"),
        "m-test": (mt, [Spec("forced", mmain, ref=True), Spec("cglc", mmain, "extract")],
                   "MuSiQue test sample, once, with the dev settings frozen"),
        "mf-dev": (mf, mf_arms(mf.cap),
                   "MuSiQue-Full twin suite: forced, cglc (benchmark and extracted contract), and the post-check (one "
                   "judge call on forced's final state) with each contract"),
        "mf-replicates": (mf, mf_arms(mf.cap) + [x for s in ("1", "2") for x in mf_arms(mf.cap, s)],
                          "MuSiQue-Full, the same five arms with salts 1 and 2: the noise floor (plan 9.5: 3 salts per arm)"),
        "mf-flagged": (mff, mf_arms(mff.cap), "MuSiQue-Full dev pairs with a flagged item (a hidden entity or part of a gold "
                       "answer), run apart so a leak cannot lift the main result"),
        "mf-test": (mft, mf_arms(mft.cap), "MuSiQue-Full test pairs (clean ones; flagged ones go to their own file), once, with the mf-dev settings frozen"),
        "f-main": (f, references(f) + controllers(f, "extract"), "FRAMES, extracted contract"),
        "f-stress": (f, [Spec(a, fmain, "extract" if a.startswith("cglc") else None, hide=1, ref=a == "forced")
                         for a in ("forced", "cglc")],
                     "FRAMES with one gold article hidden: the answer cannot be found honestly, so a controller should "
                     "not call it verified"),
        "f-sweep": (f, sweep(f, "extract"), "FRAMES, one setting at a time around the full controller"),
        "f-replicates": (f, replicates(f, "extract"), "FRAMES, same arms with other salts: the noise floor"),
        "f-test": (ft, [Spec("forced", fmain, ref=True), Spec("cglc", fmain, "extract")],
                   "FRAMES test set (724 questions), once, with the dev settings frozen"),
    }


# ------------------------------------------------------------------ helpers
def n_questions(ds: Dataset, n: int) -> int:
    path = HERE / ds.data
    total = sum(1 for line in path.open(encoding="utf-8") if line.strip()) if path.exists() else 0
    return min(n, total) if n > 0 else total


def finished(path: str) -> tuple[int, int]:
    """(questions with a clean end, questions whose latest run ended in an error). A last line cut short by a crash is ignored."""
    last = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            if '"run_end"' in line:
                try:
                    e = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if e.get("task"):
                    last[e["task"]] = e.get("outcome")
    return sum(o in ("submitted", "capped", "blocked") for o in last.values()), sum(o == "error" for o in last.values())


def select(specs: list[Spec], tier: str, only: str | None) -> list[Spec]:
    keep = [s for s in specs if tier == "full" or s.tier == "core"]
    if only:
        names = {x.strip() for x in only.split(",") if x.strip()}
        unknown = names - {s.arm for s in specs}
        if unknown:
            sys.exit(f"--only names arms that this stage does not have: {sorted(unknown)}")
        keep = [s for s in keep if s.arm in names]
    if not keep:
        sys.exit("no run matches: " + (f"the arms {only!r} are not in tier {tier!r} of this stage; try --tier full"
                                        if only else "this stage has nothing in that tier"))
    return keep


def need_data(ds: Dataset) -> None:
    if not (HERE / ds.data).exists():
        sys.exit(f"{ds.data} is missing. Make it first:  {ds.make}")


def call(cmd: list[str], keep_going: bool) -> int:
    print("\n$ " + " ".join(f'"{c}"' if " " in c else c for c in cmd[1:]), flush=True)
    code = subprocess.run(cmd, cwd=HERE).returncode
    if code and not keep_going:
        sys.exit(f"stopped: that command exited with {code}. Fix it and run the stage again; finished arms are skipped.")
    return code


def speed(a) -> list[str]:
    """The request-rate flags of a command: each key's rate, and enough questions in flight per key to use it (a model
    call takes several seconds, so one thread uses only a few requests a minute)."""
    return ["--rpm", str(a.rpm), "--concurrency", str(a.concurrency or math.ceil(a.rpm / 3) + 1)]


# ------------------------------------------------------------------ commands
def cmd_list(_a, _extra) -> None:
    for name, (ds, specs, why) in stages().items():
        core = sum(s.tier == "core" for s in specs)
        print(f"  {name:<14}{ds.name:<14}{core:>3} core + {len(specs) - core:>2} full runs   {why}")
    print("\n  turn cap:  " + ";  ".join(f"{d.name} {d.cap}" for d in DATASETS.values() if not d.test) + "   (every arm of a stage runs at it)")


def cmd_plan(a, extra) -> None:
    ds, specs, why = stages()[a.stage]
    print(f"{a.stage}: {why}\n  data {ds.data}  ({n_questions(ds, a.n)} questions)   traces runs/{ds.name}/   stamp {ds.stamp}")
    if not (HERE / ds.data).exists():
        print(f"  MISSING DATA: make it with  {ds.make}")
    if ds.test:
        print(f"  TEST STAGE: refused unless each arm's settings were frozen on dev first (py 07_experiment.py freeze "
              f"{next(k for k, v in TEST_OF.items() if v == a.stage)})")
    for s in select(specs, a.tier, a.only):
        print(f"\n  {s.label(ds)}{'   (reference)' if s.ref else ''}")
        print("    " + " ".join(s.command(ds, n_questions(ds, a.n), [*speed(a), *extra])[1:]))


def cmd_run(a, extra) -> None:
    ds, specs, why = stages()[a.stage]
    need_data(ds)
    n, chosen = n_questions(ds, a.n), select(specs, a.tier, a.only)
    print(f"{a.stage}: {why}\n  {len(chosen)} runs on {n} questions")
    for i, s in enumerate(chosen, 1):
        have, errors = max((finished(t) for t in s.traces(ds)), default=(0, 0))
        if have >= n and not a.redo:
            print(f"\n[{i}/{len(chosen)}] {s.label(ds)}: already complete ({have}/{n}), skipped")
            continue
        print(f"\n[{i}/{len(chosen)}] {s.label(ds)}"
              + (f"  (resuming: {have}/{n} done" + (f", {errors} ended in an error and are tried again" if errors else "") + ")"
                 if have or errors else ""))
        call(s.command(ds, n, [*speed(a), *extra]), a.keep_going)
        have, errors = max((finished(t) for t in s.traces(ds)), default=(0, 0))
        if errors:
            print(f"  WARNING: {errors} question(s) of {s.label(ds)} still end in an error (see the trace). Running the stage "
                  "again tries them again; the report counts them as unfinished.")
    print(f"\ndone. Next:  py 07_experiment.py grade {a.stage}, then  py 07_experiment.py report {a.stage}")


TEST_OF = {"m-extract": "m-test", "f-main": "f-test", "mf-dev": "mf-test"}     # the dev stage whose settings a test stage uses


def cmd_freeze(a, extra) -> None:
    """Record the dev settings of exactly the arms the test stage will run (03 refuses a test run whose settings differ).
    The arms run on dev as usual; answers already in the cache cost nothing."""
    if a.stage not in TEST_OF:
        sys.exit(f"freeze applies to {' or '.join(TEST_OF)}: the dev stage that a test stage follows")
    wanted = {(s.arm, s.cap, s.contract) for s in stages()[TEST_OF[a.stage]][1]}
    ds, specs, why = stages()[a.stage]
    keep = [s for s in specs if (s.arm, s.cap, s.contract) in wanted and not s.opts and s.salt == "0"
            and s.arm != "postcheck"]     # the post-check has no worker settings: it reads the frozen forced run
    print(f"freezing {len(keep)} arms for {TEST_OF[a.stage]}: " + ", ".join(s.label(ds) for s in keep))
    need_data(ds)
    n = n_questions(ds, a.n)
    for s in keep:
        call(s.command(ds, n, [*speed(a), *extra, "--freeze"]), a.keep_going)
    print(f"\nfrozen. Make the test file if it is missing ({DATASETS[stages()[TEST_OF[a.stage]][0].name].make}), "
          f"then:  py 07_experiment.py run {TEST_OF[a.stage]}")


def traces_of(a) -> tuple[Dataset, list[Spec], list[str]]:
    ds, specs, _ = stages()[a.stage]
    chosen = select(specs, a.tier, a.only)
    chosen += [s for s in specs if s.ref and s not in chosen]       # the reference is always in: everything is compared with it
    files, missing = [], []
    for s in sorted(chosen, key=lambda s: not s.ref):         # the reference first: 04_analyze compares everything with it
        found = s.traces(ds)
        (files.extend if found else missing.append)(found if found else s.label(ds))
    if missing:
        print("no trace yet for: " + ", ".join(missing))
    if a.command == "report" and any(s.ref and s.label(ds) in missing for s in chosen):
        sys.exit("the reference arm has no trace yet, so every comparison would be against some other arm: run the stage first")
    return ds, chosen, files


def cmd_grade(a, extra) -> None:
    ds, _, files = traces_of(a)
    if not files:
        sys.exit("nothing to grade: run the stage first")
    call([sys.executable, str(HERE / "06_grade.py"), "--trace", *files, "--data", ds.data, *speed(a), *extra], a.keep_going)


def cmd_all(a, extra) -> None:
    """run, then grade, then report. Stops at the first step that fails. MuSiQue is graded too (decision 2026-12-14):
    exact match calls right answers wrong ("4" vs "four"), and the report prints exact match beside the grade."""
    if extra:
        sys.exit(f"`all` takes no extra options ({' '.join(extra)}); give them to run, grade or report one at a time")
    cmd_run(a, [])
    print("\n--- grading the answers ---", flush=True)
    cmd_grade(a, [])
    print("\n--- report ---", flush=True)
    cmd_report(a, [])


def cmd_report(a, extra) -> None:
    ds, chosen, files = traces_of(a)
    if not files:
        sys.exit("nothing to report: run the stage first")
    grades = HERE / "grades" / f"{Path(ds.data).stem}.json"
    cmd = [sys.executable, str(HERE / "04_analyze.py"), "--trace", *files, "--data", ds.data, "--scorecard", "on", *extra]
    if grades.exists():
        cmd += ["--grades", str(grades)]
    else:
        print(f"note: {grades.name} not found, so answers are scored by exact match only, which calls some right answers "
              f"wrong ('4' vs 'four'; on FRAMES most of them). Run  py 07_experiment.py grade {a.stage}")
    out = subprocess.run(cmd, cwd=HERE, capture_output=True, text=True, encoding="utf-8", errors="replace")
    print(out.stdout)
    if out.stderr.strip():
        print(out.stderr, file=sys.stderr)
    if out.returncode:
        sys.exit(f"04_analyze.py exited with {out.returncode}: no report was saved")
    stamp = time.strftime("%Y%m%d_%H%M%S")
    folder = HERE / "reports"
    folder.mkdir(exist_ok=True)
    (folder / f"{a.stage}{a.suffix}_{stamp}.txt").write_text(out.stdout, encoding="utf-8")
    codes = set()
    for t in files:
        with open(t, encoding="utf-8") as f:
            codes |= {json.loads(line).get("code") for line in f if '"run_start"' in line} - {None}
    manifest = {"stage": a.stage, "made": stamp, "data": ds.data, "tier": a.tier, "only": a.only, "grades": grades.name if grades.exists() else None,
                "runs": [{"label": s.label(ds), "command": " ".join(s.command(ds, n_questions(ds, a.n), [])[1:]),
                          "traces": [Path(t).name for t in s.traces(ds)]} for s in chosen],
                "code_versions": sorted(codes), "analyze": " ".join(cmd[1:])}
    (folder / f"{a.stage}{a.suffix}_{stamp}.manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    print(f"\nsaved reports/{a.stage}{a.suffix}_{stamp}.txt and .manifest.json")
    if len(codes) > 1:
        print(f"NOTE: the traces were made by {len(codes)} versions of the code ({', '.join(sorted(codes))}); "
              "rerun the older arms before comparing them.")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["list", "plan", "run", "grade", "report", "freeze", "all"])
    ap.add_argument("stage", nargs="?", choices=sorted(stages()))
    ap.add_argument("--tier", choices=("core", "full"), default="core")
    ap.add_argument("--only", default=None, metavar="ARM,ARM")
    ap.add_argument("--n", type=int, default=0, help="questions per run; 0 = all in the file")
    ap.add_argument("--redo", action="store_true", help="run an arm again even if its trace is complete")
    ap.add_argument("--keep-going", action="store_true", help="go on to the next arm if one fails")
    ap.add_argument("--rpm", type=int, default=50, help="requests a minute per key")
    ap.add_argument("--concurrency", type=int, default=0, help="questions in flight per key per arm; 0 = enough for the rate")
    ap.add_argument("--cap", type=int, default=0, help="turn cap for every arm, instead of the dataset's own (20 on FRAMES); 0 = the dataset's")
    ap.add_argument("--scratch", action="store_true", help="a trial: traces and reports go to separate '-scratch' folders")
    a, extra = ap.parse_known_args()
    a.suffix = "-scratch" if a.scratch else ""
    if a.scratch:
        for name, d in list(DATASETS.items()):
            DATASETS[name] = replace(d, name=d.name + "-scratch", stamp="scr")
    if a.cap:
        for name, d in list(DATASETS.items()):
            DATASETS[name] = replace(d, cap=a.cap)
    sys.stdout.reconfigure(errors="replace")
    if a.command == "list":
        return cmd_list(a, extra)
    if not a.stage:
        sys.exit(f"`{a.command}` needs a stage; see:  py 07_experiment.py list")
    {"plan": cmd_plan, "run": cmd_run, "grade": cmd_grade, "report": cmd_report, "freeze": cmd_freeze,
     "all": cmd_all}[a.command](a, extra)


if __name__ == "__main__":
    main()
