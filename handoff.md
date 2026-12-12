CGLC PROJECT HANDOFF (written 12 Dec 2026)

READ THIS FIRST
Your first reply must not plan or build anything. In under 10 lines, say in your own words: (a) what CGLC is trying to do, (b) what the pilot showed, (c) which decisions are waiting for the user. The user will correct you. If you need code, ask them to upload it. Never answer questions about their code from memory.

1. HOW THIS USER WORKS (as important as the project)
- Plain words, short answers. They have asked for fewer words more than once.
- For every choice they want the reason and the strongest argument against it. No generic AI answers. When they ask "how does X work", answer with reasoning, not with pilot numbers or a literature summary. Earlier they got angry because an agent summarised papers instead of working out the design.
- They trust this work because the reasoning was explicit and step by step. They do NOT trust long documents written without understanding. Ignore CGLC_BUILD_PLAN.md (about 35 KB, AI-written) and do not write another long plan or spec file. Decide things in chat, one at a time.
- They want the full CGLC as the architecture document describes it. Do not propose a "v1" or "v2".
- Say "unverified" or "I don't know" plainly. Nobody can promise zero bugs. The working promise was: every mistake must be findable by a test, a log or a review.
- Code first, tests after. Do not fill the chat with test files. Ask before any run that costs many model calls. Report changes as Before / Now / Why.
- Two protections stay on: (1) gold answers never reach the controller or the judge (scoring only); (2) the baseline worker's requests never change, so the cache replays them free and the comparison stays fair.

2. WHAT CGLC IS
Contract-Gated Lease Controller: an external controller around a worker LLM that researches over a fixed document pool. The worker chooses every query and writes every answer. The controller only decides whether the worker may stop. It never writes queries, plans or answers (if it did, it would become a second research agent, which the architecture document lists as a falsification condition).
Target problem: effort miscalibration. Stopping too early is the primary claim; over-running and working in the wrong direction are secondary.
Mechanism:
- A contract lists what must be established (required facts, answer form, duties).
- The worker may propose an answer but cannot authorise it.
- A judge model checks the evidence at checkpoints (answer proposed, lease expiry, stall, budget tier, long silence). It must quote the supporting sentence for each item, and code verifies the quote really appears in a paragraph the worker read.
- A conjunctive gate (answer exists, duties done, evidence supported, answer form OK, no blocker) allows or refuses.
- Refusals and "leases" (a bounded number of searches on a named gap; CONTINUE / VERIFY / REDIRECT) go to the worker as notes. The worker decides how to act.
Sources: Adaptive_Research_Depth_Final_Architecture_Corrected.docx (27 Aug 2026, AI-written; its parameters are design choices, not facts; it calls itself a hypothesis) and CGLC_BRIEF.md (a summary of it).
This is a project to find out whether CGLC works, not a paper. The user wants an existing dataset where the controller is easy to test and does not want to build a dataset.

3. SETUP
- Worker: nvidia/nemotron-3.5-super-vl-120b-a12b on NVIDIA's free hosted API, 3 keys, about 30 requests/min cap per key.
- Windows, command is py, folder C:\Users\asus\Downloads\cglc\pilot. The env file (inspect dataset\env.env) holds the keys: never open it.
- Pilot data: 100 MuSiQue dev questions (34 two-hop, 33 three-hop, 33 four-hop; stratified, so not a dataset estimate).
- Search: BM25 over each question's own paragraph pool, top 3. Cap 8 turns. Temperature 0.
- Disk cache is keyed on the full request. --salt gives an independent replicate.
- Arms:
  - base: the worker decides when to submit.
  - budget: tells the worker how many turns are left. Never run.
  - forced: on the last turn only submit_answer is offered.
  - cglc: the full controller.
  - cglc-nostall: full cglc without the stall trigger.
  - cglc-noscore: rule-only policy.
  - cglc-gate: finalization check only, no notes.
  - cglc-fixed: fixed checkpoints, no ledger memory, no leases, no scoring.
  - cglc-always: judge after every action.
- New files: contract.py, ledger.py, checkpoint.py, policy.py, cglc.py.
- Edited files:
  - worker.py: the controller gets a contract and a log hook.
  - arms.py.
  - 03_smoke_test.py: leak check, --contract benchmark|extract, --cglc-opt KEY=VALUE.
  - metrics.py and 04_analyze.py: controller cost reported apart from worker cost, false allows and blocks, partial-answer scoring.
  - llm.py: optional extra request fields, used only by controller calls.
- The new code is NOT committed to git. musique.py, scoring.py and signals.py exist but were not in this handoff.

4. PILOT RESULTS (100 questions, cap 8, Nemotron 120B)
Contracts here are MuSiQue's own sub-questions with answers removed (leak check: 0 of 299 contain an answer string).

Arm / exact match as released / counting refused last drafts as partial / answers released / judge calls per question:
- base: 45 / n/a / 75 (60% right) / 0
- forced: 55 / n/a / 94 (59% right) / 0
- cglc-gate: 42 / 55 / 59 (71% right) / 1.1
- cglc full: 41 / 55 / 53 (77% right) / 3.1

