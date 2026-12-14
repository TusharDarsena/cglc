# CGLC code review: what the traces prove

Read-only review of `main` at 91fe458. No repo edits, no model calls.
Evidence: `pilot/runs/frames-dev-scratch/` (30B worker, 120B judge, forced vs cglc), graded with `pilot/grades/frames_dev_100.json`.
"s8" = step 8. Scripts to repeat every number: `analysis/review-scripts/` (run with plain `python`, they only read the traces).

**Code version note (inference).** The traces say code `2326eda71e`, which matches no commit. The controller files (cglc, policy, ledger, checkpoint, contract, values, signals, worker) are byte-identical between the commit that added these runs (3274cae) and today's HEAD, so the offline tests below run the same controller code. Only llm.py and runner.py changed since.

**The big picture first.** CGLC refused a right answer at least once on **28** questions (62 refusals). (An earlier version of this file said 23 and 17; that counted only evidence-gap refusals and mixed questions that had both kinds.)
- **15**: every refusal rested only on the judge's own UNSEEN/PARTIAL verdicts.
- **3** (0459, 0527, 0625): the judge said the answer did not match its own final value.
- **5** (0092, 0268, 0369, 0432, 0641): code lowered an item, but the judge also left other items open.
- **5** (0254, 0622, 0680, 0695, 0758): a code check alone caused the refusal.
So most false blocks are the judge, not code bugs. (`codeblock.py`)

**What forced did on the 15 judge-only questions:** forced was right on 14, wrong on 1 (0638). CGLC: 7 were accepted later with the same answer (0251, 0425, 0463, 0518, 0558, 0714, 0736), 6 ended right but NOT VERIFIED (0102, 0206, 0246, 0301, 0618, 0679), 0638 ended right but NOT VERIFIED where forced was wrong (a win), and 0326 flipped to a wrong answer (a loss). On all 28: forced right 25; not right on 0527 (no answer), 0625 and 0638.

---

## Confirmed bugs, most questions affected first

### 1. The answer check only knows the last item, and decides by word count
`cglc.py:185-197` (`_grounded`), `cglc.py:30-36` (`_consistent`), `cglc.py:199-207` (fast allow, no judge call).

- A draft passes if its exact word sequence is in **one** paragraph, or if it shares at least half its words with the **last item's** value.
- So a question that asks for two or more things can only pass if the last part is at least half the answer's words.
- **frames_0695** (CGLC lost a question forced got right). The question asks for 5 things. At s2 all 6 items were SUPPORTED, each with a code-checked quote, and the full right answer was refused with "Your answer is not stated in the paragraphs you have read" (false: every part is in a receipt). Refused again at s4. The worker cut it down; "more than 700" (= last item only) was allowed at s8 without a judge call. Graded wrong.
- **frames_0758.** Two mayors asked. s8 "Henry O. Fairbanks and Thomas P. Koch" refused (ANSWER_UNGROUNDED). s9 "Henry O. Fairbanks, Thomas P. Koch" allowed, same evidence, no judge call. The only change was the word "and": 3 of 7 words match the last item (under half), 3 of 6 match (exactly half).
- Offline test (`offline_test.py`, real code, logged quotes): reproduces both verdicts. It also shows "Thomas P. Koch, wrong Name" passes the fast path (no case of this in the run).
- Minimal fix: when the question asks for several things, check each asked part against its own item (or let the judge say which items the answer must contain), and drop the word-share rule in favour of "every part matches a verified item value".

### 2. The contract guard rejects re-wordings, and the fallback contract then refuses a right answer
`contract.py:205-208` (guard via `outside_facts`, `contract.py:130-147`), fallback in `cglc.py:109-112`.

- The guard treats an expansion of the question's own words as outside knowledge: question "WWII" vs item "World War II", question "90's" vs item "1990s". Both reproduced offline.
- Both tries refused, so the run fell back to a 1-item contract (the whole question as one evidence item).
- **frames_0459** (harm). Fallback contract. The ledger accepted "42" (the dog-teeth count) as the value of the whole question, because "42" is in a receipt. The right answer "13/3" was refused at s8 (ANSWER_MISMATCH vs 42) and s11, ended blocked, NOT VERIFIED.
- **frames_0062.** Same fallback, still right. No harm.
- Minimal fix: let the guard accept common expansions of words the question uses (abbreviations, decades), or refuse only proper names that share no token with the question.

### 3. A list-valued item is checked against one quote
`ledger.py:224-228` (value check), judge schema allows one `paragraph_id` and one `quote` per item (`checkpoint.py:64-72`).

