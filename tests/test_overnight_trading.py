"""Overnight ("23/5") trading, live from Sunday Dec 6, 2026 at 9:00 PM ET on Nasdaq, NYSE Arca, Cboe EDGX, MEMX and 24X.

What it changes for the desk, and what each guard here pins down:
  1. Orders. Every tested fill, stop and target is a regular-session price and the pre-market check can only cancel
     an order that has not filled. Each email and the dashboard say once: regular hours only.
  2. Data. The consolidated tape's trade date rolls at 9:00 PM ET, so a source can carry a bar dated tomorrow before
     tomorrow opens, and a source's daily bar could start to include night prices. The feed drops bars whose session
     has not opened, the engine drops bars whose session has not finished, and the feed compares each final daily
     bar with the regular session's own 5-minute bars for a sample of the most traded tickers.
  3. Measurement. The daily review compares how the open behaves, and how the desk's orders do, before and since
     the launch. It flags a shift after 20 sessions and never changes a rule by itself.
"""
import datetime as dt
import pathlib
import sys

import numpy as np
import pandas as pd

from engine import calendar as cal
from engine import data as D
from engine import learnlog as LL
from engine import scan as SC

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))
import fetch_data as F  # noqa: E402

PT = cal.PT


# ----------------------------------------------------------------------------- calendar

def test_launch_marker_is_the_first_regular_session_after_a_night_session():
    assert cal.NIGHT_SESSION_FIRST_DAY == dt.date(2026, 12, 7)
    assert cal.is_trading_day(cal.NIGHT_SESSION_FIRST_DAY)
    assert not cal.night_session_live(dt.date(2026, 12, 4))
    assert cal.night_session_live(dt.date(2026, 12, 7)) and cal.night_session_live("2027-03-01")


def test_sunday_refresh_and_its_backup_start_before_the_night_session_opens():
    """The Sunday tasks start at 4:17 PM and 5:07 PM PT; the night session opens at 9:00 PM ET (6:00 PM PT).
    Either way the orders are regular-session orders for Monday: the gap is comfort, not a dependency."""
    import json
    import re
    sched = json.loads((ROOT / "ops" / "schedule.json").read_text())
    for key in ("tasks",):          # the 5:07 PM backup check was removed on Dec 14, 2026 (Friday's setups stand)
        times = re.findall(r"(\d+):(\d+) PM", sched[key]["weekend"]["when"])     # both starts: 4:17 PM and 5:17 PM
        assert len(times) == 2 and all((int(h) % 12 + 12, int(m)) < (18, 0) for h, m in times), sched[key]["weekend"]


# ----------------------------------------------------------------------------- engine: bars that have not finished

def _wide(days):
    idx = pd.DatetimeIndex(days)
    c = pd.DataFrame({"AAA": np.linspace(100, 101, len(idx)), "BBB": np.linspace(50, 51, len(idx))}, index=idx)
    return {"open": c.copy(), "high": c + 1, "low": c - 1, "close": c.copy(), "volume": c * 0 + 1e6}


def test_a_bar_dated_after_the_last_finished_session_is_left_out():
    w = _wide(["2026-12-03", "2026-12-04", "2026-12-07", "2026-12-08"])
    # Monday Dec 7, 6:45 PM PT: Monday's session is over, the tape already stamps trades with Tuesday's date
    now = dt.datetime(2026, 12, 7, 18, 45, tzinfo=PT)
    out, early = D.drop_unfinished_bars(w, cal.last_completed_session(now))
    assert early == ["2026-12-08"]
    assert all(str(v.index[-1].date()) == "2026-12-07" and len(v) == 3 for v in out.values())


def test_a_bar_for_today_is_left_out_until_the_session_is_over():
    w = _wide(["2026-12-04", "2026-12-07"])
    early_morning = dt.datetime(2026, 12, 7, 5, 17, tzinfo=PT)       # pre-market check
    midday = dt.datetime(2026, 12, 7, 12, 25, tzinfo=PT)             # pre-close scan adds today's bar itself
    after = dt.datetime(2026, 12, 7, 14, 5, tzinfo=PT)               # post-close scan
    assert D.drop_unfinished_bars(w, cal.last_completed_session(early_morning))[1] == ["2026-12-07"]
    assert D.drop_unfinished_bars(w, cal.last_completed_session(midday))[1] == ["2026-12-07"]
    out, early = D.drop_unfinished_bars(w, cal.last_completed_session(after))
    assert early == [] and out is w


