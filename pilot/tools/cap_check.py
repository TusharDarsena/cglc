"""Diagnosis only (reads GOLD): rows that hit the turn cap, and for each open item whether its gold paragraph
was ever shown (top 5 of a search). See judge-stuck-summary.md.
Run from `pilot`:  py tools/cap_check.py RUN.jsonl [DATA.jsonl]   (DATA defaults to data/musique_full_dev_100.jsonl)
"""
import json, sys, collections, re
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from metrics import load_runs
data = sys.argv[2] if len(sys.argv) > 2 else 'data/musique_full_dev_100.jsonl'
gold = {}
for l in open(data, encoding='utf-8'):
    r = json.loads(l)['gold']; gold[r['id']] = r
def norm(s): return re.sub(r'[^a-z0-9 ]', ' ', (s or '').lower()).split()
def right(tid, a):
    g = gold[tid]; al = [g.get('answer')] + list(g.get('aliases') or [])
    na = ' '.join(norm(a))
    return bool(na) and any(' '.join(norm(x)) and (' '.join(norm(x)) in na or na in ' '.join(norm(x))) for x in al if x)
f = sys.argv[1]
runs = load_runs(f)
done = {k: r for k, r in runs.items() if r.finished}
print('finished', len(done), 'of', len(runs))
tab = collections.Counter()
rej = collections.Counter()
for tid, r in done.items():
    twin = tid.endswith('~u'); e = r.end; capped = e['steps'] >= r.max_steps
    a = e.get('answer') or (r.drafts[-1][1] if r.drafts else None)
    ok = right(tid, a) if a else False
    first_right = next((s for s, d, acc in r.drafts if right(tid, d)), None)
    tab[('twin' if twin else 'ans', e['outcome'], 'cap' if capped else 'early', 'right' if ok else 'wrong')] += 1
    if not twin and capped and ok:
        led = r.final_ledger or {}
        st = collections.Counter(v.get('status') for v in led.values())
        rej[(first_right is not None and first_right < 12, tuple(sorted(st.items())))] += 1
for k, v in sorted(tab.items()): print(k, v)
print('answerable, at cap, right answer: (first right draft before turn 12?, final ledger statuses)')
for k, v in rej.most_common(): print(' ', k, v)
print('--- answerable rows at the cap: each item not SUPPORTED, was its gold paragraph shown (top 5)?')
shown_c = collections.Counter()
for tid, r in done.items():
    if tid.endswith('~u') or r.end['steps'] < r.max_steps: continue
    led = r.final_ledger or {}
    subs = gold[tid]['sub_questions']
    seen = set(r.seen())
    keys = list(led.keys())
    out = []
    for i, k in enumerate(keys):
        if led[k].get('status') == 'SUPPORTED' or i >= len(subs): continue
        p = subs[i]['paragraph_support_idx']
        first = next((s.step for s in r.read_searches() if p in s.ids), None)
        shown_c['shown' if p in seen else 'never shown'] += 1
        out.append(f"{k}:{led[k].get('status')} para {p} {'first shown turn %s' % first if first else 'NEVER shown'}")
    a = r.end.get('answer')
    print(tid[:40], 'right' if a and right(tid, a) else 'wrong', '|', '; '.join(out))
print(shown_c)
print('--- the open items, by question text')
for tid, r in done.items():
    if tid.endswith('~u') or r.end['steps'] < r.max_steps: continue
    led = r.final_ledger or {}; subs = gold[tid]['sub_questions']
    for i, k in enumerate(led):
        if led[k].get('status') != 'SUPPORTED' and i < len(subs):
            print(' ', tid[:34], k, subs[i]['question'][:70], '->', subs[i]['answer'][:30])
