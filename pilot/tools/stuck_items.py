"""Diagnosis only (reads GOLD): for every answerable row that hit the cap (24), each item not SUPPORTED at the
last judge call: the gold sub-question, the gold paragraph text, and the judge's saved verdict (cache only).
See judge-stuck-summary.md.
Run from `pilot`:  PYTHONIOENCODING=utf-8 py tools/stuck_items.py RUN.jsonl DATA.jsonl
"""
import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1])); sys.path.insert(0, str(Path(__file__).resolve().parent))
import checkpoint
from judge_bench import build_cases, packet_for
from decision_audit import load_gold, load_runs
from policy import Config
from llm import ChatClient
run, data = sys.argv[1], sys.argv[2]
gold = load_gold(data); runs = load_runs(run)
cfg = Config.make({}); salt, extra = cfg.salt, cfg.judge_extra()
cl = None
for tid, ev in runs.items():
    end = next((r for r in ev if r['kind'] == 'run_end'), None)
    if not end or tid.endswith('~u') or end['steps'] < 24: continue
    task, g = gold[tid][0], gold[tid][1]
    text = {p['idx']: p for p in task['paragraphs']}
    cases = build_cases(ev, task)
    if not cases: continue
    start = next(r for r in ev if r['kind'] == 'run_start')
    cl = cl or ChatClient(start['judge_model'], api_key='offline-cache-only')
    c = cases[-1]
    pkt, _ = packet_for(c, set())
    msgs = [{"role": "system", "content": checkpoint.SYSTEM}, {"role": "user", "content": pkt}]
    p = cl._cache_path(cl._payload(msgs, [checkpoint.TOOL], extra), salt)
    rep = {}
    if p.exists():
        m = json.loads(p.read_text(encoding='utf-8'))['message']
        for tc in m.get('tool_calls') or []:
            try: rep = {i['id']: i for i in json.loads(tc['function']['arguments'])['items']}
            except Exception: pass
    subs = g['sub_questions'] if isinstance(g, dict) else g.sub_questions
    led = c.record['ledger']
    print(f"\n##### {tid}  (last judge call step {c.record['step']}, cache {'hit' if p.exists() else 'MISS'})  answer {end.get('answer')!r}")
    for i, (k, e) in enumerate(led.items()):
        if e['status'] == 'SUPPORTED' or i >= len(subs): continue
        s = subs[i]; pid = s['paragraph_support_idx']
        r = rep.get(k, {})
        print(f"  {k} [{s['question']}] gold={s['answer']!r}  para {pid} in packet: {pid in c.read}")
        print(f"     GOLD PARA: {text[pid]['title']} | {text[pid]['text'][:400]}")
        print(f"     JUDGE: {r.get('status')} value={r.get('value')!r} quote={str(r.get('quote'))[:150]!r}")
