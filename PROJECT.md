# CGLC project: setup, data, contracts, how to run, results

Checked against the code and the data on 2026-12-14. Design and code map: `CGLC.md`. Reasons and literature: `REASONING.md`. Agent rules: `CLAUDE.MD`.

## 1. Goal

Find out whether CGLC works. This is a test, not a paper. We use existing datasets and do not build one.

Rules that never bend (from `CLAUDE.MD`):
- The worker and the controller never see the gold answer or anything that leaks it: answers, aliases, intermediate answers, `is_supporting`, gold paragraph or article ids.
- One exception: the contract may hold MuSiQue's sub-question texts with every answer removed. The run checks this each time and stops if any sub-question holds an answer string.
- Do not change what the baseline sends to the model (system prompt, tools, message order, `max_tokens`) without asking.

## 2. Setup

- Worker model: `nvidia/nemotron-3.5-super-vl-120b-a12b` (NVIDIA free hosted API).
- Judge model: `<fill in the NVIDIA_MODEL_judge name>`. It does the controller checks, contract writing and the FRAMES grader. `forced` never calls the judge. Thinking is switched off for judge calls.
- Search: BM25 (word matching, no meaning). The worker gets the top 5 results per search. On FRAMES, a query that repeats an earlier one (word overlap 0.5 or more, as the stall signal) gets the best 5 chunks not yet shown in that run instead (`search.FreshSearch`, same for every arm, version tag `+fresh0.5`). FRAMES runs made before 2026-12-14 used the plain top 5 and the old stall rule; `04_analyze` refuses to compare them with later runs, so compare per question with `tools/trace_view.py`.
  - MuSiQue: the question's own 20 paragraphs.
  - FRAMES: all of the corpus (below).
- Turn cap: 16 on MuSiQue, 20 on FRAMES. Every arm of a stage uses the same cap.
- The worker's system prompt is in `worker.py` (MuSiQue) and `frames.py` (FRAMES). Its hash is recorded in each trace.
- Every run writes a trace (`pilot/runs/<dataset>/`) with the code version, settings and every model call. `04_analyze.py` refuses to compare traces made with different settings.

## 3. Arms (what is run)

| Arm | What it is |
|---|---|
| `forced` | The plain worker. On the last turn only `submit_answer` is offered. **This is the "without CGLC" run.** |
| `cglc` | The full controller. **This is the "with CGLC" run.** |
| `base` | The plain worker with no forced last turn. It returns no answer if it runs out of turns, so it is not a fair comparison. Kept for the tests and the report. |
| `prompted` | `forced` plus a generic instruction to check every fact. Tests "can a plain prompt do what the controller does". |
| `closed` | No search at all. The floor, and on FRAMES a check on memorising. |

Stages run `forced` and `cglc`. `--tier full` adds `prompted`, `closed` and the settings sweeps.

Deleted on 2026-12-13: `cglc-lean`, `-gate`, `-nostall`, `-noscore`, `-fixed`, `-noredirect`, `-silent`, `-always`, `budget`, and the settings behind them. Last commit that has them: `0f91b11`. See `CGLC.md` section 7 for what that costs.

## 4. Data

**MuSiQue.** Hard multi-hop questions. Each has 20 paragraphs, gold paragraphs and sub-questions. Dev sample: 100 questions (34 two-hop, 33 three-hop, 33 four-hop) in `pilot/data/musique_dev_100.jsonl`. The test sample (300 questions, `pilot/data/musique_test_300.jsonl`) is not made. Make it once, for the final run only: `py 01_make_sample.py --split test --final --per-hop 100 100 100`. Weakness: small pool, little room to improve (a hypothesis from the early pilot; those traces are gone).

