"""Read a FRAMES trace as a person would: with the chunk text, the gold flags and the BM25 ranks.

READ-ONLY. It changes no run, makes no model call, and lives in pilot/tools/ so `tracelog.code_version()`
(which hashes only the top-level pilot/*.py files) does not change. It reads GOLD to diagnose. Never import it
from the worker, the controller or the judge.

Why it exists: a trace stores only chunk ids and scores, not text. Every "was the passage ever shown?" or "what
rank did the redirect's query give the right chunk?" question used to need a rebuild of the search index and a hand
rebuilt timeline. This does it in seconds. The first call builds the index (about 40 s) and caches it in
pilot/cache/ (gitignored); later calls load it.

Run from the `pilot` folder. FRAMES only (MuSiQue searches a small per-question pool, not the corpus).

  py tools/trace_view.py check    RUN [RUN...]                    do the saved searches replay exactly? (run this first)
  py tools/trace_view.py timeline RUN [RUN...] --task frames_0090 the whole story of one question, run by run
        --text 200        characters of each hit's text to show (0 = none)
        --targets 16916,65488   rank of these chunks for every query; says which ones were shown
        --gold-rank       best rank reached by each gold article, per query
        --redirects       only each REDIRECT, its note, the queries that followed and their ranks
        --receipts        also print the judge's quotes at each checkpoint
  py tools/trace_view.py outline  --task frames_0090              the gold articles and their chunk ids
  py tools/trace_view.py find     --task frames_0090 "Left field" look for a fact in the gold articles (--all: whole corpus)
  py tools/trace_view.py chunk    47564 [idx...]                  the full text of chunks
  py tools/trace_view.py shown    RUN [RUN...] --task X --targets 1,2    which steps of each run showed these chunks
  py tools/trace_view.py rank     --task X --query "q1" --query "q2" --targets 1,2 [--top 5]   try a query that was not run
  py tools/trace_view.py replay   RUN [RUN...] [--task X] --fact "Chase=16916" --fact "Rogers=65488"   counterfactual:
        a query that repeats an earlier one (word overlap >= 0.5) returns another page instead of the same top 5.
        --mode unseen (default: best 5 chunks not yet shown) | next (one page deeper each repeat) | one (ranks 6-10)
        Prints per fact the first step it is shown, actual vs replayed; lists every repeat, and says whether the
        controller's stall checkpoint came right after it. The worker's later choices are NOT simulated: it is an
        upper bound on retrieval, not a prediction. "stall condition held" counts over the whole run, the controller
        counts only since its last checkpoint, so it can hold when no stall fired.

Useful reading rules (learned the hard way):
  * "shown" = in the top 5 of a search. The worker sees the full text of those 5 and nothing else.
  * A rank above 5 means the chunk was findable but did not make the cut. A rank near the corpus size means the
    query shares no useful words with the chunk (BM25 has no stemming: "Japanese" does not match "Japan", "35th"
    does not match "35").
  * A fact the worker needs may sit in the chunk AFTER the one holding its label (table rows split across chunks).
  * Tables the snapshot lost show up as `Template:...` stubs. If `find` finds nothing, the fact may not exist.
"""
from __future__ import annotations

import argparse
import hashlib
import pickle
import re
import sys
import time
from pathlib import Path

PILOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PILOT))

import frames  # noqa: E402
from search import FreshSearch  # noqa: E402
from tracelog import read_trace  # noqa: E402

DEFAULT_DATA = PILOT / "data" / "frames"
INDEX_CACHE = PILOT / "cache" / "trace_view_index.pkl"
_SOURCES = ("frames.py", "search.py", "values.py", "task.py")


# ------------------------------------------------------------------ the index
def _cache_key(data: Path) -> str:
    h = hashlib.sha1()
    for name in ("articles.jsonl", "questions.jsonl", "test.tsv"):
        st = (data / name).stat()
        h.update(f"{name}:{st.st_size}:{st.st_mtime_ns}".encode())
    for name in _SOURCES:
        h.update((PILOT / name).read_bytes())
    return h.hexdigest()


