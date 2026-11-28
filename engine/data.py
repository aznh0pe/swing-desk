"""Market-data access for the engine.

Data lives on the `data` branch of the user's swing-desk GitHub repo, refreshed by
the market-data GitHub Action. Everything here is defensive: retries, fallbacks,
schema checks and staleness detection so a scan never dies on bad input.
"""
from __future__ import annotations

import gzip
import io
import json
import os
import pathlib
import shutil
import subprocess
import time
import urllib.request

import numpy as np
import pandas as pd

from . import calendar as cal

FIELDS = ["open", "high", "low", "close", "volume"]
DATA_FILES = [
    "daily.csv.gz", "intraday.csv", "premarket.csv", "earnings.json",
    "universe.json", "meta.json",
]


# --------------------------------------------------------------------------- fetch

def _run(cmd, timeout=180):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def fetch_branch(repo: str, branch: str, dest: str, files: list[str] | None = None,
                 attempts: int = 4) -> dict:
    """Shallow-clone `branch` of `repo` ("owner/name") into dest.

    Falls back to raw.githubusercontent.com per-file downloads. Returns a report
    dict; raises only if nothing usable could be fetched.
    """
    dest_p = pathlib.Path(dest)
    report = {"method": None, "attempts": 0, "errors": []}
    url = f"https://github.com/{repo}.git"
    for i in range(attempts):
        report["attempts"] += 1
        if dest_p.exists():
            shutil.rmtree(dest_p, ignore_errors=True)
        try:
            r = _run(["git", "clone", "--depth", "1", "--single-branch", "--branch", branch,
                      url, str(dest_p)], timeout=300)
            if r.returncode == 0:
                report["method"] = "git"
                return report
            report["errors"].append(r.stderr.strip()[-300:])
        except Exception as e:  # timeout etc.
            report["errors"].append(repr(e)[:300])
        time.sleep(min(30, 3 * 2 ** i))
    # raw fallback
    dest_p.mkdir(parents=True, exist_ok=True)
    got = 0
    for f in files or DATA_FILES:
        raw = f"https://raw.githubusercontent.com/{repo}/{branch}/{f}"
        for i in range(3):
            try:
                with urllib.request.urlopen(raw, timeout=120) as resp:
                    (dest_p / f).parent.mkdir(parents=True, exist_ok=True)
                    (dest_p / f).write_bytes(resp.read())
                got += 1
                break
            except Exception as e:
                report["errors"].append(f"{f}: {e!r}"[:200])
                time.sleep(2 * (i + 1))
    if got == 0:
        raise RuntimeError(f"Could not fetch branch {branch} of {repo}: {report['errors'][-3:]}")
    report["method"] = f"raw({got} files)"
    return report


# --------------------------------------------------------------------------- load

def _read_json(path, default=None):
    try:
        return json.loads(pathlib.Path(path).read_text())
    except Exception:
        return default


def load_meta(d):
    return _read_json(pathlib.Path(d) / "meta.json", {}) or {}


# Nov 25, 2026: the 5:21 AM scan crashed ("cannot reindex on an axis with duplicate labels") because that day's
# universe file listed IBIT twice: as a core ETF ("Bitcoin") and as an extension-tier stock (the Nasdaq screener
# lists the fund as a stock). One ticker must be one row everywhere the engine indexes by ticker, so the list is
# de-duplicated here, on read, whatever wrote it: the core entry wins over the extension tier (core is what every
# rule and bar is calibrated on), then a fund or index entry over a "stock" one, then the first. The builder
# (pipeline/universe.py) no longer writes duplicates either; this is the second lock.
_TYPE_RANK = {"etf": 0, "etf_lev": 0, "index": 0, "stock": 1}


