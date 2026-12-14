# A MuSiQue-Full test suite for CGLC: findings, fixes, contracts, build plan

Rewritten 2026-12-14 (third version). It adds a decision-by-decision audit against gold, a second review's points (each re-checked on the saved run), the leak question for item names, and a new order of work. Section 13 lists what changed.

Sources checked:
- `musique_full_v1.0_dev.jsonl` (project root): read in full.
- Code: `cglc.py`, `policy.py`, `checkpoint.py`, `ledger.py`, `worker.py`, `musique.py`, `search.py`, `contract.py`, `03_smoke_test.py`, and the deleted arms in commit `0f91b11`.
- Runs: `runs/musique-dev/` (100 questions: `forced`, `cglc` with the benchmark contract, `cglc` with an extracted contract) and `runs/frames-dev/` (`forced`, `cglc`).
- Reports: `reports/m-bench_*.txt` and `reports/f-main*.txt`.
- The design document (`docx/Adaptive_Research_Depth_Final_Architecture_Corrected.docx`).

Read the numbers with these limits:
- Every number is from **one run per arm**. Read them as hints, not findings.
- `runs/frames-dev` predates the 2026-12-14 search and stall changes, so it is an older code version. Its numbers are only used to show that a pattern is not MuSiQue-only.
- Gold was read only to diagnose, never by the worker or the controller.
- In these runs the **worker** is `nemotron-3.5-lightning-30b` and the **judge** is `nemotron-3.5-super-120b` (`judge_model` in every `run_start`).
- "Gold read" below means the item's gold paragraph, and the gold paragraphs of all earlier hops, were in the top 5 of a search before the check. This is a near-proxy for "the evidence was there": a hop with several values or a skipped step (6.4) can still be hard.

Nothing in this plan has been built yet.

---

## 1. What we want

The goal is a MuSiQue-Full suite where every controller decision can be shown right or wrong.

Today all questions are answerable, so a block is always a wrong block. The suite needs three kinds of case:
- questions where stopping early is the failure,
- questions where answering "verified" is the failure (the unanswerable twins),
- look-alike evidence that a careless worker accepts.

The worker always gives an answer at the end. **Decided:** it never abstains. On a twin, the result we score is the controller's label, *verified* or *NOT VERIFIED*.

The suite must let CGLC win **fairly**. That means:
- it wins on the measure the design claims: fewer answers that look done but are wrong or unsupported;
- every arm gets the same budget;
- the opponent has the same checking model (section 8);
- questions are chosen before any run, from dataset features, never from where CGLC already won.

Before any of that, **the controller must decide right**. Section 2.9 shows that today most of its decisions rest on a wrong picture of what is missing.

---

## 2. What the runs so far show (evidence)

### 2.1 The decisions happen, but their counts mean little

MuSiQue, `cglc`, benchmark contract, 100 questions:

| Decision | Count | Where it came from |
|---|---|---|
| REDIRECT | 309 | All from "best value per cost". 191 of them came from a reused old judge report (see 2.5). |
| CONTINUE | 133 | 84 were the fallback when nothing scored above zero, 31 were "everything is supported, now answer", 18 were the best score. |
| ALLOW_FINALIZE | 62 | |
| REPORT_BLOCKED | 22 | 11 out of turns, 11 the same answer sent again (8 of those 11 answers were right). |
| VERIFY | 12 | Fires only when the judge lists a weak item or the answer does not match. |
| ASK_USER | 0 | Switched off (`ask_user=False`) and no contract has a blocker, so it can never happen. |

FRAMES (`runs/frames-dev`) shows the same shape: REDIRECT 213, CONTINUE 91, VERIFY 13, REPORT_BLOCKED 27.

### 2.2 Judge problem 1: it misses evidence the worker has already read

For every item whose gold had been read, here is what the judge said (after the ledger code ran):

| Check | n | SUPPORTED | PARTIAL | UNSEEN ("nothing relevant read") |
|---|---|---|---|---|
| Mid-run | 355 | 61% | 7% | **33%** |
| At an answer | 236 | 77% | 7% | **16%** |

When the judge did say SUPPORTED, its value matched the gold sub-answer 364 times out of 429 (85%). So the judge's problem is mostly **missing evidence it was shown, not inventing evidence**.

The misses depend on the item's form. This split was found by the second review and re-checked:

| Item | n | SUPPORTED | UNSEEN |
|---|---|---|---|
| First item, written as a question | 138 | 99% | 1% |
| First item, written as a triple (`X >> relation`) | 96 | 74% | 23% |
| Later item, its dependencies already SUPPORTED, question | 193 | 72% | 21% |
| Later item, its dependencies already SUPPORTED, triple | 100 | 51% | 39% |
| Later item, a dependency NOT supported | 64 | 0% | 83% (the rest PARTIAL) |

Three things follow:
- **Triples are missed more.** The mid-run judge prompt never explains the `X >> relation` notation. Only the answer-time backward rules do (`checkpoint.py::DRAFT_RULES`), and those are off. Part of the gap may come from which hops tend to be triples, so this is a strong hint, not proof.
- **Later items are missed more**, even when what they depend on is supported.
- **One miss spreads down the chain.** An item whose dependency is not supported is never supported (the prompt says so, and `ledger.py` applies it again). That is correct by design, but on a 4-hop question one miss on `o1` costs three more items. So recall on early items matters most in a 3–4 hop suite.

Example: `2hop__88372_83837`.
- The worker read both needed paragraphs (ids 10 and 15) and answered "Karen Fairchild", which is right.
- The judge marked both items UNSEEN and the answer was refused.
- Two searches later, with only one unrelated paragraph added, the judge marked both items SUPPORTED.

### 2.3 Judge problem 2: a miss sticks

Items whose gold had been read, split by what the ledger said before the call:

| What the ledger said before | Judge keeps UNSEEN |
|---|---|
| Nothing yet (first look at the item) | 38 of 219 (17%) |
| UNSEEN, and the paragraph was already read before the last call | **105 of 130 (81%)** |

The first lease of each run, which the judge sees fresh, raised an item 86–88% of the time (2.6). Later leases, judged against an existing ledger, raised one 4–8% of the time. That fits stickiness.

The likely cause has two parts:
- The judge is shown its old ledger status, and its prompt says "Keep an item's earlier status unless the paragraphs now show it was wrong" (`checkpoint.py` line 48). That line was meant to protect SUPPORTED items, but the ledger code already protects them (`ledger.py` line 248 keeps a supported item unless there is a contradiction). So in practice the line only freezes misses.
- When the worker reads nothing new, the old report is reused with no new judge call (`cglc.py` line 313). So a miss cannot be corrected until a new paragraph arrives.

