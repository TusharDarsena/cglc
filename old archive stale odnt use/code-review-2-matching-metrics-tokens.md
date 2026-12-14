# CGLC code review 2: answer matching, metrics, controller tokens

Read-only review of `main` at 91fe458. No repo edits, no model calls.
Evidence:
- **scratch run** = `pilot/runs/frames-dev-scratch/` (30B worker, 120B judge), the main evidence.
- **120B run** = `pilot/runs/frames-dev/` (120B worker and judge). Its controller files (cglc, ledger, contract, values, checkpoint, policy) are byte-identical to HEAD (checked with git diff from fe44eba, the commit that added it).
- Grades: `pilot/grades/frames_dev_100.json` (it holds both runs' answers).
- "s6" = step 6. Scripts that repeat every number: `analysis/review-scripts-2/` (plain `python`, they only read traces; `gate_forms.py` and `normtest.py` run the real code offline).

Not redone, only cited (first review, `code-review-proven-bugs.md`): multi-part answers vs the last item, contract guard vs rewordings, list items vs one quote, question-given facts, "exact" labels in 04_analyze, stall streak reset.

---

## The short answer on "4 is refused because the answer is four"

**I could not find it in either run.** Not one draft, ledger value or final answer in either run (both arms) writes a number as a word. The models always wrote digits. Gold answers that use words ("Five years", "Zero") were scored right by code ("typed" match).

Offline, with the real code, "4" vs "four" passes the answer check, the ledger's value check and the scorer, both ways round. The one place it fails is the **contract guard**: if the question says "four founders" and a contract item says "4 founders", the item is refused (`contract.py:135-137`). That never happened in these runs.

If you saw it somewhere, tell me the run and question id and I will trace it. The real form problems in these runs are other ones, below.

---

## Confirmed: right answers blocked by how text is matched

### 1. A yes/no item can never pass the value check
`ledger.py:224-228`. For an item like "Is #1 the fastest player ...?" the judge reports value "Yes". Code then requires the word "yes" in the quote, which it never is, and lowers the item to PARTIAL ("value is not in the cited paragraph").
- **frames_0102, 120B run.** o3 "Is #1 the fastest player of #2's country to 6 1000-run milestones in tests?" was judged SUPPORTED "Yes" at every checkpoint (s3, s4, s6) and lowered by code every time. Every other item was SUPPORTED. The right answer "K. Williamson" was refused at s4 and s6, and the run ended blocked, NOT VERIFIED, at step 6. Forced answered the same thing at step 3, released.
- Scratch run, same question: code lowered "Yes" once (s19). Before that the judge itself kept o3 PARTIAL, so there the judge is the main cause.
- 4 of 100 contracts have a yes/no item (0102, 0171, 0174, 0249). The two marked "compute" skip the check, and 0249's judge never wrote "Yes".
- Minimal fix: accept a yes/no value when the item is a yes/no question and the quote is verified, or have extraction write such items as conditions on the answer.

### 2. A short form in the quote vs a full name in the value
Same check (`ledger.py:224-228`). The value's words must be in the quote or the paragraph.
- **frames_0618, 120B run.** o3 (opposition party) judged "New Democratic Party" with the quote "For the first time the NDP, led by Layton, becomes the Official Opposition". Code lowered o3, and the dependency rule then lowered o4. Every other item was SUPPORTED. Right answer "16,351" refused at s6 and s8, ended blocked, NOT VERIFIED. Forced answered "16,351" at step 3, released.
- Offline (`gate_forms.py`) reproduces the downgrade with that quote.
- Minimal fix: also accept a value whose initials match a capitalised short form in the quote (NDP), or let the judge give the value as written in the quote.

### 3. Ordinals ("12th") vs plain numbers ("12")
The shared tokenizer keeps "12th" as one word, different from "12" (`values.py:52-59`).
- **Contract guard, frames_0174 and frames_0369 (both runs, cached contract).** The questions say "June 12th, 1994" and "the 12th of May". The first contract reply wrote "12" and was refused ("item names '12', which the question does not say"). Cost only: one extra call each (about 900 tokens). The retry was accepted.
- Offline only, no case in these runs: the ledger lowers value "35" against a quote saying "35th", and the answer check refuses draft "35" when the paragraph says "35th".
- Minimal fix: make the tokenizer split an ordinal suffix off a number ("12th" gives "12").

---

## Confirmed: metrics that do not measure what their label says

### 4. "Premature" leaves out early stops that CGLC passed on NOT VERIFIED
`metrics.py:324`: premature needs outcome "submitted". A CGLC answer passed on NOT VERIFIED has outcome "blocked", so it is never premature, even when the run stopped early with gold missing.
- In the scratch run, 3 CGLC runs stopped early that way, because the worker sent the same answer again without searching: **frames_0268 (step 12), frames_0618 (step 7), frames_0679 (step 7)**. All had gold missing. None counts as premature.
- So the report's "premature 17% vs 31%" (`reports/f-main-scratch_20261214_024802.txt`, line 91, and falsification condition 3) is **20 vs 31** when those 3 are counted. If every NOT VERIFIED answer delivered without all gold is counted (5 more that used all 20 turns), it is 25 vs 31.
- Fix: either count early-stopped NOT VERIFIED answers as premature, or print them as their own line next to it.

### 5. The comparison named before the run is not marked as such
`04_analyze.py:247-248` marks the forced-vs-cglc row as the pre-declared one only if **every** CGLC run had an extracted contract. 3 runs fell back to the one-item contract (0062, 0459, 0785), so the row lost its `*` and the footnote is missing (same report, line 79). With only one comparison p is unchanged (0.549). With `--tier full` (more arms), this row would wrongly be Holm-adjusted.
- Fix: test "the arm was run with `--contract extract`" (the arm's setting), not each run's outcome.

### 6. The grader gave opposite verdicts to answers that state the same facts
**frames_0695, 120B run.** Gold says the epidemic was in the "1820s"; every answer says "1820".
- CGLC s4 "...; Yellow fever, 1820; More than 700" was graded **right**.
- CGLC s3 / forced final "...; Yellow fever epidemic, 1820; More than 700 victims" was graded **wrong** ("1820 rather than the 1820s").
- In the scratch run, forced's final "...; yellow fever epidemic 1820; more than 700 victims at Colonial Park Cemetery" was graded **right**.

So the grader is not consistent about whether "1820" matches "1820s". Inference: in the scratch run, forced's "win" on 0695 rests on the lenient verdict. The first review counted 0695 as a question CGLC lost.
- Possible fix: grade each question's distinct answers in one call, or re-grade disagreeing near-duplicates.

### Checked and correct
- Sign test p = 0.549 (4 wins, 7 losses), paired 95% interval [-9.5, +3.5], Wilson [71, 87] for 80/100. I recomputed all three by hand.
- Controller share 30.5%. Calibration n = 45 is 67 allows minus 22 fast allows, as the text says. Gold read, over-executed, redirect and unneeded-checkpoint counts follow their definitions in `metrics.py:34-54`.
- The grader is the same for both arms. It sees only the question, the reference and the answer text, and each answer text gets one grade whichever arm wrote it (`06_grade.py:53-65, 160-191`). Code-graded rights ("exact"/"typed", 66 answers) all checked by hand: correct.

---

## Where the controller's tokens go (scratch run, 100 questions)

Controller: 3.38M tokens, **30.5%** of all tokens. Prompt tokens are 93% of that.

| Call type | Judge calls | Tokens | Share of controller |
|---|---|---|---|
| Mid-run, lease ran out | 345 | 2.22M | 65.5% |
| Mid-run, lease + budget tier | 48 | 0.33M | 9.7% |
| Mid-run, other (tier, stall) | 11 | 0.07M | 2.0% |
| Answer checks (finalize) | 115 | 0.67M | 19.8% |
| Contract extraction | 114 (14 retries) | 0.10M | 2.9% |
| Fast allows (22) and reused answer checks (12) | 0 | 0 | 0% |

What one judge call costs: prompt ≈ 1,480 + 266 × (paragraphs in the packet). The fit is tight (r = 0.94 over 519 calls). So **paragraph text is about 68% of controller tokens**. The fixed part (system prompt, tool, contract, ledger, search list) is about 23%, and replies about 7%.

## Proposed cuts (nothing changed; I need your OK)

**Cut 1 (recommended). Skip the judge when no new paragraph has arrived since the last judge call.**
- **194 of 404** mid-run judge calls had exactly the same paragraphs as the previous judge call: the worker's search returned only passages it had already read. That is 32 questions, up to 13 times in one (0176).
- Those calls used **1.26M tokens = 37% of controller tokens, about 11% of all tokens** (110.8k to about 98.2k per question; controller share 30.5% to about 21.6%).
- **In all 194, no item rose.** Reuse the last report and still work out the decision afresh, as the code already does for a repeated answer (`cglc.py:271-275`).
- Risk: the judge's "direction" and "different angle" are not refreshed, so the worker may hear the same REDIRECT note twice. Accuracy risk looks low (inference from the zero rises). It does change the code version.

**Cut 2. Send only new paragraphs plus the ones cited in the ledger, not every paragraph read.**
- Saves up to about 1.03M more tokens (30%) on top of Cut 1.
- Risk: real. The code sends everything on purpose, because an old paragraph can become relevant once an earlier item is found (`checkpoint.py:9-10`). I cannot test this without model calls. If you want it, it needs a measured trial.

**Cut 3. Lower the packet cap from 40 paragraphs.** 25 saves 3.7%, 20 saves 7.9%. Risk: the oldest uncited paragraphs are dropped (already on the first review's "looks odd" list).

**Cut 4. Shorten the judge prompt.** The system prompt (2,536 characters) and tool (1,375 characters) are about 950 tokens per call, about 15% in total. A realistic trim (for example the direction and progress wording) is maybe 3 to 4%. Risk: it changes the judge's behaviour and invalidates the cached replies. Low value.

**Not worth it:** fixing ordinals in the guard saves 2 calls (about 0.05%). Contract retries in total are about 1%.

**Not a token cut, possibly cheaper (unverified):** put the parts that do not change first (system, question, contract, paragraphs in reading order) and the ledger, searches and draft last. The provider could then reuse the start of the prompt, as it already does for the worker (68% of worker prompt tokens were served from cache). The token count the report uses stays the same.

---

## Looks odd, no proven harm in these runs

| What | Where | Why it stays here |
|---|---|---|
| Dates written in another order ("June 12, 1994" vs "12 June 1994") fail the answer check against a paragraph | `cglc.py:194` (`values.in_text` reads numbers only) | Offline only. They pass when the final item is SUPPORTED (`_consistent` compares dates). No case in the runs. |
| "thirty-fifth" is read as the number 30 | `values.py:169-176` (`parse`) | Offline: `same("thirty-fifth", "30")` is True, so the grader's code path would call it right. No such answer in the runs. |
| A number check ignores the unit: "5 km" passes against "5 miles" | `values.py:193-196` (`in_text`) | Offline. No case seen. |
| Accents and dotted short forms: "Sao Paulo" vs "São Paulo", "US" vs "U.S." do not match | `values.tokens` | Offline. No case seen. |
| A refused answer's own check is hidden when the final item is not SUPPORTED | `cglc.py:301` | The gate names ANSWER_* only then, and the trace does not log the judge's draft_matches_final. So I cannot count answer-check failures hidden behind EVIDENCE_GAP. |
| For a compute final item, code never compares the draft with the ledger's computed value | `cglc.py:189-190` | Allowed drafts differed from that value in 0677 ("5" vs "4"), 0713 ("0" vs "80"), 0637 ("143" vs "43"), 0171 ("Didier Drogba" vs "Yes"). All four were graded right, so the ledger's compute values are what is unreliable. |
| The grader is the same 120B model as the judge | `PROJECT.md` section 2 | The two could share errors in CGLC's favour on "released and right". Unproven. |
| "Memorised" counts exact match only | `metrics.py:326` | Undercounts on FRAMES, where most right answers need the grader. Labelled "exact match", so not wrong. |
| The worker prompt asks for "the shortest phrase ... a name, place, date or number" even when the question asks for several things | `frames.py:54-60` | May push toward one-part answers (0695 CGLC ended "more than 700"). Unproven, and changing it needs your OK (baseline rule). |
