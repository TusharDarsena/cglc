# CGLC brief (read this instead of the .docx)

Source: `Adaptive_Research_Depth_Final_Architecture_Corrected.docx` ("Final Architecture Decision Record", dated 27 Aug 2026). Fully read on 2026-12-10.
CGLC = **Contract-Gated Lease Controller**.

Reminder from the project notes: the doc is AI-written. Its core idea is sound; its parameters and requirements are design choices, not facts. The doc itself says the design "remains a project hypothesis until evaluated" and that all paper numbers are author-reported. Which parts are hard requirements for dataset choice is decided in `DATASET_SEARCH_NOTES.md` section 1, not here.

## The idea in 5 lines
1. A **worker** (an existing document/research agent) does the research. It picks its own queries, tools and drafts the answer.
2. A separate **controller** sits around it. The worker may *propose* to finish, but it cannot *authorize* itself to finish.
3. The controller checks the work against a **contract** (goal, required duties, required evidence, answer form, blockers).
4. It then decides what happens next: let the worker finish, or give it a short, bounded **lease** to keep working on one named gap, or stop with a blocked report.
5. It judges meaning only at certain events, not after every action, to keep cost low.

Problem it targets: effort miscalibration. Stopping too early, continuing after enough is found, or working hard in the wrong direction. It is not a general research planner and not a token-minimizer.

## Failure modes it addresses (doc section 2)
| Failure | What you see | Response |
|---|---|---|
| Under-execution | Plausible answer before required reading/verification | Mandatory check at every finalization request |
| Unproductive continuation | Repeated actions, low-yield retrieval after enough work | Lease expiry, stall trigger, semantic checkpoint |
| Misdirected effort | More work in the same direction does not close the gap | REDIRECT to a coarse new target |
| Unsupported certainty | Fluent answer with no traceable evidence | Evidence receipts + answer gate |
| Resource/access failure | Task cannot be done with the tools/budget | ASK_USER or REPORT_BLOCKED; never call it success |

Priority from the project notes: under-execution is the main claim, over-spend second.

## The contract K (7 fields)
`K = (g, H_proc, H_evid, S_soft, B_mat, A_schema, B_policy)`
- g: goal
- H_proc: hard process duties (e.g. "must inspect all three designs"); some are machine-checkable
- H_evid: evidence obligations (e.g. "support every decisive comparison with document evidence")
- S_soft: soft preferences
- B_mat: material blockers (missing file, inaccessible page, contradictory requirement)
- A_schema: required answer form
- B_policy: budget and escalation policy

Version 1: hard obligations come from the benchmark or the user. Automatic extraction is a later, separately measured extension. Notes say the minimum for a first study is goal + checkable obligations + answer form.

