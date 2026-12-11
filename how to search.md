Here is a procedure you can run on each candidate yourself, with cheap steps first, so a dataset that fails early costs you little. Each step has a pass/fail test, so you aren't judging by feel.

Step 0: Kill checks (about 10 minutes per dataset)

Read the dataset card or repo README and answer these four questions. One "no" means you can drop it or demote it to a dev set.

1. Can I run my own worker on it? You need tasks plus a corpus or tools, not just recorded runs. That is why WebRider failed this step.
2. Is there a gold answer or rubric I can score without the controller's own judge? Otherwise the evaluation is circular, as it was with WebRider's allow_answer.
3. Is the license usable? CC BY-NC is fine for research. Check for any "no derivatives" or "no redistribution" terms.
4. Is the data actually downloadable and complete? HALT, for example, doesn't ship data, so you'd rebuild it from the original datasets.

Step 1: Read the structure (about 30 minutes)

Download the data and open the raw files. Write down the answers instead of trusting the card.

- Size and splits: How many tasks are there, and is there a dev/test split? Count independent tasks, not rows (WebRider has about 5 personas per base task).
- One task, end to end: Print one full example. What is the question, what is the corpus, what is the gold answer, and what is the gold evidence?
- Obligation source: Is there a field you can turn into obligations? Candidates are supporting facts, sub-questions, rubric items or a required document list. If there is none, you'd have to generate obligations with an LLM. That is allowed, but note it as a weakness.
- Retrieval unit: Are there stable paragraph, sentence or document IDs? That matters for UPR and for auditing evidence receipts. If there are none, note that the stall trigger would need a different unit, such as a document.
- Distractors: Does the task include plausible wrong material? Without it, a shallow answer can't be tested.
- Length: How many steps does a typical task need? Under about 4 means overhead may dominate (falsification #2).

Step 2: Check the contract is not trivially templated (about 20 minutes)

This is the lesson from WebRider's 262 distinct hard-requirement sets across 4,096 tasks.

- Extract your obligations for all tasks and count the distinct ones.
- If a handful of templates covers most tasks, results could depend on "easy synthetic contract cues" (falsification #5). That doesn't disqualify the dataset, but you must report it.
- For gold-evidence datasets, obligations are naturally task-specific, which is a point in their favor.

Step 3: Headroom pilot (the decisive test, small and cheap)

Run your own worker on a sample, with no controller, and measure:

┌─────────────────────┬────────────────────────────────────────────────────────────────┬──────────────────────────────────────────────────────────────┐
│       Measure       │                              How                               │                        What you want                         │
├─────────────────────┼────────────────────────────────────────────────────────────────┼──────────────────────────────────────────────────────────────┤
│ Premature           │ Worker stops, and the answer is wrong or evidence is missing   │ At least about 15–20% of runs (WebRider's full_pro had 21%)  │
│ finalization        │                                                                │                                                              │
├─────────────────────┼────────────────────────────────────────────────────────────────┼──────────────────────────────────────────────────────────────┤
│ Over-execution      │ Worker continues after the evidence needed was already         │ A visible share, not about 1.5 wasted steps as in WebRider   │
│                     │ retrieved, or runs to the cap                                  │                                                              │
├─────────────────────┼────────────────────────────────────────────────────────────────┼──────────────────────────────────────────────────────────────┤
│ Task depth          │ Median steps                                                   │ About 5 or more                                              │
├─────────────────────┼────────────────────────────────────────────────────────────────┼──────────────────────────────────────────────────────────────┤
│ Accuracy            │ Against gold                                                   │ Neither near 0% (nothing a controller can fix) nor near 100% │
│                     │                                                                │  (nothing to improve)                                        │
└─────────────────────┴────────────────────────────────────────────────────────────────┴──────────────────────────────────────────────────────────────┘

Use 50–100 tasks. Don't tune thresholds here. Take a separate dev slice for that, and freeze the held-out test.

Decision rule: If premature finalization and over-execution are both low, there is nothing for a controller to fix, so drop the dataset. If failures come mostly from retrieval capability (a weak worker that never finds the evidence), a controller can't help either. Check this by reading 10 failed runs.

Step 4: Noise check on scoring (about 1 hour)

- If scoring uses an LLM judge, hand-grade 30 runs and compute agreement. WebRider's judges agreed with experts only at 0.88 accuracy (κ = 0.74), which is about 12% noise. Your effect sizes need to be well above that.
- If scoring is exact match or deterministic, note it as an advantage.
- Check whether obligation-satisfaction can be computed deterministically, for example from gold supporting-fact IDs against retrieved IDs, so you can measure false allows without a judge.

Step 5: Cost and reproducibility

- Estimate cost per run times tasks times arms. Even a minimal study needs several arms: uncontrolled, a fixed shallow and fixed deep budget, and full CGLC.
- Fixed corpus and retriever give reproducible paired runs. Live web does not, which is why BrowseComp-style datasets rank low.
- HALT reports its numbers at n = 1,000 per dataset, so you can compare against a published baseline only if you match its setup (same corpus pool, top-k, loop cap).

Scorecard to fill per dataset

┌─────────────────────────────────────────────┬─────────────────────────────┐
│                    Item                     │           Answer            │
├─────────────────────────────────────────────┼─────────────────────────────┤
│ Runnable worker                             │ y/n                         │
├─────────────────────────────────────────────┼─────────────────────────────┤
│ Independent gold scoring                    │ y/n                         │
├─────────────────────────────────────────────┼─────────────────────────────┤
│ License                                     │                             │
├─────────────────────────────────────────────┼─────────────────────────────┤
│ Independent tasks (train/dev/test)          │                             │
├─────────────────────────────────────────────┼─────────────────────────────┤
│ Obligation source                           │ gold / LLM-generated / none │
├─────────────────────────────────────────────┼─────────────────────────────┤
│ Stable chunk IDs                            │ y/n                         │
├─────────────────────────────────────────────┼─────────────────────────────┤
│ Median steps                                │                             │
├─────────────────────────────────────────────┼─────────────────────────────┤
│ Premature-finalization rate (no controller) │ %                           │
├─────────────────────────────────────────────┼─────────────────────────────┤
│ Over-execution rate                         │ %                           │
├─────────────────────────────────────────────┼─────────────────────────────┤
│ Distinct-contract count / templated?        │                             │
├─────────────────────────────────────────────┼─────────────────────────────┤
│ Judge noise                                 │                             │
├─────────────────────────────────────────────┼─────────────────────────────┤
│ Cost per full study                         │                             │
├─────────────────────────────────────────────┼─────────────────────────────┤
│ Published baseline to compare               │                             │
└─────────────────────────────────────────────┴─────────────────────────────┘

Practical order for your list

1. MuSiQue first, because one dataset gives you HALT's and CGDP's baselines. Use HALT's Setting A scripts to generate trajectories, and run Steps 1–3.
2. If its steps are too short or the worker too weak (Step 3 fails), move to SWE-QA-Pro, which is deeper and had the biggest effect in CGDP.
3. Use LoCoMo specifically for its unanswerable tasks, to test REPORT_BLOCKED, even if it isn't your main benchmark.
4. Decide on HotpotQA and 2Wiki only after MuSiQue, since they share the same pipeline.

The weak points to keep in mind are these. I haven't verified any dataset's actual files, only what the papers say. And a dataset that passes Step 3 only shows that a controller could help, not that CGLC will.

