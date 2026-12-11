"""Run the baseline worker over many questions using several NVIDIA API keys at once.

Why it is built this way:

* One WORK QUEUE per model, shared by all keys of that model. Each key's threads take the
  next question when they are free, so a slow or throttled key simply takes fewer questions
  instead of holding the whole run back. (A fixed split decided in advance would wait for the
  slowest key.) All questions of a model land in ONE trace file, which is what 04_analyze.py
  expects: one trace = one model = the whole sample.
* A question runs entirely on one thread and one key. The worker's model calls inside a
  question stay strictly sequential: each reply depends on the previous tool result, so
  parallelising inside a question would change the experiment. Only DIFFERENT questions
  overlap.
* Questions are queued interleaved by hop count (2,3,4,2,3,4,...), not in file order. The
  sample file lists all 2-hop first; in file order an interrupted run would leave only 2-hop
  done, and 4-hop questions (the slow ones) would all bunch at the end.
* A failed question is re-queued once, so another key can take it. If a key is rejected
  (401/403) or fails three questions in a row, THAT key is retired and the others carry on.
  If every key of a model is retired, the rest of that model's questions are marked skipped
  instead of hanging.
* Whether your keys share one quota is unknown. Each key gets its own rpm cap; an optional
  shared cap covers the case where they do. Counting 429 responses per key lets the run
  report which situation it was in.
"""
from __future__ import annotations

import itertools
import os
import queue
import re
import threading
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from llm import DEFAULT_BASE_URL, ChatClient, LLMError, MultiLimiter, RateLimiter
from musique import Gold, Task
from tracelog import Trace
from worker import MAX_STEPS, TOOLS, RunResult, run_worker

MAX_ATTEMPTS = 2        # a question gets one retry, possibly on another key
KEY_BREAKER = 3         # consecutive failed questions after which a key is retired


# ------------------------------------------------------------------ configuration
@dataclass(frozen=True)
class Profile:
    name: str                              # "p1", "p2", ...; the only label ever printed
    model: str
    rpm: int
    concurrency: int
    base_url: str = DEFAULT_BASE_URL
    api_key: str = field(default="", repr=False)   # repr=False: never shows up in a print or traceback


def load_env_file(path: str | Path) -> int:
    """Read KEY=VALUE lines into os.environ. Variables already set win. Returns how many were
    loaded; never prints values."""
    n = 0
    for raw in Path(path).read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):]
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip().strip('"').strip("'")
        if k and v and k not in os.environ:
            os.environ[k] = v
            n += 1
    return n


_KEY_VAR = re.compile(r"^NVIDIA_API_KEY(?:_(\d+))?$")


def load_profiles(env, *, default_rpm: int, default_concurrency: int) -> list[Profile]:
    """Profiles come from numbered variables: NVIDIA_API_KEY_1, NVIDIA_API_KEY_2, ...
    Per profile n, optional: NVIDIA_MODEL_n, NVIDIA_RPM_n, NVIDIA_CONCURRENCY_n, NVIDIA_BASE_URL_n.
    Each falls back to the un-numbered variable (NVIDIA_MODEL, ...), then to the defaults.
    An un-numbered NVIDIA_API_KEY alone also works (one profile)."""
    numbered = {}

    for k, v in env.items():
        m = _KEY_VAR.match(k)

        if m and m.group(1) is not None and str(v).strip():
            numbered[m.group(1)] = str(v).strip()

    if numbered:
        suffixes = numbered
    elif env.get("NVIDIA_API_KEY"):
        suffixes = {"": str(env["NVIDIA_API_KEY"]).strip()}
    else:
        raise ValueError(
        "No API keys found. Set NVIDIA_API_KEY_1, "
        "NVIDIA_API_KEY_2, etc., or NVIDIA_API_KEY."
    )

    def get(base: str, suffix: str):
        return (env.get(f"{base}_{suffix}") if suffix else None) or env.get(base) or None

    profiles, seen_keys = [], {}
    for suffix in sorted(suffixes, key=lambda s: int(s or 0)):
        name = f"p{suffix or 0}"
        key = suffixes[suffix]
        if key in seen_keys:  # the same key twice would just double the load on one quota
            raise ValueError(f"{name} and {seen_keys[key]} use the same API key")
        seen_keys[key] = name
        model = get("NVIDIA_MODEL", suffix)
        if not model:
            raise ValueError(f"{name} has no model: set NVIDIA_MODEL_{suffix or '1'} or NVIDIA_MODEL")
        rpm = int(get("NVIDIA_RPM", suffix) or default_rpm)
        conc = int(get("NVIDIA_CONCURRENCY", suffix) or default_concurrency)
        if rpm < 1 or conc < 1:
            raise ValueError(f"{name}: rpm and concurrency must be >= 1")
        profiles.append(Profile(name, model, rpm, conc,
                                get("NVIDIA_BASE_URL", suffix) or DEFAULT_BASE_URL, key))
    return profiles