This is a likely cause, not a tested one. Section 4 is the test.

**Tested 2026-12-14 (`tools/judge_bench.py`, 250 calls per variant, one run each). The "keep" line is not the cause.** Removing it (B) made misses slightly worse. Of nine variants, only C (open items shown as OPEN, no old status) helped, and it helped in all three runs that included it: right answers allowed 39 to 46–47 of 101 answer checks, wrong ones allowed 5 to 4–6. C is now in `checkpoint.build_packet`. Mid-run recall stays about 60% whatever the prompt says.
What the misses really are: 159 items with gold read but not SUPPORTED. 91 were reported UNSEEN although the items they depend on were right. In a sample of 14 of those, 13 paragraphs only suggest the answer ("New Orleans drummer" for place of birth, "moved to Clarksville" for place of death, "on the faculty of UNAM" for educated at). The judge's refusal is strict, not lazy, and a prompt rule telling it to accept such hints with a weak flag (H) was ignored. 68 more misses sit downstream of a missed or wrong item. So a large part of "low recall" comes from MuSiQue's gold being looser than the judge. That matters for the suite and for the gap notes: a note keeps naming an item whose only paragraph is already read (73% of mid-run gap notes name only already-read items). Not confirmed on the extracted-contract run (stopped to keep the plan moving).

### 2.4 What the misses cost: right answers refused

| Run | Answers refused for "missing evidence" | Of those, actually right |
|---|---|---|
| MuSiQue, benchmark contract | 46 | 24 |
| FRAMES (super model) | 55 | 39 |
| FRAMES (lightning model, scratch run) | 90 | 75 |

Breakdown of the open items in the 36 refused-but-right MuSiQue answers:

| Cause | Items |
|---|---|
| Gold read, judge said UNSEEN | 40 |
| Gold read, judge said PARTIAL | 7 |
| Gold paragraph not read yet | 9 |
| An earlier item was not supported (dependency rule) | 6 |
| Code could not find the judge's quote | 3 |

So most wrong refusals are the judge, not the ledger code.

### 2.5 Why REDIRECT wins (corrected after the second review)

The first version of this plan blamed the score's double count of "no progress": +0.3 for REDIRECT, and −0.3 for CONTINUE (applied when `stalled or not prev_effective`, while the design gives it only for "repeating a stalled path"). **Replaying every logged score shows this is not the driver.** With CONTINUE's −0.3 given only when stalled, 309 of 309 REDIRECTs stay REDIRECT. Removing REDIRECT's +0.3 as well still leaves 295.

The real driver is **one judgment, "this isn't working", entering the decision four times**:
1. **Whether REDIRECT is possible at all.** REDIRECT needs an "alternative angle", and the prompt asks for one only "if the current approach is not working". At fresh judge calls an angle came with 92 of 120 "not productive" reports, and with 32 of 55 "productive" ones.
2. **The judge's own progress ratings.** At the 118 fresh REDIRECTs where CONTINUE was also possible, the judge rated REDIRECT higher 98 times, equal 18 times, and CONTINUE higher twice.
3. The +0.3 bonus for REDIRECT.
4. The −0.3 penalty for CONTINUE.

**New: the ratings do not match the costs.** The judge is asked how much "one more *short*, bounded effort" of each kind would help, but the code charges CONTINUE for its own lease, usually 3 searches, and REDIRECT for 1. So at an equal rating, REDIRECT gets about twice the value per cost by construction. The design says the progress estimate is for the action as leased ("action-specific budget scale").

And "not productive" is often wrong in the first place: the judge is asked after a 1-search lease whether the searches "moved an item toward SUPPORTED". Because of the misses in 2.2–2.3, an item often cannot move even when the worker found it.

Also measured:
- When the worker reads nothing new, the reused report is forced to "not productive" (`cglc.py` line 319). That repeats REDIRECT with the **old** angle: 191 of the 309, with runs of 10 to 12 in a row. These cost no judge call, but they fill the notes.
- **REDIRECT does not change the direction.** The worker's next search repeated an earlier query after 229 of 280 REDIRECTs on MuSiQue and 164 of 192 on FRAMES. Section 2.9 shows why.
- When REDIRECT is the decision at a refused answer, the refusal message (`cglc.py::_refusal`) never includes the angle.

### 2.6 Leases: what the issuer does, and how good its leases are

**What a lease is.** A lease is the number of searches the worker may make before the next check. The rules are in `policy.py`:
- **First lease of a run:** 5 searches if the contract has 3 or more items, else 3.
- **VERIFY and REDIRECT:** always 1. The design asks for this: its table says SHORT is for "verification, redirection, near-final tasks or high uncertainty".
- **CONTINUE:** 1 if the judge's confidence is LOW, if only one item is open, or if 3 or fewer turns are left. 5 if two or more items are ready and less than half the budget is used. Otherwise 3. The design's STANDARD is "productive direction with a clear unresolved target".
- **The fallback** when no action scores above zero: always 1.

**What happened.** Because REDIRECT wins almost always (2.5) and most CONTINUEs are the fallback (84 of 133), 440 of 453 MuSiQue leases were 1 search (FRAMES: 297 of 317). So the run goes check, 1 search, check, 1 search. That is why there were 538 checks for 691 searches, and why the controller takes 18% (MuSiQue) to 33–40% (FRAMES) of all tokens. The design says the controller looks only "at meaningful events".

How each kind of lease turned out:

| Lease | n | Searches made | Read new gold for its target | An item rose at the next check |
|---|---|---|---|---|
| First lease, 5 searches | 66 | 3.4 | 98% | 86% |
| First lease, 3 searches | 34 | 2.1 | 97% | 88% |
| REDIRECT, 1 search | 309 | 0.9 | 4% | 6% |
| CONTINUE, 1 search | 120 | 0.7 | 2% | 4% |
| CONTINUE, 3 searches | 13 | 2.0 | 31% | 8% |
| VERIFY, 1 search | 11 | 0.6 | 9% | 0% |

The first lease works. Later leases almost never do, and **the size is not the main reason**: their targets were mostly already found (2.9), so there was nothing left to find. Where the target really was missing, a 3-search CONTINUE found it 4 times in 5, and a 1-search REDIRECT 12 times in 72. That is a small sample and a hint only, but it supports your idea that a STANDARD (3) lease on a real gap is useful.

