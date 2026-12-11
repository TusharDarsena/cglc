import sys, json, collections, statistics
sys.path.insert(0, r"C:\Users\asus\Downloads\cglc\pilot")
from pathlib import Path
import musique as mq
from metrics import load_runs, run_metrics
from tracelog import read_trace
P=r"C:\Users\asus\Downloads\cglc\pilot\runs\base_nvidia-nemotron-3.5-super-vl-120b-a12b_20261211_103250.jsonl"
tasks={t.id:(t,g) for t,g in mq.load_jsonl(Path(r"C:\Users\asus\Downloads\cglc\pilot\data\musique_dev_100.jsonl"))}
ev=list(read_trace(P))
bytask=collections.defaultdict(list)
for e in ev:
    if "task" in e: bytask[e["task"]].append(e)
runs=load_runs(P)
ms={t:run_metrics(t,r,tasks[t][1]) for t,r in runs.items()}
# invalid turns per outcome
inv=collections.Counter(); 
for t,es in bytask.items():
    n=sum(1 for e in es if e["kind"]=="invalid_turn")
    inv[(ms[t].outcome,n)]+=1
print("invalid turns by outcome:",sorted(inv.items()))
print("\nsample invalid_turn texts:")
k=0
for t,es in bytask.items():
    for e in es:
        if e["kind"]=="invalid_turn":
            print(t, e["step"], repr(e["text"][:200])); k+=1
    if k>12: break
# finish reasons
fr=collections.Counter()
for e in ev:
    if e["kind"]=="model_call": fr[(e["finish_reason"],e["n_tool_calls"])]+=1
print("\nfinish_reason,n_tool_calls:",fr)
