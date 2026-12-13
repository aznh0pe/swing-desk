"""Extended-hours volume from Nasdaq's extended-trading page (Dec 13, 2026).

The owner (Dec 12): most volume should stay in regular hours, so 23/5 trading would not change A+ entries and exits;
confirm it as the study goes on. The price feed has no extended-hours volume, so the workflow reads the core list's
pre-market and after-hours share volume once per trade date and the daily review turns it into the regular-hours
share (a lower bound: the after-hours figure includes the 4 PM closing auction).
"""
import datetime as dt
import pathlib
import sys
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))
sys.path.insert(0, str(ROOT))
import fetch_data as F  # noqa: E402
from engine import sessions as SS  # noqa: E402

ET = ZoneInfo("America/New_York")


def _et(s):
    return dt.datetime.fromisoformat(s).replace(tzinfo=ET)


class _R:
    def __init__(self, js, status=200):
        self._js, self.status_code = js, status

    def json(self):
        return self._js


def _reply(vol):
    rows = None if vol is None else [{"consolidated": None, "volume": vol, "highPrice": "$1", "lowPrice": "$1"}]
    return {"data": {"infoTable": {"rows": rows}, "tradeDetailTable": {"rows": None}}}


def test_the_page_is_read_only_once_a_trade_date_is_finished():
    assert F.extvol_day(_et("2026-12-11T20:10")) == dt.date(2026, 12, 11)     # Friday, after-hours over
    assert F.extvol_day(_et("2026-12-11T16:30")) is None                      # after-hours still trading
    assert F.extvol_day(_et("2026-12-11T05:00")) is None                      # today's pre-market is being written
    assert F.extvol_day(_et("2026-12-11T02:00")) == dt.date(2026, 12, 10)     # the night before: Thursday's sessions
    assert F.extvol_day(_et("2026-12-13T14:00")) == dt.date(2026, 12, 11)     # Sunday: still Friday's
    assert F.extvol_day(_et("2026-12-14T03:00")) == dt.date(2026, 12, 11)     # Monday before the pre-market


def test_a_reply_without_rows_is_not_published_never_zero():
    assert F.extvol_of(_reply("417,841")) == 417841
    assert F.extvol_of(_reply("0")) == 0
    assert F.extvol_of(_reply(None)) is None
    assert F.extvol_of(_reply("N/A")) is None
    assert F.extvol_of({}) is None and F.extvol_of(None) is None


def test_the_core_list_is_read_once_per_date_and_kept_by_month(tmp_path):
    calls = []

    def get(url, params=None):
        sym, mt = url.split("/quote/")[1].split("/")[0], params["markettype"]
        calls.append((sym, mt, params["assetclass"]))
        if sym == "BAD":
            return _R({}, 403)
        return _R(_reply({"AAPL": {"pre": "417,841", "post": "6,267,416"}, "SPY": {"pre": "1,360,362", "post": None},
                          "BRK.B": {"pre": "10", "post": "20"}}[sym][mt]))

    items = [{"ticker": "AAPL", "type": "stock", "tier": "core"}, {"ticker": "SPY", "type": "etf", "tier": "core"},
             {"ticker": "BRK-B", "type": "stock", "tier": "core"}, {"ticker": "BAD", "type": "stock", "tier": "core"},
             {"ticker": "WIDE", "type": "stock", "tier": "ext"}, {"ticker": "^VIX", "type": "index", "tier": "core"}]
    meta = {}
    now = _et("2026-12-13T14:00")
    assert F.mode_extvol(tmp_path, items, meta, now, get=get) is True
    assert {c[0] for c in calls} == {"AAPL", "SPY", "BRK.B", "BAD"}              # the core list only, no index
    assert ("SPY", "pre", "etf") in calls and ("AAPL", "post", "stocks") in calls
    df = pd.read_csv(tmp_path / "extvol" / "extvol_2026-12.csv", dtype={"pre_volume": "Int64", "post_volume": "Int64"})
    assert list(df["ticker"]) == ["AAPL", "BRK-B", "SPY"] and set(df["date"]) == {"2026-12-11"}
    row = df.set_index("ticker")
    assert row.loc["AAPL", "pre_volume"] == 417841 and row.loc["AAPL", "post_volume"] == 6267416
    assert pd.isna(row.loc["SPY", "post_volume"])                                # not published stays empty
    assert meta["extvol_for"] == "2026-12-11" and meta["extvol_last"]["failed_tickers"] == ["BAD"]
    n = len(calls)
    assert F.mode_extvol(tmp_path, items, meta, now, get=get) is False and len(calls) == n   # once per trade date


