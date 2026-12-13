"""Append-only event log. One JSON object per line, flushed on every write.


"""
from __future__ import annotations

import functools
import hashlib
import json
import threading
import time
from pathlib import Path


# Files that only read traces or print reports: editing them cannot change a run, so they are left out of the hash.
ANALYSIS_ONLY = frozenset({"metrics.py", "scorecard.py", "diagnose.py"})


@functools.lru_cache(maxsize=1)
def code_version() -> str:
    """A short hash of the code that can change a run: every top-level .py file in this folder except the numbered
    scripts (03_smoke_test.py, which builds the arms and the search, is the one numbered script that counts) and the
    files that only analyse traces. Written to each run's start line so two traces can be told apart by the code that
    made them (doc 14.7: the run record must let a run be reproduced)."""
    h = hashlib.sha1()
    for p in sorted(Path(__file__).resolve().parent.glob("*.py")):
        if p.name in ANALYSIS_ONLY or (p.name[:1].isdigit() and p.name != "03_smoke_test.py"):
            continue
        h.update(p.name.encode())
        h.update(p.read_bytes())
    return h.hexdigest()[:10]


class Trace:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._f = self.path.open("a", encoding="utf-8")
        self._lock = threading.Lock()

    def event(self, kind: str, **fields) -> None:
        rec = {"t": round(time.time(), 3), "kind": kind, **fields}
        line = json.dumps(rec, ensure_ascii=False) + "\n"
        with self._lock:
            if self._f.closed:
                return
            self._f.write(line)
            self._f.flush()

    def close(self) -> None:
        with self._lock:
            self._f.close()

    def __enter__(self) -> "Trace":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def read_trace(path: str | Path) -> list[dict]:
    """Every event in a trace. A last line cut short by a crash mid-write is skipped; a bad line anywhere else is an error."""
    with Path(path).open(encoding="utf-8") as f:
        lines = [line for line in f if line.strip()]
    out = []
    for i, line in enumerate(lines):
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            if i != len(lines) - 1:
                raise
    return out