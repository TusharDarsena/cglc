"""Thread-safe client for NVIDIA's OpenAI-compatible API.

Uses a rate limiter per API key (30 RPM by default), disk caching, and retries
for transient failures (429, 5xx, network errors). Retries share the limiter.

A client can hold several keys ("lanes"). Each request then goes out on whichever key has room, so no key sits
idle while another key's requests are waiting, and a key that fails rests alone.

Cache keys include the full request and `salt`, but exclude the API key.
Changing `salt` forces an independent replicate.

Each thread gets its own session. Limiter state and counters are locked;
cache writes use atomic renames.

Non-retryable errors raise immediately with the server's status and message.
API keys are never logged or included in exceptions."""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path

import requests

DEFAULT_BASE_URL = "https://integrate.api.nvidia.com/v1"
# Reasoning models spend output tokens on thinking; at 2048 some turns came back empty.
DEFAULT_MAX_TOKENS = 8192


class LLMError(RuntimeError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status  # HTTP status when there was one; 401/403 mean the key itself is bad


def input_rejected(e: LLMError) -> bool:
    """The server refused THIS request (too long, malformed, filtered): retrying the same input cannot help, and
    the key is fine. Everything else (bad key, rate limit, server or network failure) belongs to the caller."""
    return e.status in (400, 413, 422)


@dataclass(frozen=True)
class Reply:
    message: dict            # assistant message as returned: role, content, tool_calls
    finish_reason: str | None
    usage: dict
    cached: bool
    latency_s: float


class RateLimiter:
    """At most `rpm` requests in any 60 s window, plus an optional cooldown."""
    WINDOW = 60.0

    def __init__(self, rpm: int, clock=time.monotonic, sleep=time.sleep):
        if rpm < 1:
            raise ValueError("rpm must be >= 1")
        self._rpm, self._clock, self._sleep = rpm, clock, sleep
        self._stamps: deque[float] = deque()
        self._blocked_until = 0.0
        self._lock = threading.Lock()

    def _delay(self, now: float) -> float:
        """Seconds until a request may go (0.0 = now). Caller holds the lock."""
        while self._stamps and now - self._stamps[0] >= self.WINDOW:
            self._stamps.popleft()
        delay = max(0.0, self._blocked_until - now)
        if delay == 0.0 and len(self._stamps) >= self._rpm:
            delay = self.WINDOW - (now - self._stamps[0])
        return delay

    def try_acquire(self) -> float:
        """Take a slot and return 0.0, or take nothing and return the seconds until one is free."""
        with self._lock:
            now = self._clock()
            delay = self._delay(now)
            if delay == 0.0:
                self._stamps.append(now)
            return delay

    def ready_in(self) -> float:
        """Like try_acquire, but takes nothing."""
        with self._lock:
            return self._delay(self._clock())

    def used(self) -> int:
        """Requests sent in the last 60 s."""
        with self._lock:
            self._delay(self._clock())
            return len(self._stamps)

    def wait(self) -> None:
        while (delay := self.try_acquire()) > 0.0:
            self._sleep(delay)  # outside the lock, so other threads can queue behind us

    def penalize(self, seconds: float) -> None:
        """Nobody using this limiter sends anything for `seconds` (a server asked us to slow down)."""
        with self._lock:
            self._blocked_until = max(self._blocked_until, self._clock() + seconds)


class MultiLimiter:
    """A request must clear every limiter, e.g. this key's own cap AND a cap shared by all keys."""

    def __init__(self, *limiters):
        self._limiters = limiters

    def wait(self) -> None:
        for limiter in self._limiters:
            limiter.wait()

    def try_acquire(self) -> float:
        wait = max(limiter.ready_in() for limiter in self._limiters)    # look first: a slot taken from one limiter
        if wait > 0.0:                                                  # and then refused by the next is wasted
            return wait
        for limiter in self._limiters:
            if (delay := limiter.try_acquire()) > 0.0:                  # lost a race: slots already taken stay taken
                return delay
        return 0.0

    def ready_in(self) -> float:
        return max(limiter.ready_in() for limiter in self._limiters)

    def used(self) -> int:
        return self._limiters[0].used()                                 # the key's own limiter, not the shared one

    def penalize(self, seconds: float) -> None:
        for limiter in self._limiters:
            limiter.penalize(seconds)


class Lane:
    """One API key with its own rate limit. A client holding several lanes sends each request on whichever lane has
    room, so a key never sits idle while another key's questions are waiting. The key itself is never printed."""

    def __init__(self, name: str, api_key: str, limiter, url: str, *, rpm: int = 0, max_inflight: int | None = None):
        if not api_key:
            raise ValueError("api key is required")
        self.name, self.limiter, self.url, self.rpm, self.max_inflight = name, limiter, url, rpm, max_inflight
        self._key = api_key
        self._lock = threading.Lock()
        self.inflight = 0
        self.attempts = 0                  # every HTTP request sent, failed ones included
        self.sent: list[float] = []        # clock time of each one, for the per-minute table
        self.failures: dict[str, int] = {}  # "429", "5xx", "timeout/network", "other"
        self.dead: str | None = None       # set when the server rejects the key (401/403): no request goes here again

    @property
    def key(self) -> str:
        return self._key

    def __repr__(self) -> str:
        return f"Lane({self.name})"

    def reserve(self, force: bool = False) -> bool:
        """Count one request in flight; False if this lane is at its in-flight cap (force ignores the cap)."""
        with self._lock:
            if not force and self.max_inflight is not None and self.inflight >= self.max_inflight:
                return False
            self.inflight += 1
            return True

    def release(self) -> None:
        with self._lock:
            self.inflight = max(0, self.inflight - 1)

    def count(self, now: float) -> None:
        with self._lock:
            self.attempts += 1
            self.sent.append(now)

    def fail(self, kind: str) -> None:
        with self._lock:
            self.failures[kind] = self.failures.get(kind, 0) + 1


class ChatClient:
    def __init__(self, model: str, api_key: str = "", *, base_url: str = DEFAULT_BASE_URL,
                 rpm: int = 30, cache_dir: str | Path = "cache", temperature: float = 0.0,
                 max_tokens: int = DEFAULT_MAX_TOKENS, max_retries: int = 5, timeout: float = 120.0,
                 name: str = "default", limiter=None, lanes: list[Lane] | None = None, max_inflight: int | None = None,
                 session=None, clock=time.monotonic, sleep=time.sleep):
        """One key (api_key, with its limiter or `rpm`), or `lanes`: several keys that share this client's requests."""
        if not model:
            raise ValueError("model id is required (copy it from the model's page on build.nvidia.com)")
        if lanes is None:
            if not api_key:
                raise ValueError("api key is required")
            lanes = [Lane(name, api_key, limiter if limiter is not None else RateLimiter(rpm, clock, sleep),
                          base_url.rstrip("/") + "/chat/completions", rpm=rpm, max_inflight=max_inflight)]
        elif not lanes:
            raise ValueError("a client needs at least one key")
        self.model, self.name, self.lanes = model, name, lanes
        self._temperature, self.max_tokens = temperature, max_tokens
        self._max_retries, self._timeout = max_retries, timeout
        self._injected_session = session
        self._local = threading.local()
        self._clock, self._sleep = clock, sleep
        self._cache = Path(cache_dir)
        self._cache.mkdir(parents=True, exist_ok=True)
        self._count_lock = threading.Lock()
        self.calls_made = 0     # real HTTP attempts, cache hits excluded
        self.rate_limited = 0   # how many of those came back 429
        self.judge = None       # a second ChatClient (other model, same key) for the controller; set by runner.make_client

    @classmethod
    def from_env(cls, **kw) -> "ChatClient":
        return cls(os.environ.get("NVIDIA_MODEL", ""), os.environ.get("NVIDIA_API_KEY", ""),
                   base_url=os.environ.get("NVIDIA_BASE_URL", DEFAULT_BASE_URL), **kw)

    def with_lanes(self, lanes: list[Lane], name: str, model: str | None = None) -> "ChatClient":
        """The same client (settings, cache; `model` if given) sending its requests over `lanes`, which are shared,
        not copied: two clients on the same lanes use one rate limit per key."""
        return ChatClient(model or self.model, cache_dir=self._cache, temperature=self._temperature, max_tokens=self.max_tokens,
                          max_retries=self._max_retries, timeout=self._timeout, name=name, lanes=lanes,
                          session=self._injected_session, clock=self._clock, sleep=self._sleep)

    # ------------------------------------------------------------ cache
    def _payload(self, messages: list[dict], tools: list[dict] | None, extra: dict | None = None) -> dict:
        p = {"model": self.model, "messages": messages,
             "temperature": self._temperature, "max_tokens": self.max_tokens}
        if tools:
            p["tools"], p["tool_choice"] = tools, "auto"
        if extra:           # only the controller's own calls; the worker never passes this, so its requests stay as they were
            p.update(extra)
        return p

    def _cache_path(self, payload: dict, salt: str) -> Path:
        blob = json.dumps({"payload": payload, "salt": salt}, sort_keys=True, ensure_ascii=False)
        return self._cache / (hashlib.sha256(blob.encode()).hexdigest() + ".json")

    def _session(self):
        if self._injected_session is not None:
            return self._injected_session
        s = getattr(self._local, "session", None)
        if s is None:
            s = self._local.session = requests.Session()
        return s

    # ------------------------------------------------------------- call
    def chat(self, messages: list[dict], tools: list[dict] | None = None, salt: str = "0",
             use_cache: bool = True, extra: dict | None = None) -> Reply:
        """use_cache=False skips both reading and writing; used by the preflight check, which
        must really reach the server with THIS key and not be answered by another key's entry.
        extra: more request fields (part of the cache key), e.g. {"chat_template_kwargs": {...}}."""
        payload = self._payload(messages, tools, extra)
        path = self._cache_path(payload, salt)
        if use_cache and path.exists():
            d = json.loads(path.read_text(encoding="utf-8"))
            return Reply(d["message"], d["finish_reason"], d["usage"], True, d["latency_s"])

        data, latency = self._post_with_retries(payload)
        try:
            choice = data["choices"][0]
            message = choice["message"]
        except (KeyError, IndexError, TypeError):
            raise LLMError(f"unexpected response shape: {json.dumps(data)[:500]}") from None
        d = {"message": message, "finish_reason": choice.get("finish_reason"),
             "usage": data.get("usage") or {}, "latency_s": latency}
        if use_cache:
            self._write_cache(path, d)
        return Reply(d["message"], d["finish_reason"], d["usage"], False, latency)

    def _write_cache(self, path: Path, d: dict) -> None:
        # Unique temp name per process and thread, then an atomic rename: a crash or a second
        # writer cannot leave half an entry. On Windows the rename can fail if another thread is
        # reading the destination at that instant; that other writer already stored the same
        # content, so dropping ours is correct.
        tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        try:
            os.replace(tmp, path)
        except PermissionError:
            tmp.unlink(missing_ok=True)

    def _take_lane(self) -> Lane:
        """Wait for a key that can send a request now, and reserve it (the caller releases it). With one key this is
        the plain rate limiter. With several, the key that has sent the fewest requests lately wins, so every key fills
        up evenly, and a key that is cooling down, full or rejected is skipped. Nothing is tied to a key: the next
        request of the same question may go out on another one."""
        if len(self.lanes) == 1:
            lane = self.lanes[0]
            lane.limiter.wait()
            lane.reserve(force=True)
            return lane
        while True:
            wait = None
            for lane in sorted((l for l in self.lanes if l.dead is None), key=lambda l: l.limiter.used()):
                if not lane.reserve():
                    delay = 0.05                      # at its cap of requests in flight: look again soon
                else:
                    delay = lane.limiter.try_acquire()
                    if delay == 0.0:
                        return lane
                    lane.release()
                wait = delay if wait is None else min(wait, delay)
            if wait is None:
                raise LLMError("every API key was rejected by the server (HTTP 401/403)", 401)
            self._sleep(max(0.01, min(wait, 1.0)))

    def _post_with_retries(self, payload: dict) -> tuple[dict, float]:
        last, status = "no attempt made", None
        for attempt in range(self._max_retries + 1):
            lane = self._take_lane()
            lane.count(self._clock())
            with self._count_lock:
                self.calls_made += 1
            headers = {"Authorization": f"Bearer {lane.key}", "Content-Type": "application/json"}
            t0 = self._clock()
            retry_after = None
            try:
                r = self._session().post(lane.url, headers=headers, json=payload, timeout=self._timeout)
            except (requests.ConnectionError, requests.Timeout) as e:
                last, status = f"network error: {type(e).__name__}", None
                lane.fail("timeout/network")
            else:
                status = r.status_code
                body = (r.text or "")[:500]
                if status == 200:
                    try:
                        return r.json(), self._clock() - t0
                    except ValueError:
                        lane.fail("other")  # truncated or non-JSON body: retry like a server error
                elif status != 429 and status < 500:
                    lane.fail("4xx")
                    if status in (401, 403) and len(self.lanes) > 1:
                        lane.dead = f"HTTP {status}: this API key was rejected"
                        if any(other.dead is None for other in self.lanes):
                            last = f"HTTP {status}: {body}"
                            continue                      # another key takes the request
                    raise LLMError(f"HTTP {status} (not retryable): {body}", status)
                elif status == 429:
                    with self._count_lock:
                        self.rate_limited += 1
                    lane.fail("429")
                else:
                    lane.fail("5xx")
                last = f"HTTP {status}: {body}"
                header = r.headers.get("Retry-After", "")
                retry_after = float(header) if header.replace(".", "", 1).isdigit() else None
            finally:
                lane.release()
            if attempt < self._max_retries:
                delay = retry_after if retry_after is not None else min(2.0 ** (attempt + 1), 60.0)
                lane.limiter.penalize(delay)      # this key rests; the others carry on
                if len(self.lanes) > 1:
                    self._sleep(delay)            # and this request keeps its own backoff before it picks a key again
        raise LLMError(f"gave up after {self._max_retries + 1} attempts; last: {last}", status)
