"""Dec 1, 2026 (the owner: keep every result forever and use all of it every day): learning/stats, the month-by-month
record of every graded setup and real trade that the daily review learns from, grew by about 20 KB a month and would
have passed the 256 KB a document may hold within a year. Old whole years now fold into one cell each (every count
and sum kept), and the maps are stored compressed; every reader sees the same totals."""
import datetime as dt
import json
import pathlib
import random

from engine import learnlog as LL
from engine import portfolio as PF
from engine import storage as ST

NOW = dt.datetime(2036, 12, 1, 15, 0)


def _cell(rng, y=2030, mo=6):
    """A strategy's month as the daily review records it: small counts, returns to 5 places, the weeks it fired in."""
    n = rng.randint(1, 30)
    w = rng.randint(0, n)
    weeks = sorted({dt.date(y, mo, d).isocalendar()[1] for d in rng.sample(range(1, 29), 3)})
    return {"shadow_n": n, "shadow_wins": w, "shadow_ret": round(rng.uniform(-0.2, 0.5), 5), "live_n": rng.randint(0, 3),
            "live_wins": rng.randint(0, 2), "live_ret": round(rng.uniform(-0.05, 0.1), 5), "stress_n": n // 2,
            "stress_wins": w // 2, "calm_n": n - n // 2, "calm_wins": w - w // 2,
            "exits": {"target": rng.randint(0, n), "signal": rng.randint(0, n)},
            "wk": {f"{y}-W{k:02d}": rng.randint(1, 5) for k in weeks},
            "cond": {c: {"n": rng.randint(0, 9), "wins": rng.randint(0, 5), "ret": round(rng.uniform(-0.1, 0.2), 5),
                         "live_n": 0, "live_wins": 0, "live_ret": 0.0} for c in rng.sample(["bull_calm", "bull_stress", "bear_calm", "bear_stress"], 2)}}


def _tree(years=10, strategies=30, seed=1, start=2027):
    rng = random.Random(seed)
    out = {}
    for y in range(start, start + years):
        for mo in range(1, 13):
            out[f"{y}-{mo:02d}"] = {f"S{i:02d}": _cell(rng, y, mo) for i in range(strategies)}
    return out


def test_old_years_fold_into_one_cell_each_and_nothing_is_lost():
    months = _tree()
    folded = LL.fold_years(months, NOW)
    assert sorted(k for k in folded if k.endswith("-Y")) == [f"{y}-Y" for y in range(2031, 2036)]   # 5 years apart, the
    assert sum(1 for k in folded if not k.endswith("-Y")) == 12 and "2036-01" in folded            # last 12 months monthly
    before, after = LL.summary(months, NOW), LL.summary(folded, NOW, {f"S{i:02d}": "2027-01" for i in range(30)})
    for st in before:
        for k in ("all_n", "all_wins", "live_n", "live_wins", "stress_n", "calm_n"):
            assert before[st][k] == after[st][k], (st, k)
        assert abs((before[st]["all_avg_ret"] or 0) - (after[st]["all_avg_ret"] or 0)) < 1e-6
        assert after[st]["first_month"] == before[st]["first_month"] == "2027-01"
    n1, w1 = LL.weighted_record(months, "S01", NOW)
    n2, w2 = LL.weighted_record(folded, "S01", NOW)
    assert abs(n1 - n2) / n1 < 0.15 and abs(w1 - w2) / max(w1, 1) < 0.15      # older years weigh little either way
    assert LL.fold_years(folded, NOW) == folded                                 # folding twice changes nothing


def test_the_record_stays_far_under_a_documents_limit_for_decades(tmp_path):
    now = dt.datetime(2046, 12, 1, 15, 0)        # twenty years of 30 strategies, each with a cell in every map, every month
    doc = {"id": "stats", "months": LL.fold_years(_tree(years=20), now), "grade_months": {}, "watch_months": {}, "tier_months": {}}
    doc["grade_months"] = {m: {"aplus": c, "topup": c} for m, c in doc["months"].items()}
    doc["watch_months"] = dict(doc["months"])
    raw = ST.doc_bytes(doc)
    packed = LL.pack_stats(doc)
    assert raw > 256_000 and ST.doc_bytes(packed) < 130_000, (raw, ST.doc_bytes(packed))   # bounded by strategies, not years
    p = tmp_path / "learning"
    p.mkdir()
    (p / "stats.json").write_text(json.dumps({"id": "stats", "data": packed, "version": 4}))
    back = PF.load_collection(tmp_path, "learning")["stats"]
    assert back["version"] == 4 and back["doc"]["months"] == doc["months"] and back["doc"]["grade_months"] == doc["grade_months"]
    assert "packed_z" not in back["doc"]


def test_the_daily_review_saves_the_record_packed_and_reads_it_back_whole():
    src = (pathlib.Path(__file__).resolve().parents[1] / "engine" / "calibrate.py").read_text()
    assert '(("stats", LL.pack_stats(stats)), ("portfolio", port))' in src
    assert "months, gm, wm, tm = (fold_years(t, now) for t in (months, gm, wm, tm))" in \
        (pathlib.Path(__file__).resolve().parents[1] / "engine" / "learnlog.py").read_text()
    gm = {"2027-Y": {"aplus": {"S01": _cell(random.Random(2))}}, "2036-11": {"aplus": {"S01": _cell(random.Random(3))}}}
    gs = LL.grade_summary(gm, {}, NOW)                                          # folded keys are read like months
    assert gs


def test_the_daily_record_folds_as_it_goes_and_keeps_each_strategys_first_month():
    prev = {"months": _tree(years=3, strategies=5, start=2027), "first_months": {"S00": "2026-11"}}
    doc = LL.stats_doc(prev, [], [], [], False, dt.datetime(2030, 2, 1, 15, 0))
    assert sorted(k for k in doc["months"] if k.endswith("-Y")) == ["2027-Y", "2028-Y"] and "2029-03" in doc["months"]
    assert doc["first_months"]["S00"] == "2026-11" and doc["summary"]["S00"]["first_month"] == "2026-11"
    assert doc["summary"]["S01"]["first_month"] == "2027-01"
