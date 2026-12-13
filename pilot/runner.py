"""Run one function over many questions using several NVIDIA API keys at once.

Shared by every script that calls the model: key setup, preflight, retries, Ctrl-C.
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

from llm import DEFAULT_BASE_URL, DEFAULT_MAX_TOKENS, ChatClient, LLMError, MultiLimiter, RateLimiter
from task import Gold, Task
from worker import TOOLS

MAX_ATTEMPTS = 2        # a question gets one retry, possibly on another key
KEY_BREAKER = 3         # consecutive failed questions after which a key is retired
DEFAULT_ENV_FILE = Path(__file__).resolve().parent.parent / "inspect dataset" / "env.env"


# ------------------------------------------------------------------ configuration
@dataclass(frozen=True)
class Profile:
    name: str                              # "p1", "p2", ...; the only label ever printed
    model: str
    rpm: int
    concurrency: int
    base_url: str = DEFAULT_BASE_URL
    api_key: str = field(default="", repr=False)   # repr=False: never shows up in a print or traceback
    judge_model: str | None = None         # the controller's own calls (contract, checks); None = same as `model`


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
        # order: NVIDIA_MODEL_<n>, then NVIDIA_MODEL_worker, then the old NVIDIA_MODEL
        model = (env.get(f"NVIDIA_MODEL_{suffix}") if suffix else None) or env.get("NVIDIA_MODEL_worker") \
            or env.get("NVIDIA_MODEL") or None
        if not model:
            raise ValueError(f"{name} has no model: set NVIDIA_MODEL_worker (or NVIDIA_MODEL)")
        judge_model = get("NVIDIA_MODEL_judge", suffix)
        rpm = int(get("NVIDIA_RPM", suffix) or default_rpm)
        conc = int(get("NVIDIA_CONCURRENCY", suffix) or default_concurrency)
        if rpm < 1 or conc < 1:
            raise ValueError(f"{name}: rpm and concurrency must be >= 1")
        profiles.append(Profile(name, model, rpm, conc,
                                get("NVIDIA_BASE_URL", suffix) or DEFAULT_BASE_URL, key, judge_model))
    return profiles


def group_by_model(profiles: list[Profile]) -> dict[str, list[Profile]]:
    groups: dict[str, list[Profile]] = defaultdict(list)
    for p in profiles:
        groups[p.model].append(p)
    return dict(groups)


def make_client(p: Profile, cache_dir: str | Path, shared_limiter: RateLimiter | None = None,
                max_tokens: int = DEFAULT_MAX_TOKENS) -> ChatClient:
    own = RateLimiter(p.rpm)
    limiter = MultiLimiter(own, shared_limiter) if shared_limiter else own
    client = ChatClient(p.model, p.api_key, base_url=p.base_url, cache_dir=cache_dir, name=p.name,
                        max_tokens=max_tokens, limiter=limiter, rpm=p.rpm, max_inflight=p.concurrency)
    if p.judge_model and p.judge_model != p.model:
        # The same key object (lane): worker and judge calls share the key's rpm and its count of requests in
        # flight, so the key is never split into a worker part and a judge part that could sit idle.
        client.judge = client.with_lanes(client.lanes, p.name, model=p.judge_model)
    return client


def join_keys(clients: list[ChatClient]) -> ChatClient:
    """One client over all these keys. Every request goes out on whichever key has room, so no key sits idle while
    another key's questions are waiting (a question is not tied to the key it started on). The keys, their rate
    limits and their counters are the ones the single-key clients already had."""
    if len(clients) == 1:
        return clients[0]
    lanes = [lane for c in clients for lane in c.lanes]
    ring = clients[0].with_lanes(lanes, "all")
    if clients[0].judge:
        ring.judge = clients[0].judge.with_lanes(lanes, "all")
    return ring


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
    result: object | None       # whatever `run` returned; None if the question errored or was skipped
    error: str | None
    profile: str                # "-" for skipped questions


def interleave_by_hops(pairs: list[tuple[Task, Gold]]) -> list[tuple[Task, Gold]]:
    by_hops: dict[int, list] = defaultdict(list)
    for p in pairs:
        by_hops[p[1].hops].append(p)
    lanes = [by_hops[h] for h in sorted(by_hops)]
    return [p for row in itertools.zip_longest(*lanes) for p in row if p is not None]


def _is_key_problem(status: int | None) -> bool:
    """Network errors (no status), bad key, rate limit and server errors point at the key or
    the service. Any other 4xx (context too long, content filter) belongs to one question."""
    return status is None or status in (401, 403, 429) or status >= 500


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
                 pairs: list[tuple[Task, Gold]], run: Callable[[Task, ChatClient], object], *,
                 on_outcome: Callable[[Outcome], None] | None = None,
                 log: Callable[[str], None] = print):
        self.model, self.clients, self.concurrency = model, clients, concurrency
        self._run, self._on_outcome, self._log = run, on_outcome, log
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
        self.finish_times: list[float] = []     # when each question ended (success, error or skipped)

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
            result = self._run(job.task, client)
        except LLMError as e:
            status = getattr(e, "status", None)
            self._failed(job, name, st, str(e), status, key_problem=_is_key_problem(status))
        except Exception as e:  # a bug must not leave a question unaccounted for and hang the run
            self._failed(job, name, st, f"unexpected {type(e).__name__}: {e}", None, key_problem=False)
        else:
            with st.lock:
                st.streak, st.done = 0, st.done + 1
            self._finish(Outcome(job, result, None, name))

    def _failed(self, job: Job, name: str, st: _KeyState, message: str, status: int | None, *,
                key_problem: bool = True) -> None:
        """key_problem=False: the question is to blame (e.g. HTTP 400 context too long, or a bug),
        so it counts as an error but never moves the key toward retirement."""
        reason = None
        with st.lock:
            st.errors += 1
            if key_problem:
                st.streak += 1
            if st.retired is None and key_problem:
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
            self.finish_times.append(time.monotonic())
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


def key_use(pool: Pool) -> dict | None:
    """What each key did during a finished pool: requests sent per minute (worker and controller; a failed try counts),
    what failed, and how many questions were still unfinished when each minute began. None for clients without keys
    of their own (test fakes)."""
    lanes = [lane for c in pool.clients.values() for lane in getattr(c, "lanes", ())]
    if not lanes or not pool.t0:
        return None
    end = pool.t1 or time.monotonic()
    minutes = int((end - pool.t0) // 60) + 1
    requests = {lane.name: [0] * minutes for lane in lanes}
    for lane in lanes:
        for t in list(lane.sent):
            if 0 <= (m := int((t - pool.t0) // 60)) < minutes:      # the startup check came before t0
                requests[lane.name][m] += 1
    return {"minutes": minutes, "seconds": [min(60.0, end - pool.t0 - 60.0 * m) for m in range(minutes)],
            "requests": requests, "cap_per_min": {lane.name: lane.rpm for lane in lanes},
            "failed": {lane.name: dict(lane.failures) for lane in lanes if lane.failures},
            "rejected": {lane.name: lane.dead for lane in lanes if lane.dead},
            "unfinished": [pool.total - sum(1 for f in pool.finish_times if f - pool.t0 < 60.0 * m)
                           for m in range(minutes)]}


def key_use_lines(use: dict) -> list[str]:
    names, cap = list(use["requests"]), use["cap_per_min"]
    out = ["  Requests sent per key in each minute of the run (worker and controller together; a failed try counts):",
           "   min " + "".join(f"{n:>6}" for n in names) + "   total  of cap   questions unfinished"]
    for m in range(use["minutes"]):
        row = [use["requests"][n][m] for n in names]
        room = sum(cap[n] for n in names) * use["seconds"][m] / 60.0       # the last minute is usually a part of one
        out.append(f"  {m:>4} " + "".join(f"{x:>6}" for x in row)
                   + f"  {sum(row):>6}  {f'{100 * sum(row) / room:.0f}%' if room > 0 else '-':>6}   {use['unfinished'][m]:>10}")
    out.append(f"  (a key can send up to {max(cap.values())} a minute. Low use while many questions are unfinished means idle keys; "
               "low use with few unfinished means the last questions are each waiting on one slow reply after another.)")
    for n in names:
        if use["failed"].get(n):
            out.append(f"  {n}: failed requests " + ", ".join(f"{k} {v}" for k, v in sorted(use["failed"][n].items())))
    for n, why in use["rejected"].items():
        out.append(f"  {n}: STOPPED, {why}")
    return out


# ------------------------------------------------------------------ for scripts
def add_client_args(ap) -> None:
    ap.add_argument("--rpm", type=int, default=30, help="requests/minute cap PER KEY")
    ap.add_argument("--concurrency", type=int, default=3, help="questions in flight PER KEY")
    ap.add_argument("--global-rpm", type=int, default=None, help="extra cap shared by ALL keys")
    ap.add_argument("--max-tokens", type=int, default=DEFAULT_MAX_TOKENS, help="output limit per model call")
    ap.add_argument("--salt", default="0", help="change for an independent replicate instead of cached replies")
    ap.add_argument("--cache-dir", default="cache")
    ap.add_argument("--env-file", default=None, help=f"KEY=VALUE file (default: {DEFAULT_ENV_FILE} if present)")
    ap.add_argument("--model", default=None, metavar="TEXT",
                    help="use only the keys whose model name contains TEXT (default: every model in the env file; "
                         "a script runs once per model)")


@dataclass(frozen=True)
class ModelKeys:
    model: str
    clients: dict[str, ChatClient]
    concurrency: dict[str, int]


def connect_models(args, log: Callable[[str], None] = print) -> list[ModelKeys]:
    """Load the env file, build one client per key, drop keys that fail preflight and join the rest into one client
    (concurrency: the questions in flight over all of them, --concurrency per key)."""
    env_file = args.env_file or (DEFAULT_ENV_FILE if DEFAULT_ENV_FILE.exists() else None)
    if env_file:
        log(f"loaded {load_env_file(env_file)} variables from {env_file}")
    try:
        profiles = load_profiles(os.environ, default_rpm=args.rpm, default_concurrency=args.concurrency)
    except ValueError as e:
        raise SystemExit(f"configuration error: {e}")

    shared = RateLimiter(args.global_rpm) if args.global_rpm else None
    ready = []
    only = getattr(args, "model", None)
    for model, group in group_by_model(profiles).items():
        if only and only.lower() not in model.lower():
            log(f"\nmodel {model}: skipped (--model {only})")
            continue
        judges = {p.judge_model if p.judge_model and p.judge_model != p.model else None for p in group}
        if len(judges) > 1:     # a request may go out on any key, so every key of a model must use the same judge model
            raise SystemExit(f"configuration error: the keys of {model} name different judge models; "
                             "use one NVIDIA_MODEL_judge for them all")
        log(f"\nmodel {model}: checking {len(group)} key(s) ...")
        clients, concurrency = {}, {}
        for p in group:
            client = make_client(p, args.cache_dir, shared, args.max_tokens)
            problem = preflight(client) or (preflight(client.judge) if getattr(client, "judge", None) else None)
            log(f"  {p.name}: {'ok' if problem is None else 'REJECTED - ' + problem}")
            if problem is None:
                clients[p.name], concurrency[p.name] = client, p.concurrency
        if clients:
            ring = join_keys(list(clients.values()))
            if len(clients) > 1:
                log(f"  the {len(clients)} keys share the work: each request goes to whichever key has room")
            ready.append(ModelKeys(model, {ring.name: ring}, {ring.name: sum(concurrency.values())}))
        else:
            log(f"  no usable key for {model}; skipping this model")
    if not ready:
        raise SystemExit("nothing to run: no model has a usable key" + (f" matching --model {only}" if only else ""))
    return ready


def run_pools(pools: list[Pool], log: Callable[[str], None] = print) -> None:
    """Run all pools to completion. Ctrl-C finishes what is in flight and stops."""
    def wait():
        while not all(p.finished() for p in pools):
            time.sleep(0.5)  # short sleeps keep Ctrl-C responsive on Windows

    try:
        for p in pools:
            p.start()
        wait()
    except KeyboardInterrupt:
        log("\ninterrupted: finishing questions already in flight. Rerun the same command to resume; "
            "everything already answered comes from the cache for free.")
        for p in pools:
            p.stop()
        wait()
    finally:
        for p in pools:
            p.join(timeout=5)


def trace_path(out_dir: str | Path, prefix: str, model: str, stamp: str) -> Path:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", model)
    return Path(out_dir) / f"{prefix}_{slug}_{stamp}.jsonl"