def test_a_refused_read_is_asked_again_but_not_forever(tmp_path, monkeypatch):
    monkeypatch.setattr(F, "errors", [])
    items = [{"ticker": t, "type": "stock", "tier": "core"} for t in ("A", "B", "C")]
    meta = {}
    get = lambda url, params=None: _R({}, 403)
    for _ in range(F.EXTVOL_MAX_TRIES):
        assert F.mode_extvol(tmp_path, items, meta, _et("2026-12-13T14:00"), get=get) is True
    assert "extvol_for" not in meta and F.errors
    assert F.mode_extvol(tmp_path, items, meta, _et("2026-12-13T14:00"), get=get) is False


def test_auto_adds_it_only_to_a_pass_with_nothing_else_to_fetch(tmp_path, monkeypatch):
    (tmp_path / "daily.csv.gz").write_bytes(b"")
    (tmp_path / "history_x.parquet").write_bytes(b"")
    monkeypatch.setattr(F, "sessions_due", lambda now_et, meta: False)
    base = {"history_asof": "2026-12-12T09:00:00-05:00", "daily_final_for": "2026-12-11", "daily_last_date": "2026-12-11",
            "earnings_asof": "2026-12-13"}
    sun = dt.datetime(2026, 12, 13, 14, 0, tzinfo=ET)
    assert F.plan_auto(sun, dict(base), tmp_path) == ["extvol"]
    assert F.plan_auto(sun, {**base, "extvol_for": "2026-12-11"}, tmp_path) == []
    assert F.plan_auto(sun, {**base, "extvol_tries": {"2026-12-11": F.EXTVOL_MAX_TRIES}}, tmp_path) == []
    eve = dt.datetime(2026, 12, 13, 17, 0, tzinfo=ET)
    assert F.plan_auto(eve, {**base, "earnings_asof": "2026-12-11"}, tmp_path) == ["earnings"]    # another mode goes first
    mon = dt.datetime(2026, 12, 14, 11, 0, tzinfo=ET)                                           # a trading day's session
    assert "extvol" not in F.plan_auto(mon, {**base, "earnings_asof": "2026-12-14"}, tmp_path)


def _ind(days, vols):
    idx = pd.to_datetime(days)
    return {"volume": pd.DataFrame(vols, index=idx), "close": pd.DataFrame({k: 1.0 for k in vols}, index=idx)}


def test_the_regular_hours_share_is_a_lower_bound_from_both_sessions():
    ext = pd.DataFrame({"date": pd.to_datetime(["2026-12-11"] * 4), "ticker": ["AAPL", "WMB", "SPY", "NEW"],
                        "pre_volume": pd.array([400000, 4000, 1300000, 5], dtype="Int64"),
                        "post_volume": pd.array([6000000, 900000, None, 5], dtype="Int64")})
    ind = _ind(["2026-12-10", "2026-12-11"], {"AAPL": [1, 40000000], "WMB": [1, 10000000], "SPY": [1, 60000000]})
    v = SS.volume_share(ext, ind)
    assert v["date"] == "2026-12-11" and v["tickers"] == 2                       # both sessions published and a day volume
    assert v["pre_tickers"] == 3
    assert abs(v["regular_total"] - (1 - 7304000 / 50000000)) < 1e-6
    assert abs(v["regular_median"] - np.median([1 - 6400000 / 40000000, 1 - 904000 / 10000000])) < 1e-6
    assert abs(v["pre_total"] - 1704000 / 110000000) < 1e-6
    line = SS.volume_line(v)
    assert "at least 87%" in line and "(85% of all" in line and "closing auction" in line and "Fri Dec 11" in line and "night" in line.lower()
    assert SS.volume_share(ext.iloc[0:0], ind) == {} and SS.volume_line({}) is None
