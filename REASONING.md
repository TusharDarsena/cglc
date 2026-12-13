# Why CGLC is built this way, and what to try after

Checked against the code on 2026-12-14. The design and code map are in `CGLC.md`. The setup, data and results are in `PROJECT.md`.

**What is verified and what is not.**
- The literature points (section 4) were reported by agents that read the papers. Nobody re-checked them. Treat them as unverified.
- The "failure type to rescue" table (section 3) is a guess from early pilot runs. Those runs are gone from the repo.
- Statements about the code (section 6) were checked against the code on 2026-12-14.

## 1. The questions

1. How does a controller know the worker's research is not enough?
2. What does it do once it knows?
3. How much does that help?

Does the architecture document answer these? If it does not, does the literature? If neither does, we work it out ourselves. The answers below are in that order.

## 2. How the design answers them

**How it knows.** It never asks "is the worker wrong?". The controller would have to know the truth for that. It asks something it can check against text: does every required fact in the contract have a supporting quote?
- "Not enough" means an item is still UNSEEN or PARTIAL.
- "This direction is not working" means no item changed status during a lease.
- It only looks at events: the worker asks to finish, a lease ends, a stall, a blocker, a budget tier, or too long since the last check.

**What it does.** CONTINUE, VERIFY and REDIRECT each hand out a short lease (1, 3 or 5 searches) and a note naming the missing item. The worker still writes its own query. When all gates pass, it allows the answer.

**How much it helps.** The design document gives no argument for why a note helps. It calls its score a "proxy". It admits that the evidence on failed certificates does not say which recovery to pick. So the rescue is an assumption and the project exists to test it.

**The one place the design is weak: who says an item is supported.** The document says "the semantic controller updates evidence status" and leaves reliability to later checks. We use a mix of a model and code:
- The judge returns a value and an exact quote for each item.
- Code checks that the quote is in a paragraph the worker has read and that the value is made of words from the quote or the paragraph title.
- Code checks that an item depending on another is only supported when that one is.
- A calculation item only needs a non-empty value. **Code does not replay the arithmetic.** (An older note said it did. That was wrong.)
- Only "does this quote support this item" remains a model call. This limits how far the judge can be trusted. It does not remove it.

## 3. The four things a controller can do

1. Tell the worker something ("item 2 has no support").
2. Stop it, or force an answer.
3. Change what a search returns (for example, more results).
4. Change what is reported ("unverified" or "blocked").

The contract's only job is to make the first one specific. With no contract the controller can only say "you are stuck" or "stop".

Which rescue fits which failure (a guess from early pilot runs, not a result):

| What went wrong | Rescue | How sure |
|---|---|---|
| Worker has everything but never answers | Force an answer (2) | The biggest group. The `forced` arm does this. |
| Worker has everything and picks the wrong answer | "Quote the sentence that supports this" (1) | Unproven |
| Worker gave up with a step unfound | Name the missing step (1) | Weak. Few cases were fixable even with ideal queries. |
| The needed paragraph never ranks high enough, whatever the wording | Return more results (3) | Plausible. This idea is ours, not from a paper. |
| Worker loops on one paragraph | Note (1) | Weakest. The one case checked got out by itself. |
| No turns left | Nothing can be rescued. Report "unverified" (4) | Certain |

## 4. What the literature does (unverified)

Each paper answers four questions differently: who writes the yardstick for "enough" and when, who judges against it, what goes back to the agent, and how it was tested.

**Who writes the yardstick**
- HALT writes claims from the question alone, with one prompt to a 3B model, before searching. They match gold weakly (F1 0.455 on HotpotQA). On MuSiQue its stopping savings shrink from -20% to -2%.
- WebRider compiles contracts but checks only their structure, not whether they are right.
- ECT does not say who writes its contracts.
- Nobody has measured contract quality.

**Who judges.** Two recipes work: train a small verifier on labelled data (HALT, S2G-RAG), or make the check mechanical (ECT). A plain prompted judge is the weak spot:
- WebRider's gate agrees with experts 86% of the time (kappa 0.72).
- ECT's prompted critic wrongly kept going on 18 of 36 clean cases.
- S2G-RAG's untrained judge scored 4.1 exact-match points below its trained one.

**What goes back to the agent**
- HALT: only "keep going".
- CGDP: saved state, or a forced answer when stalled.
- S2G-RAG and MAP-Law: the controller writes the next query, so there is no agent to obey.
- Budget Control: one instruction per turn (search, decompose or answer). Its DECOMPOSE note ("identify the missing bridge fact and write one precise query") is the closest thing to a lease.
- SupervisorAgent: a cheap non-LLM rule first, then a closer look. It caps guidance at 2 per sub-task. It says interrupting an agent one step from finishing is almost always wrong.

**What was measured**
- Forcing an answer (CGDP) is the only rescue measured on MuSiQue: -2.6 to +5.7 points, depending on the pipeline.
- S2G-RAG: removing the judge drops EM from 43.3 to 27.5. Its baseline has no gap control, so this does not show it beats a worker that already searches well.
- Budget Control: MuSiQue EM 0.26 to 0.36 over a budget-aware baseline. Its tests remove parts of the scoring, not DECOMPOSE. A code-only answer-form fixer gave about 42% of the gain.
- HALT: stopping at 3 loops is about as good as the full budget. Its gain from forced continuation (+3.6 to +4.3 EM on MuSiQue) was not compared with "force the same extra loops with no verifier".
- BATS: much of the gain comes from carrying on after a "success" verdict and then choosing among answers (24.6 against 18.7), not from better stop decisions.
- WebRider: moving all finishing to the top layer made things worse (38.8 to 32.9). Its authors say a clean interface does not make a better live controller.

