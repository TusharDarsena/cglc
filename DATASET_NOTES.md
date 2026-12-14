# CGLC dataset search: where we are (updated 2026-12-10 after reading the real data)

Goal: find a dataset to evaluate CGLC (the controller in `Adaptive_Research_Depth_Final_Architecture_Corrected.docx`).
Rule for the next chat: do NOT re-derive anything below.




8. DATASETS
MuSiQue: hard multi-hop, per-question pool, gold paragraphs and sub-questions exist, scoring is simple. Accuracy has little room there (see section 5).
FRAMES (the user is considering it):
- Paper: 824 test-only questions, 2 to 15 Wikipedia articles each, article-level gold, LLM autorater, answers pinned "as of Aug 1 2024", contamination risk. Its best result (0.66) came from prompt changes, so a generic-prompt arm is a real threat.
- From the session's probes:
  - Hand-written contracts for 40 questions: 13 hid a step the question never states, 11 had answer-changing ambiguity, only 7 were clean. 10 needed counting or summing.
  - Mean 3.25 gold articles. 7 of 12 probed questions need a table-only fact, and Wikipedia's plain-text API drops tables.
  - A frozen snapshot exists: HF khoaguin/frames-wikipedia-2024-09-19, 2,521 articles with tables kept. Not checked by me.
  - BM25 on the raw question got every needed chunk into the top 10 for only 1 of 12 questions.
- FRAMES gold can never be the contract (titles often contain the answer). Gold is for scoring only.
- Contract item types seen: Evidence, Compute, Constraint. The doc has no "compute" type.
- FRAMES loader, corpus and grader are not built.

## 1. How to treat the CGLC doc
The doc is AI-written. Its core idea is sound, but its requirements are design choices, not facts. Do not filter datasets by them.

**Core idea (keep):** an external controller intercepts a worker's finalization and can continue / verify / redirect / ask / report-blocked; judged on answer quality vs cost.

**Not hard requirements (relax these):**
- Full 7-field contract K. Minimum needed: goal + checkable obligations + answer form.
- Separate process-duty and evidence gates. This is an untested design opinion, so treat it as an ablation. If a dataset has only gold evidence, that is H_evid and H_proc is simply missing.
- Chunk IDs for the Jaccard/UPR stall trigger. It is one ablatable trigger; page/URL/doc IDs can work instead.
- All 5 failure modes in one dataset. Under-execution (premature finalization) is the main claim, over-spend is second. Blocked/ask-user cases can be synthesized (e.g. delete a document).
- 8 eval arms, lexicographic objective, "user time". A first study can use 3-4 arms and use steps/tokens/calls as proxies.
- Section 14 math (LOW/MED/HIGH -> 0/0.5/1, value-per-cost scoring). Arbitrary coefficients, unvalidated.
- All cited paper numbers (author-reported, relayed by an AI). Treat as leads.

**Must-haves (these follow from the goal):**
1. We can run the worker ourselves (or replay it faithfully). Fixed corpus preferred, because live web drift breaks paired runs.
2. Objective ground truth for the final answer, scored independently of the controller's own gate.
3. Headroom both ways: premature finalization and wasted effort, at multi-step depth (roughly 5+ steps).
4. A source of checkable obligations (gold supporting facts, rubric items, sub-questions, required doc set).
5. Usable license, hundreds of tasks, affordable per-run cost, a held-out split.

Nice-to-have: native contracts, process duties, chunk IDs, blockers, ambiguity, comparability with published baselines.
