"""Trade-level and portfolio-level backtests for the plans in strategies.py.

Conservative fill/exit rules:
* Limit entries fill only if the session's low trades at/below the limit; fill price is
  the better of the open and the limit.
* On the fill day only the stop and close-based exits count (we cannot know whether the
  high came before the fill).
* If a later session touches both stop and target, the stop is assumed first.
* Gaps through the stop/target fill at the open.
* 0.05% slippage on market-style exits (stop / signal / time).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .strategies import features_at


def _arr(x):
    return x.values if hasattr(x, "values") else x


def simulate(plan: dict, ind: dict, P: dict, last_signal_row: int | None = None,
             include_unfilled: bool = False, manage: dict | None = None) -> pd.DataFrame:
    """`manage` (optional) replays the position-management rules the daily scans apply live,
    so they can be measured instead of assumed: {"be_atr": 1.0, "lock_atr": 1.5, "lock_to": 0.5}
    raises the stop to breakeven after a close 1 ATR above the fill and to fill + 0.5 ATR after
    1.5 ATR; {"exit_below_sma50": True} sells at a close below the 50-day average;
    {"fill": "through"} only fills a limit when the session's low trades strictly below it.
    Loss control (Dec 12, 2026, after five full-hold losers in a row took most of a month's gains):
    {"stress_exit": <bool array, one per session>} sells at the close of the first session after the entry day
    on which it is True (the market left the conditions the trade was built for), only while the close is
    under the fill when "stress_exit_losing" is set; {"bail_day": 3} sells at the close of that session of the
    hold or any later one when the close is "bail_atr" ATRs or more under the fill (default 0: under water).
    Time-stop grace (Dec 14, 2026: every one of those losers was sold under water on its last day):
    {"grace": 3} gives a trade that closes under its fill on the last day of the hold up to that many more sessions;
    it is sold at the first close at or above the fill (reason "grace"), by its stop, target or exit signal as
    planned, or at the close of the last extra session (reason "time")."""
    O, H, L, C = (_arr(ind[k]) for k in ["open", "high", "low", "close"])
    ATR = _arr(ind["atr10"])
    SMA5 = _arr(ind["sma5"])
    SMA10 = _arr(ind["sma10"]) if "sma10" in ind else None
    SMA50 = _arr(ind["sma50"]) if "sma50" in ind else None
    RSI2 = _arr(ind["rsi2"])
    MAX7 = _arr(ind["max7c"])
    mg = dict(P.get("manage") or {})
    mg.update(manage or {})
    be_atr = float(mg.get("be_atr") or 0) or None
    lock_atr = float(mg.get("lock_atr") or 0) or None
    lock_to = float(mg.get("lock_to", 0.5))
    below50 = bool(mg.get("exit_below_sma50")) and SMA50 is not None
    through = mg.get("fill") == "through"
    stress = mg.get("stress_exit")
    stress = np.asarray(stress, dtype=bool) if stress is not None else None
    stress_losing = bool(mg.get("stress_exit_losing"))
    bail_day = int(mg.get("bail_day") or 0) or None
    bail_atr = float(mg.get("bail_atr") or 0)
    grace = mg.get("grace")
    if grace is None:                        # a strategy's own adopted grace (engine/grace.py), unless the caller sets one
        grace = ((P.get("strategies") or {}).get(plan.get("name")) or {}).get("grace")
    grace = int(grace or 0)
    T = C.shape[0]
    mask = _arr(plan["mask"]).copy()
    lim_last = T - 1 if last_signal_row is None else last_signal_row
    mask[lim_last:, :] = False
    t_idx, j_idx = np.nonzero(mask)
    if len(t_idx) == 0:
        return pd.DataFrame()
    LIM = _arr(plan["limit"])
    stop_spec, tgt_spec = plan["stop"], plan["target"]
    STOP_LV = _arr(stop_spec["frame"]) if stop_spec["kind"] == "level" else None
    TGT_LV = _arr(tgt_spec["frame"]) if tgt_spec["kind"] == "level" else None
    entry_close = plan["entry_kind"] == "close"
    valid = max(1, int(plan.get("valid_days", 1)))
    hold = int(plan["max_hold"])
    dyn = plan.get("dyn_exit", "none")
    slip = P["risk"].get("slippage_pct", 0.05) / 100.0

    rows = []
    for t, j in zip(t_idx.tolist(), j_idx.tolist()):
        atr = ATR[t, j]
        if not np.isfinite(atr) or atr <= 0:
            continue
        limit = C[t, j] if entry_close else LIM[t, j]
        if not np.isfinite(limit) or limit <= 0:
            continue
        fill_i, fill = -1, np.nan
        if entry_close:
            fill_i, fill = t, C[t, j]
        else:
            for d in range(t + 1, min(t + valid, T - 1) + 1):
                lo = L[d, j]
                if not np.isfinite(lo):
                    continue
                if (lo < limit) if through else (lo <= limit):
                    fill_i, fill = d, min(O[d, j], limit)
                    break
        if fill_i < 0:
            if include_unfilled:
                rows.append((t, j, -1, np.nan, -1, np.nan, "unfilled", 0, np.nan, np.nan, limit, np.nan))
            continue
        # stops / targets
        if STOP_LV is not None:
            stop = STOP_LV[t, j]
            if not np.isfinite(stop) or stop >= fill:
                stop = fill - 2.0 * atr
        else:
            stop = fill - stop_spec["mult"] * atr
        if TGT_LV is not None:
            tgt = TGT_LV[t, j]
            lo_t = fill + tgt_spec.get("min_atr", 0.25) * atr
            hi_t = fill + tgt_spec.get("cap_atr", 4.0) * atr
            tgt = lo_t if not np.isfinite(tgt) else min(max(tgt, lo_t), hi_t)
        else:
            tgt = fill + tgt_spec["mult"] * atr
        stop0 = stop  # the planned stop: position management below may raise `stop`, the risk taken at entry stays this
        exit_i, exit_p, reason = -1, np.nan, "open"
        start = fill_i if not entry_close else t + 1
        held = 0
        for d in range(start, T):
            o, hi, lo, cl = O[d, j], H[d, j], L[d, j], C[d, j]
            if not np.isfinite(cl):
                continue
            held += 1
            same_day = (d == fill_i) and not entry_close
            if same_day:
                if lo <= stop:
                    exit_i, exit_p, reason = d, stop * (1 - slip), "stop"
                    break
            else:
                if o <= stop:
                    exit_i, exit_p, reason = d, o * (1 - slip), "stop"
                    break
                if o >= tgt:
                    exit_i, exit_p, reason = d, o, "target"
                    break
                if lo <= stop:
                    exit_i, exit_p, reason = d, stop * (1 - slip), "stop"
                    break
                if hi >= tgt:
                    exit_i, exit_p, reason = d, tgt, "target"
                    break
            sig = False
            if dyn == "sma5":
                sig = cl > SMA5[d, j]
            elif dyn == "sma10" and SMA10 is not None:
                sig = cl > SMA10[d, j]
            elif dyn == "prev_high":
                sig = d > 0 and cl > H[d - 1, j]
            elif dyn == "high7":
                sig = cl >= MAX7[d, j]
            elif dyn == "rsi2_70":
                sig = RSI2[d, j] > 70
            if sig:
                exit_i, exit_p, reason = d, cl * (1 - slip), "signal"
                break
            if below50 and d > fill_i and np.isfinite(SMA50[d, j]) and cl < SMA50[d, j]:
                exit_i, exit_p, reason = d, cl * (1 - slip), "trend_break"
                break
            if held >= hold and not (grace and cl < fill and held < hold + grace):
                exit_i, exit_p, reason = d, cl * (1 - slip), ("grace" if held > hold and cl >= fill else "time")
                break
            if stress is not None and d > (t if entry_close else fill_i) and stress[d] and (cl < fill or not stress_losing):
                exit_i, exit_p, reason = d, cl * (1 - slip), "stress_exit"
                break
            if bail_day and held >= bail_day and cl <= fill - bail_atr * atr and cl < fill:
                exit_i, exit_p, reason = d, cl * (1 - slip), "bail"
                break
            # stop management after the close (the scans tell the trader to raise the stop for the next session)
            if lock_atr and cl - fill >= lock_atr * atr and stop < fill + lock_to * atr:
                stop = fill + lock_to * atr
            elif be_atr and cl - fill >= be_atr * atr and stop < fill:
                stop = fill
        rows.append((t, j, fill_i, fill, exit_i, exit_p, reason, held, stop, tgt, limit, stop0))

    if not rows:
        return pd.DataFrame()
    a = np.array(rows, dtype=object)
    df = pd.DataFrame({
        "t": a[:, 0].astype(int), "j": a[:, 1].astype(int), "fill_i": a[:, 2].astype(int),
        "fill": a[:, 3].astype(float), "exit_i": a[:, 4].astype(int),
        "exit": a[:, 5].astype(float), "reason": a[:, 6], "held": a[:, 7].astype(int),
        "stop": a[:, 8].astype(float), "target": a[:, 9].astype(float),
        "limit": a[:, 10].astype(float), "stop0": a[:, 11].astype(float),
    })
    dates = ind["close"].index
    tick = ind["close"].columns
    df["strategy"] = plan["name"]
    df["ticker"] = tick[df["j"].values]
    df["signal_date"] = dates[df["t"].values]
    df["filled"] = df["fill_i"] >= 0
    ok = df["filled"] & (df["exit_i"] >= 0)
    df["ret"] = np.where(ok, df["exit"] / df["fill"] - 1, np.nan)
    # risk = the planned stop. Nov 17, 2026: with the final stop, a winner whose stop had been raised above its
    # fill had no risk at all: no R multiple, and the account replay dropped it (422 trades, all winners).
    risk = (df["fill"] - df["stop0"]).where(df["fill"] > df["stop0"])
    df["r_mult"] = np.where(ok, (df["exit"] - df["fill"]) / risk, np.nan)
    df["win"] = df["ret"] > 0
    df["exit_date"] = pd.NaT
    df.loc[ok, "exit_date"] = dates[df.loc[ok, "exit_i"].values]
    df["fill_date"] = pd.NaT
    df.loc[df["filled"], "fill_date"] = dates[df.loc[df["filled"], "fill_i"].values]
    feats = features_at(ind, df["t"].values, df["j"].values)
    df = pd.concat([df.reset_index(drop=True), feats.reset_index(drop=True)], axis=1)
    return df


def stats(tr: pd.DataFrame) -> dict:
    t = tr[tr["filled"] & tr["ret"].notna()] if len(tr) else tr
    n = int(len(t))
    if n == 0:
        return {"trades": 0}
    wins = t[t["ret"] > 0]["ret"]
    losses = t[t["ret"] <= 0]["ret"]
    gross_w, gross_l = wins.sum(), -losses.sum()
    years = max((t["signal_date"].max() - t["signal_date"].min()).days / 365.25, 0.25)
    by_reason = t["reason"].value_counts(normalize=True).round(3).to_dict()
    streak, worst = 0, 0
    for r in t.sort_values("signal_date")["ret"].values:
        streak = streak + 1 if r <= 0 else 0
        worst = max(worst, streak)
    out = {
        "trades": n,
        "win_rate": round(float((t["ret"] > 0).mean()), 4),
        "avg_ret": round(float(t["ret"].mean()), 5),
        "median_ret": round(float(t["ret"].median()), 5),
        "avg_win": round(float(wins.mean()), 5) if len(wins) else 0.0,
        "avg_loss": round(float(losses.mean()), 5) if len(losses) else 0.0,
        "profit_factor": round(float(gross_w / gross_l), 3) if gross_l > 0 else None,
        "avg_r": round(float(t["r_mult"].mean()), 3),
        "avg_hold": round(float(t["held"].mean()), 2),
        "trades_per_year": round(n / years, 1),
        "worst_loss": round(float(t["ret"].min()), 4),
        "max_consec_losses": int(worst),
        "exit_mix": by_reason,
    }
    if "filled" in tr:
        out["fill_rate"] = round(float(tr["filled"].mean()), 3) if len(tr) else None
    return out


def yearly(tr: pd.DataFrame) -> pd.DataFrame:
    t = tr[tr["filled"] & tr["ret"].notna()].copy()
    if t.empty:
        return pd.DataFrame()
    t["year"] = t["signal_date"].dt.year
    g = t.groupby("year")["ret"]
    return pd.DataFrame({"trades": g.size(), "win_rate": g.apply(lambda s: (s > 0).mean()).round(3),
                         "avg_ret": g.mean().round(4)})


def portfolio(trades: pd.DataFrame, start_capital=5000.0, max_open=5, risk_pct=1.25,
              max_pos_pct=25.0, score_col="score", min_score=None) -> dict:
    """Day-by-day slot simulation over pre-simulated trades (filled ones only).

    Each signal day, orders are placed for the best-scoring candidates up to the free
    slots; a slot is held from fill to exit. Sizing: risk_pct of capital per trade,
    capped at max_pos_pct of capital.
    """
    tr = trades[trades["filled"] & trades["ret"].notna()].copy()
    if min_score is not None and score_col in tr:
        tr = tr[tr[score_col] >= min_score]
    if tr.empty:
        return {"trades": 0}
    if score_col not in tr:
        tr[score_col] = -tr["rsi2"]
    # "rank_last" (optional): rows marked True are taken only after every other setup of the day (the wider list
    # fills slots the original list leaves free; it never displaces it)
    if "rank_last" in tr.columns:
        tr = tr.assign(_rl=tr["rank_last"].fillna(False).astype(bool)).sort_values(
            ["signal_date", "_rl", score_col], ascending=[True, True, False])
    else:
        tr = tr.sort_values(["signal_date", score_col], ascending=[True, False])
    has_mult = "size_mult" in tr.columns
    capital = start_capital
    open_pos = []  # (exit_date, pnl)
    taken = []
    curve = []
    for day, grp in tr.groupby("signal_date", sort=True):
        # realise exits up to this day
        still = []
        for ex, pnl in open_pos:
            if ex <= day:
                capital += pnl
                curve.append((ex, capital))
            else:
                still.append((ex, pnl))
        open_pos = still
        free = max_open - len(open_pos)
        if free <= 0:
            continue
        used_tickers = set()
        for _, r in grp.iterrows():
            if free <= 0:
                break
            if r["ticker"] in used_tickers:
                continue
            s0 = r["stop0"] if "stop0" in r.index and r["stop0"] == r["stop0"] else r["stop"]  # sized on the planned stop
            risk_ps = r["fill"] - s0
            if risk_ps <= 0:
                continue
            mult = float(r["size_mult"]) if has_mult and r["size_mult"] == r["size_mult"] else 1.0  # e.g. the wider list at part size
            dollars = min(capital * mult * risk_pct / 100 / risk_ps * r["fill"], capital * max_pos_pct / 100)
            pnl = dollars * r["ret"]
            open_pos.append((r["exit_date"], pnl))
            taken.append({"date": day, "ticker": r["ticker"], "strategy": r["strategy"],
                          "ret": r["ret"], "pnl": pnl, "dollars": dollars})
            used_tickers.add(r["ticker"])
            free -= 1
    for ex, pnl in sorted(open_pos, key=lambda x: x[0]):
        capital += pnl
        curve.append((ex, capital))
    if not taken:  # every setup was skipped (no risk to size on): the same answer as an empty list, not a crash
        return {"trades": 0}
    tk = pd.DataFrame(taken)
    cv = pd.DataFrame(curve, columns=["date", "equity"]).sort_values("date")
    peak = cv["equity"].cummax()
    dd = (cv["equity"] / peak - 1).min() if len(cv) else 0
    years = max((tk["date"].max() - tk["date"].min()).days / 365.25, 0.25)
    cagr = (capital / start_capital) ** (1 / years) - 1 if capital > 0 else -1
    weeks = tk.groupby(pd.Grouper(key="date", freq="W")).size()
    return {"trades": int(len(tk)), "win_rate": round(float((tk["ret"] > 0).mean()), 4),
            "final": round(float(capital), 2), "cagr": round(float(cagr), 4),
            "max_dd": round(float(dd), 4), "trades_per_week": round(float(len(tk) / (years * 52)), 2),
            "pct_weeks_with_3plus": round(float((weeks >= 3).mean()), 3), "curve": cv}
