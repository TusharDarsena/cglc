CGLC PROJECT HANDOFF (written 12 Dec 2026)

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


5. WHAT THE RESULTS MEAN (reasoned)
- Compare against forced, never against base alone. forced is a free +10.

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

