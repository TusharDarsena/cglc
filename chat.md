# CGLC diagnosis: what we learned so far

Source: one long chat, written up on 2026-12-14.

**How to read this.** The assistant in that chat had not seen the trace files. Every number below was quoted from earlier runs or a trace study, and none has been re-checked. Treat them as leads, not measurements. Tags used:

- **Reported**: a number the chat quoted from earlier runs.
- **Inferred**: reasoning from code or counts, not tested.
- **Unknown**: nobody has evidence yet.

---

## 1. Bottom line

- We do not yet know why CGLC is not beating the baseline. Nobody has audited what the build does decision by decision. Until that is done, "the build just needs perfecting" and "the testbed has nothing to fix" are both guesses.
- There are two kinds of cause: build problems (polish fixes them) and testbed limits (polish does not). The evidence leans toward testbed limits, but that comes from a pilot that was also used for tuning. It is a strong hypothesis, not a proof.
- The biggest unexplained loss is that about 25 of 100 base runs never give an answer by turn 8. Nobody knows why.
- CGLC only helps if two things are both true: (1) the worker's stop or continue decisions are wrong in ways a note can fix, and (2) the worker acts on the note. A tight search window creates the chance for both. It proves neither.

## 2. Numbers quoted (MuSiQue, 100 pilot questions, Nemotron worker, base, turn cap 8)

| Item | Value | Status |
|---|---|---|
| Base exact-match correct | 45 / 100 | Reported |
| Runs that never answered by turn 8 | about 25 | Reported |
| Answers right in meaning but not exact string | about 12 (so about 57 by meaning) | Reported, an agent's judgement, not a metric |
| 4-hop runs that hit the cap | about 13 of 33 | Reported |
| Wrong submissions studied | 18 | Reported |
| ...of those, answer text was in paragraphs already read | 12 | Reported |
| ...of those, gold paragraph never in the top 3 (all from one question) | 3 runs | Reported |
| Wrong submissions clearly fixable with turns left | 1 (3 more with generous wording) | Reported |
| Rule "answer appears in paragraphs read" on right answers | passed 45 of 45 | Reported |
| Judge calls that ran out of tokens | 31% | Reported |
| Ledger downgrades in run 2 that were cascades | 63 of 142 | Reported |
| Wasted worker steps per question | about 0.8 | Reported |
| Judge calls per question | 1.1 to 3.1 | Reported |
| Next-query similarity after REDIRECT vs base | 0.35 vs 0.32 | Reported |

To get the real lenient score, read the "contains gold answer (lenient)" line in the `04_analyze.py` output. Also add F1 scoring next to exact match to size the formatting loss.

## 3. Build problems (perfecting fixes these)

1. The judge ran out of tokens on about 31% of calls.
2. The value rule threw away good claims.
3. The conjunctive gate compounds errors: one wrong item sinks the items that depend on it (63 of 142 downgrades were cascades). The damage probably grows with hop count, but that is **Inferred**. Check false blocks by hop.

## 4. Testbed limits (perfecting does not fix these)

1. **Little for a gate to fix on MuSiQue.** A perfect gate adds roughly 1 to 4 questions. That is a ceiling, not a bug.
2. **`forced` already captures the other big group.** The worker never answers on about 25 runs, and demanding an answer on the last turn recovers that for free. Nudging earlier only saves steps, not accuracy.
3. **No efficiency win yet.** About 0.8 wasted worker steps per question against 1.1 to 3.1 judge calls per question.
4. **No evidence the rescue layer steers.** After a REDIRECT the next query was about as similar to the last one as in base. Possible causes (untested): the note wording, the worker's reasoning mode ignoring it, or a wrong gap from the judge. Nobody has tested steering with perfect detection.

## 5. What the worker actually sees (the harness)

- The worker does **not** read the 20 paragraphs. It gets the question and a `search(query)` tool, and each search returns only the top few paragraphs from a hidden pool of 20 (top 3 in the pilot).
- **BM25** is the search engine behind the tool. It scores paragraphs by exact word matches, weighting rare words more. Here there is no stemming and no synonyms, ties are broken by a hash, and the rarity statistics come from only 20 documents. If the right paragraph is not in the top results, the worker never sees it however smart the model is.
- So this is harder than "read a document and answer", and part of the baseline's misses may come from the search tool, not the model.
- MuSiQue's standard setting, as far as the assistant knew, gives the model all 20 paragraphs. The search layer is an adaptation we added. That is **Inferred** and worth confirming.
- **Why it was built this way.** Nothing in the repo records it: the docstring in `search.py` says "Choices, and why:" and then stops. The reconstructed reason is that CGLC controls research effort (when to stop, whether a search is stalled, how many searches to allow). With all 20 paragraphs in one prompt there is nothing to stop early. A small pool stands in for collections too big to paste in.
- **FRAMES paper**: BM25 was chosen to keep retrieval simple, constant and reproducible, so the test measures the LLM's search planning, not the retriever. This matches the uploaded paper.
- **MuSiQue paper**: according to a pasted AI answer, BM25 is used during dataset construction (Step S3, tail-node filtering) to fetch 9 hard distractors. This is unverified. It is also unknown whether the final 20-paragraph pool was built that way. If its distractors were picked to match the question's words, BM25 search over them is harder than it looks. The MuSiQue paper's section on how contexts are built would settle it.
- Two honest options for the harness: (a) keep the search tool but make it realistic, with a larger pool and a better retriever (the FRAMES snapshot of 2,521 articles fits), or (b) accept the tiny pool as a toy and say so in the claims.

