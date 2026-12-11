# CGLC build plan (written 2026-12-11)

---

## 1. What the pilot told us (old baseline: Nemotron 3.5 Super 120B, cap 8 turns, max_tokens 2048)


### 1.4 Update: baseline rerun at max_tokens 8192 (2026-12-11, trace `runs/base8_..._145959.jsonl`) (VERIFIED)

Same 100 questions, same model, same prompt, cap 8, only `max_tokens` changed (2048 to 8192). 5.8 minutes, 481 calls, no errors, no rate limiting.

| | first run (2048) | rerun (8192) |
|---|---|---|
| Cut-off model calls (runs touched) | 26 (11 runs) | 1 run |
| Invalid turns | 5.2% | 0.4% |
| Capped | 26 | 25 (2-hop 3, 3-hop 9, 4-hop 13) |
| Premature | 19 | 19 |
| Over-executed | 24 | 22 |
| Exact match / F1 / contains | 46 / 0.54 / 52 | 45 / 0.53 / 50 |
| Tokens per question (in / out) | 9,446 / 2,184 | 8,810 / 1,879 |
| Gate | passed | passed (premature 19.0, CI 13-28; over-executed 22.0, CI 15-31; F1 0.53) |

---

## 2. What the doc's philosophy is, and the rules I derive from it

Read in full on 2026-12-11. Section references are to the docx.

| Doc principle | Why it exists (my reading) | Rule for the build |
|---|---|---|
| Contract is stable and supplied by benchmark or user (4.1) | If the controller writes its own obligations it sets the exam and grades it. Completion would be relative to its own opinion. | Contract is fixed per run. Extraction is allowed only as a separately measured component. |
| Finalization is always intercepted; the worker proposes, the controller authorizes (1, 5.1, 7) | Premature completion can be clean and confident, so it cannot be screened by cheap signals. | The interceptor exists in every CGLC arm even if overhead is reduced elsewhere (7.4). |
| Semantics only at events (3, 5.1) | A semantic call after every action costs more than it saves. | No model call except at a scheduler event. |
| Three functions never collapsed: hard obligations constrain, semantic sufficiency decides readiness, stagnation and value-per-cost decide what next (1, 5.4) | If one score does all three, a high value-per-cost can justify finalizing, or a low one can block a valid finish. | Code the gate, the stall trigger and the ranker as separate modules. The ranker can never allow finalization. |
| Controller names a coarse gap, worker chooses queries (3.3) | If the controller writes plans and answers it becomes a second research agent (falsification 6). | Enforce in code: the controller's output schema has no free-text query or answer field. Notes to the worker come from templates over structured fields. |
| Stagnation is local, not global exhaustion (2.1, 7.3) | Repeated queries and low novelty show a search hypothesis failed, not that nothing useful exists. | A stall ends the lease and starts a checkpoint. It never finalizes. |
| Exhausted budget is not success (7.3) | Otherwise "finished" gets confused with "completed". | At budget exhaustion with a false gate: `REPORT_BLOCKED` with the best partial draft, labeled as not authorized. |
| Fail-safe defaults (7.4) | Asymmetric costs: a false allow is worse than a false block under the lexicographic objective. | Unsure about a decisive unsupported claim: VERIFY, not finalize. Low-yield direction with an alternative: REDIRECT, not a bigger lease. |
| Lexicographic objective: quality, then process, then user time, then cost (1.1) | A cheaper answer that violates evidence or process is not preferred. | Report cost savings only conditional on no quality loss. |
| Everything logged: decision, gates, alternatives, controller cost (7.5) | So decisions can be audited, reproduced and challenged. | Every checkpoint writes a decision record to the trace. |
| Falsification conditions (11.3) | The design is a hypothesis. | Build the arms that could kill it (section 4). |

Where the pilot touches the doc (not changing the doc, flagging the tension): the doc's main claim is under-execution and keeps the finalization gate non-negotiable. The pilot says non-termination is larger for this worker and the gate has a small upside (≤11% fixable premature, 8 of 19 premature were right). Keep the gate (the doc requires it), but report honestly how much it moves.

---

## 3. Decisions made

