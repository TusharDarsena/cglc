"""Several API keys at once: how they are read, grouped and shared out, and what happens when one dies.
Everything here uses made-up keys and fake clients; the real keys file is never read."""
import threading
import time
from types import SimpleNamespace

import pytest

import runner
from llm import LLMError
from task import Gold, Task


def env(n, model="nvidia/some-model", **extra):
    return {**{f"NVIDIA_API_KEY_{i}": f"fake-key-{i}" for i in range(1, n + 1)}, "NVIDIA_MODEL": model, **extra}


def pairs(n):
    return [(Task(f"q{i}", "?"), Gold(f"q{i}", 2, "a", (), (), ())) for i in range(n)]


# --------------------------------------------------------------- reading the keys
def test_six_numbered_keys_become_six_profiles_of_one_model():
    profiles = runner.load_profiles(env(6), default_rpm=30, default_concurrency=3)
    assert [p.name for p in profiles] == ["p1", "p2", "p3", "p4", "p5", "p6"]
    groups = runner.group_by_model(profiles)
    assert list(groups) == ["nvidia/some-model"] and len(groups["nvidia/some-model"]) == 6
    assert all(p.rpm == 30 and p.concurrency == 3 for p in profiles)


def test_keys_are_ordered_by_number_not_by_text_and_a_key_can_have_its_own_limits():
    e = {**env(0), "NVIDIA_API_KEY_10": "fake-10", "NVIDIA_API_KEY_2": "fake-2", "NVIDIA_API_KEY_1": "fake-1",
         "NVIDIA_RPM_2": "10", "NVIDIA_CONCURRENCY_10": "5"}
    profiles = runner.load_profiles(e, default_rpm=30, default_concurrency=3)
    assert [p.name for p in profiles] == ["p1", "p2", "p10"]
    assert (profiles[1].rpm, profiles[2].concurrency) == (10, 5)


def test_the_same_key_twice_a_missing_model_and_no_keys_are_refused_without_printing_a_key():
    with pytest.raises(ValueError, match="same API key"):
        runner.load_profiles({**env(2), "NVIDIA_API_KEY_2": "fake-key-1"}, default_rpm=30, default_concurrency=3)
    with pytest.raises(ValueError, match="no model"):
        runner.load_profiles({"NVIDIA_API_KEY_1": "fake-key-1"}, default_rpm=30, default_concurrency=3)
    with pytest.raises(ValueError, match="No API keys"):
        runner.load_profiles({}, default_rpm=30, default_concurrency=3)
    assert "fake-key" not in repr(runner.load_profiles(env(1), default_rpm=30, default_concurrency=3))


def test_keys_for_two_models_form_two_groups_and_model_picks_one(monkeypatch, tmp_path):
    e = {**env(6, "nvidia/model-a"), "NVIDIA_API_KEY_7": "fake-7", "NVIDIA_MODEL_7": "other/model-b",
         "NVIDIA_API_KEY_8": "fake-8", "NVIDIA_MODEL_8": "other/model-b"}
    monkeypatch.setattr(runner.os, "environ", e)
    monkeypatch.setattr(runner, "DEFAULT_ENV_FILE", tmp_path / "does-not-exist.env")   # never the real file
    monkeypatch.setattr(runner, "preflight", lambda client: None)
    args = lambda model: SimpleNamespace(env_file=None, rpm=30, concurrency=3, global_rpm=None,  # noqa: E731
                                         cache_dir=str(tmp_path), max_tokens=8192, model=model)
    both = runner.connect_models(args(None), lambda *_: None)
    # the keys of one model are joined into one client: its questions are not tied to a key
    assert [(m.model, len(next(iter(m.clients.values())).lanes), sum(m.concurrency.values())) for m in both] == \
        [("nvidia/model-a", 6, 18), ("other/model-b", 2, 6)]
    (only,) = runner.connect_models(args("MODEL-B"), lambda *_: None)
    assert only.model == "other/model-b" and [lane.name for lane in next(iter(only.clients.values())).lanes] == ["p7", "p8"]
    with pytest.raises(SystemExit, match="matching --model nothing"):
        runner.connect_models(args("nothing"), lambda *_: None)


def test_a_key_that_fails_the_preflight_check_is_dropped_and_the_rest_are_used(monkeypatch, tmp_path):
    monkeypatch.setattr(runner.os, "environ", env(6))
    monkeypatch.setattr(runner, "DEFAULT_ENV_FILE", tmp_path / "does-not-exist.env")
    monkeypatch.setattr(runner, "preflight", lambda client: "HTTP 401" if client.name == "p3" else None)
    args = SimpleNamespace(env_file=None, rpm=30, concurrency=3, global_rpm=None, cache_dir=str(tmp_path),
                           max_tokens=8192, model=None)
    (keys,) = runner.connect_models(args, lambda *_: None)
    assert [lane.name for lane in next(iter(keys.clients.values())).lanes] == ["p1", "p2", "p4", "p5", "p6"]


# --------------------------------------------------------------- sharing the work
def fake_clients(n, concurrency=2):
    clients = {f"p{i}": SimpleNamespace(name=f"p{i}", model="m") for i in range(1, n + 1)}
    return clients, {name: concurrency for name in clients}


def run_pool(clients, conc, n_questions, run):
    pool = runner.Pool("m", clients, conc, pairs(n_questions), run, log=lambda *_: None)
    runner.run_pools([pool], lambda *_: None)
    return pool


def test_six_keys_share_one_queue_and_every_question_is_answered_once():
    clients, conc = fake_clients(6)
    used, lock, busy, peak = [], threading.Lock(), [0], [0]

    def run(task, client):
        with lock:
            used.append((task.id, client.name))
            busy[0] += 1
            peak[0] = max(peak[0], busy[0])
        time.sleep(0.02)
        with lock:
            busy[0] -= 1
        return task.id

    pool = run_pool(clients, conc, 60, run)
    assert sorted(o.result for o in pool.outcomes) == sorted(f"q{i}" for i in range(60))
    assert len(used) == 60 and len({q for q, _ in used}) == 60               # nothing run twice, nothing lost
    assert {k for _, k in used} == set(clients)                              # every key did some of the work
    assert peak[0] <= 6 * 2 and peak[0] > 2                                  # at most keys x concurrency at once


def test_a_rejected_key_is_retired_and_its_question_goes_to_another_key():
    clients, conc = fake_clients(6)

    def run(task, client):
        if client.name == "p2":
            raise LLMError("bad key", 401)
        time.sleep(0.01)
        return task.id

    pool = run_pool(clients, conc, 40, run)
    assert all(o.result is not None for o in pool.outcomes) and len(pool.outcomes) == 40
    assert "401" in pool.state["p2"].retired and all(pool.state[k].retired is None for k in clients if k != "p2")


def test_when_every_key_is_dead_the_run_ends_and_says_which_questions_were_skipped():
    clients, conc = fake_clients(3)

    def run(task, client):
        raise LLMError("bad key", 403)

    pool = run_pool(clients, conc, 10, run)
    assert len(pool.outcomes) == 10 and all(o.result is None for o in pool.outcomes)
    assert any("no API key left" in (o.error or "") for o in pool.outcomes)


def test_a_question_that_is_too_long_fails_alone_and_does_not_retire_the_key():
    clients, conc = fake_clients(2)

    def run(task, client):
        if task.id == "q3":
            raise LLMError("context too long", 400)
        return task.id

    pool = run_pool(clients, conc, 8, run)
    bad = [o for o in pool.outcomes if o.result is None]
    assert [o.job.task.id for o in bad] == ["q3"] and all(s.retired is None for s in pool.state.values())
