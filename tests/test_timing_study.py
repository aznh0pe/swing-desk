"""23/5 trading: the sessions the feed keeps and the timing study the daily review runs on them.

The owner, Dec 4, 2026: "make sure to monitor, track, and record how this performs because you need to make sure to
learn if you need to calibrate any of the strategies based on timing of entries and exits to whichever is most
optimal ... provide daily updates during the summary piece of what you're learning and finding so far".
  - the feed sums every ticker's bars into the night, pre-market, regular and after-hours sessions of each trade date,
    dated the way the tape dates them (pipeline/fetch_data.py);
  - the study grades every sent setup as sent and with other timings on the same prices; "as sent" is the review's
    own paper result exactly (engine/sessions.py, calibrate.shadow_outcome);
  - a timing is proposed only by the written rule, and the lines for the owner say what was found and what is planned.
"""
import datetime as dt
import pathlib
import sys

import numpy as np
import pandas as pd

from engine import calendar as cal
from engine import calibrate as CB
from engine import sessions as SS

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))
import fetch_data as F  # noqa: E402


# ----------------------------------------------------------------------------- the feed's sessions
def _bars(rows):
    return pd.DataFrame([{"date": pd.Timestamp(ts), "ticker": tk, "open": o, "high": h, "low": lo, "close": c, "volume": v}
                         for ts, tk, o, h, lo, c, v in rows])


def test_bars_are_dated_and_split_into_sessions_the_way_the_tape_dates_them():
    b = _bars([
        ("2026-12-06 21:00", "AAA", 10.0, 10.2, 9.9, 10.1, 100),   # Sunday 9 PM: Monday's night session
        ("2026-12-06 23:30", "AAA", 10.1, 10.3, 10.0, 10.2, 50),
        ("2026-12-07 03:30", "AAA", 10.2, 10.2, 9.7, 9.8, 70),     # 3:30 AM Monday: still the night session
        ("2026-12-07 04:00", "AAA", 9.8, 9.9, 9.6, 9.7, 40),       # pre-market
        ("2026-12-07 09:00", "AAA", 9.7, 9.8, 9.5, 9.6, 60),
        ("2026-12-07 09:30", "AAA", 9.6, 10.5, 9.4, 10.4, 900),    # regular session
        ("2026-12-07 15:30", "AAA", 10.4, 10.6, 10.3, 10.5, 800),
        ("2026-12-07 16:00", "AAA", 10.5, 10.7, 10.5, 10.6, 30),   # after hours
        ("2026-12-07 20:00", "AAA", 10.6, 10.6, 10.6, 10.6, 5),    # the 8-9 PM pause: no session
        ("2026-12-07 21:00", "AAA", 10.6, 10.8, 10.6, 10.7, 20),   # Monday 9 PM: Tuesday's night session
        ("2026-12-11 21:00", "AAA", 11.0, 11.0, 11.0, 11.0, 5),    # Friday 9 PM: no night session on a weekend
    ])
    s = F.summarize_sessions(b)
    got = {(str(r.date.date()), r.session): (r.open, r.high, r.low, r.close, r.volume, r.bars) for r in s.itertuples()}
    assert got[("2026-12-07", "night")] == (10.0, np.float32(10.3), np.float32(9.7), np.float32(9.8), 220, 3)
    assert got[("2026-12-07", "pre")][4:] == (100, 2) and got[("2026-12-07", "pre")][3] == np.float32(9.6)
    assert got[("2026-12-07", "regular")][:4] == (np.float32(9.6), np.float32(10.6), np.float32(9.4), np.float32(10.5))
    assert got[("2026-12-07", "post")][4:] == (30, 1)
    assert got[("2026-12-08", "night")][4:] == (20, 1)
    assert not any(d in ("2026-12-12", "2026-12-14") for d, _ in got)          # Friday night: nothing
    assert len(s) == 5


