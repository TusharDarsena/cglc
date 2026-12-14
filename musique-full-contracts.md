# MuSiQue-Full suite for CGLC: what was done, and why (2026-12-14)

The long plan this came from is in `old archive stale odnt use/musique-full-contracts-long-plan-2026-12-14.md`.
Every number is from **one run per arm**: a hint, not a finding. Gold was read only to build data and to diagnose.

## 1. Why a new suite
On the old 100 MuSiQue questions every question was answerable, so a refused answer was always a wrong refusal. The new suite pairs each question with an unanswerable twin, so "verified" can be wrong too, and adds look-alike paragraphs, so stopping early can fail. The worker always answers at the end. A twin is scored by its label: verified or NOT VERIFIED.

## 2. What the old runs showed (the causes worked on)
- **The judge misses evidence the worker has read.** Mid-run, it marked 60% of read items SUPPORTED and 33% UNSEEN. When it did say SUPPORTED, it was right 85% of the time.
- **So the controller's picture of what is missing was wrong.** 77% of "go find item k" notes named an item already read, and 77% of refusals refused a right answer. The worker then repeated an earlier search most of the time.
- **The REDIRECT loop:** after a search that read nothing new, the old judge report was reused and marked "not productive". That made a new REDIRECT with the old angle (191 of 309 REDIRECTs).
- **A harness gap:** 7 `forced` runs lost their answer because the worker wrote it as plain text on the last turn. 5 of CGLC's 9 wins came from this gap, not from the controller.
- **The judge (120B) is bigger than the worker (30B).** So part of a CGLC gain could be "a bigger model read it too".

## 3. Fixes made to the controller, and why
| Change | File | Why |
|---|---|---|
| Items not yet SUPPORTED are shown to the judge as OPEN, with no old status | `checkpoint.py` | The only judge change that helped, in all 3 bench runs that had it: right answers allowed went from 39 to 46–47 of 101, wrong ones stayed at 4–6 |
| If nothing new was read, the current lease is renewed (`NOTHING_NEW_READ`) | `cglc.py` | A reused report cannot say anything new, so no new REDIRECT |
| The −0.3 loop penalty applies only to CONTINUE while stalled | `policy.py` | This is what the design says |
| A REDIRECT given with a refused answer carries the judge's angle | `cglc.py` | Before, the refusal note left the angle out |
| `_consistent` not tightened | none | All 65 allowed answers in the re-run appeared word for word in a paragraph read, so this check decided none of them |
| Lease rules unchanged | none | Gap notes are still mostly wrong (31% right). A longer lease on an item already found wastes more searches |

## 4. The judge bench: what was tried
`tools/judge_bench.py` reruns the judge on the 250 saved judge inputs. 250 of 250 rebuilt inputs matched a saved reply exactly, so the rebuild is trustworthy. Variants tried:
- **B:** the "keep the earlier status" line removed;
- **C:** open items shown as OPEN;
- **E:** the `>>` notation explained;
- **F:** items rewritten as plain questions;
- **G:** an angle asked whenever an item is open, and progress asked per lease size;
- **H:** suggestive evidence accepted, marked weak;
- **I:** a reasoning trace before the items;
- **D:** the backward check on answer checks.

Only C helped. B made misses slightly worse, so the "keep" line was not the cause.

What the misses really are: in 13 of 14 sampled cases, the paragraph only suggests the answer. For example, it says "New Orleans drummer" where gold needs place of birth. The judge refuses to count that, and no prompt wording changed it. **Still open:** mid-run recall is about 60%.

## 5. Harness and grading (your decisions)
- **A plain-text reply on the forced last turn counts as the answer**, for every arm (`worker.py`). What is sent to the model is unchanged. `forced` runs with no answer went from 13 to 6.
- **MuSiQue is graded by the model grader**, with exact match shown beside it (`07_experiment.py all`). Your hand check: 28 of 30 grades agreed, so the grader is trusted.
- **FreshSearch for every arm on the suite.** On a fixed pool, a repeated query returned the same paragraphs, so the worker could not explore.

## 6. Re-run of the old 100 questions (`runs/musique-dev-v2`)
| | `forced` | `cglc` | post-check |
|---|---|---|---|
| Right answers, graded (delivered either way) | 76 | 78 | 76 |
| Right and verified | – | 60 | 53 |
| Wrong answers released as verified | 18% | 5% | 4% |
| Tokens per question | 30.5k | 46.4k | 33.7k |