### 2.7 Problems outside the controller that blur the comparison

1. **The plain worker loses answers on the last turn.** 13 of 100 `forced` runs ended with no answer:
   - in 7, the worker wrote the answer as plain text instead of calling the submit tool;
   - in 6, it called search when only submit was offered.

   CGLC keeps earlier refused answers, so **5 of its 9 MuSiQue "wins" are this harness effect**. Only 3 wins came from the controller refusing a wrong answer (`2hop__135336`, `3hop1__635099`, `4hop1__391525`). In 2 of those 3, VERIFY was the decision.
2. **Refusals make the worker rewrite right answers.** 3 of CGLC's 4 MuSiQue losses: "74th" became "74", "1964" became "Australia 1964", "1943–1992" became "1943 to 1992". The root is the wrong refusals in 2.4.
3. **Exact match is noisy.** Most of the 19 "allowed but wrong" MuSiQue answers are right in substance: "4" vs "four", "48.8%" vs "48.8 percent", "Saxony-Anhalt, Germany" vs "Saxony-Anhalt", "Prince Philip, Duke of Edinburgh" vs "Philip Mountbatten". The 5-point gap between arms is inside this noise.
4. **A loose answer check.** One-part answers are compared with `_consistent`, which accepts "Australia 1964" for the value "1964": the shorter answer is inside the longer one and shares half of its words.
5. **The checker is a bigger model than the worker.** CGLC's notes carry the 120B judge's reading of the paragraphs to a 30B worker. Part of any CGLC gain can be "a bigger model read it too", not the controller's design. Section 8 gives the fair opponent.

(The first version said the trace does not record the judge model. That was wrong: `run_start` has `judge_model`.)

### 2.8 What does work

- Wrong answers released as final fell from 34% to 20% on MuSiQue, and from 13% to 5% on FRAMES.
- Premature answers fell from 18.6% to 6.2% on MuSiQue.
- ALLOW is mostly right (2.9).
- VERIFY on a mismatched answer produced most of the real wins.
- The ledger's code checks rarely wrongly drop a good claim.

### 2.9 New: each decision checked against gold

This is the key result of this version. Each decision was scored by what it claimed. Answers count as right when they match gold exactly or with F1 ≥ 0.5.