def load_frames(data: Path = DEFAULT_DATA):
    """The FRAMES index (corpus + gold). Cached; rebuilt when the data or the search code changes."""
    key = _cache_key(data)
    try:
        with INDEX_CACHE.open("rb") as f:
            cached_key, fr = pickle.load(f)
        if cached_key == key:
            return fr
    except Exception:
        pass
    print("building the FRAMES index (about 40 s, once)...", file=sys.stderr)
    t = time.time()
    fr = frames.build(data)
    try:
        INDEX_CACHE.parent.mkdir(parents=True, exist_ok=True)
        with INDEX_CACHE.open("wb") as f:
            pickle.dump((key, fr), f, protocol=4)
    except Exception as e:                                   # a cache that cannot be written is not an error
        print(f"(could not cache the index: {e})", file=sys.stderr)
    print(f"built in {time.time() - t:.0f} s", file=sys.stderr)
    return fr


class World:
    """The index plus what a reader needs: gold per question, chunks per article, ranks."""

    def __init__(self, data: Path = DEFAULT_DATA):
        self.fr = load_frames(data)
        self.corpus = self.fr.corpus
        self.chunks = self.corpus.chunks
        self.task = {t.id: t for t, _ in self.fr.pairs}
        self.gold = {g.id: g for _, g in self.fr.pairs}
        self._by_doc: dict[int, list[int]] = {}
        for c in self.chunks:
            self._by_doc.setdefault(c.doc_id, []).append(c.idx)
        self._doc_title: dict[int, str] = {}
        self._rank_cache: dict[tuple[str, str], dict[int, int]] = {}

    def doc_title(self, doc: int) -> str:
        if doc not in self._doc_title:
            first = self.chunks[self._by_doc[doc][0]].title
            self._doc_title[doc] = first.split(" › ")[0]
        return self._doc_title[doc]

    def gold_docs(self, tid: str) -> tuple[int, ...]:
        return tuple(self.gold[tid].supporting_idx)

    def ranks(self, tid: str, query: str) -> dict[int, int]:
        """chunk id -> rank (1 = best) for the whole corpus, exactly as the worker's search would order it."""
        key = (tid, query)
        if key not in self._rank_cache:
            res = self.corpus.search(query, len(self.chunks), salt=tid)
            self._rank_cache[key] = {h.idx: i + 1 for i, h in enumerate(res)}
        return self._rank_cache[key]

    def top(self, tid: str, query: str, k: int = 5):
        return self.corpus.search(query, k, salt=tid)


# ------------------------------------------------------------------ reading runs
def load_run(path: str):
    events = read_trace(path)
    by_task: dict[str, list[dict]] = {}
    for e in events:
        if "task" in e:
            by_task.setdefault(e["task"], []).append(e)
    start = next((e for e in events if e["kind"] == "run_start"), {})
    arm = start.get("arm", "?")
    model = (start.get("model") or "?").split("/")[-1]
    return {"path": path, "label": f"{arm} | {model} | {Path(path).parent.name}", "arm": arm, "by_task": by_task,
            "search": start.get("search"), "top_k": start.get("top_k") or 5, "events": events}


def search_mismatch(w: "World", run: dict) -> str:
    """'' if this index is the search the run used; otherwise what differs. `+freshT` (search.FreshSearch) is
    understood; a `+hide` run (gold articles hidden) cannot be replayed here."""
    v = run["search"] or ""
    base = v.split("+")[0]
    if base != w.corpus.version:
        return f"the run used search '{v}', this index is '{w.corpus.version}': chunk text and ranks would not match"
    if "+hide" in v:
        return f"the run used '{v}' (documents hidden): ranks here include the hidden documents"
    return ""