def test_a_half_day_ends_the_regular_session_at_1_pm_and_a_holiday_has_no_night_before_it():
    half = next(d for d in sorted(cal.EARLY_CLOSES) if d >= "2026-11-01")
    day = pd.Timestamp(half)
    b = _bars([(day + pd.Timedelta(hours=12, minutes=30), "BBB", 5, 5, 5, 5, 1),
               (day + pd.Timedelta(hours=13), "BBB", 5, 5, 5, 5, 1)])
    s = F.summarize_sessions(b)
    assert sorted(s["session"]) == ["post", "regular"]
    # the evening before a market holiday has no night session (the market reopens at 9 PM on the holiday)
    hol = next(d for d in pd.date_range("2026-12-20", "2027-01-10") if d.weekday() < 5 and not cal.is_trading_day(d.date()))
    eve = hol - pd.Timedelta(days=1)
    s2 = F.summarize_sessions(_bars([(eve + pd.Timedelta(hours=21), "BBB", 5, 5, 5, 5, 1),
                                     (hol + pd.Timedelta(hours=21), "BBB", 5, 5, 5, 5, 1)]))
    nxt = cal.next_trading_day(hol.date())
    assert [(str(r.date.date()), r.session) for r in s2.itertuples()] == ([(str(nxt), "night")] if (nxt - hol.date()).days == 1 else [])


def test_a_fuller_capture_replaces_a_partial_one_and_never_the_other_way(tmp_path):
    full = F.summarize_sessions(_bars([("2026-12-07 04:00", "AAA", 9.8, 9.9, 9.6, 9.7, 40),
                                       ("2026-12-07 09:00", "AAA", 9.7, 9.8, 9.5, 9.6, 60)]))
    part = F.summarize_sessions(_bars([("2026-12-07 04:00", "AAA", 9.8, 9.9, 9.6, 9.7, 40)]))
    assert F.merge_sessions(full, part)["bars"].tolist() == [2]
    assert F.merge_sessions(part, full)["bars"].tolist() == [2]
    months = F.write_sessions(tmp_path, full)
    F.write_sessions(tmp_path, part)
    back = pd.read_parquet(tmp_path / "sessions" / "sessions_2026-12.parquet")
    assert months == ["2026-12"] and back["bars"].tolist() == [2]


def test_the_feed_sums_the_sessions_after_the_days_final_bars_and_never_before_the_scans_need_their_data(tmp_path):
    ET = F.ET
    mon = dt.date(2026, 12, 7)
    meta = {"daily_final_for": str(mon), "sessions_for": "2026-12-04"}
    assert F.sessions_due(dt.datetime(2026, 12, 7, 16, 25, tzinfo=ET), meta)
    assert not F.sessions_due(dt.datetime(2026, 12, 7, 16, 5, tzinfo=ET), meta)              # before close + 20 min
    assert not F.sessions_due(dt.datetime(2026, 12, 7, 16, 25, tzinfo=ET), {**meta, "daily_final_for": "2026-12-04"})
    assert not F.sessions_due(dt.datetime(2026, 12, 7, 7, 0, tzinfo=ET), meta)               # pre-market: never
    assert not F.sessions_due(dt.datetime(2026, 12, 7, 11, 0, tzinfo=ET), meta)              # in the session: never
    assert not F.sessions_due(dt.datetime(2026, 12, 7, 16, 25, tzinfo=ET), {**meta, "sessions_for": str(mon)})
    assert F.sessions_due(dt.datetime(2026, 12, 6, 12, 0, tzinfo=ET), {})                    # Sunday: catch up
    assert not F.sessions_due(dt.datetime(2026, 12, 6, 12, 0, tzinfo=ET), {"sessions_for": "2026-12-04"})
    # in the driver: not in the pass that publishes the final bars, in the next one
    (tmp_path / "history_2023_now.parquet").write_bytes(b"x")
    (tmp_path / "daily.csv.gz").write_bytes(b"x")
    m0 = {"history_asof": "2026-12-05T08:30:00-05:00", "earnings_asof": "2026-12-07T16:15", "sessions_for": "2026-12-04"}
    assert "sessions" not in F.plan_auto(dt.datetime(2026, 12, 7, 16, 25, tzinfo=ET), m0, tmp_path)
    assert F.plan_auto(dt.datetime(2026, 12, 7, 16, 35, tzinfo=ET), {**m0, "daily_final_for": str(mon)}, tmp_path) == ["sessions"]
    assert "sessions" not in F.plan_auto(dt.datetime(2026, 12, 7, 7, 0, tzinfo=ET), {**m0, "daily_final_for": "2026-12-04"}, tmp_path)


