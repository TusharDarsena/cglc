# HANDOFF: why is CGLC not helping on MuSiQue? (12 Dec 2026)

Background on the project is in `handoff.md` (read its sections 1-3 for how the user works and the setup). This file covers only the current question. Where the two disagree, this file wins.

## What the user is asking (read carefully)
1. **Why is CGLC not improving performance on MuSiQue?** They want a cause stated simply, with proof from data, not guesses. They said they do not trust anyone's claims, including mine, and that the written build plan was not trustworthy.
2. Why do 25 of 100 base runs never answer by turn 8? Is it budget or prompt? "I can't see why a 120B model can't find the answer in 20 paragraphs."
3. How many does Nemotron really get right? (EM 45; they suspect more by meaning.)
4. What messages does the controller actually send the worker? (They had never seen them.)
5. Is the search setup (BM25, top-3, 20-paragraph pool per question) correct according to **their architecture doc**? Why not give the worker all the paragraphs?
6. They want to find the root cause "that I don't even know about", and said CGLC must help the worker in general, not be tuned to MuSiQue ("that would be cheating").

Style: plain words, short answers. They got angry when two long replies did not answer a simple question. Lead with the answer in 3-4 sentences. No runs without their say-so (they said "don't start any runs" for this analysis; real runs were approved earlier, only when asked).

## The answer given (simple form)
CGLC is built to stop a worker that quits too early. This worker's problem is the opposite: 25 of 100 never answer, and some never find the needed paragraph. CGLC's two tools (refuse an answer, send a note) make the worker search more, and 8 turns leave no slack, so never-answered runs rose from 25 to 43. The gate also refuses right answers, and the notes only repeat the sub-question, so they add nothing.

## Evidence (all on the 100 pilot questions, cap 8, Nemotron 120B; MEASURED unless marked)
- Scores (exact match): base 45, "contains" 50, forced 55 (free, +10, 0 losses), cglc-gate 42, cglc 41. Counting refused last drafts as partial answers, both cglc arms reach 55.
- Base by meaning (INFERRED, my own reading of the 30 submitted non-matches): about 15 clearly right + 4 borderline, so roughly 60-64 right; about 12 truly wrong. EM undercounts by about 15.
- The 25 never-answered runs: 10 never retrieved a needed paragraph; 15 had every gold paragraph read, and in about 4-5 the worker's own reasoning already held the right answer by step 3-5 and it kept verifying. Worker is never told the turn limit; prompt says "when you are confident". Chance a still-running run finishes at turns 5-8 is only 10-14% per turn.
- Natural experiment (cglc is identical to base until its first intervention): 43 questions where the first intervention was a REDIRECT note: EM 10 to 5 (3 gained, 8 lost), never-answered 19 to 34. 24 questions where the gate refused an answer with turns left (cglc-gate): EM 9 to 4. The never-answered rise is the sturdier signal; 3 vs 8 alone is not significant.
- The 5 gains: 2 "submit your answer now" notes, 2 refusals that made a wordy answer short, 1 looks like noise.
- Gate: allowed 58% / 40% / 24% of proposed answers on 2/3/4-hop. 75 answers refused, 26 of them exact-right. It refuses right answers when a middle hop has no quotable sentence (example: correct "406" refused).
- Notes DO steer: in every case read, the worker searched exactly what the note said. They just restate the sub-question ("Still needed - (1) Elephant >> author. Try a different angle: ...") and the judge sees only paragraphs the worker already read, so it knows no more than the worker. In the "Elephant" case it pushed the worker toward the wrong book (INFERRED from 3 lost + 5 gained cases read by hand, plus the group numbers).
- Harness: the question as the first query puts a gold paragraph in the top 3 for only 46% / 46% / 33% of hops (2/3/4-hop). Even perfect sub-question queries reach every gold paragraph for only 17 of 33 four-hop questions. MuSiQue builds its 20-paragraph pools with distractors retrieved using the sub-questions (answers removed) as the query. Humans score 78 answer F1 on this dataset.

