"""The helpers in 03_smoke_test.py: damaged contracts, hidden articles, the freeze guard, contract-only mode."""
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import fakes as F
from contract import from_texts
from llm import Reply
from task import Gold, Task

spec = importlib.util.spec_from_file_location("smoke03", Path(__file__).resolve().parent.parent / "03_smoke_test.py")
smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(smoke)

Q = "What record label is the performer of Almost Made Ya signed to?"
TEXTS = ["Almost Made Ya >> performer", "#1 >> record label"]
FOUR = ["A >> b", "#1 >> c", "#2 >> d", "#1 and #3 >> e"]


def pairs(n=3):
    out = []
    for i in range(n):
        subs = tuple({"question": t.replace("A >>", f"Entity{i} >>"), "answer": f"ans{i}"} for t in FOUR)
        out.append((Task(f"t{i}", f"question {i}?"), Gold(f"t{i}", 4, f"final{i}", (), (), subs)))
    return out


# --------------------------------------------------------------- damaged contracts
def test_vague_keeps_only_the_question():
    assert smoke.damaged(Q, TEXTS, "vague", "t1", "x") == [Q]


def test_extra_adds_an_unrelated_item_before_the_last_and_keeps_every_pointer():
    out = smoke.damaged(Q, FOUR, "extra", "t1", "Who founded Atlantis?")
    assert out == [*FOUR[:-1], "Who founded Atlantis?", FOUR[-1]]
    from_texts(Q, out, source="x")                       # still a valid contract


def test_missing_drops_a_middle_item_renumbers_pointers_and_keeps_the_last():
    out = smoke.damaged(Q, FOUR, "missing", "t1", "x")
    assert len(out) == 3 and out[0] == FOUR[0] and out[-1].endswith(">> e")
    c = from_texts(Q, out, source="x")                   # every pointer still points backwards
    assert c.final.id == "o3"
    assert smoke.damaged(Q, FOUR, "missing", "t1", "x") == out         # the same every time


def test_missing_from_a_two_item_contract_loses_the_first_step():
    out = smoke.damaged(Q, TEXTS, "missing", "t1", "x")
    assert out == ["the earlier answer >> record label"]


def test_missing_leaves_a_single_item_alone_and_a_dropped_pointer_becomes_words():
    assert smoke.damaged(Q, ["only"], "missing", "t", "x") == ["only"]
    out = smoke.damaged(Q, ["A >> b", "#1 >> c", "#2 >> d"], "missing", "t", "x")
    assert out == ["A >> b", "the earlier answer >> d"] or out[1].startswith("#1")
    assert "#3" not in " ".join(out) and "#2" not in " ".join(out)


def test_damaged_benchmark_contracts_are_labelled_and_still_leak_checked():
    c = smoke.benchmark_contracts(pairs(), damage="extra")
    assert all(x.source == "benchmark-extra" and len(x.obligations) == 5 for x in c.values())
    assert "Entity1" in c["t0"].obligations[-2].text                      # a neighbour's sub-question
    assert smoke.benchmark_contracts(pairs(1), damage="extra")["t0"].obligations[-2].text == "Who founded the city of Atlantis?"
    assert all(len(x.obligations) == 4 and x.source == "benchmark" for x in smoke.benchmark_contracts(pairs()).values())


# --------------------------------------------------------------- hidden articles
def test_hidden_docs_are_repeatable_part_of_the_gold_and_the_same_in_every_arm():
    g = Gold("q", 4, "a", (), (10, 11, 12, 13), ())
    h = smoke.hidden_docs(g, 2)
    assert len(h) == 2 and h <= {10, 11, 12, 13} and smoke.hidden_docs(g, 2) == h
    assert smoke.hidden_docs(g, 1) <= h                                   # a bigger K contains a smaller one
    assert smoke.hidden_docs(g, 9) == frozenset({10, 11, 12, 13}) and smoke.hidden_docs(g, 0) == frozenset()


# --------------------------------------------------------------- the freeze guard
def args(**kw):
    base = dict(arm="cglc", max_steps=20, max_tokens=8192, contract="extract", hide_gold=0)
    return SimpleNamespace(**{**base, **kw})


FR = SimpleNamespace(corpus=SimpleNamespace(version="frames-bm25-v2-abc"))


