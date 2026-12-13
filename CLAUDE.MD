# Rules for agents working on CGLC

## About me
- I know CGLC well. Do not explain it back to me.
- I am not a coding expert. Use plain words. If you need a technical word,
  explain it in a few words. 

1. HOW THIS USER WORKS 
- Plain words, simple answers.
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


## When you finish
- give summary of what you did in plain words