## 6. Budget and controller facts

- **Worker budget.** Bridge questions need one search per hop, each depending on the previous answer. A 4-hop question needs at least 5 turns even if every search lands. Each BM25 miss costs another turn. The worker is not told the turn limit, and its prompt says to submit "when you are confident". So cap 8 is probably too tight for the hardest questions. **Inferred.**
- **Controller budget.** Judge calls do not use worker turns and are not capped. What the controller lacks is turns: a refusal at turn 7 leaves one turn to fix anything, and a refusal on the last turn can only withhold the answer.
- **What the controller sends.** Nobody in the chat had seen the real messages, only code fragments. The templates look like:

```
Checkpoint N: still needed - <gaps>. You have up to K searches before the next checkpoint.
...check before relying on it - <gaps>.
Your answer is not stated in the paragraphs you have read.
```

- On MuSiQue the `<gaps>` come from the contract items, so the worker is being handed sub-question text (the decomposition). That makes MuSiQue results look better than they should. Use extracted contracts instead.
- To see the real messages, run this in the pilot folder (PowerShell):

```
Select-String -Path runs\cglc*.jsonl -Pattern '"kind": "(note|answer_rejected)"' | Select-Object -First 20 | ForEach-Object { $_.Line }
```

## 7. Corrections made during the chat

- The claim "worker failures are mostly retrieval limits (BM25 top-3)" was **over-claimed**. Of 18 wrong submissions, 12 had the answer text among the paragraphs read, which supports "picked the wrong item", and only weakly supports "retrieval". An earlier diagnostic pointed the other way: ideal queries could reach the gold in only 5 of 12 premature runs.
- "The testbed lacks the target failure" was a hypothesis from trace counts, not proof.
- There is no evidence at all about why the 25 capped runs do not answer.

## 8. What to run, in order

### A. Three audits from traces we already have (no new model calls)

1. **Judge audit per item.** The gold data says which paragraph supports each sub-question. Compare the ledger status (UNSEEN, PARTIAL, SUPPORTED) with whether the worker had actually read that paragraph. This gives false-supported and false-unsupported counts, split by hop.
2. **Decision audit.** For every refusal and note, put the message text next to whether the draft was right and whether the gold had been read. Read about 30 by hand. This also shows the real controller messages.
3. **Natural experiment.** Each cglc run is identical to base until its first intervention. Compare what base did next with what cglc did next, and how each ended. Group by intervention type: answer-now nudge, CONTINUE, VERIFY, REDIRECT, refusal.

### B. Oracle ceiling and free-rule comparison (no model calls)

- Use the traces to compute what a gold-based gate would gain.
- Compare the LLM gate at equal coverage against the free rule "the answer appears in the paragraphs read". If the LLM judge does not clearly beat the free rule, that shows where to put effort.

### C. Root-cause ladder (no controller, same 100 questions, about 100 calls per rung)

1. Gold paragraphs only, no tools (offline diagnosis only, uses gold). If this scores about 85% or more, the model can reason and the loss is upstream.
2. All 20 paragraphs in one prompt, no tools (diagnosis only). The gap from rung 1 is distractor confusion. The gap from here to 45 is the cost of the search-tool setup.
3. Base at cap 16 and 24. Measures the budget effect. The first 8 turns replay from the cache.
4. Top-k 6 instead of 3. Measures retrieval.
5. A prompt that states the turn limit and says to search one hop at a time. The FRAMES paper got its best result only after adding example query sequences, a no-repeat rule and step-by-step thinking.

The result splits the 55 lost questions into scoring, reasoning, distractors, retrieval, budget and prompt. It also shows whether "uncontrolled worker at cap 8" is a fair baseline.

### D. Steering probe

- Take about 50 runs where a note should help (everything found but no answer, or stalled).
- Inject the note at turn k, replaying the turns before it free from the cache.
- Use wording from the contract only, with a generic placebo note as the control.
- This decides whether leases and REDIRECT are worth perfecting at all.

### E. A testbed where the target failure exists

- Measure the premature-stop rate and the fixable fraction before building more.
- Candidates: FRAMES on the frozen snapshot, a tighter cap on MuSiQue, or a weaker model from the free list. A weaker, worse-calibrated worker is a legitimate way to test whether CGLC helps without tuning to MuSiQue.

### F. Freeze and evaluate once

- Freeze the build, then evaluate once on fresh questions.
- Use extracted contracts, not sub-question contracts.

## 9. Decision rules

- **Probe (D):** if the worker fixes at least 3 cases and breaks at most 1, the build is worth perfecting.
- **Oracle gate (B):** if a gold-based gate adds under 3 points, move the claim off MuSiQue accuracy and toward FRAMES, or toward cost and safety.

## 10. Rules to avoid fooling ourselves

- We are not perfecting CGLC for MuSiQue. Perfecting on the same 100 questions is tuning, which is a form of cheating.
- The value rule is already shaped around entity names, and FRAMES has compute and constraint items it was not built for.
- Do not hand the worker the decomposition through contracts.
- Keep test questions separate from tuning questions.

## 11. To do

- Write the missing "why BM25" reasoning into the `search.py` docstring (a code comment, not `project.md`).
- Confirm from the MuSiQue paper how the 20-paragraph pool was built.
- Files needed to run the audits: `.jsonl` traces for cglc, cglc-gate, base and forced, plus `data/musique_dev_100.jsonl`, `musique.py` and `scoring.py`.