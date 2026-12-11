import json
import sys
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from llm import ChatClient, LLMError, RateLimiter  # noqa: E402

OK_BODY = {"choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "hi"}}],
           "usage": {"prompt_tokens": 5, "completion_tokens": 2}}


class Resp:
    def __init__(self, status=200, body=None, headers=None, text=""):
        self.status_code, self._body, self.headers = status, body, headers or {}
        self.text = text or json.dumps(body or {})

    def json(self):
        return self._body


class FakeSession:
    def __init__(self, *responses):
        self.queue, self.calls = list(responses), []

    def post(self, url, headers, json, timeout):
        self.calls.append({"url": url, "headers": headers, "json": json})
        r = self.queue.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


class FakeTime:
    def __init__(self):
        self.now, self.slept = 0.0, []

    def clock(self):
        return self.now

    def sleep(self, s):
        self.slept.append(s)
        self.now += s


def client(tmp_path, session, ft=None, **kw):
    ft = ft or FakeTime()
    return ChatClient("m-1", "secret-key", cache_dir=tmp_path / "c", session=session,
                      clock=ft.clock, sleep=ft.sleep, **kw), ft


MSGS = [{"role": "user", "content": "q"}]


def test_request_shape_and_reply_parsing(tmp_path):
    s = FakeSession(Resp(body=OK_BODY))
    c, _ = client(tmp_path, s)
    tools = [{"type": "function", "function": {"name": "f"}}]
    r = c.chat(MSGS, tools)
    call = s.calls[0]
    assert call["url"].endswith("/chat/completions")
    assert call["headers"]["Authorization"] == "Bearer secret-key"
    assert call["json"]["model"] == "m-1" and call["json"]["tool_choice"] == "auto"
    assert call["json"]["temperature"] == 0.0 and call["json"]["tools"] == tools
    assert r.message["content"] == "hi" and r.finish_reason == "stop" and not r.cached
    assert r.usage == {"prompt_tokens": 5, "completion_tokens": 2}


def test_no_tools_key_when_tools_absent(tmp_path):
    s = FakeSession(Resp(body=OK_BODY))
    client(tmp_path, s)[0].chat(MSGS)
    assert "tools" not in s.calls[0]["json"] and "tool_choice" not in s.calls[0]["json"]


def test_cache_hit_makes_no_call_and_salt_or_messages_miss(tmp_path):
    s = FakeSession(Resp(body=OK_BODY), Resp(body=OK_BODY), Resp(body=OK_BODY))
    c, _ = client(tmp_path, s)
    c.chat(MSGS)
    again = c.chat(MSGS)
    assert again.cached and len(s.calls) == 1
    c.chat(MSGS, salt="1")                                   # independent replicate
    c.chat([{"role": "user", "content": "other"}])           # different request
    assert len(s.calls) == 3


def test_cache_key_ignores_api_key_and_survives_a_new_client(tmp_path):
    s1 = FakeSession(Resp(body=OK_BODY))
    ChatClient("m-1", "key-A", cache_dir=tmp_path / "c", session=s1).chat(MSGS)
    s2 = FakeSession()
    r = ChatClient("m-1", "key-B", cache_dir=tmp_path / "c", session=s2).chat(MSGS)
    assert r.cached and s2.calls == []
    assert not any("key-A" in p.read_text() for p in (tmp_path / "c").iterdir())


def test_429_honours_retry_after_then_succeeds(tmp_path):
    s = FakeSession(Resp(429, headers={"Retry-After": "7"}, text="slow down"), Resp(body=OK_BODY))
    c, ft = client(tmp_path, s)
    assert c.chat(MSGS).message["content"] == "hi"
    assert 7.0 in ft.slept and c.calls_made == 2


def test_5xx_and_network_errors_back_off_exponentially(tmp_path):
    s = FakeSession(Resp(503, text="down"), requests.ConnectionError("x"), Resp(body=OK_BODY))
    c, ft = client(tmp_path, s)
    c.chat(MSGS)
    assert ft.slept[:2] == [2.0, 4.0]


def test_client_errors_raise_immediately_with_server_message(tmp_path):
    s = FakeSession(Resp(400, text="model does not support tools"))
    c, _ = client(tmp_path, s)
    with pytest.raises(LLMError, match="400.*does not support tools"):
        c.chat(MSGS)
    assert len(s.calls) == 1


def test_gives_up_after_max_retries_and_never_leaks_the_key(tmp_path):
    s = FakeSession(*[Resp(500, text="boom")] * 3)
    c, _ = client(tmp_path, s, max_retries=2)
    with pytest.raises(LLMError, match="3 attempts") as e:
        c.chat(MSGS)
    assert "secret-key" not in str(e.value)


def test_malformed_success_body_is_an_error_and_is_not_cached(tmp_path):
    s = FakeSession(Resp(body={"oops": 1}), Resp(body=OK_BODY))
    c, _ = client(tmp_path, s)
    with pytest.raises(LLMError, match="unexpected response"):
        c.chat(MSGS)
    assert c.chat(MSGS).message["content"] == "hi"  # not poisoned by the bad one


def test_missing_model_or_key_fails_early(tmp_path):
    with pytest.raises(ValueError, match="model"):
        ChatClient("", "k", cache_dir=tmp_path)
    with pytest.raises(ValueError, match="key"):
        ChatClient("m", "", cache_dir=tmp_path)


def test_rate_limiter_blocks_the_third_call_until_the_window_slides():
    ft = FakeTime()
    rl = RateLimiter(2, ft.clock, ft.sleep)
    rl.wait()
    ft.now = 10.0
    rl.wait()
    rl.wait()                     # third call inside 60 s of the first
    assert ft.slept == [50.0] and ft.now == 60.0


def test_rate_limiter_does_not_sleep_when_calls_are_spread_out():
    ft = FakeTime()
    rl = RateLimiter(1, ft.clock, ft.sleep)
    for t in (0.0, 61.0, 122.0):
        ft.now = t
        rl.wait()
    assert ft.slept == []