def test_sunday_night_bar_dated_monday_is_left_out_of_the_weekend_refresh():
    w = _wide(["2026-12-03", "2026-12-04", "2026-12-07"])
    sunday = dt.datetime(2026, 12, 6, 18, 30, tzinfo=PT)             # 9:30 PM ET: the first night session is open
    out, early = D.drop_unfinished_bars(w, cal.last_completed_session(sunday))
    assert early == ["2026-12-07"] and str(out["close"].index[-1].date()) == "2026-12-04"


def test_scan_and_review_both_apply_the_guard():
    scan_src = (ROOT / "engine" / "scan.py").read_text()
    learn_src = (ROOT / "engine" / "calibrate.py").read_text()
    assert "D.drop_unfinished_bars(w, cal.last_completed_session(now))" in scan_src
    assert "D.drop_unfinished_bars(w, cal.last_completed_session(now))" in learn_src
    assert "it was left out (a day's bar counts once its regular session is over)" in scan_src


# ----------------------------------------------------------------------------- engine: the feed's bar check

def test_bar_check_mismatch_becomes_a_data_warning():
    meta = {"session_check": {"day": "2026-12-07", "checked": 24, "flagged": ["AAPL", "NVDA", "SPY", "TSLA", "QQQ", "AMD", "META"],
                              "status": "mismatch"}}
    note = D.session_check_note(meta, "2026-12-07")
    assert note.startswith("Bar check: for 7 of 24 of the most traded tickers (AAPL, NVDA, SPY, TSLA, QQQ, AMD...)")
    assert "may include extended-hours or overnight prices" in note and "tell Claude in the Swing Desk chat" in note


def test_bar_check_is_silent_when_ok_unknown_missing_or_about_another_day():
    for sc in ({"day": "2026-12-07", "status": "ok", "checked": 24, "flagged": []},
               {"day": "2026-12-07", "status": "unknown", "checked": 3, "flagged": []},
               {"day": "2026-12-04", "status": "mismatch", "checked": 24, "flagged": ["SPY", "QQQ", "IWM", "AAPL", "TSLA"]}):
        assert D.session_check_note({"session_check": sc}, "2026-12-07") is None
    assert D.session_check_note({}, "2026-12-07") is None and D.session_check_note(None, "2026-12-07") is None


def test_data_health_degrades_on_a_bar_check_mismatch():
    w = _wide(["2026-12-04", "2026-12-07"])
    now = dt.datetime(2026, 12, 7, 14, 5, tzinfo=PT)
    base = {"generated_utc": dt.datetime(2026, 12, 7, 21, 50, tzinfo=dt.timezone.utc).isoformat(), "daily_final_for": "2026-12-07"}
    ok = D.data_health(w, dict(base), "postclose", now)
    bad = D.data_health(w, {**base, "session_check": {"day": "2026-12-07", "checked": 20, "status": "mismatch",
                                                      "flagged": ["SPY", "QQQ", "AAPL", "NVDA"]}}, "postclose", now)
    assert not any("Bar check" in n for n in ok["notes"])
    assert bad["status"] != "ok" and any(n.startswith("Bar check: for 4 of 20") for n in bad["notes"])
    if ok["status"] == "ok":
        assert bad["status"] == "degraded"


# ----------------------------------------------------------------------------- orders: regular hours only

def test_the_rule_names_every_order_and_both_kinds_of_extra_hours():
    r = SC.SESSION_RULE
    assert r.startswith("Regular hours only:")
    for word in ("buy", "stop", "target", "regular-session", "extended-hours", "overnight (24-hour)", "pre-market check"):
        assert word in r, word


def test_the_email_states_it_once_under_the_new_setups_and_never_without_them():
    src = (ROOT / "engine" / "scan.py").read_text()
    assert src.count("lines.append(SESSION_RULE)") == 1
    head = src.index('"=== NEW SETUPS FOR')
    assert head < src.index("lines.append(SESSION_RULE)") < src.index("lines.append(PICK_RULE", head)