# ----------------------------------------------------------------------------- the timing study
def _ind(n=60, seed=7, tickers=("AAA", "BBB", "CCC")):
    rng = np.random.default_rng(seed)
    idx = pd.DatetimeIndex([d for d in pd.bdate_range("2026-09-01", periods=n + 10) if cal.is_trading_day(d.date())][:n])
    out = {k: {} for k in ("open", "high", "low", "close")}
    for t in tickers:
        c = 50 * np.exp(np.cumsum(rng.normal(0, 0.02, n)))
        o = c * np.exp(rng.normal(0, 0.01, n))
        h = np.maximum(o, c) * (1 + rng.uniform(0, 0.02, n))
        lo = np.minimum(o, c) * (1 - rng.uniform(0, 0.02, n))
        for k, v in zip(("open", "high", "low", "close"), (o, h, lo, c)):
            out[k][t] = v
    ind = {k: pd.DataFrame(v, index=idx) for k, v in out.items()}
    ind["sma5"] = ind["close"].rolling(5, min_periods=1).mean()
    ind["sma10"] = ind["close"].rolling(10, min_periods=1).mean()
    ind["max7c"] = ind["close"].rolling(7, min_periods=1).max()
    ind["rsi2"] = pd.DataFrame(rng.uniform(0, 100, (n, len(tickers))), index=idx, columns=list(tickers))
    ind["atr10"] = (ind["high"] - ind["low"]).rolling(10, min_periods=1).mean()
    return ind


def _alerts(ind, k=120, seed=3):
    rng = np.random.default_rng(seed)
    idx, out = ind["close"].index, []
    for i in range(k):
        tk = ["AAA", "BBB", "CCC"][i % 3]
        d = int(rng.integers(1, len(idx) - 2))
        c = float(ind["close"][tk].iloc[d - 1])
        px = c * (1 - rng.uniform(0.0, 0.03))
        out.append({"id": f"a{i}", "type": "entry", "ticker": tk, "valid_for": idx[d].date().isoformat(), "entry": px,
                    "stop": px * (1 - rng.uniform(0.02, 0.06)), "target": px * (1 + rng.uniform(0.02, 0.08)),
                    "hold_max_days": int(rng.integers(3, 8)), "dyn_exit": ["none", "sma5", "rsi2_70", "high7"][i % 4],
                    "entry_kind": "close" if i % 7 == 0 else None, "valid_days": 1 + (i % 2),
                    "topup_note": "weekly top-up" if i % 5 == 0 else None})
    return out


def test_as_sent_is_the_reviews_own_paper_result_exactly():
    ind = _ind()
    for a in _alerts(ind):
        sh, me = CB.shadow_outcome(a, ind), SS.timed(a, ind, {}, "regular", "regular")
        assert sh["status"] == me["status"], a["id"]
        for k in ("fill", "exit", "reason", "held"):
            if k in sh:
                assert sh[k] == me[k] or (isinstance(sh[k], float) and abs(sh[k] - me[k]) < 1e-12), (a["id"], k, sh[k], me[k])


def _one_setup():
    ind = _ind(n=20, tickers=("AAA",))
    idx = ind["close"].index
    for k in ("open", "high", "low", "close"):
        ind[k].iloc[:, 0] = 100.0
    ind["high"].iloc[:, 0], ind["low"].iloc[:, 0] = 101.0, 99.0
    ind["sma5"].iloc[:, 0] = ind["sma10"].iloc[:, 0] = ind["max7c"].iloc[:, 0] = 1000.0
    ind["rsi2"].iloc[:, 0] = 50.0
    a = {"id": "s1", "type": "entry", "ticker": "AAA", "valid_for": idx[5].date().isoformat(), "entry": 98.0,
         "stop": 95.0, "target": 104.0, "hold_max_days": 4, "dyn_exit": "none"}
    return ind, idx, a


def test_a_limit_that_trades_only_overnight_fills_there_when_buys_work_outside_regular_hours():
    ind, idx, a = _one_setup()
    assert SS.timed(a, ind, {}, "regular", "regular")["status"] == "unfilled"      # the day's low 99 never reaches 98
    seg = {("AAA", idx[5].date(), "night"): (99.0, 99.5, 97.0, 98.5, 1000)}
    r = SS.timed(a, ind, seg, "extended", "regular")
    assert (r["status"], r["fill_seg"], r["fill"]) == ("closed", "night", 98.0) and r["reason"] == "time"
    seg2 = {("AAA", idx[5].date(), "pre"): (97.0, 97.5, 96.5, 97.2, 500)}            # opened under the limit
    assert SS.timed(a, ind, seg2, "extended", "regular")["fill"] == 97.0


