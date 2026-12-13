"""23/5 trading: when to buy and sell, measured every day.

The owner, Dec 4, 2026, two days before US stocks began trading 23 hours a day: "make sure you monitor this change
... monitor, track, and record how this performs because you need to make sure to learn if you need to calibrate any
of the strategies based on timing of entries and exits to whichever is most optimal ... provide daily updates during
the summary piece of what you're learning and finding so far and if any calibration you're planning to make".

From Sunday Dec 6, 2026, 9 PM ET, Nasdaq, NYSE Arca and Cboe trade a night session (9 PM to 4 AM ET, Sunday night
to Thursday night) beside the pre-market (4 to 9:30 AM), the regular session and after hours (to 8 PM). The
strategies' signals are built on regular-session daily bars and the official open and close, which do not change.
What can change is WHEN an order does best, so the desk measures it on its own setups, every daily review:

  market   how much of each day's trading happens in each session on the desk's list, and how far prices move
           overnight (in units of each ticker's average day range), from the session summaries the data feed keeps
           (pipeline/fetch_data.py mode_sessions: sessions/sessions_<YYYY-MM>.parquet);
  timing   every setup the desk sent (A+ and top-ups) graded as sent, which is the regular-hours rule every email
           states (scan.SESSION_RULE), and graded again with other timings, on the same prices:
             buy_ext         the buy limit also working overnight and pre-market before each regular session, and
                             after hours (a limit that trades through fills at the better of the session's first
                             price and the limit, as in the backtest);
             targets_ext     the profit target also working outside regular hours (stops regular hours only);
             both_ext        the target and the stop working outside regular hours;
             buy_targets_ext the buy and the target working outside regular hours.
           Inside one session a stop is assumed to come before a target (the cautious reading), as the backtest does
           within a day. "As sent" is shadow_outcome exactly (tests/test_timing_study.py holds them equal).

The rule for changing a timing (written Dec 4, 2026; the owner delegated these decisions to data on Dec 3): a timing
replaces "as sent" only when, on the setups sent since the night session began (Dec 7, 2026),
  1. there are at least 30 graded setups both ways and 20 sessions;
  2. it wins at least as often (win rate first) AND makes at least as much per trade, and is clearly better on one
     of them (2 points of win rate, or 0.15% a trade);
  3. it holds in both halves of that period (not worse on win rate by more than 1 point in either half);
  4. it does not lower the A+ win rate.
The pre-launch record (pre-market and after hours only) is shown beside it as a reference. The review never changes
a rule by itself: a timing that passes is proposed in the owner's evening summary, then changed through the chat
(the email's order instructions, scan.SESSION_RULE, and the tests), and recorded.
"""
from __future__ import annotations

import base64
import datetime as dt
import json
import math
import pathlib
import zlib

import numpy as np
import pandas as pd

from . import calendar as cal

SESSIONS_DIR = "sessions"
LOAD_MONTHS = 5                 # session summaries a review reads (setups graded in the last ~100 sessions)
VARIANTS = ("as_sent", "buy_ext", "targets_ext", "both_ext", "buy_targets_ext")
VARIANT_LABEL = {"as_sent": "as sent (regular hours only)",
                 "buy_ext": "buy orders also working overnight, pre-market and after hours",
                 "targets_ext": "targets also working outside regular hours",
                 "both_ext": "targets and stops also working outside regular hours",
                 "buy_targets_ext": "buys and targets also working outside regular hours"}
_MODES = {"as_sent": ("regular", "regular"), "buy_ext": ("extended", "regular"), "targets_ext": ("regular", "targets"),
          "both_ext": ("regular", "both"), "buy_targets_ext": ("extended", "targets")}
MIN_GRADED, MIN_SESSIONS = 30, 20
WIN_EDGE, RET_EDGE, HALF_SLACK = 0.02, 0.0015, 0.01
KEEP_SETUP_DAYS = 180           # per-setup rows older than this fold into monthly tallies (nothing is lost)

# Dec 7, 2026: learning/timing was 183 KB (71% of what one document may hold) after its first full reading: every
# covered setup's timings are kept for KEEP_SETUP_DAYS, about 420 bytes a setup at about 19 setups a session, close
# to 1 MB at full length. So the setups live in one compressed document per month of the setup's date
# (learning/timing_<YYYY-MM>: packed_z, which portfolio.load_collection unpacks; about 50 KB a month at today's pace) and
# learning/timing keeps everything else (the folded months, the days, the summary, the verdict, the lines) and the
# list of its parts. Readers merge them (merge_timing). The daily review writes the head and every part whose setups
# changed in one batch, a part that folding emptied included, so a folded setup is never counted twice; if a part the
# head lists is missing from the export, nothing is written and the saved copy stays whole (timing_writes).
TIMING_HEAD = "timing"
TIMING_PART = "timing_"


def _packed(payload: dict) -> dict:
    raw = json.dumps(payload, separators=(",", ":"), default=str).encode()
    return {"packed_z": base64.b64encode(zlib.compress(raw, 9)).decode(), "packed_keys": sorted(payload)}


