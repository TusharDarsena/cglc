"""Chat client for NVIDIA's hosted, OpenAI-compatible endpoint. Safe to share between threads.

A free tier of about 40 requests/minute ("may vary") forces three things on us,
and each one is here for a reason:

* RateLimiter: a sliding 60 s window, default 30 rpm. The margin below 40 absorbs
  clock drift and the fact that the real limit may be lower on a given day.
  Retries pass through it too, so a retry storm cannot blow the limit.
  It is also the one place that knows when a key is in trouble: after a 429 or 5xx
  the delay is applied with `penalize`, so EVERY thread using that key backs off,
  not only the thread that saw the error.
* Disk cache keyed by the full request. A crashed run does not re-pay for calls
  already made, and two arms that send an identical request share the answer.
  The API key is not part of the cache key: several keys serving the same model
  share one cache, so a rerun is free no matter which key answered first.
  `salt` is part of it: change it to get an independent replicate instead of the
  cached reply (otherwise every rerun is a replay and run-to-run variance is
  invisible).
* Retries only for failures that can heal (429, 5xx, network). Anything else
  (bad key, wrong model id, a model that rejects `tools`) raises at once with the
  server's own message and status code, because retrying a 400 five times just
  hides it, and the caller needs the status to decide whether the whole key is bad.

Thread safety, in the places a shared client would otherwise break:
  limiter state is lock-protected (sleeping happens outside the lock); each thread
  gets its own requests.Session (a Session is not documented as thread-safe);
  counters are lock-protected; cache entries are written to a per-thread temp file
  and renamed, so two writers can never interleave bytes.

The client never logs or raises the API key.
"""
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

    def wait(self) -> None:
        while True:
            with self._lock:
                now = self._clock()
                while self._stamps and now - self._stamps[0] >= self.WINDOW:
                    self._stamps.popleft()
                delay = max(0.0, self._blocked_until - now)
                if delay == 0.0:
                    if len(self._stamps) < self._rpm:
                        self._stamps.append(now)
                        return
                    delay = self.WINDOW - (now - self._stamps[0])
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

    def penalize(self, seconds: float) -> None:
        for limiter in self._limiters:
            limiter.penalize(seconds)


class ChatClient:
    def __init__(self, model: str, api_key: str, *, base_url: str = DEFAULT_BASE_URL,
                 rpm: int = 30, cache_dir: str | Path = "cache", temperature: float = 0.0,
                 max_tokens: int = DEFAULT_MAX_TOKENS, max_retries: int = 5, timeout: float = 120.0,
                 name: str = "default", limiter=None,
                 session=None, clock=time.monotonic, sleep=time.sleep):
        if not model:
            raise ValueError("model id is required (copy it from the model's page on build.nvidia.com)")
        if not api_key:
            raise ValueError("api key is required")
        self.model, self.name, self._key = model, name, api_key
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._temperature, self.max_tokens = temperature, max_tokens
        self._max_retries, self._timeout = max_retries, timeout
        self._injected_session = session
        self._local = threading.local()
        self._clock, self._sleep = clock, sleep
        self._limiter = limiter if limiter is not None else RateLimiter(rpm, clock, sleep)
        self._cache = Path(cache_dir)
        self._cache.mkdir(parents=True, exist_ok=True)
        self._count_lock = threading.Lock()
        self.calls_made = 0     # real HTTP attempts, cache hits excluded
        self.rate_limited = 0   # how many of those came back 429

    @classmethod
    def from_env(cls, **kw) -> "ChatClient":
        return cls(os.environ.get("NVIDIA_MODEL", ""), os.environ.get("NVIDIA_API_KEY", ""),
                   base_url=os.environ.get("NVIDIA_BASE_URL", DEFAULT_BASE_URL), **kw)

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

    def _post_with_retries(self, payload: dict) -> tuple[dict, float]:
        headers = {"Authorization": f"Bearer {self._key}", "Content-Type": "application/json"}
        last, status = "no attempt made", None
        for attempt in range(self._max_retries + 1):
            self._limiter.wait()
            with self._count_lock:
                self.calls_made += 1
            t0 = self._clock()
            retry_after = None
            try:
                r = self._session().post(self._url, headers=headers, json=payload, timeout=self._timeout)
            except (requests.ConnectionError, requests.Timeout) as e:
                last, status = f"network error: {type(e).__name__}", None
            else:
                status = r.status_code
                body = (r.text or "")[:500]
                if status == 200:
                    try:
                        return r.json(), self._clock() - t0
                    except ValueError:
                        pass  # truncated or non-JSON body: retry like a server error
                elif status != 429 and status < 500:
                    raise LLMError(f"HTTP {status} (not retryable): {body}", status)
                if status == 429:
                    with self._count_lock:
                        self.rate_limited += 1
                last = f"HTTP {status}: {body}"
                header = r.headers.get("Retry-After", "")
                retry_after = float(header) if header.replace(".", "", 1).isdigit() else None
            if attempt < self._max_retries:
                self._limiter.penalize(retry_after if retry_after is not None
                                       else min(2.0 ** (attempt + 1), 60.0))
        raise LLMError(f"gave up after {self._max_retries + 1} attempts; last: {last}", status)