def test_the_rendered_email_carries_the_rule_once_on_any_night_with_setups_and_never_without():
    from engine import strategies as S
    from tests.test_top_picks import _entry
    scan = {"mode": "postclose", "market": {"label": "Correction", "spy": 1, "spy_vs_200d_pct": 1, "spy_5d_pct": 1,
            "breadth_above_50d_pct": 50, "vix": 26}, "funds": {"capital": 5000, "cash": 900, "open_count": 2},
            "data": {"status": "ok", "notes": []}, "alert_updates": {}, "fill_checks": [], "counts": {}}
    P, now = S.params_with_defaults(None), dt.datetime(2026, 12, 7, 14, 6)
    one = SC.make_digest(scan, [_entry("F1", 1)], [], [], [], 0, P, now)                      # an ordinary night
    crowded = SC.make_digest(scan, [_entry(f"F{i}", i) for i in range(1, 6)] + [_entry("O1")], [], [], [], 0, P, now)
    close_buy = SC.make_digest({**scan, "mode": "preclose"}, [_entry("F1", 1)], [], [], [], 0, P, now)
    none = SC.make_digest(scan, [], [], [], [], 0, P, now)
    assert one.count(SC.SESSION_RULE) == crowded.count(SC.SESSION_RULE) == close_buy.count(SC.SESSION_RULE) == 1
    assert SC.SESSION_RULE not in none
    assert one.index("=== NEW SETUPS") < one.index(SC.SESSION_RULE) < one.index("F1 |")


def test_the_dashboard_says_the_same_words_whenever_there_are_setups():
    html = (ROOT / "dashboard" / "index.html").read_text()
    assert f'const SESSION_RULE = "{SC.SESSION_RULE}";' in html
    assert "if (featured.length || extra.length) html += `<p class=\"small muted\" style=\"margin:0 0 10px\">${SESSION_RULE}</p>`;" in html


# ----------------------------------------------------------------------------- feed (pipeline/fetch_data.py)

def _daily_rows(days, tickers=("SPY", "AAPL")):
    return pd.DataFrame([{"date": pd.Timestamp(d), "ticker": t, "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5,
                          "volume": 1e6} for d in days for t in tickers])


def test_feed_drops_bars_whose_session_has_not_opened():
    df = _daily_rows(["2026-12-07", "2026-12-08"])
    # Monday 9:41 PM ET (the late-evening safety pass in summer time): the tape's date is already Tuesday
    late = F._started_bars(df, dt.datetime(2026, 12, 7, 21, 41))
    assert sorted(set(late["date"].dt.date.astype(str))) == ["2026-12-07"]
    # Tuesday 6:00 AM ET: Tuesday's regular session has not opened, so there is no Tuesday bar yet
    early = F._started_bars(df, dt.datetime(2026, 12, 8, 6, 0))
    assert sorted(set(early["date"].dt.date.astype(str))) == ["2026-12-07"]
    # Tuesday 9:45 AM ET: the session is open, the forming bar is a real one
    assert len(F._started_bars(df, dt.datetime(2026, 12, 8, 9, 45))) == len(df)
    assert F._started_bars(df.iloc[0:0], dt.datetime(2026, 12, 8, 6, 0)).empty


def _five_minute(day, tickers, hi=101.0, lo=99.0, night=None):
    """Regular-session 5-minute bars 9:30-16:00 ET with the given range; `night` adds one far-off bar at 3:00 AM."""
    rows = []
    for t in tickers:
        for ts in pd.date_range(f"{day} 09:30", f"{day} 15:55", freq="5min"):
            rows.append({"date": ts, "ticker": t, "open": 100.0, "high": hi, "low": lo, "close": 100.0, "volume": 1e4})
        if night is not None:
            rows.append({"date": pd.Timestamp(f"{day} 03:00"), "ticker": t, "open": night, "high": night, "low": night,
                         "close": night, "volume": 100})
    return pd.DataFrame(rows)


def _day_rows(tk, high=101.0, low=99.0, close=100.0):
    return pd.DataFrame([{"ticker": t, "high": high, "low": low, "close": close} for t in tk])


def test_bar_check_passes_when_the_daily_range_is_the_regular_session_range():
    tk = F.CHECK_TICKERS[:12]
    res = F.compare_with_session(_day_rows(tk), _five_minute("2026-12-07", tk, night=92.0), dt.time(16, 0))
    assert res == {"checked": 12, "flagged": [], "worst_pct": 0.0, "status": "ok"}   # the 3 AM print is not the session