def merge_timing(learning: dict | None) -> dict | None:
    """learning/timing as one document: the head with the setups of every monthly part (a whole document, as saved
    before Dec 7, 2026, reads as it is). learning: {doc id: {"doc", "version"}}, portfolio.load_collection's form."""
    learning = learning or {}
    head = (learning.get(TIMING_HEAD) or {}).get("doc")
    if not head:
        return None
    doc = {k: v for k, v in head.items() if k != "parts"}
    setups = dict(head.get("setups") or {})
    for did in sorted(learning):
        if did.startswith(TIMING_PART):
            setups.update(((learning[did] or {}).get("doc") or {}).get("setups") or {})
    doc["setups"] = setups
    return doc


def timing_months(doc: dict) -> dict:
    """{month: {setup id: row}} by the month of each setup's date."""
    out = {}
    for sid, r in (doc.get("setups") or {}).items():
        out.setdefault(str((r or {}).get("d") or "")[:7] or "undated", {})[sid] = r
    return out


def timing_writes(doc: dict, learning: dict | None) -> tuple[dict, dict, list]:
    """(head, {part id: part document} to write, problems) for a reading made from merge_timing(learning). The parts
    to write are those whose setups differ from the saved ones, a saved part now empty included. A part the saved
    head lists but the export does not hold is a problem, and then nothing is to be written."""
    learning = learning or {}
    months = timing_months(doc)
    head = {k: v for k, v in doc.items() if k != "setups"}
    head["parts"] = {f"{TIMING_PART}{m}": len(s) for m, s in sorted(months.items())}
    saved_head = (learning.get(TIMING_HEAD) or {}).get("doc") or {}
    missing = sorted(p for p in (saved_head.get("parts") or {}) if p not in learning)
    if missing:
        return head, {}, [f"23/5 timing study not saved: the export has no {', '.join('learning/' + p for p in missing)}, "
                          "which learning/timing lists, so the saved copy was kept whole. Tell Claude in the Swing Desk chat."]
    saved = {did: ((v or {}).get("doc") or {}).get("setups") or {} for did, v in learning.items() if did.startswith(TIMING_PART)}
    parts = {}
    for pid in sorted(set(head["parts"]) | set(saved)):
        m = pid[len(TIMING_PART):]
        setups = months.get(m) or {}
        if pid in saved and saved[pid] == json.loads(json.dumps(setups, default=str)):
            continue
        parts[pid] = {"id": pid, "kind": "timing_setups", "month": m, "count": len(setups), **_packed({"setups": setups})}
    return head, parts, []


# ----------------------------------------------------------------------------- the session summaries
def load(data_dir, months: int = LOAD_MONTHS) -> pd.DataFrame:
    d = pathlib.Path(data_dir) / SESSIONS_DIR
    files = sorted(d.glob("sessions_*.parquet")) if d.exists() else []
    if not files:
        return pd.DataFrame(columns=["date", "ticker", "session", "open", "high", "low", "close", "volume", "bars"])
    df = pd.concat([pd.read_parquet(p) for p in files[-months:]], ignore_index=True)
    df["date"] = pd.to_datetime(df["date"]).dt.normalize()
    return df


BASIS_SNAP = 0.002      # a 5-day median close ratio within 0.2% of 1 is the same basis: the 4 PM auction is noise


def basis(df: pd.DataFrame, ind: dict) -> pd.Series:
    """(ticker, date) -> the factor that puts a session's prices on the daily file's basis.

    The daily bars are adjusted for dividends and splits paid since (the feed downloads them adjusted); the session
    bars are the prices that traded. So a stock that has paid a dividend or split since a date trades at a different
    level in the two for that date (checked Dec 5, 2026 on the 60-day backfill: 114 tickers with a median gap over
    1%, shipping companies and mortgage REITs 3-7%, EMBJ 4x before its reverse split, while the median ticker is
    0.05% apart, the 4 PM auction against the last half-hour). The factor is the daily close over the session's
    regular close as a centered 5-day median per ticker: the auction gap is day-to-day noise, a dividend or a split
    is a step that the median keeps."""
    try:
        c = ind["close"]
    except Exception:
        return pd.Series(dtype=float)
    if df is None or df.empty:
        return pd.Series(dtype=float)
    reg = df.loc[df["session"] == "regular", ["ticker", "date", "close"]]
    have = set(reg["ticker"])
    c = c.loc[c.index >= df["date"].min(), [t for t in c.columns if t in have]]
    if reg.empty or c.empty:
        return pd.Series(dtype=float)
    dl = c.stack()
    dl.index = dl.index.set_names(["date", "ticker"])
    dl = dl.rename("dclose").reset_index()
    dl["date"] = pd.to_datetime(dl["date"]).dt.normalize()
    m = reg.merge(dl, on=["ticker", "date"], how="inner")
    m = m[(m["close"] > 0) & (m["dclose"] > 0)].sort_values(["ticker", "date"])
    if m.empty:
        return pd.Series(dtype=float)
    m["f"] = (m["dclose"] / m["close"]).astype(float)
    m["f"] = m.groupby("ticker")["f"].transform(lambda s: s.rolling(5, center=True, min_periods=1).median())
    m.loc[(m["f"] - 1).abs() < BASIS_SNAP, "f"] = 1.0
    return m.set_index(["ticker", "date"])["f"]