def universe_items(d) -> tuple[list[dict], list[dict]]:
    """The universe file's items with one entry per ticker, and the entries dropped as duplicates."""
    js = _read_json(pathlib.Path(d) / "universe.json", None) or {}
    raw = [i for i in (js.get("items") or []) if isinstance(i, dict) and i.get("ticker")]
    best: dict[str, int] = {}
    for n, i in enumerate(raw):
        t = i["ticker"]
        key = (0 if (i.get("tier") or "core") != "ext" else 1, _TYPE_RANK.get(i.get("type"), 1), n)
        if t not in best:
            best[t] = n
        else:
            j = raw[best[t]]
            kj = (0 if (j.get("tier") or "core") != "ext" else 1, _TYPE_RANK.get(j.get("type"), 1), best[t])
            if key < kj:
                best[t] = n
    keep = set(best.values())
    items = [i for n, i in enumerate(raw) if n in keep]
    dropped = [{"ticker": i["ticker"], "tier": i.get("tier") or "core", "type": i.get("type"), "name": i.get("name")}
               for n, i in enumerate(raw) if n not in keep]
    return items, dropped


def duplicates_note(dropped: list[dict]) -> str | None:
    if not dropped:
        return None
    tks = sorted({d["ticker"] for d in dropped})
    return (f"The universe list named {', '.join(tks[:8])}{' ...' if len(tks) > 8 else ''} twice; the scan kept one entry "
            f"for each (the core list's) and dropped {len(dropped)} duplicate{'s' if len(dropped) != 1 else ''}.")


def load_universe(d) -> pd.DataFrame:
    items, _ = universe_items(d)
    if items:
        u = pd.DataFrame(items)
    else:  # fall back to whatever is in the price file
        u = pd.DataFrame(columns=["ticker", "name", "type", "sector", "sector_etf"])
    for c in ["name", "type", "sector", "sector_etf"]:
        if c not in u:
            u[c] = None
    # the wide universe: "core" (the list every rule and bar is calibrated on) or "ext" (the daily-screened
    # extension tier, see pipeline/universe.py). A list without tiers is all core.
    if "tier" not in u:
        u["tier"] = "core"
    u["tier"] = u["tier"].where(u["tier"].isin(["core", "ext"]), "core")
    return u.set_index("ticker", drop=False)


def tier_tickers(d, tier: str = "core") -> list[str] | None:
    """Tickers of one tier, or None when the universe file has no tiers (then every ticker is core)."""
    items, _ = universe_items(d)
    if not any((i or {}).get("tier") == "ext" for i in items):
        return None
    return [i["ticker"] for i in items if (i.get("tier") or "core") == tier]


def universe_info(d) -> dict:
    """What the scan covered, for the scan record and the dashboard: sizes by tier and today's list changes."""
    js = _read_json(pathlib.Path(d) / "universe.json", None) or {}
    items, dropped = universe_items(d)
    meta = load_meta(d)
    stats = js.get("stats") or meta.get("universe_stats") or {}
    ext = [i for i in items if (i or {}).get("tier") == "ext"]
    live = [i for i in items if (i or {}).get("type") != "index" and not (i or {}).get("twin_of")]
    out = {"n": len(live), "core": len([i for i in live if i.get("tier") != "ext"]),
           "ext": len([i for i in live if i.get("tier") == "ext"]),
           "ext_stocks": len([i for i in ext if i.get("type") == "stock"]),
           "mode": js.get("mode") or ("wide" if ext else "core"), "built": js.get("built"),
           "source": stats.get("source"), "added": int(stats.get("added") or 0), "dropped": int(stats.get("dropped") or 0),
           "added_tickers": list(stats.get("added_tickers") or [])[:40],
           "dropped_tickers": list(stats.get("dropped_tickers") or [])[:40],
           # smaller companies on the list because the market is trading them heavily right now (pipeline/universe.py)
           "trending": int(stats.get("trending") or 0), "trending_tickers": list(stats.get("trending_tickers") or [])[:40]}
    if dropped:
        out["duplicates"] = sorted({x["ticker"] for x in dropped})[:40]
    return out


def load_earnings(d) -> dict:
    js = _read_json(pathlib.Path(d) / "earnings.json", {}) or {}
    return js.get("tickers", {})