forced beats base by 10 questions with 0 losses (p about 0.002), at no extra cost.
Path of the full-cglc number, all tuned on these same 100 questions:
- First run: 44. It was inflated, because 31% of judge calls hit the 8,192-token limit and silently let answers through as "unverified".
- Second run (judge thinking off): 34. The value check in the ledger was too strict.
- Third run (value rule relaxed): 41.

Checks that passed:
- All runs finished, with 0 errors.
- Every run made the same searches as base until its first note or rejection.
- No gold string appeared in controller messages (374 checked; 1 flagged, and it came from a paragraph the worker had already read).

5. WHAT THE RESULTS MEAN (reasoned)
- Compare against forced, never against base alone. forced is a free +10.
- The gate works as a filter: allowed answers are 71-77% right against about 59% for forced. It releases far fewer answers. On the last turn it refused 29 drafts in the first run, and 14 of them were exact-right.
- CGLC "ties" forced (55) only if refused last drafts count as partial answers, which doc 7.3 allows. The tie is by construction: CGLC is forced's answers plus a trusted/untrusted label. For plain exact match the label adds nothing.
- Notes and leases showed no measurable effect: full cglc (41) is no better than cglc-gate (42) and costs 2 more judge calls per question. After a REDIRECT note the worker's next query was about as similar to its previous one (0.35) as in base (0.32).
- Rescuing wrong submissions has little room on MuSiQue. Of 75 base submissions, 45 were right, about 12 were right in meaning but not exact match, and about 18 were wrong. Only 1 wrong run was clearly fixable with the turns left, and up to 3 more with generous wording. The larger loss is runs that never answer: 25 capped runs, and 18 of the 28 runs that reached the last turn already had every hop's paragraph (but see 9a).
- A free code-only check, "the submitted answer appears in the paragraphs read", let through 45 of 45 right answers and flagged 6 of 18 wrong ones. 12 wrong answers were in the text and the worker picked the wrong item, so only a model that reads the question chain catches those.
- These numbers are not clean evidence. Bugs were found and settings tuned on the same 100 questions, and 100 questions only show differences of about 6 points or more.

