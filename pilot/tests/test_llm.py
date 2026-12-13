"""The client over several API keys: each request goes to a key that has room, a failing key rests alone."""
import threading
from types import SimpleNamespace

import pytest

from llm import ChatClient, Lane, LLMError, MultiLimiter, RateLimiter

OK = {"choices": [{"message": {"role": "assistant", "content": "hi"}, "finish_reason": "stop"}], "usage": {}}


class Clock:
    """Time that only moves when something sleeps."""
    def __init__(self):
        self.t, self.sleeps = 0.0, []

    def now(self):
        return self.t

    def sleep(self, s):
        self.sleeps.append(s)
        self.t += s


class Session:
    """Answers by key: `script[key]` is a list of (status, headers) used one per request; the last one repeats."""
    def __init__(self, script=None):
        self.script, self.keys, self._lock = script or {}, [], threading.Lock()

    def post(self, url, headers, json, timeout):
        key = headers["Authorization"].split()[-1]
        with self._lock:
            self.keys.append(key)
            queue = self.script.get(key, [(200, {})])
            status, hdrs = queue.pop(0) if len(queue) > 1 else queue[0]
        return SimpleNamespace(status_code=status, text="x", headers=hdrs, json=lambda: OK)


def make(clock, session, keys=("k1", "k2", "k3"), rpm=50, cap=None, tmp=None, **kw):
    lanes = [Lane(f"p{i}", k, RateLimiter(rpm, clock.now, clock.sleep), "http://x/chat/completions", rpm=rpm,
                  max_inflight=cap) for i, k in enumerate(keys, 1)]
    return ChatClient("m", lanes=lanes, cache_dir=tmp, session=session, clock=clock.now, sleep=clock.sleep, **kw)


def ask(client, i=0):
    return client.chat([{"role": "user", "content": f"q{i}"}], use_cache=False)


def test_limiter_try_acquire_takes_a_slot_or_says_how_long(tmp_path):
    c = Clock()
    lim = RateLimiter(2, c.now, c.sleep)
    assert lim.try_acquire() == 0.0 and lim.try_acquire() == 0.0
    assert lim.try_acquire() == pytest.approx(60.0) and lim.used() == 2       # nothing taken by the refused one
    c.t = 61.0
    assert lim.used() == 0
    lim.penalize(5)
    assert lim.ready_in() == pytest.approx(5.0)
    lim.wait()
    assert c.sleeps == [pytest.approx(5.0)] and lim.used() == 1


def test_a_shared_cap_is_checked_before_the_keys_own_slot_is_taken():
    c = Clock()
    own, shared = RateLimiter(5, c.now, c.sleep), RateLimiter(1, c.now, c.sleep)
    both = MultiLimiter(own, shared)
    assert both.try_acquire() == 0.0
    assert both.try_acquire() > 0.0 and own.used() == 1     # the refusal did not spend one of the key's slots


def test_requests_spread_evenly_over_the_keys(tmp_path):
    c, s = Clock(), Session()
    client = make(c, s, tmp=tmp_path)
    for i in range(9):
        ask(client, i)
    assert [s.keys.count(k) for k in ("k1", "k2", "k3")] == [3, 3, 3]
    assert [lane.attempts for lane in client.lanes] == [3, 3, 3] and c.sleeps == []


def test_a_key_at_its_limit_is_skipped_while_another_has_room(tmp_path):
    c, s = Clock(), Session()
    client = make(c, s, rpm=2, tmp=tmp_path)
    for i in range(6):                   # 3 keys x 2 a minute: all six go out without waiting
        ask(client, i)
    assert c.sleeps == [] and sorted(s.keys) == ["k1", "k1", "k2", "k2", "k3", "k3"]
    ask(client, 7)                       # the seventh has to wait for a key's window
    assert sum(c.sleeps) == pytest.approx(60.0)          # it waits for a window to open (in steps of at most a second)


def test_a_429_rests_that_key_and_the_retry_goes_to_another_key(tmp_path):
    c = Clock()
    s = Session({"k1": [(429, {"Retry-After": "30"}), (200, {})]})
    client = make(c, s, tmp=tmp_path)
    ask(client)
    assert s.keys == ["k1", "k2"]                       # the retry did not go back to the key that said 429
    assert c.sleeps == [30.0]                           # this request kept its own wait before trying again
    assert client.lanes[0].failures == {"429": 1} and client.rate_limited == 1


def test_a_resting_key_is_skipped_so_its_rest_does_not_hold_up_the_other_keys(tmp_path):
    c, s = Clock(), Session()
    client = make(c, s, tmp=tmp_path)
    client.lanes[0].limiter.penalize(30)                # as after a 429
    for i in range(6):
        ask(client, i)
    assert "k1" not in s.keys and c.sleeps == []        # six requests, none waited for k1
    c.t = 31.0
    for i in range(3):
        ask(client, i)
    assert "k1" in s.keys[6:]                           # and once it has rested it takes work again


def test_a_rejected_key_is_dropped_and_its_request_served_by_another(tmp_path):
    c = Clock()
    s = Session({"k2": [(401, {})]})
    client = make(c, s, tmp=tmp_path)
    for i in range(6):
        ask(client, i)
    assert client.lanes[1].dead and "401" in client.lanes[1].dead
    assert s.keys.count("k2") == 1 and len(s.keys) == 7


def test_when_every_key_is_rejected_the_error_carries_401(tmp_path):
    c = Clock()
    client = make(c, Session({"k1": [(403, {})], "k2": [(401, {})], "k3": [(401, {})]}), tmp=tmp_path)
    with pytest.raises(LLMError) as e:
        ask(client)
    assert e.value.status == 401


def test_one_key_behaves_as_before(tmp_path):
    c = Clock()
    s = Session({"k1": [(500, {}), (200, {})]})
    client = make(c, s, keys=("k1",), tmp=tmp_path)
    ask(client)
    assert s.keys == ["k1", "k1"] and client.calls_made == 2
    assert c.sleeps == [pytest.approx(2.0)]             # one wait (the key's rest), not two


def test_a_request_gives_up_after_its_attempts_even_if_other_keys_exist(tmp_path):
    c = Clock()
    client = make(c, Session({k: [(503, {})] for k in ("k1", "k2", "k3")}), tmp=tmp_path)
    with pytest.raises(LLMError, match="gave up after 6 attempts"):
        ask(client)
    assert sum(c.sleeps) == pytest.approx(2 + 4 + 8 + 16 + 32)       # the same patience as with one key


def test_a_key_never_has_more_requests_in_flight_than_its_cap(tmp_path):
    c = Clock()
    client = make(c, Session(), keys=("k1", "k2"), cap=1, tmp=tmp_path)
    a, b = client.lanes
    assert a.reserve() and not a.reserve()                 # k1 is busy with one request
    assert client._take_lane() is b                        # so the next one goes to k2
    b.release()
    a.release()
    assert a.inflight == 0 and b.inflight == 0


def test_threads_share_the_keys_and_nothing_stays_reserved(tmp_path):
    clock = Clock()
    lock = threading.Lock()
    s = Session()
    client = make(clock, s, rpm=1000, tmp=tmp_path)
    client._sleep = lambda x: None                         # no waiting is needed at this rate

    def work(i):
        for j in range(20):
            ask(client, i * 100 + j)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(s.keys) == 160 and all(lane.inflight == 0 for lane in client.lanes)
    assert all(40 <= lane.attempts <= 70 for lane in client.lanes)     # roughly even, none starved
    assert sum(lane.attempts for lane in client.lanes) == client.calls_made == 160
    assert "k1" not in repr(client.lanes)                  # a key never shows up in a print
