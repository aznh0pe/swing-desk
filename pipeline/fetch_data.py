"""Market-data feed for Swing Desk (runs in GitHub Actions).

    python pipeline/fetch_data.py --mode auto --out out

Modes: auto | daily | intraday | premarket | earnings | history | universe | sessioncheck | all
`out/` holds the current contents of the `data` branch; this script updates it in place.
Design rules: never overwrite good data with worse data, retry everything, record what
failed in meta.json so the scanner can see data health.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import datetime as dt
import io
import json
import os
import pathlib
import sys
import time
import traceback
import urllib.request
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import universe as U  # noqa: E402

try:
    from engine import calendar as cal  # noqa: E402
except Exception:  # pragma: no cover
    cal = None

ET = ZoneInfo("America/New_York")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
BATCH = 60
errors: list[str] = []


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


# ----------------------------------------------------------------------------- yahoo

def _long_from_yf(df: pd.DataFrame, batch: list[str]) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    out = []
    multi = isinstance(df.columns, pd.MultiIndex)
    for t in batch:
        try:
            if multi:
                lvl0 = df.columns.get_level_values(0)
                if t in lvl0:
                    sub = df[t]
                else:  # (field, ticker) layout
                    sub = df.xs(t, axis=1, level=1)
            else:
                sub = df
            sub = sub.rename(columns=str.lower)
            if "close" not in sub:
                continue
            sub = sub.dropna(subset=["close"])
            if sub.empty:
                continue
            idx = pd.to_datetime(sub.index)
            if getattr(idx, "tz", None) is not None:
                idx = idx.tz_convert(ET).tz_localize(None)
            out.append(pd.DataFrame({"date": idx, "ticker": t,
                                     "open": sub.get("open"), "high": sub.get("high"),
                                     "low": sub.get("low"), "close": sub["close"],
                                     "volume": sub.get("volume", np.nan)}))
        except Exception as e:
            errors.append(f"parse {t}: {e!r}"[:160])
    return pd.concat(out, ignore_index=True) if out else pd.DataFrame()


def yf_download(tickers: list[str], **kw) -> tuple[pd.DataFrame, list[str]]:
    import yfinance as yf

    frames, failed = [], []
    adj = kw.pop("auto_adjust", True)
    for i in range(0, len(tickers), BATCH):
        batch = tickers[i:i + BATCH]
        got = pd.DataFrame()
        for attempt in range(4):
            try:
                df = yf.download(batch, group_by="ticker", threads=True, progress=False,
                                 auto_adjust=adj, timeout=30, **kw)
                got = _long_from_yf(df, batch)
                if not got.empty:
                    break
            except Exception as e:
                errors.append(f"yf batch {i}: {e!r}"[:200])
            time.sleep(5 * (attempt + 1))
        have = set(got["ticker"]) if not got.empty else set()
        missing = [t for t in batch if t not in have]
        # retry stragglers one by one
        for t in missing:
            ok = False
            for attempt in range(3):
                try:
                    df = yf.download(t, progress=False, auto_adjust=adj, timeout=30, **kw)
                    one = _long_from_yf(df, [t])
                    if not one.empty:
                        got = pd.concat([got, one], ignore_index=True)
                        ok = True
                        break
                except Exception as e:
                    errors.append(f"yf {t}: {e!r}"[:160])
                time.sleep(2 * (attempt + 1))
            if not ok:
                failed.append(t)
        if not got.empty:
            frames.append(got)
        time.sleep(1.0)
    df = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    return df, failed


def stooq_daily(t: str, start: str) -> pd.DataFrame:
    if t.startswith("^"):
        return pd.DataFrame()
    sym = t.lower() + ".us"
    url = f"https://stooq.com/q/d/l/?s={sym}&i=d&d1={start.replace('-', '')}"
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=40) as r:
        df = pd.read_csv(io.BytesIO(r.read()))
    df = df.rename(columns=str.lower)
    if "close" not in df:
        return pd.DataFrame()
    return pd.DataFrame({"date": pd.to_datetime(df["date"]), "ticker": t, "open": df["open"],
                         "high": df["high"], "low": df["low"], "close": df["close"],
                         "volume": df.get("volume", np.nan)})


def _clean(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    df = df.dropna(subset=["close"]).copy()
    df["date"] = pd.to_datetime(df["date"]).dt.normalize()
    for c in ["open", "high", "low", "close"]:
        df[c] = df[c].astype(float).round(4)
    df["volume"] = pd.to_numeric(df["volume"], errors="coerce").fillna(0).round().astype("int64")
    df = df[(df["close"] > 0)]
    return df.drop_duplicates(["date", "ticker"], keep="last").sort_values(["ticker", "date"])


# ----------------------------------------------------------------------------- regular-session guards
# Overnight ("23/5") trading starts Sunday Dec 6, 2026: exchanges add a night session from 9:00 PM to 4:00 AM ET and
# the consolidated tape's trade date rolls at 9:00 PM ET. The desk's rules are built on regular-session daily bars
# (9:30 AM to 4:00 PM ET, official open and close), which do not change. Two things a price source could start doing
# would quietly corrupt them, so both are guarded here and again when the engine reads the file:
#   1. showing a daily bar for the next trading day from 9:00 PM the evening before (night-session prices in a bar
#      that looks like a day)      -> _started_bars keeps a bar only once its regular session has opened;
#   2. folding extended-hours or night prices into a day's high and low
#                                  -> session_check compares each final bar with the session's own 5-minute bars.
REGULAR_OPEN = dt.time(9, 30)
CHECK_TICKERS = ["SPY", "QQQ", "IWM", "DIA", "AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "TSLA", "AMD", "AVGO",
                 "JPM", "XOM", "UNH", "LLY", "COST", "NFLX", "PLTR", "XLF", "XLE", "XLK", "SMH", "TLT", "GLD"]
CHECK_TOL = 0.004        # a daily high or low this far outside the regular session's 5-minute range is flagged
CHECK_MIN_FLAGGED = 6    # it takes this many flagged tickers, and this share of those checked, to call a mismatch:
CHECK_SHARE = 0.25       # ordinary days flag a few (see meta.json session_check_history for the baseline)
CHECK_TOL_CLOSE = 0.0075 # the official close comes from the closing auction, the 5-minute bars end just before it


def _started_bars(df: pd.DataFrame, now_et: dt.datetime) -> pd.DataFrame:
    """Drop daily bars whose regular session has not opened yet (dated after today, or today before 9:30 AM ET)."""
    if df.empty:
        return df
    today = pd.Timestamp(now_et.date())
    last_ok = today if now_et.time() >= REGULAR_OPEN else today - pd.Timedelta(days=1)
    keep = pd.to_datetime(df["date"]).dt.normalize() <= last_ok
    if (~keep).any():
        log(f"dropped {int((~keep).sum())} daily rows dated after {last_ok.date()} (their regular session has not opened)")
    return df[keep]


def compare_with_session(daily_today: pd.DataFrame, bars: pd.DataFrame, close_t: dt.time,
                         raw_today: pd.DataFrame | None = None) -> dict:
    """daily_today: the file's row per ticker (high, low, close) for the day; bars: that day's 5-minute bars (naive
    ET); raw_today: the same day's daily closes without dividend adjustment (ticker, close).
    Returns {"checked", "flagged", "worst_pct", "status"}: the tickers whose daily bar does not fit the regular
    session: a high or low outside the session's own range, or a close that is not the session's last price.

    The daily file is adjusted for dividends and the 5-minute bars are not, so a stock that has since gone
    ex-dividend sits a fraction of a percent lower in the file on every earlier day (Nov 28, 2026: COST and XOM were
    flagged on most days of the first baseline for exactly that). The file's bar is put back on the traded scale
    first, with file close / unadjusted close for that day (exactly 1 when nothing was adjusted)."""
    flagged, checked, worst = [], 0, 0.0
    if not bars.empty:
        t = bars["date"].dt.time
        bars = bars[(t >= REGULAR_OPEN) & (t < close_t)]
    day = daily_today.set_index("ticker")
    raw = raw_today.set_index("ticker")["close"] if raw_today is not None and not raw_today.empty else {}
    for tk, g in (bars.groupby("ticker") if not bars.empty else []):
        if tk not in day.index or len(g) < 12:
            continue
        g = g.sort_values("date")
        hi, lo, last = float(g["high"].max()), float(g["low"].min()), float(g["close"].iloc[-1])
        dh, dl = float(day.at[tk, "high"]), float(day.at[tk, "low"])
        dc = float(day.at[tk, "close"]) if "close" in day.columns else float("nan")
        rc = float(raw[tk]) if tk in raw else float("nan")
        k = dc / rc if (rc == rc and rc > 0 and dc == dc and dc > 0) else 1.0      # the dividend adjustment, if any
        checked += 1
        over = max(dh / k / hi - 1, 1 - dl / k / lo)
        if dc == dc and dc > 0 and last > 0:
            over = max(over, (abs(dc / k / last - 1) - (CHECK_TOL_CLOSE - CHECK_TOL)))   # the close gets a wider allowance
        if over > CHECK_TOL:
            flagged.append(tk)
            worst = max(worst, over)
    if checked < 8:
        status = "unknown"
    else:
        status = "mismatch" if len(flagged) >= max(CHECK_MIN_FLAGGED, checked * CHECK_SHARE) else "ok"
    return {"checked": checked, "flagged": sorted(flagged)[:12], "worst_pct": round(100 * worst, 2), "status": status}


CHECK_HISTORY = 40       # sessions of results kept in meta["session_check_history"]


def _close_time(day) -> dt.time:
    return dt.time(13, 0) if (cal and cal.is_early_close(pd.Timestamp(day).date())) else dt.time(16, 0)


def session_check(daily: pd.DataFrame, tickers: list[str], meta: dict, days, period: str = "5d"):
    """Do the daily bars for `days` describe the regular session only? Run for each day's final bars (and for the
    last 20 sessions at once with --mode sessioncheck, which every push of the pipeline does, so a baseline of
    ordinary days exists before the first night session). Writes meta["session_check"] (the newest day checked; the
    engine turns a mismatch for the last bar into a warning on every scan) and keeps each day's result in
    meta["session_check_history"]. Never raises."""
    days = sorted(pd.Timestamp(d).normalize() for d in (days if isinstance(days, (list, tuple, set)) else [days]))
    if not days:
        return
    try:
        import yfinance as yf
        have = set(tickers)
        sample = [t for t in CHECK_TICKERS if t in have]
        dd = pd.to_datetime(daily["date"]).dt.normalize()
        raw = yf.download(sample, period=period, interval="5m", prepost=False, group_by="ticker", threads=True,
                          progress=False, auto_adjust=False, timeout=30)
        bars = _long_from_yf(raw, sample)
        bar_day = bars["date"].dt.normalize() if not bars.empty else None
        try:  # the same days' daily closes without dividend adjustment (see compare_with_session)
            unadj = _long_from_yf(yf.download(sample, period=period, interval="1d", group_by="ticker", threads=True,
                                              progress=False, auto_adjust=False, timeout=30), sample)
            unadj_day = unadj["date"].dt.normalize() if not unadj.empty else None
        except Exception as e:
            errors.append(f"session check (unadjusted closes): {e!r}"[:160])
            unadj, unadj_day = pd.DataFrame(), None
        hist = {h["day"]: h for h in meta.get("session_check_history") or [] if isinstance(h, dict) and h.get("day")}
        res = None
        for day in days:
            d = daily[(dd == day) & (daily["ticker"].isin(sample))]
            if d.empty:
                continue
            res = compare_with_session(d, bars[bar_day == day] if bar_day is not None else bars, _close_time(day),
                                       unadj[unadj_day == day] if unadj_day is not None else None)
            key = str(day.date())
            hist[key] = {"day": key, **res}
            log(f"session check {key}: {res['status']}, {len(res['flagged'])} of {res['checked']} flagged {res['flagged']}")
        if res is not None:
            newest = max(hist)
            meta["session_check"] = dict(hist[newest])
            meta["session_check_history"] = [hist[k] for k in sorted(hist)][-CHECK_HISTORY:]
    except Exception as e:
        errors.append(f"session check: {e!r}"[:160])
        meta["session_check"] = {"day": str(days[-1].date()), "status": "unknown", "checked": 0, "flagged": []}


def mode_sessioncheck(out: pathlib.Path, tickers: list[str], meta: dict, now_et: dt.datetime):
    """The bar check for the last 20 finished sessions in the file."""
    p = out / "daily.csv.gz"
    if not p.exists():
        errors.append("session check: no daily file")
        return
    daily = pd.read_csv(p)
    daily = daily[daily["ticker"].isin(CHECK_TICKERS)].copy()
    daily["date"] = pd.to_datetime(daily["date"]).dt.normalize()
    done = now_et.date() if now_et.time() >= (dt.datetime.combine(now_et.date(), _close_time(now_et.date()))
                                              + dt.timedelta(minutes=20)).time() else now_et.date() - dt.timedelta(days=1)
    days = sorted(d for d in daily["date"].unique() if pd.Timestamp(d).date() <= done)[-20:]
    session_check(daily, tickers, meta, days, period="1mo")


# ----------------------------------------------------------------------------- modes

def mode_daily(out: pathlib.Path, tickers: list[str], meta: dict, now_et: dt.datetime,
               all_tickers: list[str] | None = None):
    """Daily bars for `tickers`. With all_tickers, `tickers` is a subset being added (new universe members):
    everyone else's rows are kept and the day's status flags are left alone."""
    partial = all_tickers is not None
    start = (now_et.date() - dt.timedelta(days=1150)).isoformat()
    log(f"daily{' (new members)' if partial else ''}: {len(tickers)} tickers from {start}")
    new, failed = yf_download(tickers, start=start, interval="1d")
    if failed:
        log(f"daily: {len(failed)} failed on Yahoo, trying Stooq")
        rec = []
        for t in failed[:80]:
            try:
                d = stooq_daily(t, start)
                if not d.empty:
                    rec.append(d)
            except Exception as e:
                errors.append(f"stooq {t}: {e!r}"[:120])
        if rec:
            new = pd.concat([new] + rec, ignore_index=True)
            got = set(pd.concat(rec)["ticker"])
            failed = [t for t in failed if t not in got]
    new = _started_bars(_clean(new), now_et)
    old_p = out / "daily.csv.gz"
    old = pd.read_csv(old_p) if old_p.exists() else pd.DataFrame()
    have = set(new["ticker"]) if not new.empty else set()
    coverage = len(have) / max(1, len(tickers))
    if partial:
        if new.empty:
            errors.append(f"daily (new members): none of {len(tickers)} fetched")
            return
        keep = old[old["ticker"].isin(set(all_tickers) - have)] if not old.empty else old
        new = pd.concat([new, _clean(keep)], ignore_index=True) if len(keep) else new
        new.to_csv(old_p, index=False, compression="gzip")
        meta.update({"daily_tickers": int(new["ticker"].nunique()), "daily_added": sorted(have)[:60],
                     "daily_added_n": len(have)})
        log(f"daily (new members): added {len(have)} of {len(tickers)}")
        return
    if coverage < 0.6 and not old.empty:
        errors.append(f"daily coverage {coverage:.0%}: kept previous file")
        meta["daily_status"] = "kept_previous"
        return
    if not old.empty:
        keep = old[old["ticker"].isin(set(tickers) - have)]
        if len(keep):
            new = pd.concat([new, _clean(keep)], ignore_index=True)
    new.to_csv(old_p, index=False, compression="gzip")
    last = new["date"].max()
    meta.update({"daily_last_date": str(pd.Timestamp(last).date()), "daily_tickers": int(new["ticker"].nunique()),
                 "daily_failed": failed[:50], "daily_status": "ok" if coverage >= 0.9 else "partial",
                 "daily_updated_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")})
    # final bars are reliable ~20 minutes after the close
    close_t = dt.time(13, 0) if (cal and cal.is_early_close(now_et.date())) else dt.time(16, 0)
    if pd.Timestamp(last).date() == now_et.date() and now_et.time() >= (dt.datetime.combine(now_et.date(), close_t)
                                                                         + dt.timedelta(minutes=20)).time():
        meta["daily_final_for"] = str(now_et.date())
        session_check(new, tickers, meta, now_et.date())
    log(f"daily: wrote {len(new)} rows, last {last}, coverage {coverage:.0%}")


def mode_intraday(out: pathlib.Path, tickers: list[str], meta: dict, now_et: dt.datetime):
    log("intraday snapshot")
    df, failed = yf_download(tickers, period="5d", interval="1d")
    df = _clean(df)
    if df.empty:
        errors.append("intraday: no data")
        return
    today = pd.Timestamp(now_et.date())
    snap = df[df["date"] == today].copy()
    if snap.empty:
        errors.append("intraday: no bar for today yet")
        return
    snap["asof"] = now_et.isoformat(timespec="minutes")
    snap.to_csv(out / "intraday.csv", index=False)
    meta.update({"intraday_asof": now_et.isoformat(timespec="minutes"), "intraday_tickers": int(len(snap))})
    log(f"intraday: {len(snap)} tickers")


def mode_premarket(out: pathlib.Path, tickers: list[str], meta: dict, now_et: dt.datetime):
    log("pre-market snapshot")
    import yfinance as yf

    rows = []
    for i in range(0, len(tickers), BATCH):
        batch = [t for t in tickers[i:i + BATCH] if not t.startswith("^")]
        for attempt in range(3):
            try:
                df = yf.download(batch, period="1d", interval="5m", prepost=True, group_by="ticker",
                                 threads=True, progress=False, auto_adjust=False, timeout=30)
                lg = _long_from_yf(df, batch)
                break
            except Exception as e:
                errors.append(f"premarket batch {i}: {e!r}"[:160])
                lg = pd.DataFrame()
                time.sleep(4 * (attempt + 1))
        if lg.empty:
            continue
        # _long_from_yf normalised timestamps to naive ET. Only this morning's bars before the open count: with a
        # night session, "1d" of extended-hours bars can begin the evening before (9:00 PM ET), and a ticker with
        # no trade yet today must not show yesterday's pre-market price as this morning's.
        today = pd.Timestamp(now_et.date())
        for t, g in lg.groupby("ticker"):
            g = g[(g["date"].dt.normalize() == today) & (g["date"].dt.time < REGULAR_OPEN)]
            if g.empty:
                continue
            rows.append({"ticker": t, "pm_last": round(float(g["close"].iloc[-1]), 4),
                         "pm_high": round(float(g["high"].max()), 4), "pm_low": round(float(g["low"].min()), 4),
                         "pm_volume": int(pd.to_numeric(g["volume"], errors="coerce").fillna(0).sum()),
                         "asof": now_et.isoformat(timespec="minutes")})
        time.sleep(1)
    if rows:
        pd.DataFrame(rows).to_csv(out / "premarket.csv", index=False)
        meta.update({"premarket_asof": now_et.isoformat(timespec="minutes"), "premarket_tickers": len(rows)})
    log(f"pre-market: {len(rows)} tickers")


def _nasdaq_day(day: dt.date) -> list[dict]:
    url = f"https://api.nasdaq.com/api/calendar/earnings?date={day.isoformat()}"
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json, text/plain, */*",
                                               "Origin": "https://www.nasdaq.com", "Referer": "https://www.nasdaq.com/"})
    with urllib.request.urlopen(req, timeout=30) as r:
        js = json.loads(r.read().decode())
    return ((js or {}).get("data") or {}).get("rows") or []


def mode_earnings(out: pathlib.Path, stocks: list[str], meta: dict, now_et: dt.datetime):
    log("earnings calendar")
    res: dict[str, dict] = {}
    day, days, hits = now_et.date() - dt.timedelta(days=7), 0, 0
    want = set(stocks)
    while days < 32:
        if day.weekday() < 5:
            for attempt in range(3):
                try:
                    rows = _nasdaq_day(day)
                    for r in rows:
                        s = (r.get("symbol") or "").upper().replace(".", "-")
                        if s in want:
                            hits += 1
                            when = {"time-pre-market": "bmo", "time-after-hours": "amc"}.get(r.get("time"), "?")
                            ent = res.setdefault(s, {})
                            if day >= now_et.date():
                                ent.setdefault("next", day.isoformat())
                                ent.setdefault("when", when)
                            else:
                                ent["last"] = day.isoformat()
                    break
                except Exception as e:
                    if attempt == 2:
                        errors.append(f"nasdaq earnings {day}: {e!r}"[:160])
                    time.sleep(3 * (attempt + 1))
            time.sleep(0.6)
        day += dt.timedelta(days=1)
        days += 1
    source = "nasdaq"
    if hits < 40:  # Nasdaq blocked or broken: fall back to Yahoo per ticker
        source = "yahoo"
        import yfinance as yf

        def one(t):
            try:
                c = yf.Ticker(t).calendar
                d = c.get("Earnings Date") if isinstance(c, dict) else None
                if d:
                    d0 = d[0] if isinstance(d, (list, tuple)) else d
                    return t, {"next": pd.Timestamp(d0).date().isoformat(), "when": "?"}
            except Exception:
                return t, None
            return t, None

        with cf.ThreadPoolExecutor(6) as ex:
            for t, v in ex.map(one, stocks):
                if v and v["next"] >= now_et.date().isoformat():
                    res[t] = v
    (out / "earnings.json").write_text(json.dumps({"asof": now_et.isoformat(timespec="minutes"),
                                                   "source": source, "tickers": res}, indent=0))
    meta.update({"earnings_asof": now_et.isoformat(timespec="minutes"), "earnings_source": source,
                 "earnings_count": len(res)})
    log(f"earnings: {len(res)} tickers via {source}")


def mode_history(out: pathlib.Path, tickers: list[str], meta: dict, now_et: dt.datetime):
    log("history rebuild from 2008")
    df, failed = yf_download(tickers, start="2008-01-01", interval="1d")
    df = _started_bars(_clean(df), now_et)
    if df.empty or df["ticker"].nunique() < 0.6 * len(tickers):
        errors.append("history: too little data, kept previous")
        return
    for c in ["open", "high", "low", "close"]:
        df[c] = df[c].astype("float32")
    df = df.sort_values(["ticker", "date"])
    # split by period so no single file nears GitHub's 50 MB warning size
    for old_f in out.glob("history*.parquet"):
        old_f.unlink()
    yr = df["date"].dt.year
    for a, b in ((2008, 2010), (2011, 2013), (2014, 2016), (2017, 2019), (2020, 2022), (2023, 2100)):
        name = f"history_{a}_{'now' if b == 2100 else b}.parquet"
        df[(yr >= a) & (yr <= b)].to_parquet(out / name, index=False, compression="zstd")
    meta.update({"history_asof": now_et.isoformat(timespec="minutes"), "history_tickers": int(df["ticker"].nunique()),
                 "history_failed": failed[:50]})
    log(f"history: {len(df)} rows, {df['ticker'].nunique()} tickers")


# ----------------------------------------------------------------------------- driver

def plan_auto(now_et: dt.datetime, meta: dict, out: pathlib.Path) -> list[str]:
    modes = []
    d, t = now_et.date(), now_et.time()
    trading = cal.is_trading_day(d) if cal else d.weekday() < 5
    close_t = dt.time(13, 0) if (cal and cal.is_early_close(d)) else dt.time(16, 0)
    hist_age = None
    if meta.get("history_asof"):
        hist_age = (now_et - dt.datetime.fromisoformat(meta["history_asof"])).days
    if not list(out.glob("history*.parquet")) or (hist_age is not None and hist_age >= 7):
        modes.append("history")
    if not (out / "daily.csv.gz").exists():
        modes.append("daily")
    if trading and dt.time(4, 0) <= t < dt.time(9, 30):
        modes.append("premarket")
    elif trading and dt.time(9, 30) <= t < close_t:
        modes.append("intraday")
    if trading and t >= dt.time(close_t.hour, 10) and meta.get("daily_final_for") != str(d):
        modes.append("daily")
    if meta.get("earnings_asof", "")[:10] != str(d) and t >= dt.time(16, 10):
        modes.append("earnings")
    if not trading and meta.get("daily_last_date") and cal:
        exp = cal.prev_trading_day(d)
        if meta["daily_last_date"] < str(exp):
            modes.append("daily")
    seen = []
    for m in modes:
        if m not in seen:
            seen.append(m)
    return seen


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", default="auto")
    ap.add_argument("--out", default="out")
    ap.add_argument("--universe", default=os.environ.get("UNIVERSE") or "", help="core | wide (default: universe.DEFAULT_MODE)")
    a = ap.parse_args()
    out = pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    now_et = dt.datetime.now(ET)
    meta_p = out / "meta.json"
    meta = json.loads(meta_p.read_text()) if meta_p.exists() else {}
    umode = (a.universe or "").strip().lower()
    umode = umode if umode in ("core", "wide") else U.DEFAULT_MODE
    uni_p = out / "universe.json"
    try:
        prev_u = json.loads(uni_p.read_text()) if uni_p.exists() else {}
    except Exception:
        prev_u = {}
    today = str(now_et.date())
    if prev_u.get("items") and prev_u.get("built") == today and prev_u.get("mode") == umode and a.mode not in ("all", "universe"):
        items = prev_u["items"]  # the list is screened once a day, on the day's first pass
    else:
        items = U.build(uni_p, mode=umode, today=today, daily_path=out / "daily.csv.gz")
        st = dict(U.build.last_stats)
        uni_p.write_text(json.dumps({"asof": now_et.isoformat(timespec="minutes"), "built": today, "mode": umode,
                                     "stats": st, "items": items}))
        meta["universe_built"] = today
        meta["universe_mode"] = umode
        meta["universe_stats"] = {k: v for k, v in st.items() if k not in ("added_tickers", "dropped_tickers")}
        meta["universe_added"] = st.get("added_tickers", [])
        meta["universe_dropped"] = st.get("dropped_tickers", [])
        log(f"universe ({umode}): {len(items)} tickers, {json.dumps(meta['universe_stats'])}")
    tickers = [i["ticker"] for i in items]
    stocks = [i["ticker"] for i in items if i["type"] == "stock"]
    if a.mode == "auto":
        modes = plan_auto(now_et, meta, out)
    elif a.mode == "all":
        modes = (["history", "daily", "earnings"] + (["intraday"] if cal and cal.market_phase() == "open" else [])
                 + ["sessioncheck"])
    else:
        modes = [m.strip() for m in a.mode.split(",")]
    modes = [m for m in modes if m != "universe"]
    # new universe members have no bars yet: fetch theirs now, so they can be scanned today
    if (out / "daily.csv.gz").exists() and "daily" not in modes and "history" not in modes:
        try:
            have = set(pd.read_csv(out / "daily.csv.gz", usecols=["ticker"])["ticker"].unique())
            new_members = [t for t in tickers if t not in have]
            if new_members:
                mode_daily(out, new_members, meta, now_et, all_tickers=tickers)
        except Exception as e:
            errors.append(f"new-member bars: {e!r}"[:200])
    log(f"now {now_et:%Y-%m-%d %H:%M} ET, modes {modes}, universe {len(tickers)} ({umode})")
    for m in modes:
        try:
            {"daily": lambda: mode_daily(out, tickers, meta, now_et),
             "intraday": lambda: mode_intraday(out, tickers, meta, now_et),
             "premarket": lambda: mode_premarket(out, tickers, meta, now_et),
             "earnings": lambda: mode_earnings(out, stocks, meta, now_et),
             "sessioncheck": lambda: mode_sessioncheck(out, tickers, meta, now_et),
             "history": lambda: mode_history(out, tickers, meta, now_et)}[m]()
        except Exception as e:
            errors.append(f"{m} crashed: {e!r}"[:300])
            traceback.print_exc()
    meta.update({"generated_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                 "generated_et": now_et.isoformat(timespec="minutes"), "modes_run": modes,
                 "universe": len(tickers), "errors": errors[-40:], "version": 1})
    meta_p.write_text(json.dumps(meta, indent=1))
    (out / "README.md").write_text("Swing Desk market-data branch. Rewritten on every run (single commit).\n")
    log("done", json.dumps({k: meta.get(k) for k in ("daily_last_date", "intraday_asof", "earnings_count")}))
    # signal to the workflow whether anything changed
    print(f"::notice::modes={','.join(modes) or 'none'} errors={len(errors)}")


if __name__ == "__main__":
    main()
