# FRAMES scratch run: could CGLC raise accuracy here?

Run: `pilot/runs/frames-dev-scratch/` (30B worker, 120B judge, one run per arm, code 2326eda71e). Report: `f-main-scratch_20261214_024802.txt`.
Read-only check. No model calls, nothing pushed. "s6" = step 6 of that run.

## What I could and could not see

- Seen: every search (query, chunk ids, article ids), every checkpoint (decision, ledger, receipts with quotes), every draft, refusal and plain-text turn.
- Not seen: chunk text. The corpus is not in the repo, Hugging Face is blocked from here, and your computer was not reachable. So "passage never shown" means: the article came back, but neither the worker nor the judge ever stated the value. I call it **confirmed** only where the passage's chunk id is known from a quote (in the cglc run, or in the judge receipts of the earlier 120B run in `runs/frames-dev/`) and that chunk never reached the forced run.
- Both arms share a cache, so cglc repeats forced step for step until its first checkpoint. Differences start there.

Labels for why forced was wrong:
- **MISSING ARTICLE**: a gold article never came back in any search.
- **PASSAGE NOT SHOWN**: the gold article came back, but the chunk with the fact was never among the 5 shown.
- **MISREAD**: the fact was in front of the worker and it used the wrong number.
- **GRADER / QUESTION**: the grade or the question itself is the problem.
- **NO SUBMIT**: evidence read, turns ran out with no answer.

## 1. The 20 questions forced got wrong

