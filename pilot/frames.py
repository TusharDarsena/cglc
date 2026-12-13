"""FRAMES (Krishna et al. 2024) as a CGLC test bed: 824 human-written questions over Wikipedia, each needing
2 to 23 whole articles, with free-form answers and no sub-questions.

  py frames.py prepare            fetch + verify the pinned data, audit it, write the dev set (data/frames/)
  py frames.py prepare --final    also write the test set (only for the final run: it is frozen)

Choices, and why:

* The corpus is the frozen Wikipedia snapshot `khoaguin/frames-wikipedia-2024-09-19` (2,521 gold articles,
  tables kept as `| a | b |` rows). A live page changes every week; a paired comparison needs a fixed one. It is
  the union of every question's gold articles, so the distractors for one question are the other questions'
  articles. That is far smaller than the Wikipedia the paper searched, so recall numbers are not comparable
  with the paper's; it is still big enough that finding the right article takes real searching.
* The worker searches CHUNKS (about 200 words). Every chunk starts with its article title and section, and a
  table that is cut across chunks repeats its header row, because a row without its header means nothing.
* Gold is the list of gold articles and the answer. It is used for scoring and diagnosis only; the worker and the
  controller receive a Task (the question) and a search over the corpus, never the gold list.
* Defective questions (a gold article deleted since, an empty page, a deleted-template stub) are FLAGGED in
  audit.json, never dropped, so no result silently covers a different set of questions than another.
* Dev and test are stratified by number of articles and by whether the question needs calculation, picked with a
  seeded hash, and written to files. Settings (cap, k, chunk size, prompts) are chosen on dev only.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

import values
from search import Corpus, FreshSearch
from task import Gold, Hit, Task, save_jsonl

# ---------------------------------------------------------------- pinned sources
SNAPSHOT_URL = "https://huggingface.co/datasets/khoaguin/frames-wikipedia-2024-09-19/resolve/main/"
FRAMES_COMMIT = "58d9fb6330f3ab1316d1eca12e5e8ef23dcc22ef"
FILES = {   # name -> (url, sha256)
    "articles.jsonl": (SNAPSHOT_URL + "articles.jsonl",
                       "c93063fcdc98c5acc755131df9a86ff8bb236982bd7812699a55100bdd89f1db"),
    "questions.jsonl": (SNAPSHOT_URL + "questions.jsonl",
                        "1a1a6f1d831039ed993fc2f787f671b3e06fa6a20ee200f307a48221d0e10541"),
    "test.tsv": (f"https://huggingface.co/datasets/google/frames-benchmark/resolve/{FRAMES_COMMIT}/test.tsv",
                 "4255093c93b595b5b04c7c8dde290b48ec87d72ca0fb0b760d9dd02740d669ff"),
}
DEFAULT_DIR = Path(__file__).resolve().parent / "data" / "frames"

# The worker's instructions for this corpus. Same wording as MuSiQue's apart from what the collection is.
# It is a setting to choose on dev and then freeze (the trace records its hash as prompt_id).
SYSTEM = (
    "You answer factual questions using a search tool over a collection of Wikipedia articles. Call "
    "search(query) to find passages; each result shows a passage id, the article title and section, and the "
    "text. When you are confident of the answer, call submit_answer. Submit only the answer itself: the "
    "shortest phrase that answers the question (a name, place, date or number), with no extra qualifiers "
    "or explanation."
)

CALC_TAGS = frozenset({"Numerical reasoning", "Tabular reasoning", "Temporal reasoning", "Post processing"})
CHUNK_TARGET, CHUNK_MAX, CHUNK_MIN = 200, 320, 40      # words


# ---------------------------------------------------------------- fetching
def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def fetch(dest: Path, source_dir: Path | None = None, log=print) -> None:
    """Put the three pinned files in `dest`, each checked against its sha256. A file already there and correct
    is kept; `source_dir` is a folder that already holds copies (they are checked too, then copied)."""
    import requests  # only needed here
    dest.mkdir(parents=True, exist_ok=True)
    for name, (url, want) in FILES.items():
        path = dest / name
        if path.exists() and _sha256(path) == want:
            continue
        src = (source_dir / name) if source_dir and (source_dir / name).exists() else None
        if src is not None:
            data = src.read_bytes()
        else:
            log(f"downloading {name} ...")
            r = requests.get(url, timeout=300)
            r.raise_for_status()
            data = r.content
        if hashlib.sha256(data).hexdigest() != want:
            raise SystemExit(f"{name}: sha256 does not match the pinned value; refusing to use it")
        path.write_bytes(data)


def read_sources(dest: Path) -> tuple[list[dict], list[dict], list[dict]]:
    """(articles, snapshot question rows, FRAMES rows), checked to line up row for row."""
    articles = [json.loads(line) for line in (dest / "articles.jsonl").read_text(encoding="utf-8").splitlines() if line]
    qrows = [json.loads(line) for line in (dest / "questions.jsonl").read_text(encoding="utf-8").splitlines() if line]
    with (dest / "test.tsv").open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    if len(qrows) != len(rows):
        raise SystemExit(f"snapshot has {len(qrows)} questions but the FRAMES file has {len(rows)}")
    for q, r in zip(qrows, rows):
        if hashlib.sha256(r["Prompt"].encode("utf-8")).hexdigest() != q["prompt_sha256"]:
            raise SystemExit(f"row {q['index']}: the snapshot's question file does not match the FRAMES file")
    return articles, qrows, rows


# ---------------------------------------------------------------- chunking
def _sentences(paragraph: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(\[])", paragraph) if s]


def _pack(pieces: list[str]) -> list[str]:
    """Greedily join pieces into groups of about CHUNK_TARGET words; a piece over CHUNK_MAX is cut by words."""
    out, cur, n = [], [], 0
    for piece in pieces:
        words = piece.split()
        if len(words) > CHUNK_MAX:
            if cur:
                out.append(" ".join(cur)); cur, n = [], 0
            out += [" ".join(words[i:i + CHUNK_MAX]) for i in range(0, len(words), CHUNK_MAX)]
            continue
        if cur and n + len(words) > CHUNK_TARGET:
            out.append(" ".join(cur)); cur, n = [], 0
        cur.append(piece); n += len(words)
    if cur:
        out.append(" ".join(cur))
    return out


def chunk_article(title: str, text: str) -> list[tuple[str, str]]:
    """[(section label, chunk text)] for one article. Chunks never cross a heading. A table cut across chunks
    repeats its first row at the top of every continuation."""
    out: list[tuple[str, str]] = []
    stack: list[str] = []
    section = ""
    cur: list[str] = []
    n = 0

    def flush():
        nonlocal cur, n
        if cur:
            out.append((section, "\n".join(cur)))
        cur, n = [], 0

    def add(piece: str):
        nonlocal n
        words = piece.split()
        if len(words) > CHUNK_MAX:      # e.g. a whole table the snapshot wrote on one line: cut it by words
            flush()
            for k in range(0, len(words), CHUNK_MAX):
                out.append((section, " ".join(words[k:k + CHUNK_MAX])))
            return
        if cur and (n + len(words) > CHUNK_MAX or (n + len(words) > CHUNK_TARGET and n >= CHUNK_MIN)):
            flush()
        cur.append(piece); n += len(words)

    lines, i = text.split("\n"), 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("#"):
            flush()
            level = len(line) - len(line.lstrip("#"))
            stack = stack[:max(0, level - 2)] + [line.lstrip("#").strip()]
            section = " › ".join(x for x in stack if x)
            i += 1
        elif line.startswith("|"):
            block = []
            while i < len(lines) and lines[i].startswith("|"):
                block.append(lines[i]); i += 1
            header, rows = block[0], block[1:] or []
            if not rows:
                add(header)
                continue
            groups, group, words = [], [], 0
            for row in rows:
                w = len(row.split())
                if group and words + w > CHUNK_TARGET:
                    groups.append(group); group, words = [], 0
                group.append(row); words += w
            groups.append(group)
            for g in groups:                       # every piece starts with the table's first row
                add("\n".join([header, *g]))
        elif line.strip():
            para = []
            while i < len(lines) and lines[i].strip() and not lines[i].startswith(("#", "|")):
                para.append(lines[i].strip()); i += 1
            text_para = " ".join(para)
            if len(text_para.split()) > CHUNK_TARGET:
                for piece in _pack(_sentences(text_para)):
                    add(piece)
            else:
                add(text_para)
        else:
            i += 1
    flush()
    return out


# ---------------------------------------------------------------- the data set
@dataclass
class Frames:
    corpus: Corpus
    pairs: list[tuple[Task, Gold]]          # all 824, in FRAMES order
    audit: dict[str, dict]                  # task id -> flags

    def searcher(self, task_id: str, hide: frozenset = frozenset()):
        """The search tool for one run. `hide` is a set of document ids to leave out (the missing-evidence test).
        A repeated query returns new chunks, not the same top k (see search.FreshSearch); every arm gets this."""
        return FreshSearch(self.corpus.searcher(salt=task_id, exclude=hide))


def _has(needle: list[str], hay: list[str]) -> bool:
    n = len(needle)
    return n > 0 and any(hay[i:i + n] == needle for i, t in enumerate(hay) if t == needle[0])


def answer_status(answer: str, texts: list[str]) -> str:
    """Is the answer written in the gold articles? 'literal' (as words), 'number' (that number, in any
    form), or 'computed-or-free' (a calculation, a sentence, a reformatting)."""
    joined = "\n".join(texts)
    if _has(values.tokens(answer), values.tokens(joined)):
        return "literal"
    if values.in_text(answer, joined):
        return "number"
    return "computed-or-free"


def build(dest: Path = DEFAULT_DIR) -> Frames:
    articles, qrows, rows = read_sources(dest)
    chunks, empty = [], set()
    for doc, a in enumerate(articles):
        parts = chunk_article(a["title"], a["text"])
        if not parts:
            empty.add(a["key"])
        for section, body in parts:
            title = f"{a['title']} › {section}" if section else a["title"]
            chunks.append(Hit(len(chunks), title, body, 0.0, doc))
    corpus = Corpus(chunks, tokenizer="v2", name="frames")

    doc_of = {a["key"]: d for d, a in enumerate(articles)}
    by_key = {a["key"]: a for a in articles}
    pairs, audit = [], {}
    for q, r in zip(qrows, rows):
        tid = f"frames_{q['index']:04d}"
        keys = [k for k in q["articles"] if k in doc_of]
        gold_arts = [by_key[k] for k in keys]
        tags = tuple(t.strip() for t in (r["reasoning_types"] or "").split("|") if t.strip())
        pairs.append((Task(tid, r["Prompt"].strip()),
                      Gold(tid, len(keys), r["Answer"].strip(), (), tuple(doc_of[k] for k in keys), (), tags)))
        audit[tid] = {
            "missing_article": bool(q["missing_articles"]),
            "empty_article": any(k in empty for k in keys),
            "template_stub": any(a["missing_templates"] for a in gold_arts),
            "years_from_templates": any(a["years_from_templates"] for a in gold_arts),
            "answer_in_articles": answer_status(r["Answer"].strip(), [a["text"] for a in gold_arts]),
        }
    return Frames(corpus, pairs, audit)


# ---------------------------------------------------------------- dev / test
def stratum(task: Task, gold: Gold) -> tuple[str, bool]:
    return ("2" if gold.hops == 2 else "3" if gold.hops == 3 else "4+", bool(CALC_TAGS & set(gold.tags)))


def pick_dev(pairs: list[tuple[Task, Gold]], n: int, seed: str) -> list[str]:
    """n question ids, spread over the strata in proportion to their size (largest remainder), chosen inside
    each stratum by a seeded hash. Deterministic, and a bigger n contains a smaller one."""
    groups: dict[tuple, list[str]] = defaultdict(list)
    for t, g in pairs:
        groups[stratum(t, g)].append(t.id)
    total = sum(len(v) for v in groups.values())
    share = {k: n * len(v) / total for k, v in groups.items()}
    take = {k: int(x) for k, x in share.items()}
    for k in sorted(share, key=lambda k: (take[k] - share[k], k))[:n - sum(take.values())]:
        take[k] += 1
    order = lambda i: hashlib.md5(f"{seed}:{i}".encode()).hexdigest()  # noqa: E731
    return [i for k in sorted(groups) for i in sorted(groups[k], key=order)[:take[k]]]


def prepare(dest: Path, source_dir: Path | None, final: bool, dev_n: int, seed: str) -> None:
    fetch(dest, source_dir)
    fr = build(dest)
    dev_ids = set(pick_dev(fr.pairs, dev_n, seed))
    dev = [p for p in fr.pairs if p[0].id in dev_ids]
    save_jsonl(dest / f"frames_dev_{dev_n}.jsonl", dev)
    if final:
        save_jsonl(dest / "frames_test.jsonl", [p for p in fr.pairs if p[0].id not in dev_ids])
    (dest / "audit.json").write_text(json.dumps(fr.audit, indent=1), encoding="utf-8")
    meta = {"seed": seed, "dev_n": dev_n, "corpus": fr.corpus.version, "chunks": len(fr.corpus.chunks),
            "sources": {k: v[1] for k, v in FILES.items()}, "test_written": final,
            "dev_strata": {f"{k[0]}{'+calc' if k[1] else ''}": c for k, c in
                           sorted(Counter(stratum(*p) for p in dev).items())}}
    (dest / "meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")

    n = len(fr.audit)
    print(f"{n} questions, {len(fr.corpus.chunks)} chunks, corpus {fr.corpus.version}")
    for flag in ("missing_article", "empty_article", "template_stub", "years_from_templates"):
        print(f"  flagged {flag:<22}{sum(a[flag] for a in fr.audit.values()):>4}")
    status = Counter(a["answer_in_articles"] for a in fr.audit.values())
    print("  answer found in the gold articles: " + ", ".join(f"{k} {v}" for k, v in sorted(status.items())))
    print(f"  dev set: {len(dev)} questions {meta['dev_strata']}")
    print(f"  wrote {dest}/frames_dev_{dev_n}.jsonl, audit.json, meta.json" + (", frames_test.jsonl" if final else
          "  (test set not written: pass --final for the final run)"))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["prepare"])
    ap.add_argument("--dest", default=str(DEFAULT_DIR))
    ap.add_argument("--source-dir", default=None, help="a folder that already holds the three files (they are hash-checked)")
    ap.add_argument("--dev-n", type=int, default=100)
    ap.add_argument("--seed", default="cglc-frames-v1")
    ap.add_argument("--final", action="store_true", help="also write the frozen test set")
    a = ap.parse_args()
    sys.stdout.reconfigure(errors="replace")
    prepare(Path(a.dest), Path(a.source_dir) if a.source_dir else None, a.final, a.dev_n, a.seed)


if __name__ == "__main__":
    main()