def test_a_test_run_needs_frozen_settings_that_match_exactly(tmp_path):
    path = tmp_path / "frozen.json"
    now = smoke.settings_of(args(), FR, {"salt": "0"})
    assert "does not exist" in smoke.check_frozen(path, "cglc", now)
    smoke.freeze(path, "cglc", now, "frames_dev_100.jsonl")
    assert smoke.check_frozen(path, "cglc", now) is None
    assert smoke.check_frozen(path, "cglc", smoke.settings_of(args(), FR, {"salt": "7"})) is None   # a replicate is allowed
    assert "no frozen settings" in smoke.check_frozen(path, "forced", smoke.settings_of(args(arm="forced"), FR, {}))


@pytest.mark.parametrize("change", [dict(max_steps=16), dict(contract="benchmark"), dict(hide_gold=1), dict(max_tokens=4096)])
def test_any_changed_setting_is_refused_and_named(tmp_path, change):
    path = tmp_path / "frozen.json"
    smoke.freeze(path, "cglc", smoke.settings_of(args(), FR, {}), "frames_dev_100.jsonl")
    problem = smoke.check_frozen(path, "cglc", smoke.settings_of(args(**change), FR, {}))
    assert problem and next(iter(change)) in problem


def test_a_changed_cglc_option_or_corpus_or_prompt_is_refused(tmp_path):
    path = tmp_path / "frozen.json"
    smoke.freeze(path, "cglc", smoke.settings_of(args(), FR, {}), "d")
    assert "max_refusals" in smoke.check_frozen(path, "cglc", smoke.settings_of(args(), FR, {"max_refusals": "3"}))
    other = SimpleNamespace(corpus=SimpleNamespace(version="frames-bm25-v2-zzz"))
    assert "corpus" in smoke.check_frozen(path, "cglc", smoke.settings_of(args(), other, {}))
    forced, prompted = smoke.settings_of(args(arm="forced"), FR, {}), smoke.settings_of(args(arm="prompted"), FR, {})
    assert forced["arm_prompt"] == "" and prompted["arm_prompt"]


def test_freezing_one_arm_keeps_the_others(tmp_path):
    path = tmp_path / "frozen.json"
    smoke.freeze(path, "cglc", smoke.settings_of(args(), FR, {}), "d")
    smoke.freeze(path, "forced", smoke.settings_of(args(arm="forced"), FR, {}), "d")
    assert set(json.loads(path.read_text())["arms"]) == {"cglc", "forced"}


# --------------------------------------------------------------- contract-only mode, with a fake model
class Writer:
    model, name, calls_made, rate_limited = "fake", "k", 0, 0

    def chat(self, messages, tools=None, salt="0", use_cache=True, extra=None):
        good = {"items": [{"text": "Who performs Almost Made Ya?", "kind": "evidence", "depends_on": []},
                          {"text": "Which label is #1 signed to?", "kind": "evidence", "depends_on": [1]}],
                "answer_form": "a label"}
        bad = {"items": [{"text": "Who is Barack Obama?", "kind": "evidence", "depends_on": []}], "answer_form": "x"}
        reply = bad if "44th" in messages[1]["content"] else good
        return Reply({"role": "assistant", "content": "", "tool_calls": [F.call("write_contract", **reply)]}, "stop",
                     {"prompt_tokens": 5, "completion_tokens": 2}, False, 0.0)


def test_contract_only_mode_writes_one_line_per_question_and_never_starts_a_worker(tmp_path, monkeypatch, capsys):
    class Keys:
        model, clients, concurrency = "fake", {"k": Writer()}, {"k": 2}

    monkeypatch.setattr(smoke, "connect_models", lambda a, log=print: [Keys])
    monkeypatch.setattr(smoke, "run_worker", lambda *a, **k: pytest.fail("a worker ran"))
    ps = [(Task("t1", Q), Gold("t1", 2, "Derrty Entertainment", (), (), ({"question": TEXTS[0], "answer": "x"},
                                                                      {"question": TEXTS[1], "answer": "y"}))),
          (Task("t2", "Who is the 44th president?"), Gold("t2", 2, "z", (), (), ()))]
    a = SimpleNamespace(out_dir=str(tmp_path), salt="0", rpm=30, concurrency=2, global_rpm=None, max_tokens=8192,
                        cache_dir=str(tmp_path / "cache"), env_file=None, model=None)
    smoke.contracts_only(a, ps, {"salt": "0"}, None)
    lines = [json.loads(line) for f in tmp_path.rglob("contracts_*.jsonl") for line in f.read_text(encoding="utf-8").splitlines()]
    by = {r["task"]: r for r in lines}
    assert by["t1"]["source"] == "extracted" and len(by["t1"]["items"]) == 2 and by["t1"]["reference"] == TEXTS
    assert by["t2"]["source"] == "fallback" and by["t2"]["refused_replies"] and by["t2"]["calls"] == 2
    out = capsys.readouterr().out
    assert "Which label is #1 signed to?" in out and "benchmark: Almost Made Ya >> performer" in out
    assert "1 fell back to one item" in out
    assert not list(tmp_path.glob("*.jsonl"))                 # nothing that looks like a run trace