## Who owns what
- Worker: exact queries, tools, reading order, local reasoning, drafting the answer.
- Controller: interprets the contract, authorizes finalization, sets lease length, names the target gap and the allowed action family, and makes the decision. It does NOT write the plan or rewrite the answer; if it did, it would become a second research agent and the premise breaks (this is one of the doc's falsification conditions).

## Runtime in plain steps
1. Always on and cheap: raw trace of actions and sources, action fingerprints, budget counters, deterministic guards. No semantic reading here.
2. A **semantic checkpoint** (an LLM call by the controller) runs only on these events:
   - the worker asks to finalize (always)
   - a lease expires
   - persistent structural stall (p rounds in a row)
   - a material blocker or contradiction (immediately)
   - a budget tier is crossed
   - maximum silence (after L_max actions with no checkpoint, a safety net)
3. At a checkpoint the controller updates a bounded **evidence ledger** and returns a structured judgment: sufficiency, open gaps, need to verify, recent progress, whether the current direction is productive, a possible alternative direction.
4. It emits one decision and, if the work continues, a lease.

## The six decisions
| Decision | Meaning |
|---|---|
| ALLOW_FINALIZE | All gates pass; worker may write the final answer in the required form |
| CONTINUE | Current direction is productive; bounded lease on named gaps |
| VERIFY | A decisive claim is weak, contested, or a contradiction exists; worker chooses how to check |
| REDIRECT | Useful work remains but the current direction is low-yield; worker replans around a coarse new target |
| ASK_USER | A needed ambiguity/requirement can only be resolved by the user |
| REPORT_BLOCKED | Access, budget or missing input prevents completion; return a transparent partial report, never labelled a success |

A failed gate does not automatically mean CONTINUE. The right response may be VERIFY, REDIRECT, ASK_USER or REPORT_BLOCKED.

## The finalization gate (four gates, all must pass)
`ALLOW = C_terminal AND C_process AND C_evidence AND C_answer AND NOT C_blocker`
- C_terminal: a final candidate answer exists
- C_process: the declared hard work duties are done
- C_evidence: decisive claims have enough evidence relative to the contract
- C_answer: the output is usable and matches the schema
- C_blocker: unresolved material condition (must be absent)

Process and evidence are kept as separate gates by design. The project notes call that an untested design opinion, so it is an ablation, not a requirement.

## Decision order (doc section 14.6, normative)
1. If every completion gate passes -> ALLOW_FINALIZE.
2. Else if only the user can supply what is missing -> ASK_USER.
3. Else if the task cannot be completed under available access/budget -> REPORT_BLOCKED.
4. Else rank the feasible non-terminal actions {CONTINUE, VERIFY, REDIRECT} by value-per-cost `r = max(0, u) / (d + eps)` and pick the best.
5. Issue a bounded lease.

If all non-terminal actions score non-positive while the gate is still false, never finalize just because value is low. Fallback: VERIFY if a decisive claim is weak, else REDIRECT if stagnant and an alternative exists, else the shortest safe lease on the top unresolved obligation, else ASK_USER/REPORT_BLOCKED.

The score `r` is only a ranking aid among allowed non-terminal actions. It can never override a gate or authorize finalization.

## Leases
A lease = permission for a bounded number of substantive actions on one coarse intent, with an expected-progress test. Sizes: SHORT = 1 action (verification, redirect, near-final, high uncertainty), STANDARD = up to 3 (default), EXTENDED = up to 5 (early work, several independent items, low budget pressure). A finalize request, blocker, contradiction or persistent stall ends any lease early.

## Structural stall trigger (adapted from CGDP; the doc renamed "exhaustion" to "stagnation")
- `J_t` = max Jaccard similarity between the tokens of the current action and recent actions (window W)
- `UPR_t` (unique passage rate) = (# chunks in this retrieval not seen before) / max(1, # chunks in this retrieval)
- Stagnated = for p consecutive rounds, `J >= tau_J` AND `UPR <= tau_U`
- Effect: ends the lease and forces a semantic checkpoint. It does NOT mean the task is done and never authorizes finalization.
- Needs: action text for similarity AND retrieved chunk identities. The project notes say chunk IDs are not mandatory; page/URL/doc IDs can serve, and this trigger is one ablatable component.

## Evidence ledger
Bounded per obligation (keep the strongest direct receipt, a few independent corroborating ones, and material contradictions). A receipt = source ID, span or retrieval ID, the proposition, linked obligations, relation/strength, checkpoint ID. Per-obligation support `s_i` is 0 (UNSEEN), 1/2 (PARTIAL) or 1 (SUPPORTED), plus a separate contradiction flag `c_i`. Progress is reported as two separate numbers: support gained and contradictions resolved. Retrieval novelty is not counted as semantic progress.

## What the doc does and does not claim
- Claims: the worker cannot bypass the finalization interceptor; every decision and gate result is logged; machine-checkable duties are enforced; completion is relative to the declared contract; stall and value-per-cost signals are explicit and ablatable.
- Does not claim: that the contract captures real user intent, that evidence is globally exhausted, optimal stopping, or per-answer truth.
- Forbidden inference: repeated queries plus low novelty show the current search stalled, not that no useful evidence exists elsewhere.
- Running out of budget/access with a gate still false is REPORT_BLOCKED (or asking for more authority), never a successful finalization.
- If the contract is internally inconsistent: stop and ask for revision. If the controller is unsure about a decisive unsupported claim: prefer VERIFY over finalize. If controller overhead exceeds what it saves: reduce checkpoint frequency but keep the mandatory finalization interception.

## Version 1 scope and configuration (doc section 10)
- Scope: fixed-corpus multi-document comparison, document QA, specification audit. Open web is deferred.
- Contract source: benchmark or user-confirmed.
- Controller: structured LLM call at checkpoints, low-variance schema. No training needed for the first prototype.
- Leases 1/3/5 actions. All parameters logged.
- Build order: (1) contract schema with benchmark-supplied duties, (2) wrap one worker with an append-only trace and a finalization interceptor, (3) deterministic guards, budgets, finalization events, Jaccard+UPR trigger, (4) checkpoint assembly and a structured controller response with receipt citations, (5) the conjunctive finalization gate (before any value-per-cost ranking), (6) leases and CONTINUE/VERIFY/REDIRECT, (7) the logged action scorer with transparent coefficients, calibrated only on held-out trajectories, (8) offline evaluation and ablations before anything else.
- Deferred: automatic contract extraction, learned continuation value, calibrated false-allow bounds, open-web research, controller-written redirect plans.

## Evaluation the doc asks for (section 11)
Arms (8): uncontrolled worker; fixed shallow budget; fixed deep budget; generic "be thorough but concise" prompt; fixed-checkpoint controller (Architecture 3 style, no ledger/leases); CGLC without the stall trigger; CGLC without action scoring (rule-only); full CGLC. Optional: an always-on rich semantic judge as an overhead upper bound. (The notes say a first study can use 3-4 arms and use steps/tokens/calls as proxies.)

Metrics: outcome quality; process compliance and premature completion; grounding (claim-to-receipt support); behavior (needless continuation, repeated actions, redirect recovery); user time; system cost (worker/tool/controller tokens, calls, money, latency, reported separately); controller errors (false allow, false block, unnecessary checkpoint, wrong redirect, missed stall); calibration. Also: report results across threshold and coefficient variations.

**Falsification conditions (the idea is wrong if):**
1. A simple prompt or fixed budget matches CGLC on quality, obligations and user time.
2. Controller overhead cancels the time/cost saved.
3. Premature finalization or unsupported answers increase.
4. REDIRECT does not beat simply giving more budget in the same direction.
5. Benefits vanish on held-out task families or depend on easy synthetic contract cues.
6. The ledger/controller duplicates so much worker effort that the external-controller premise fails.

## Section 14 math (normative where it conflicts with earlier shorthand; the notes treat the coefficients as arbitrary and unvalidated)
- Budget pressure `rho = 1 - min over resources of clip(remaining/initial, 0, 1)`. Action cost `d(a) = sum_j omega_j * predicted_use_j(a) / B_j` (weights sum to 1). Penalty `Pi = lambda_b * rho * d`.
- Predicted progress `Delta_hat` in {0, 0.5, 1} from LOW/MEDIUM/HIGH, mapping fixed before touching a test set.
- Structural adjustment `Psi = lambda_v*V + lambda_r*R + lambda_g*G - lambda_l*L` (verify weak claim, move off a stalled direction, target a high-priority gap, risk of repeating the stalled path; each in [0,1]).
- `u = Delta_hat + Psi - Pi`, `r = max(0,u) / (d + eps)`.
- Configurable and must be logged: tau_J, tau_U, p, the window, obligation weights w_i, resource weights omega_j, lambdas, expected action costs, lease caps, checkpoint model.

## Sources and what each contributes (all author-reported, treat as leads)
- WebRider (arXiv 2608.06704): stable intent contract, evidence ledger, contract-gated success. (Its audit: a strong agent terminated on 99.2% of tasks but passed all gates on 38.8%.)
- CGDP (2605.07042): bounded facts/open gaps and the programmatic stall trigger.
- Inference-Time Budget Control (2605.05701): value-per-cost ranking of actions.
- HALT (2608.02009): external, evidence-relative stopping with correction in both directions.
- Stop-RAG (2510.14337): forward-looking continuation value (not used in version 1).
- MAP-Law: unresolved requirements, evidence links, direction awareness.
- SupervisorAgent (2510.26585): cheap screening, then selective rich inspection.
- ECT (2608.23623): proposing to finish is separate from being authorized to finish.
- BATS (2511.17006): CONTINUE vs PIVOT are different; cheap budget visibility.
- S2G-RAG (2604.23783): rich gap judging as an upper-bound comparator.
- RaM (2410.05563): value-of-computation as the guiding objective.

## What a dataset must give CGLC (link to the project notes)
To run the loop you need: a worker we can run on a fixed corpus; checkable obligations (gold supporting facts, sub-questions, rubric items or a required document list); gold answers scored without the controller's own judge; room for both premature finalization and wasted effort at several steps; blocked/ask cases (can be synthesized). The doc's earlier architectures (A1 coverage, A2 MAP-like graph, A3 fixed checkpoints, informal A4) were rejected and are only history; do not reopen them.