## About search.py vs the doc
- The doc does not specify BM25, top-3, pool size or the 8-turn cap. It requires a fixed corpus, retrieval with identifiable chunks, the worker owning queries, benchmark contracts: all met. So search.py is not wrong against the doc.
- search.py's docstring "Choices, and why:" is empty. The setup copies HALT's Setting A (closed per-question pool, BM25, top-3, 8 loops), verified in the HALT paper. Differences: HALT uses sentence chunks and a 3B/7B Self-Ask agent; we use paragraphs and a 120B tool-calling worker. HALT's agent runs to the budget on 78-88% of questions and HALT reports only loops saved at equal EM, never EM gains.
- Mismatch with the doc's spirit: the doc targets long document work with process duties and leases of 1/3/5 actions, an "already-capable" worker, and puts correctness first (lexicographic). An 8-turn 2-4 hop QA has no duties, no room for leases, and a worker that is never told its budget. This is a testbed for stopping sooner, not for the doc's headline failure (stopping too early).

## Corrections to earlier claims (do not repeat the old ones)
- "Notes show no steering" (query similarity 0.35 vs 0.32) was a bad proxy. WITHDRAWN. The earlier `handoff.md` section 5 still says it.
- The other AI in `chat.md` guessed "retrieval limits and wrong item". Partly unsupported: the biggest loss is non-commitment plus retrieval misses.
- Fixes already made after the first real run: judge and contract calls run with thinking off (`judge_thinking=False`, 31% of thinking-judge calls had hit the 8,192-token limit); ledger value check needs half the value's words in the quote or paragraph title (`value_min_share=0.5`).

## NOT known (do not claim)
- Would notes that carry real information (the actual next fact) help? This decides whether the problem is the judge's information or the idea. Proposed probe: replay a run from cache, step in at turn 4 with an oracle note, versus a generic note as the control. Not run.
- Does base at cap 16 fix never-answered (first 8 turns replay free, about 300 new calls)? Does telling the worker its turn limit (`budget` arm, never run, about 480 calls)?
- A meaning-level scorer (LLM or lenient) has not been built; EM is still the scored metric.
- A testbed that really contains early-stopping failures (FRAMES with hidden steps, or tasks with process duties) is not built. The 100 pilot questions are contaminated for accuracy claims; the sampler can give 200 untouched ones (same seed, `--per-hop 100 100 100`).

## Where things are
- Code: `pilot/` (cglc.py, ledger.py, checkpoint.py, policy.py, contract.py new; worker.py, arms.py, llm.py, metrics.py, 04_analyze.py edited). Not committed to git.
- Traces in `pilot/runs/`: base `base8_..._140543`, forced `forced8_..._144950`, cglc (final) `cglc8_..._150147`, gate `cglc-gate8_..._150235`.
- Throwaway analysis scripts (not in the repo; may be gone): `%TEMP%\cglc_scratch\` harness_ceiling.py, base_decomp.py, capped_why.py (cache-only replay with a dummy key that raises on a cache miss, so it cannot reach the network), natural_exp.py, audit.py, judge_compare.py, why_refused.py, value_rule.py. Paper text: `%TEMP%\cglc_papers\`, `%TEMP%\cglc_papers2\musique.txt`; doc text `%TEMP%\cglc_doc\doc.txt`. Re-derive the numbers from the traces yourself before relying on them; the user trusts proof, not summaries.
- Memory notes: `cglc-root-cause-analysis.md`, `cglc-first-real-runs.md`.

## Rules that stay on
- Gold never reaches the worker, controller or judge (scoring and offline diagnosis only).
- The baseline worker's requests never change (cache replays them free, comparison stays fair).
- Never open `inspect dataset\env.env`. Ask before any run that costs many model calls.
- Compare against `forced`, not `base`. Report exact match and meaning-level separately.