# --------------------------------------------------------------- the whole script, with a fake model
class Stateless:
    """Searches the question once, then answers 'X'. Judge calls get an empty report (the judge-failed path)."""
    model, name, calls_made, rate_limited, max_tokens = "fake-model", "p1", 0, 0, 8192

    def chat(self, messages, tools=None, salt="0", use_cache=True, extra=None):
        names = {t["function"]["name"] for t in tools or []}
        usage = {"prompt_tokens": 10, "completion_tokens": 5}
        if "write_contract" in names:
            call = F.call("write_contract", items=[{"text": "Which thing does the question ask for?",
                                                    "kind": "evidence", "depends_on": []}], answer_form="a name")
        elif "report_checkpoint" in names:
            call = None
        elif "search" in names and not any(m["role"] == "tool" for m in messages):
            call = F.call("search", query=messages[1]["content"])
        else:
            call = F.call("submit_answer", answer="X")
        msg = {"role": "assistant", "content": "", "tool_calls": [call] if call else []}
        return Reply(msg, "stop", usage, False, 0.0)


def fake_keys(monkeypatch):
    class Keys:
        model, clients, concurrency = "fake-model", {"p1": Stateless()}, {"p1": 2}

    monkeypatch.setattr(smoke, "connect_models", lambda a, log=print: [Keys])


def run_main(monkeypatch, tmp_path, *argv):
    monkeypatch.setattr(sys, "argv", ["03_smoke_test.py", "--out-dir", str(tmp_path / "runs"), "--cache-dir",
                                      str(tmp_path / "cache"), *argv])
    smoke.main()


def trace_files(tmp_path):
    return sorted((tmp_path / "runs").glob("*.jsonl"))


PILOT = Path(__file__).resolve().parent.parent / "data" / "musique_dev_100.jsonl"


@pytest.mark.skipif(not PILOT.exists(), reason="pilot data not present")
def test_every_arm_runs_end_to_end_on_pilot_questions_and_the_analysis_reads_the_traces(tmp_path, monkeypatch, capsys):
    fake_keys(monkeypatch)
    runs = [("base", []), ("forced", []), ("prompted", []), ("closed", []), ("cglc", []),
            ("cglc", ["--contract", "benchmark-missing"]), ("cglc", ["--contract", "benchmark-extra"]),
            ("cglc", ["--contract", "benchmark-vague"]), ("cglc", ["--contract", "extract"]),
            ("cglc", ["--cglc-opt", "max_refusals=2"])]
    for arm, extra in runs:
        run_main(monkeypatch, tmp_path, "--data", str(PILOT), "--n", "4", "--arm", arm, "--max-steps", "6", *extra)
        import time as _t
        _t.sleep(1.1)                                  # trace names carry the second they were made
    files = trace_files(tmp_path)
    assert len(files) == len(runs)
    for f in files:
        events = [json.loads(line) for line in f.read_text(encoding="utf-8").splitlines()]
        assert sum(e["kind"] == "run_end" for e in events) == 4 and not any(e.get("outcome") == "error" for e in events)
    sources = {json.loads(line)["contract"]["source"] for f in files for line in f.read_text(encoding="utf-8").splitlines()
               if '"cglc_start"' in line}
    assert sources == {"benchmark", "benchmark-missing", "benchmark-extra", "benchmark-vague", "extracted"}
    capsys.readouterr()

    spec_a = importlib.util.spec_from_file_location("analyze04", Path(__file__).resolve().parent.parent / "04_analyze.py")
    analyze = importlib.util.module_from_spec(spec_a)
    spec_a.loader.exec_module(analyze)
    by_arm = {json.loads(f.read_text(encoding="utf-8").splitlines()[0])["arm"]: f for f in files}
    monkeypatch.setattr(sys, "argv", ["04_analyze.py", "--data", str(PILOT), "--diagnose", "--failures", "3", "--trace",
                                      *(str(by_arm[a]) for a in ("forced", "prompted", "closed", "base", "cglc"))])
    analyze.main()
    out = capsys.readouterr().out
    assert "PAIRED COMPARISON against forced" in out and "REFUSED" not in out
    assert "prompted cap 6" in out and "closed cap 6" in out