- When the contract has a "for each X" item, the judge's value lists several facts from several paragraphs, but it can give only one quote. Code then finds most of the value missing and lowers the item to PARTIAL.
- **frames_0680.** o2 "Jenny Shipley: 8 December 1997; Helen Clark: ...; Jacinda Ardern: ..." and o3 (birth dates) were judged SUPPORTED, lowered by code ("value is not in the cited paragraph"). The dependency rule (`ledger.py:229`) then lowered o4 and o5. Right answer "Helen Clark" refused at s6, s8, s9; ended blocked, NOT VERIFIED.
- **frames_0268** (partial). o1 "Lincoln, Jefferson, Roosevelt, Washington, Kennedy" with one Lincoln quote; code lowered it at s7 onward. The judge had also called it PARTIAL mid-run, so code is not the only cause.
- Offline test reproduces the 0680 downgrade with all three dates present in read paragraphs.
- Minimal fix: allow several quotes per item, or have extraction split "for each" items into one item per entity.

### 4. A fact the question itself gives can never be supported
`ledger.py:225-226` ("no verified quote"), extraction prompt `contract.py:153-176` has no kind for given facts.

- **frames_0622.** "If Alice turned 36 on the day JFK was assassinated..." Extraction made "Alice's age on that day" an evidence item. No paragraph can state it, so it stayed PARTIAL and blocked o5. Right answer "61" refused at s3, s9, s12, s14, s15; ended blocked, NOT VERIFIED.
- Minimal fix: a "given" item kind that the question text itself satisfies.

### 5. 04_analyze calls graded counts "exact"
`04_analyze.py:125, 136, 140, 144`. With `--grades`, `is_right` uses the grader, but the labels still say "exact-right" and "exact match, released (verified)".
- Evidence: `reports/f-main-scratch_20261214_024802.txt` line 64 "exact-right 63" and line 69 "exact match, released (verified) 63/100", while line 36 says exact match is 39/100. 63 is the graded count (line 40).
- Report wording only, no run behaviour changed. Fix: say "correct" when grades are given.

### Already established, one detail added
Stall streak resets at each checkpoint (`cglc.py:167-174`). Added: 449 of the 466 leases issued were 1 search, and patience is 2, so inside a 1-search lease a stall can never fire (and the `stalled` input to scoring is always false there).

### Behaviour confirmed, outcome not proven
**Second "you have everything" note offers no search** (`policy.py:281-283`, `finalize_escalate_after=1`). CGLC.md section 5 says it is a one-search lease. In **frames_0153** the s6 note was word-for-word the s5 one, the worker tried to search and got "unknown tool", and the judge's wrong "1" was allowed at s7. Forced kept searching and got 2. That the blocked search would have fixed it is an inference; the root error is the judge's "1".

---

## Looks odd, no evidence of harm in this run

| What | Where | Why it stays here |
|---|---|---|
| Names from read paragraphs pass the angle filter | `cglc.py:221-235` | True from the code, and intended. In 0252 the redirects followed the judge's misread, but the harm is the misread, not the filter. |
| Judge thinking is off | `policy.py:70` | Deliberate, documented. No way to test it from this run. |
| Packet cap of 40 paragraphs drops the oldest uncited ones | `cglc.py:210-219` | Hit in 0246, 0254, 0301, 0783. Whether a dropped chunk held the fact needs chunk text (corpus not reachable from here). |
| Compute items need no quote, and extraction labels some lookups "compute" | `ledger.py:219-221`, `cglc.py:189` | 0007, 0174, 0634 are lookups labelled compute; all three ended right. |
| An item's value passes if any kept receipt has it, even one from another paragraph | `ledger.py:216-228` | Seen in 0459 s8 ("42" credited to the Se7en quote). Its harm is counted under bug 2. |
| A PARTIAL item lowers every item that depends on it | `ledger.py:229` | Design rule. Harmful only when the upstream item was lowered wrongly (0680, bug 3). |
| Blocker and silence triggers never fired (0 of 554 checkpoints) | `cglc.py:150-155` | Corpus search always returns hits; lease always ends first. Untested, not broken. |
| Forced trace holds frames_0209 twice (an error run, then a real one) | trace | Any script must take the last run_end. I did not check whether 04_analyze does. |

Earlier claims I checked and do **not** support as bugs: notes to the worker do not raise plain-text (invalid) replies (8% of turns with a note, 10% without).
