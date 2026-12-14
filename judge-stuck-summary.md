# Why CGLC rows run to the turn cap: summary (2026-12-15)

Start here in a new chat. Plain summary of the problem found, what was checked, and what is open.
One run per arm so far, so nothing here is a finding yet.

## Where the work stands
- Stage `mf-dev` (MuSiQue-Full twin suite, 100 pairs = 200 rows, cap 24), run by the user in their own terminal.
- `runs/musique-full-dev/forced24_..._mfdev.jsonl`: complete, 200 of 200.
- `runs/musique-full-dev/cglc24-benchmark_..._mfdev.jsonl`: stopped at 121 of 200 (user pressed Ctrl-C;
  the traceback text was cut off, so the cause is unconfirmed). Rerunning the same command resumes from cache.
- Still to run: cglc-extract, postcheck-benchmark, postcheck-extract, then grade and report:
  `py 07_experiment.py run mf-dev --only cglc` / `--only postcheck` / `grade mf-dev` / `report mf-dev`.
- The user thought about raising the cap to 40. Advice: keep 24 (reasons below). Not decided by the user yet.

## The symptom
- In the CGLC printout many rows end "blocked, steps 24". Of the 121 finished rows:
  answerable rows at the cap: 17 of 70 (10 of them with the right answer, refused).
  Twins (unanswerable) mostly run to the cap in both arms; that is expected.
- The printout looks worse than it is: rows print as they finish, so slow (capped) rows bunch at the end.

## Why a bigger cap would not help
- In the 17 capped answerable rows, 31 items were still open at the end. For 28 of them the proof
  paragraph had been in a top-5 search result, mostly by turn 2. The judge saw it again and again.
- Twins use the whole cap in both arms, so cap 40 roughly doubles their tokens; forced would also have
  to be rerun at 40; and CGLC's cache is mostly lost (the worker is told "turns left ... of 24").
- Only 1 or 2 rows might have finished with more turns.

## What the judge actually did (rebuilt its input, read its saved reply, all 17 rows)
The code did not override the judge: it reported the items UNSEEN itself, at every check.
Grouped by the first broken step of each chain:

| Cause | Rows | Right answer anyway |
|---|---|---|
| Proof paragraph does not state the fact at all (MuSiQue data flaw) | 7 | 5 |
| Paragraph only implies it, one step of inference | 6 | 4 |
| Real judge miss (paragraph states it plainly) | 1 | 0 |
| Vague item, judge picked a wrong earlier value | 1 | 0 |
| Other (never shown by search; question with many right answers) | 2 | 1 |

Examples:
- Not stated: "what borders Columbia -> Forest Acres": proof is a radio station "licensed to Forest Acres,
  serving the Columbia market". "Pao Sarasin born in Bangkok": paragraph says he died there.
  "Gavin Bradley born in Toronto": "based in Toronto". "Martin of Aragon died in Barcelona": not said.
- Implied: "Andretti won the Phoenix race": "the final career victory for Mario Andretti (1993)".
  "Appleton is in Outagamie County": "from Appleton ... Assembly from Outagamie County".
  "Green Bay is capital of Brown County": "Born in Green Bay ... Brown County Board".
- Judge miss: "Anthology is a compilation ... by Michael Jackson", judged UNSEEN.
- Vague item: "Which entity does #1 (Pima County) contain?": judge said Ajo, gold Tucson.
- Rows repeat a few chains (Richland x3, Andretti x3, Green Bay x2), so there are about 10 distinct cases.

## The three problems, in plain words
1. **MuSiQue data flaw (largest group).** MuSiQue linked each step to a paragraph from a database; often
   the paragraph does not say the fact. The worker answers from its own memory and the grader counts it
   right. CGLC refusing these is correct under its rule (prove it from the documents), but it makes
   CGLC look worse. The suite's leak checks (`outside_facts`, `answer_words`) do not catch this.
2. **No middle state for implied facts (design gap).** The judge has only "a paragraph states it" or
   "nothing found". Same as flaw 3 on FRAMES. Prompt variant H (allow weak support) already failed to
   fix this in `tools/judge_bench.py`, so a prompt change alone will not.
3. **No early stop when nothing is left to read.** The judge marks a relevant-but-unproving paragraph
   UNSEEN instead of PARTIAL, so the controller keeps sending the worker back to search for that item.
   In the Richland row the worker repeated "Forest Acres borders Columbia"; from turn 16 the searches
   returned nothing (whole pool read), and the run still went on to turn 24.

