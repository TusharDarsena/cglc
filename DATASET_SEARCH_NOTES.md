# CGLC dataset search: where we are (updated 2026-12-10 after reading the real data)

Goal: find a dataset to evaluate CGLC (the controller in `Adaptive_Research_Depth_Final_Architecture_Corrected.docx`).
Rule for the next chat: do NOT re-derive anything below.

Labels used below: **VERIFIED** = read from the actual data or dataset page in this project. **LEAD** = from papers or model summaries, not checked.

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

## 2. WebRider / RiderBench: checked, verdict = dev set for the finalization gate only
Spot-checked `inspect dataset/webrider/webrider_analysis_report.txt` and the two CSVs. Headline numbers reproduce (4,096 rollouts, 768 base tasks, 42 sites, test 193 base tasks / 1,024 rollouts, test success about 41%, 52/1,024 at the step cap, 2 base tasks + 2 sites leaking across splits, `allow_answer` 94% precision on test).

Facts:
- It holds RECORDED Gemini browser-agent runs (5 variants), not tasks we can run. Replay can test only the finalization gate (false allow / false block). It cannot test continue/redirect.
- Real headroom in early finalization: in full_pro, 846 runs (21%) finished and failed even though the benchmark's own `allow_answer` was false.
- Almost no wasted effort: successes stop about 1.5 steps after evidence is sufficient.
- A 60-step cap (flash_60) vs 20 steps raised success only about 3.5 points (34% -> 38%).
- INFERENCE, unconfirmed: the `exec_*` variants look like gated runs (finished-and-failed drops 963 -> 85, `incomplete_evidence` rises 1,227 -> 2,284).
- Contracts are templated: 262 distinct hard-requirement sets across 4,096 tasks; the evidence list is identical for all tasks.
- Some hard requirements ARE process-like and deterministically checkable ("must use MDN documentation", "must compare paper pages"), but only in about 15% of tasks (125/1,024 on test).
- Scoring: gates c_T, c_H, c_E, c_A, not c_B. c_T, c_H and c_B are deterministic. c_E and c_A are LLM-judged (GPT-5.5, Gemini 3.1 Pro). Judge vs two experts on 300 rollouts: 0.88 accuracy, kappa 0.74, so about 12% label noise. The CGS gate has the same shape as CGLC's gate, which is a circularity risk.
- Effective sample is about 193 base tasks (about 5 personas each), so cluster the statistics by base task. Test is effectively 3 domains (ML benchmarks 69% success, archives 21%, scholarly 33%).
- Two report numbers I could not reproduce: "~170 incomplete evidence" (report shows 220-222) and "77 of 1,024 disagree" (I get 63 from allow_answer vs success; 77 only if counting 14 blocked-with-evidence runs).
- The human-rater metrics (PCS, HCP) are irrelevant to CGLC.

## 3. Candidate datasets: structure checked (VERIFIED unless marked LEAD)

Status in one line each:

| Dataset | Status |
|---|---|
| MuSiQue | **Primary candidate.** Pilot next. |
| MuSiQue-Full | Source of real unanswerable (blocked) cases. Use after the main pilot. |
| HotpotQA | Backup. Less headroom for under-search. |
| 2Wiki | Split resolved (use dev). Headroom analysis NOT done (loader bug). |
| LoCoMo | Side test for unanswerable cases only. |
| SWE-QA-Pro | Second line. Deep, but costly and LLM-judged. |
| Bamboogle | Dropped. |

