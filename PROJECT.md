

## 1. Setup

- Worker model: `nvidia/nemotron-3.5-super-vl-120b-a12b` (NVIDIA free hosted API).
- Judge model: `<fill in the NVIDIA_MODEL_judge name>`. It does the controller checks, contract writing and the FRAMES grader. `forced` never calls the judge. Thinking is switched off for judge calls.
- Search: BM25 (word matching, no meaning). The worker gets the top 5 results per search. On FRAMES, a query that repeats an earlier one (word overlap 0.5 or more, as the stall signal) gets the best 5 chunks not yet shown in that run instead (`search.FreshSearch`, same for every arm, version tag `+fresh0.5`). FRAMES runs made before 2026-12-14 used the plain top 5 and the old stall rule; `04_analyze` refuses to compare them with later runs, so compare per question with `tools/trace_view.py`.
  - MuSiQue: the question's own 20 paragraphs.
  - FRAMES: all of the corpus (below).
- Turn cap: 16 on MuSiQue, 20 on FRAMES. Every arm of a stage uses the same cap.
- The worker's system prompt is in `worker.py` (MuSiQue) and `frames.py` (FRAMES). Its hash is recorded in each trace.
- Every run writes a trace (`pilot/runs/<dataset>/`) with the code version, settings and every model call. `04_analyze.py` refuses to compare traces made with different settings.

## 2. Arms (what is run)

| Arm | What it is |
|---|---|
| `forced` | The plain worker. On the last turn only `submit_answer` is offered. **This is the "without CGLC" run.** |
| `cglc` | The full controller. **This is the "with CGLC" run.** |
| `base` | The plain worker with no forced last turn. It returns no answer if it runs out of turns, so it is not a fair comparison. Kept for the tests and the report. |
| `prompted` | `forced` plus a generic instruction to check every fact. Tests "can a plain prompt do what the controller does". |
| `closed` | No search at all. The floor, and on FRAMES a check on memorising. |
| `postcheck` | Not a worker run: the `forced` run, then ONE call to CGLC's own judge on its final state, with CGLC's packet, prompt and gate (`08_postcheck.py`). The fair opponent: it asks whether CGLC's mid-run work adds anything beyond one final check by the same bigger model. |

On every arm, a plain-text reply on the forced last turn is read as the answer (decision 2026-12-14; `worker.py`). The request sent to the model is unchanged.

Stages run `forced` and `cglc`. `--tier full` adds `prompted`, `closed` and the settings sweeps.

Deleted on 2026-12-13: `cglc-lean`, `-gate`, `-nostall`, `-noscore`, `-fixed`, `-noredirect`, `-silent`, `-always`, `budget`, and the settings behind them. Last commit that has them: `0f91b11`. See `CGLC.md` section 7 for what that costs.

## 3. Data

**MuSiQue.** Hard multi-hop questions. Each has 20 paragraphs, gold paragraphs and sub-questions. Dev sample: 100 questions (34 two-hop, 33 three-hop, 33 four-hop) in `pilot/data/musique_dev_100.jsonl`. The test sample (300 questions, `pilot/data/musique_test_300.jsonl`) is not made. Make it once, for the final run only: `py 01_make_sample.py --split test --final --per-hop 100 100 100`. Weakness: small pool, little room to improve (a hypothesis from the early pilot; those traces are gone).