def test_a_target_reached_after_hours_exits_earlier_and_a_night_dip_through_the_stop_is_counted():
    ind, idx, a = _one_setup()
    ind["low"].iloc[5, 0] = 97.5                                                    # fills in the regular session
    base = SS.timed(a, ind, {}, "regular", "regular")
    assert (base["status"], base["reason"], base["exit"]) == ("closed", "time", 100.0)
    seg = {("AAA", idx[5].date(), "post"): (100.0, 104.5, 100.0, 104.2, 300)}
    t = SS.timed(a, ind, seg, "regular", "targets")
    assert (t["reason"], t["exit"], t["exit_day"]) == ("target_post", 104.0, idx[5].date().isoformat())
    # a night dip under the stop that is bought back by the open: stops working at night sell it, as sent does not
    seg2 = {("AAA", idx[6].date(), "night"): (100.0, 100.0, 94.0, 99.8, 200)}
    both = SS.timed(a, ind, seg2, "regular", "both")
    assert (both["reason"], both["exit"]) == ("stop_night", 95.0)
    assert SS.timed(a, ind, seg2, "regular", "targets")["reason"] == "time"         # stops in regular hours only


def _row(i, d, g, as_sent, other):
    v = {k: ["closed", 100.0, 100 * (1 + as_sent), as_sent, "regular", "time"] for k in SS.VARIANTS}
    for k in SS.VARIANTS[1:]:
        v[k] = ["closed", 100.0, 100 * (1 + other), other, "regular", "time"]
    return {"id": f"r{i}", "d": d, "tk": "AAA", "g": g, "v": v}


def test_a_timing_is_proposed_only_by_the_written_rule():
    days = [d.date().isoformat() for d in pd.bdate_range("2026-12-07", periods=30)]
    # as sent wins 60%; the others win 70% at a higher return, in both halves
    rows = [_row(i, days[i % 30], "aplus", 0.01 if i % 10 < 6 else -0.01, 0.012 if i % 10 < 7 else -0.01) for i in range(40)]
    s = SS.summarize(rows, "2026-12-07")
    v = SS.verdict(s, 25)
    assert v["propose"] in SS.VARIANTS[1:] and "in both halves since Dec 7" in v["why"]
    assert SS.verdict(s, 12)["propose"] is None and "20 sessions" in SS.verdict(s, 12)["needed"]   # too early
    few = SS.summarize(rows[:20], "2026-12-07")
    assert SS.verdict(few, 25)["propose"] is None                                    # 20 graded setups: too few
    worse = [_row(i, days[i % 30], "aplus", 0.01 if i % 10 < 7 else -0.01, 0.012 if i % 10 < 6 else -0.01) for i in range(40)]
    assert SS.verdict(SS.summarize(worse, "2026-12-07"), 25)["propose"] is None     # more profit, lower win rate: no


def test_the_daily_reading_is_kept_for_good_and_says_what_was_found_and_what_is_planned():
    ind = _ind()
    idx = ind["close"].index
    alerts = _alerts(ind, k=30)
    seg_rows = []
    for t in ("AAA", "BBB", "CCC"):
        for d in idx:
            for s in ("pre", "post"):
                c = float(ind["close"][t].loc[d])
                seg_rows.append({"date": d, "ticker": t, "session": s, "open": c, "high": c * 1.005, "low": c * 0.995,
                                 "close": c, "volume": 1000 if s == "pre" else 500, "bars": 10})
    df = pd.DataFrame(seg_rows)
    now = dt.datetime.combine(idx[-1].date(), dt.time(15, 30), tzinfo=cal.PT)
    doc = SS.study(alerts, ind, df, None, now, start="2026-12-07")
    assert doc["setups"] and set(next(iter(doc["setups"].values()))["v"]) == set(SS.VARIANTS)
    day = doc["days"][idx[-1].date().isoformat()]
    assert day["traded"] == {"night": 0, "pre": 3, "post": 3} and "volume_share" not in day
    ln = doc["lines"]
    assert ln[0].startswith("Before the night session (it opens Sun Dec 6, 9 PM ET):")
    assert any(x.startswith("Before Dec 7 (no night session yet): as sent") for x in ln)
    assert ln[-1].startswith("No timing change planned yet: 30 graded setups and 20 sessions since Dec 7 are needed")
    # a later reading keeps what an earlier one graded, and folds setups older than 180 days into monthly tallies
    later = SS.study([], ind, df, doc, now + dt.timedelta(days=400), start="2026-12-07")
    assert later["setups"] == {} and sum(m["as_sent"]["graded"] for m in later["months"].values()) == \
        sum(1 for r in doc["setups"].values() if r["v"]["as_sent"][0] == "closed")


