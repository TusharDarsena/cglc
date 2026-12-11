# Rules for agents working on CGLC

## About me
- I know CGLC well. Do not explain it back to me.
- I am not a coding expert. Use plain words. If you need a technical word,
  explain it in a few words. 

## Say how big the work was (most important)
- Tell me honestly if the work was small. Never call tidying a "restructure"
  or "ready for the future".
- If I ask for improvements, look for real problems: repeated code, wasted
  model calls, slow parts. List them with file and function.
  Do not fix them by just moving code around.
- If there is little worth improving, say so. Do not invent work to look busy.

## Before writing code
- Read the files you will change and the ones that call them.
- Send a plan :
  - the problem, with file and function
  - the smallest change that fixes it
  - new files, and why an existing file cannot hold them

Bad: "I'll restructure the pilot so it is ready for CGLC."
Good: "Problem: run_worker() in worker.py can't force an answer on the last
turn without editing the loop. Fix: two small hooks in worker.py. No new
files. About +40 / -10 lines. Small change. Saves no model calls."
Bad: "I'll restructure the pilot so it is ready for CGLC."
 
Good:
> Problem: `run_worker()` in worker.py has its behaviour fixed inside the loop, so a
> forced-answer version needs the loop edited or copied.
> Change: two hooks, before each model call and on `submit_answer`.
> Files: worker.py only. No new files. About +40 / -10 lines.
> Size: a small refactor. It saves no model calls and does not change answers.
 
## 2. A new file needs a reason
Bad: adding diagnose.py for checks only 04_analyze.py calls, or arms.py for two
classes of a few lines each.
Good: put them in 04_analyze.py and worker.py. Split a file when a second caller
needs the code, or it has become hard to read, and say which.

## While writing code
- Do only what I approved. Mention other ideas in one line each. Do not
  build them.
- Edit existing code before adding new code. Reuse what exists.
- A new file needs a reason: a second place needs the code, or the file
  is too hard to read. Say which.
- No unrelated rewrites, renames or reformatting.
- Never remove or change an option, output line or default value without
  asking. Example: do not drop --name or change max_tokens quietly.

## Protect my results
- Do not change what the baseline sends to the model (SYSTEM, TOOLS,
  message order, max_tokens) without asking. Changes mean new model calls
  and results that no longer compare.
- The agent and the controller must never see the gold answer or anything
  that gives it away: answers, aliases, intermediate answers, `is_supporting`,
  `paragraph_support_idx`, gold paragraph ids.
- One exception: the contract. The controller may be given the sub-question
  texts of the benchmark's decomposition (the "obligations") with every
  answer removed. Check each time that no sub-question contains an answer
  string (last check: 0 of 299). Gold is still used for scoring only.
- metrics.py counts only outcomes it knows. If you add a new outcome,
  add it there, or those runs vanish from results.
- Stuck settings were picked on the 100 pilot questions. Warn me if a
  result depends on them.
- Check that no run goes missing after your change.

## When you finish
For each change, in plain words:
- Before: what happened
- Now: what happens
- Why it matters for me