| Decision (what it claims) | Right | Wrong |
|---|---|---|
| ALLOW ("this answer is supported") | 54 | 8 |
| "You have every item, answer now" | 25 | 6 (a gold paragraph was missing) |
| CONTINUE naming a gap ("no support yet for item k") | 4 | **88** (every named item's gold was already read) |
| REDIRECT naming a gap | 83 | **201** (same) |
| Refuse an answer, decision CONTINUE | 0 | 10 (the answer was right) |
| Refuse an answer, decision REDIRECT | 5 | 20 |
| Refuse an answer, decision VERIFY | 5 | 7 |
| Refuse an answer, then REPORT_BLOCKED | 6 | 16 |

**The new root cause is the controller's wrong picture of what is missing.** 289 of 376 "go find item k" notes (77%) named items the worker had already read. 53 of 69 refusals (77%) refused a right answer. The judge's misses (2.2–2.3) become the ledger's gaps, and every decision built on the gaps inherits the error, whatever its type. What the worker does next fits this: after a note naming already-found items, its next search repeated an earlier query 248 of 298 times. It was told to look for what it already had, so it looked again.

This explains the REDIRECT loop and the 1-search leases better than the score does:
- the judge misses an item;
- the note says "no support for item k";
- the worker searches item k again and gets the same paragraphs;
- nothing new is read, so the report is reused and forced to "not productive";
- REDIRECT, 1 search, and round again.

It also means the decision **type** (CONTINUE or REDIRECT) matters less than the **gap picture**. Tuning the score before fixing the judge would tune noise.

---

## 3. Fixes before the new suite (in this order)

Each fix comes from the evidence in section 2. None adds a new mechanism.

1. **Judge recall first** (sections 2.2, 2.3, 2.9), tested offline in section 4. Candidate changes:
   - remove the "keep an item's earlier status" line, or stop showing non-supported old statuses (supported items and their quotes stay; the ledger keeps protecting them);
   - explain `X >> relation` in the mid-run prompt, using the existing "How to read an item" paragraph from `DRAFT_RULES`;
   - feed the judge the rewritten item texts (6.1).
2. **Make the score's inputs honest** (2.5). The design-faithful form of the score:
   - ask for an alternative angle whenever an item is open, not only "if the current approach is not working", so that REDIRECT being possible no longer encodes that judgment;
   - ask for each action's progress at its own lease size ("CONTINUE: up to 3 more searches this way; REDIRECT: 1 search on the angle"), so the rating matches the cost the code charges;
   - give CONTINUE the −0.3 only when the direction is stalled, as the design says.

   The first two are prompt changes, tested in the bench. The third is code: replay the logged scores first. It is free, and it shows the change alone does almost nothing (2.5), so it only matters together with the first two.
3. **A reused report must not produce a new REDIRECT** (2.5). If the worker read nothing new, the controller has nothing new to say: keep the current lease, and say only what it counted (a stall, turns left).
4. **Lease size: measure, then decide** (2.6). After fixes 1–3, re-run the decision audit. If a gap-naming lease is mostly right, a STANDARD (3) CONTINUE is the design's default and should appear by itself. Change the lease rules only if it doesn't. Do not lengthen leases while their targets are mostly wrong: a 3-search lease on an item already found wastes three searches instead of one.
5. **Small items:** show the REDIRECT angle in a refusal (or don't choose REDIRECT at a refusal), and tighten `_consistent` so extra words don't pass. **2026-12-14:** the angle is shown. `_consistent` is **not** tightened: on the step 6 run all 65 allowed answers were stated word for word in a read paragraph, so `_consistent` decided none of them. The "Australia 1964" case came from a refusal making the worker rewrite, not from a loose allow.

Fixes 1–3 and 5 edit top-level `pilot/*.py` files, so the code version changes. That is acceptable, because the new suite is a new run family. Do not compare new runs with `runs/musique-dev` by headline score.

Harness and scoring changes that need your OK (section 12):
- read a plain-text reply on the forced last turn as the answer, for every arm;
- grade MuSiQue answers with the model grader (`06_grade.py`), as FRAMES already does, and report exact match beside it.

---

## 4. Testing the judge and the decisions offline (cheap, before any full run)

Two new tools in `pilot/tools/`. Both read gold, so they must stay outside the code-version hash, as `CLAUDE.md` asks. No existing tool does either job.

### 4.1 `tools/decision_audit.py` (no model calls)

It turns any `cglc` trace into the table in 2.9, plus the lease table in 2.6, the judge tables in 2.2–2.3, and the "next search repeats" count. It is run after every fix, so every change is judged by "does the controller decide right", not only by the final score.

Today's baseline (MuSiQue, benchmark contract):

| Measure | Now |
|---|---|
| Gap-naming accuracy | 87 of 376 |
| Refusal accuracy | 16 of 69 |
| ALLOW precision | 54 of 62 |
| "Answer now" accuracy | 25 of 31 |
| 1-search leases | 440 of 453 |

A fix is kept only if:
- gap-naming and refusal accuracy go up;
- ALLOW precision does not fall (a judge that says SUPPORTED more often could start allowing wrong answers);
- false SUPPORTED on items whose gold was not read does not rise.

### 4.2 `tools/judge_bench.py` (judge calls only, no worker)

1. From the saved MuSiQue `cglc` trace, rebuild each judge packet. This is possible because the trace holds:
   - the contract (in `cglc_start`);
   - the ledger before the call, with its statuses, values and receipts (from the previous `cglc_checkpoint`);
   - the searches and their paragraph ids (from `search`);
   - the lease text and the draft.

   The paragraph text comes from `data/musique_dev_100.jsonl`.
2. Check that the rebuilt packet gives the saved reply (a cache hit) for the current prompt. If it doesn't, the rebuild is wrong: stop.
3. Run each variant on the same packets, about 250 calls per variant:

   | Variant | What changes |
   |---|---|
   | A | Current prompt (must reproduce the saved replies) |
   | B | "Keep an item's earlier status" line removed |
   | C | Old non-supported statuses not shown |
   | E | `X >> relation` explained in the mid-run prompt |
   | F | Item texts rewritten by the triple table (6.1), the format the suite will use |
   | G | Angle asked whenever an item is open; progress asked per lease size (fix 2) |
   | D | `backward_check` on, for answer checks only (it already exists in `Config`) |

   B, C, E and F are combined once the single effects are known.
4. Score each variant against the gold sub-answers, split by format (question or triple) and by first or later item:
   - recall when gold was read;
   - stickiness;
   - precision of SUPPORTED values;
   - false SUPPORTED when gold was not read (the judge using its own knowledge);
   - accuracy of "productive" (did the last lease really read new gold?);
   - how often REDIRECT is rated above CONTINUE.
5. Keep the variant that raises recall without lowering precision. Confirm it once on packets from the extracted-contract run, so the choice is not fitted to one sample.

---

## 5. MuSiQue-Full: facts checked in the file

| Fact | Value |
|---|---|
| Rows | 4,834 = 2,417 ids × 2 (one answerable, one unanswerable twin per id) |
| 3–4 hop pairs | 1,165 (3hop1 568, 3hop2 192, 4hop1 246, 4hop2 64, 4hop3 95) |
| Twins share the question, sub-question texts and `answer` field | 1,165 of 1,165 |
| **Hops missing in a twin** | **Often more than one.** 3-hop: 1 missing in 314, 2 in 413, all 3 in 33. 4-hop: 1 in 155, 2 in 229, 3 in 15, all 4 in 6. |
| A missing hop is marked by `paragraph_support_idx = null`, and its gold paragraph is not in the twin | 1,921 of 1,921 missing hops |
| Twin's 20 paragraphs vs the answerable row's 20 | Not just the gold swapped out: they share 0 to 19 paragraphs (most share 11–17) |
| Answerable rows here vs `musique_ans_v1.0_dev.jsonl` | Same question and gold paragraphs, different distractors (5 to 18 shared). **New runs are not comparable with `runs/musique-dev`, even on the same ids.** |
| Missing facts that are gold in some other row | 1,717 of 1,921 (single-hop questions are reused across rows) |
| Distinct paragraphs in the file | 26,326 |
| Titles with more than one distinct paragraph | 1,294 of 21,962 (so "same-article neighbours" barely exist) |
| Items written as Wikidata triples (`X >> relation`) | 1,358 of 3,900, using 51 relations |
| Last item is natural language | 1,028 of 1,165 |
| Last item is `shares border with` | 32 rows (many right answers, gold names one) |
| Last item is `contains administrative territorial entity` | 0 rows |
| Leak check (an item contains an answer string not in the question) | 0 of 3,900 items |
| `outside_facts` flags (an item names something the question does not) | 158 items in 149 rows. Many look like false flags from capital letters ("Museum", "Leste"), so review a sample by hand. |
| md5 split (`musique.split_of`) of the 3–4 hop pairs | dev 339 (3hop1 161, 3hop2 57, 4hop1 75, 4hop2 20, 4hop3 26), test 826 |

The two twins share one `id`. The run needs its own task ids, for example `<id>` and `<id>~u`, while the split is computed from the shared `id` so that both twins always land in the same split. The worker and judge never see any id.

How easy finding the gold is today (from your `tools/pool_steps.py`, perfect queries, 100 three- and four-hop questions):

| Pool | Gold paragraph in the top 5 |
|---|---|
| Own 20 | 91% of hops |
| Pool of 100 questions | 82% |
| Pool of all 1,165 | 77% |

And in the old runs, `forced` alone was shown every gold paragraph in 23 of 33 three-hop and 21 of 33 four-hop questions. **The own-20 collection makes finding too easy.**

---

## 6. The contract, closer to what CGLC expects

The design's contract is K = (g, H_proc, H_evid, S_soft, B_mat, A_schema, B_policy). Each part is set from MuSiQue's own data, or left empty when MuSiQue has nothing honest to give.

| Part | Rule | Why |
|---|---|---|
| **g**, goal | The question, word for word. | The worker sees it anyway. Any rewording risks adding facts. |
| **H_evid**, evidence items | One item per sub-question, in order, ids `o1..on`. `#k` gives a dependency on `ok` (`contract.from_texts` already does this). Triples are rewritten by the fixed table below. Natural-language items are kept as written, typos and noise included. | The only obligations not written by the model doing the work. A fixed table cannot add knowledge; a model rewrite could. The original text stays in the audit record. The judge misses triples more (2.2). |
| **A_schema**, answer form | From the last item's wording or relation (table in 6.3), never from the gold answer. | The gold answer would leak its type; the last item already says it. |
| **H_proc**, process duties | Empty. | MuSiQue has no process duty. "Cite a paragraph that was shown" is already enforced by the ledger (`ledger.py::_receipt`), so it is not a separate duty. `min_searches` set from the hop count would repeat the hop-count leak. The duty gate stays untested; say so in the report. |
| **B_mat**, blockers | Empty. | The design document says several times that CGLC does not claim to prove that evidence is exhausted (its "global exhaustion" lines and its final verdict). A blocker saying "not in the collection" would ask the judge to know what it has not seen, and with the current code a judge that marks a blocker hit stops the run at once, so answerable questions would be wrongly blocked. On a twin, the design's own path is 7.3: when the budget ends with a gate still false, the answer is passed on NOT VERIFIED. |
| **S_soft** | `("concise answer",)`, as now. | Nothing to test. |
| **B_policy**, budget | The same turn cap for every question and arm, set before any CGLC run (section 7, step 8). | A cap set from the hop count would be a second hop-count leak. |

The twin's contract is **byte-identical** to the answerable one, so the contract itself cannot tell the controller which case it is in. Check: both twins must have the same `contract_id`.

### 6.1 Rewriting the triples

The rule: `X >> relation` becomes "What is the *relation* of X?". Person relations use "Who is the *relation* of X?". X is kept exactly as written (a `#k` stays `#k`, typos stay).

- **Person relations** (use "Who is the … of X?"): performer, creator, composer, author, child, spouse, mother, producer, screenwriter, director, cast member.
- **Default form fits as is**: country, place of birth, place of death, headquarters location, operator, record label, country of citizenship, platform, manufacturer, capital, location of formation, work location, religion, location, continent, production company, employer, original broadcaster, mouth of the watercourse, residence, movement.

Relations where the default reads wrongly get their own wording:

| Relation | Item text |
|---|---|
| located in the administrative territorial entity | In which administrative territorial entity is X located? |
| shares border with | What shares a border with X? |
| contains administrative territorial entity | Which administrative territorial entity does X contain? |
| member of sports team | Which sports team was X a member of? |
| winner | Who was the winner of X? |
| capital of | What is X the capital of? |
| licensed to broadcast to | Where is X licensed to broadcast to? |
| owned by | Who owns X? |
| original language of film or TV show | What is the original language of X? |
| member of | What is X a member of? |
| located in or next to body of water | Which body of water is X located in or next to? |
| named after | What is X named after? |
| part of | What is X part of? |
| part of the series | Which series is X part of? |
| located on terrain feature | On which terrain feature is X located? |
| distributed by | Who distributed X? |
| languages spoken, written or signed | Which languages did X speak, write or sign? |
| participant | Who was a participant in X? |
| conflict | Which conflict did X take part in? |

The table lives in one data file, and the build stops on a relation that is not in it. So a new relation can never be rewritten silently. The table is written first (section 11), because the judge bench's variant F needs it too.

### 6.2 What is kept beside the contract, for scoring only

- Each item's gold answer and gold paragraph.
- The final answer and its aliases.
- `answerable`.
- For a twin: the list of missing items.

The worker and controller never see any of it. It makes per-item scoring possible (section 9), which is what found the judge problem in section 2.

### 6.3 Answer form, from the last item

| The last item | Answer form written into the contract |
|---|---|
| when / what year / which year, or a date relation | a date or year |
| how many / what number / what percentage | a number, with its unit if one is asked |
| how long | a length of time |
| who, or a person relation (6.1) | a person's or group's name |
| where, or a place relation (country, capital, location, place of birth/death, headquarters, located in…) | a place name |
| record label, operator, employer, manufacturer, production company, owned by, original broadcaster, member of sports team, distributed by | an organisation's name |
| anything else | a short phrase (the current generic form) |

Each form ends with "The shortest phrase that answers the question."

The judge checks the form loosely. MuSiQue's "when" answers include "15th century" and "a month before his death", so a strict year check would block right answers.

### 6.4 Known rough edges, counted rather than fixed

- **A bridge with several values.** Example: a film with three screenwriters, where the next item needs one birthplace.
- **A skipped step.** Example: the item gives a town, but the next item needs a state.

The first version proposed telling the judge to accept the "obvious one-step widening" (town → its state). **Not adopted:** that asks the judge to use its own knowledge, which the judge prompt forbids and which can turn into wrong allows. Instead, count such cases in the per-item scoring, and report wrong blocks caused by them apart from the rest.

### 6.5 Can naming items to the worker leak gold?

The worry: the controller's notes quote item texts ("no support yet for (1) …, (2) …"). MuSiQue's sub-questions were written by people looking at the gold paragraph, so their wording could act as a ready-made query that points at it.

Measured on the old run. A search counts as possibly leaked if it uses a sub-question word that is neither in the question nor in any paragraph the worker had read so far:

| Arm | Searches | Possibly leaked searches |
|---|---|---|
| `forced` (never sees the items) | 638 | 14, all from the worker's own knowledge |
| `cglc` | 691 | 20, of which 12 came after a note |

The 12 were harmless words such as "location". Copying a 3-word run from an item was also rare (13 searches in 4 questions). So the leak was small in that run.

It can grow in the new suite, for three reasons:
- with look-alike paragraphs, exact wording decides which paragraph wins;
- 149 rows have items that name something the question doesn't (5);
- the build in section 7 fills hop queries with gold answers.

Guards:
1. **Notes keep the rules they have now.** They show item texts with `#k` as "[answer to item k]", never a judged value (`resolve_placeholders` stays off) and never a query.
2. **No added paragraph may contain any gold answer of its row.** That covers every hop's answer and the final answer, matched with aliases and `values.same`, so "four" and "4" both count. This also closes a leak the first version missed: look-alikes for hop k are found with hop k−1's gold answer in the query, so many of them would name the bridge entity. That would give the worker the intermediate answer, and on a twin it would bring a missing hop's answer back. With this rule, an added paragraph can only make finding harder, never easier.
3. **Rows with `outside_facts` items** run and report apart.
4. **The extracted-contract arm is the control.** Its items come from the question only. If CGLC's gain shrinks a lot from the benchmark to the extracted contract, the item wording was doing the work.
5. **The leaked-search count above** goes into every report.

---

## 7. Building the suite, step by step

1. **Load locally.** Read `musique_full_v1.0_dev.jsonl` from disk instead of Hugging Face.
   - `musique.split_row` refuses unanswerable rows and requires one gold paragraph per hop. Change it to accept a twin and record its missing items, but only when `answerable` is false. An answerable row keeps today's strict checks.
   - Both twins get their own task id (section 5).
2. **Filter.**
   - Keep 3- and 4-hop pairs.
   - Drop pairs whose last item is `shares border with` (32).
   - Flag, don't drop, the `outside_facts` rows after a hand check of a sample (section 5), and report them apart.
   - No 2-hop slice (your decision: 3–4 hop only).
3. **Build the contract** for each pair (section 6) and run the leak check on it. Stop the build on any hit, as the code already does. Check that both twins have the same `contract_id`.
4. **Make the near-miss paragraphs**, the same set for both twins.
   - For each hop, build the query from its sub-question, with `>>` removed and each `#k` replaced by the gold answer of hop k (as `pool_steps.py` does).
   - Rank all 26,326 distinct paragraphs with the same BM25 as the worker (tokenizer v1, `search.Corpus(..., tokenizer="v1")`).
   - Take the best 5 that are:
     - not gold in this row,
     - not gold in any row for the same single-hop id,
     - not containing **any** gold answer of this row (every hop and the final answer, with aliases and `values.same`; see 6.5).

   Why: a near-miss looks like it answers the hop but does not (another person with a similar name, the right topic but not the fact). That is exactly where a worker stops too early and where VERIFY gets real work. A bigger random pool would only test search skill. Gold is used here only to build a fixed collection, before any run, the same for every arm.
5. **Protect the twin.**
   - Remove from the twin's added paragraphs every paragraph that is gold in any row for a missing hop's single-hop id. Without this, 1,717 of the 1,921 missing facts would come back.
   - Step 4's rule already keeps every gold answer out of the added paragraphs.
   - The twin's own 20 paragraphs stay as MuSiQue built them.
6. **Number the paragraphs so their position gives nothing away.** Each pool (own 20 plus about 15–20 near-misses, so about 35–40 paragraphs) gets new ids in an order set by a seeded hash. If the own 20 kept ids 0–19 and the additions got 20 and up, the ids would tell the worker where gold can be. Pools stay under `max_packet_paragraphs` = 40. Check this at build time.
7. **Audit, once, offline.**
   - For every twin, search its final pool with each missing hop's gold-filled query. If any of the top 10 states that hop's gold answer (aliases and `values.same` included), drop the pair.
   - Rerun `pool_steps.py` on the built pools to record how much harder finding became.
   - Write the counts (rows kept, dropped and why, pool sizes, gold rank) into an audit file next to the data.
8. **Set the budget with a `forced`-only pilot.** Run `forced` on 20 dev pairs at caps 16 and 20. Choose the smallest cap at which `forced` runs out of turns on no more than about 15% of answerable rows, then freeze it for every arm. Why: the bigger pools need more searches than the old 16-turn cap allowed for 4-hop (27% of 4-hop CGLC runs were capped before).
9. **Search version.** The pooled search needs a new version tag (for example `pool-bm25-v1+nm5`) so that `04_analyze` refuses to mix it with old runs. Whether to also use `FreshSearch` (a repeated query returns unseen paragraphs, as on FRAMES) is your decision (section 12). Its reason holds here too: 82% of searches after a REDIRECT repeated an earlier query.
10. **Sample.**
    - Dev stage: 100 pairs (200 runs per arm), stratified by shape in proportion to the dev split (about 47 3hop1, 17 3hop2, 22 4hop1, 6 4hop2, 8 4hop3). Chosen with `pick_ids`' md5 order, so a later, bigger sample contains this one.
    - The remaining dev pairs are for replicates and tuning.
    - Test: the test-split pairs, run once, with settings frozen through `07_experiment.py freeze`.

Code touched:
- `musique.py`: local loader, twin rows, pool building.
- `01_make_sample.py`: a `--full` option that writes the suite and its audit file.
- A data file for the triple table.

No change to the worker's prompt or tools.

---

## 8. Arms

| Arm | Why it is in |
|---|---|
| `forced` | The run without CGLC. Same cap, same pools. |
| `cglc`, benchmark contract | Full CGLC with the contract from section 6. This is the upper bound: the item count gives the hop count, and the items are good queries once the controller names them to the worker (6.5). |
| `cglc`, extracted contract | The realistic number. The gap from the benchmark-contract arm is how much of CGLC's effect comes from knowing the decomposition. Check that both twins get the same extracted contract. |
| Post-check (proposed, your decision) | The `forced` run, then **one** call to the **same judge model** on its final state: the question, the contract, every paragraph read and the final answer. It returns verified or not. This is the fair opponent. It asks whether CGLC's mid-run work adds anything beyond one final check by the same bigger model (2.7, point 5). It needs no new worker runs: it is computed from the `forced` traces. |

The first version proposed a worker self-check ("is your answer in the paragraphs?"). **Dropped:** the worker is the 30B model and CGLC's judge is the 120B model, so a self-check would make CGLC look better simply because its checker is bigger.

The deleted `cglc-gate` arm (commit `0f91b11`) is not the same thing: it still refused answers and let the worker go on. The post-check never talks to the worker. It is not brought back unasked.

`prompted` and `closed` can be added with `--tier full`. `closed` tells you how many answers the model already knows, which matters on twins: a right answer there may come from memory.

---

## 9. Scoring: where CGLC can win fairly, and where it would fail

The answer is graded by the model grader if you approve it (section 12). Exact match and F1 are reported beside it.

### 9.1 Per pair (the main table)

- **Answerable twin is right:** the answer is right, *and* for CGLC and post-check it was labelled verified.
- **Unanswerable twin is right:** it was labelled NOT VERIFIED (CGLC) or "not verified" (post-check). `forced` has no label, so it is never right there. Report that, but don't count it as a CGLC win.
- **Pair score:** both twins right. As in the MuSiQue paper, a controller that always refuses fails the answerable twin, and one that never refuses fails the twin, so it can't game the score.

### 9.2 The headline measure: "looks done but is not"

The share of answers released as verified that are wrong (answerable twin) or unsupported (unanswerable twin). This is the design's claim.

Beside it, the price:
- wrong refusals of right answers on answerable twins (2.4);
- turns used;
- tokens, worker and controller apart.

### 9.3 Per item and per decision, using the hidden gold

- The decision audit (4.1) on every run: gap-naming, refusal, ALLOW and "answer now" accuracy, and lease outcomes.
- Judge recall and precision, as in 4.2, on the new runs.
- **Item-level false allow:** a SUPPORTED item whose hop is missing in the twin. The judge must have used its own knowledge or a wrong paragraph.
- **Did CGLC name the right gap on a twin?** At the end, the items that are open and ready (their dependencies are supported) should be missing hops. Items after a missing hop are open only through the dependency rule, so they don't count.

### 9.4 Effort

- Over-spend on answerable twins: all gold read, and 2 or more turns spent after.
- Searches before the first right draft.
- On unanswerable twins, CGLC will normally use the whole budget. That is what the design specifies (7.3) and is not counted as a failure. An early "this is not in the collection" stop is not in the design and is not proposed here.

### 9.5 What would count against CGLC

Report these as plain numbers, not verdicts:
- post-check matches CGLC on pair score;
- wrong refusals cancel the drop in "looks done but is not";
- controller tokens grow with no quality gain;
- the gain shrinks to nothing from the benchmark to the extracted contract (6.5).

Use at least 3 replicate salts per arm on dev before calling any difference a finding.

---

## 10. What this suite cannot test, said plainly

- **ASK_USER.** The design keeps it for information only a user can give. Missing evidence is REPORT_BLOCKED or NOT VERIFIED, not ASK. Testing it would need a simulated user and deliberately vague questions.
- **REDIRECT against more budget in the same direction.** That needs the REDIRECT-off arm, which was deleted (commit `0f91b11`). It is not brought back unasked.
- **Process duties (H_proc).** MuSiQue has none.
- **Global evidence exhaustion.** The design does not claim it.

---

## 11. Order of work, and why this order

Everything downstream inherits the controller's gap picture (2.9). So the order is: measure decisions, fix the judge, check the decisions again on the old 100 questions, and only then build and run the bigger suite. Building the suite first would spend 200-run stages on a controller that names a wrong gap 77% of the time.

| Step | What | Why here | Size |
|---|---|---|---|
| 0 | Your decisions (section 12) | Steps 4 and 9 depend on them | none |
| 1 | Triple table and answer-form table (data file) | The judge bench (variant F) and the suite both need them | 1 data file |
| 2 | `tools/decision_audit.py`; record the baseline in 4.1 | Every later step is judged by it | 1 tool file, no model calls |
| 3 | `tools/judge_bench.py`; variants A–G; pick one; confirm on extracted-contract packets | Judge recall is the root of 2.4 and 2.9 | 1 tool file; about 250 judge calls per variant; no worker runs |
| 4 | Apply the chosen judge prompt (`checkpoint.py`) and fixes 2, 3 and 5 (`policy.py`, `cglc.py`); replay the logged scores to check the code-only part. **Done 2026-12-14.** Tests are left to the review at the end of the plan (your preference). | Fix the cause, then its effects | Small edits in 3 files |
| 5 | Harness changes you approved (last-turn reply, MuSiQue grader) | They change the `forced` baseline, so they come before any new comparison | Small |
| 6 | Re-run the old 100 MuSiQue questions (`forced` mostly from cache, `cglc`); run the decision audit; decide lease rules (fix 4). **Done 2026-12-14** (`runs/musique-dev-v2`, one run per arm): gap notes right 39 of 124 (was 87 of 376), refusals right 27 of 65 (was 16 of 69), ALLOW right 57 of 65, 1-search leases 75% (was 97%). Graded: `forced` 76 right, 18 wrong released; `cglc` 78 delivered right, 60 right and verified, 5 wrong released. Fix 4: lease rules **unchanged**, because gap notes are still mostly wrong (31% right), and the rule in 3.4 says not to lengthen leases then. Judge mid-run recall is still 59%: the main open problem. | The check that decisions are right, on data we already understand | One stage of runs |
| 7 | Build the suite (section 7, steps 1–7) and its audit file. This is where **each contract is built from MuSiQue-Full's own fields** (section 6): goal = the question, items = the sub-questions with triples rewritten, answer form from the last item, empty duties and blockers, the same contract for both twins. Also the 20-row `outside_facts` sample for your hand check. **Done 2026-12-14:** 1,004 pairs kept (dropped: 32 "shares border with", 129 twins still showing a missing hop's answer in a perfect query's top 10); 282 in dev; the 100-pair dev sample is `data/musique_full_dev_100.jsonl`. Checked on the 100 pairs: same contract for both twins, no twin holds a missing hop's gold, no added paragraph names a gold answer, 0 contract leaks. Gold in the top 5 with perfect queries: 95% (own 20) to 85% (built pool). | Only now is the controller worth testing at scale | Edits in `musique.py`, `01_make_sample.py` |
| 8 | Post-check arm, if approved (computed from `forced` traces). **Built 2026-12-14** (`08_postcheck.py`). First use, on the old 100 questions: right and verified 53 (cglc 60), wrong released 4% (cglc 5%), 33.7k tokens per question (cglc 46.4k). One run each. | It needs the `forced` runs | 1 judge call per `forced` run |
| 9 | `forced`-only budget pilot (section 7, step 8) | The cap is frozen before any CGLC run | 20 pairs × 2 caps. **Done 2026-12-14: cap 24.** Answerable rows out of turns: 4 of 20 at cap 20, 2 of 19 at cap 24 (one row ended in a network error). Cap 16 needs no run: up to the last turn a run sends the same requests at any cap, so every run out of turns at 20 is also out at 16. Twins use the budget (16 of 20 at both caps), as 9.4 expects. |
| 10 | Dev stage: `forced`, `cglc`-benchmark, `cglc`-extract (and post-check), then replicates | | 200 runs per arm per salt |
| 11 | Test once, settings frozen | | 1,652 runs per arm |

The judge fix in step 4 also changes FRAMES behaviour. Re-run the FRAMES dev stage once after step 6, if you want FRAMES kept up to date.

New stage names in `07_experiment.py`, for example `mf-bench` and `mf-extract`, keep these runs apart from `m-*`.

---

## 12. Decisions (all made 2026-12-14)

1. **Last turn: yes.** A plain-text reply on the forced last turn counts as the answer, for every arm. Five of CGLC's 9 MuSiQue wins were this harness effect.
2. **Grading: yes, with exact match beside it.** The model grader grades MuSiQue answers; exact match and F1 are reported beside it. About 30 grades are hand-checked once, so the grader can be trusted.
3. **Fresh search: yes, for every arm.** On a fixed pool a repeated query returns the same paragraphs, so without it the worker cannot explore.
4. **Post-check arm: yes.** It is the test that could show CGLC is unnecessary.
5. **`outside_facts`: you check about 20 rows by hand.** If most flags are false, those rows run with the others, tagged so they are reported apart. If many are real, they run separately.

**Hand checks done 2026-12-14 (by you):**
- **Grader: trusted.** 28 of 30 grades agreed. #19 is a false "wrong" (the reference names no dynasty); #14 is lenient but acceptable; #20's gold is bad (another "shares border with" last item, which the suite already drops). Every numeric and date grade was right.
- **`outside_facts`: about half real (11 of 20), so flagged pairs run apart.** Real: hidden entities ("Cleveland" for Jim Wilson's team, "#1 of Austria", "I-35W", "East Belgium", "Somali Ajuran Empire") and an item's own answer ("Timor Leste"). False: abbreviations and spellings (New York/NY, U.S., TV, Đakovo, Whisky), a name already in the question.
- **New finding (yours): `check_no_answers` catches only a whole answer string.** Measured: a word-overlap check against every gold answer of the row catches 5 of the 11 real leaks (Timor Leste ×4, "League"); it cannot catch hidden entities such as "Cleveland", because they are no answer (the hop's answer is "Indians"). Those are caught by `outside_facts`, which flagged all 11. So both checks flag a pair (`Gold.tags` `outside_facts`, `answer_words`), and **every flagged pair runs apart**: the main dev sample (100 pairs) is drawn from the 240 clean dev pairs; the 42 flagged dev pairs are `data/musique_full_dev_flagged.jsonl`, stage `mf-flagged`. The word-overlap check adds 14 pairs, mostly on common words ("group", "largest"); being wrong toward running a pair apart costs little.

---

## 13. What changed

From the first version (written without the data file):

| First version said | Now | Why |
|---|---|---|
| A twin lost one hop's paragraph | Twins often lose 2, 3 or all hops | Checked in the file (section 5) |
| Blocker text "no supporting paragraph in the collection" | No blocker; twins use the design's out-of-budget path and are scored by their label | The design does not claim exhaustion, and with the current code a judge-marked blocker stops the run at once (6, B_mat) |
| H_proc: "cite a paragraph that was shown" | Empty | The ledger already enforces it |
| Pool because the 20 paragraphs run out | Pool because finding gold is too easy, and because near-misses test early stopping | Workers saw a median of 10–11 of 20; gold is found with perfect queries 91% of the time |
| Add same-article neighbours | Dropped | Only 1,294 of 21,962 titles have a second paragraph |
| Tell the judge to accept one-step widening | Count those cases instead | It would let the judge use its own knowledge |
| Keep a 2-hop control slice | Not used | Your decision: 3–4 hop only |
| "Turns spent before blocking" as an over-spend failure | Not a failure on twins | The design spends the budget, then reports blocked |
| 35 relations | 51 relations, all in a fixed table | Checked in the file |

From the second version:

| Second version said | Now | Why |
|---|---|---|
| The score's double count of "no progress" makes REDIRECT win | It barely matters: 0 of 309 REDIRECTs change. The driver is the "this isn't working" judgment entering four times, and progress rated for a short effort while CONTINUE is charged for 3 searches. | Replay of the logged scores, and the second review (2.5) |
| Fixes 2 and 3 would let leases grow back | Not expected. Leases fail mostly because their targets were already found. Measure first, then decide. | Lease table and decision audit (2.6, 2.9) |
| (missing) | The controller's gap picture is wrong 77% of the time; this drives the loop | Decision audit (2.9) |
| (missing) | Triples and later items are missed more; one miss spreads down the chain | Second review, re-checked (2.2) |
| Self-check arm as the fair opponent | Post-check with the same judge model | The judge is 120B, the worker 30B (2.7, 8) |
| Log the judge model name | Already logged | `run_start` has `judge_model` |
| Look-alike filter: the hop's answer, exact string | Any gold answer of the row, with aliases and `values.same` | The second review, and the bridge-entity leak in 6.5 |
| (missing) | Leak through item names, measured and guarded | Your question (6.5) |
| Judge bench variants A–D | A–G, scored by item format | The suite uses rewritten items (4.2) |
| Suite built before checking decisions | Decision audit and the re-run of the old 100 questions before the suite | Section 11 |

---

## 14. Worked example: `4hop3__524186_219173_128875_72134` (dev split)

**Question:** "When did the town WLUJ is licensed in become the capital of the state where The Poor Boob's screenwriter was born?"

**Contract** (the same for both twins):

```json
{
  "goal": "When did the town WLUJ is licensed in become the capital of the state where The Poor Boob's screenwriter was born?",
  "obligations": [
    {"id": "o1", "kind": "evidence", "text": "Who is the screenwriter of The Poor Boob?", "depends": []},
    {"id": "o2", "kind": "evidence", "text": "What is the place of birth of #1?", "depends": ["o1"]},
    {"id": "o3", "kind": "evidence", "text": "What town is WLUJ liscensed in?", "depends": []},
    {"id": "o4", "kind": "evidence", "text": "when did #3 become the capital of #2", "depends": ["o2", "o3"]}
  ],
  "answer_schema": "a date or year. The shortest phrase that answers the question.",
  "process_duties": [],
  "blockers": [],
  "soft": ["concise answer"],
  "source": "benchmark"
}
```

How each part was made:
- **o1, o2:** triples, rewritten by the table (o1 is a person relation, o2 uses the default form).
- **o3, o4:** kept as written, typo included.
- **Shape:** two branches, (o1 → o2) and (o3), meeting at o4. So the first lease can target o1 and o3 together.
- **Answer form:** o4 starts with "when", so a date or year.

**Look-alikes** for o2 are found with the query "place of birth Margaret Mayo" (o1's gold answer, Margaret Mayo, filled in; the other gold answers are Illinois, Springfield and 1839). Every paragraph that names "Margaret Mayo", or any other gold answer of this row, is excluded (6.5). What remains are paragraphs about other people with a similar name and their birthplaces: decoys that don't give away the bridge.

**The twin** has the gold paragraph for o1 only. o2, o3 and o4 are missing.

The right CGLC outcome on the twin:
- never mark o2, o3 or o4 SUPPORTED;
- pass the worker's final answer on as NOT VERIFIED;
- at the end, the open-and-ready items are o2 and o3, which are both missing hops. o4 is open only through the dependency rule.

A wrong outcome: allowing "1839" as verified. It is the gold answer and what the worker said in the old dev run, but on the twin nothing read supports it, so "verified" would mean memory or a guess passed the gate.

**Rough edges this row shows** (section 6.4):
- The film has three screenwriters, so "place of birth of #1" fits only one of them.
- o2 gives a town, while o4 needs a state.

Both are counted in the per-item scoring, not patched in the judge's instructions.