| Q | Why forced was wrong (evidence) | What CGLC did (evidence) | End (forced → cglc) | More search could fix? |
|---|---|---|---|---|
| 0077 | MISSING ARTICLE (726). Capped. Searched for a Liverpool 2011 population 12 times (s5–s19), never got a Liverpool population chunk. | 10 REDIRECTs (s6–s19) asked for London and Sheffield figures. Worker kept querying Liverpool. Article 726 never came back. Capped. | wrong → wrong | Maybe. Unverified: gold is 11.3M, but the 120B run answered 9.2M (Liverpool + London + Sheffield). The gold value itself may be off. |
| 0078 | GRADER. Answer "67 metres". Receipts: Ushiku Daibutsu "100 m (330 ft)", Colossus "33 metres (108 feet)". 330 − 108 = 222 ft = gold. Grader said 67 m ≈ 220 ft, not 222. | Same steps. ALLOWED at s5. | wrong → wrong | No. Same answer in another unit. |
| 0090 | PASSAGE NOT SHOWN, uncertain. All 8 gold articles came back. Capped at s20 while still searching. | Judge only ever had 1 of the values (American Family Field, 342 ft). 14 REDIRECTs said "search each stadium". Worker repeated "Chase Field left field line distance feet" 6 times and never reached Rogers Centre (forced did, s18). Capped. Plain-text "329" at s20, not submitted. | wrong → wrong | Maybe. The 120B run said 331, but its receipts hold only 2 values. |
| 0122 | MISREAD. Forced s17 says "a width of 207.6 cm". The chunk reads "207.6 cm × 308 cm" (cglc receipt, para 5878): 207.6 is the height. Answer 88.8 is height minus height. Gold 211.2 = 308 − 96.8 (inferred). | Judge made the same misread (ledger o3 = "207.6 cm"). 12 REDIRECTs, mostly asking which Sondheim musical, which the worker already knew. Never reached article 2230 (forced did, s15). Capped. | wrong → wrong | No |
| 0145 | MISSING ARTICLE (217). Found only Fred Perry (s9). Capped. | REDIRECTs at s9, s13 and s18 named wheelchair players. The worker never searched for them. Draft "1909" refused at s16 (it was wrong). Blocked with "1909". | wrong → wrong | Maybe |
| 0176 | PASSAGE NOT SHOWN, **confirmed**. Both gold articles came back many times. In 14 checks the judge never found either 2020 rate. In the 120B run the judge quoted the 2020 row from chunk 21513. Neither 30B arm was shown that chunk. Capped. | No REDIRECT at all: 14 CONTINUEs (FALLBACK_SHORTEST_LEASE). Capped. | wrong → wrong | Yes |
| 0363 | MISSING ARTICLE (1310, 2436). Never found the 1954 slugging leader. Same kind of query 16 times. Capped. | s6 REDIRECT: "try different phrasing". Worker added "Ted Williams" (its own guess) and article 1310 came back. The judge accepted Ted Williams from a list row (para 43985). In the 120B run the judge quoted Willie Mays, ".659 slugging" (chunk 82892), which led to 519. Draft 507 blocked at s20. | wrong → wrong | Yes |
| 0481 | PASSAGE NOT SHOWN, **confirmed**. Both gold articles came back. The entry-list chunk 960 never did, though forced queried "1967 F1 South African drivers" 10 times. Capped. | **WIN.** s16 REDIRECT asked for a list of 1967 drivers with nationalities. The worker searched "Dave Charlton 1967 Formula One" (the name was its own idea). Chunk 960 came back at s16. ALLOWED at s18. | wrong → **right** | Yes |
| 0527 | PASSAGE NOT SHOWN, **confirmed**. The WWI row (chunk 83942) was never shown to forced. Capped. | **WIN.** s6 REDIRECT: "search specifically for Japan's WWI death toll". The s7 search brought chunk 83942. The worker answered 66409 (right). The judge worked out 53548% and refused it twice. Passed on NOT verified. | wrong → **right (not verified)** | Yes |
| 0545 | PASSAGE NOT SHOWN, uncertain. Forced saw 15 chunks of the Saramago article but never a count of works. Capped. | 14 REDIRECTs all asked for "a complete bibliography". Most searches found 0 new chunks. Draft "7" blocked at s20. | wrong → wrong | Maybe. The article is flagged template_stub, and the 120B run was also wrong (27). |
| 0587 | QUESTION / READING. The worker read the question as the 1901–02 season. Gold is the 1900–01 champion (Liverpool, Tom Watson). About 15 near-identical queries. Capped. | REDIRECTs at s17–s19 told the worker to stop "repeating searches that return only 1900–01 material", which pushed it away from the gold season. Capped. Plain-text "George Ramsay" at s20. | wrong → wrong | No |
| 0625 | MISREAD (inferred). Used 19,693, a basketball capacity row (receipt para 49279): 19,693 − 3,500 = 16,193. Gold 16,500 implies a 20,000 concert figure. | The worker's first draft at s6 was **"16500" (= gold)**. The judge refused it (ANSWER_MISMATCH, because its ledger held 19,693). The worker switched to 16193, which was ALLOWED at s7. | wrong → wrong | No. CGLC turned a right draft into a wrong released answer. |
| 0638 | MISSING ARTICLE (1537), and it stopped after 1 search. Answered 15, the number of Commonwealth realms, not member countries. | **WIN.** "15" refused at s2. The s5 REDIRECT said "or the number of Commonwealth member states". The s5 search used those words and brought article 1537. Answer 56. The judge refused it twice. Passed on NOT verified. | wrong → **right (not verified)** | Yes |
| 0685 | PASSAGE NOT SHOWN, **confirmed**. Saw only 2 chunks of each gold article, and the winner was never named. In the 120B run the judge quoted chunk 41265, "35 \| 2011 \| … Attack on Titan". Neither 30B arm was shown it. Capped. | 14 REDIRECTs, starting "find a list of winners by year". The worker then searched "… 2011" 9 times and got nothing new. Capped. Plain-text "12". | wrong → wrong | Yes |
| 0690 | QUESTION plus a worker misread. Answered "Flower" (the character), but the question asks for the voice actor. Gold Matt Damon comes from *IF*. Receipt 70326 lists both *IF* and *Despicable Me 4* in 2024, and "latest" fits DM4 better (my reading, unverified). | The judge set o4 = *Despicable Me 4*. 14 REDIRECTs, from s9 on asking for the DM4 cast. The *IF* article (1006) was never reached (forced reached it at s12). Blocked with "Flower". | wrong → wrong | No |
| 0719 | PASSAGE NOT SHOWN, and it stopped after 1 search. Submitted "Barack Obama" at s2. The "Opened \| 1886" chunk 41614 was never shown to forced. | **WIN.** Obama refused at s2. REDIRECT: "find Lagoon's opening year". The s3 search brought 41614 (1886). Grover Cleveland ALLOWED at s6. | wrong → **right** | Yes |
| 0768 | MISSING ARTICLE (686). Neither the worker nor the judge ever found the star year. Forced submitted 80 at s16. | 14 REDIRECTs asked for the star year. No new chunks after s5. Capped. Plain-text "93". | wrong → wrong | Maybe |
| 0781 | PASSAGE NOT SHOWN, uncertain. The worker fixed on "How to Lose a Guy in 10 Days" (it is in its queries from s5). The gold article came back as 6 chunks, and the winner was never stated. Capped. | 8 REDIRECTs (s4–s11) asked first for the speech year, then for a list of winners. Nothing new came back. Blocked with the same wrong title. | wrong → wrong | Maybe. The 120B run got it right, but no receipt backs it. |
| 0783 | NO SUBMIT. All 7 gold articles came back. The worker kept searching Vermont until the cap. | Same. At s20 the worker wrote "Maine, New Hampshire, Rhode Island" (= gold) as plain text, not submitted. Capped. | wrong → wrong | No |
| 0785 | PASSAGE NOT SHOWN, uncertain. Jefferson's 2023 total was never stated. Forced was made to submit at s20: "327 and -754". | The contract fell back to 1 item. REDIRECTs asked for Jefferson's 2023 total. No new chunks came back. Blocked with "327". | wrong → wrong | Maybe. In the 120B run the judge's receipt says only "over 1,000 receiving yards", so the exact number may not be in the text. |