6. WHY THE DESIGN LOOKS LIKE THIS (the argument the user accepted)
The user asked: how does the controller know something is wrong, what does it do about it, how much does that help?
- The controller has only four levers: (1) tell the worker something, (2) stop it or force an answer, (3) change what a search returns, (4) change what gets reported (unverified / blocked). The contract's job is to make lever 1 specific ("item 2 has no support") instead of "you're stuck".
- "Wrong" means a required item lacks supported evidence, or evidence contradicts, judged at event-driven checkpoints.
- The weak spot is the judge. A prompted LLM judge is noisy (WebRider's gate agrees with experts 86% of the time). The mitigation is receipts checked by code: an exact quote must be in a paragraph the worker read, the value must be made of words in the quote or the paragraph title, dependent items must be supported, and code replays arithmetic. Only "does this quote support this item" stays a model call.
- The rescue (a note naming the gap, with the worker writing its own query) is the least-supported part. No paper tested whether a worker obeys such a note. The user chose to build the architecture as written first and keep the worker-owns-queries rule. The earlier session recommended also testing a controller-written query and a forced answer.
- Contracts:
  - D1: MuSiQue sub-questions, an upper bound. It hands the worker a decomposition and the number of hops, so any win on D1 overstates.
  - D2: contract extracted from the question text by one model call that sees nothing else. Built (--contract extract), never run.
  - D3: FRAMES with extracted contracts.
  - The user agreed earlier (10 Dec) that the controller gets a generic contract. D1 uses sub-question text. Confirm this with the user.

7. LITERATURE (reported by background agents that read the papers; not re-checked)
- No paper measures whether an agent obeys "not enough, here is what's missing".
- Contract quality is unmeasured everywhere. HALT builds claims from the question alone with a 3B model; overlap with gold is weak (F1 0.455 on HotpotQA), and on MuSiQue the savings shrink from -20% to -2%.
- Fixed cut-offs are strong baselines. HALT's stop at 3 loops is about equal to full budget.
- The only measured rescue on MuSiQue is forcing an answer (CGDP): effects from -2.6 to +5.7 points.
- Gates are noisy. ECT's prompted critic wrongly kept going on 18 of 36 clean cases. WebRider moving final decisions to the top layer made things worse (38.8 to 32.9).
- Budget Control's DECOMPOSE note ("find the missing bridge fact, write one precise query") is the closest thing to CGLC's lease: MuSiQue EM 0.26 to 0.36. Its answer-form fixer gave about 42% of that gain.
- SupervisorAgent: interrupting an agent one step from finishing is "almost always wrong".
- Papers tune thresholds on the data they report.
- No paper has a placebo for "the agent merely got an extra message".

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

9. KNOWN GAPS (verify before bigger runs; status unknown unless noted)
a. metrics.py may count searches the worker never read (a last-turn search, or search plus submit in one message) as retrieved. That would distort gold_step, premature, over_executed, the 05_sufficiency truth label and several pilot counts. Fix rule: a search counts only if its step is less than end["steps"].
b. runner.py: any LLMError, including question-specific 400s, counts toward retiring a key. Three in a row retire it, and if all keys retire the rest of the queue is silently skipped. Count only network, 401/403, 429 and 5xx errors.
c. compare() in 04_analyze.py does not check that runs are comparable (model, salt, prompt_id, top_k, max_tokens). The pre-registered gate fires for any arm named base at any cap.
d. --data must be the same in 03, 04 and 05.
e. Cap: 4-hop questions need at least 5 turns, and 25 of 100 base runs capped. Base at cap 16 and cap 4 were never run. Leases of 1/3/5 barely fit in 8 turns, so leases cannot be tested fairly at cap 8.
f. No noise floor: run base and forced again with --salt 1 and 2. Earlier two runs flipped 9 of 100 questions, though their token limits differed.
g. The judge is the same model as the worker, so they share blind spots. The thinking-off setting is a Nemotron-specific request field. A different model for contract author and judge was recommended if available.
h. Check musique.py: only answerable questions, no is_supporting leakage, no position bias in supporting paragraph ids. Check that scoring handles a missing answer.
i. A fresh-eyes review has not covered the code after the last fixes.
j. Not built: immediate blocker/contradiction trigger, cut-checkpoints-when-overhead-exceeds-savings rule, the "be thorough but concise" prompt arm, calibration curves, FRAMES support.
k. Decisions where the doc was silent (choices made in code, not explicitly confirmed by the user):
   - Everything supported but no answer yet: send an "answer now" note; after one ignored nudge offer only submit_answer.
   - The last turn offers only submit_answer.
   - A judge that fails twice at finalize, or fails on the last turn, lets the answer through as "unverified" (doc 7.4 prefers VERIFY).
   - A supported fact stays supported unless a contradiction is reported.
   - Budget is turns only. Leases are 1, 3 and 5 searches. The first lease is 5 if the contract has at least 3 facts, otherwise 3.
   - Tiers at 50% and 75% of turns, max silence 5 turns.
   - Lambda weights 0.3, budget weight 1.0, epsilon 0.05.
   - ASK_USER is off and becomes REPORT_BLOCKED.
   - A REDIRECT's suggested alternative is dropped if it names anything not in the question, contract or paragraphs read.
   - The judge sees every paragraph read so far (cap 40).
   - Stall settings (tau_j 0.5, tau_u 0, patience 2) were tuned on the pilot questions.

10. EVALUATION RULES (my review conclusions)
- Compare against forced. Report released EM and partial-inclusive EM separately.
- Name ONE primary contrast in advance (for example cglc-gate vs forced on fresh questions). Treat everything else as descriptive, or correct with Holm.
- Judge gate quality by selective accuracy at equal coverage, and against trivial rules such as "answer appears in the text read". Compute the oracle-gate ceiling (what a perfect gate would add) before investing more.
- Add controls: reject-once with a generic message (placebo for "got an extra message"), and a "plan first" arm (contract shown at the start, no gate).
- Fresh questions: the original 100 are contaminated. 01_make_sample.py with the same seed and --per-hop 100 100 100 should give 300, 200 of them new. Verify that the original 100 are inside it and exclude them by id.
- Power: 100 questions only show differences of about 6 points. About 310 paired questions are needed to detect 5 points at 10% discordant pairs, and about 870 for 3 points (my arithmetic; the real discordance is unknown but can be estimated from the base and forced traces). 200 fresh questions catch only large effects, so a null result is not "no effect".

11. DECISIONS WAITING FOR THE USER
1. What CGLC claims. "Safer answers at lower coverage" holds on the pilot. "More accurate than forced" does not. An accuracy claim would have to come from FRAMES.
2. Last-turn refusals: keep as doc 7.3 says (refused draft ends capped or blocked, shown as partial), or release the draft. Keeping them cost 14 exact-right answers on the pilot.
3. Gate strictness: every item must be supported, unchanged so far. A cheap code-only check is an alternative.
Also open: the earlier session's proposal to freeze the design and test once on 200 fresh questions; which model writes contracts and judges; whether to use a frozen global FRAMES pool; whether to test the worker-owns-queries rule later.

12. FILES TO ASK THE USER FOR
The pilot code (worker.py, arms.py, 03_smoke_test.py, 04_analyze.py, 05_sufficiency.py, metrics.py, runner.py, llm.py, search.py, tracelog.py, diagnose.py, judge.py), the new files (contract.py, ledger.py, checkpoint.py, policy.py, cglc.py), plus musique.py, scoring.py, signals.py, 01_make_sample.py, CGLC_BRIEF.md and the latest cglc and forced trace files (.jsonl).