def _clean_long(df: pd.DataFrame) -> pd.DataFrame:
    df = df.rename(columns={c: c.strip().lower() for c in df.columns})
    need = {"date", "ticker", "open", "high", "low", "close"}
    if not need.issubset(df.columns):
        raise ValueError(f"price file missing columns: {need - set(df.columns)}")
    if "volume" not in df:
        df["volume"] = np.nan
    df["date"] = pd.to_datetime(df["date"]).dt.normalize()
    for c in FIELDS:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df.dropna(subset=["close"])
    df = df[(df["close"] > 0) & (df["high"] >= df["low"])]
    # repair OHLC inconsistencies instead of dropping
    df["high"] = df[["high", "open", "close"]].max(axis=1)
    df["low"] = df[["low", "open", "close"]].min(axis=1)
    df = df.drop_duplicates(["date", "ticker"], keep="last")
    return df


def read_prices(path) -> pd.DataFrame:
    path = pathlib.Path(path)
    if path.suffix == ".parquet":
        df = pd.read_parquet(path)
    else:
        df = pd.read_csv(path)
    return _clean_long(df)


def to_wide(long_df: pd.DataFrame) -> dict[str, pd.DataFrame]:
    out = {}
    for f in FIELDS:
        w = long_df.pivot(index="date", columns="ticker", values=f).sort_index()
        out[f] = w.astype("float64")
    # keep only tickers that have closes
    cols = out["close"].columns[out["close"].notna().any()]
    out = {k: v[cols] for k, v in out.items()}
    # drop phantom sessions (market holidays where the feed returned a stray bar for a few
    # tickers): a session needs at least half of the tickers that traded around it
    cnt = out["close"].notna().sum(axis=1)
    typical = cnt.rolling(21, center=True, min_periods=5).median()
    keep = cnt >= 0.5 * typical
    if len(cnt):
        keep &= pd.Series([cal.is_trading_day(d) for d in out["close"].index], index=cnt.index)
    out = {k: v[keep] for k, v in out.items()}
    # bridge isolated missing bars (halts, feed gaps) so rolling windows don't go blank
    for f in ("open", "high", "low", "close"):
        out[f] = out[f].ffill(limit=3)
    out["volume"] = out["volume"].fillna(0)
    return out


def load_daily(d) -> dict[str, pd.DataFrame]:
    return to_wide(read_prices(pathlib.Path(d) / "daily.csv.gz"))


def load_history(d, tier: str | None = "core") -> dict[str, pd.DataFrame]:
    """The long history (2008-now). tier="core" (the default) loads the tier every rule, model and bar is
    calibrated on; tier=None loads every ticker (the weekly tier check replays the live setup on all of them)."""
    p = pathlib.Path(d)
    parts = sorted(p.glob("history*.parquet")) or sorted(p.glob("history*.csv.gz"))
    if not parts:
        raise FileNotFoundError("no history file in " + str(p))
    keep = tier_tickers(d, tier) if tier else None
    frames = []
    for f in parts:
        if f.suffix == ".parquet":
            df = None
            if keep is not None:
                try:
                    df = pd.read_parquet(f, filters=[("ticker", "in", keep)])
                except Exception:
                    df = None
            df = pd.read_parquet(f) if df is None else df
        else:
            df = pd.read_csv(f)
        if keep is not None:
            df = df[df["ticker"].isin(set(keep))]
        frames.append(df)
    return to_wide(_clean_long(pd.concat(frames, ignore_index=True)))


def load_intraday(d) -> pd.DataFrame | None:
    p = pathlib.Path(d) / "intraday.csv"
    if not p.exists():
        return None
    try:
        df = pd.read_csv(p)
        if df.empty:
            return None
        return _clean_long(df).assign(asof=df.get("asof"))
    except Exception:
        return None


def load_premarket(d) -> pd.DataFrame | None:
    p = pathlib.Path(d) / "premarket.csv"
    if not p.exists():
        return None
    try:
        df = pd.read_csv(p)
        return df.set_index("ticker") if not df.empty else None
    except Exception:
        return None