| # | Decision | Reasoning | Status |
|---|---|---|---|
| D-1 | Contract source for MuSiQue v1 is benchmark-supplied: one obligation per hop, text = the sub-question with `#k` placeholders, answers and paragraph ids stripped. | Doc 4.1. Checked: 0 of 299 sub-questions in the 100 pilot questions contain an answer string not already in the question. | Decided by Claude on the user's delegation. **`CLAUDE.MD` still says "controller must never see anything taken from gold"; edit it as one visible change when coding starts.** |
| D-2 | New gold rule wording: never shown to worker or controller: answers, aliases, intermediate answers, `is_supporting`, `paragraph_support_idx`, any gold paragraph/article ids. Allowed: obligation texts built from the decomposition with answers removed. | The rule's purpose is to stop leakage of the answer or of where evidence is. | Same as above. |
| D-3 | Information-fair arm: give the worker the same obligation checklist in a note. | The contract carries information the baseline lacks. Without this arm a CGLC win could be only "had extra info". | Proposed, required. |
| D-4 | Controller model = same Nemotron 3.5 Super 120B as the worker. | Limited access; the doc treats the model as configuration (10.4); the controller sees only evidence and contract, not worker reasoning; citations are checked mechanically. Risk: shared blind spots (section 1.2 item 9). | Decided. Mitigation: E1 reports results separately on runs where the worker misread an entity. A smaller controller model is a later sensitivity check. |
| D-5 | FRAMES: start the corpus build and a baseline-worker probe now as a parallel track. Controller runs on FRAMES only after E1 and the gate work on MuSiQue. | The corpus build is independent of the controller and long-lead. The baseline probe can show there is no headroom before more work is spent. Interfaces must be dataset-agnostic from the start (source ids are strings like `doc#para`). | Decided. |
| D-6 | Controller calls: temperature 0, `max_tokens` 8192, cached. | Low variance; avoids the truncation problem found in the pilot. | Proposed. |
| D-7 | Stall streak resets after a checkpoint; the novelty history (set of seen paragraphs) persists. | Otherwise a stall fires again every step on the same repeated queries. The doc says stagnation "terminates the current lease", so a new lease starts fresh. | Proposed. |
| D-8 | Budget tiers are fixed in advance (e.g. 50% and 75% of turns), not tuned on results. | Doc 14.7 requires configuration to be logged and tuned only on held-out development data. | Proposed. Values still to choose. |
| D-9 | The run starts with an initial STANDARD lease of 3 searches, so the first checkpoint is a lease expiry, not a stall or a tier. | Doc 5.1 lists lease expiry as an always-on event and doc 3 says the controller grants leases; with no initial lease the doc's main scheduler does not govern the start. Rerun data (1.4 item 5): for the 15 capped runs with all gold in hand, an expiry after 3 searches comes before the stall trigger in 14 of 15 (mean 2.3 turns earlier) and already sees all gold in 9 of 15. Cost: 69 of 100 runs would reach an expiry checkpoint (44 of 75 submitted runs), roughly 70 extra checkpoints per 100 questions. | Proposed. Evaluate as an ablation against "first look at stall, tier or L_max". Measured on the same 100 questions, so it is not independent evidence. |


---

## 4. Experiment structure

### 4.1 Four elements, tested in dependency order, each offline before online

| | Question | Why it comes in this order |
|---|---|---|
| E1 Checkpoint | Can the semantic controller judge, per obligation, whether evidence is sufficient, without gold? | Everything else depends on it. Offline replay on saved traces isolates it. An online failure cannot be traced to a cause. |
| E2 Triggers | Does the scheduler look at the right moments? | Deterministic, testable with no model. |
| E3 Gate | Does intercepting finalization cut bad stops without blocking good ones? | Needs E1. |
| E4 Leases and redirect | Does next-step guidance recover stuck runs better than just more turns? | Needs E1-E3. Doc falsification 4. |

### 4.2 Three dataset steps

| Step | Data | Contract | What it measures |
|---|---|---|---|
| D1 | MuSiQue | benchmark-supplied | Upper bound: the doc's v1, contract as clean as possible. |
| D2 | MuSiQue | extracted from the question alone | The cost of not having a clean contract (doc: extraction "measured separately"). |
| D3 | FRAMES | extracted | Held-out task family (doc falsification 5). Only honest test of a contract-less setting: FRAMES has no decomposition. |



### 4.4 Metrics (doc 11.2, adapted)

- Authorized-correct vs partial: report exact match / F1 / "contains" separately for answers that were `ALLOW_FINALIZE`d and for `REPORT_BLOCKED` partial drafts. Never merge them.
- Quality: also "correct and supported" (doc defines Q as correctness plus evidence sufficiency), next to raw EM. Memorized-correct answers (8 of 100) will fail the evidence gate by design.
- Controller errors: false allow (allowed, gold missing or answer wrong), false block (rejected a draft that was exact-match correct), unnecessary checkpoint, wrong redirect, missed stall.
- Cost: worker calls and tokens; controller calls and tokens (separately); latency.
- Behavior: premature, over-executed, capped, repeated queries.
- Paired analysis on the same questions (McNemar-style sign test, already in `04_analyze.py`); cluster by question where relevant.
- Report across threshold variations (doc 14.7), not at one setting.

---

## 6. Modules, with the reason behind each

Module names follow doc section 6.

### M1. Contract compiler

- **Job:** build the stable contract K from the task, with provenance.
- **Why:** "done" must be defined by someone other than the party judged (doc 4.1, 7.2). Also makes sufficiency judgable per obligation, which gives judge-free labels.
- **Design (PROPOSED):**
  - One `Contract` type: `contract_id`, `goal`, `obligations[(id, text, depends_on, weight)]`, `answer_schema`, `blockers`, `budget_policy`, `provenance` (`benchmark` or `extracted`), `revision`.
  - `from_benchmark(gold)` for MuSiQue: obligation text = sub-question template; `depends_on` from the `#k` placeholders; weights equal; answers and ids stripped. A unit test asserts no gold answer, alias or paragraph id appears in the contract.
  - `from_question(question, client)` for D2/D3: one cached model call at temperature 0 that lists the facts needed, never answers, and returns `depends_on`.
  - `process_duties` empty for MuSiQue, so the process gate passes vacuously here. This must be stated in any write-up: the "separate process and evidence gates" ablation cannot be tested on MuSiQue.
- **Why `depends_on`:** hop 2 is the most common missing hop (20 of 32 never-complete runs). The gap named to the worker should be "obligation 2 needs the result of obligation 1".
- **Risks:** extraction may over- or under-split; benchmark sub-question text is odd (first hop is a relation string like `Elephant >> author`). The controller model can probably read it, but check.
- **Test alone:** on D2, compare extracted obligations to the gold decomposition (count, meaning). This measures extraction loss without running a worker.

### M2. Worker adapter and trace logger (mostly built)

- **Exists:** `worker.py` seam (`before_turn` returns a `Turn` with note, tools, forced, stop; `review_answer` accepts or rejects), `tracelog.py`, `Action` objects counting searches (leases will count these, not model turns: 128 of 498 model calls issued two or more tool calls).
- **Gaps (PROPOSED changes):**
  - Controllers cannot yet write to the trace. About 5 lines in `worker.py`.
  - `blocked` runs must carry the last draft answer as a partial.
  - Controller token usage is not recorded. Log each controller call's usage in the checkpoint event, and sum it in `metrics.py`.