def align(df: pd.DataFrame, ind: dict) -> tuple[pd.DataFrame, int]:
    """The sessions outside regular hours put on the daily file's basis (see basis()); returns (df, rows scaled).
    The regular session is never used from here: the study takes it from the daily bars, like the review."""
    if df is None or df.empty:
        return df, 0
    f = basis(df, ind)
    f = f[f != 1.0]
    if f.empty:
        return df, 0
    out = df.copy()
    ext = (out["session"] != "regular").to_numpy()
    key = pd.MultiIndex.from_arrays([out.loc[ext, "ticker"], out.loc[ext, "date"]])
    k = f.reindex(key).to_numpy(dtype=float)
    k = np.where(np.isfinite(k), k, 1.0)
    for col in ("open", "high", "low", "close"):       # the feed stores prices as float32: scale in float64
        v = out[col].to_numpy(dtype=float).copy()
        v[ext] = v[ext] * k
        out[col] = v
    return out, int((k != 1.0).sum())


def index(df: pd.DataFrame, tickers=None) -> dict:
    """{(ticker, date, session): (open, high, low, close, volume)} for fast lookups."""
    if df is None or df.empty:
        return {}
    if tickers is not None:
        df = df[df["ticker"].isin(set(tickers))]
    return {(t, d.date(), s): (float(o), float(h), float(lo), float(c), float(v))
            for t, d, s, o, h, lo, c, v in zip(df["ticker"], df["date"], df["session"], df["open"], df["high"],
                                                df["low"], df["close"], df["volume"])}


# ----------------------------------------------------------------------------- one setup, one timing
def timed(a: dict, ind: dict, seg: dict, entry: str = "regular", exits: str = "regular") -> dict:
    """A sent setup graded with a timing: entry "regular" | "extended", exits "regular" | "targets" | "both".
    entry="regular", exits="regular" is calibrate.shadow_outcome exactly (tests hold them equal)."""
    tk = a.get("ticker")
    c = ind["close"]
    res = {"status": "unknown"}
    if tk not in c.columns:
        return res
    j = c.columns.get_loc(tk)
    idx = c.index
    try:
        vf = pd.Timestamp(a.get("valid_for"))
    except Exception:
        return res
    if vf not in idx:
        res["status"] = "pending" if vf > idx[-1] else "no_session"
        return res
    d0 = idx.get_loc(vf)
    O, H, L, C = (ind[k].values[:, j] for k in ["open", "high", "low", "close"])
    px, stop, tgt = float(a["entry"]), float(a["stop"]), float(a["target"])
    hold = int(a.get("hold_max_days") or 7)
    dyn = a.get("dyn_exit") or "none"
    at_close = a.get("entry_kind") == "close" or str(a.get("order", "")).lower().startswith("buy near the close")
    valid = max(1, int(a.get("valid_days") or 1))
    ext_in, ext_out = entry == "extended" and not at_close, exits in ("targets", "both")
    looked = found = 0

    def S(d, s):
        nonlocal looked, found
        looked += 1
        x = seg.get((tk, idx[d].date(), s))
        found += x is not None
        return x

    fill_i, fill, fill_seg = -1, float("nan"), None
    if at_close:
        if np.isfinite(C[d0]) and C[d0] <= px + 1e-9:
            fill_i, fill, fill_seg = d0, float(C[d0]), "close"
    else:
        for d in range(d0, min(d0 + valid, len(idx))):
            if ext_in:
                for s in ("night", "pre"):
                    x = S(d, s)
                    if x and x[2] < px:
                        fill_i, fill, fill_seg = d, float(min(x[0], px)), s
                        break
                if fill_i >= 0:
                    break
            if np.isfinite(L[d]) and L[d] < px:
                fill_i, fill, fill_seg = d, float(min(O[d], px)), "regular"
                break
            if ext_in:
                x = S(d, "post")
                if x and x[2] < px:
                    fill_i, fill, fill_seg = d, float(min(x[0], px)), "post"
                    break
    if fill_i < 0:
        res["status"] = "unfilled" if d0 + valid - 1 <= len(idx) - 1 else "pending"
        res["coverage"] = (found / looked) if looked else None
        return res
    sma5, rsi2, max7 = ind["sma5"].values[:, j], ind["rsi2"].values[:, j], ind["max7c"].values[:, j]
    sma10 = ind["sma10"].values[:, j] if "sma10" in ind else None
    base = {"status": "closed", "fill": fill, "fill_seg": fill_seg, "fill_day": idx[fill_i].date().isoformat()}

    def done(exit_px, reason, held, d):
        return {**base, "exit": float(exit_px), "reason": reason, "held": held, "exit_day": idx[d].date().isoformat(),
                "ret": float(exit_px) / fill - 1, "coverage": (found / looked) if looked else None}

    def outside(d, s, held):
        """Target (and, with exits="both", stop) working in an extended session of day d."""
        x = S(d, s)
        if not x:
            return None
        o, h, lo = x[0], x[1], x[2]
        if exits == "both" and o <= stop:
            return done(o, "stop_" + s, held, d)
        if o >= tgt:
            return done(o, "target_" + s, held, d)
        if exits == "both" and lo <= stop:
            return done(stop, "stop_" + s, held, d)
        if h >= tgt:
            return done(tgt, "target_" + s, held, d)
        return None

    held = 0
    # after a fill at the close or after hours the first regular session to count is the next day's
    start = fill_i + 1 if (at_close or fill_seg == "post") else fill_i
    if ext_out and at_close:
        r = outside(fill_i, "post", 0)                          # bought at the close: after hours the same evening
        if r:
            return r
    for d in range(start, len(idx)):
        held += 1
        if ext_out:
            for s in ("night", "pre"):
                if d == fill_i and (fill_seg in ("pre", "regular") or (fill_seg == "night" and s == "night")):
                    continue                                    # sessions before (or of) the fill
                r = outside(d, s, held)
                if r:
                    return r
        if d == fill_i and fill_seg == "regular":
            if L[d] <= stop:
                return done(stop, "stop", held, d)
        else:
            if O[d] <= stop:
                return done(O[d], "stop", held, d)
            if O[d] >= tgt:
                return done(O[d], "target", held, d)
            if L[d] <= stop:
                return done(stop, "stop", held, d)
            if H[d] >= tgt:
                return done(tgt, "target", held, d)
        sig = ((dyn == "sma5" and C[d] > sma5[d]) or (dyn == "sma10" and sma10 is not None and C[d] > sma10[d])
               or (dyn == "prev_high" and d > 0 and C[d] > H[d - 1])
               or (dyn == "high7" and C[d] >= max7[d]) or (dyn == "rsi2_70" and rsi2[d] > 70))
        if sig:
            return done(C[d], "signal", held, d)
        if held >= hold:
            return done(C[d], "time", held, d)
        if ext_out:
            r = outside(d, "post", held)
            if r:
                return r
    return {**base, "status": "open", "last": float(C[-1]), "held": held, "coverage": (found / looked) if looked else None}