def append_partial_bar(wide: dict, intra: pd.DataFrame | None) -> tuple[dict, bool]:
    """Add/replace today's partial bar from the intraday snapshot."""
    if intra is None or intra.empty:
        return wide, False
    day = intra["date"].max()
    snap = intra[intra["date"] == day].set_index("ticker")
    last = wide["close"].index.max()
    if day < last:
        return wide, False
    out = {}
    for f in FIELDS:
        w = wide[f]
        if day > last:
            w = pd.concat([w, pd.DataFrame(index=[day], columns=w.columns, dtype="float64")])
        else:
            w = w.copy()
        vals = snap[f].reindex(w.columns)
        mask = vals.notna()
        w.loc[day, mask[mask].index] = vals[mask].values
        out[f] = w
    # tickers with no snapshot keep NaN for the partial day -> forward-fill close-like fields
    for f in ["open", "high", "low", "close"]:
        out[f].iloc[-1] = out[f].iloc[-1].fillna(out["close"].iloc[-2])
    out["volume"].iloc[-1] = out["volume"].iloc[-1].fillna(0)
    return out, True


def drop_unfinished_bars(wide: dict, last_done) -> tuple[dict, list[str]]:
    """Leave out daily bars dated after the last finished regular session.

    A day's bar counts only once its regular session is over (the pre-close scan adds today's partial bar itself,
    from the intraday snapshot). From Dec 6, 2026 the consolidated tape's trade date rolls at 9:00 PM ET, when the
    night session opens, so a source may carry a bar dated tomorrow, or today before the open, that holds
    night-session prices rather than a day's range. The feed drops such bars when it fetches (pipeline/fetch_data.py);
    this is the same guard on read, so a bad file can cost a note, never a wrong indicator."""
    idx = wide["close"].index
    cut = pd.Timestamp(last_done)
    late = idx[idx > cut]
    if not len(late):
        return wide, []
    return {k: v.loc[v.index <= cut] for k, v in wide.items()}, [str(pd.Timestamp(d).date()) for d in late]


def session_check_note(meta: dict, last_bar) -> str | None:
    """The feed compares each final daily bar with the regular session's own 5-minute bars for a sample of the most
    traded tickers (pipeline/fetch_data.py session_check). A mismatch means the source's daily bars have started to
    include prices from outside the regular session."""
    sc = (meta or {}).get("session_check") or {}
    if sc.get("status") != "mismatch" or str(sc.get("day")) != str(last_bar):
        return None
    fl = sc.get("flagged") or []
    return (f"Bar check: for {len(fl)} of {sc.get('checked')} of the most traded tickers ({', '.join(fl[:6])}"
            f"{'...' if len(fl) > 6 else ''}) the daily high or low for {sc.get('day')} lies outside the regular "
            "session's own range, so the feed's daily bars may include extended-hours or overnight prices. Check "
            "prices in your broker before acting, and tell Claude in the Swing Desk chat.")


# --------------------------------------------------------------------------- health

def data_health(wide: dict, meta: dict, mode: str, now=None) -> dict:
    now = now or cal.now_pt()
    notes, status = [], "ok"
    last = wide["close"].index.max().date()
    expected = cal.last_completed_session(now)
    lag = cal.trading_days_between(last, expected)
    if lag > 0:
        status = "stale"
        notes.append(f"Latest daily bar is {last}, expected {expected} ({lag} session(s) behind).")
    coverage = wide["close"].iloc[-1].notna().mean()
    if coverage < 0.85:
        status = "degraded" if status == "ok" else status
        notes.append(f"Only {coverage:.0%} of tickers have a bar for {last}.")
    sc_note = session_check_note(meta, last)
    if sc_note:
        status = "degraded" if status == "ok" else status
        notes.append(sc_note)
    gen = meta.get("generated_utc")
    if gen:
        try:
            age_min = (pd.Timestamp.now(tz="UTC") - pd.Timestamp(gen)).total_seconds() / 60
            notes.append(f"Data feed last refreshed {age_min:.0f} min ago.")
        except Exception:
            pass
    return {"status": status, "last_bar": str(last), "expected_bar": str(expected),
            "sessions_behind": int(lag), "coverage": round(float(coverage), 3), "notes": notes}