def group_by_model(profiles: list[Profile]) -> dict[str, list[Profile]]:
    groups: dict[str, list[Profile]] = defaultdict(list)
    for p in profiles:
        groups[p.model].append(p)
    return dict(groups)


def make_client(p: Profile, cache_dir: str | Path, shared_limiter: RateLimiter | None = None) -> ChatClient:
    own = RateLimiter(p.rpm)
    return ChatClient(p.model, p.api_key, base_url=p.base_url, cache_dir=cache_dir, name=p.name,
                      limiter=MultiLimiter(own, shared_limiter) if shared_limiter else own)


def preflight(client: ChatClient) -> str | None:
    """One real request per key, with the real tool definitions, before any work is queued.
    Catches a bad key, a wrong model id, or a model that rejects `tools` in seconds. It
    bypasses the cache on purpose: otherwise key 2 would be 'validated' by key 1's cached reply."""
    try:
        client.chat([{"role": "user", "content": "Call the submit_answer tool with the answer 'ok'."}],
                    TOOLS, use_cache=False)
    except LLMError as e:
        return str(e)[:300]
    except Exception as e:  # e.g. a 200 reply that is not JSON; still means "this key/model is not usable"
        return f"{type(e).__name__}: {e}"[:300]
    return None


# ------------------------------------------------------------------------ queueing
@dataclass
class Job:
    task: Task
    gold: Gold                  # kept for the caller's scoring; never passed to the worker
    index: int                  # position in the interleaved order, for stable reporting
    attempts: int = 0


@dataclass
class Outcome:
    job: Job
    run: RunResult | None       # None if the question errored or was skipped
    error: str | None
    profile: str                # "-" for skipped questions


def interleave_by_hops(pairs: list[tuple[Task, Gold]]) -> list[tuple[Task, Gold]]:
    by_hops: dict[int, list] = defaultdict(list)
    for p in pairs:
        by_hops[p[1].hops].append(p)
    lanes = [by_hops[h] for h in sorted(by_hops)]
    return [p for row in itertools.zip_longest(*lanes) for p in row if p is not None]


class _KeyState:
    def __init__(self):
        self.lock = threading.Lock()
        self.streak = 0
        self.done = 0
        self.errors = 0
        self.retired: str | None = None


