CGLC: WHY IT IS BUILT AS WRITTEN, WHAT TO IMPROVE AFTER, AND WHAT THE LITERATURE DOES
(standalone handoff, written 12 Dec 2026)

0. ORIENTATION
CGLC = Contract-Gated Lease Controller. An external controller around a worker LLM that researches a fixed document pool. The worker writes every query and every answer. The controller only decides whether the worker may stop. It checks the work against a contract (the facts that must be established), then either allows the final answer or sends a note naming what is missing, with a bounded "lease" of searches (CONTINUE / VERIFY / REDIRECT).
Source: the user's architecture document (Adaptive_Research_Depth_Final_Architecture_Corrected.docx, 27 Aug 2026). It is AI-written and calls itself a hypothesis.
The user decided to build the whole architecture as written first and improve it afterwards. Do not propose a "v1" or "v2". Do not use CGLC_BUILD_PLAN.md; the user distrusts it.
How to discuss this with them:
- Plain words, short answers.
- A reason for every choice, plus the strongest argument against it.
- Answer mechanism questions from the architecture and the literature, not from pilot numbers. They got angry when "how does the controller know something is wrong?" was answered with results from their 100-question pilot.

1. THE QUESTIONS AND THE ANSWER REACHED
The user asked: how is a problem identified, what makes the controller know something is wrong, what does it do once it knows, and how much does that help? Does the architecture have reasoning for this? If not, does the literature? If not, we make something ourselves.
Verdict reached:

| Question | Architecture doc | Literature | Ours to make |
| How does it know? | Partly. It says what to compare, not how to judge reliably | Yes, two recipes, neither fits as-is | A judge that gives quotes, plus code checks |
| What does it do? | Names the gap and the worker replans. No reason given | Three rescues measured, none for a worker that owns its queries | The rescue itself |
| How much does it help? | No estimate | 1 to 6 points for stop-style rescues, 10+ for controller-written queries against weak baselines | Measure it |

2. HOW THE ARCHITECTURE SAYS THE CONTROLLER KNOWS
- It never asks "is the worker wrong?". It asks whether every required fact in the contract has evidence behind it.
- "Wrong" means a required item is still UNSEEN or PARTIAL, or two pieces of evidence contradict each other.
- It looks only at events: the worker asks to finish, a lease expires, the stall signal fires (repeated queries plus no new paragraphs), a blocker appears, a budget tier is crossed, or too long has passed since the last check.
- "This direction isn't working" means no item changed status during the lease.
- The gap: who marks an item SUPPORTED, and how reliably? The document says "the semantic controller updates evidence status" and leaves reliability to later calibration against human audits.

3. WHAT THE ARCHITECTURE SAYS THE CONTROLLER DOES
- CONTINUE, VERIFY and REDIRECT each issue a short lease that names the missing item. The worker chooses its own query.
- Decision order: allow if all gates pass; else ask the user; else report blocked; else rank the non-terminal actions by value per cost.
- The document gives no argument for why such a note helps. It calls its action score a "proxy". It notes that ECT's failed-certificate result does not say which recovery to choose. So the rescue is assumed, not argued.

4. HOW THE LITERATURE DOES IT (reported by agents that read the papers; I have not re-checked them)
Every paper answers four design questions differently:
(a) Who writes the "enough" yardstick, and when?
(b) Who judges against it?
(c) What goes back to the agent on "not enough"?
(d) How was it tested?
- (a) Yardstick:
  - HALT builds claims from the question alone, with one prompt to a 3B model, once per question, before the search starts. Overlap with gold is weak (F1 0.455 on HotpotQA), and on MuSiQue the stopping savings shrink from -20% to -2%.
  - WebRider compiles contracts but checks only their structure, not their correctness.
  - ECT does not say who writes its contracts.
  - Nobody has measured contract quality.
