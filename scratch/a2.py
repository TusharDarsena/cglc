import sys, json, collections, statistics, re
sys.path.insert(0, r"C:\Users\asus\Downloads\cglc\pilot")
from pathlib import Path
import musique as mq
from metrics import load_runs, run_metrics
from tracelog import read_trace
from search import PoolSearch
P=r"C:\Users\asus\Downloads\cglc\pilot\runs\base_nvidia-nemotron-3.5-super-vl-120b-a12b_20261211_103250.jsonl"
D=r"C:\Users\asus\Downloads\cglc\pilot\data\musique_dev_100.jsonl"
raw={}
for l in open(D,encoding="utf-8"):
    d=json.loads(l); raw[d["task"]["id"]]=d
tasks={t.id:(t,g) for t,g in mq.load_jsonl(Path(D))}
ev=list(read_trace(P))
bytask=collections.defaultdict(list)
for e in ev:
    if "task" in e: bytask[e["task"]].append(e)
runs=load_runs(P)
ms={t:run_metrics(t,r,tasks[t][1]) for t,r in runs.items()}
M=list(ms.values())

# ---- 1. truncation (finish_reason=length) vs outcome
trunc={t:sum(1 for e in es if e["kind"]=="model_call" and e["finish_reason"]=="length") for t,es in bytask.items()}
print("== 1. runs with >=1 truncated turn:",sum(1 for v in trunc.values() if v>0))
for o in ("capped","submitted"):
    g=[m for m in M if m.outcome==o]
    print(f"   {o}: {sum(1 for m in g if trunc[m.task_id]>0)}/{len(g)} had a truncation")

# ---- 2. cross-tab outcome x gold-found x correct
print("\n== 2. outcome x gold-found x EM/F1")
tab=collections.defaultdict(list)
for m in M:
    tab[(m.outcome, "gold-found" if m.gold_step is not None else "gold-missed")].append(m)
for k,g in sorted(tab.items()):
    print(f"   {k[0]:<9} {k[1]:<11} n={len(g):>3}  EM={sum(m.em for m in g):>3}  meanF1={statistics.fmean(m.f1 for m in g):.2f}")

# ---- 3. reachability of missing gold by oracle step queries
def subq_queries(raw_gold_decomp):
    ans={}
    out=[]
    for i,sq in enumerate(raw_gold_decomp,1):
        q=sq["question"]
        for k,a in ans.items(): q=q.replace(f"#{k}",a)
        out.append((q,sq["paragraph_support_idx"]))
        ans[i]=sq["answer"]
    return out
print("\n== 3. For runs where gold was NEVER all found: could an oracle-sequenced query have reached each missing gold paragraph (BM25 top-3)?")
reach=collections.Counter(); rows=[]
for m in M:
    if m.gold_step is not None: continue
    task,gold=tasks[m.task_id]
    seen=set()
    for _,_,idxs in runs[m.task_id]["searches"]: seen.update(idxs)
    missing=[i for i in gold.supporting_idx if i not in seen]
    ix=PoolSearch(task)
    qs=subq_queries(gold.sub_questions)
    reachable=0
    for q,sup in qs:
        if sup in missing:
            top=[h.idx for h in ix.search(q,3)]
            if sup in top: reachable+=1
    # also full-question query
    fq=[h.idx for h in ix.search(task.question,3)]
    rows.append((m.task_id,m.outcome,len(missing),reachable))
    reach[(m.outcome, "all-missing-reachable" if reachable==len(missing) else "some-unreachable")]+=1
for k,v in sorted(reach.items()): print("  ",k,v)
print("   (missing paragraphs: total", sum(r[2] for r in rows), " reachable by oracle subquestion:", sum(r[3] for r in rows),")")

# ---- 4. stall signals: Jaccard of query tokens, unique passage rate
STOP=set("a an the of in on at to for and or is are was were be by with as from that this which who whom what when where how did does do his her its their it".split())
tok=lambda s:set(w for w in re.findall(r"[a-z0-9]+",s.lower()) if w not in STOP)
def signals(r):
    seen=set(); prevq=[]; out=[]
    for step,q,idxs in r["searches"]:
        tq=tok(q)
        J=max((len(tq&p)/len(tq|p) for p in prevq),default=0.0) if tq else 0
        new=[i for i in idxs if i not in seen]
        upr=len(new)/max(1,len(idxs))
        out.append((step,J,upr)); seen.update(idxs); prevq.append(tq)
    return out
def stall_fire(sig,tJ,tU,p):
    run=0
    for step,J,u in sig:
        run = run+1 if (J>=tJ and u<=tU) else 0
        if run>=p: return step
    return None
print("\n== 4. Would a Jaccard/UPR stall trigger separate runs? (tau_J, tau_U, p) -> fires on: capped-gold-found / capped-gold-missed / submitted-gold-found / submitted-gold-missed")
groups=collections.defaultdict(list)
for m in M:
    groups[(m.outcome,"found" if m.gold_step is not None else "missed")].append(m)
for (tJ,tU,p) in [(0.5,0.34,2),(0.6,0.34,2),(0.5,0.0,2),(0.4,0.34,3),(0.6,0.0,3)]:
    s=[]
    for k in [("capped","found"),("capped","missed"),("submitted","found"),("submitted","missed")]:
        g=groups[k]; fired=[m for m in g if stall_fire(signals(runs[m.task_id]),tJ,tU,p)]
        s.append(f"{len(fired)}/{len(g)}")
    print(f"   tJ={tJ} tU={tU} p={p}:  "+"  ".join(s))
# average J/UPR by outcome group
for k,g in groups.items():
    allJ=[x[1] for m in g for x in signals(runs[m.task_id])]; allU=[x[2] for m in g for x in signals(runs[m.task_id])]
    print(f"   {k}: mean J={statistics.fmean(allJ):.2f} mean UPR={statistics.fmean(allU):.2f} (searches={len(allJ)})")

# ---- 5. waste in tokens/calls
print("\n== 5. cost: where do calls go?")
tot=sum(m.steps for m in M)
cap_calls=sum(m.steps for m in M if m.outcome=="capped")
cap_found_calls=sum(m.steps for m in M if m.outcome=="capped" and m.gold_step is not None)
waste=sum(m.waste for m in M)
print(f"   total calls {tot}; calls in capped runs {cap_calls} ({100*cap_calls/tot:.0f}%); of which gold-found capped {cap_found_calls}; 'waste' steps after gold {waste} ({100*waste/tot:.0f}%)")
capcorr=[m for m in M if m.outcome=="capped"]
print("   capped runs by hop:",collections.Counter(m.hops for m in capcorr), " mean EM of all runs:",statistics.fmean(m.em for m in M))

# ---- 6. submitted & gold-found but wrong: reasoning/format errors
print("\n== 6. submitted with all gold retrieved but not EM:")
bad=[m for m in M if m.outcome=="submitted" and m.gold_step is not None and not m.em]
print("   n =",len(bad)," of submitted&gold-found:",sum(1 for m in M if m.outcome=="submitted" and m.gold_step is not None))
for m in bad:
    task,g=tasks[m.task_id]; a=runs[m.task_id]["end"]["answer"]
    print(f"   F1={m.f1:.2f} hops={m.hops} gold={g.answer!r} ans={a!r}")