## Proposed next steps (none started; user to choose)
- **A. Check the data.** For every step of every suite pair, ask a model once: "does this proof paragraph
  state this step's answer?" Tag pairs with an unstated step; report results with and without them (like
  the flagged rows). About 3,500 cached calls. Data cleaning, so it may read gold; keep it in `pilot/tools/`
  or `01_make_sample.py`, not in the worker, controller or judge.
- **B. Stop early.** When no new paragraphs come back and the open item cannot be proved, report blocked
  instead of searching until the cap. Saves turns; does not change which answers are right.
  Small change in `cglc.py`/`policy.py` (top-level, so it changes `code_version()`: do it between stages).
- **C. Implied facts.** A weak "implied" status that leads to one VERIFY instead of staying open.
  Design decision for the user; best done after A shows how many cases are really implied.
- Recommended order: A, then B, then C.

## Related open flaws from FRAMES (old run `runs/frames-dev`, code before 2026-12-14; unverified now)
- List / "for each" items can never be SUPPORTED (a quote cannot prove a list is complete).
- The judge's own arithmetic decides compute items; code does not redo it (0246, 0622, 0209).
- Right value held but left PARTIAL for one-step inferences (same as problem 2 above).
- Common root: the gate accepts only one-quote-one-fact proof.

## Which fix reaches which unverified answer (unverified until built and rerun)
Files (run from `pilot`):
- MuSiQue: `runs/musique-full-dev/cglc24-benchmark_nvidia-nemotron-3.5-lightning-30b-a3b_mfdev.jsonl`
  (stopped at 121 of 200), data `data/musique_full_dev_100.jsonl`.
- FRAMES: the user's tables were read in `runs/demo/20261214_114620/cglc`, but that folder holds only
  frames_0291. The 27 cases match `runs/frames-dev/frames-cglc20-extract_nvidia-nemotron-3.5-super-vl-120b-a12b_fdev.jsonl`
  (120B worker, code before 2026-12-14).
MuSiQue, the 17 capped answerable rows:
- 7 not stated: no fix makes them verified (refusing is correct); A only tags them so scoring is fair.
- 6 implied: C would cover them.
- 4 others (judge miss, vague item, search miss, many right answers): need their own fixes.
- B saves turns on all 17 but verifies none.
FRAMES, the 27 NOT VERIFIED answers (old run, old code):
- 5 implied (0326, 0252, 0618, 0459, 0102): C would cover them.
- 8 list items (0090, 0145, 0153, 0268, 0628, 0641, 0680, 0699): need the list fix, not C.
- 4 arithmetic (0246, 0622, 0209, 0077): need code that redoes sums, or mismatch -> VERIFY.
- 7 UNSEEN (0545, 0685, 0690, 0176, 0768, 0781, 0679): cause not checked (search or judge).
- 3 sentence answers (0695, 0785, 0816): not checked.
- FRAMES has no MuSiQue-style data flaw, so A does not apply there.
So C helps about 6 of 17 MuSiQue rows and about 5 of 27 FRAMES answers. When designing C, keep lists and
arithmetic in mind so the new status does not block their fixes later.

## How to reproduce the diagnosis
Scripts in `pilot/tools/` (diagnosis only, read gold, outside `code_version()`):
- `py tools/cap_check.py RUN [DATA]`: counts rows at the cap; for open items, whether the gold paragraph was shown.
- `py tools/judge_look.py RUN DATA TASK_ID [CALL]`: rebuilds one judge packet and prints the saved reply.
- `py tools/stuck_items.py RUN DATA`: for every capped answerable row, open item, gold paragraph text, judge verdict.
They reuse `tools/judge_bench.py` (`build_cases`, `packet_for`) and `tools/decision_audit.py` (`load_gold`,
`load_runs`), and a cache-only `ChatClient(judge_model, api_key='offline-cache-only')`.
Run from `pilot` with `PYTHONIOENCODING=utf-8` (paragraphs hold non-Latin characters).
Data file: `data/musique_full_dev_100.jsonl` (rows hold `task` and `gold`; gold has `sub_questions`
with `paragraph_support_idx`).

## Rules to keep in mind (from CLAUDE.md)
- Compare `forced` vs `cglc`, never `base`. One run per arm is not a finding.
- Do not edit top-level `pilot/*.py` mid-stage (changes `code_version()`).
- Worker, controller and judge never see gold; diagnosis helpers that read gold live in `pilot/tools/`.
- Never print key values (`inspect dataset/env.env`, keys `NVIDIA_API_KEY_1..9`).