def test_bar_check_flags_daily_bars_that_carry_night_prices():
    tk = F.CHECK_TICKERS[:24]
    daily = _day_rows(tk)
    daily.loc[:6, "low"] = 92.0                       # for 7 of the 24 the daily low is a night print 7% under the session's
    res = F.compare_with_session(daily, _five_minute("2026-12-07", tk), dt.time(16, 0))
    assert res["status"] == "mismatch" and res["checked"] == 24 and res["flagged"] == sorted(tk[:7])
    assert res["worst_pct"] == 7.07


def test_bar_check_takes_a_pattern_not_the_few_stray_tickers_an_ordinary_day_has():
    """The first real baseline (20 sessions to Nov 27, 2026, 26 tickers) flagged up to 5 a day before the dividend
    fix and never more than a handful that were real differences between the two sources."""
    tk = F.CHECK_TICKERS[:26]
    daily = _day_rows(tk, high=101.2, low=98.9)                         # within 0.4%: auction prints, rounding
    assert F.compare_with_session(daily, _five_minute("2026-12-07", tk), dt.time(16, 0))["status"] == "ok"
    daily.loc[:5, "low"] = 90.0                                         # six stray tickers of 26: still not a pattern
    res = F.compare_with_session(daily, _five_minute("2026-12-07", tk), dt.time(16, 0))
    assert res["status"] == "ok" and len(res["flagged"]) == 6
    daily.loc[:6, "low"] = 90.0                                         # seven of 26 (a quarter) is
    assert F.compare_with_session(daily, _five_minute("2026-12-07", tk), dt.time(16, 0))["status"] == "mismatch"
    assert (F.CHECK_MIN_FLAGGED, F.CHECK_SHARE, F.CHECK_TOL) == (6, 0.25, 0.004)


def test_bar_check_is_not_fooled_by_dividend_adjusted_daily_bars():
    """Daily bars are adjusted for dividends, 5-minute bars are not. A day before an ex-dividend date sits lower in
    the daily file by the dividend (here 1%), on every price alike: that is not a range that carries night prices."""
    tk = F.CHECK_TICKERS[:12]
    adj = _day_rows(tk, high=101.0 * 0.99, low=99.0 * 0.99, close=100.0 * 0.99)
    raw = pd.DataFrame([{"ticker": t, "close": 100.0} for t in tk])
    bars = _five_minute("2026-11-10", tk)
    assert F.compare_with_session(adj, bars, dt.time(16, 0), raw) == {"checked": 12, "flagged": [], "worst_pct": 0.0, "status": "ok"}
    assert F.compare_with_session(adj, bars, dt.time(16, 0))["status"] == "mismatch"     # what the first baseline saw
    # ...while an adjusted bar that also carries a night low is still caught
    adj["low"] = 93.0 * 0.99
    assert F.compare_with_session(adj, bars, dt.time(16, 0), raw)["status"] == "mismatch"


def test_bar_check_allows_the_closing_auction_but_not_a_night_print_as_the_close():
    tk = F.CHECK_TICKERS[:12]
    bars = _five_minute("2026-12-07", tk)                               # the session's last price is 100
    auction = _day_rows(tk, close=100.5)                                # official close half a percent away: an auction
    assert F.compare_with_session(auction, bars, dt.time(16, 0))["status"] == "ok"
    night = _day_rows(tk, close=98.0)                                   # 2% away: not the session's close
    res = F.compare_with_session(night, bars, dt.time(16, 0))
    assert res["status"] == "mismatch" and len(res["flagged"]) == 12 and (F.CHECK_TOL_CLOSE, F.CHECK_TOL) == (0.0075, 0.004)


def test_bar_check_says_unknown_rather_than_ok_on_thin_evidence():
    tk = F.CHECK_TICKERS[:5]
    assert F.compare_with_session(_day_rows(tk), _five_minute("2026-12-07", tk), dt.time(16, 0))["status"] == "unknown"
    assert F.compare_with_session(_day_rows(tk), pd.DataFrame(), dt.time(16, 0)) == {"checked": 0, "flagged": [], "worst_pct": 0.0,
                                                                                    "status": "unknown"}


def test_bar_check_respects_a_half_day_close():
    tk = F.CHECK_TICKERS[:12]
    bars = _five_minute("2026-12-24", tk)
    late = bars["date"].dt.time >= dt.time(13, 0)
    bars.loc[late, "low"] = 90.0                                        # prints after the 1 PM close are not the session
    assert F.compare_with_session(_day_rows(tk), bars, dt.time(13, 0))["status"] == "ok"