**Across papers**
- Nobody tested whether a worker obeys "this is missing". That is exactly CGLC's REDIRECT.
- No paper has a placebo for "the agent merely got an extra message".
- Every paper tunes its thresholds on the data it reports.
- SupervisorAgent's tests rest on about 165 tasks, so one task is 0.6 points.

The ten papers' arXiv ids are in `CGLC.md` section 9.

## 5. Why build it as written (the reasoning you accepted)

You accepted three points:
1. A model judge will make mistakes. The design limits this: each judgment needs a quote that code checks, and the gates only claim "supported according to this contract", not "true".
2. Letting the worker choose how to act on a note is sensible.
3. So build it as written, then improve it.

The reasons behind it:
- **The central question can be checked.** "Does each required fact have a quote?" can be tested against text. "Is the worker wrong?" cannot.
- **The ownership split matches the papers.** Gains in the papers are in gating the stop. A worker writing its own query is the shape of Budget Control's DECOMPOSE note. It also stops the controller becoming a second research agent, which the document lists as a falsification condition.
- **Neither paper recipe fits, so ours is a hybrid.** We have no labels to train on, and code cannot check every item. So the model judges and code checks the quote.

**The strongest arguments against it:**
- The rescue is unproven. Nobody tested obedience to a gap note, and the document does not say why it helps.
- The judge is noisy. Here it is the same model as the worker, so they share blind spots. To check a chain the judge must resolve the entities, so it partly solves the question itself.
- Contracts made from MuSiQue's sub-questions hand over the decomposition and the number of hops. Any win there is overstated.
- Stop-style rescues gain 1 to 6 points in the papers, and a fixed cut-off is already a strong baseline.
- Moving the stop decision to a controller made WebRider worse.

So "decent as is" means the reasoning behind the skeleton holds and is worth testing. It does not mean any part is proven.

**The first FRAMES run (`PROJECT.md` section 7) is in line with "small gains over a strong baseline".** `forced` and `cglc` both get 84% right. CGLC cuts wrong answers released from 12 to 3 and premature finishes from 24 to 16, and holds back correct answers it could not verify (84 against 69 released). It costs about twice the tokens. One run per arm: not analysed.

## 6. What to try after, and where each stands

**A. Measure the weak parts first (design unchanged)**

| Test | Status |
|---|---|
| Judge error rate on labelled item and evidence pairs from MuSiQue's gold sub-questions (with the paragraph, without it, with only a distractor, about 300 cases) | Not done |
| Contract quality: extracted contracts against MuSiQue's sub-questions | The side-by-side print exists (`03_smoke_test.py --contracts-only`). Nothing scores it. The old pass bar (80% matching hop counts) was one session's own guess. |
| A different model for the judge and the contract writer | Possible in code (`judge_client` in `cglc.py`). The runner never passes it, so the judge is the worker's own model. |

**B. Rescues against each other, on the same questions**

| Rescue | Status |
|---|---|
| Note only, worker writes the query | Built. This is `cglc`. |
| Force an answer (the CGDP way) | Built. This is `forced`. |
| Controller writes the query from the missing item (the S2G way) | Not built. It breaks the ownership rule. The document lists "controller-written redirect plans" as deferred. |
| Code-only answer-form fixer, no model call | Not built |
| Wider results for a stalled query | Not built |
| Perfect-detection probe: replay runs from the cache, step in at turn k, message uses only contract information. If a rescue fails with perfect detection, no detector will save it. | Not built. Rule of thumb from an earlier session: a rescue earns a place if it fixes at least 3 runs and at least twice as many as it breaks. |

Keep the ownership rule (the worker writes its own queries) in the first full test. An earlier session suggested testing the controller-written query later, because the only rescue with strong measured gains breaks that rule.

**C. Make the judge better**
- Train or calibrate it (the HALT and S2G approach). Needs labels. Not done.
- A different judge model. See above.
- More checks in code. The answer-appears-in-the-text check is built (`ledger.py::_grounded`). The answer-form check is still judge-only.

**D. Controls that make a later win mean something**

| Control | Status |
|---|---|
| Generic "check every fact" prompt | Built. This is `prompted`. |
| A fixed cut-off at N loops | Built. The turn cap, the same for every arm. |
| Reject once with a generic message (the placebo for "got an extra message") | Not built |
| "Plan first": contract shown at the start, no gate | Not built |
| Closed book (no search) | Built. `closed`. Not run on FRAMES. |

**E. The document's own deferred items:** learned continuation value (Stop-RAG), calibrated false-allow bounds, open-web research, controller-written redirect plans. Automatic contract extraction is built.

**F. Pruning.** An earlier outside review (13 Sep) said to remove numeric action scoring from the required path and use one fixed lease size. The 1/3/5 leases barely fit an 8-turn cap, so they could not be tested fairly there. The caps are now 16 and 20. The arms that tested this (`cglc-noscore`, `cglc-fixed`) were deleted on 2026-12-13 (`PROJECT.md` section 3), so this is currently not testable. Restore them from commit `0f91b11` if the pruning question comes back.

## 7. How to read results

- Compare `cglc` against `forced`, never against `base`. Forcing an answer on the last turn is a free gain on its own, so `base` makes any controller look better than it is.
- A MuSiQue win with benchmark contracts overstates (the worker is handed the decomposition). A FRAMES win with extracted contracts includes the extractor, with nothing to separate them.
- One run per arm cannot separate a real gain from noise. Run `f-replicates` / `m-replicates` for the noise floor.