How the "one retrieval" numbers below were made (my own proxy, NOT HALT's setup): BM25 over paragraphs (title + text) inside each question's own pool, question as the query, simple stopword list, random tie-break, top-k = 1/3/5. HALT uses sentence-level chunks, so absolute numbers will differ. Read them as "where evidence is hard to find", not as worker behavior.

### 3.1 MuSiQue (`dgslibisey/MuSiQue`, validation split) -- PRIMARY
- 2,417 rows (train 19.9k also exists). Columns: id, paragraphs[idx,title,paragraph_text,is_supporting], question, question_decomposition[id,question,answer,paragraph_support_idx], answer, answer_aliases, answerable (all True here). 5 duplicate question texts.
- License CC BY 4.0 (stated in the original GitHub README).
- Pool: 20 paragraphs per question (2,401 of 2,417; minimum 17). Gold about 2.6, distractors about 17.3. Paragraph `idx` is per question (0-19), not a global ID; use (question id, idx) or title.
- Obligations: every question has one sub-question per hop, every sub-question points to a gold paragraph, and the gold-paragraph count equals the hop count in all 2,417. So obligations can be built from gold data, no LLM needed.
- Hops: 2 = 1,252 (51.8%), 3 = 760 (31.4%), 4 = 405 (16.8%). Shapes by id prefix: 2hop 1252, 3hop1 568, 4hop1 246, 3hop2 192, 4hop3 95, 4hop2 64.
- Answer scoring: answer text always appears in a gold paragraph (91.6% only in gold, 8.4% also in a distractor, 0% only in a distractor). Only 28.1% of rows list aliases, so use F1 as well as exact match. Median answer 2 words.
- One retrieval, all gold found: top-1 0.0%, top-3 11.0%, top-5 20.0%. By hops at top-3: 2-hop 19.6%, 3-hop 2.5%, 4-hop 0.0%. Average share of gold found at top-3: 47.2%.
- Oracle step-by-step (each hop queried with its own sub-question and the TRUE earlier answers): every hop found 38.1% / 74.5% / 84.8% at top-1/3/5. By hops at top-3: 77.8% / 76.7% / 60.0%. So even a perfect sequencer fails to retrieve all gold for about 15-25% of questions at top-5/top-3. That part is a retrieval limit a controller cannot fix.
- Not known: the real median steps and the premature-finalization / over-execution rates (need a worker run). Short tasks (2-4 hops) are the main risk against the 5+ step target; whether the worker's loop count exceeds the hop count is untested.
- LEAD, from paper summaries (unverified): HALT Setting A = n=1,000 dev questions (885 usable), closed per-question pool, BM25, sentence-level chunks, top-3, Self-Ask worker (Qwen2.5-3B/7B), max 8 loops. HALT reports the 3B agent hitting its budget on 78-88% of questions and the 7B agent not reaching all gold claims at its native stop on 51-79%. CGDP: 500 answerable MuSiQue tasks, IRCoT/ReAct/MemGPT/Iter-RetGen with gpt-4o-mini, BM25 + MiniLM. HALT code is MIT (`github.com/Noverse0/HALT`) and ships no data; its scripts regenerate trajectories. I have NOT opened this repo.

### 3.2 MuSiQue-Full (`voidful/MuSiQue`, `musique_full_v1.0_dev.jsonl`, 59 MB)
- 4,834 rows = 2,417 answerable + 2,417 unanswerable. Answerable rows are complete (0 gold paragraphs missing).
- Unanswerable rows are missing gold paragraphs: 1 missing in 1,219 rows, 2 missing in 1,144, 3 missing in 48, 4 missing in 6. Pool sizes stay about 20.
- WARNING: the `answer` field of unanswerable rows still holds a normal-looking answer. The scorer must use the `answerable` flag, not an empty answer.
- Not known: how to pair each unanswerable row with its answerable twin (the check for identical question text crashed, see section 7).
- Use: REPORT_BLOCKED test with a fixed corpus, after the main pilot.

### 3.3 HotpotQA (`hotpotqa/hotpot_qa`, config distractor, validation)
- 7,405 rows. Columns: id, question, answer, type, level, supporting_facts{title[],sent_id[]}, context{title[],sentences[][]}. All level "hard"; types bridge 5,918, comparison 1,487.
- Always 2 gold paragraphs; pool 10 (7,345 of 7,405). 458 answers (6.2%) are yes/no.
- Of the non-yes/no answers: 75.8% appear only in gold paragraphs, 24.1% in gold AND a distractor, 0.1% nowhere.
- One retrieval, all gold found: top-1 0.0%, top-3 53.0%, top-5 71.9%. So a shallow worker already succeeds on retrieval more than half the time: less under-search headroom than MuSiQue.
- Always 2 hops, so depth is the weak point. LEAD: HALT's own HotpotQA gold-claim result failed its non-inferiority test (EM -0.9 pt).
- License: NOT checked (memory says CC BY-SA 4.0).

### 3.4 2WikiMultihopQA (`xanhho/2WikiMultihopQA`, official mirror)
- Files in repo root: dev.parquet (30.1 MB), test.parquet (28.5 MB), train.parquet (343 MB). License apache-2.0 on the HF page.
- **dev.parquet: 12,576 rows, 0 empty answers, 0 empty supporting_facts -> usable.**
- **test.parquet: 12,576 rows, ALL answers empty -> hidden test, cannot be scored.** (The ContextualBench "test" split I looked at first has the same problem; do not use it.)
- Columns: _id, type, question, context, supporting_facts, evidences, answer. `evidences` holds reasoning-path triples (fact, relation, entity) as seen in the ContextualBench copy, which could give process-like obligations.
- Headroom analysis NOT done: my loader crashed on this file (`string indices must be integers, not 'str'`). The column shape of `context` / `supporting_facts` in the official parquet differs from what my code assumed. Print row 1's types first, then fix.

### 3.5 LoCoMo (github.com/snap-research/locomo, `data/locomo10.json`, 3 MB, not on HF)
- 10 conversations, 1,986 questions (per conversation: 199, 105, 193, 260, 242, 158, 190, 239, 196, 204). Questions in one conversation share context, so the independent unit is the conversation (10). Cluster all statistics by conversation.
- A conversation is 9.3k-18.5k words (median 16.9k, about 22k tokens by a 1.3 tokens/word estimate). It fits in a modern context window, so retrieval is only needed if the worker is built to use it.
- Categories: 1 = 282, 2 = 321, 3 = 96, 4 = 841, 5 = 446. Category 5 is the unanswerable one: all 446 have an `adversarial_answer` field (2 of them also have a normal `answer`). I have NOT confirmed what categories 1-4 mean; two code loaders and the paper may number them differently. Do not rely on names.
- Evidence = dialog IDs like `D1:3`. Only 3 IDs fail to resolve to a turn, and 2 evidence entries are malformed (e.g. several IDs in one string). Category 3 has 4 questions without evidence. Median gold answer 3 words.
- Median sessions spanned by evidence: 2 for category 1, 1 for all others.
- One retrieval (BM25 over all turns of the conversation), ALL evidence turns found at top-3/5/10: cat 1 1.8/5.0/9.6%, cat 2 51.1/59.5/65.1%, cat 3 12.0/16.3/17.4%, cat 4 51.0/57.9/65.0%, cat 5 50.9/57.6/66.4%.
- License: NOT resolved. GitHub says "other"; the earlier note said CC BY-NC 4.0. Open the repo's LICENSE file.

### 3.6 SWE-QA-Pro (`TIGER-Lab/SWE-QA-Pro-Bench`, `data/test.jsonl`)
- 260 rows. Columns: repo, commit_id, cluster{id,name}, qa_type{class_name,sub_class_name}, question, answer. 26 repos x exactly 10 questions, 26 distinct (repo, commit). Classes: Where 77, How 67, Why 65, What 51.
- License: the dataset page says apache-2.0. The "CC BY 4.0" on the arXiv page is the paper's license. The earlier note "MIT" looks wrong.
- Gold answers are about 205 words (median). 69.2% contain a `path: line a-b` citation, 95.4% contain some file-path-looking text. Files cited per answer: 0 files in 80 rows, 1 in 23, 2 in 41, 3 in 42, 4 in 41, 5+ in 33. 60.4% cite 2+ files, 44.6% cite 3+. So file-level obligations can be extracted by regex for about 70% of questions; the other 30% would need another method.
- Line numbers are tied to the exact `commit_id`, so use file-level obligations and check out that commit.
- Scoring (paper, LEAD): LLM judge (GPT-5), five 1-10 scores against the reference answer, each answer scored 3 times. This brings the judge-noise problem (hand-grade 30 runs). Agent setup in the paper: max 25 turns, 32k context. Paper reports an agent-vs-direct gap of about 13 points for Claude Sonnet 4.5 (shows tools help, not that a controller helps).
- Cost: the benchmark is Python-only and each of the 26 repos needs an executable environment (from SWE-rebench). On Windows this probably means Docker. Not tested.

### 3.7 Bamboogle (`chiayewken/bamboogle`) -- DROPPED
- 125 rows, columns Question + Answer only, MIT. No corpus, no gold evidence, too few tasks. Fails must-haves 4 and 5. At most a smoke test for the worker code. (HALT's Setting B uses it with an open corpus; that is a different setup.)

### 3.8 Still unchecked, named in the CGLC doc
BATS benchmarks (BrowseComp, BrowseComp-ZH, HLE-Search; likely live-web, so weak fit for paired runs), DeepSearchQA, Stop-RAG, MAP-Law (legal), S2G-RAG, ECT, the Budget Control paper (2605.05701). Find which datasets each uses. Low priority unless MuSiQue fails.

## 4. Scorecard (guide format; "?" = not measured)

| Item | MuSiQue | HotpotQA | 2Wiki dev | LoCoMo | SWE-QA-Pro |
|---|---|---|---|---|---|
| Runnable worker | yes (fixed pool per question) | yes | yes | yes (conversation = corpus) | yes, but needs 26 built repos |
| Independent gold scoring | yes (EM/F1; 28% aliases) | yes (6% yes/no) | yes | yes (F1; cat 5 = abstain) | no: LLM judge |
| License | CC BY 4.0 (seen) | ? | apache-2.0 (HF page) | ? | apache-2.0 (HF page) |
| Independent tasks | dev 2,417 (train 19.9k) | dev 7,405 | dev 12,576 | 10 conversations | 260 (26 repos) |
| Obligation source | gold: sub-questions + gold paragraphs | gold: supporting_facts (2) | gold: supporting_facts + evidences | gold: evidence dialog IDs | extracted from gold answer (about 70%) |
| Stable chunk IDs | per-question idx + title | titles | titles | dia_id | file paths |
| Median steps | ? (hops 2/3/4 = floor) | ? (hops 2) | ? | ? | ? |
| Premature finalization (no controller) | ? | ? | ? | ? | ? |
| Over-execution | ? | ? | ? | ? | ? |
| Templated contracts? | no: gold is per question; 6 hop shapes | no | not checked | no | not checked |
| Judge noise | none (string match) | none | none | none | needs hand-grading |
| Published baseline | HALT, CGDP (leads) | HALT | HALT | CGDP | CGDP |