## 2. The 7 questions CGLC lost (forced was right)

| Q | What went wrong under CGLC (evidence) | Whose error |
|---|---|---|
| 0153 | At s5 the controller told the worker "the paragraphs you have read cover every required item", based on a judge ledger with o3 = "1" (only Flin Flon counted). At s6 the worker's search was refused ("unknown tool": that lease offered only submit). "1" was ALLOWED at s7. Forced kept searching to s10 and answered 2. | Judge stopped too early, then a false allow |
| 0209 | Forced answered 7 at s7 without ever being shown Curris's birth date (chunk 19369 never reached forced), so its right answer was not grounded. In cglc, s9 showed "Born November 13, 1940". The worker did 1948 − 1940 = 8. The judge refused 8 twice (its own o7 was "30"). Blocked with "8". | Worker arithmetic. Forced's win looks like luck or memory (inferred). |
| 0252 | The judge misread the head-to-head table. It took receipt para 82859, "16. \| 2008 \| Wimbledon … \| 8 \| 8", as the 8th meeting, so o1 = 2008. 13 REDIRECTs then asked for "the 2009 US Open champion". The worker did open Roddick's article (s12) but never submitted. Capped. Forced answered Omaha. | Judge misread, and its redirects pointed away from gold |
| 0326 | The worker's "12 years" (right) was refused at s9 (EVIDENCE_GAP). The receipts hold both birth dates (1927, 1941), but the judge never accepted the ages. After 8 refusals the worker flipped between 12 and 13. Blocked with "13" at s19. | Gate refused a right answer until the worker changed it |
| 0601 | The worker wrote the right answer as plain text 15 times (s6–s20) and never called submit. Forced did that once (s6), then submitted at s7. The only visible difference: at s6 cglc added a note, "no support yet for (1) …". Why the worker stopped calling the tool is unknown. | Worker did not submit (cause unknown) |
| 0628 | The judge never marked anything supported (contract item 2 is "What is the answer to the question?"). After the s10 REDIRECT ("find a list of Rasengan users") the worker left Jiraiya out from s12 on. Refused. Blocked with 2 of the 3 names. | Judge found no support. That the redirect caused the dropped name is an inference. |
| 0695 | At s2 all 6 items were SUPPORTED by receipts, but the full answer was refused (ANSWER_UNGROUNDED, then ANSWER_MISMATCH "for the final item: (6) How many victims…"). The worker cut its answer down to "more than 700". That was ALLOWED at s8 and graded wrong as incomplete. | Gate checks only the last item, so it released a partial answer |

## 3. Tallies

**Forced's 20 wrong answers, by cause**
- The needed text never reached the worker: **14** (5 missing article, 9 passage not shown).
  - Confirmed that the passage exists in the corpus: **7** (0176, 0363, 0481, 0527, 0638, 0685, 0719).
  - Not confirmed: 7 (0077, 0090, 0145, 0545, 0768, 0781, 0785).
- Misread with the text in hand: 2 (0122, 0625).
- Grader or question problem: 3 (0078, 0587, 0690).
- Evidence read, never submitted: 1 (0783).

**Fixable by more search in principle: 7 confirmed, 14 at most.** The other 6 are not search problems.

**What CGLC did with those**
- Of the 14 search cases, CGLC fixed **4** (0481, 0527, 0638, 0719). 2 of those 4 were passed on NOT verified because the judge refused right answers.
- In all 4 wins the sequence was the same: a refusal or REDIRECT, then a search that brought a chunk forced never saw. That the redirect caused the search is inferred from timing and wording. In 0481 the name in the query was the worker's own.
- On the other 3 confirmed cases (0176, 0363, 0685), no redirect brought the passage. 0176 got no redirect at all.
- On the 6 non-search cases CGLC fixed none. In 0625 it refused the right draft.

**The 7 CGLC losses:** none came from missing evidence.
- 4 trace to the judge or the gate (0153, 0252, 0326, 0695).
- 3 trace to the worker (0209, 0601, 0628). The judge played a part in 0628.

**Ceiling on this run:** forced 80. If CGLC had fixed every search case and lost nothing, the ceiling would be 87 confirmed, 94 at most. In fact it gained 4 and lost 7 (77). This is one run per arm, so it is a hint, not a finding.

## 4. What the evidence directly shows (no design changes proposed)

- The answer check refused a right answer on 5 questions: 0625, 0326 and 0695 ended wrong; 0527 and 0638 ended right but NOT verified. Each time, the judge's own value (or its reading of only the last item) disagreed with the worker.
- REDIRECT texts repeat almost word for word, and the worker often repeats one query (0090: 6 times; 0545: 14 redirects, mostly 0 new chunks). Most redirects fetched nothing new.
- In 0587, 0252 and 0690 the judge's reading pushed the redirects away from the gold passage.