**FRAMES.** 824 questions over Wikipedia, free-form answers.
- Corpus: a frozen snapshot (Hugging Face `khoaguin/frames-wikipedia-2024-09-19`, file hashes pinned in `frames.py`): 2,521 articles, tables kept, cut into 85,974 chunks of about 200 words. Each chunk starts with its article title and section.
- Each question needs 2 to 23 articles (mean 3.25). The notes said 2 to 15. That was the paper's range. The data goes to 23.
- Dev set: 100 questions (38 need 2 articles, 35 need 3, 27 need 4 or more), spread over question types. The test set (724) is not written. Write it only for the final run: `py frames.py prepare --final`.
- Audit flags (flagged, never dropped): 213 questions have an article with a template stub, 170 use years that came from templates, 2 miss an article, 1 has an empty article.
- The answer appears as words in the gold articles for 464 questions, as a number for 36, and not at all for 324 (a calculation or a sentence).
- Answers are free-form, so a model grades them (`06_grade.py`). Exact match calls most right answers wrong.
- Gold is never the contract: article titles often contain the answer.
- Raw question as the search query, top 5 chunks: all gold articles appear for 19 of 100 dev questions. Top 10: 37 of 100. So finding the evidence takes real searching. (An earlier probe said 1 of 12 at top 10. That used different chunking and is not reproduced.)
- Weakness: answers are "as of Aug 2024". The model may know many of them. The `closed` arm checks this and has not been run on the 100 questions.

What a dataset needs (why these two): we can run the worker on a fixed collection; a gold answer scored apart from the controller's own judge; room for both stopping early and wasting effort; checkable facts to build a contract from; a licence, hundreds of questions, affordable calls, a held-out split.

## 5. Contracts

Three sources:
- **Benchmark** (MuSiQue only): its own sub-question texts, answers removed. Upper bound: the worker hears the decomposition and the number of hops, so a win here overstates.
- **Extracted**: one model call on the question text alone. This is the only option on FRAMES, which has no sub-questions.
- **One item**: the whole question. Used when extraction fails.

How extraction works (`contract.py::extract_contract`):
1. At the first turn of a CGLC run, one call. The model sees only the question. It is told to list the facts to establish in order, as short questions, using `#1`, `#2` for earlier items, to mark each item evidence, compute, constraint or given (a fact the question itself states), to use no names or numbers from its own knowledge, and to make the last item the answer.
2. Code refuses a reply if an item has a capitalised word or a number (outside a calculation) that the question does not contain. A plural is tolerated, and so are the spelled-out forms of what the question abbreviates ("WWII" and "World War II", "U.S." and "United States", "90's" and "1990s"; a short table in `contract.py::known_words`).
3. A refused reply gets one retry with the reason. A second failure gives the one-item contract.
4. Replies are cached, so every CGLC arm gets the same contract for a question.

Checked on 40 FRAMES dev questions (2026-12-13):
- 37 got a contract of 2 to 7 items, 3 fell back to one item. Two of the three were plurals ("Katahdins", "Literatures"), fixed since. One ("WWII" against "World War II") still falls back.
- 7 of the 40 had a first reply refused and then accepted.
- 0 of 127 items contained a gold answer.

Known weaknesses:
- The contract is written by the same model that does the work. Nobody has measured contract quality. HALT, which also writes claims from the question alone, matched gold weakly (F1 0.455 on HotpotQA; relayed, not re-checked).
- For a multi-part question the last item may not hold the whole answer. The gate then refuses the combined answer as "not stated in the paragraphs" (frames_0695 ended NOT VERIFIED).
- A hand-written probe of 40 FRAMES contracts found 7 clean. 13 hid a step the question never states, 11 were ambiguous in a way that changes the answer, 10 needed counting or summing. So a hand-written contract is not a clean reference either.

**Status: the FRAMES contract source is not decided.** The first FRAMES dev run used extraction only as a test. An earlier note says the user agreed on 10 Dec that the controller gets a generic contract, and asks to confirm. That was never confirmed. The design document allows extraction only as a separately measured part. On MuSiQue, `m-bench` against `m-extract` measures it. On FRAMES nothing separates the extractor from CGLC.

To read contracts next to the benchmark's sub-questions: `py 03_smoke_test.py --corpus data/frames --n 40 --contracts-only`.

## 6. How to run

Go to the `pilot` folder first.