def _fake_yahoo(monkeypatch, bars=None, fail=False, raw_daily=None):
    """yfinance stand-in: _long_from_yf is bypassed, so `bars` is already the long 5-minute table and `raw_daily`
    the long table of unadjusted daily bars (empty if not given)."""
    import types
    def download(*a, **k):
        if fail:
            raise RuntimeError("yahoo down")
        assert k.get("auto_adjust") is False
        if k.get("interval") == "1d":
            return raw_daily if raw_daily is not None else pd.DataFrame()
        assert k.get("prepost") is False and k.get("interval") == "5m"
        return bars
    monkeypatch.setitem(sys.modules, "yfinance", types.SimpleNamespace(download=download))
    monkeypatch.setattr(F, "_long_from_yf", lambda raw, sample: raw)


def test_bar_check_never_raises_and_records_unknown(monkeypatch):
    _fake_yahoo(monkeypatch, fail=True)
    meta, before = {}, len(F.errors)
    daily = _daily_rows(["2026-12-07"], tickers=F.CHECK_TICKERS[:10])
    F.session_check(daily, list(F.CHECK_TICKERS), meta, dt.date(2026, 12, 7))
    assert meta["session_check"] == {"day": "2026-12-07", "status": "unknown", "checked": 0, "flagged": []}
    assert len(F.errors) == before + 1 and "session check" in F.errors[-1]
    del F.errors[before:]


def test_bar_check_keeps_a_history_and_reports_the_newest_day(monkeypatch):
    tk = F.CHECK_TICKERS[:12]
    days = ["2026-12-03", "2026-12-04", "2026-12-07"]
    bars = pd.concat([_five_minute(d, tk) for d in days], ignore_index=True)
    daily = _daily_rows(days, tickers=tk)                                   # high 101, low 99: the session's own range
    night = (daily["date"] == pd.Timestamp("2026-12-07")) & daily["ticker"].isin(tk[:7])
    daily.loc[night, "low"] = 93.0                                          # Monday: seven bars carry a night low
    _fake_yahoo(monkeypatch, bars)
    meta = {"session_check_history": [{"day": "2026-12-02", "checked": 12, "flagged": [], "status": "ok"}]}
    F.session_check(daily, list(F.CHECK_TICKERS), meta, days, period="1mo")
    assert [h["day"] for h in meta["session_check_history"]] == ["2026-12-02"] + days
    assert [h["status"] for h in meta["session_check_history"]] == ["ok", "ok", "ok", "mismatch"]
    assert meta["session_check"]["day"] == "2026-12-07" and meta["session_check"]["flagged"] == sorted(tk[:7])
    # a later single-day run adds to the same history and never grows it past the cap
    bars2 = _five_minute("2026-12-08", tk)
    _fake_yahoo(monkeypatch, bars2)
    F.session_check(_daily_rows(["2026-12-08"], tickers=tk), list(F.CHECK_TICKERS), meta, dt.date(2026, 12, 8))
    assert meta["session_check"] == {"day": "2026-12-08", "checked": 12, "flagged": [], "worst_pct": 0.0, "status": "ok"}
    assert len(meta["session_check_history"]) == 5 and F.CHECK_HISTORY >= 20


def test_bar_check_uses_the_half_day_close(monkeypatch):
    tk = F.CHECK_TICKERS[:12]
    bars = _five_minute("2026-12-24", tk)
    bars.loc[bars["date"].dt.time >= dt.time(13, 0), "low"] = 90.0          # after the 1 PM close: not the session
    _fake_yahoo(monkeypatch, bars)
    meta = {}
    F.session_check(_daily_rows(["2026-12-24"], tickers=tk), list(F.CHECK_TICKERS), meta, dt.date(2026, 12, 24))
    assert meta["session_check"]["status"] == "ok"