# --------------------------------------------------------------- FRAMES wiring on a tiny corpus
@pytest.fixture
def tiny_frames(tmp_path, monkeypatch):
    import frames as fr_mod
    from search import Corpus
    from task import Hit, save_jsonl
    chunks = [Hit(i, f"Doc{d} › Part", f"The Danube flows through place{d} and region{d} number {i}", 0.0, d)
              for i, d in enumerate([0, 0, 1, 1, 2, 2, 3, 3])]
    fr = fr_mod.Frames(Corpus(chunks, tokenizer="v2", name="tiny"), [], {})
    monkeypatch.setattr(smoke.frames, "build", lambda d: fr)
    dev = tmp_path / "frames" / "frames_dev_100.jsonl"
    dev.parent.mkdir()
    pairs = [(Task(f"f{i}", f"Where does the Danube flow in region{i}?"), Gold(f"f{i}", 3, "Black Sea", (), (0, 1, 2), (), ()))
             for i in range(3)]
    save_jsonl(dev, pairs)
    save_jsonl(dev.with_name("frames_test.jsonl"), pairs)
    fake_keys(monkeypatch)
    return tmp_path / "frames"


def test_hidden_gold_articles_never_appear_in_the_worker_searches(tiny_frames, tmp_path, monkeypatch):
    run_main(monkeypatch, tmp_path, "--corpus", str(tiny_frames), "--n", "3", "--arm", "base", "--hide-gold", "1")
    (trace,) = trace_files(tmp_path)
    assert "-hide1_" in trace.name
    events = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
    assert all("+hide1" in e["search"] for e in events if e["kind"] == "run_start")
    hidden = {f"f{i}": smoke.hidden_docs(Gold(f"f{i}", 3, "a", (), (0, 1, 2), ()), 1) for i in range(3)}
    seen = [(e["task"], h["doc"]) for e in events if e["kind"] == "search" for h in e["hits"]]
    assert seen and not any(doc in hidden[task] for task, doc in seen)


def test_the_test_set_is_refused_until_the_dev_settings_are_frozen_and_then_only_with_the_same_settings(
        tiny_frames, tmp_path, monkeypatch):
    base = ["--corpus", str(tiny_frames), "--n", "3", "--arm", "forced", "--max-steps", "6"]
    test_data = ["--data", str(tiny_frames / "frames_test.jsonl")]
    with pytest.raises(SystemExit, match="freeze"):
        run_main(monkeypatch, tmp_path, *base, *test_data)
    with pytest.raises(SystemExit, match="dev set"):
        run_main(monkeypatch, tmp_path, *base, *test_data, "--freeze")
    run_main(monkeypatch, tmp_path, *base, "--freeze")
    assert (tiny_frames / "frozen.json").exists()
    with pytest.raises(SystemExit, match="no frozen settings"):     # the cap is part of the arm's key
        run_main(monkeypatch, tmp_path, *[x if x != "6" else "7" for x in base], *test_data)
    import time as _t
    _t.sleep(1.1)
    run_main(monkeypatch, tmp_path, *base, *test_data)                    # same settings: allowed
    assert len(trace_files(tmp_path)) == 2


def test_the_cglc_arms_need_a_model_made_contract_on_frames(tiny_frames, tmp_path, monkeypatch):
    with pytest.raises(SystemExit, match="extract"):
        run_main(monkeypatch, tmp_path, "--corpus", str(tiny_frames), "--arm", "cglc")
    with pytest.raises(SystemExit, match="FRAMES"):
        run_main(monkeypatch, tmp_path, "--arm", "base", "--hide-gold", "1")
