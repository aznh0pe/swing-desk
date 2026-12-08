"""The night session, from quote snapshots (Dec 7, 2026).

The first night session (Sun Dec 6, 9 PM to Mon Dec 7, 4 AM ET) left no night bars: Yahoo's 30-minute bars stop at
8:00 PM ET and start again at 4:00 AM ET (meta sessions_night_rows 0 after Monday's capture). Its quotes carry the
last overnight trade (overnightMarketPrice, overnightMarketTime), so the night watch now takes a snapshot of every
ticker's quote each half hour, and every half hour with a new overnight trade becomes a 30-minute bar at its price,
summed into the night session row the 23/5 study reads (engine/sessions.py).
"""
import datetime as dt
import importlib.util
import json
import pathlib
import sys
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))
import fetch_data as F  # noqa: E402

spec = importlib.util.spec_from_file_location("keeper_window", ROOT / "pipeline" / "keeper_window.py")
K = importlib.util.module_from_spec(spec)
spec.loader.exec_module(K)

ET = ZoneInfo("America/New_York")


def _et(s):
    return dt.datetime.fromisoformat(s).replace(tzinfo=ET)


def _epoch(s):
    return int(_et(s).timestamp())


def _quote(sym, trade=None, price=None, **kw):
    q = {"symbol": sym, "regularMarketPrice": 100.0, "marketState": "CLOSED", **kw}
    if trade:
        q.update({"overnightMarketPrice": price, "overnightMarketTime": _epoch(trade),
                  "overnightMarketChange": 0.5, "overnightMarketChangePercent": 0.5})
    return q


def test_a_night_moment_belongs_to_the_next_trading_day_and_the_day_has_none():
    assert F.night_trade_date(_et("2026-12-06T21:30")) == dt.date(2026, 12, 7)    # Sunday evening: Monday's night
    assert F.night_trade_date(_et("2026-12-07T02:00")) == dt.date(2026, 12, 7)    # after midnight: today's
    assert F.night_trade_date(_et("2026-12-07T05:00")) is None                    # pre-market, not night
    assert F.night_trade_date(_et("2026-12-07T20:30")) is None                    # the daily pause
    assert F.night_trade_date(_et("2026-12-04T22:00")) is None                    # Friday evening: no Saturday
    assert F.night_trade_date(_et("2026-12-24T21:30")) is None                    # Christmas has no session
    assert F.night_trade_date(_et("2026-12-25T21:30")) is None                    # nor a Saturday
    assert F.night_trade_date(_et("2026-12-27T21:30")) == dt.date(2026, 12, 28)
    for s, on in (("2026-12-06T21:00", True), ("2026-12-07T03:59", True), ("2026-12-07T04:00", False),
                  ("2026-12-07T20:59", False), ("2026-12-04T23:00", False)):
        assert K.in_night_session(_et(s)) is on, s                              # the night watch agrees


def test_quotes_give_one_row_per_ticker_with_a_trade_inside_the_night_and_name_the_fields_seen():
    js = {"quoteResponse": {"result": [
        _quote("AAPL", "2026-12-06T22:14", 345.43),       # in Monday's night
        _quote("MSFT", "2026-12-06T20:40", 410.0),        # the 8-9 PM pause (another venue): not the session
        _quote("XLY", "2026-12-04T23:10", 120.0),         # an old overnight trade still on the quote
        _quote("QUIET"),                                   # no overnight trade at all
        {"symbol": "ODD", "overnightPrice": 12.5, "overnightTradeTime": "2026-12-07T03:00:00-05:00"},  # other names
        _quote("ZERO", "2026-12-07T01:00", 0.0)]}}
    seen = set()
    rows = F.night_quote_rows(js, dt.date(2026, 12, 7), dt.datetime(2026, 12, 7, 3, 35), seen)
    assert [(r["ticker"], r["trade_et"], r["price"]) for r in rows] == [
        ("AAPL", "2026-12-06T22:14:00", 345.43), ("ODD", "2026-12-07T03:00:00", 12.5)]
    assert rows[0]["snap_et"] == "2026-12-07T03:35"
    assert {"overnightMarketPrice", "overnightMarketTime", "overnightPrice", "overnightTradeTime"} <= seen
    assert F.night_quote_rows(None, dt.date(2026, 12, 7), dt.datetime(2026, 12, 7, 3, 35)) == []