# ----------------------------------------------------------------------------- the owner's evening summary
def _jw(st, coll, did, **fields):
    import json
    p = pathlib.Path(st) / coll
    p.mkdir(parents=True, exist_ok=True)
    (p / f"{did}.json").write_text(json.dumps({"id": did, "data": {"id": did, **fields}, "version": 1}))


def test_the_evening_summary_carries_the_days_23_5_reading_and_flags_a_review_without_one(tmp_path):
    from engine import attention as A
    mon = dt.datetime(2026, 12, 7, 18, 13, tzinfo=cal.PT)
    st = tmp_path / "st"
    lines = ["Night session 1 (Mon Dec 7): 1,412 of our 2,173 stocks and ETFs traded at night (in a median 5 of its 14 "
             "half-hours); 1,980 traded in the pre-market (in a median 6 of its 11 half-hours) and 1,204 after hours on Fri Dec 4 "
             "(after 4:30 PM).",
             "No timing change planned yet: 30 graded setups and 20 sessions since Dec 7 are needed; 0 and 1 so far."]
    _jw(st, "journal", "2026-12-07-1514", date="2026-12-07", started_at="2026-12-07T15:14:00-08:00",
        overnight_watch={"line": "older reading", "timing": {"lines": lines}})
    d = A.collect(st, mon)
    assert d["watch_23_5"] == lines
    md = d["summary_md"]
    assert "**23/5 trading watch** (what the night session is teaching about when to buy and sell)\n- Night session 1" in md
    assert md.rstrip().endswith("0 and 1 so far.")
    # a review after the launch that wrote no reading is a problem for Claude to fix, said in the summary
    st2 = tmp_path / "st2"
    _jw(st2, "journal", "2026-12-07-1514", date="2026-12-07", started_at="2026-12-07T15:14:00-08:00", overnight_watch={})
    d2 = A.collect(st2, mon)
    assert d2["watch_23_5"] == [] and any("no 23/5 timing reading" in x["text"] for x in d2["problems"])
    # before the launch an empty reading is not a problem
    st3 = tmp_path / "st3"
    _jw(st3, "journal", "2026-12-04-1514", date="2026-12-04", started_at="2026-12-04T15:14:00-08:00", overnight_watch={})
    d3 = A.collect(st3, dt.datetime(2026, 12, 4, 18, 13, tzinfo=cal.PT))
    assert not any("23/5" in x["text"] for x in d3["problems"])
    # a reading the review could not make ("Tell Claude in the Swing Desk chat") is a problem as well as a line
    st4 = tmp_path / "st4"
    bad = "23/5 timing study failed: KeyError('x') Tell Claude in the Swing Desk chat."
    _jw(st4, "journal", "2026-12-07-1514", date="2026-12-07", started_at="2026-12-07T15:14:00-08:00",
        overnight_watch={"timing": {"lines": [bad]}})
    d4 = A.collect(st4, mon)
    assert d4["watch_23_5"] == [bad] and any(x["text"] == bad for x in d4["problems"])


# ----------------------------------------------------------------------------- the record's storage (Dec 7, 2026)
def _tsetups(n, month, seed=0):
    out = {}
    for i in range(n):
        d = f"{month}-{(i % 20) + 1:02d}"
        out[f"{month}-s{i:03d}-{seed}"] = {"d": d, "tk": f"T{i % 37}", "g": "aplus" if i % 3 else "topup",
                                           "v": {k: ["closed", 100.0 + i, 101.5 + i / 7, round(0.015 - i / 1e4, 4), "regular", "target"]
                                                 for k in SS.VARIANTS}}
    return out


def _tsave(st, did, doc, version=1):
    import json
    p = pathlib.Path(st) / "learning"
    p.mkdir(parents=True, exist_ok=True)
    (p / f"{did}.json").write_text(json.dumps({"id": did, "data": doc, "version": version}, default=str))