def fresh_tau(run: dict) -> float | None:
    """The repeat threshold if the run used search.FreshSearch (version has +freshT), else None."""
    m = re.search(r"\+fresh([0-9.]+)", run["search"] or "")
    return float(m.group(1)) if m else None


def _clip(text: str, n: int) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= n else text[:n] + "..."


def _targets(arg: str | None) -> list[int]:
    return [int(x) for x in re.split(r"[,\s]+", arg.strip()) if x] if arg else []


def _fmt_ranks(ranks: dict[int, int], targets: list[int], shown: list[int], total: int) -> str:
    out = []
    for t in targets:
        r = ranks.get(t)
        out.append(f"{t}: " + (f"rank {r}/{total}" if r else "no match") + (" SHOWN" if t in shown else ""))
    return "; ".join(out)


# ------------------------------------------------------------------ commands
def cmd_check(w: World, a) -> int:
    bad_total = 0
    for path in a.runs:
        run = load_run(path)
        if msg := search_mismatch(w, run):
            print(f"WARNING {path}: {msg}")
        tau = fresh_tau(run)
        ok = bad = 0
        for tid, evs in run["by_task"].items():
            if a.task and tid not in a.task:
                continue
            fresh = FreshSearch(w.corpus.searcher(tid), tau) if tau is not None else None     # one per question, in order
            for e in evs:
                if e["kind"] != "search":
                    continue
                got = fresh.search(e["query"], run["top_k"]) if fresh else w.top(tid, e["query"], run["top_k"])
                same = [h.idx for h in got] == [h["idx"] for h in e["hits"]]
                ok, bad = ok + same, bad + (not same)
                if not same and bad <= 5:
                    print(f"  MISMATCH {tid} s{e['step']} {e['query']!r}")
        bad_total += bad
        print(f"{path}: {ok} searches replay exactly, {bad} differ")
    return 1 if bad_total else 0


def cmd_chunk(w: World, a) -> int:
    for i in a.idx:
        c = w.chunks[i]
        print(f"--- chunk {i}  doc {c.doc_id}  [{c.title}]")
        print(c.text)
    return 0


def cmd_outline(w: World, a) -> int:
    for d in w.gold_docs(a.task):
        ids = w._by_doc[d]
        print(f"== doc {d} {w.doc_title(d)}  ({len(ids)} chunks: {ids[0]}..{ids[-1]})")
        for i in ids:
            c = w.chunks[i]
            print(f"  {i}  {len(c.text.split()):>3}w  {c.title[len(w.doc_title(d)):].lstrip(' ›') or '(top)'}  | {_clip(c.text, a.width)}")
    return 0