def test_snapshots_become_half_hour_bars_and_one_night_row_per_ticker_dated_with_its_trade_date():
    snaps = pd.DataFrame([
        {"ticker": "AAPL", "trade_et": "2026-12-06T21:12:00", "price": 345.0, "snap_et": "2026-12-06T21:35"},
        {"ticker": "AAPL", "trade_et": "2026-12-06T21:12:00", "price": 345.0, "snap_et": "2026-12-06T22:05"},  # same trade
        {"ticker": "AAPL", "trade_et": "2026-12-06T23:40:00", "price": 347.5, "snap_et": "2026-12-07T00:05"},
        {"ticker": "AAPL", "trade_et": "2026-12-07T03:20:00", "price": 344.0, "snap_et": "2026-12-07T03:35"},
        {"ticker": "XLY", "trade_et": "2026-12-07T01:05:00", "price": 120.25, "snap_et": "2026-12-07T01:35"}])
    bars = F.night_bars(snaps)
    assert len(bars) == 4 and set(bars["volume"]) == {0}
    rows = F.summarize_sessions(bars)
    assert set(rows["session"]) == {"night"} and set(rows["date"].astype(str)) == {"2026-12-07"}
    a = rows[rows["ticker"] == "AAPL"].iloc[0]
    assert (a["open"], a["high"], a["low"], a["close"], a["bars"]) == (345.0, 347.5, 344.0, 344.0, 3)
    assert int(rows[rows["ticker"] == "XLY"]["bars"].iloc[0]) == 1


def test_a_night_pass_stores_snapshots_grows_the_night_rows_and_leaves_the_day_alone(tmp_path):
    out = tmp_path
    replies = {"21:35": [_quote("AAPL", "2026-12-06T21:20", 345.0), _quote("XLY")],
               "23:35": [_quote("AAPL", "2026-12-06T23:30", 347.0), _quote("XLY", "2026-12-06T23:02", 120.5)]}
    calls = []
    for hm, res in replies.items():
        meta = {}
        F.mode_night(out, ["AAPL", "XLY", "^VIX"], meta, _et(f"2026-12-06T{hm}"),
                     quote_json=lambda syms, res=res: calls.append(list(syms)) or {"quoteResponse": {"result": res}})
    assert calls == [["AAPL", "XLY"], ["AAPL", "XLY"]]                           # no index tickers
    snaps = pd.read_csv(out / F.NIGHT_DIR / "night_2026-12-07.csv.gz")
    assert len(snaps) == 3 and list(snaps.columns) == F.NIGHT_COLS
    rows = pd.read_parquet(out / F.SESSIONS_DIR / "sessions_2026-12.parquet")
    a = rows[(rows["ticker"] == "AAPL") & (rows["session"] == "night")].iloc[0]
    assert str(a["date"])[:10] == "2026-12-07" and int(a["bars"]) == 2 and float(a["close"]) == 347.0
    assert meta["night_for"] == "2026-12-07" and meta["night_tickers"] == 2 and meta["night_rows"] == 2
    assert meta["night_trades_now"] == 2 and "overnightMarketPrice" in meta["night_fields"]
    assert "generated_utc" not in meta and "errors" not in meta                  # the day's feed stamps stay as they were
    meta = {}
    F.mode_night(out, ["AAPL"], meta, _et("2026-12-07T09:00"), quote_json=lambda s: pytest.fail("not at night"))
    assert meta == {}