def test_session_check_undoes_the_dividend_adjustment_with_the_days_unadjusted_close(monkeypatch):
    tk = F.CHECK_TICKERS[:12]
    days = ["2026-11-10", "2026-11-11"]
    bars = pd.concat([_five_minute(d, tk) for d in days], ignore_index=True)
    raw = _daily_rows(days, tickers=tk)
    raw["close"] = 100.0
    file_rows = raw.copy()
    file_rows[["open", "high", "low", "close"]] = file_rows[["open", "high", "low", "close"]] * 0.985    # a 1.5% dividend since
    _fake_yahoo(monkeypatch, bars, raw_daily=raw)
    meta = {}
    F.session_check(file_rows, list(F.CHECK_TICKERS), meta, days, period="1mo")
    assert [h["status"] for h in meta["session_check_history"]] == ["ok", "ok"]
    assert all(h["flagged"] == [] for h in meta["session_check_history"])


def test_bar_check_runs_with_the_final_bars_on_every_push_and_on_demand():
    src = (ROOT / "pipeline" / "fetch_data.py").read_text()
    final = src.index('meta["daily_final_for"] = str(now_et.date())')
    assert src.index("session_check(new, tickers, meta, now_et.date())") > final
    assert '"sessioncheck": lambda: mode_sessioncheck(out, tickers, meta, now_et)' in src
    assert '+ ["sessioncheck"])' in src[src.index('elif a.mode == "all":'):src.index('elif a.mode == "all":') + 300]
    assert "prepost=False" in src[src.index("def session_check("):src.index("def mode_sessioncheck(")]
    assert "sessioncheck" in (ROOT / ".github" / "workflows" / "market-data.yml").read_text()


def test_sessioncheck_mode_covers_finished_sessions_only(monkeypatch, tmp_path):
    tk = F.CHECK_TICKERS[:12]
    days = [str(d.date()) for d in pd.bdate_range("2026-11-02", "2026-12-08")]
    _daily_rows(days, tickers=tk).to_csv(tmp_path / "daily.csv.gz", index=False, compression="gzip")
    seen = {}
    monkeypatch.setattr(F, "session_check", lambda daily, tickers, meta, d, period="5d": seen.update(days=d, period=period))
    F.mode_sessioncheck(tmp_path, list(F.CHECK_TICKERS), {}, dt.datetime(2026, 12, 8, 11, 0))   # Tuesday mid-session
    got = [str(pd.Timestamp(d).date()) for d in seen["days"]]
    assert seen["period"] == "1mo" and len(got) == 20 and got[-1] == "2026-12-07" and "2026-12-08" not in got


def test_premarket_snapshot_uses_this_mornings_bars_only():
    src = (ROOT / "pipeline" / "fetch_data.py").read_text()
    pm = src[src.index("def mode_premarket("):]
    assert '(g["date"].dt.normalize() == today) & (g["date"].dt.time < REGULAR_OPEN)' in pm[:3000]
    assert "_started_bars(_clean(new), now_et)" in src and "_started_bars(_clean(df), now_et)" in src


# ----------------------------------------------------------------------------- the overnight watch in the daily review

def _ind(n_before, n_after, gap_after=0.0, start="2026-12-07", n_tk=6, seed=3):
    """Flat tickers with ATR 2. Before the start: open = prior close, low 0.5 under the open. Since: the open gaps
    by `gap_after` (alternating up and down) and the low sits 0.5 under the open."""
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range(end=pd.Timestamp(start) - pd.Timedelta(days=1), periods=n_before).append(
        pd.bdate_range(start, periods=n_after)) if n_after else pd.bdate_range(end=pd.Timestamp(start) - pd.Timedelta(days=1), periods=n_before)
    cols = [f"T{i}" for i in range(n_tk)]
    c = pd.DataFrame(100.0, index=idx, columns=cols)
    o = c.copy()
    post = idx >= pd.Timestamp(start)
    sign = np.where(np.arange(len(idx)) % 2 == 0, 1.0, -1.0)[:, None]
    o.loc[post] = 100.0 + (sign * gap_after)[post]
    o = o + rng.normal(0, 1e-6, o.shape)
    return {"open": o, "close": c, "low": o - 0.5, "high": np.maximum(o, c) + 0.5, "atr10": c * 0 + 2.0}


def _alert(day, grade="aplus", entry=100.0):
    return {"ticker": "T0", "valid_for": day, "grade": grade, "entry": entry, "order": "Buy limit $100.00"}


def test_no_line_before_the_launch_but_the_baseline_is_measured():
    w = LL.overnight_watch(_ind(150, 0), [], [])
    assert w["line"] is None and w["sessions_since"] == 0 and w["since"] is None
    assert w["before"]["sessions"] == 120 and w["start"] == "2026-12-07"
    assert abs(w["before"]["open_to_low_atr"] - 0.25) < 1e-3 and w["before"]["gap_atr"] < 1e-3


