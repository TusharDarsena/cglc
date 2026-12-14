"""Diagnosis only (reads GOLD): rebuild one judge input (packet) from a cglc trace and print it with the saved
judge reply, read from the cache only (no model call). See judge-stuck-summary.md.
Run from `pilot`:  PYTHONIOENCODING=utf-8 py tools/judge_look.py RUN.jsonl DATA.jsonl TASK_ID [CALL_INDEX, default -1 = last]
"""
import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1])); sys.path.insert(0, str(Path(__file__).resolve().parent))
import checkpoint
from judge_bench import build_cases, packet_for
from decision_audit import load_gold, load_runs
from policy import Config
from llm import ChatClient
run, data, tid = sys.argv[1], sys.argv[2], sys.argv[3]
which = int(sys.argv[4]) if len(sys.argv) > 4 else -1
gold = load_gold(data); runs = load_runs(run)
ev = runs[tid]; task = gold[tid][0]
cases = build_cases(ev, task)
start = next(r for r in ev if r['kind'] == 'run_start')
cl = ChatClient(start['judge_model'], api_key='offline-cache-only')
cfg = Config.make({}); salt, extra = cfg.salt, cfg.judge_extra()
c = cases[which]
pkt, _ = packet_for(c, set())
msgs = [{"role": "system", "content": checkpoint.SYSTEM}, {"role": "user", "content": pkt}]
p = cl._cache_path(cl._payload(msgs, [checkpoint.TOOL], extra), salt)
print('cases', len(cases), 'step', c.record['step'], 'cache hit', p.exists())
print('=== PACKET ===\n' + pkt)
if p.exists():
    d = json.loads(p.read_text(encoding='utf-8'))
    m = d['message']
    print('=== REPLY content ===', (m.get('content') or '')[:1500])
    for tc in m.get('tool_calls') or []:
        print('=== TOOL ARGS ===', tc['function']['arguments'][:4000])