def test_a_failed_quote_batch_is_counted_and_never_stops_the_night(tmp_path, monkeypatch):
    monkeypatch.setattr(F.time, "sleep", lambda s: None)
    monkeypatch.setattr(F, "NIGHT_QUOTE_BATCH", 1)
    meta = {}

    def flaky(syms):
        if syms == ["BAD"]:
            raise RuntimeError("429")
        return {"quoteResponse": {"result": [_quote(syms[0], "2026-12-07T01:00", 10.0)]}}
    F.mode_night(tmp_path, ["AAA", "BAD", "CCC"], meta, _et("2026-12-07T01:35"), quote_json=flaky)
    assert meta["night_quotes_failed"] == 1 and meta["night_tickers"] == 2


def test_the_after_close_capture_counts_the_snapshot_night(tmp_path, monkeypatch):
    out = tmp_path
    F.mode_night(out, ["AAPL"], {}, _et("2026-12-07T01:35"),
                 quote_json=lambda s: {"quoteResponse": {"result": [_quote("AAPL", "2026-12-07T01:10", 345.0)]}})
    day = pd.DataFrame([{"date": pd.Timestamp(f"2026-12-07 {hm}"), "ticker": "AAPL", "open": 1.0, "high": 1.0,
                         "low": 1.0, "close": 1.0, "volume": 10} for hm in ("08:00", "10:00")])
    monkeypatch.setattr(F, "_session_bars", lambda names, period: (day, []))
    meta = {}
    F.mode_sessions(out, ["AAPL"], meta, _et("2026-12-07T16:41"))
    assert meta["sessions_night_rows"] == 1 and meta["sessions_night_last"] == "2026-12-07"
    rows = pd.read_parquet(out / F.SESSIONS_DIR / "sessions_2026-12.parquet")
    assert sorted(rows["session"]) == ["night", "pre", "regular"]


def test_the_night_watch_takes_one_snapshot_a_half_hour_and_publishes_it():
    sh = (ROOT / "pipeline" / "refresh_loop.sh").read_text()
    assert 'NIGHT_SLOT=""' in sh and "python pipeline/keeper_window.py night" in sh
    assert 'python pipeline/fetch_data.py --mode night --out out && publish' in sh
    assert sh.index("keeper_window.py night") < sh.index("sleep 300")
    src = (ROOT / "pipeline" / "fetch_data.py").read_text()
    assert 'if a.mode == "night":' in src and 'meta["night_errors"] = errors[-20:]' in src


def test_a_night_trade_counts_on_whichever_extended_session_field_carries_it():
    """Dec 7, 2026, 9:04 PM ET: the first snapshot found no "overnight" field in any Yahoo quote. Every extended
    session pair is read; only a time inside the night window counts; the pair is counted and a probe kept."""
    td = dt.date(2026, 12, 8)
    snap = dt.datetime(2026, 12, 7, 21, 34)
    et = lambda *a: int(pd.Timestamp(dt.datetime(*a), tz=ET).tz_convert("UTC").timestamp())
    js = {"quoteResponse": {"result": [
        {"symbol": "AAPL", "marketState": "POSTPOST", "extendedMarketPrice": 251.2, "extendedMarketTime": et(2026, 12, 7, 21, 31),
         "postMarketPrice": 250.9, "postMarketTime": et(2026, 12, 7, 19, 59), "regularMarketPrice": 250.0,
         "regularMarketTime": et(2026, 12, 7, 16, 0)},
        {"symbol": "MSFT", "postMarketPrice": 400.5, "postMarketTime": et(2026, 12, 7, 22, 2)},
        {"symbol": "XOM", "postMarketPrice": 110.0, "postMarketTime": et(2026, 12, 7, 19, 30)},     # after hours, not night
        {"symbol": "NVDA", "marketState": "CLOSED", "regularMarketPrice": 180.0, "regularMarketTime": et(2026, 12, 7, 16, 0)},
    ]}}
    hits, probe = {}, {}
    rows = F.night_quote_rows(js, td, snap, set(), hits, probe)
    assert {r["ticker"]: r["price"] for r in rows} == {"AAPL": 251.2, "MSFT": 400.5}
    assert hits == {"extendedMarketTime": 1, "postMarketTime": 1}
    assert set(probe) == {"AAPL", "NVDA"} and probe["AAPL"]["marketState"] == "POSTPOST"
    assert probe["AAPL"]["extendedMarketTime"].startswith("2026-12-07T21:31") and "regularMarketTime" in probe["NVDA"]