- **The seam has no lease concept.** A controller can add a note, restrict tools, stop the run, or reject an answer. Leases, lease expiry and checkpoints must be built from those four moves; the plan does not add a fifth.
- **Design note:** if a controller rejects an answer on the last turn, the run ends `capped` with no answer. The controller must account for this (a rejection on the last turn must become `REPORT_BLOCKED` with the draft).

### M3. Deterministic guard and scheduler

- **Job:** decide when the controller looks, from the trace alone. No model calls.
- **Why:** doc 5.1. The pilot data (section 1.2 items 5-8) says the events fire early enough to act and the load is about 29% extra calls at most.
- **Retrieval unit:** the paragraph. Novelty (UPR) is measured on paragraph ids: the per-question `idx` on MuSiQue, a `doc#para` string on FRAMES. The doc asks for chunk identities; a paragraph or document id serves, and the stall trigger is one ablatable component.
- **Events and reason codes:** finalize request, stall (`signals.py`), lease expiry (actions since the lease was issued), budget tier, maximum silence (L_max actions without a checkpoint). One checkpoint per step at most, with all reason codes recorded.
- **State kept:** last checkpoint step, actions since the last checkpoint, stall streak (reset at a checkpoint, D-7), seen paragraph set (persists), active lease.
- **Test alone:** replay saved traces. Must be deterministic. Compare reason-code counts with the figures above.
- **Open:** tier values (D-8), L_max value.

### M4 + M5. Checkpoint assembler, semantic controller, ledger (the core)

- **Job:** at a scheduler event, produce a structured, cited judgment against the contract and update a bounded ledger.
- **Packet S_t (doc 4.2):** contract; previous ledger; the new paragraphs since the last checkpoint (with text); the draft if any; budget; active lease. Not the full history.
- **Output (one structured tool call, like `judge.py`):**
  - per obligation: status 0 / 1/2 / 1 (UNSEEN, PARTIAL, SUPPORTED), cited paragraph ids with the shortest supporting statement, contradiction flag (kept separate from support, doc 14.3);
  - whether the draft follows from the cited evidence;
  - direction label: productive, stalled, misdirected;
  - a coarse alternative target (an obligation id and a short phrase);
  - an uncertainty flag.
- **Mechanical validation (deterministic, after the call):** cited ids must be paragraphs actually shown; a SUPPORTED status with no citation is downgraded; inconsistent output is marked "no usable verdict" (as `judge.py` does now).
- **Ownership enforced in code:** the schema has no free-text query or answer. The note to the worker is built from templates over structured fields (obligation text, status, depends_on).
- **Ledger:** per obligation, keep the strongest direct receipt, a small number of corroborating ones (doc says "a small number"; "up to 2" is my PROPOSED value), and material contradictions (doc 4.3). Trivial on MuSiQue (≤4 obligations), matters on FRAMES (up to 15 articles). A receipt = source id, span or paragraph id, proposition, obligation links, checkpoint id.
- **E1 test (offline replay, labels need no judge):**
  - per-obligation label: was that hop's gold paragraph among those shown;
  - false-support rate (status SUPPORTED but gold paragraph for that hop not shown): the dangerous direction;
  - false-unsupported rate;
  - citation validity;
  - accuracy against the majority guess;
  - measured at three moments: stall step, submit step, end of run;
  - reported separately on the subset where the worker misread an entity or never found the bridge (shared-blind-spot test, D-4).
- **Go/no-go thresholds:** to be written into the file header BEFORE running, like the baseline gate in `04_analyze.py`. Suggested starting point: per-obligation accuracy at least 0.80 and false-support at most 10%. These are judgment calls and need the user's call.
- **Tension to report, not hide:** memorized-correct answers will be rejected by the evidence gate, by design (doc 1.1 defines Q as correctness plus evidence sufficiency).
- **Controller prompt must not leak:** it sees question, obligations, shown paragraphs, draft. Nothing from gold.

### Left to design in the same detail (section 9)

M6 finalization authorizer (gate), M7 effort policy and lease issuer, M8 offline evaluator and calibration.

---

# PART 2: DECISION MODULES, EVALUATION, CROSS-CUTTING

## 10. How one question runs, and the decision modules (M6, M7)

### 10.1 End-to-end flow on MuSiQue (PROPOSED; built on the existing `worker.py` seam)

1. **Setup (once per question).** `Task` goes in. Build the `Contract` (M1). Create one `CGLC` controller object for this run (the runner already makes a fresh controller per question). It holds: contract, config, ledger (empty), lease (none), counters, and the model client for checkpoint calls. Log a `contract` event and the controller config.
2. **Loop, as today** (`_Run.execute`): for each turn up to the cap:
   - **Before the turn: `before_turn(state)`.** The controller reads the searches executed since it last looked (`state.actions`), updates its cheap signals, and checks the scheduler events (stall, lease expiry, budget tier, maximum silence, last turn). No event: return an empty `Turn()` and the worker runs exactly as in the baseline. Event: run a checkpoint, make a decision, and return a `Turn` carrying a note (or `final`, or `stop`).
   - **Worker call.** Searches run as today and are logged.
   - **If the worker calls `submit_answer`: `review_answer(state, answer)`.** This is the mandatory finalization checkpoint. Cheap rule checks first, then (if they pass) a model checkpoint, then the gate. Return `None` to accept, or a rejection message that the worker sees as the result of its submit call.