**MuSiQue-Full twin suite** (plan `musique-full-contracts.md`). Built from `musique_full_v1.0_dev.jsonl` (project root) by `py 01_make_sample.py --full ../musique_full_v1.0_dev.jsonl`, which writes `pilot/data/musique_full_dev_100.jsonl` (100 pairs = 200 rows), `.audit.json` and `.outside_facts.jsonl` (20 flagged rows for the hand check).
- 3–4 hop pairs only; each pair is the answerable row (`<id>`) and its unanswerable twin (`<id>~u`), split by the shared id.
- Dropped: 32 pairs whose last item is "shares border with", 129 whose twin still shows a missing hop's answer in the top 10 of a perfect query. Kept 1,004 pairs, 282 in dev.
- Each pool: the own 20 plus up to 5 near-misses per hop (BM25 v1 over all 26,326 paragraphs; never gold for that hop in any row, never containing any gold answer of the row). The twin loses near-misses that are gold for a missing hop. Ids renumbered by a seeded hash. Pools are 26–40 paragraphs.
- With perfect hop queries, gold is in the top 5 for 95% of hops on the own 20 and 85% on the built pool.
- Contract: the question; one item per sub-question, triples rewritten by `data/musique_relations.json`; answer form from the last item; no duties, no blockers. Byte-identical for both twins (checked).
- Search: `pool-bm25-v1+nm5+fresh0.5` (FreshSearch, every arm). Tags in `Gold.tags`: `musique-full`, `unanswerable`, `outside_facts`, `answer_words`.
- Flagged pairs (an item names something the question hides, or uses part of a gold answer) run apart: about half the flags were real in a hand check of 20. The dev sample is drawn from the 240 clean dev pairs; the 42 flagged ones are `data/musique_full_dev_flagged.jsonl` (stage `mf-flagged`).
- Cap 24 for every arm (forced-only pilot, `runs/mf-pilot`). The model grader is trusted for MuSiQue (28 of 30 hand-checked grades agreed).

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


Known weaknesses:
- The contract is written by the same model that does the work. Nobody has measured contract quality. HALT, which also writes claims from the question alone, matched gold weakly (F1 0.455 on HotpotQA; relayed, not re-checked).
- For a multi-part question the last item may not hold the whole answer. The gate then refuses the combined answer as "not stated in the paragraphs" (frames_0695 ended NOT VERIFIED).
- A hand-written probe of 40 FRAMES contracts found 7 clean. 13 hid a step the question never states, 11 were ambiguous in a way that changes the answer, 10 needed counting or summing. So a hand-written contract is not a clean reference either.

**Status: the FRAMES contract source is not decided.** The first FRAMES dev run used extraction only as a test. An earlier note says the user agreed on 10 Dec that the controller gets a generic contract, and asks to confirm. That was never confirmed. The design document allows extraction only as a separately measured part. On MuSiQue, `m-bench` against `m-extract` measures it. On FRAMES nothing separates the extractor from CGLC.

To read contracts next to the benchmark's sub-questions: `py 03_smoke_test.py --corpus data/frames --n 40 --contracts-only`.

## 6. How to run

Go to the `pilot` folder first.

Stages (each runs `forced` and `cglc`, so a stage is one comparison):

| Stage | What |
|---|---|
| `m-bench` | MuSiQue, benchmark contract (upper bound) |
| `m-extract` | MuSiQue, extracted contract |
| `m-stress` | MuSiQue, damaged benchmark contracts (vague, extra item, missing step) |
| `m-sweep` | MuSiQue, one setting at a time (full tier) |
| `m-replicates` | MuSiQue, same arms with other salts: the noise floor |
| `m-test` | MuSiQue test sample, once, settings frozen on dev |
| `mf-dev` | MuSiQue-Full twins: `forced`, `cglc` benchmark and extract, `postcheck` benchmark and extract |
| `mf-replicates` | the same five arms at salts 1 and 2 |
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

Scripts: `01_make_sample` (MuSiQue sample; `--full` the MuSiQue-Full suite), `02_check_search` (search behaves as expected), `03_smoke_test` (one arm), `04_analyze` (report, compare arms; on suite data also the twin report of plan section 9), `05_sufficiency` (can a model tell if evidence is enough), `06_grade` (grade answers, MuSiQue too since 2026-12-14), `07_experiment` (a whole stage), `08_postcheck` (the post-check arm from a forced trace).

Diagnosis tools that read gold (in `pilot/tools/`, outside the code-version hash): `decision_audit.py` (every CGLC decision scored against gold), `judge_bench.py` (the judge rerun offline on saved packets, with prompt variants).