- (b) Judge: two working recipes.
  - Train a small verifier on labelled data (HALT, S2G-RAG).
  - Make the check mechanical (ECT).
  - A plain prompted judge is the weak spot. WebRider's gate agrees with experts 86% of the time (kappa 0.72). ECT's prompted critic wrongly kept going on 18 of 36 clean cases. S2G-RAG's untrained judge scored 4.1 EM below its trained one.
- (c) What goes back:
  - HALT sends nothing, only "keep going".
  - CGDP injects its saved state, or forces an answer when stalled.
  - S2G-RAG and MAP-Law have the controller write the next query, so there is no agent to obey.
  - Budget Control sends a per-turn instruction (search / decompose / answer). Its DECOMPOSE note says "identify the missing bridge fact and write one precise query", which is the closest thing to a CGLC lease.
  - SupervisorAgent filters cheaply with a non-LLM rule, then inspects richly. It caps guidance at 2 per sub-task and says interrupting an agent one step from finishing is almost always wrong.
- (d) Measured effects:
  - Forcing an answer (CGDP) is the only rescue measured on MuSiQue: -2.6 to +5.7 points depending on the pipeline.
  - S2G-RAG: removing the judge drops EM from 43.3 to 27.5. The baseline has no gap control at all, so this does not show it beats a worker that already searches well.
  - Budget Control: MuSiQue EM 0.26 to 0.36 over a budget-aware baseline. Its ablations remove parts of the scoring, not DECOMPOSE. A code-only answer-form fixer gave about 42% of the gain.
  - HALT: simply stopping at 3 loops matches full-budget exact match closely. Its forced-continuation gain of +3.6 to +4.3 EM points on MuSiQue was not checked against "force the same extra loops with no verifier".
  - BATS: much of the gain comes from continuing after a "success" verdict and then judging among answers (24.6 vs 18.7), not from better stop decisions.
  - WebRider: moving all finalization to the top layer made things worse (38.8 to 32.9). Its authors say a clean interface is not automatically a better live controller.
- Across papers:
  - Nobody tested whether a worker obeys "this is missing". That is exactly CGLC's REDIRECT.
  - No paper has a placebo control for "the agent merely got an extra message".
  - Every paper tunes thresholds on the data it reports.
  - SupervisorAgent's ablations rest on about 165 tasks, so one task is 0.6 points.

5. WHY THE ARCHITECTURE IS "DECENT AS IS" (the reasoning the user accepted)
The user accepted three points:
(1) An LLM judge will make mistakes. The architecture already limits that: every judgment must cite a receipt, and the gates are contract-relative, not truth certificates.
(2) The worker choosing how to act on a note is sensible.
(3) So build it as written, then improve it.
The supporting reasons:
- The central question is checkable. "Does each required fact have evidence?" can be tested against text. "Is the worker wrong?" would need the controller to know the truth.
- The ownership split matches the literature. Gating the stop is where published gains are. Having the worker write its own query is the shape of Budget Control's DECOMPOSE note. It also stops the controller becoming a second research agent, which the document lists as a falsification condition.
- Neither literature recipe fits, so we made a hybrid. We have no training labels for our contracts, and not every item can be checked by code. The judge returns a value plus an exact quote. Code checks the quote is in a paragraph the worker read, the value is made of words from the quote or paragraph title, dependent items are supported, and arithmetic replays. Only "does this quote support this item" stays a model call. This limits trust in the judge; it does not remove it.
- Building everything first is cheap in decision risk. The arms (cglc-nostall, cglc-noscore, cglc-gate, cglc-fixed, cglc-always) switch parts off, so evidence, not opinion, decides what stays.
Strongest arguments against, so this is not flattery:
- The rescue is unproven. Nobody tested obedience to a gap note, and the document gives no reason it helps.
- The judge is noisy, and here it is the same model as the worker, so they share blind spots. To check a chain the judge must resolve the entities, so it partly solves the question itself.
- Contracts built from MuSiQue sub-questions hand the worker a decomposition and the number of hops. Any win there overstates.
- Stop-style rescues gain 1 to 6 points in the literature, and a fixed cut-off is already a strong baseline.
- Moving the stop decision to a controller made WebRider worse.
So "decent as is" means the skeleton's reasoning holds and is worth building and testing. It does not mean every part is proven.