3. **End.** Outcome is `submitted` (accepted), `capped` (cap reached; only possible in arms without CGLC's last-turn rule), or `blocked` (reported, not authorized; section 10.6).

Invariant to test: a CGLC controller configured to never intervene must send the worker the same requests as `base`. (That is the same check I ran on the refactor, with scripted fake model replies.)

### 10.3 M6: the finalization gate (doc 7.1, 5.5, 14.6)

**When it runs:** every `submit_answer` the worker makes, in every CGLC arm (doc 7.4: even a reduced-overhead controller keeps this).

**The five conditions** (doc: `ALLOW = C_terminal AND C_process AND C_evidence AND C_answer AND NOT C_blocker`):

| Condition | Definition on MuSiQue | Needs a model call? |
|---|---|---|
| C_terminal | The submitted answer is a non-empty string. | No |
| C_process | Every declared process duty is satisfied. MuSiQue declares none, so this is always true. Stated plainly: the process gate cannot be ablated here. | No |
| C_answer | Format only: single line, at most 20 words (configurable), does not start with "the answer is" or "answer:". Does not use gold formatting. | No |
| C_evidence | The checkpoint judgment, after validation, says: every obligation is SUPPORTED, no obligation has a contradiction flag, `draft_follows = yes`, and the `uncertain` flag is false. PARTIAL fails (doc 14.3: PARTIAL means "not adequately resolved"). | Yes |
| C_blocker | No unresolved material blocker declared in the contract. MuSiQue answerable questions declare none, so this is always false (no blocker). | No |

**Order (doc 5.5 steps 1-4):** deterministic conditions first (C_terminal, C_process, C_answer). If one fails, reject right away with its reason and spend no model call; the doc says to block finalization on an unmet deterministic duty before updating the ledger. Only if they pass, run the checkpoint, update the ledger, then evaluate C_evidence.

**Why every obligation is required and not a weighted share:** in a chain question each hop depends on the previous one, so a missing hop makes the answer unsupported whatever the other weights are. Weights `w_i` are used only for the progress measure (doc 14.3), not the gate. (A `decisive` flag per obligation would matter for FRAMES; add it only if D3 needs it.)

**Why `draft_follows` is part of C_evidence:** all obligations can be SUPPORTED while the worker answers something the evidence does not say. The pilot has 17 submitted runs with all gold retrieved and no exact match; about 10 are format differences (the gate must not chase those), the rest are wrong answers, such as picking the wrong spouse when two are mentioned. `draft_follows` is the only check aimed at those.

**Rejection (a failed gate is not automatically CONTINUE, doc 7.1):** the decision goes through the M7 procedure. The message the worker sees is built from templates (section 10.4), never contains the draft or any controller-written answer, and names one obligation and its status.

**Insistence rule (PROPOSED).** If the worker resubmits the same normalized answer with no new search since the last rejection, the controller returns `REPORT_BLOCKED` with reason `UNRESOLVED_GATE` and the draft as the partial. Reason: otherwise a disagreement burns every remaining turn rejecting the same answer; ending it early is cheaper and is honest. Ablate it (never-insist variant) if it turns out to fire often. Report how many runs it ends, and how many of those drafts were exact-match correct (these are the false blocks).

**Last-turn rule (PROPOSED).** On the final turn the controller offers only `submit_answer` and says it is the last turn. If the answer is accepted by the gate it is authorized. If the gate rejects it, or the worker does not submit, the run ends `blocked`, carrying the draft as the partial. This is the `forced` arm's behaviour plus the gate and honest labeling. Consequence worth stating: for any run that reaches its last turn untouched, CGLC and `forced` produce the same final answer, so any CGLC advantage over `forced` has to come from earlier interventions.

**Judge failure (no usable verdict, after one retry with a different salt):** treat as uncertain, which means the gate fails (doc 7.4: prefer VERIFY over finalize). Count it. If more than 5% of checkpoints have no verdict, flag the whole run set.

### 10.4 M7: decision procedure, leases and notes (doc 5.5, 5.6, 14.6; rule-only version)

The scoring formula is stage 6 and is not needed to run this. This is the doc's own "without action scoring" arm.

**Inputs after validation:** statuses `s_i` in {0, 1/2, 1}, contradiction flags `c_i`, `draft_follows`, `direction`, `redirect` (a kind and an obligation id), `uncertain`, the event reasons, whether the last lease made progress, and the budget state.

**Procedure (first match wins):**

| Step | Condition | Decision | Lease | Target |
|---|---|---|---|---|
| A | Finalize event and a deterministic condition failed | REJECT (reason code) | none | the failed condition |
| B | (judge runs, ledger updates) | | | |
| C | Finalize event, all `s_i` = 1, no `c_i`, `draft_follows` = yes, not uncertain | **ALLOW_FINALIZE** | | |
| D | Last turn, and C did not allow | **REPORT_BLOCKED** (BUDGET) | | |
| E | Finalize event, same answer resubmitted with no new search | **REPORT_BLOCKED** (UNRESOLVED_GATE) | | |
| F | Any `c_i` = 1, or any `s_i` = 1/2, or (all `s_i` = 1 and `draft_follows` is no/uncertain) | **VERIFY** | SHORT | lowest such obligation (for the draft case: the last obligation) |
| G | Stall in the reasons, or the last lease ended with no progress on its target, or direction is stalled/misdirected, and `redirect.kind` is not NONE | **REDIRECT** | SHORT | `redirect.obligation_id` |
| H | No draft, all `s_i` = 1, no `c_i` | **CONTINUE** with intent `PROPOSE_ANSWER` (G1) | SHORT | none |
| I | Otherwise | **CONTINUE** | STANDARD by default | first unresolved obligation whose dependencies are all SUPPORTED, else the first unresolved |

VERIFY comes before REDIRECT because the doc's fallback chain says "choose VERIFY when a decisive claim is weak or contested; otherwise REDIRECT when the current direction is stagnant" (14.6). ASK_USER is skipped: MuSiQue answerable questions never need a user.

### 11.3 Sample sizes and statistics (VERIFIED arithmetic; the discordant rate is unknown)

Paired exact-match test (McNemar), 80% power, two-sided alpha 0.05. "Discordant rate" is the share of questions where the two arms differ in correctness.

| Accuracy difference | d = 0.10 | d = 0.15 | d = 0.20 | d = 0.25 | d = 0.30 |
|---|---|---|---|---|---|
| 3 points | 870 | 1306 | 1742 | 2178 | 2614 |
| 5 points | 312 | 469 | 626 | 783 | 940 |
| 8 points | 120 | 182 | 243 | 304 | 366 |
| 10 points | 76 | 115 | 155 | 194 | 233 |

### 11.4 What counts as failing each falsification condition (doc 11.3)

| # | Condition | The test, and what a failure looks like |
|---|---|---|
| 1 | A simple prompt or fixed budget matches CGLC | Primary comparison against the best simple baseline. Failure: no gain on the primary endpoint, and no meaningful cost saving at the same exact-match level (descriptive, see non-inferiority above). |
| 2 | Controller overhead cancels the savings | Total tokens (worker + controller) and calls per question, and per correct answer, against `base` and `forced`. Estimated overhead before measuring: with the initial lease (D-9) about 1.7-2.0 checkpoints per question (about 70 expiry checkpoints, 75 at submit, plus stalls and tiers, per 100 questions) at 3,000-4,000 input and 1,000-2,000 output tokens each, against 10,690 worker tokens per question in the rerun: roughly +60% to +100% tokens. This is the largest threat to falsification 2; measure it first. Failure: total cost above `forced` without a quality gain. |
| 3 | Premature finalization or unsupported answers increase | Compare, for CGLC and `base`, the share of final answers made while gold paragraphs were missing. Failure: CGLC's share is higher. |
| 4 | REDIRECT does not beat extra budget in the same direction | `cglc` against `cglc-noredirect` and against cap-16 `base`. Failure: no difference. |
| 5 | Benefits vanish on held-out families or depend on easy contract cues | Run D1, D2 and D3. Failure: gain on D1 and none on D2 or D3. |
| 6 | The controller duplicates worker effort | Structural: notes contain only template text and contract text (tested). Quantitative: controller tokens as a share of worker tokens, and whether `checklist` matches `cglc` (then the controller added only information). |


---

## 12. Cross-cutting design

### 12.1 Configuration and run record (doc 14.7)

One `CGLCConfig` dataclass: stall settings, window, tier fractions, L_max, lease sizes, lease clipping rule, C_answer word limit, insistence on/off, event switches (stall, lease expiry, tier, silence, last turn), leases on/off, ledger carry-over on/off, redirect on/off, checkpoint model name, temperature, `max_tokens`, `ledger_corroborating_max`, later the lambdas and the LOW/MEDIUM/HIGH mapping. Written whole into the `run_start` event, so every arm's trace is self-describing and results over variations can be reconstructed.

### 12.2 New trace events (all append-only, in the same file)

- `contract`: contract id, provenance, obligations (text and `depends_on`), answer schema, budget policy. Never answers or gold ids.
- `checkpoint`: step; reason codes; shown paragraph ids; the raw judge output; each validation downgrade; the ledger after the update; the gate results (each of the five conditions); the decision; the rejected alternatives and why (rule-only: the rows of the procedure table that did not match); lease issued (id, intent, target, size, cap); remaining turns; controller usage (calls, prompt tokens, completion tokens, `finish_reason`). This is the doc 7.5 audit record.
- `lease`: id, issued at action count, cap; at expiry: support progress, contradiction progress, overshoot.
- Existing `note`, `answer_rejected`, `submit` kept. `answer_rejected` already carries the draft.
- `run_end` gains `partial` (the draft carried by a blocked run) and `reason` (BUDGET, UNRESOLVED_GATE, ...).

### 12.3 Determinism, cache and cost

- Controller calls use the same client, temperature 0, the shared response cache. A packet must serialize identically for identical inputs (sorted ids, no timestamps), or the cache never hits and re-runs cost money.
- `--salt` gives an independent replicate for both worker and controller.
- Unchanged turns are free on rerun; so are `forced` and cap-16 until they differ.

### 12.4 Errors

- A controller model call that fails raises the same error type the worker's calls do; `run_worker` already logs `run_end` with outcome `error` and re-raises, the pool retries the question once (another key), the trace's "later run wins" rule applies, and cached calls replay free.
- A controller bug (not a model error) is caught by the pool and marks the question failed. It must never silently allow finalization: the code path default is reject.
- No run may vanish: a test counts outcomes (submitted + capped + blocked + error) and compares with the number of questions.

### 12.5 Concurrency and rate limits

Each running question owns its controller object. Checkpoint calls go through the same keys and rate limiters as worker calls, so about 145 more calls per 100 questions raise request load by roughly 29%. The existing pool settings (rpm per key, concurrency per key) cover it; re-check the 429 counter after the first run.

---

# PART 3: BUILD SPECIFICATIONS

## 13. Per module: what to build, in what shape, and how it is tested

Names below are proposals. Sizes are estimates. Format follows `CLAUDE.MD` (problem, smallest change, new files and why).

### 13.1 `worker.py` (edit, small)

- **Problem:** the loop can end a run only as `submitted`, `capped` or a bare `blocked` (no answer). A controller cannot (a) end a run on the last turn when its gate rejects, carrying the rejected draft, (b) log events, or (c) see the draft.
- **Change:**
  - `RunState` gets `draft: str | None`, set by the loop whenever a controller rejects an answer.
  - `Turn` gets `final: bool = False`: "this is the last turn; if no answer is accepted, end `blocked` with the draft".
  - In `execute`: after `take_turn` returns no accepted answer and `turn.final` is set, `finish("blocked", state.draft)`; in the `turn.stop` path, `finish("blocked", state.draft)`.
  - `run_worker` hands the controller the run's `log` function (for example `controller.attach(run.log)`), and `run_start` records the controller config.
  - `RunResult` gets `reason`; `run_end` carries `partial` and `reason`.
- **Files:** `worker.py` only. No new files. About +20 / -3 lines.
- **Size:** small. The baseline sends identical requests (same fake-model test as before). It saves no model calls.
- **Tests:** the baseline-equivalence test; a scripted run where the gate rejects on the last turn ends `blocked` with the draft; non-bypass (13.9).

### 13.2 Contract builder (lives in `cglc.py`; `musique.py` is NOT edited)

- **Problem:** the contract (M1) needs obligation texts from the decomposition without answers, and today `sub_questions` lives only in `Gold`.
- **Change:** one function that takes a `Gold` and returns a `Contract` containing only: goal (question text is in `Task`), obligations (`id`, `text`, `depends_on` parsed from `#k`), answer schema, empty process duties, empty blockers. The function is the only place a gold-derived value crosses to the controller side.
- **Contract type:** a small frozen dataclass; where it lives is the only open question. It is needed by `cglc.py` and `musique.py`, so it goes in `cglc.py` and `musique.py` imports it, or both use a tiny shared definition. I would define it in `cglc.py` and have the builder for D1 live there too, taking `Gold.sub_questions` as an argument (so `musique.py` is not edited at all). That keeps `musique.py` free of controller concepts.
- **Size:** about +30 lines (in `cglc.py`).
- **Tests (must exist):** (1) for the 100 pilot questions, no gold answer, alias, intermediate answer, `paragraph_support_idx` or paragraph id appears in the serialized contract (extends the check already done by hand: 0 of 299); (2) `depends_on` matches the `#k` markers; (3) the contract of a question is identical on repeated builds.

### 13.3 `judge.py` (edit, medium): the checkpoint call

- **Problem:** the existing `judge_sufficiency` returns one yes/no verdict with no per-obligation status, no citations and no draft check. It stays (the existing `05_sufficiency.py` uses it).
- **Change:** add a checkpoint function beside it: build the packet, call the model once with a single tool, validate, return a typed result. Sections 13.3.1 to 13.3.4.
- **Size:** about +120 lines.

**13.3.1 Packet (what the model sees):**
- The question and the contract's numbered obligations.
- The search log: each query with its step.
- The paragraphs: those cited by the previous ledger, plus those first returned since the last checkpoint, each with its id, title and full text, in a fixed order.
- The previous ledger's receipts, in compact form.
- The worker's draft answer, if the checkpoint was triggered by a submit.
- Nothing else: no worker reasoning, no gold, no budget numbers.

**13.3.2 Prompt (draft; wording to be reviewed):**
"You audit a worker's research. You will see a numbered list of OBLIGATIONS (facts the final answer depends on; 'result of obligation k' means the answer to obligation k), the worker's SEARCH LOG, retrieved PARAGRAPHS (each with an id) and sometimes the worker's DRAFT ANSWER. Use only the paragraphs shown, never your own knowledge. For each obligation choose a status. UNSEEN: no paragraph addresses it. PARTIAL: something relevant is there but it does not settle the obligation, or it is about a different entity than the chain needs. SUPPORTED: a paragraph states the fact about the right entity; when the obligation uses an earlier result, that earlier obligation must itself be SUPPORTED and be the entity actually used. Cite paragraph ids and copy the shortest supporting phrase exactly (at most 25 words). Set contradiction true if two paragraphs disagree about the same fact. Say whether the draft answer follows from the cited evidence: yes, no, uncertain, or no_draft. Say whether the recent searches are productive, stalled or misdirected. If stalled or misdirected, give one redirect kind (RECHECK_EARLIER, NEW_ENTITY, REPHRASE_TARGET) and the obligation it concerns, otherwise NONE. Set uncertain true if you are unsure about any status. Report with report_checkpoint."

**13.3.3 Output schema (the tool):** per obligation: `id`, `status` (UNSEEN / PARTIAL / SUPPORTED), `contradiction` (bool), `receipts` (list of `paragraph_id`, `quote`); `draft_follows`; `direction`; `redirect` (`kind`, `obligation_id`); `uncertain`; optionally `predicted_progress` per action (LOW/MEDIUM/HIGH) when value-per-cost is enabled; optional `rationale` (at most 30 words, logged only, never shown to the worker). No field for a query, an answer or a plan.

**13.3.4 Mechanical validation (deterministic, after the call):**
- V1 Every cited paragraph id must be one of the shown ids.
- V2 Every quote must appear (case and whitespace normalized) inside that paragraph. This checks the model's citations without a second judge.
- V3 A SUPPORTED status with no receipt passing V1 and V2 is downgraded to PARTIAL; a PARTIAL with none to UNSEEN.
- V4 An obligation whose `depends_on` includes an obligation that is not SUPPORTED cannot be SUPPORTED (cap at PARTIAL).
- V5 The output must list every contract obligation exactly once; otherwise "no usable verdict".
- V6 If there is a draft and `draft_follows` is yes but some obligation is not SUPPORTED, set `draft_follows` to uncertain.
- V7 `redirect.obligation_id` must be a real obligation, else NONE.
- Every downgrade is logged; the downgrade rate is a reported metric ("how often the mechanical checks caught the judge").
- **No usable verdict:** retry once with a different salt, then treat as uncertain (gate fails).

**13.3.5 Extraction call for D2 and D3 (`from_question`):** one call, temperature 0, cached. Prompt: "List, in order, the separate facts that must be established to answer this question. Each should be answerable from one document. If a fact needs an earlier result, refer to it as #k. Do not give answers. Do not write search queries." Tool schema: a list of `{text, depends_on}`. Validated: dependencies point to earlier ids, count between 1 and 15. The extractor sees only the question (not the paragraphs).

### 13.4 `cglc.py` (new file; about 450 lines): the controller

- **Why a new file:** this is the whole CGLC controller (contract, ledger, scheduler state, gate, policy, leases). No existing file can hold it without mixing controller logic into the worker, metrics or judge. It is imported by `03_smoke_test.py` and `05_sufficiency.py`, so it already has two callers.
- **Contents and the reason for each:**
  - `Contract` and `Obligation` types and the D1 builder: M1.
  - `Ledger`: per-obligation status, contradiction, receipts; the bound rule (strongest direct receipt, up to 2 corroborating, plus contradictions); `update(validated_judgment)`; `diff(before, after)` giving support progress and contradiction progress (doc 14.3). Receipts store paragraph ids and quotes; paragraph text is looked up from the retrieved hits.
  - `Scheduler` (M3): holds the last checkpoint step, the index of the last processed action, the stall streak, the seen-paragraph set, the active lease. Method `events(state)` returns reason codes. It reuses `signals.search_signals` to compute the per-search Jaccard and novelty, and applies the streak and reset rule itself (the existing `stall_step` cannot reset). Test: with no checkpoints, the scheduler's first stall step equals `signals.stall_step` for any trace.
  - `Gate`: the five conditions; returns each result for the audit record.
  - `Policy`: the procedure table of section 10.4; returns decision, lease, target and the rejected alternatives.
  - `NoteBuilder`: the templates of section 10.4; the only code that produces text for the worker.
  - `CGLC(Controller)`: `before_turn` and `review_answer`, tying the above together, logging `checkpoint` and `lease` events with controller usage.
- **Controller rules enforced in code:** it never receives `Gold` or any gold-derived value other than the contract; it never builds text outside the templates; every error path defaults to reject; on the last turn it sets `Turn.final`.

### 13.5 `metrics.py` and `04_analyze.py` (edit, medium)

- **Problem:** metrics know nothing of the new outcome details, the controller's cost, or authorized vs partial answers; `04_analyze.py`'s rate table has no `blocked` row.
- **Change:** `Run` reads `checkpoint`, `lease`, `answer_rejected` and `run_end.partial/reason`; `RunMetrics` gains `final_answer`, `authorized`, `blocked_with_draft`, `controller_calls`, `controller_prompt_tokens`, `controller_completion_tokens`, `checkpoints`, `rejections`, `false_block`, `false_allow`, `no_verdict`, `validation_downgrades`. `04_analyze.py` adds the rows: blocked (reported, not authorized), authorized exact match, coverage, false allow, false block, controller cost, and a paired-comparison column for final-answer exact match.
- **Size:** about +60 in `metrics.py`, +40 in `04_analyze.py`. No existing output line is removed.
- **CLAUDE.MD rule:** `blocked` is already in `OUTCOMES`; the new rows must make sure no run disappears from the counts (test: row counts add up to the number of questions).

### 13.6 `05_sufficiency.py` (edit, medium): the E1 replay

- **Problem:** the replay judges "enough or not" for the whole question, without the contract, and compares to the set-level label "all gold shown".
- **Change:** a second mode that builds the contract (D1 or D2), replays the saved trace to a chosen moment, runs the checkpoint, and reports per obligation: status vs the label "this hop's gold paragraph was shown"; the confusion table; false-support and false-unsupported rates; citation validity (share of receipts passing V1/V2); and results split by (a) outcome and (b) the "worker misread an entity" subset (runs where the worker's stalled queries repeated an entity from an obligation whose gold paragraph WAS shown but a later one was missing; define it in code and print the member ids so a human can read ten of them). Keep the existing generic mode unchanged.
- **Size:** about +80 lines. No new file.
- **Go/no-go thresholds:** written in the file header before the run (section 17).

### 13.7 `03_smoke_test.py` and `arms.py` (edit, small)

- **Change:** register the CGLC configurations from 11.1 so `--arm cglc`, `--arm cglc-nostall`, `--arm cglc-noredirect`, `--arm cglc-gateonly`, `--arm fixed-checkpoint`, `--arm checklist`, `--arm thorough` work; they build a `CGLC` (or the small note-only controllers) with the right config. The contract for each question is built in `run()`, which already has the question's `Gold` (it does not pass it to the controller; it passes the built contract).
- **Size:** about +30 lines. The existing arms are unchanged. `arms.py` already exists; the CGLC class itself is in `cglc.py`.

### 13.8 Tests (the minimum, to be written together with each module)

| Module | Test |
|---|---|
| Contract | leak test; dependency parsing; build is repeatable |
| Scheduler | deterministic replay; equals `stall_step` when there are no checkpoints; one checkpoint per turn; reset after a checkpoint; tier and last-turn events at the right steps |
| Checkpoint | each validation rule (V1 to V7) with crafted bad outputs; no-verdict path; packet is byte-stable; the prompt and packet contain no gold fields |
| Gate | truth table over the five conditions; deterministic failures spend no model call; judge failure rejects |
| Policy | each row of the procedure table; lease sizes and clipping; progress calculation; insistence rule |
| Notes | every note equals a template filled with contract text and statuses; no note contains the draft or a controller-written answer |
| Loop | scripted worker plus scripted judge, full runs for allow, reject-then-allow, insist, last-turn reject, stall-redirect; the baseline-equivalence test with a controller that never intervenes; the **non-bypass test**: every accepted answer, including a submit that follows a search in the same message, the forced arm and the last turn, passed through `review_answer` |
| Accounting | outcome counts add up to the number of questions; controller usage in the trace equals the sum of the checkpoint events |

### 13.9 FRAMES (D3): worker environment, sketch only

- **Search tool:** the same BM25 scoring as `search.py`, but over one shared index of all paragraphs (pooled corpus), built once and shared across threads. `PoolSearch` is per-question; this is a second class, justified because a global index cannot reuse per-question construction.
- **Parameters to choose and pre-register:** paragraph length cap (about 200 words), top-k (5 as a start), turn cap (12 as a start; FRAMES has up to 15 articles). All UNVERIFIED until a baseline probe.
- **Scoring:** lenient contains-match with number normalization as primary, plus a hand-check of about 30 answers; optionally an LLM rater as in the paper (kappa 0.889 there).
- **Labels:** article-level only. Per-obligation accuracy cannot be measured on FRAMES, only "all gold articles shown" and answer correctness. The plan's E1 numbers apply to D1 and D2 only.
- **Oracle ceiling:** with the gold articles' text in the prompt, on about 100 questions, to measure the reasoning limit for this model.
- **Split:** about 200 development and the rest frozen, by hash of the question, before any tuning.

## 14. Order of work, with a check after each step

1. DONE: rerun of `base` at 8192 tokens, recorded in section 1.4. Optional: `forced` arm (about 25 new calls), a clean `--salt 1` replicate.
2. Edit `CLAUDE.MD` for the gold rule (D-2).
3. `worker.py` edits (13.1) plus the baseline-equivalence test.
4. Contract builder and its tests (13.2).
5. Checkpoint function and validation, with unit tests (13.3).
6. E1 replay (13.6). **Stop here if the pre-registered thresholds are not met.**
7. Scheduler and gate with tests (13.4, deterministic parts first).
8. `cglc-gateonly` online on the 100 development questions. Compare with `base` and `forced`.
9. Policy, leases and notes (full `cglc`), then `cglc-nostall`, `cglc-noredirect`.
10. Metrics and report rows (13.5) can be done earlier; they are needed from step 8.
11. FRAMES corpus and probe in parallel from step 3 on (section 5).
12. Fresh development questions (up to 200 more) for the first honest comparison; then the frozen test run, once.

## 15. What a reviewer should challenge hardest in Parts 2 and 3

- The gap resolutions in 10.2, especially G1 (the PROPOSE_ANSWER lease): is it a legitimate reading of the doc, or does it let the controller push the worker to finish?
- The insistence rule and the last-turn rule: do they produce an unfair gain or an unfair loss against `forced`?
- Whether the primary endpoint (exact match of the final answer, authorized or not) is the right choice, or hides what the gate does.
- Whether the mechanical checks (V1 to V7) are enough to stop the judge fabricating support, and whether quote matching is too strict for paragraphs with odd formatting.
- Whether C_evidence requiring every obligation SUPPORTED will reject too many correct answers on questions with ambiguous or noisy labels.
- Whether the contract builder for D1 hands the controller too much (the relation chain) even with the checklist arm as a control.

## 16. Risks added by Parts 2 and 3

1. **Rule-only decisions may be too crude.** Everything in M7 is a first-match rule table. If E4 shows no benefit, the cause may be the rules, not the idea. The doc's scoring stage is the next step; do not read a flat E4 as proof the design fails.
2. **Controller cost may exceed savings** (estimated +60% to +100% tokens with the initial lease, before measuring; capped runs use 42% of worker calls in the first run, so savings are possible but not certain).
3. **The gate may reject correct memorized answers** by design; the quality gain from rejecting unsupported answers has to outweigh the cost, and in a closed pool where answers are extractive it may be small.
4. **Judge sensitivity:** one model, one prompt. Results depend on wording; test small prompt variations on the development set.
5. **Contract style difference between D1 and D2:** benchmark sub-questions are terse (some are relation strings); extracted obligations will be natural-language sentences. Part of any D1-D2 gap may be style, not quality.
6. **Lease overshoot** (G5) makes SHORT leases weaker than they sound when the worker issues two searches per turn.
7. **FRAMES depends on an untested corpus build.**

## 17. Numbers to fix before the runs that depend on them (the user's call; none chosen yet)

Fill in and date these in this file before running the step they belong to.

| Item | Proposed value | Needed before |
|---|---|---|
| E1 per-obligation accuracy | at least 0.80 and at least 10 points above the majority guess | step 6 |
| E1 false-support rate | at most 10% | step 6 |
| E1 citation validity (quotes found in paragraphs) | at least 95% after the first prompt version | step 6 |
| E1 subset gap (worker-misread subset vs the rest) | not worse by more than 15 points | step 6 |
| Stall settings for the reported experiments | re-tune on development questions beyond the first 100 | step 9 |
| Tier fractions, L_max, initial lease, lease sizes, C_answer word limit | 50% / 75%, 5, 3 searches, 1 / 3 / 5, 20 | step 7 |
| LOW / MEDIUM / HIGH mapping, lambdas | 0 / 0.5 / 1, all 1 | before any scoring run |
| Primary endpoint and comparison | final-answer exact match, CGLC vs best simple baseline | before the frozen run |
| Test sample | 600 (200 per hop) | before the frozen run |
| Which simple baseline is "best" | decided on development questions | before the frozen run |