```
py 07_experiment.py all f-main        run both arms on 100 FRAMES dev questions, grade, report
py 07_experiment.py list              the stages and what each is for
py 07_experiment.py plan f-main       the commands, nothing runs
```

`all` is `run`, then `grade` (FRAMES only), then `report`. Run them one at a time if you want a step's own options (`--diagnose`, `--model`).

Stages (each runs `forced` and `cglc`, so a stage is one comparison):

| Stage | What |
|---|---|
| `m-bench` | MuSiQue, benchmark contract (upper bound) |
| `m-extract` | MuSiQue, extracted contract |
| `m-stress` | MuSiQue, damaged benchmark contracts (vague, extra item, missing step) |
| `m-sweep` | MuSiQue, one setting at a time (full tier) |
| `m-replicates` | MuSiQue, same arms with other salts: the noise floor |
| `m-test` | MuSiQue test sample, once, settings frozen on dev |
| `f-main` | FRAMES, extracted contract |
| `f-stress` | FRAMES with one gold article hidden: a verified answer there is suspect |
| `f-sweep`, `f-replicates`, `f-test` | the same ladder on FRAMES |

Options: `--n 20` fewer questions, `--only cglc` one arm, `--tier full`, `--redo`, `--scratch` (trial run in its own folders), `--keep-going`.

- Resumable. Run the same command again and finished arms are skipped.
- Test sets: first `py 07_experiment.py freeze f-main`, which records the dev settings. A test run is refused unless its settings match.
- Reports go to `pilot/reports/`, grades to `pilot/grades/`.
- One arm by hand: `py 03_smoke_test.py --corpus data/frames --n 10 --arm cglc --contract extract --max-steps 20`.
- Tests: `py -m pytest -q` in `pilot` (256 pass, 1 skipped).

Reading a FRAMES run: `py tools/trace_view.py timeline RUN... --task frames_0090 --text 150` (also `check`, `find`, `rank`, `shown`, `chunk`, `replay` for the repeated-query paging test; details at the top of `tools/trace_view.py`). It shows the chunk text, gold flags, controller verdicts, redirect notes and the BM25 rank of any chunk for every query. Read-only, FRAMES only, caches its index in `pilot/cache/`.

Scripts: `01_make_sample` (MuSiQue sample), `02_check_search` (search behaves as expected), `03_smoke_test` (one arm), `04_analyze` (report, compare arms), `05_sufficiency` (can a model tell if evidence is enough), `06_grade` (grade answers), `07_experiment` (a whole stage).

## 7. Results so far

Only one real run exists. FRAMES dev, 100 questions, one run per arm, 2026-12-14. Not analysed yet.

| | `forced` | `cglc` |
|---|---|---|
| Correct (graded) | 84 | 84 |
| Correct and released as verified | 84 | 69 |
| Wrong and released | 12 | 3 |
| Premature (submitted before all gold was read) | 24 | 16 |
| Gold read | 72 | 77 |
| Tokens per question | 42,883 | 92,719 |
| Controller share of tokens | 0% | 33% |
| Time | 5.1 min | 12.6 min |

Not run for real: any MuSiQue stage since the arms were cut, `f-stress`, the replicates, the sweeps, either test set.
Earlier MuSiQue pilot numbers (cap 8) are in no file any more, so they are unverified. That includes the "forced is a free +10" note.

## 8. Open

- Choose the FRAMES contract source (section 5). Confirm the "generic contract" agreement of 10 Dec.
- Analyse the first FRAMES run, starting with the 100 CGLC decisions and the messages the controller sent.
- Run `closed` on FRAMES dev to see how much the model knows already.
- Not built: judge error rate on labelled item and evidence pairs; contract quality against MuSiQue's sub-questions as a score (the side-by-side print exists); a placebo for "got an extra message"; a REDIRECT-off run.
- Stale pointer: a comment in `pilot/musique.py` (line 31) names `DATASET_SEARCH_NOTES.md` section 3.1. That file and section are gone. Not changed, because editing code changes the code version recorded in traces.