def test_early_sessions_report_but_do_not_judge():
    w = LL.overnight_watch(_ind(150, 5, gap_after=2.0), [], [])
    assert w["sessions_since"] == 5 and w["flags"] == []
    assert w["line"].startswith("Overnight (23/5) trading watch, 5 sessions in:")
    assert w["line"].endswith("Too early to judge: 20 sessions are needed.")
    assert "Shift to review" not in w["line"]


def test_a_real_shift_is_flagged_for_review_after_twenty_sessions():
    base = _ind(150, 25, gap_after=0.0)
    base["open"].iloc[:150] += np.where(np.arange(150) % 2 == 0, 0.4, -0.4)[:, None]    # typical gap before: 0.2 ATR
    base["low"] = base["open"] - 0.5
    shifted = {k: v.copy() for k, v in base.items()}
    post = shifted["open"].index >= pd.Timestamp("2026-12-07")
    shifted["open"].loc[post] = 100.0 + np.where(np.arange(int(post.sum())) % 2 == 0, 1.0, -1.0)[:, None]   # 0.5 ATR since
    shifted["low"] = shifted["open"] - 0.5
    w = LL.overnight_watch(shifted, [], [])
    assert w["sessions_since"] == 25
    assert any(f.startswith("opening gaps are larger (0.20 to 0.50)") for f in w["flags"]), w["flags"]
    assert "Shift to review in the Swing Desk chat before any rule changes: opening gaps are larger" in w["line"]


def test_no_shift_means_it_says_so():
    ind = _ind(150, 25, gap_after=0.0)
    ind["open"] += np.where(np.arange(175) % 2 == 0, 0.4, -0.4)[:, None]
    ind["low"] = ind["open"] - 0.5
    w = LL.overnight_watch(ind, [], [])
    assert w["flags"] == [] and w["line"].endswith("No shift worth acting on.")


def test_the_desks_own_orders_are_split_at_the_launch():
    alerts = [_alert("2026-12-01"), _alert("2026-12-02"), _alert("2026-12-08"), _alert("2026-12-09"), _alert("2026-12-10")]
    shadow = [{"status": "closed", "fill": 100.0, "exit": 103.0}, {"status": "unfilled"},
              {"status": "closed", "fill": 99.2, "exit": 98.0}, {"status": "closed", "fill": 100.0, "exit": 104.0},
              {"status": "unfilled"}]
    w = LL.overnight_watch(_ind(150, 4), alerts, shadow)
    b, s = w["desk"]["before"], w["desk"]["since"]
    assert (b["limit_orders"], b["limit_filled"], b["aplus_graded"], b["aplus_wins"]) == (2, 1, 1, 1)
    assert (s["limit_orders"], s["limit_filled"], s["filled_at_open"], s["aplus_graded"], s["aplus_wins"]) == (3, 2, 1, 2, 1)
    assert "Limit orders since: 2 of 3 filled (50% before)." in w["line"]
    assert "A+ setups graded since: 1 of 2 won." in w["line"]


def test_the_launch_date_can_move_with_one_change():
    w = LL.overnight_watch(_ind(150, 5, start="2027-01-11"), [], [], start=dt.date(2027, 1, 11))
    assert w["start"] == "2027-01-11" and w["sessions_since"] == 5
    src = (ROOT / "engine" / "learnlog.py").read_text()
    assert "start or cal.NIGHT_SESSION_FIRST_DAY" in src


def test_the_review_records_the_watch_and_survives_its_failure():
    src = (ROOT / "engine" / "calibrate.py").read_text()
    i = src.index("night = LL.overnight_watch(ind, alerts, shadow)")
    block = src[i - 120:i + 260]
    assert "try:" in block and "except Exception as ex:" in block and 'insights.append(night["line"])' in block
    assert '"overnight_watch": night' in src


def test_the_watch_never_touches_a_rule():
    src = (ROOT / "engine" / "learnlog.py").read_text()
    body = src[src.index("def overnight_watch("):src.index("out[\"line\"] = line", src.index("def overnight_watch("))]
    for banned in ("params", "P[", "save", "write"):
        assert banned not in body, banned
