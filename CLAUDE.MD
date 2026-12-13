# Rules for agents working on CGLC

## Documentation, read in full when needed
- `CGLC.md`: the design and what the code does, code map, where code differs from the design doc.
- `PROJECT.md`: setup, datasets, how contracts are made, how to run, results so far, open items.
- `REASONING.md`: why it is built this way, the literature (unverified), ideas to try after.
- Old docs are in `old archive stale/`. They are out of date. Do not use them.
- If a doc and the code disagree, the code is right. Fix the doc.

## Debugging a FRAMES run: use `pilot/tools/trace_view.py`
Traces keep only chunk ids and scores, not text, so questions like "was the passage ever shown?" or "what rank did that query give the chunk?" cannot be answered from the trace alone. Use the tool. Do not rebuild the index or write your own timeline script (that cost a whole session once).
- Run from `pilot`. Start with `py tools/trace_view.py check RUN...`. It must say 0 differ, or ranks cannot be trusted.
- Then `py tools/trace_view.py timeline forcedRUN cglcRUN --task frames_0090 --text 150` for the story of one question. The other commands are listed at the top of the file.
- `replay RUN... --fact NAME=id,id` is the "what if a repeated query returned the next page?" test, and it says whether a stall checkpoint came right after each repeat. It does not simulate the worker's later choices: an upper bound, not a prediction.
- It reads gold on purpose (diagnosis only). Keep it and any new analysis helpers in `pilot/tools/`, not top-level `pilot/*.py`, so `tracelog.code_version()` does not change.
- Say "shown" only as "in the top 5 of a search": that is all the worker sees.

## Things agents keep getting wrong
- The runs compared are `forced` (without CGLC) and `cglc`. Never compare against `base` alone.
- On FRAMES the contract source is **not decided** by the user. Extraction is a test, not a decision. Do not describe it as settled.
- Keys are in `inspect dataset/env.env`. Never print a key value.
- Use `py` for Python on this machine. Run commands from the `pilot` folder.
- Do not edit top-level `pilot/*.py` files without need. `tracelog.code_version()` hashes them, so an edit makes older traces count as a different code version.
- The ablation arms (`cglc-lean`, `-gate`, `-nostall`, `-noscore`, `-fixed`, `-noredirect`, `-silent`, `-always`, `budget`) were deleted on purpose. They are in git commit `0f91b11`. Do not bring them back unasked.
- FRAMES runs before 2026-12-14 (`runs/frames-dev`, `runs/frames-dev-scratch`) used the plain search and the old stall rule. They are a different code version from later runs: compare them per question with `trace_view`, not by the headline score.
- Do not claim code replays arithmetic. It does not. A compute item only needs a non-empty value.
- Do not call a result a finding from one run per arm.

## About me
- I know CGLC well. Do not explain it back to me.
- I am not a coding expert. Use plain words. If you need a technical word,
  explain it in a few words. 

1. HOW THIS USER WORKS 
- Plain words, simple answers. complex long answers makes the users mind a mess.
- For every choice they want the reason. No generic AI answers. When they ask "how does X work", answer with reasoning, not with pilot numbers or a literature summary.
- an agent summarised papers instead of working out the design when required dont do that.

- They want the full CGLC as the architecture document describes it. Do not propose a "v1" or "v2".
- Say "unverified" or "I don't know" plainly.

- Code first, tests after. Do not fill the chat with test files. 



## Say how big the work was 

- If I ask for improvements, look for root cause, dont jump to conclusions
  Do not fix them by just moving code around.
- Do not invent work to look busy.

## Before writing code
- Read the files you will change and the ones that call them.
- Send a plan 
Bad: "I'll restructure the pilot so it is ready for CGLC.
Good: "Problem: run_worker() in worker.py can't force an answer on the last
turn without editing the loop. Fix: two small hooks in worker.py. No new
files. 


## While writing code

- Edit existing code before adding new code. Reuse what exists.
- A new file needs a reason: a second place needs the code, or the file
  is too hard to read. Say which.


## basic rules
- Do not change what the baseline sends to the model (SYSTEM, TOOLS,
  message order, max_tokens) without asking. 
- The agent and the controller must never see the gold answer or anything
  that gives it away: answers, aliases, intermediate answers, `is_supporting`,
  `paragraph_support_idx`, gold paragraph ids.
- One exception: the contract. The controller may be given the sub-question
  texts of the benchmark's decomposition (the "obligations") with every
  answer removed. Check each time that no sub-question contains an answer
  string (last check: 0 of 299). Gold is still used for scoring only.
- This exception is MuSiQue only. FRAMES has no sub-questions. Its contracts
  are written by the model from the question text and are checked the same way
  (last check: 0 of 127 items on 40 questions held a gold answer).


## When you finish
- give summary of what you did in plain words