def cmd_find(w: World, a) -> int:
    rx = re.compile(a.regex, re.I | re.S)
    docs = None if a.all else set(w.gold_docs(a.task))
    shown = 0
    for c in w.chunks:
        if docs is not None and c.doc_id not in docs:
            continue
        m = rx.search(c.text) or rx.search(c.title)
        if not m:
            continue
        i = rx.search(c.text).start() if rx.search(c.text) else 0
        print(f"--- chunk {c.idx}  doc {c.doc_id} [{c.title}]")
        print("   " + _clip(c.text[max(0, i - a.width // 3): i + a.width], a.width + 40))
        shown += 1
        if shown >= a.max:
            print(f"(stopped at {a.max} matches; use --max)")
            break
    if not shown:
        print("no match" + ("" if a.all else " in the gold articles (try --all, or the fact may not be in the corpus)"))
    return 0


def _shown_steps(run, tid: str, targets: list[int]) -> dict[int, list[int]]:
    out: dict[int, list[int]] = {t: [] for t in targets}
    for e in run["by_task"].get(tid, []):
        if e["kind"] == "search":
            for h in e["hits"]:
                if h["idx"] in out:
                    out[h["idx"]].append(e["step"])
    return out


def cmd_shown(w: World, a) -> int:
    targets = _targets(a.targets)
    for path in a.runs:
        run = load_run(path)
        steps = _shown_steps(run, a.task, targets)
        print(run["label"])
        for t in targets:
            print(f"   chunk {t} [{_clip(w.chunks[t].title, 60)}]: " + (f"shown at steps {steps[t]}" if steps[t] else "NEVER SHOWN"))
    return 0


def cmd_rank(w: World, a) -> int:
    targets = _targets(a.targets)
    for q in a.query:
        ranks = w.ranks(a.task, q)
        print(f"query {q!r}: " + _fmt_ranks(ranks, targets, [], len(ranks)))
        if a.top:
            for h in w.top(a.task, q, a.top):
                flag = "GOLD" if h.doc_id in w.gold_docs(a.task) else "    "
                print(f"     {h.idx:>6} {flag} {h.score:6.1f}  {_clip(h.title, 60)}")
    return 0


def replay_run(w: World, evs: list[dict], tid: str, thr: float, mode: str) -> list[dict]:
    """Replay one question's real queries, changing only what a REPEATED query returns. A query is a repeat when its
    word overlap (Jaccard, stopwords dropped: the controller's own measure in signals.py) with some earlier query in
    the run is at least `thr`. k = how many earlier queries it matches.
      mode "next"   ranks 5k+1..5k+5 (one more page each time it is asked again)
      mode "one"    ranks 6..10 for every repeat
      mode "unseen" the best 5 chunks not yet shown in this replayed run
    The queries stay exactly as the worker wrote them: the worker's later choices are NOT simulated."""
    from signals import query_tokens
    toks: list[frozenset] = []
    rows: list[dict] = []
    seen_cf: set[int] = set()
    seen_actual: set[int] = set()
    streak = 0
    searches = [(i, e) for i, e in enumerate(evs) if e["kind"] == "search"]
    for i, e in searches:
        t = query_tokens(e["query"])
        sims = [len(t & p) / len(t | p) if (t | p) else 0.0 for p in toks]
        k = sum(s >= thr for s in sims)
        best = max(range(len(sims)), key=sims.__getitem__) if sims else None
        actual = [h["idx"] for h in e["hits"]]
        if not k:
            cf = actual
        elif mode == "unseen":
            cf = [x for x in (h.idx for h in w.corpus.search(e["query"], 400, salt=tid)) if x not in seen_cf][:5]
        else:
            off = 5 * k if mode == "next" else 5
            cf = [h.idx for h in w.corpus.search(e["query"], off + 5, salt=tid)][off:off + 5]
        # the controller's stall condition on the ACTUAL searches, counted over the whole run (not reset at
        # checkpoints, which is what the controller does), so "condition met" can be true when no stall fired
        upr = sum(x not in seen_actual for x in actual) / max(1, len(actual))
        streak = streak + 1 if (sims and max(sims) >= 0.5 and upr <= 0.0) else 0
        ck = None                                   # the checkpoint that came right after this search, if any
        for e2 in evs[i + 1:]:
            if e2["kind"] == "search":
                break
            if e2["kind"] == "cglc_checkpoint":
                ck = e2
                break
        rows.append({"step": e["step"], "query": e["query"], "k": k, "offset": None,
                     "of_step": searches[best][1]["step"] if best is not None else None,
                     "overlap": sims[best] if best is not None else 0.0, "actual": actual, "cf": cf,
                     "cond_met": streak >= 2, "ck": ck})
        seen_cf.update(cf)
        seen_actual.update(actual)
        toks.append(t)
    return rows


def _parse_facts(specs: list[str] | None, targets: str | None) -> dict[str, set[int]]:
    facts: dict[str, set[int]] = {}
    for s in specs or []:
        name, _, ids = s.partition("=")
        facts[name.strip()] = set(_targets(ids))
    for t in _targets(targets):
        facts[f"chunk {t}"] = {t}
    return facts


def cmd_replay(w: World, a) -> int:
    """What if a repeated query returned a different page? And did the stall checkpoint notice the repeats?"""
    facts = _parse_facts(a.fact, a.targets)
    thr = 1.0 if a.exact else a.threshold
    for path in a.runs:
        run = load_run(path)
        if fresh_tau(run) is not None:
            print(f"NOTE {path}: this run already used the fresh-repeat search ({run['search']}); replaying paging on "
                  "top of it measures nothing useful. Use it on runs made before that search.")
        tasks = a.task or sorted(run["by_task"])
        print(f"===== {run['label']}   mode={a.mode} repeat if overlap>={thr}")
        tot = {"searches": 0, "repeats": 0, "stall_after": 0, "cond": 0}
        for tid in tasks:
            evs = run["by_task"].get(tid)
            if not evs:
                continue
            rows = replay_run(w, evs, tid, thr, a.mode)
            reps = [r for r in rows if r["k"]]
            has_ctl = any(e["kind"] == "cglc_checkpoint" for e in evs)
            stall_after = [r for r in reps if r["ck"] and "stall" in r["ck"]["triggers"]]
            cond = [r for r in reps if r["cond_met"]]
            tot["searches"] += len(rows); tot["repeats"] += len(reps)
            tot["stall_after"] += len(stall_after); tot["cond"] += len(cond)
            line = f"{tid}: {len(rows)} searches, {len(reps)} repeats"
            if has_ctl:
                line += f", stall checkpoint right after {len(stall_after)}, stall condition held at {len(cond)}"
            print(line)
            for g, ids in facts.items():
                first = lambda key: next((r["step"] for r in rows if ids & set(r[key])), None)
                x, y = first("actual"), first("cf")
                print(f"   fact '{g}': actual first shown at {x or 'NEVER'} -> with this paging {y or 'NEVER'}")
            if a.list or len(tasks) == 1:
                for r in reps:
                    newly = [g for g, ids in facts.items() if ids & set(r["cf"]) and not ids & set(r["actual"])]
                    ctl = ""
                    if has_ctl:
                        ck = r["ck"]
                        ctl = (" | next checkpoint: " + (f"{ck['triggers']} -> {ck['decision']}" if ck else "none before the next search")
                               + (" (STALL)" if ck and "stall" in ck["triggers"] else ""))
                    print(f"   s{r['step']} repeat x{r['k']} of s{r['of_step']} (overlap {r['overlap']:.2f}) {_clip(r['query'], 70)!r}"
                          + (f"  NEWLY SHOWS {newly}" if newly else "") + f" | stall condition held: {'yes' if r['cond_met'] else 'no'}" + ctl)
        print(f"TOTAL {tot['searches']} searches, {tot['repeats']} repeats, stall checkpoint right after {tot['stall_after']}, "
              f"stall condition held at {tot['cond']}")
    return 0


def _print_hits(w: World, tid: str, e: dict, seen: set[int], text: int) -> None:
    gold = set(w.gold_docs(tid))
    for h in e["hits"]:
        c = w.chunks[h["idx"]]
        tag = ("G" if c.doc_id in gold else " ") + ("N" if h["idx"] not in seen else " ")
        print(f"      {h['idx']:>6} {tag} {h['score']:6.1f}  {_clip(c.title, 70)}")
        if text:
            print(f"                      {_clip(c.text, text)}")
        seen.add(h["idx"])


def _ledger_line(e: dict) -> str:
    led = e.get("ledger") or {}
    return " ".join(f"{k}:{v.get('status', '?')[:4]}" + (f"={_clip(str(v.get('value')), 30)}" if v.get("value") else "")
                    for k, v in led.items())


def _print_extra_ranks(w: World, tid: str, e: dict, a, targets: list[int], gold_docs) -> None:
    ranks = w.ranks(tid, e["query"])
    shown = [h["idx"] for h in e["hits"]]
    if targets:
        print("      ranks  " + _fmt_ranks(ranks, targets, shown, len(ranks)))
    if a.gold_rank:
        parts = []
        for d in gold_docs:
            best = min(((ranks[i], i) for i in w._by_doc[d] if i in ranks), default=None)
            parts.append(f"{_clip(w.doc_title(d), 22)}: " + (f"best chunk {best[1]} rank {best[0]}" if best else "no match"))
        print("      gold   " + " | ".join(parts))


def cmd_timeline(w: World, a) -> int:
    tid = a.task
    targets = _targets(a.targets)
    g = w.gold[tid]
    gold_docs = w.gold_docs(tid)
    print(f"{tid}: {w.task[tid].question}")
    print(f"GOLD ANSWER: {g.answer}")
    print("gold articles: " + "; ".join(f"{d} {w.doc_title(d)}" for d in gold_docs))
    print("hit flags: G = chunk is in a gold article, N = first time this run saw the chunk")
    for path in a.runs:
        run = load_run(path)
        if msg := search_mismatch(w, run):
            print(f"WARNING: {msg}")
        evs = run["by_task"].get(tid)
        print(f"\n===== {run['label']}")
        if not evs:
            print("   (this run has no events for that question)")
            continue
        seen: set[int] = set()
        after = None
        for e in evs:
            k = e["kind"]
            if k == "cglc_start":
                print("   CONTRACT: " + " | ".join(f"{i['id']} {i['kind']}: {_clip(i['text'], 90)}" for i in e["contract"]["items"]))
            elif k == "cglc_contract_fallback":
                print(f"   CONTRACT FELL BACK to one item: {_clip(e.get('reason', ''), 150)}")
            elif k == "search":
                if a.redirects:
                    if after is not None:
                        print(f"   s{e['step']} after REDIRECT s{after}: {e['query']!r}")
                        _print_extra_ranks(w, tid, e, a, targets, gold_docs)
                    continue
                print(f"   s{e['step']} SEARCH {e['query']!r}" + (f"   [after REDIRECT s{after}]" if after is not None else ""))
                _print_hits(w, tid, e, seen, a.text)
                _print_extra_ranks(w, tid, e, a, targets, gold_docs)
            elif k == "cglc_checkpoint":
                after = e["step"] if e["decision"] == "REDIRECT" else None
                if a.redirects and e["decision"] != "REDIRECT":
                    continue
                gate = (e.get("gate") or {}).get("reasons") or ""
                print(f"   s{e['step']} CHECKPOINT {e['triggers']} -> {e['decision']} {e['reasons']}"
                      + (f" draft={e['draft']!r}" if e.get("draft") else "") + (f" gate={gate}" if gate else ""))
                print(f"      ledger {_ledger_line(e)}")
                if a.receipts:
                    for r in e.get("receipts") or []:
                        print(f"      receipt {r['item']} chunk {r['paragraph']} {r['relation']}: {_clip(r['quote'], 160)}")
            elif a.redirects:
                if k == "note" and after is not None and e.get("step") == after:
                    print(f"   s{e['step']} REDIRECT NOTE: {_clip(e['text'], 400)}")
            elif k == "note":
                print(f"   s{e.get('step')} NOTE: {_clip(e['text'], 500)}")
            elif k == "answer_rejected":
                print(f"   s{e.get('step')} REFUSED {e.get('answer')!r}: {_clip(e.get('feedback', ''), 300)}")
            elif k == "submit":
                print(f"   s{e.get('step')} SUBMIT {e.get('answer')!r}")
            elif k == "invalid_turn":
                print(f"   s{e.get('step')} PLAIN-TEXT TURN (no tool call): {_clip(e.get('text', ''), 120)!r}")
            elif k == "tool_error":
                print(f"   s{e.get('step')} TOOL ERROR: {e.get('reason')}")
            elif k == "run_end":
                print(f"   END {e.get('outcome')} answer={e.get('answer')!r} steps={e.get('steps')} searches={e.get('searches')}")
        if targets:
            steps = _shown_steps(run, tid, targets)
            print("   SUMMARY  " + "; ".join(f"{t} " + (f"shown at {steps[t]}" if steps[t] else "NEVER SHOWN") for t in targets))
    return 0


# ------------------------------------------------------------------ entry
def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--data", default=str(DEFAULT_DATA), help="the FRAMES folder (default pilot/data/frames)")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("check", help="replay every saved search and compare with the trace")
    s.add_argument("runs", nargs="+")
    s.add_argument("--task", action="append", help="only this question (repeatable)")

    s = sub.add_parser("timeline", help="the whole story of one question")
    s.add_argument("runs", nargs="+")
    s.add_argument("--task", required=True)
    s.add_argument("--text", type=int, default=0, help="characters of each hit's text (default 0)")
    s.add_argument("--targets", help="chunk ids to rank for every query, e.g. 16916,65488")
    s.add_argument("--gold-rank", action="store_true")
    s.add_argument("--redirects", action="store_true", help="only REDIRECTs and the queries that followed")
    s.add_argument("--receipts", action="store_true")

    s = sub.add_parser("outline", help="the gold articles and their chunks")
    s.add_argument("--task", required=True)
    s.add_argument("--width", type=int, default=90)

    s = sub.add_parser("find", help="regex search in the gold articles' chunks")
    s.add_argument("regex")
    s.add_argument("--task", help="needed unless --all")
    s.add_argument("--all", action="store_true", help="search the whole corpus")
    s.add_argument("--width", type=int, default=300)
    s.add_argument("--max", type=int, default=15)

    s = sub.add_parser("chunk", help="full text of chunks")
    s.add_argument("idx", nargs="+", type=int)

    s = sub.add_parser("shown", help="which steps of each run showed these chunks")
    s.add_argument("runs", nargs="+")
    s.add_argument("--task", required=True)
    s.add_argument("--targets", required=True)

    s = sub.add_parser("replay", help="what if a repeated query returned the next page? did a stall checkpoint fire?")
    s.add_argument("runs", nargs="+")
    s.add_argument("--task", action="append", help="a question id (repeatable); default every question in the run")
    s.add_argument("--mode", choices=["next", "one", "unseen"], default="unseen",
                   help="next: one more page per repeat; one: ranks 6-10 only; unseen: best 5 not yet shown (default)")
    s.add_argument("--threshold", type=float, default=0.5, help="overlap that makes a repeat (default 0.5, as signals.py)")
    s.add_argument("--exact", action="store_true", help="only identical word sets count as repeats")
    s.add_argument("--fact", action="append", help="NAME=id,id : a needed fact; shown if any of its chunks is shown (repeatable)")
    s.add_argument("--targets", help="chunk ids, each its own fact")
    s.add_argument("--list", action="store_true", help="list every repeat (default when one question is chosen)")

    s = sub.add_parser("rank", help="rank chunks for a query that may not have been run")
    s.add_argument("--task", required=True, help="the question id (it sets the tie-break salt, as in a real run)")
    s.add_argument("--query", action="append", required=True)
    s.add_argument("--targets", default="")
    s.add_argument("--top", type=int, default=0, help="also list the top N chunks")

    a = p.parse_args(argv)
    if a.cmd == "find" and not (a.all or a.task):
        p.error("find needs --task (gold articles) or --all")
    w = World(Path(a.data))
    task = getattr(a, "task", None)
    if isinstance(task, str) and task not in w.gold:
        p.error(f"unknown question id {task!r} (ids look like frames_0090)")
    return {"check": cmd_check, "timeline": cmd_timeline, "outline": cmd_outline, "find": cmd_find,
            "chunk": cmd_chunk, "shown": cmd_shown, "rank": cmd_rank, "replay": cmd_replay}[a.cmd](w, a)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
