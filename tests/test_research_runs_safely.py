"""Dec 1, 2026 daily review: four research tests started at once ran out of memory (two were stopped before
writing anything), and the reward-equal-risk form of an own design was refused as "same rules" because the duplicate
check looked at the entry only."""
import subprocess, sys, textwrap, time

from engine import rules as R
from engine import research as RS


def _spec(**kw):
    import copy, json, pathlib
    base = json.loads((pathlib.Path(RS.__file__).parent / "research_own.json").read_text())[0]
    sp = copy.deepcopy(base)
    sp.update(kw)
    return sp


def test_a_different_stop_and_target_is_a_different_idea():
    a = _spec()
    b = _spec(id=a["id"] + "_RR", stop={"atr": 1.0}, target={"atr": 1.0})
    assert R.validate(b) == []
    assert R.signature(a) != R.signature(b)
    assert RS.check_new(b, {a["id"]: {"spec": a, "signature": R.signature(a), "label": a["label"]}}) == []


def test_the_same_whole_trade_under_another_name_is_still_refused():
    a = _spec()
    b = _spec(id=a["id"] + "_COPY", conditions=list(reversed(a["conditions"])))   # same rules, other order
    assert R.signature(a) == R.signature(b)
    assert RS.check_new(b, {a["id"]: {"spec": a, "signature": R.signature(a), "label": a["label"]}})[0].startswith("same rules")


def test_a_market_condition_only_variant_is_a_different_idea():
    assert R.signature(_spec()) != R.signature(_spec(market_conditions=["bull_calm"]))


def test_research_tests_started_together_run_one_after_another(tmp_path, monkeypatch):
    lock = tmp_path / "r.lock"
    code = textwrap.dedent(f"""
        import time, pathlib
        from engine import research as RS
        RS.RESEARCH_LOCK = pathlib.Path({str(lock)!r})
        f = RS._one_at_a_time(log=lambda m: None)
        t = time.time(); time.sleep(1.0); print(t, time.time(), flush=True)
    """)
    ps = [subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True) for _ in range(2)]
    spans = sorted(tuple(map(float, p.communicate(timeout=60)[0].split())) for p in ps)
    assert spans[1][0] >= spans[0][1] - 0.05       # the second started only after the first ended