def grade_of(a: dict) -> str:
    return "topup" if (a or {}).get("topup_note") or (a or {}).get("grade") == "A" else "aplus"


def setup_rows(alerts: list, ind: dict, seg: dict) -> list:
    """One row per sent setup that the session data covers: each timing's result."""
    out = []
    for a in alerts:
        if a.get("type") not in (None, "entry") or a.get("status") == "withdrawn" or not a.get("valid_for"):
            continue
        v = {k: timed(a, ind, seg, *_MODES[k]) for k in VARIANTS}
        base = v["as_sent"]
        if base.get("status") in ("unknown", "no_session", "pending"):
            continue
        cov = [x.get("coverage") for x in v.values() if x.get("coverage") is not None]
        if not cov or min(cov) < 0.5:
            continue                                            # the session data does not cover this setup
        out.append({"id": a.get("id"), "d": str(a.get("valid_for"))[:10], "tk": a.get("ticker"), "g": grade_of(a),
                    "v": {k: _pack(x) for k, x in v.items()}})
    return out


def _pack(x: dict) -> list:
    """[status, fill, exit, ret, fill_seg, reason]: compact for the permanent record."""
    r = lambda y: None if y is None or (isinstance(y, float) and not math.isfinite(y)) else round(float(y), 4)
    return [x.get("status"), r(x.get("fill")), r(x.get("exit")), r(x.get("ret")), x.get("fill_seg"), x.get("reason")]


# ----------------------------------------------------------------------------- what the study says
def _cell(rows, k, grade=None):
    rr = [r for r in rows if grade in (None, r["g"])]
    filled = [r for r in rr if r["v"][k][0] in ("closed", "open")]
    closed = [r["v"][k][3] for r in rr if r["v"][k][0] == "closed" and r["v"][k][3] is not None]
    w = sum(1 for x in closed if x > 0)
    return {"sent": len(rr), "filled": len(filled), "graded": len(closed), "wins": w,
            "win_rate": round(w / len(closed), 3) if closed else None,
            "avg_ret": round(float(np.mean(closed)), 4) if closed else None}