def test_the_night_pass_records_how_many_quotes_came_back_and_what_the_probe_saw(tmp_path):
    et = lambda *a: int(pd.Timestamp(dt.datetime(*a), tz=ET).tz_convert("UTC").timestamp())
    reply = lambda syms: {"quoteResponse": {"result": [
        {"symbol": s, "marketState": "POSTPOST", "regularMarketPrice": 10.0, "regularMarketTime": et(2026, 12, 7, 16, 0)}
        for s in syms]}}
    meta = {}
    F.mode_night(tmp_path, ["AAPL", "SPY", "ZZZ"], meta, dt.datetime(2026, 12, 7, 21, 4, tzinfo=ET), quote_json=reply)
    assert meta["night_quotes"] == 3 and meta["night_tickers"] == 0 and meta["night_hits"] == {}
    assert set(meta["night_probe"]) == {"AAPL", "SPY"} and "regularMarketTime" in meta["night_probe"]["SPY"]


def test_each_night_snapshot_asks_nasdaq_about_the_probe_tickers_without_failing_the_pass(tmp_path):
    """Dec 7, 2026, 9:14 PM ET: Yahoo carried no night trade; Nasdaq runs a night session itself, so its quote
    service is asked about the probe tickers and its answers kept, a failure included."""
    class R:
        def __init__(self, code, js):
            self.status_code, self._js = code, js

        def json(self):
            return self._js

    calls = []

    def get(url, params=None):
        calls.append((url, params))
        if "watchlist" in url:
            return R(200, {"data": [{"symbol": "AAPL", "lastSalePrice": "$350.10", "lastTradeTimestamp": "Dec 7, 2026 9:12 PM ET"}]})
        if "/TSLA/" in url:
            raise TimeoutError("slow")
        return R(200, {"data": {"marketStatus": "Overnight", "primaryData": {"lastSalePrice": "$350.10",
                                "lastTradeTimestamp": "Dec 7, 2026 9:12 PM ET", "isRealTime": True}}})
    p = F.nasdaq_probe(get)
    assert p["AAPL"]["marketStatus"] == "Overnight" and p["AAPL"]["time"].endswith("9:12 PM ET")
    assert "error" in p["TSLA"] and p["_watchlist"]["rows"] == 1
    assert any("assetclass=etf" in u for u, _ in calls if "/SPY/" in u)



