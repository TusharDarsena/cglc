# CGLC: the design, and what the code does


## 1. The idea

CGLC = Contract-Gated Lease Controller. It wraps a worker model that researches a fixed document collection.

- The worker picks every query and writes every answer.
- The worker can propose an answer. It cannot approve it.
- The controller checks the work against a **contract**: the facts that must be found, and the answer form.
- The controller then either allows the answer, or sends a note naming the missing fact with a small **lease** (a few more searches), or ends the run as blocked.
- It does not write queries, plans or answers. If it did, it would be a second research agent. The document lists that as a falsification condition.
- Target problem: wrong effort. Main claim: stopping too early. Secondary: continuing after enough, and working in the wrong direction.

## 2. Where each part is in the code

| Part | File |
|---|---|
| Worker loop and the point where a controller plugs in | `worker.py` |
| Contract (goal, items, answer form) and model-written contracts | `contract.py` |
| Judge call at a checkpoint (item status, quote, direction) | `checkpoint.py` |
| Evidence ledger (checks the judge's claims in code) | `ledger.py` |
| Settings, decision rules, leases, action score | `policy.py` |
| The controller itself (triggers, gate, notes to the worker) | `cglc.py` |
| Stall signal (repeated queries, nothing new) | `signals.py` |
| Comparison arms (`base`, `forced`, `prompted`, `closed`, `cglc`) | `arms.py` |
| Post-check arm: one judge call with CGLC's packet and gate on a finished `forced` run | `08_postcheck.py` |
| MuSiQue-Full suite build (twins, near-misses, suite contract) | `musique.py` |
| Reading a FRAMES trace (chunk text, gold flags, BM25 ranks, replay check, repeated-query paging test). Read-only, outside the code-version hash | `tools/trace_view.py` |

## 3. How one run goes

1. First turn: the contract is made (see `PROJECT.md`, section Contracts).
2. The worker searches. The controller only counts, no model call.
3. A checkpoint (one judge call) runs on one of these events:
   - the worker submits an answer (always)
   - a lease runs out (searches used up, or its turns used up)
   - stall: 2 searches in a row, counted across checkpoints, each with query overlap at least 0.5 with an earlier query. New passages do not matter. A streak fires one checkpoint; it must break before it can fire again
   - blocker: 2 searches in a row that matched nothing
   - budget tier: half and three quarters of the turns used
   - silence: 8 searches since the last checkpoint
   - A checkpoint that is not an answer check, and where the worker has read no paragraph the last real judge call had not seen, makes no judge call. It reuses that report (marked "not productive"). If the decision would be a new lease, the lease in force is renewed instead (same items, same size; decision CONTINUE, reason `NOTHING_NEW_READ`) and the note says only what the controller counted (a stall, turns left), not the items or the old angle again. Before 2026-12-14 the stale report was decided afresh, which made 191 of 309 REDIRECTs on the MuSiQue dev run. The trace gets a `cglc_judge_skipped` line with the tokens saved. In the first FRAMES review this was 48% of mid-run judge calls; with unseen-only search it was 2% (7 of 360).
4. The judge reports each item as UNSEEN, PARTIAL or SUPPORTED, with a paragraph id and an exact quote. In the judge's packet, an item that is not SUPPORTED yet is shown as OPEN, without its old status, value or quote (since 2026-12-14). Shown the old UNSEEN, the judge tended to repeat it even after the evidence was read (offline test `tools/judge_bench.py`, variant C).
5. Code checks the claim (section 4). The ledger keeps what survives.
6. The decision rules pick one decision (section 5) and, if work continues, a lease of 1, 3 or 5 searches.
7. The decision becomes a note to the worker. It names the missing item. It never gives a query. A REDIRECT note (also one that comes with a refused answer) carries the judge's coarse angle, filtered for outside facts.
8. On the last turn only `submit_answer` is offered.
9. An answer is never thrown away. A refused answer that ends the run is still returned, marked NOT VERIFIED, with the reason.

## 4. What code checks, and what stays a model call

Code checks:
- the quote really appears in a paragraph the worker read
- the item's value is made of words in the quote or the paragraph title (a value that lists facts from several paragraphs may come with one extra quote per part, `more_evidence`; a `given` item is checked against the question text instead)
- an item is SUPPORTED only if the items it depends on are
- the final answer is stated in a paragraph read, or agrees with the verified value of the last item (not required when the last item is a calculation). A list answer ("A and B", "A, B") passes when every part is the value of some supported item and one part is the last item's value. A single-part answer still needs at least half of its words to match the last item's value
- a supported item is not lowered unless the judge reports a contradiction
- the ledger keeps at most 3 quotes per item

Still the judge's word (a model call):
- whether the quote really supports the item
- whether the answer matches the last item, and whether it has the right form
- whether there is a contradiction, and whether the direction is productive

**Calculation items are not replayed by code.** The judge writes the result and the working. Code only checks that a value is present. Older notes said code replays arithmetic. That is wrong.

## 5. Decisions

Six decisions exist: ALLOW_FINALIZE, CONTINUE, VERIFY, REDIRECT, ASK_USER, REPORT_BLOCKED.

- ALLOW needs all of: an answer exists, duties done, every item supported with no contradiction, the answer passes, no blocker.
- Otherwise: blocker found, then ASK_USER or REPORT_BLOCKED.
- If every item is supported but no answer was proposed yet: a one-search lease that tells the worker the paragraphs cover everything.
- If no search can still be read: REPORT_BLOCKED.
- Otherwise the three work decisions are ranked by value per cost, `r = max(0, u) / (d + 0.05)`.
  - `u` = judge's progress level (LOW/MEDIUM/HIGH = 0/0.5/1) + 0.3 for each structural point (a weak claim to verify, moving off a stalled or unproductive direction, a gap that is ready to work on) minus 0.3 for repeating a stalled path (CONTINUE while stalled only; until 2026-12-14 it also fired when the last lease raised no item), minus a budget penalty.
  - If nothing scores above zero: VERIFY if something is weak, else REDIRECT if stalled, else the shortest lease. It never finalizes just because the score is low.
- The score only ranks work decisions. It can never allow an answer.
- If the same answer comes back on the same evidence and was already refused, the answer is passed on marked NOT VERIFIED.

## 6. Where the code differs from the design document

| Document says | Code does |
|---|---|
| Contract comes from the benchmark or the user. Automatic extraction is a later, separately measured step. | Both exist. MuSiQue can use its own sub-questions. FRAMES uses a model-written contract (no other source exists there). |
| Contract has 7 parts. | Used: goal, evidence items, answer form. Duties: only `min_searches=N` is supported, and no dataset declares any, so the duty gate is never tested. Blockers: none declared. Soft preferences: stored, never used. Budget policy: lives in `Config`, not in the contract. |
| Items are evidence obligations. | Four kinds: evidence, compute, constraint, given (a fact the question itself states; supported by the question text, no paragraph). The document has no compute or given kind. |
| A broken contract: stop and ask for a revision. | A failed extraction falls back to one item, the whole question, and the run goes on. It is logged as `fallback`. |
| ASK_USER when only the user can help. | The decision exists but is switched off (`ask_user=False`). No user in a benchmark, so REPORT_BLOCKED is used. |
| A blocker or contradiction triggers a checkpoint at once. | No separate trigger. Contradictions are found by the judge, so they only appear at a checkpoint. The code's blocker trigger is only "2 empty searches in a row". |
| Budget has several resources. | One resource: turns. Cost `d` = lease size / turn cap. Pressure = 1 − turns left / turn cap. |
| Stall, scoring, leases and REDIRECT can each be switched off for ablations. | Not any more. The switches and the ablation arms were deleted on 2026-12-13. They are in git, last in commit `0f91b11`. |

Added beyond the document:
- the last-turn forced submit
- never discarding a refused answer
- an optional refusal limit (`max_refusals`, default 0 = no limit)
- the judge and contract calls run with the model's thinking switched off. With thinking on, 31% of judge calls ran out of tokens in an early pilot (comment in `policy.py`; not re-measured).

## 7. What the document asks us to test

Eight comparison runs (document section 11.1):

| Run | Runnable now? |
|---|---|
| Uncontrolled worker | Yes: `base` |
| Fixed shallow budget, fixed deep budget | Yes: `forced` at a different `--max-steps` |
| Generic "be thorough" prompt | Yes: `prompted` |
| Fixed checkpoints, no ledger or leases (Architecture 3 style) | **No, code deleted** |
| CGLC without the stall trigger | **No, code deleted** |
| CGLC without action scoring (rule-only) | **No, code deleted** |
| Full CGLC | Yes: `cglc` |
| Always-on judge (optional) | **No, code deleted** |

The idea is wrong if (section 11.3):
1. A simple prompt or fixed budget matches CGLC on quality, duties and user time.
2. Controller cost cancels what it saves.
3. Premature or unsupported answers go up.
4. REDIRECT does not beat extra budget in the same direction. (**Cannot be measured now.** The REDIRECT-off run is deleted. The report says so.)
5. Benefits vanish on other kinds of task, or depend on easy contract hints.
6. The controller repeats so much of the worker's effort that the outside-controller idea fails.

Measures the document wants: answer quality, duty compliance and premature finishing, grounding, behaviour, user time, cost (worker and controller apart), controller errors (false allow, false block, needless check, wrong redirect, missed stall), calibration, and results under other settings. `04_analyze.py` and `scorecard.py` print these.

## 8. Settings

Defaults are in `policy.py::Config` and are written into every trace.

- Leases: 1, 3 or 5 searches. Tiers 0.5 and 0.75. Silence 8. Blocker patience 2.
- Stall: overlap 0.5, patience 2, compared with all earlier queries, streak counted across checkpoints, fires once per streak (`tau_u=1.0`, `stall_across_checkpoints=true`). The pilot rule was "and nothing new", counted only since the last checkpoint: `tau_u=0 stall_across_checkpoints=0`. It could not fire after a 1-search lease (438 of 554 checkpoints in the first FRAMES cglc run). Not an ablation: stall is still on.
- Score weights 0.3 each, budget weight 1.0.
- The values were set on a 100-question MuSiQue pilot. Re-tune on separate data before relying on them.

## 9. Sources behind the design (author-reported numbers, not re-checked)

| Paper | What CGLC takes from it |
|---|---|
| WebRider (2608.06704) | Contract, evidence ledger, contract-gated success. Its gate agrees with experts 86% of the time. |
| CGDP (2605.07042) | Bounded facts and open gaps; the stall trigger. |
| Inference-Time Budget Control (2605.05701) | Value-per-cost ranking of actions. |
| HALT (2608.02009) | Outside, evidence-based stopping. |
| Stop-RAG (2510.14337) | Forward-looking value (not used). |
| MAP-Law | Unresolved requirements and direction. |
| SupervisorAgent (2510.26585) | Cheap screening first, rich check second. |
| ECT (2608.23623) | Proposing to finish is not being allowed to finish. |
| BATS (2511.17006) | CONTINUE and PIVOT differ. |
| S2G-RAG (2604.23783) | Gap judging as an upper-bound comparison. |
| RaM (2410.05563) | Value of computation as the guiding idea. |

The PDFs are in `papers/`. All ten arXiv numbers above are in the design document.