Decisions against gold (`tools/decision_audit.py`), before → after:
- gap notes right: 87 of 376 → 39 of 124;
- refusals right: 16 of 69 → 27 of 65;
- ALLOW right: 54 of 62 → 57 of 65.

## 7. The post-check arm (`08_postcheck.py`)
The `forced` run, then one call to CGLC's own judge on its final state, with CGLC's packet, prompt and gate. It is the fair opponent, because it uses the same bigger model, once, at the end. If it matches CGLC, the mid-run work adds nothing. The first result (table above): it stops wrong answers almost as well as CGLC, verifies 7 fewer right answers, and uses fewer tokens.

## 8. Building the suite (`py 01_make_sample.py --full ../musique_full_v1.0_dev.jsonl`)
- **Rows:** 3–4 hop pairs, each as the answerable row (`<id>`) and its twin (`<id>~u`). The split is computed from the shared id, so both twins land in the same split.
- **The contract comes from MuSiQue-Full's own fields:**
  - goal: the question, word for word;
  - items: one per sub-question, with `X >> relation` triples rewritten by a fixed table (`data/musique_relations.json`, 79 relations);
  - answer form: from the last item's wording, never from the gold answer;
  - no duties and no blockers: MuSiQue has none, and a blocker would ask the judge to know what it has not seen.

  Both twins get the same contract, so the contract cannot tell the controller which case it is in.
- **Near-misses:** for each hop, the 5 best BM25 matches, using the worker's search over all 26,326 paragraphs. A near-miss is never gold for that hop in any row and never names any gold answer of the row, so it can only make finding harder. A twin loses any near-miss that is gold for a missing hop.
- **Paragraph ids are renumbered by a seeded hash**, so an id's position gives nothing away.
- **Dropped pairs:**
  - 32 whose last item is "shares border with" (many right answers, gold names one);
  - 129 whose twin still shows a missing hop's answer in the top 10 of a perfect query.
- **Result:** 1,004 pairs kept, 282 of them in dev. Pools hold 26–40 paragraphs. With perfect queries, gold is in the top 5 for 95% of hops on the own 20 paragraphs, 85% on the built pool.
- **Checked on the dev sample, all 0 problems:** both twins get the same contract; no twin holds a missing hop's gold paragraph; no added paragraph names a gold answer; ids are clean; 0 contract leaks.

## 9. Leaks through item wording, and the flagged pairs
- **Your hand check of 20 flagged rows:** 11 were real leaks. Some were hidden entities ("Cleveland", "#1 of Austria", "I-35W"); some were an item's own answer ("Timor Leste").
- **Your finding:** the build's leak check catches only a whole answer string.
- A word-overlap check against every gold answer caught 5 of the 11. It cannot catch hidden entities, because those are not answers. `outside_facts` caught all 11.
- **So a pair flagged by either check runs apart.** The dev sample (100 pairs) is drawn from the 240 clean dev pairs. The 42 flagged pairs are in `data/musique_full_dev_flagged.jsonl` (stage `mf-flagged`).
- Every report counts the searches that an item's wording may have led (`forced` baseline: 1.4%).

## 10. The turn cap: 24
Pilot of `forced` only, on 20 pairs (`runs/mf-pilot`). Answerable rows that ran out of turns: 4 of 20 at cap 20, 2 of 19 at cap 24. The rule was the smallest cap at or below about 15%, so 24.

Cap 16 needed no run. Up to the last turn, a run sends the same requests at any cap, so every run out of turns at cap 20 is also out at 16.

## 11. Reporting
`04_analyze.py` prints a twin section on suite data:
- **pair score:** both twins right;
- **"looks done but is not":** released as verified, but wrong or unsupported;
- **the price:** right answers delivered NOT VERIFIED, turns, and tokens;
- **item checks on twins:** a missing hop marked SUPPORTED, and whether the open items at the end are the missing hops.

## 12. Stages (`py 07_experiment.py all STAGE`)
- `mf-dev`: `forced`, `cglc` with the benchmark and the extracted contract, and the post-check with each contract.
- `mf-replicates`: the same arms at salts 1 and 2.
- `mf-flagged`: the flagged pairs.
- `mf-test`: once, with the settings frozen on dev.

## 13. Where it stands
- **Running:** `mf-dev`.
- **Not done:**
  - `mf-replicates`, `mf-flagged` and `mf-test`;
  - counting hops with several right values (for example 45 pairs with "shares border with" in a middle hop);
  - the end-of-plan review and tests.
- **Open:** the judge's recall on evidence that only suggests the answer.