class Pool:
    """All keys of ONE model working through one shared queue of questions."""

    def __init__(self, model: str, clients: dict[str, ChatClient], concurrency: dict[str, int],
                 pairs: list[tuple[Task, Gold]], trace: Trace, *, salt: str = "0",
                 max_steps: int = MAX_STEPS,
                 on_outcome: Callable[[Outcome], None] | None = None,
                 log: Callable[[str], None] = print):
        self.model, self.clients, self.concurrency, self.trace = model, clients, concurrency, trace
        self._salt, self._max_steps, self._on_outcome, self._log = salt, max_steps, on_outcome, log
        self._q: queue.Queue[Job] = queue.Queue()
        for i, (task, gold) in enumerate(pairs):
            self._q.put(Job(task, gold, i))
        self.total = len(pairs)
        self.outcomes: list[Outcome] = []
        self.state = {name: _KeyState() for name in clients}
        self._outstanding = self.total
        self._lock = threading.RLock()
        self._done, self._stop = threading.Event(), threading.Event()
        self._threads: list[threading.Thread] = []
        self._live = 0
        self.t0 = self.t1 = 0.0

    # ------------------------------------------------------------ lifecycle
    def start(self) -> None:
        self.t0 = time.monotonic()
        for name, client in self.clients.items():
            for k in range(self.concurrency[name]):
                self._threads.append(threading.Thread(target=self._loop, args=(name, client),
                                                      name=f"{name}-{k}", daemon=True))
        self._live = len(self._threads)
        if not self._live or not self.total:
            self._done.set()
            self.t1 = time.monotonic()
        for t in self._threads:
            t.start()

    def finished(self) -> bool:
        return self._done.is_set()

    def stop(self) -> None:
        """Let running questions finish, take no new ones; whatever is still queued is skipped."""
        self._stop.set()

    def join(self, timeout: float = 10.0) -> None:
        for t in self._threads:
            t.join(timeout)

    @property
    def elapsed(self) -> float:
        return (self.t1 or time.monotonic()) - self.t0

    # ------------------------------------------------------------ worker threads
    def _loop(self, name: str, client: ChatClient) -> None:
        st = self.state[name]
        try:
            while not self._done.is_set() and not self._stop.is_set() and st.retired is None:
                try:
                    job = self._q.get(timeout=0.2)
                except queue.Empty:
                    continue
                self._process(job, name, client, st)
        finally:
            self._thread_exit()

    def _process(self, job: Job, name: str, client: ChatClient, st: _KeyState) -> None:
        try:
            run = run_worker(job.task, client, self.trace, max_steps=self._max_steps, salt=self._salt)
        except LLMError as e:
            self._failed(job, name, st, str(e), getattr(e, "status", None))
        except Exception as e:  # a bug must not leave a question unaccounted for and hang the run
            self._failed(job, name, st, f"unexpected {type(e).__name__}: {e}", None)
        else:
            with st.lock:
                st.streak, st.done = 0, st.done + 1
            self._finish(Outcome(job, run, None, name))

    def _failed(self, job: Job, name: str, st: _KeyState, message: str, status: int | None) -> None:
        reason = None
        with st.lock:
            st.errors += 1
            st.streak += 1
            if st.retired is None:
                if status in (401, 403):
                    reason = f"HTTP {status}: this API key was rejected"
                elif st.streak >= KEY_BREAKER:
                    reason = f"{st.streak} questions failed in a row; last error: {message[:150]}"
                st.retired = reason
        if reason:
            self._safe(self._log, f"[{self.model}] {name} retired: {reason}")
        job.attempts += 1
        if job.attempts < MAX_ATTEMPTS:
            self._q.put(job)  # another key (or this one, if it survives) takes it
        else:
            self._finish(Outcome(job, None, message[:300], name))

    def _finish(self, outcome: Outcome) -> None:
        with self._lock:
            self.outcomes.append(outcome)
            self._outstanding -= 1
            if self._on_outcome:
                self._safe(self._on_outcome, outcome)
            if self._outstanding <= 0:
                self.t1 = time.monotonic()
                self._done.set()

    def _thread_exit(self) -> None:
        with self._lock:
            self._live -= 1
            if self._live == 0 and not self._done.is_set():
                # nobody is left to run what is still queued (all keys retired, or interrupted)
                while True:
                    try:
                        job = self._q.get_nowait()
                    except queue.Empty:
                        break
                    self._finish(Outcome(job, None, "skipped: no API key left to run it "
                                         "(all retired, or the run was interrupted)", "-"))
                self.t1 = self.t1 or time.monotonic()
                self._done.set()

    @staticmethod
    def _safe(fn, *args) -> None:
        # Display code must never decide whether a run terminates.
        try:
            fn(*args)
        except Exception:
            pass