def test_the_night_is_read_from_nasdaq_and_a_trade_is_a_price_change_between_snapshots(tmp_path, monkeypatch):
    """Dec 8, 2026: Nasdaq's quote service carries the night, but its watchlist answers 20 tickers a call and its
    last-trade time is the time of the request (all 1,092 rows of the 1:14 AM snapshot read 1:14-1:15 AM). So a Nasdaq
    row is an observation, the night's first one is the baseline, and a trade is a change of price after it; Yahoo
    rows (their time is the trade's) fill only tickers Nasdaq lacks; the night's session rows are replaced whole."""
    class R:
        def __init__(self, code, js):
            self.status_code, self._js = code, js

        def json(self):
            return self._js

    monkeypatch.setattr(F, "NASDAQ_BATCH", 2)
    monkeypatch.setattr(F.time, "sleep", lambda s: None)
    clock = {"t": "2026-12-08T01:05:12-05:00", "px": {"aapl|stocks": "$348.34", "brk.b|stocks": "$1,012.50", "spy|etf": "$723.65"}}
    calls = []

    def get(url, params=None):
        syms = [v for _, v in params]
        calls.append(syms)
        if "zzz|stocks" in syms:
            return R(503, {})
        return R(200, {"data": [{"symbol": s.split("|")[0].upper(), "lastSalePrice": clock["px"][s],
                                 "lastTradeTimestampDateTime": clock["t"]} for s in syms if s in clock["px"]]})
    yahoo = lambda syms: {"quoteResponse": {"result": [
        {"symbol": "MSFT", "postMarketPrice": 400.5, "postMarketTime": _epoch("2026-12-07T23:30:00")},
        {"symbol": "AAPL", "postMarketPrice": 1.0, "postMarketTime": _epoch("2026-12-07T23:30:00")}]}}
    # an earlier reading left a night row for BRK-B that the observations do not support
    F.write_sessions(tmp_path, pd.DataFrame([{"date": "2026-12-08", "ticker": "BRK-B", "session": "night", "open": 1.0,
                                              "high": 1.0, "low": 1.0, "close": 1.0, "volume": 0, "bars": 1}]))
    tickers, kinds = ["AAPL", "BRK-B", "SPY", "MSFT", "ZZZ"], {"SPY": "etf"}
    meta = {}
    F.mode_night(tmp_path, tickers, meta, _et("2026-12-08T01:05:00"), quote_json=yahoo, nasdaq_get_fn=get, kinds=kinds)
    assert calls[0] == ["aapl|stocks", "brk.b|stocks"] and ["spy|etf", "msft|stocks"] in calls
    assert meta["night_nasdaq_answered"] == 3 and meta["night_nasdaq_failed"] == 1 and meta["night_observed"] == 4
    assert meta["night_tickers"] == 1 and meta["night_trades_now"] == 1             # only Yahoo's MSFT: the rest is baseline
    clock.update(t="2026-12-08T01:35:09-05:00", px={"aapl|stocks": "$349.00", "brk.b|stocks": "$1,012.50", "spy|etf": "$724.00"})
    meta = {}
    F.mode_night(tmp_path, tickers, meta, _et("2026-12-08T01:35:00"), quote_json=yahoo, nasdaq_get_fn=get, kinds=kinds)
    assert meta["night_tickers"] == 3 and meta["night_trades_now"] == 2 and meta["night_rows"] == 3
    rows = pd.read_parquet(tmp_path / F.SESSIONS_DIR / "sessions_2026-12.parquet")
    night = rows[rows["session"] == "night"].set_index("ticker")
    assert set(night.index) == {"AAPL", "SPY", "MSFT"}                              # BRK-B never moved: no row
    assert night.loc["AAPL", "close"] == 349.0 and "Nasdaq" in meta["night_source"]
    assert any("night Nasdaq zzz|stocks" in e for e in F.errors) and meta["night_nasdaq_unread"] == ["zzz|stocks"]
    assert len(F.night_session_rows(tmp_path)) == 3                                 # the sessions pass reads the same


def test_a_batch_nasdaq_refuses_is_split_until_only_the_ticker_it_will_not_answer_is_left(monkeypatch):
    """Dec 8, 2026, 1:22 AM ET: one batch of 20 came back empty twice and 20 tickers went unread. A refused batch is
    split in halves, so only the ticker Nasdaq will not answer stays unread; a budget caps the extra calls."""
    class R:
        def __init__(self, code, js):
            self.status_code, self._js = code, js

        def json(self):
            if self._js is None:
                raise ValueError("Expecting value: line 2 column 1 (char 2)")
            return self._js

    calls = []

    def get(url, params=None):
        syms = [v for _, v in params]
        calls.append(syms)
        if "ui|stocks" in syms:
            return R(200, None)                       # an empty reply for any batch holding the bad ticker
        return R(200, {"data": [{"symbol": x.split("|")[0].upper()} for x in syms]})
    batch = [f"t{i}|stocks" for i in range(19)] + ["ui|stocks"]
    rows, missed, errs = F.nasdaq_read(batch, get)
    assert missed == ["ui|stocks"] and len(rows) == 19 and errs and len(calls) < 15
    budget = {"left": 0}
    rows, missed, errs = F.nasdaq_read(batch, get, budget)
    assert missed == batch and rows == []                 # no budget left: the batch is not split