6. THE FOUR LEVERS (how to think about any rescue)
The controller has only four things it can do:
1. Tell the worker something ("item 2 has no support").
2. Stop it or force an answer.
3. Change what a search returns (for example return more results).
4. Change what is reported ("unverified" or "blocked").
The contract's only job is to make lever 1 specific. Without a contract the controller can only say "you're stuck" or "stop".
Candidate rescue per failure type. This comes from the baseline pilot traces and is a hypothesis, not a result:
- Worker gave up with a hop unfound: lever 1. Weak, since few such runs were fixable with ideal queries.
- Gold paragraph never in the top 3 for any wording: lever 3. Plausible; the idea is the session's own, not from a paper.
- Worker has everything but never answers: lever 2. This was the biggest group.
- Worker has everything but picks the wrong answer: lever 1, "quote the sentence that supports this". Unproven.
- Worker loops on one paragraph: lever 1. Weakest; the one case checked recovered by itself.
- No turns left: nothing can be rescued. Report "unverified".

7. WHAT TO IMPROVE AFTER CGLC EXISTS
A. Measure the uncertain parts first, without changing the design:
- Judge error rate on labelled evidence-and-item pairs, built from MuSiQue's gold sub-questions: with the supporting paragraph, without it, and with only a distractor (about 300 cases). Planned in the chat but not done.
- Contract quality: compare extracted contracts (D2) with MuSiQue's sub-questions. The session's pass bar of 80% matching hop counts is its own judgment.
B. Test rescues against each other on the same questions:
- Note only, worker writes the query (built).
- Controller writes the query from the missing item (the S2G way). This breaks the ownership rule. The document itself lists "controller-written redirect plans" as deferred.
- Force an answer (the CGDP way, equal to the forced arm).
- A code-only answer-form fixer that needs no model call.
- Widening search results for a stalled query.
- A perfect-detection probe first: replay runs from the cache, step in at turn k, and let the message use only contract information. If a rescue fails with perfect detection, no detector will save it. The session's rule of thumb (its judgment): a rescue earns a place if it fixes at least 3 runs and at least twice as many as it breaks.
C. Improve the judge:
- Train or calibrate it (the HALT / S2G approach), which needs labels.
- Use a different model for the judge and contract author.
- Move more checks into code (the answer-appears-in-the-text check; the answer-form check is judge-only for now).
D. Controls that make any later win meaningful:
- Reject-once with a generic message (the placebo for "got an extra message").
- A "plan first" arm (contract shown at the start, no gate).
- The generic "be thorough but concise" prompt arm.
- A fixed cut-off at N loops.
E. The document's own deferred items: automatic contract extraction, learned continuation value (Stop-RAG), calibrated false-allow bounds, open-web research, controller-written redirect plans.
F. Pruning. An earlier external audit (13 Sep, in your notes) recommended removing numeric action scoring from the required path and replacing adaptive lease sizes with one fixed cap. Part G below is consistent with that. But leases of 1/3/5 searches barely fit in an 8-turn cap, so they cannot be tested fairly there; a larger cap or FRAMES is needed.
Keep the ownership rule (the worker writes its own queries) in the first build. The earlier session recommended testing it later, because the only rescue with strong measured gains breaks it.

8. WHAT THE BUILD SHOWED SINCE (100 MuSiQue pilot questions, cap 8; tuned on these questions, so only large effects count)
- The gate works as a filter: allowed answers were 71-77% exact-right against about 59% for forced.
- Notes and leases showed no measurable gain. Full cglc (41) was no better than the gate alone (42), at 3.1 vs 1.1 judge calls per question. After a REDIRECT, the worker's next query was about as similar to its last (0.35) as in base (0.32).
- forced (an answer demanded on the last turn) scored 55 against base's 45 at no extra cost, so it is the arm CGLC must beat.
- This supports the earlier warning that the rescue layer is the least supported part. Part 7B is the work that decides whether it stays.