def summarize(rows: list, start: str) -> dict:
    """Each timing's record before and since the night session began, by grade, and the two halves since."""
    pre = [r for r in rows if r["d"] < start]
    post = [r for r in rows if r["d"] >= start]
    out = {"before": {k: _cell(pre, k) for k in VARIANTS}, "since": {k: _cell(post, k) for k in VARIANTS},
           "since_aplus": {k: _cell(post, k, "aplus") for k in VARIANTS}}
    days = sorted({r["d"] for r in post})
    if len(days) >= 2:
        mid = days[len(days) // 2]
        out["halves"] = [{k: _cell([r for r in post if r["d"] < mid], k) for k in VARIANTS},
                         {k: _cell([r for r in post if r["d"] >= mid], k) for k in VARIANTS}]
    extra = {}
    for k in VARIANTS[1:]:
        extra[k] = {"more_fills": sum(1 for r in post if r["v"][k][0] in ("closed", "open") and r["v"]["as_sent"][0] == "unfilled"),
                    "earlier_exits": sum(1 for r in post if (r["v"][k][5] or "").startswith("target_")),
                    "stopped_outside": sum(1 for r in post if (r["v"][k][5] or "").startswith("stop_")),
                    "stopped_outside_but_won_as_sent": sum(
                        1 for r in post if (r["v"][k][5] or "").startswith("stop_") and (r["v"]["as_sent"][3] or 0) > 0)}
    out["extra"] = extra
    return out


def verdict(s: dict, sessions_since: int) -> dict:
    """The written rule (module docstring). Returns {"propose": variant or None, "why": text, "needed": text}."""
    since = s["since"]
    base = since["as_sent"]
    if sessions_since < MIN_SESSIONS or (base["graded"] or 0) < MIN_GRADED:
        return {"propose": None, "needed": f"{MIN_GRADED} graded setups and {MIN_SESSIONS} sessions since Dec 7 are "
                                             f"needed; {base['graded']} and {sessions_since} so far"}
    best, why = None, None
    for k in VARIANTS[1:]:
        v = since[k]
        if (v["graded"] or 0) < MIN_GRADED or v["win_rate"] is None or base["win_rate"] is None:
            continue
        better = (v["win_rate"] >= base["win_rate"] and v["avg_ret"] >= base["avg_ret"]
                  and (v["win_rate"] >= base["win_rate"] + WIN_EDGE or v["avg_ret"] >= base["avg_ret"] + RET_EDGE))
        halves_ok = all(h[k]["win_rate"] is not None and h["as_sent"]["win_rate"] is not None
                        and h[k]["win_rate"] >= h["as_sent"]["win_rate"] - HALF_SLACK for h in s.get("halves") or [])
        ap, apb = s["since_aplus"][k], s["since_aplus"]["as_sent"]
        aplus_ok = ap["win_rate"] is None or apb["win_rate"] is None or ap["win_rate"] >= apb["win_rate"]
        if better and halves_ok and aplus_ok and s.get("halves"):
            if best is None or (v["win_rate"], v["avg_ret"]) > (since[best]["win_rate"], since[best]["avg_ret"]):
                best = k
                why = (f"{VARIANT_LABEL[k]}: {v['wins']} of {v['graded']} won ({_pct(v['win_rate'])}, "
                       f"{_pct(v['avg_ret'], 2)} a trade) against {base['wins']} of {base['graded']} as sent "
                       f"({_pct(base['win_rate'])}, {_pct(base['avg_ret'], 2)}), in both halves since Dec 7")
    if best:
        return {"propose": best, "why": why}
    return {"propose": None, "needed": "no other timing beats \"as sent\" on win rate and profit in both halves yet"}


def _pct(x, nd=0) -> str:
    return "n/a" if x is None else f"{100 * x:+.{nd}f}%" if nd else f"{100 * x:.0f}%"


# ----------------------------------------------------------------------------- the market's sessions
# Half-hours in each session outside regular hours (the post session of a 1 PM close has 14, counted the same way).
HALF_HOURS = {"night": 14, "pre": 11, "post": 8}


def market(df: pd.DataFrame, ind: dict, day=None) -> dict:
    """The latest trade date's sessions on the desk's list (or `day`): how many tickers traded in each session outside
    regular hours, in how many of its half-hours, and the typical overnight move (last regular close to 9:30 AM) in
    units of each ticker's average day range (atr10).

    Counted by bars with trades, never by volume: the price feed (Yahoo's 30-minute bars with extended hours) carries
    the prices of extended-hours trades but not their volume. Its pre-market volume is always 0, and its after-hours
    volume is the regular session's closing auction landing in the first after-hours bar on some days (checked on
    the 60-day backfill, Dec 4, 2026: 0 of 95,285 pre-market rows had volume; after-hours volume came on 69 to 1,809
    of ~2,170 tickers a day, in one or two bars, up to 120% of the regular session's). So a ticker traded after hours
    when it has a bar after the first after-hours half-hour (two or more bars: 4:30 PM on a full day); the night
    and the pre-market count any bar.

    The after-hours reading is the trade date before: the feed captures a day about 40 minutes after the close, before
    its after-hours session ends at 8 PM, and the next day's capture (the last 5 days again) completes it."""
    if df is None or df.empty:
        return {}
    d = pd.Timestamp(day) if day is not None else df["date"].max()
    today = df[df["date"] == d]
    if today.empty:
        return {}
    earlier = df.loc[df["date"] < d, "date"]
    post_day = earlier.max() if len(earlier) else None
    traded, half_hours = {}, {}
    for s, need in (("night", 1), ("pre", 1), ("post", 2)):
        src = today if s != "post" else (df[df["date"] == post_day] if post_day is not None else today.iloc[0:0])
        x = src[(src["session"] == s) & (src["bars"] >= need)]
        traded[s] = int(x["ticker"].nunique())
        half_hours[s] = int(x["bars"].median()) if len(x) else 0
    out = {"date": d.date().isoformat(), "tickers": int(today["ticker"].nunique()),
           "night_tickers": traded["night"], "traded": traded, "half_hours": half_hours,
           "post_date": post_day.date().isoformat() if post_day is not None else None}
    try:
        c, atr = ind["close"], ind["atr10"].shift(1)
        if d in c.index:
            i = c.index.get_loc(d)
            if i > 0:
                prev = c.iloc[i - 1]
                pre = today[today["session"] == "pre"].set_index("ticker")["close"]
                moves = ((pre - prev.reindex(pre.index)).abs() / atr.iloc[i].reindex(pre.index)).replace([np.inf, -np.inf], np.nan).dropna()
                out["overnight_move_atr"] = round(float(moves.median()), 3) if len(moves) >= 20 else None
    except Exception:
        pass
    return out


# ----------------------------------------------------------------------------- extended-hours volume
# Dec 13, 2026 (the owner, Dec 12: most volume should stay in regular hours, so 23/5 trading would not change A+
# entries and exits; confirm it as the study goes on). The workflow reads Nasdaq's pre-market and after-hours share
# volume for the core list once per trade date (pipeline/fetch_data.py mode_extvol, extvol/ on the data branch).
# The after-hours figure includes the 4 PM closing auction and closing-price prints and cannot be split, so the
# regular-hours share here is a lower bound; the night session's volume is published nowhere the desk can read.
EXTVOL_DIR = "extvol"
VOLUME_KEEP_DAYS = 400


def load_extvol(data_dir, months: int = 3) -> pd.DataFrame:
    d = pathlib.Path(data_dir) / EXTVOL_DIR
    files = sorted(d.glob("extvol_*.csv")) if d.exists() else []
    if not files:
        return pd.DataFrame(columns=["date", "ticker", "pre_volume", "post_volume"])
    df = pd.concat([pd.read_csv(p, dtype={"pre_volume": "Int64", "post_volume": "Int64"}) for p in files[-months:]],
                   ignore_index=True)
    df["date"] = pd.to_datetime(df["date"]).dt.normalize()
    return df


def volume_share(ext: pd.DataFrame | None, ind: dict, day=None) -> dict:
    """The newest trade date's (or `day`'s) volume outside regular hours as a share of each ticker's whole-day volume
    (the daily bar's). "tickers" have both sessions published and a day volume: their regular-hours share is
    1 - pre - after-hours, for the typical ticker (median) and for all their shares together (total)."""
    if ext is None or ext.empty or "volume" not in (ind or {}):
        return {}
    d = pd.Timestamp(day) if day is not None else ext["date"].max()
    vol = ind["volume"]
    if d not in vol.index:
        return {}
    x = ext[ext["date"] == d].drop_duplicates("ticker").set_index("ticker")
    tot = pd.to_numeric(vol.loc[d].reindex(x.index), errors="coerce")
    x = x[(tot > 0).reindex(x.index).fillna(False)]
    if x.empty:
        return {}
    tot = tot.reindex(x.index).astype(float)
    pre, post = x["pre_volume"].astype("Float64"), x["post_volume"].astype("Float64")
    hp, hq = pre.notna(), post.notna()
    both = hp & hq
    out = {"date": d.date().isoformat(), "asked": int(len(x)), "tickers": int(both.sum()),
           "pre_tickers": int(hp.sum()), "post_tickers": int(hq.sum())}
    if hp.any():
        out["pre_total"] = round(float(pre[hp].sum() / tot[hp].sum()), 5)
        out["pre_median"] = round(float((pre[hp].astype(float) / tot[hp]).median()), 5)
    if hq.any():
        out["post_total"] = round(float(post[hq].sum() / tot[hq].sum()), 5)
        out["post_median"] = round(float((post[hq].astype(float) / tot[hq]).median()), 5)
    if both.any():
        outside = (pre[both].astype(float) + post[both].astype(float))
        reg = (1 - outside / tot[both]).clip(lower=0)
        out["regular_total"] = round(float(max(0.0, 1 - outside.sum() / tot[both].sum())), 5)
        out["regular_median"] = round(float(reg.median()), 5)
        out["regular_low_decile"] = round(float(reg.quantile(0.1)), 5)
    return out


def _share(x) -> str:
    return "n/a" if x is None else (f"{100 * x:.0f}%" if x >= 0.095 else f"{100 * x:.1f}%")


def volume_line(v: dict | None, avg: dict | None = None) -> str | None:
    """The plain line for the 23/5 watch, or None without a reading."""
    if not v or v.get("regular_median") is None:
        return None
    line = (f"Volume ({_day(v['date'])}, {v['tickers']:,} stocks and ETFs of the original list, Nasdaq's totals): at least "
            f"{_share(v['regular_median'])} of the day's shares traded in regular hours for the typical one "
            f"({_share(v['regular_total'])} of all their shares together); the pre-market had {_share(v.get('pre_median'))} "
            f"and after hours {_share(v.get('post_median'))}, a figure that includes the 4 PM closing auction and "
            "closing-price prints, so real after-hours trading is smaller. Night volume is not published.")
    if avg and avg.get("days", 0) >= 2:
        line += f" Over {avg['days']} sessions: at least {_share(avg['regular_median'])} in regular hours."
    return line


def volume_average(days: dict | None) -> dict:
    """The mean of the daily typical-ticker shares kept in learning/timing ("volume")."""
    vals = [v for v in (days or {}).values() if (v or {}).get("regular_median") is not None]
    if not vals:
        return {}
    return {"days": len(vals), "regular_median": round(float(np.mean([v["regular_median"] for v in vals])), 5),
            "pre_median": round(float(np.mean([v.get("pre_median") or 0 for v in vals])), 5),
            "post_median": round(float(np.mean([v.get("post_median") or 0 for v in vals])), 5)}


# ----------------------------------------------------------------------------- the daily reading
def study(alerts: list, ind: dict, df: pd.DataFrame, prev_doc: dict | None, now, start=None, ext=None) -> dict:
    """The day's reading and the permanent record (learning/timing): market, every covered setup's timings, the
    summary, the verdict and the lines for the journal and the owner's evening summary."""
    start = str(start or cal.NIGHT_SESSION_FIRST_DAY)
    tickers = {a.get("ticker") for a in alerts}
    df, scaled = align(df, ind)          # extended-hours prices on the daily bars' dividend and split basis
    seg = index(df, tickers)
    rows = setup_rows(alerts, ind, seg)
    doc = dict(prev_doc or {})
    doc["start"] = start
    setups = dict(doc.get("setups") or {})
    for r in rows:                      # results are re-graded while a setup is open, then kept
        setups[r["id"]] = {k: r[k] for k in ("d", "tk", "g", "v")}
    # fold rows older than KEEP_SETUP_DAYS into monthly tallies (the counts stay forever)
    cut = (pd.Timestamp(now).date() - dt.timedelta(days=KEEP_SETUP_DAYS)).isoformat()
    folded = dict(doc.get("months") or {})
    for sid in [k for k, r in setups.items() if r["d"] < cut and r["v"]["as_sent"][0] in ("closed", "unfilled")]:
        r = setups.pop(sid)
        m = folded.setdefault(r["d"][:7], {})
        for k in VARIANTS:
            x = r["v"].get(k) or [None] * 6
            t = m.setdefault(k, {"graded": 0, "wins": 0, "ret_sum": 0.0})
            if x[0] == "closed" and x[3] is not None:
                t["graded"] += 1
                t["wins"] += int(x[3] > 0)
                t["ret_sum"] = round(t["ret_sum"] + x[3], 5)
    all_rows = [{"id": k, **v} for k, v in setups.items()]
    summ = summarize(all_rows, start)
    idx = ind["close"].index
    sessions_since = int((idx >= pd.Timestamp(start)).sum())
    ver = verdict(summ, sessions_since)
    mk = market(df, ind)
    days = dict(doc.get("days") or {})
    if mk.get("date"):
        days[mk["date"]] = {k: mk[k] for k in ("tickers", "night_tickers", "traded", "half_hours", "post_date",
                                               "overnight_move_atr") if k in mk}
    doc.update({"updated_at": now.isoformat(timespec="seconds") if hasattr(now, "isoformat") else str(now),
                "setups": setups, "months": folded, "days": days, "summary": summ, "verdict": ver,
                "sessions_since": sessions_since, "basis_scaled_rows": scaled})
    # extended-hours volume (Dec 13, 2026): every trade date the feed has and the record lacks is added and kept
    vol_days = dict(doc.get("volume") or {})
    try:
        if ext is not None and not ext.empty:
            for d in sorted(ext["date"].unique()):
                key = pd.Timestamp(d).date().isoformat()
                if key not in vol_days:
                    v = volume_share(ext, ind, d)
                    if v.get("regular_median") is not None:
                        vol_days[key] = {k: x for k, x in v.items() if k != "date"}
    except Exception as ex:
        doc["volume_error"] = repr(ex)[:200]
    for k in sorted(vol_days)[:-VOLUME_KEEP_DAYS]:
        vol_days.pop(k)
    doc["volume"] = vol_days
    doc["volume_average"] = volume_average(vol_days)
    doc["lines"] = lines(doc, mk)
    return doc


SHORT = {"buy_ext": "buys also working overnight and pre-market", "targets_ext": "targets also working after hours",
         "both_ext": "targets and stops after hours", "buy_targets_ext": "buys and targets outside regular hours"}


def _day(d) -> str:
    d = cal._d(str(d)[:10])
    return f"{d.strftime('%a')} {d.strftime('%b')} {d.day}"


def lines(doc: dict, mk: dict) -> list:
    """Plain lines for the journal and the owner's evening summary: the market's sessions, the timing tests since the
    night session began (and before, as a reference), and the plan."""
    out = []
    mk = mk or {}
    n = doc.get("sessions_since") or 0
    start = doc.get("start") or str(cal.NIGHT_SESSION_FIRST_DAY)
    tr, hh = mk.get("traded") or {}, mk.get("half_hours") or {}
    if mk.get("date"):
        day, tot = _day(mk["date"]), f"{mk.get('tickers', 0):,}"
        move = (f"; the typical move from the close to the next open was {mk['overnight_move_atr']:.2f} of a day's "
                "average range" if mk.get("overnight_move_atr") is not None else "")
        pd_ = mk.get("post_date")
        try:
            after = "1:30 PM" if pd_ and cal.is_early_close(cal._d(pd_)) else "4:30 PM"
        except Exception:
            after = "4:30 PM"
        pre = f"{tr.get('pre', 0):,} traded in the pre-market"
        hp = f"in a median {hh.get('pre', 0)} of its 11 half-hours"
        post = f" and {tr.get('post', 0):,} after hours on {_day(pd_)} (after {after})" if pd_ else ""
        if mk["date"] < start:
            out.append(f"Before the night session (it opens Sun Dec 6, 9 PM ET): of our {tot} stocks and ETFs, {pre} on "
                       f"{day} ({hp}){post}{move}.")
        elif mk.get("night_tickers"):
            out.append(f"Night session {n} ({day}): {mk['night_tickers']:,} of our {tot} stocks and ETFs traded at night "
                       f"(in a median {hh.get('night', 0)} of its 14 half-hours); {pre} ({hp}){post}{move}.")
        else:
            out.append(f"Night session {n} ({day}): the price feed showed no night trades on our list ({pre}{post}). "
                       "Claude is checking whether the feed carries the night session.")
    vd = doc.get("volume") or {}
    if vd:
        last = max(vd)
        vl = volume_line({"date": last, **vd[last]}, doc.get("volume_average"))
        if vl:
            out.append(vl)
    elif mk.get("date") and mk["date"] >= start:
        out.append("Volume outside regular hours: no reading yet (the feed reads Nasdaq's pre-market and after-hours "
                   "totals for the original list once a finished trade date).")
    s = doc.get("summary") or {}
    since, before = s.get("since") or {}, s.get("before") or {}
    b = since.get("as_sent") or {}
    if b.get("sent"):
        key = lambda c: (c["filled"], c["graded"], c["wins"], c["avg_ret"])
        diff = [k for k in VARIANTS[1:] if key(since[k]) != key(b)]
        bits = [f"{SHORT[k]}: {since[k]['wins']} of {since[k]['graded']} won"
                + (f", {_pct(since[k]['avg_ret'], 2)} a trade" if since[k].get("avg_ret") is not None else "")
                + (f", {since[k]['filled'] - b['filled']:+d} fills" if since[k]['filled'] != b['filled'] else "")
                for k in diff]
        out.append(f"Timing tests, {b['sent']} setups sent since Dec 7: as sent {b['wins']} of {b['graded']} won"
                   + (f", {_pct(b['avg_ret'], 2)} a trade" if b.get("avg_ret") is not None else "")
                   + (f" ({b['filled'] - b['graded']} still open)" if b['filled'] > b['graded'] else "")
                   + ("; " + "; ".join(bits) if bits else "; the other timings made no difference so far") + ".")
    bb = before.get("as_sent") or {}
    if bb.get("graded"):
        pre_lbl = {"buy_ext": "buys also working pre-market and after hours", "targets_ext": "targets also working after hours"}
        ref = [f"{pre_lbl[k]} {before[k]['wins']} of {before[k]['graded']} ({_pct(before[k]['win_rate'])})"
               for k in ("buy_ext", "targets_ext")]
        out.append(f"Before Dec 7 (no night session yet): as sent {bb['wins']} of {bb['graded']} won "
                   f"({_pct(bb['win_rate'])}); " + "; ".join(ref) + ".")
    ver = doc.get("verdict") or {}
    if ver.get("propose"):
        out.append(f"Timing change to propose: {ver['why']}. Nothing changes until it is confirmed in the Swing Desk chat.")
    else:
        out.append(f"No timing change planned yet: {ver.get('needed') or 'the evidence is still building'}.")
    return out