def test_the_timing_record_is_kept_in_monthly_compressed_parts_and_reads_back_whole(tmp_path):
    """learning/timing was 183 KB after its first full reading (Dec 7): the setups now live in one compressed
    document per month and the reader merges them; only parts that changed are written, a part emptied by folding
    included, and nothing is written when a listed part is missing from the export."""
    import json
    from engine import portfolio as PF
    setups = {**_tsetups(300, "2026-11"), **_tsetups(150, "2026-12")}
    doc = {"start": "2026-12-07", "setups": setups, "months": {"2026-05": {"as_sent": {"graded": 3, "wins": 2, "ret_sum": 0.01}}},
           "days": {"2026-12-07": {"tickers": 1400, "night_tickers": 0}}, "summary": {"x": 1}, "verdict": {"propose": None},
           "sessions_since": 1, "lines": ["a line"]}
    whole = len(json.dumps(doc))
    head, parts, prob = SS.timing_writes(doc, None)
    assert prob == [] and set(parts) == {"timing_2026-11", "timing_2026-12"} and "setups" not in head
    assert head["parts"] == {"timing_2026-11": 300, "timing_2026-12": 150} and head["lines"] == ["a line"]
    assert all(len(json.dumps(p)) < whole / 4 for p in parts.values()) and len(json.dumps(head)) < 2_000
    st = tmp_path / "st"
    for did, d in list(parts.items()) + [("timing", head)]:
        _tsave(st, did, d)
    learning = PF.load_collection(st, "learning")
    merged = SS.merge_timing(learning)
    assert merged["setups"] == json.loads(json.dumps(setups)) and "parts" not in merged
    assert {k: v for k, v in merged.items() if k != "setups"} == {k: v for k, v in doc.items() if k != "setups"}
    # the same reading again: nothing but the head to write
    assert SS.timing_writes(merged, learning)[1] == {}
    # one December setup re-graded: only December is written
    regraded = json.loads(json.dumps(merged))
    sid = next(k for k in regraded["setups"] if k.startswith("2026-12"))
    regraded["setups"][sid]["v"]["as_sent"][3] = -0.02
    assert set(SS.timing_writes(regraded, learning)[1]) == {"timing_2026-12"}
    # November folded into the monthly tallies: November is written empty so no folded setup is read twice
    folded = {**merged, "setups": {k: v for k, v in merged["setups"].items() if not k.startswith("2026-11")}}
    h2, p2, _ = SS.timing_writes(folded, learning)
    assert set(p2) == {"timing_2026-11"} and p2["timing_2026-11"]["count"] == 0 and h2["parts"] == {"timing_2026-12": 150}
    _tsave(st, "timing_2026-11", p2["timing_2026-11"], 2)
    _tsave(st, "timing", h2, 2)
    assert set(SS.merge_timing(PF.load_collection(st, "learning"))["setups"]) == set(folded["setups"])
    # a part the head lists is missing from the export: nothing is written and the problem is said
    learning = PF.load_collection(st, "learning")
    learning.pop("timing_2026-12")
    h3, p3, prob3 = SS.timing_writes(folded, learning)
    assert p3 == {} and prob3 and "learning/timing_2026-12" in prob3[0] and "Tell Claude in the Swing Desk chat" in prob3[0]


def test_a_timing_record_saved_whole_before_the_split_reads_as_it_is_and_is_split_on_its_next_save(tmp_path):
    from engine import portfolio as PF
    setups = _tsetups(40, "2026-11")
    _tsave(tmp_path, "timing", {"id": "timing", "start": "2026-12-07", "setups": setups, "days": {}})
    learning = PF.load_collection(tmp_path, "learning")
    merged = SS.merge_timing(learning)
    assert len(merged["setups"]) == 40
    head, parts, prob = SS.timing_writes(merged, learning)
    assert prob == [] and set(parts) == {"timing_2026-11"} and "setups" not in head
    assert SS.merge_timing({}) is None


def test_the_daily_review_reads_and_saves_the_timing_record_through_its_parts():
    src = (ROOT / "engine" / "calibrate.py").read_text()
    assert "SS.study(alerts, ind, sdf, SS.merge_timing(state.get(\"learning\")), now, ext=timing_ext)" in src
    assert "SS.timing_writes(timing_doc, state.get(\"learning\"))" in src
    assert "((\"timing\", timing_doc),)" not in src                   # never the whole record as one document again
