"""Scan CLI: turns market data + dashboard state into alerts, exit signals and a digest.

    python -m engine.scan --mode auto --data <data-dir> --state <state-dir> --out <out-dir>

Never raises for per-ticker problems: errors are collected in the scan record. Writes:
    <out>/scan.json        full machine-readable result
    <out>/digest.md        email/notification-ready summary
    <out>/docs/...         one JSON file per dashboard document to write
    <out>/writes.json      ArtifactData batch manifest (chunks of <=50 writes)
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import pathlib
import re
import traceback

import numpy as np
import pandas as pd

from . import calendar as cal
from . import data as D
from . import indicators as I
from . import model as M
from . import strategies as S
from . import version as engine_version
from .monitor import check_trade, DYN_TEXT
from .portfolio import funds, load_collection, load_state, risk_governor, size_position

USER_FIELDS = {"status", "actual_price", "actual_shares", "done_at", "user_note", "trade_id",
               "skipped_at", "placed_at", "unfilled_at", "cancelled_at", "fill_check"}
# fields a later scan may refresh on an alert that already exists (sent as an overlay in the scan
# document, because existing documents are never overwritten); user fields are never touched
SCAN_OWNED = ("rank", "score", "win_pct", "model_win_pct", "grade", "news_check", "news_note", "capacity_note",
              "also_qualified", "topup_note", "shares", "shares_wanted", "fractional", "total_cost", "risk_usd", "pct_of_capital",
              "size_note", "exp_return_pct", "hold_note", "price_now")
# the trade plan itself: refreshed on alerts nobody has acted on yet (a later scan on final prices can move
# the limit, stop or target by a few cents); the dashboard keeps the original plan once an order is placed
PLAN_FIELDS = ("entry", "stop", "target", "order", "rr", "risk_per_share", "reward_per_share", "last_close", "atr",
               "exit_signal", "earnings_next", "hold_max_days", "hold_typical_days")
ALWAYS_SENT = ("withdrawn", "rank")  # an update always says whether the setup stands and where it ranks
TOKEN_RE = __import__("re").compile(r"^rt_[a-z0-9]{6,32}$")


def _r(x, nd=2):
    try:
        x = float(x)
    except Exception:
        return None
    return round(x, nd) if math.isfinite(x) else None


# Setups to send each week at the least. Not a ceiling: every A+ setup is always sent; when a week runs behind
# this pace, the best grade-A setups top it up. Set "min_setups_week" in the dashboard settings to change it.
WEEK_MIN = 5
EXTRA_FULL = 20       # also-qualified setups shown in full in the email; the rest get one line each
DOC_LIMIT = 240_000   # bytes; the dashboard refuses documents over 256 KB


def week_min(settings: dict | None) -> int:
    try:
        return max(0, int((settings or {}).get("min_setups_week", WEEK_MIN)))
    except Exception:
        return WEEK_MIN


def resolve_mode(mode: str, now) -> str:
    if mode != "auto":
        return mode
    ph = cal.market_phase(now)
    return {"premarket": "premarket", "open": "preclose"}.get(ph, "postclose")


def load_params(state, repo_params_path):
    p = None
    if state.get("params_doc"):
        p = state["params_doc"].get("params") or state["params_doc"]
    if p is None and repo_params_path and pathlib.Path(repo_params_path).exists():
        try:
            p = json.loads(pathlib.Path(repo_params_path).read_text())
        except Exception:
            p = None
    return S.params_with_defaults(p)


def regime_summary(ind) -> dict:
    mk = ind["market"].iloc[-1]
    spy_up = bool(mk["spy_above200"] >= 0.5)
    b50 = float(mk["breadth50"]) if pd.notna(mk["breadth50"]) else None
    vix = float(mk["vix"]) if pd.notna(mk["vix"]) else None
    if spy_up and (b50 or 0) >= 0.5:
        label = "Bull"
    elif spy_up:
        label = "Bull, narrowing breadth"
    elif (b50 or 0) >= 0.4:
        label = "Correction"
    else:
        label = "Bear"
    cond = S.condition_of(mk.get("spy_above200"), mk.get("vix_ratio"), mk.get("spy_ret5"))
    return {"label": label, "condition": cond, "condition_label": S.CONDITION_LABEL.get(cond) if cond else None,
            "spy": _r(mk["spy"]), "spy_vs_200d_pct": _r(100 * mk["spy_dist200"], 1),
            "spy_5d_pct": _r(100 * mk["spy_ret5"], 1), "breadth_above_50d_pct": _r(100 * b50, 0) if b50 is not None else None,
            "vix": _r(vix, 1), "vix_vs_20d": _r(mk["vix_ratio"], 2)}


def earnings_conflict(tk, earnings, start_day, hold) -> tuple[bool, str | None]:
    """True if the company reported in the last 3 sessions (the dip is an earnings reaction)
    or reports before the hold window ends (gap risk)."""
    e = (earnings or {}).get(tk) or {}
    recent_cut = cal.prev_trading_day(start_day, 4)
    end = start_day
    for _ in range(hold):
        end = cal.next_trading_day(end)
    hit, nxt_s = False, None
    for key in ("next", "last"):
        v = e.get(key)
        if not v:
            continue
        try:
            ed = cal._d(v)
        except Exception:
            continue
        if recent_cut <= ed <= end:
            hit = True
        if key == "next" and ed >= start_day:
            nxt_s = str(ed)
    return hit, nxt_s


# Trend-continuation setups whose premise is the trend itself: a close below the 50-day ends it.
# (Measured Nov 2026: the same rule on the dip-buying Leader 7-Day Pullback cut its win rate 68.5% -> 64.5%,
# so dip strategies keep their wide stop and time stop instead.)
TREND_FOLLOWING = ("TREND_PULLBACK", "BREAKOUT_RETEST", "GAP_HOLD")


def exit_signal_text(plan_name, sp, dyn, target, stop, hold, earnings_next):
    parts = []
    if dyn and dyn != "none":
        parts.append(f"Sell at the close if {DYN_TEXT.get(dyn, dyn)} (the daily scans alert you).")
    parts.append(f"Time stop: sell at the close on day {hold} if neither the target ${target:.2f} "
                 f"nor the stop ${stop:.2f} has filled.")
    if plan_name in TREND_FOLLOWING:
        parts.append("Exit early on a close below the 50-day average.")
    parts.append("Once up 2 ATR, raise the stop to entry + 1 ATR to lock in part of the gain (scan will flag it).")
    if earnings_next:
        parts.append(f"Next earnings {earnings_next}: exit before it if still open.")
    return " ".join(parts)


CONDITION_STATE: dict = {}  # today's market condition and the strategies paused in it, from the last build_entries call
TOPUP_STATE: dict = {}  # how far the week is behind pace and what the top-up rule did, from the last build_entries call
BELOW_BAR: dict = {}  # this run's signals that clear no bar, for accurate withdrawal reasons
HELD_SECTORS: dict = {}  # open positions per sector bucket from the last build_entries call (saved in ctx)


def build_entries(ind, P, plans, state, earnings, universe, session_day, mode, partial_bar,
                  errors) -> tuple[list, list]:
    c = ind["close"]
    T = len(c) - 1
    asof = c.index[T].date()
    f = funds(state)
    gov = risk_governor(state, f["capital"], state["settings"])
    settings = {**state["settings"], "risk_pct": gov["risk_pct"]}
    open_tickers = {v["doc"].get("ticker") for v in state["trades"].values()
                    if v["doc"].get("status") == "open"}
    tiers = ind["tier"].to_dict() if ind.get("tier") is not None else {}
    ext_out = set(S.ext_rule(P)["excluded"])   # strategies that sit out on the wider list (weekly tier check)
    cands = []
    for name, plan in plans.items():
        try:
            entry_close = plan["entry_kind"] == "close"
            if mode == "preclose" and not entry_close:
                continue  # next-day limit setups are generated after the close
            if mode == "postclose" and entry_close:
                continue
            row = plan["mask"].values[T]
            js = np.nonzero(row)[0]
            if len(js) == 0:
                continue
            sp = P["strategies"][name]
            mdl = P.get("models", {}).get(name)
            off_full = float(P.get("live_adjust", {}).get(name, {}).get("offset", 0.0))
            off = min(0.0, off_full)  # grading uses only adjustments that make it stricter (M.grading_offsets)
            feats = S.features_at(ind, np.full(len(js), T), js)
            p = M.predict(mdl, feats, off)
            p_full = M.predict(mdl, feats, off_full) if off_full != off else p
            for k, j in enumerate(js):
                tk = c.columns[j]
                try:
                    atr = float(ind["atr10"].values[T, j])
                    close = float(c.values[T, j])
                    entry = close if entry_close else float(plan["limit"].values[T, j])
                    if not (math.isfinite(entry) and entry > 0 and math.isfinite(atr) and atr > 0):
                        continue
                    if plan["stop"]["kind"] == "level":
                        stop = float(plan["stop"]["frame"].values[T, j])
                        if not math.isfinite(stop) or stop >= entry:
                            stop = entry - 2.0 * atr
                    else:
                        stop = entry - plan["stop"]["mult"] * atr
                    tg = plan["target"]
                    if tg["kind"] == "level":
                        lv = float(tg["frame"].values[T, j])
                        lo, hi = entry + tg.get("min_atr", 0.25) * atr, entry + tg.get("cap_atr", 4) * atr
                        target = lo if not math.isfinite(lv) else min(max(lv, lo), hi)
                    else:
                        target = entry + tg["mult"] * atr
                    rr = (target - entry) / max(entry - stop, 1e-6)
                    if name in ext_out and tiers.get(tk) == "ext":
                        continue
                    cands.append({"name": name, "j": int(j), "ticker": tk, "tier": str(tiers.get(tk, "core")), "entry": entry,
                                  "stop": stop, "target": target, "rr": rr, "p": float(p[k]), "live_p": float(p_full[k]),
                                  "atr": atr, "close": close, "feats": feats.iloc[k].to_dict(),
                                  "model": mdl, "sp": sp, "plan": plan})
                except Exception as e:
                    errors.append(f"{name}/{tk}: {e!r}"[:200])
        except Exception as e:
            errors.append(f"strategy {name} failed: {e!r}"[:300])
    if not cands:
        return [], []
    # score: pooled robust-factor model when calibrated, else the per-strategy model
    pm = P.get("models", {}).get("_pooled")
    if pm and pm.get("kind") == "pooled":
        fdf = pd.DataFrame([cd["feats"] for cd in cands])
        names = [cd["name"] for cd in cands]
        try:
            adj = P.get("live_adjust") or {}
            # grade on the tested win odds (live adjustments may only make grading stricter, see M.grading_offsets);
            # the full adjustment shows in the win estimate
            p_, e_, ep_ = M.predict_pooled(pm, fdf, names, M.grading_offsets(adj))
            sc_ = M.score_pooled(p_, ep_)
            p_live = M.predict_pooled(pm, fdf, names, adj)[0] if adj else p_
            # strategies graded on their own tested record (M.apply_standalone): A+ in their market conditions
            p_, sc_, own_ = M.apply_standalone(P, names, p_, sc_, M.grading_offsets(adj))
            p_live = M.apply_standalone(P, names, p_live, sc_, adj)[0]
            for cd, pv, ev, epv, scv, plv, ow in zip(cands, p_, e_, ep_, sc_, p_live, own_):
                cd.update(p=float(pv), exp_ret=float(ev), e_pct=float(epv), score=float(scv), live_p=float(plv))
                if ow:
                    cd["standalone"] = True
        except Exception as e:
            errors.append(f"pooled model failed, using per-strategy scores: {e!r}"[:200])
            pm = None
    if not (pm and pm.get("kind") == "pooled"):
        for cd in cands:
            cd["score"] = float(M.score(np.array([cd["p"]]), pd.DataFrame([cd["feats"]]), cd["model"], np.array([cd["rr"]]))[0])
    table = P["grading"].get("score_win_table") or []
    ext_add = float(S.ext_rule(P).get("pwin_add") or 0)
    ext_bar = float(P["grading"].get("aplus_pwin", 0)) + ext_add
    for cd in cands:
        cd["grade"] = M.grade(cd["score"], cd["p"], P["grading"])
        if ext_add > 0 and cd.get("tier") == "ext" and cd["grade"] == "A+" and cd["p"] < ext_bar:
            cd["grade"], cd["ext_bar_miss"] = "A", True   # A+ on the original list's bar, not on the wider list's own
        cd["model_p"] = cd["p"]
        cd["p"] = shown = cd.get("live_p", cd["model_p"])  # the win estimate carries the live record in full
        for row in ([] if cd.get("standalone") else table):  # Win % = how often past setups with this score actually won
            if row["lo"] <= cd["score"] < row["hi"]:
                n = row["n"]
                cd["p"] = (row["win"] * n + shown * 30) / (n + 30)
                cd["band_avg"] = row["avg"]
                break
    # market conditions: a strategy paused in today's condition (validated on 2022-now data, or by its own
    # live record there) sends nothing today
    PC = P.get("conditions") or {}
    mk_ = ind["market"].iloc[-1]
    cond_today = S.condition_of(mk_.get("spy_above200"), mk_.get("vix_ratio"), mk_.get("spy_ret5"))
    paused = {n for src in ("gates", "gates_live") for n, v in (PC.get(src) or {}).items() if cond_today in (v or {})}
    CONDITION_STATE.clear()
    CONDITION_STATE.update(condition=cond_today, paused=sorted(paused),
                           skipped=sum(1 for cd in cands if cd["name"] in paused))
    if paused:
        cands = [cd for cd in cands if cd["name"] not in paused]
    # one setup per ticker: best score
    best = {}
    for cd in cands:
        if cd["ticker"] in open_tickers:
            continue
        b = best.get(cd["ticker"])
        if b is None or cd["score"] > b["score"]:
            best[cd["ticker"]] = cd
    # equal score and win estimate (own-record setups on the same day all share theirs): the stronger trend first.
    # Within Fear-Fade ETF days the third furthest above the 50-day average won as often and earned about twice
    # the average of the third nearest it, 2008-2021 and 2022-now alike; the replays keep ties unordered.
    # The wider list ranks after the original list: its setups are served and fill the slots the original list leaves
    # free, but never displace it (the weekly tier check replays the desk exactly this way).
    ranked = sorted(best.values(), key=lambda x: (x.get("tier") == "ext", -x["score"], -x["p"],
                                                  -float((x.get("feats") or {}).get("dist50") or 0.0)))
    # weekly minimum: from Wednesday's post-close scan on, top the week up to `min_week`
    # setups with the best grade-A candidates (clearly labelled as such)
    G = P["grading"]
    wk_start = (asof - dt.timedelta(days=asof.weekday())).isoformat()

    def sendable(cd) -> bool:
        # the same two checks the setup list below applies: a setup that fails them is never sent, so it must
        # neither count toward the week's pace nor use up a top-up slot (Nov 12: a top-up dropped here after
        # being counted left the week one short while the email said two were added)
        conflict, _ = earnings_conflict(cd["ticker"], earnings, session_day, int(cd["sp"]["max_hold"]))
        return not conflict and cd["rr"] >= 0.2
    # the top-up rule is tuned on its own (weekly recalibration, replaying this exact rule) and follows the
    # top-ups' own live record: normal, tight (must also clear the A+ win estimate) or off
    tmode = str(G.get("topup_mode") or "normal")
    floor = float(G.get("topup_floor", G.get("aplus_score", 74) - 8))
    top_p = float(G.get("topup_pwin", float(G.get("aplus_pwin", 0.62)) - 0.03))
    if tmode == "tight":
        floor = max(floor, float(G.get("aplus_score", 80)) - 8)
        top_p = max(top_p, float(G.get("aplus_pwin", 0.62)))
    no_topup = set((G.get("topup_excluded") or {}).keys()) | set((G.get("topup_excluded_live") or {}).keys())
    off = tmode == "off" or bool(G.get("topups_off")) or G.get("topup_ok") is False

    ext = S.ext_rule(P)
    ext_aplus_only = ext["status"] != "on"  # the extension tier tops a week up only once its top-ups are proven

    def topup_ok(cd) -> bool:
        mp = cd.get("model_p", cd["p"])  # the model's own win estimate, as in the backtest replay
        return (not off and cd["grade"] != "A+" and cd["score"] >= floor and mp >= top_p and cd["name"] not in no_topup
                and not (ext_aplus_only and cd.get("tier") == "ext") and sendable(cd))
    # The week so far counts setups that are still live: never one a later scan withdrew. Setups an earlier run of
    # this same scan sent for today's signals (a Scan now after the post-close scan) count once, and only while
    # they still qualify; this run withdraws the ones that no longer do (Nov 12).
    ov = current_overlay(state)
    pre_kind = mode == "preclose"
    week_prev, prior = 0, {}
    for aid, v in state["alerts"].items():
        d_ = v["doc"]
        sd = str(d_.get("signal_date", ""))
        if (d_.get("type") != "entry" or sd < wk_start or d_.get("status") == "withdrawn"
                or (ov.get(aid) or {}).get("withdrawn")):
            continue
        if sd == str(asof) and str(d_.get("scan_id", "")).endswith("preclose") == pre_kind:
            prior[d_.get("ticker")] = d_.get("grade_kind") or ("aplus" if d_.get("grade") == "A+" else "topup")
        else:
            week_prev += 1
    kept = {cd["ticker"] for cd in ranked if cd["ticker"] in prior
            and ((cd["grade"] == "A+" and sendable(cd)) or topup_ok(cd))}
    week_so_far = week_prev + len(kept)
    n_aplus = sum(1 for cd in ranked if cd["grade"] == "A+" and sendable(cd) and cd["ticker"] not in prior)
    # paced through the week (1 by Monday night, 2 by Tuesday, min_week from Wednesday on) so a calm week
    # doesn't leave you without setups until Wednesday; A+ setups always count first
    wmin = week_min(settings)
    pace = min(wmin, asof.weekday() + 1)  # one more each night: 1 by Monday ... 5 by Friday
    behind = max(0, pace - week_so_far - n_aplus) if mode == "postclose" else 0
    need = 0 if off else behind
    TOPUP_STATE.clear()
    TOPUP_STATE.update(behind=behind, pace=pace, week_so_far=week_so_far + n_aplus, floor=floor, top_p=top_p,
                       mode="off" if off else tmode, ok=G.get("topup_ok", True), sent=0)
    tw, tn = G.get("oos_topup_win_rate"), int(G.get("oos_topup_trades") or 0)
    for cd in ranked:
        if not topup_ok(cd):
            continue
        if cd["ticker"] in prior:
            cd["grade"], cd["topup"] = "A", True  # sent earlier tonight and still qualifies: counted once already
        elif need > 0:
            cd["grade"], cd["topup"] = "A", True
            need -= 1
            TOPUP_STATE["sent"] += 1
        else:
            continue
        mp = cd.get("live_p", cd.get("model_p", cd["p"]))  # the live record shows in the estimate, never in grading
        if tw and tn:  # shown win %: how this exact top-up rule's picks actually did, not the score band's average
            cd["p"] = (float(tw) * tn + mp * 30) / (tn + 30)
    BELOW_BAR.clear()
    for cd in ranked:
        if cd["grade"] != "A+" and not cd.get("topup"):
            BELOW_BAR[cd["ticker"]] = {"score": float(cd["score"]), "model_p": float(cd.get("model_p", cd["p"])),
                                       "floor": floor, "top_p": top_p, "aplus_score": float(G.get("aplus_score", 0)),
                                       "aplus_pwin": float(G.get("aplus_pwin", 0)),
                                       # the wider list trades behind its own higher bar (Nov 22: 80%+ against 76%+)
                                       **({"tier": "ext", "ext_pwin": float(G.get("aplus_pwin", 0)) + ext_add,
                                           "ext_only": bool(S.ext_rule(P).get("aplus_only", True))}
                                          if cd.get("tier") == "ext" else {})}
    out, near = [], []
    cap_left = int(settings.get("max_open_positions", P["risk"]["max_open"])) - f["open_count"]
    cash_left = f["cash"]
    # sector concentration: correlated dips in one sector behave like one big position
    def sector_of(tk):
        if tk in universe.index:
            u = universe.loc[tk]
            sec = u["sector"] if isinstance(u["sector"], str) else None
            return sec or (u["name"] if u["type"] != "stock" else None)
        return None
    sec_count = {}
    for v in state["trades"].values():
        if v["doc"].get("status") == "open":
            sc = sector_of(v["doc"].get("ticker"))
            if sc:
                sec_count[sc] = sec_count.get(sc, 0) + 1
    HELD_SECTORS.clear()
    HELD_SECTORS.update(sec_count)
    rank, featured_sec, featured_strat = 0, {}, {}
    for cd in ranked:
        hold = int(cd["sp"]["max_hold"])
        conflict, e_next = earnings_conflict(cd["ticker"], earnings, session_day, hold)
        if conflict:
            continue  # never trade an earnings reaction or carry a swing through earnings
        if cd["rr"] < 0.2:
            continue  # too lopsided: one stop-out erases five targets
        u = universe.loc[cd["ticker"]] if cd["ticker"] in universe.index else None
        meta = S.meta(cd["name"], P)
        is_ext = cd.get("tier") == "ext"
        sset = settings if not (is_ext and ext["size_mult"] < 1) else {**settings, "risk_pct": float(settings.get("risk_pct", P["risk"]["risk_pct"])) * ext["size_mult"]}
        size = size_position(cd["entry"], cd["stop"], f["capital"], cash_left, P,
                             min(cd["score"], 89.9) if sset is not settings else cd["score"], sset)  # part size stays part size
        e_win = cd["p"]
        mdl = cd["model"] or {}
        aw, al = mdl.get("avg_win", 0.025), mdl.get("avg_loss", -0.035)
        doc = {
            "type": "entry", "status": "new", "ticker": cd["ticker"],
            "name": (u["name"] if u is not None and isinstance(u["name"], str) else cd["ticker"]),
            "asset_type": (u["type"] if u is not None and isinstance(u["type"], str) else "stock"),
            "sector": (u["sector"] if u is not None and isinstance(u["sector"], str) else None),
            "strategy": cd["name"], "strategy_label": meta["label"], "family": meta["family"],
            "grade": cd["grade"], "score": round(cd["score"], 1), "win_pct": round(100 * e_win, 1),
            "model_win_pct": round(100 * cd.get("model_p", e_win), 1),
            "exp_return_pct": round(100 * (cd["exp_ret"] if "exp_ret" in cd else (e_win * aw + (1 - e_win) * al)), 2),
            "entry": _r(cd["entry"]), "stop": _r(cd["stop"]), "target": _r(cd["target"]),
            "rr": _r(cd["rr"], 2), "risk_per_share": _r(cd["entry"] - cd["stop"]),
            "reward_per_share": _r(cd["target"] - cd["entry"]),
            "order": (close_order_text(cd["entry"], cd["stop"], cd["target"]) if cd["plan"]["entry_kind"] == "close"
                      else f"Buy LIMIT ${cd['entry']:.2f}, day order for {session_day} "
                           f"(place before the 6:30 AM PT open). Attach stop ${cd['stop']:.2f} and "
                           f"limit-sell target ${cd['target']:.2f} once filled (bracket/OCO)."),
            "valid_for": str(session_day if cd["plan"]["entry_kind"] != "close" else asof),
            "entry_kind": cd["plan"]["entry_kind"],
            "hold_max_days": hold, "valid_days": int(cd["plan"].get("valid_days", 1)),
            "hold_typical_days": int(max(1, round((mdl.get("avg_hold") or min(4, hold)) ))),
            "dyn_exit": cd["plan"]["dyn_exit"],
            "exit_signal": exit_signal_text(cd["name"], cd["sp"], cd["plan"]["dyn_exit"], cd["target"],
                                            cd["stop"], hold, e_next),
            "shares": size["shares"], "shares_wanted": size.get("shares_wanted"), "fractional": size["fractional"],
            "total_cost": size["total_cost"], "risk_usd": size["risk_usd"], "pct_of_capital": size["pct_of_capital"],
            "size_note": size["note"], "earnings_next": e_next,
            "last_close": _r(cd["close"]), "atr": _r(cd["atr"]),
            "signal_date": str(asof), "news_check": "pending", "news_note": None,
            "why": why_text(cd, meta.get("about") or ""),
            "features": {k: _r(v, 4) for k, v in cd["feats"].items()},
            "partial_bar": bool(partial_bar),
        }
        doc["grade_kind"] = "topup" if cd.get("topup") else ("aplus" if cd["grade"] == "A+" else "watch")
        if cd.get("standalone"):  # A+ on the strategy's own tested record, not the pooled model
            sa = M.standalone_of(P, cd["name"]) or {}
            doc["standalone"] = True
            doc["grade_note"] = sa.get("note") or ("A+ on this strategy's own tested record in today's market condition, "
                                                   "not on the pooled model's score.")
        if cd.get("tier") == "ext":  # from the wider list: say so, with what makes it tradable
            doc["tier"] = "ext"
            cap, dvm = (u.get("cap_b") if u is not None else None), (u.get("dv_m") if u is not None else None)
            bits = []
            try:
                if cap is not None and math.isfinite(float(cap)):
                    bits.append(f"${float(cap):,.1f}B company")
                if dvm is not None and math.isfinite(float(dvm)):
                    bits.append(f"trades about ${float(dvm):,.0f}M a day")
            except Exception:
                bits = []
            doc["list_note"] = ("From the wider list (stocks and ETFs beyond the S&P 500, screened every day for size and "
                                "trading volume)" + (": " + ", ".join(bits) if bits else "") + ". Same rules"
                                + (" and the same A+ bar" if not ext.get("pwin_add") else
                                   f", and a higher A+ bar than the original list (model win odds of {100 * (float(G.get('aplus_pwin', 0)) + ext['pwin_add']):.0f}%+ "
                                   f"instead of {100 * float(G.get('aplus_pwin', 0)):.0f}%+), because the model was never tuned on these tickers")
                                + (f"; sized at {round(100 * ext['size_mult'])}% of the usual risk because mid-caps move more."
                                   if ext["size_mult"] < 1 else "."))
        if cond_today:
            doc["market_condition"] = cond_today
            tb = (((PC.get("table") or {}).get(cd["name"]) or {}).get(cond_today) or {}).get("oos") or {}
            gk = "topup" if cd.get("topup") else "aplus"
            gr = (PC.get(gk) or {}).get(cond_today) or {}
            parts = []
            if gr.get("trades"):
                parts.append(f"{'weekly top-ups' if gk == 'topup' else 'A+ setups'} won {100 * gr['win_rate']:.0f}% of {gr['trades']}")
            if tb.get("trades"):
                parts.append(f"all {meta['label']} setups {100 * tb['win_rate']:.0f}% of {tb['trades']} (average {100 * (tb['avg_ret'] or 0):+.2f}%)")
            if parts:
                doc["condition_note"] = f"In {S.CONDITION_PLURAL[cond_today]} (today's condition), 2022-now: " + "; ".join(parts) + "."
            awd = (PC.get("all_weather") or {}).get(cd["name"]) or {}
            if awd.get("all_weather"):
                doc["all_weather"] = True
                doc["condition_note"] = ((doc.get("condition_note") or "") + " "
                                         + S.all_weather_sentence(awd, meta["label"])).strip()
        if cd.get("topup"):
            doc["grade"] = "A"
            ta, aw = G.get("oos_topup_avg_ret"), G.get("oos_aplus_win_rate")
            tested = (f" Testing this exact rule on 2022-now data: top-ups won {100 * float(tw):.0f}% of {tn} (average "
                      f"{100 * float(ta or 0):+.1f}% a trade) vs {100 * float(aw or 0):.0f}% for A+ setups." if tw and tn else "")
            doc["topup_note"] = (f"Weekly top-up: sent because this week is behind its pace of {wmin} setups a week (one more "
                                 f"each weekday). It is the best setup below the A+ bar that clears the top-up bar (score "
                                 f"{floor:.0f}+, model win {100 * top_p:.0f}%+).{tested}")
        doc["sector_key"] = sector_of(cd["ticker"])
        if cd["ticker"] in prior:
            doc["sent_earlier"] = True  # an earlier run tonight already sent it: same order, place it once
        if cd["grade"] == "A+" or cd.get("topup"):
            sc = doc["sector_key"]
            # top picks: best scores first, at most 2 per sector (counting open positions) and 3 per strategy
            blocked = feature_block(sc, cd["name"], rank, sec_count, featured_sec, featured_strat, meta["label"])
            if blocked is None:
                rank += 1
                doc["rank"] = rank
                if rank <= PLACE_FIRST:
                    doc["place_first"] = True
                if sc:
                    featured_sec[sc] = featured_sec.get(sc, 0) + 1
                featured_strat[cd["name"]] = featured_strat.get(cd["name"], 0) + 1
                if rank > cap_left:
                    doc["capacity_note"] = (f"Ranked #{rank} tonight and you have {max(cap_left, 0)} free position "
                                            "slot(s). Place it only if you skip a higher-ranked setup, or once "
                                            "a position closes.")
                else:
                    cash_left -= size["total_cost"]
            else:
                doc["rank"] = None
                doc["also_qualified"] = True
                doc["capacity_note"] = optional_note(blocked)
            out.append(doc)
        elif cd["grade"] == "A" and len(near) < 8:
            near.append(doc)
    return out, near


def why_text(cd, about: str = "") -> list[str]:
    f = cd["feats"]
    w = []
    if about:  # the setup's own trigger first (not every strategy is an oversold dip)
        w.append("Setup: " + about.strip().rstrip("."))
    if f.get("rsi2") is not None and f["rsi2"] == f["rsi2"]:
        w.append(f"RSI(2) {f['rsi2']:.1f}" + (": short-term oversold" if f["rsi2"] < 20 else ""))
    if f.get("dist200") == f.get("dist200") and f.get("dist200") is not None:
        w.append(f"{100 * f['dist200']:+.1f}% vs 200-day average (long-term uptrend)")
    if f.get("rs_pct") is not None and f.get("is_etf", 0) < 0.5:
        rs = f["rs_pct"]
        w.append(f"Relative strength percentile {100 * rs:.0f}" + (" (weak: the model discounts it; the setup still cleared the bar)"
                                                                 if rs < 0.44 else " (a leader)" if rs >= 0.8 else ""))
    if f.get("depth_atr") == f.get("depth_atr") and f.get("depth_atr") is not None:
        w.append(f"{f['depth_atr']:.1f} ATR below its 5-day average")
    if f.get("spy_above200", 0) >= 0.5:
        w.append("Market (SPY) above its 200-day")
    if f.get("sector_up", 0) >= 0.75:
        w.append("Sector trend up")
    w.append(f"Reward:risk {cd['rr']:.2f} to the first target; win odds favour the bounce")
    return w


def current_overlay(state) -> dict:
    """Each alert's latest scan-side update, newest scan wins: the same view the dashboard shows."""
    scans = sorted((v["doc"] for v in (state.get("scans") or {}).values()), key=lambda d: str(d.get("started_at") or ""))
    ov: dict = {}
    for sc in scans:
        for aid, u in (sc.get("alert_updates") or {}).items():
            if isinstance(u, dict):
                ov[aid] = {**u, "_scan": sc.get("id"), "_at": sc.get("started_at")}
    return ov


def overlay_ctx(state, mode, session_day, today, now) -> dict:
    """What a later step needs to refresh alerts that already exist on the dashboard."""
    existing = [aid for aid, v in state["alerts"].items() if v["doc"].get("type") == "entry"]
    window = {}
    for aid, v in state["alerts"].items():
        a = v["doc"]
        if a.get("type") != "entry" or a.get("status") not in ("new", "placed", None):
            continue
        sid = str(a.get("scan_id", ""))
        if mode == "postclose" and str(a.get("valid_for")) == str(session_day) and not sid.endswith("preclose"):
            window[aid] = {"ticker": a.get("ticker"), "status": a.get("status")}
        elif mode == "preclose" and str(a.get("valid_for")) == str(today) and sid.endswith("preclose"):
            window[aid] = {"ticker": a.get("ticker"), "status": a.get("status")}
    return {"existing_entry_ids": existing, "window": window, "when": now.strftime("%-I:%M %p").lower()}


def position_alert_updates(existing: dict, positions: list, scan_id: str, when: str) -> dict:
    """This scan's view of the exit and stop alerts earlier scans left open. Each open position has one current
    instruction: the one this scan just worked out. An open alert for a position this scan re-checked is either
    refreshed (the same signal today: new wording, price, P&L and day count) or superseded (the signal no longer
    applies, or today's alert replaces an older day's). The dashboard and every count then follow the latest scan."""
    cur = {}
    for pos in positions:
        sigs = {sg["code"]: sg for sg in pos.get("signals", [])
                if sg["level"] in ("alert", "good", "info") or sg["code"] in CHECK_CODES}
        cur[pos["trade_id"]] = (pos, sigs)
    ups = {}
    for aid, v in existing.items():
        d = v["doc"]
        if d.get("type") not in ("exit", "adjust") or d.get("status") != "new" or d.get("trade_id") not in cur:
            continue
        pos, sigs = cur[d["trade_id"]]
        sg = sigs.get(d.get("code"))
        if sg is not None and aid == f"x_{pos['asof']}_{pos['trade_id']}_{sg['code']}":
            ups[aid] = {"action": sg["action"], "urgency": sg["urgency"], "text": sg["text"], "new_stop": sg.get("new_stop"),
                        "last": pos["last"], "unrealized": pos["unrealized"], "days_held": pos["days_held"],
                        "days_left": pos["days_left"], "refreshed_by": scan_id,
                        "shares": pos.get("shares"), "cost": pos.get("cost"), "size_pct": pos.get("size_pct")}
        else:
            lbl = (pos.get("status") or {}).get("label") or "no action needed"
            ups[aid] = {"status": "superseded", "superseded_by": scan_id,
                        "superseded_note": f"Re-checked by the {when} scan: {lbl.lower()}."}
    return ups


def withdrawn_core(reason) -> str:
    """The why of a withdrawal, without its own "Withdrawn at ...:" lead-in or "Don't place it" ending (the
    pre-market line adds both), so the line never says either twice."""
    r = str(reason or "").strip()
    r = re.sub(r"^Withdrawn(?: at .{1,40}?)?:\s+", "", r)
    r = re.sub(r"\s*Don't place it\b[^.]*\.?\s*$", "", r).strip()
    return r or "it no longer qualifies."


CARRY_WITHDRAWN_SESSIONS = 5   # longer than any question about an order (3 sessions) and the dashboard's view of it


def carry_withdrawn(ups: dict, prev_ov: dict, state: dict, today, last_session=None) -> dict:
    """Withdrawals of setups still unanswered, copied forward into this scan's alert_updates, marked "carried".
    Nov 18, 2026: Monday's pre-market check withdrew MRNA (news: guidance change; "cancel today's order"). A scan
    loads only the newest 6 scans, so by Tuesday evening the withdrawal had dropped out of its view and the scans
    asked "did your MRNA order fill?" for two days, while the dashboard, which loads 40 scans, still knew it was
    withdrawn and offered no button to answer. A withdrawal is now carried by every scan while the setup is
    unanswered and recent, so no scan can forget it. Carried entries are not news: the email and the headline list
    only this scan's own withdrawals."""
    cut = str(cal.prev_trading_day(today, CARRY_WITHDRAWN_SESSIONS))
    for aid, u in (prev_ov or {}).items():
        if aid in ups or not (u or {}).get("withdrawn"):
            continue
        a = ((state.get("alerts") or {}).get(aid) or {}).get("doc") or {}
        if a.get("type") != "entry" or a.get("status") not in ("new", "placed", None):
            continue
        if str(a.get("valid_for") or "")[:10] < cut:
            continue
        if (last_session is not None and a.get("status") != "placed" and is_swap_list(a, u)
                and not optional_kept(a.get("valid_for"), last_session)):
            continue  # an optional setup's withdrawal is not carried past the day after its own day (Nov 25); a placed order's always is
        ups[aid] = {"withdrawn": True, "withdrawn_reason": u.get("withdrawn_reason"), "rank": None,
                    "ticker": u.get("ticker") or a.get("ticker"), "carried": True,
                    "withdrawn_at": u.get("withdrawn_at") or u.get("_at")}
    return ups


def _entry_id(e: dict) -> str:
    return f"e_{e['valid_for']}_{e['ticker']}_{e['strategy']}".replace("^", "")


def hold_at_limit(w: dict, universe, P: dict, state: dict, entries: list, earnings, session_day, mode: str, now,
                  errors: list) -> list:
    """Pre-close scan: a buy-near-the-close setup an earlier scan sent today is not withdrawn only because the price
    has lifted above its limit. The order is a limit at the alert price, so it can only fill at or under it; the
    question is whether the setup is still on at that price. Each such alert is re-tested on today's bar with the
    price at its limit (the day's low moved down with it when needed): if it still clears its grade there, it stays
    on with a note, and the limit does the rest. Below or at its limit and no longer a setup is a real withdrawal.
    Nov 18, 2026: FAS was sent A+ at 7:20 AM ($161.42 limit); the 12:26 PM scan withdrew it when it traded higher;
    it closed at $161.36, still A+, so a working order would have filled on a valid setup."""
    today = now.date()
    c = w["close"]
    if not len(c) or c.index[-1].date() != today:
        return []
    live = {_entry_id(e) for e in entries}
    ov = current_overlay(state)
    cands = {}
    for aid, v in state["alerts"].items():
        a = v["doc"]
        at_close = a.get("entry_kind") == "close" or str(a.get("order", "")).startswith("Buy near the close")
        if (a.get("type") != "entry" or not at_close or str(a.get("valid_for")) != str(today) or aid in live
                or a.get("status") not in ("new", "placed", None)):
            continue
        prev = ov.get(aid) or {}
        if prev.get("withdrawn") and not str(prev.get("withdrawn_reason") or "").startswith("No longer"):
            continue  # dropped by a news or pre-market check: the price is not the reason
        tk = a.get("ticker")
        try:
            lim = float(a.get("entry"))
        except (TypeError, ValueError):
            continue
        if tk not in c.columns or not (math.isfinite(lim) and lim > 0):
            continue
        px = float(c[tk].iloc[-1])
        if not (math.isfinite(px) and px > lim):
            continue  # at or under its limit and still not a setup: something other than the price changed
        cands[aid] = (tk, lim, px, a)
    if not cands:
        return []
    w2 = dict(w)
    w2["close"], w2["low"] = w["close"].copy(), w["low"].copy()
    for tk, lim, px, a in cands.values():
        j = w2["close"].columns.get_loc(tk)
        w2["close"].iat[-1, j] = lim
        lo = float(w2["low"].iat[-1, j])
        w2["low"].iat[-1, j] = min(lo, lim) if math.isfinite(lo) else lim
    saved = [(g, dict(g)) for g in (CONDITION_STATE, TOPUP_STATE, BELOW_BAR, HELD_SECTORS)]
    try:
        ind2 = I.compute(w2, universe)
        plans2 = S.all_plans(ind2, P)
        e2, _ = build_entries(ind2, P, plans2, state, earnings, universe, session_day, mode, True, [])
    finally:  # the re-test must not change what the real run reports
        for g, snap in saved:
            g.clear()
            g.update(snap)
    by_id = {_entry_id(e): e for e in e2}
    when = now.strftime("%-I:%M %p")
    out = []
    for aid, (tk, lim, px, a) in cands.items():
        e = by_id.get(aid)
        if not e:
            continue
        if a.get("grade") == "A+" and e.get("grade") != "A+":
            continue  # at its limit it would no longer be A+: withdraw it as before
        if e.get("grade") != "A+" and not e.get("topup_note"):
            continue
        e["held_at_limit"], e["price_now"] = True, round(px, 2)
        e["hold_note"] = (f"At {when} PT {tk} was ${px:.2f}, above your ${lim:.2f} limit, so it is not a setup at this "
                          f"moment. Re-tested at ${lim:.2f} it is still {'A+' if e.get('grade') == 'A+' else 'a weekly top-up'}: "
                          f"if it comes back to ${lim:.2f} or under by the close, it is the same setup. Keep the plan: a limit "
                          f"at ${lim:.2f} in the last 10 minutes, never higher. If the price stays above it, the order doesn't "
                          "fill, and that is the right result.")
        out.append(e)
    return out


def below_bar_reason(bb: dict, when) -> str:
    """Why a sent setup no longer qualifies, against the bar that applies to it. A wider-list ticker trades behind its
    own higher A+ bar and sends no top-ups; on Nov 22 its withdrawals quoted the original list's 76% bar beside a
    model win of 80% (just under the wider list's 80%), which read as a contradiction."""
    head = (f"No longer clears the bar in the {when} scan: score {bb['score']:.1f}, model win "
            f"{100 * bb['model_p']:.1f}%" if bb.get("tier") == "ext" else
            f"No longer clears the bar in the {when} scan: score {bb['score']:.1f}, model win {100 * bb['model_p']:.0f}%")
    if bb.get("tier") == "ext":
        return (head + f" (wider list: A+ only, score {bb['aplus_score']:.0f}+ and model win {100 * bb['ext_pwin']:.0f}%+, "
                f"higher than the original list's {100 * bb['aplus_pwin']:.0f}% because the model was never tuned on these "
                "tickers; this week's recalibration set that bar).")
    return (head + f" (weekly top-up bar: score {bb['floor']:.0f}+ and model win {100 * bb['top_p']:.0f}%+; "
            f"A+ bar: score {bb['aplus_score']:.0f}+ and {100 * bb['aplus_pwin']:.0f}%+).")


def overlay_diff(u: dict, card: dict | None) -> dict:
    """Only what differs from the alert card already on the dashboard. The dashboard lays the newest scan's update
    over the card itself (not over earlier updates), so a field equal to the card's says nothing. Nov 22, 2026: 414
    full refreshes made a 494 KB scan document (limit 256 KB); trimmed they were about 65 KB."""
    if not isinstance(card, dict):
        return u
    out = {k: v for k, v in u.items() if k in ALWAYS_SENT or card.get(k) != v}
    return out


def build_overlay(scan_doc: dict, entries: list, ctx: dict, alerts: dict | None = None) -> dict:
    ups = {}
    live = {e["id"] for e in entries}
    existing = set(ctx.get("existing_entry_ids") or [])
    for e in entries:
        if e["id"] in existing:
            u = {**{k: e.get(k) for k in SCAN_OWNED + PLAN_FIELDS}, "withdrawn": False}
            if e.get("news_check") in (None, "pending"):  # not news-checked this run: keep the earlier verdict
                u.pop("news_check", None)
                u.pop("news_note", None)
            card = ((alerts or {}).get(e["id"]) or {}).get("doc")
            ups[e["id"]] = overlay_diff(u, card)
    dropped = {d["ticker"]: d["reason"] for d in scan_doc.get("news_dropped") or []}
    for aid, a in (ctx.get("window") or {}).items():
        if aid in live:
            continue
        tk = a.get("ticker")
        bb = (scan_doc.get("below_bar") or BELOW_BAR).get(tk)
        reason = (f"Dropped by the {ctx.get('when')} scan's news check: {dropped[tk]}" if tk in dropped else
                  (below_bar_reason(bb, ctx.get('when'))
                   if bb else
                   f"No longer qualifies in the {ctx.get('when')} scan (price or indicators moved, or a stronger setup "
                   "on the same ticker replaced it)."))
        ups[aid] = {"withdrawn": True, "withdrawn_reason": reason, "rank": None, "ticker": tk}
    for c in scan_doc.get("premarket_checks") or []:
        if c.get("verdict") == "cancel" and c.get("alert_id"):
            ups[c["alert_id"]] = {"withdrawn": True, "withdrawn_reason": f"Pre-market check: {c.get('text')}", "rank": None,
                                  "ticker": c.get("ticker")}
    ups.update(ctx.get("position_alert_updates") or {})
    return ups


def headline(scan_doc: dict) -> str:
    if scan_doc.get("status") == "closed":
        return f"Market closed ({scan_doc.get('closed_reason') or 'holiday'})"
    c = scan_doc.get("counts") or {}
    if scan_doc.get("late_check"):     # only what is new since the 12:25 PM scan
        n_top = int(c.get("topups") or 0)
        n_ap = max(0, int(c.get("aplus") or 0) - n_top)
        n_sig = len(scan_doc.get("late_new_signals") or [])
        bits = [x for x in (f"{n_ap} new A+ setup{'s' if n_ap != 1 else ''} to buy near the close" if n_ap else None,
                            f"{n_top} new weekly top-up{'s' if n_top != 1 else ''}" if n_top else None,
                            f"{n_sig} new position alert{'s' if n_sig != 1 else ''}" if n_sig else None) if x]
        first = cal.first_scan_label(str(scan_doc.get("session_day") or scan_doc.get("started_at") or "")[:10] or cal.now_pt().date())
        return "Late check: " + (", ".join(bits) if bits else f"nothing new since the {first} scan")
    bits = []
    n_top = int(c.get("topups") or 0)
    n_ap = max(0, int(c.get("aplus") or 0) - n_top)
    if n_ap:
        bits.append(f"{n_ap} A+ setup{'s' if n_ap != 1 else ''}")
    if n_top:
        bits.append(f"{n_top} grade-A weekly top-up{'s' if n_top != 1 else ''}")
    if c.get("sent_earlier"):
        bits.append(f"{c['sent_earlier']} sent earlier" + (" tonight" if scan_doc.get("mode") != "preclose" else " today"))
    if c.get("exit_alerts"):
        bits.append(f"{c['exit_alerts']} exit alert{'s' if c['exit_alerts'] != 1 else ''}")
    if c.get("stop_raises"):
        bits.append(f"{c['stop_raises']} stop{'s' if c['stop_raises'] != 1 else ''} to raise")
    if c.get("fills_to_confirm"):
        bits.append(f"{c['fills_to_confirm']} fill{'s' if c['fills_to_confirm'] != 1 else ''} to confirm")
    if c.get("orders_to_record"):
        bits.append(f"{c['orders_to_record']} order{'s' if c['orders_to_record'] != 1 else ''} probably filled: record")
    if c.get("orders_to_check"):
        bits.append(f"{c['orders_to_check']} order{'s' if c['orders_to_check'] != 1 else ''} to check: filled or not?")
    if c.get("positions_to_check"):
        bits.append(f"{c['positions_to_check']} position{'s' if c['positions_to_check'] != 1 else ''} to check")
    pmc = scan_doc.get("premarket_checks") or []
    cancels = sum(1 for x in pmc if x.get("verdict") == "cancel" or (x.get("verdict") == "withdrawn" and x.get("placed")))
    if cancels:
        bits.append(f"{cancels} order{'s' if cancels != 1 else ''} to cancel")
    dont = sum(1 for x in pmc if x.get("verdict") == "withdrawn" and not x.get("placed"))
    if dont:
        bits.append(f"{dont} withdrawn setup{'s' if dont != 1 else ''} not to place")
    wd = sum(1 for v in (scan_doc.get("alert_updates") or {}).values() if v.get("withdrawn") and not v.get("carried"))
    if wd:
        bits.append(f"{wd} withdrawn")
    nu = scan_doc.get("news_unverified") or []
    if nu:
        bits.append(f"news not verified on {len(nu)}: " + ", ".join(nu[:4]) + ("…" if len(nu) > 4 else ""))
    out = " · ".join(bits) if bits else "No action needed"
    ri = scan_doc.get("run_issues") or []
    if ri:
        out = f"⚠ {len(ri)} run problem{'s' if len(ri) != 1 else ''} · " + out
    if (scan_doc.get("data") or {}).get("status") not in (None, "ok"):
        out = "⚠ data " + str(scan_doc["data"]["status"]) + " · " + out
    return out


# Which position signals mean what for the headline and the email. Every code the monitor can raise is in
# exactly one group, so nothing about an open position can fall through to "No action needed".
EXIT_CODES = {"EXIT_RULE", "TIME_STOP", "TREND_BREAK", "EARNINGS", "GAP_BELOW_STOP", "GAP_ABOVE_TARGET", "NEWS_SELL"}
FILL_CODES = {"STOP_HIT", "TARGET_HIT"}
RAISE_CODES = {"RAISE_STOP"}
NOTICE_CODES = {"TIME_STOP_NEXT", "MARKET_STRESS"}
CHECK_CODES = {"NO_DATA"}


def signal_counts(positions: list) -> dict:
    sigs = [sg for p in positions for sg in p.get("signals", [])]
    return {"exit_alerts": sum(1 for sg in sigs if sg["code"] in EXIT_CODES),
            "fills_to_confirm": sum(1 for sg in sigs if sg["code"] in FILL_CODES),
            "stop_raises": sum(1 for sg in sigs if sg["code"] in RAISE_CODES),
            "positions_to_check": sum(1 for sg in sigs if sg["code"] in CHECK_CODES),
            "notices": sum(1 for sg in sigs if sg["code"] in NOTICE_CODES)}


def email_headline(scan_doc: dict) -> str:
    """The first line of the emailed digest: what to act on, then the market label. Every scan is a report I
    asked to receive, quiet ones included, so a quiet one says what it checked instead of only "no action"."""
    out = headline(scan_doc)
    if out.endswith("No action needed") and scan_doc.get("status") != "closed":
        n = int((scan_doc.get("counts") or {}).get("open_positions") or 0)
        kind = {"premarket": "pre-market check", "preclose": "pre-close scan", "postclose": "post-close scan"}.get(scan_doc.get("mode"), "scan")
        out += (f" ({kind} done: " + (f"{n} open position{'s' if n != 1 else ''} checked, keep holding" if n else "no open positions")
                + ("; no new A+ setups tonight" if scan_doc.get("mode") == "postclose" else "") + ")")
    label = (scan_doc.get("market") or {}).get("label")
    if label and scan_doc.get("status") != "closed":
        out += f" · market {label}"
    return out


def _utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def run_done_doc(scan_doc: dict, token: str, at: str) -> dict:
    return {"token": token, "seq": 6, "state": "done", "pct": 100, "step": "Scan complete", "at": at,
            "scan_id": scan_doc["id"], "mode": scan_doc.get("mode"), "headline": headline(scan_doc),
            "market": (scan_doc.get("market") or {}).get("label"), "by": "scan"}


def run(mode: str, data_dir: str, state_dir: str | None, out_dir: str, params_path: str | None = None,
        now=None, run_token: str | None = None, late: bool = False) -> dict:
    now = now or cal.now_pt()
    out = pathlib.Path(out_dir)
    (out / "docs").mkdir(parents=True, exist_ok=True)
    errors, notes = [], []
    requested = mode
    mode = resolve_mode(mode, now)
    if requested in ("premarket", "preclose", "postclose") and not cal.is_trading_day(now.date()):
        # a scheduled scan on a weekend or market holiday: nothing trades, so nothing to scan
        return closed_run(requested, now, out, run_token)
    _, close_pt = cal.session_times_pt(now.date())
    close_label = close_pt.strftime("%I:%M %p").lstrip("0") + " PT"
    if late and cal.market_phase(now) != "open":
        # the late check belongs to the last minutes of a session; on a half day the market closed at 10:00 AM PT
        # and the 2:05 PM post-close scan takes over: record that it had nothing to do and send nothing else
        return late_skip(now, out, close_label)
    if mode == "preclose" and cal.market_phase(now) == "postclose":
        # e.g. the 12:25 PM run on a half day (close 10:00 AM PT): the session is over, so selling
        # "before the close" is impossible; run as a post-close scan instead
        mode = "postclose"
        notes.append(f"The market already closed at {close_label} today (half day), so this ran as a post-close "
                     "scan: exits are for the next open and new setups for the next session.")
    scan_id = now.strftime("%Y%m%d-%H%M") + f"-{mode}"
    state = load_state(state_dir)
    P = load_params(state, params_path)
    meta = D.load_meta(data_dir)
    universe = D.load_universe(data_dir)
    earnings = D.load_earnings(data_dir)
    w = D.load_daily(data_dir)
    w, early = D.drop_unfinished_bars(w, cal.last_completed_session(now))
    if early:
        notes.append(f"The data feed carried a daily bar dated {', '.join(early)} before that session had finished; "
                     "it was left out (a day's bar counts once its regular session is over).")
    partial = False
    if mode == "preclose":
        intra = D.load_intraday(data_dir)
        if intra is not None and len(intra) and intra["date"].max().date() != now.date():
            intra = None  # a snapshot from another day is not today's price
        w, partial = D.append_partial_bar(w, intra)
        if not partial:
            notes.append("No live prices from today in the data feed yet, so buy-at-close setups were skipped and "
                         "exit checks used the last close. Check live prices in your broker before acting.")
    premarket = D.load_premarket(data_dir) if mode == "premarket" else None
    if premarket is not None and "asof" in premarket.columns:
        pm_day = str(premarket["asof"].dropna().max())[:10] if premarket["asof"].notna().any() else ""
        if pm_day != str(now.date()):
            notes.append(f"Pre-market prices in the feed are from {pm_day or 'an unknown time'}, not this morning, "
                         "so gap checks were skipped; earnings checks still ran.")
            premarket = None
    if mode == "preclose" and partial:
        mins_left = (close_pt - now).total_seconds() / 60
        if mins_left > 75:
            notes.append(f"Early read: prices as of {now.strftime('%I:%M %p').lstrip('0')} PT, "
                         f"{mins_left / 60:.1f} hours before the close. At-the-close exits and buy-at-close setups "
                         "can change by then; the pre-close scan 35 minutes before the close confirms them.")
    health = D.data_health({k: v.iloc[:-1] if partial else v for k, v in w.items()}, meta, mode, now)
    dup_note = D.duplicates_note(D.universe_items(data_dir)[1])  # handled on read (Nov 25: IBIT twice); said once
    if dup_note:
        notes.append(dup_note)
    if mode == "postclose":  # once a day: a half day ahead without both of its dated runs scheduled
        hd = cal.next_unscheduled_half_day(now.date())
        if hd:
            notes.append(f"Half day ahead with no early scan: the market closes at 10:00 AM PT on "
                         f"{hd.strftime('%a %b')} {hd.day}, {hd.year}, and its 9:20 AM PT pre-close scan and 9:47 AM PT late check are not "
                         "both scheduled for that day yet. Tell Claude in the Swing Desk chat so it gets scheduled.")
    # trim to what indicators need
    w = {k: v.iloc[-400:] for k, v in w.items()}
    ind = I.compute(w, universe)
    plans = S.all_plans(ind, P)
    # the session new orders are for: today in the pre-close scan, otherwise the next session
    session_day = now.date() if mode == "preclose" else cal.next_session(now)
    if mode == "postclose" and cal.market_phase(now) == "open":
        session_day = cal.next_trading_day(now.date())
    entries, near = ([], [])
    if mode == "postclose" or (mode == "preclose" and partial):
        entries, near = build_entries(ind, P, plans, state, earnings, universe, session_day, mode,
                                      partial, errors)
    if mode == "preclose" and partial:
        try:
            entries += hold_at_limit(w, universe, P, state, entries, earnings, session_day, mode, now, errors)
        except Exception as e:  # a re-test must never cost a scan
            errors.append(f"hold-at-limit check failed: {e!r}"[:200])
    # news-check placeholders are filled by the session after web checks
    f = funds(state)
    gov = risk_governor(state, f["capital"], state["settings"])
    f["risk_pct"], f["risk_reason"] = gov["risk_pct"], gov["reason"]
    # the position limit the entries were built with: the owner's setting, not the engine default (Nov 16, 2026: the
    # digest printed "open positions 2/5" after the setting had been raised to 7; the slots themselves used 7)
    f["max_open"] = int((state.get("settings") or {}).get("max_open_positions") or P["risk"]["max_open"])
    positions = []
    for tid, v in state["trades"].items():
        t = dict(v["doc"])
        t.setdefault("id", tid)
        if t.get("status") != "open":
            continue
        try:
            res = check_trade(t, ind, mode, earnings, premarket, P, partial, close_label)
            if res:
                al = (state["alerts"].get(t.get("alert_id")) or {}).get("doc") if t.get("alert_id") else None
                gk = t.get("grade_kind") or (("topup" if al.get("topup_note") else "aplus") if al else None)
                if gk:
                    res["grade_kind"] = gk
                res.update(position_size(res.get("entry"), res.get("shares"), f["capital"]))
                positions.append(res)
        except Exception as e:
            errors.append(f"monitor {t.get('ticker')}: {e!r}"[:200])
    # pending entry alerts: expire / premarket re-check / did a placed order fill?
    expire, pm_checks, fill_checks = [], [], []
    today = now.date()
    last_session = today if (mode == "postclose" and not partial) else cal.prev_trading_day(today)
    done_session = cal.last_completed_session(now)  # the newest session that has really ended (Friday on a Sunday)
    prev_ov = current_overlay(state)  # the dashboard's view: withdrawn setups, refreshed plans
    for aid, v in state["alerts"].items():
        a = v["doc"]
        # orders you marked as placed are checked before the open too: they are the ones that can fill
        if a.get("type") != "entry" or a.get("status") not in ("new", "placed", None):
            continue
        try:
            vf = cal._d(a.get("valid_for"))
        except Exception:
            continue
        try:
            fc = order_fill_check(a, ind, today, mode, partial)
        except Exception as e:
            fc = None
            errors.append(f"fill check {a.get('ticker')}: {e!r}"[:200])
        # placed orders always get their verdict; an order you never marked placed only when it would have filled in
        # the session that just ended (in case you placed it and forgot to mark it), and never a withdrawn setup
        # a buy-at-the-close order has no price check that can answer for it (Nov 16, 2026: XOP, an A+ setup bought
        # near the close, was never asked about at all once its session ended), so it is asked about the same way
        unmarked_ok = (fc and (fc.get("filled") or fc.get("at_close")) and ask_unmarked(fc["last_day"], last_session)
                       and not (prev_ov.get(aid) or {}).get("withdrawn") and not a.get("withdrawn"))
        if fc and (a.get("status") == "placed" or unmarked_ok):
            fc["id"] = fc.get("alert_id") or aid
            if a.get("status") != "placed" and is_swap_list(a, prev_ov.get(aid)):
                if not optional_kept(fc["last_day"], done_session):
                    continue  # owner, Nov 25: an optional setup is not kept past the day after its own day
                fc["swap"] = True  # never featured, never marked placed: not an order you were told to place
            fill_checks.append(fc)
        if vf < today or (vf == today and mode == "postclose" and cal.market_phase(now) in ("postclose", "closed_day")):
            if a.get("status") in ("new", None):  # a placed order is resolved by its fill check (below and on the dashboard)
                expire.append((aid, v.get("version")))
        elif mode == "premarket" and vf == today:
            prev = prev_ov.get(aid) or {}
            if prev.get("withdrawn"):
                # a later scan already dropped it: say so instead of "keep", so a withdrawn order is never placed
                when = ""
                try:
                    when = dt.datetime.fromisoformat(str(prev.get("_at"))).strftime(" %a %-I:%M %p")
                except Exception:
                    pass
                placed = a.get("status") == "placed"
                pm_checks.append({"alert_id": aid, "ticker": a.get("ticker"), "verdict": "withdrawn", "placed": placed,
                                  "text": f"Withdrawn by the{when} scan: {withdrawn_core(prev.get('withdrawn_reason'))} "
                                  + ("You marked it placed: CANCEL it before the open." if placed else "Don't place it; cancel it if you did.")})
            else:
                c = premarket_check(a, premarket, earnings, today)
                c["placed"] = a.get("status") == "placed"
                c["rank"] = prev["rank"] if "rank" in prev else a.get("rank")
                c["also_qualified"] = bool(prev.get("also_qualified", a.get("also_qualified")))
                pm_checks.append(c)
    pm_checks.sort(key=lambda c: ({"cancel": 0, "withdrawn": 1, "caution": 2}.get(c.get("verdict"), 3), str(c.get("ticker"))))
    # writes: create-only. A document that already exists (a re-run of the same scan
    # window, or one you've already acted on) is never overwritten; this scan's view of it
    # travels in the scan document's alert_updates instead.
    writes = []
    ctx = overlay_ctx(state, mode, session_day, today, now)
    ctx["held_sectors"] = dict(HELD_SECTORS)
    ts = now.isoformat(timespec="seconds")
    existing = state["alerts"]
    for doc in entries:
        did = f"e_{doc['valid_for']}_{doc['ticker']}_{doc['strategy']}".replace("^", "")
        doc.update({"id": did, "created_at": ts, "scan_id": scan_id})
        if did in existing:
            continue
        _write(out, writes, "set", "alerts", did, doc)
    for pos in positions:
        for sg in pos.get("signals", []):
            if sg["level"] not in ("alert", "good", "info") and sg["code"] not in CHECK_CODES:
                continue
            did = f"x_{pos['asof']}_{pos['trade_id']}_{sg['code']}"
            if did in existing:
                continue  # refreshed below through alert_updates (alerts are never overwritten)
            # a stop that already filled is an exit to record, not a stop to move
            is_exit = sg["code"] in EXIT_CODES or sg["code"] in FILL_CODES or sg["code"] in CHECK_CODES
            doc = {"id": did, "type": "exit" if is_exit else "adjust",
                   "status": "new", "trade_id": pos["trade_id"], "ticker": pos["ticker"],
                   "code": sg["code"], "action": sg["action"], "urgency": sg["urgency"],
                   "text": sg["text"], "new_stop": sg.get("new_stop"), "last": pos["last"],
                   "unrealized": pos["unrealized"], "days_held": pos["days_held"],
                   "days_left": pos["days_left"], "created_at": ts, "scan_id": scan_id,
                   "shares": pos.get("shares"), "cost": pos.get("cost"), "size_pct": pos.get("size_pct")}
            _write(out, writes, "set", "alerts", did, doc)
    ctx["position_alert_updates"] = position_alert_updates(existing, positions, scan_id, ctx.get("when") or "")
    week_start = today - dt.timedelta(days=today.weekday())
    # setups withdrawn by an earlier scan or by this one are not part of the week (the pace counts them the same way)
    ov_prev = current_overlay(state)
    live_ids = {e.get("id") for e in entries}
    wd_now = {aid for aid in (ctx.get("window") or {}) if aid not in live_ids}
    this_week = [v["doc"] for aid, v in existing.items() if v["doc"].get("type") == "entry"
                 and str(v["doc"].get("signal_date", "")) >= str(week_start) and v["doc"].get("status") != "withdrawn"
                 and not (ov_prev.get(aid) or {}).get("withdrawn") and aid not in wd_now]
    new_ids = {w_["doc_id"] for w_ in writes if w_["collection"] == "alerts" and w_["doc_id"].startswith("e_")}
    this_week += [e for e in entries if e.get("id") in new_ids]
    week_topups = sum(1 for d in this_week if d.get("topup_note"))
    week_aplus = len(this_week) - week_topups
    scan_doc = {
        "id": scan_id, "mode": mode, "started_at": ts, "status": "ok" if not errors else "ok_with_warnings",
        "data": {**health, "feed_generated_utc": meta.get("generated_utc"),
                 "intraday_asof": meta.get("intraday_asof"), "partial_bar": partial,
                 "tickers": int(ind["close"].shape[1]),
                 "universe": {**D.universe_info(data_dir), "ext_status": S.ext_status(P),
                              "ext_label": S.TIER_LABEL.get(S.ext_status(P)), "ext_size_mult": S.ext_rule(P)["size_mult"],
                              "ext_pwin_add": S.ext_rule(P)["pwin_add"]}},
        "market": regime_summary(ind), "funds": f,
        "counts": {"aplus": sum(1 for e in entries if not e.get("sent_earlier")),
                   "topups": sum(1 for e in entries if e.get("topup_note") and not e.get("sent_earlier")),
                   "sent_earlier": sum(1 for e in entries if e.get("sent_earlier")), "near_misses": len(near), **signal_counts(positions),
                   "orders_to_record": sum(1 for c in fill_checks if c.get("filled") and not c.get("swap")),
                   "orders_to_check": sum(1 for c in fill_checks if (c.get("status") == "placed" or c.get("at_close"))
                                          and (c.get("filled") is None or c.get("touched")) and not c.get("swap")),
                   "swap_list_fills": sum(1 for c in fill_checks if c.get("swap")),
                   "orders_unfilled": sum(1 for c in fill_checks if c.get("filled") is False and not c.get("touched")),
                   "open_positions": len(positions), "expired": len(expire), "week_aplus": week_aplus,
                   "week_topups": week_topups,
                   "new_docs": len(writes)},
        "positions": positions, "near_misses": near[:8], "premarket_checks": pm_checks,
        # featured and placed orders first, so the cap can never push one of them out (Nov 23: it dropped ADP)
        "fill_checks": sorted(fill_checks, key=lambda c: bool(c.get("swap")))[:40],
        "expired_alert_ids": [a for a, _ in expire][:50],
        "params_version": P.get("version"), "errors": errors[:40], "notes": notes, "week_min": week_min(state["settings"]),
        "topup_pace": dict(TOPUP_STATE) if mode == "postclose" else None,
        "market_condition": dict(CONDITION_STATE) if CONDITION_STATE else None,
        "run_issues": ([f"The scanner hit {len(errors)} error(s) and carried on without those items; the first: {errors[0]}"]
                       if errors else []),
        "session_day": str(session_day), "engine": engine_version.info(),
    }
    scan_doc["below_bar"] = dict(BELOW_BAR)  # kept with the scan so a later news check explains withdrawals the same way
    if mode == "preclose" and partial:
        try:
            scan_doc["close_snapshot"] = close_snapshot(w, universe, meta.get("intraday_asof"))
        except Exception as e:  # a record must never cost a scan
            errors.append(f"close snapshot failed: {e!r}"[:200])
    if mode == "postclose" and not partial:
        n_err = len(errors)
        cdr = close_drift(ind, P, plans, state, errors)
        if cdr:
            scan_doc["close_drift"] = cdr
        if len(errors) > n_err:  # the lists above were cut before this ran: a failed measurement is still reported
            scan_doc["errors"] = errors[:40]
            scan_doc["run_issues"] = [f"The scanner hit {len(errors)} error(s) and carried on without those items; the first: {errors[0]}"]
    # news a check found on a position still held stays in every later scan until a news check looks at that stock
    # again (Nov 13: the 7:01 AM and 2:07 PM scans, which news-checked nothing or only new setups, left it out)
    from .postprocess import carried_position_news  # late import: postprocess imports this module
    if late and mode == "preclose":
        # Dec 4, 2026: the late pre-close check (12:47 PM PT). On Thu Dec 3, 25 A+ buy-near-the-close setups qualified
        # only on the closing bar, after the 12:25 PM scan, and none could be sent. This run sends what qualified since:
        # setups an earlier run today already sent are marked sent_earlier, and a position's alert counts as new only
        # if no alert with its code exists today (alerts are never overwritten).
        scan_doc["late_check"] = True
        have = state.get("alerts") or {}
        scan_doc["late_new_signals"] = [f"{p.get('ticker')}:{sg['code']}" for p in positions for sg in p.get("signals", [])
                                        if sg["code"] in (EXIT_CODES | FILL_CODES | RAISE_CODES | CHECK_CODES)
                                        and f"x_{p.get('asof')}_{p.get('trade_id')}_{sg['code']}" not in have]
    # the news check's plan (written before the scan document is saved, so the document carries it)
    scan_doc["news_names"] = news_names(universe, [p.get("ticker") for p in positions]
                                        + [c.get("ticker") for c in pm_checks if c.get("placed") or c.get("verdict") != "keep"
                                           or (c.get("rank") and not c.get("also_qualified"))]
                                        + [e["ticker"] for e in entries[:60]])
    plan = write_news_files(out, scan_doc, entries)
    # nothing counts as checked until the news step gives a verdict with a dated headline (postprocess replaces these)
    scan_doc["news_unverified"] = [i["ticker"] for i in plan["items"]]
    if mode == "premarket":
        scan_doc["position_news_status"] = {str(p.get("ticker", "")).upper(): {
            "status": "etf" if (scan_doc["news_names"].get(str(p.get("ticker", "")).upper()) or [None, "stock"])[1] == "etf"
            else "not_checked"} for p in positions}
    from .postprocess import prior_position_reads
    scan_doc["position_news_prior"] = prior_position_reads(state, [p.get("ticker") for p in positions], now.isoformat())
    pn = carried_position_news(state, [p.get("ticker") for p in positions])
    if pn:
        scan_doc["position_news"] = pn
        from .monitor import apply_news_sell
        sells = {str(x.get("ticker", "")).upper(): x for x in pn if x.get("verdict") == "sell"}
        if any(apply_news_sell(p_, sells[str(p_.get("ticker", "")).upper()].get("reason"), mode)
               for p_ in positions if str(p_.get("ticker", "")).upper() in sells):
            scan_doc["counts"].update(signal_counts(positions))
    scan_doc["alert_updates"] = carry_withdrawn(build_overlay(scan_doc, entries, ctx, state.get("alerts")), prev_ov, state, today, done_session)
    digest = make_digest(scan_doc, entries, positions, near, pm_checks, week_aplus, P, now)
    scan_doc["digest"] = digest
    scan_doc = fit_scan_doc(scan_doc, lambda n: make_digest(scan_doc, entries, positions, near, pm_checks, week_aplus, P, now, n))
    _write(out, writes, "set", "scans", scan_id, scan_doc)
    token = run_token if (run_token and TOKEN_RE.match(run_token)) else None
    if token:  # the dashboard's progress bar finishes when this lands, together with the results
        scan_doc["run_token"] = token
        _write(out, writes, "set", "runs", f"{token}-s6", run_done_doc(scan_doc, token, _utc_now()))
    (out / "digest.md").write_text(digest)
    (out / "headline.txt").write_text(email_headline(scan_doc))
    (out / "scan.json").write_text(json.dumps({"scan": scan_doc, "entries": entries, "ctx": ctx}, indent=1, default=str))
    chunks = [writes[i:i + 45] for i in range(0, len(writes), 45)]
    (out / "writes.json").write_text(json.dumps(chunks, indent=1))
    return {"scan_id": scan_id, "mode": mode, "entries": len(entries), "exits": scan_doc["counts"]["exit_alerts"],
            "writes": len(writes), "chunks": len(chunks), "status": scan_doc["status"],
            "data_status": health["status"], "errors": errors[:5], "headline": email_headline(scan_doc)}


def late_skip(now, out: pathlib.Path, close_label: str) -> dict:
    """The late pre-close check outside a session (a half day's early close): a closed scan document saying so, and
    one line for the email."""
    line = f"Late check: the market already closed at {close_label} today, nothing to check (the post-close scan follows)"
    scan_id = now.strftime("%Y%m%d-%H%M") + "-preclose"
    scan_doc = {"id": scan_id, "mode": "preclose", "late_check": True, "started_at": now.isoformat(timespec="seconds"),
                "status": "closed", "closed_reason": f"half day: closed at {close_label}", "counts": {"aplus": 0, "exit_alerts": 0},
                "positions": [], "notes": [line], "digest": line, "engine": engine_version.info()}
    writes = []
    _write(out, writes, "set", "scans", scan_id, scan_doc)
    (out / "digest.md").write_text(line + "\n")
    (out / "headline.txt").write_text(line)
    (out / "scan.json").write_text(json.dumps({"scan": scan_doc, "entries": [], "ctx": {}}, indent=1, default=str))
    (out / "writes.json").write_text(json.dumps([writes], indent=1))
    return {"scan_id": scan_id, "mode": "preclose", "entries": 0, "exits": 0, "writes": len(writes), "chunks": 1,
            "status": "closed", "headline": line}


def closed_run(mode: str, now, out: pathlib.Path, run_token: str | None = None) -> dict:
    """A scheduled scan on a weekend or holiday: record that it ran and why there was nothing to do."""
    reason = cal.closed_reason(now.date())
    nxt = cal.next_trading_day(now.date())
    scan_id = now.strftime("%Y%m%d-%H%M") + f"-{mode}"
    ts = now.isoformat(timespec="seconds")
    digest = "\n".join([
        f"SWING DESK | {mode.upper()} SCAN | {now.strftime('%a %b %d, %I:%M %p')} PT", "",
        f"Market closed today ({reason}). No orders fill and no exits trigger, so there was nothing to scan.",
        f"Next session: {nxt.strftime('%a %b %d')}, {cal.hours_label(nxt)}. Your open positions and their stops "
        "carry over unchanged.",
        "", "Model-generated signals from backtested rules, not financial advice."])
    scan_doc = {"id": scan_id, "mode": mode, "started_at": ts, "status": "closed", "closed_reason": reason,
                "session_day": str(nxt), "counts": {"aplus": 0, "exit_alerts": 0}, "positions": [],
                "notes": [f"Market closed ({reason})."], "digest": digest, "engine": engine_version.info()}
    writes = []
    _write(out, writes, "set", "scans", scan_id, scan_doc)
    token = run_token if (run_token and TOKEN_RE.match(run_token)) else None
    if token:
        scan_doc["run_token"] = token
        _write(out, writes, "set", "runs", f"{token}-s6", run_done_doc(scan_doc, token, _utc_now()))
    (out / "digest.md").write_text(digest)
    (out / "headline.txt").write_text(email_headline(scan_doc))
    (out / "scan.json").write_text(json.dumps({"scan": scan_doc, "entries": [], "ctx": {}}, indent=1, default=str))
    (out / "writes.json").write_text(json.dumps([writes], indent=1))
    return {"scan_id": scan_id, "mode": mode, "entries": 0, "exits": 0, "writes": len(writes), "chunks": 1,
            "status": "closed", "data_status": "n/a", "errors": [], "headline": email_headline(scan_doc)}


UNMARKED_ASK_SESSIONS = 3


def ask_unmarked(last_day, last_session) -> bool:
    """An order never marked placed whose limit traded through: keep asking for UNMARKED_ASK_SESSIONS sessions
    after its day, or until it is answered. Nov 16, 2026: the question used to be asked for one session only,
    so by that evening's post-close scan Friday's order had dropped out of the digest unanswered, and by the
    next morning it had left the dashboard too. A filled order nobody recorded is a position no scan watches."""
    return str(last_day) >= str(cal.prev_trading_day(last_session, UNMARKED_ASK_SESSIONS - 1))


def optional_kept(last_day, last_session) -> bool:
    """Owner, Nov 25, 2026: "for the optional A+ setups, if it's already past a full day after the day of the alert,
    there's no need to keep it." An optional (swap-list) setup is kept, in the email, on the dashboard and in the
    carried withdrawals, until the session after its own day has ended: a setup for Tuesday shows through
    Wednesday's pre-market and pre-close scans and is gone from Wednesday's post-close scan on. last_session is the
    newest finished session. Featured and placed orders keep their own, longer windows; every setup is still graded
    by the learning run whatever is shown."""
    return bool(last_day) and str(last_day)[:10] >= str(last_session)[:10]


# ---- which A+ setups are the night's top picks, and which are optional -------------------------------------------
# Owner, Nov 23, 2026: "when there are a ton of A+ alerts in a given day, make sure you show the best optimal ones ...
# continue to prioritize which ones to execute first ... collapse the remaining ones as optional remaining A+ set
# ups ... any triggered alert should still learn and be tested."
# Tested Nov 23 on every A+ setup of the Nov 14 backtest (5,654 setups, 2008-now; days with 9+ A+ setups: 95 before
# 2022 and 51 since; ops/studies/top_picks). What held in BOTH periods, and only that, is a rule here:
#   * the order stays best score, then win estimate, then trend: no single reading (RSI, depth, volatility, relative
#     strength, reward:risk, volume ...) picked better setups inside a crowded day in both periods; most flipped sign;
#   * the first three in that order are where the edge is: they won 75% / 81% and averaged +0.9% / +3.1% a trade
#     (before 2022 / since), ranks 4-8 averaged +0.6% / +0.2%. They are marked "place first";
#   * at most 2 per sector, open positions counted (kept): before 2022 it lifted the win rate 74.6% -> 76.4% and the
#     average +0.48% -> +0.70%; since 2022 it was level with smaller worst days;
#   * at most 3 per strategy (new): on a crowded day one strategy fires on dozens of tickers and they move as one
#     bet. Its 4th-and-later picks averaged +0.3% / -0.4% a trade against +0.9% / +2.9% for the capped list, which
#     also had fewer losing days since 2022 (18% of days against 31%).
# A near-duplicate filter (60-day correlation of 0.85+) changed too few picks (27) to judge and is not a rule.
# Every A+ setup is still written as its own alert and graded by the daily learning run, featured or optional, and
# the learning journal compares the three groups on live results every day (calibrate.pick_scorecard).
FEATURED, PER_SECTOR, PER_STRATEGY, PLACE_FIRST = 8, 2, 3, 3
PICK_RULE = ("Top picks: best score first, at most 2 per sector (your open positions count) and 3 per strategy, "
             "8 at most. Place #1-#3 first: on crowded days since 2008 the first three won most often and earned "
             "the most; the rest are next in line.")
OPTIONAL_HEAD = "=== OPTIONAL REMAINING A+ SETUPS"
# Nov 28, 2026, ahead of overnight ("23/5") trading on Dec 6: every fill, stop and target in the tested record is a
# regular-session price, and the pre-market check can only cancel an order that has not filled yet. An order left
# active in extended hours or overnight can fill on a thin market before that check runs, and a stop can be set off
# by a single far-off overnight print. Said once per email and once on the dashboard, not on every order line.
SESSION_RULE = ("Regular hours only: place every buy, stop and target as a regular-session order and leave "
                "extended-hours and overnight (24-hour) trading switched off for them. The tested fills, stops and "
                "targets are regular-session prices, overnight markets are thin, and the pre-market check can only "
                "cancel an order that hasn't already filled.")


def feature_block(sector, strategy, n_featured: int, held_sec: dict, feat_sec: dict, feat_strat: dict,
                  strategy_label: str | None = None) -> str | None:
    """Why a qualifying setup is not one of tonight's top picks, in plain words; None when it is one. Called in
    rank order by the scan and again by the news check's re-rank, so both apply one rule."""
    n_sec = (held_sec.get(sector, 0) + feat_sec.get(sector, 0)) if sector else 0
    if n_featured >= FEATURED:
        return f"outside tonight's top {FEATURED}"
    if sector and n_sec >= PER_SECTOR:
        return f"{n_sec} positions/top picks already in {sector}"
    if strategy and feat_strat.get(strategy, 0) >= PER_STRATEGY:
        return f"{PER_STRATEGY} top picks already from {strategy_label or strategy}: more would be the same bet"
    return None


def optional_note(reason: str) -> str:
    return f"Optional A+ setup ({reason}). Not one of tonight's top picks; listed so you can swap into it if it suits you better."


def is_optional_note(note) -> bool:
    return str(note or "").startswith(("Optional A+ setup", "Also qualified"))


def is_swap_list(a: dict, ov: dict | None) -> bool:
    """A setup that was only ever on the "also qualified" swap list, by the dashboard's newest view of it (a later
    scan can promote it into the featured list, and the overlay then says so). Nov 23, 2026: ADP (buy limit $299.08)
    was one of ~250 swap-list setups for Monday, never featured and never marked placed; the morning email showed
    it only as one "KEEP" line among 250, and the post-close scan then asked "did your ADP order fill?" at the top
    of the email, as if it had been an order the owner was told to place. Such a setup is listed apart, in one
    line, with a way to record it if it was placed after all, and never as an order to record."""
    ov = ov or {}
    return bool(ov["also_qualified"] if "also_qualified" in ov else a.get("also_qualified"))


def close_snapshot(w: dict, universe, asof) -> dict:
    """Pre-close scan: every ETF's day so far (high, low, last) at the prices this scan used. The data feed keeps
    no earlier snapshots, so without this the 35 minutes between this scan and the close can never be rebuilt;
    with it, the post-close scan says how far each buy-near-the-close setup was from qualifying when the owner
    was told, and research can replay a later look or a price-triggered order on real days (Nov 18, 2026: four
    ETFs met the close-at-low rule on the final bar, A+; the pre-close scan had seen none of them qualify)."""
    c = w["close"]
    rows = {}
    for tk in c.columns:
        if universe is not None and tk in universe.index and str(universe.loc[tk, "type"]) == "stock":
            continue
        h, l, x = (float(w[f][tk].iloc[-1]) for f in ("high", "low", "close"))
        if all(map(math.isfinite, (h, l, x))):
            rows[tk] = [round(h, 4), round(l, 4), round(x, 4)]
    return {"day": str(c.index[-1].date()), "asof": asof, "fields": ["high", "low", "last"], "rows": rows}


def _pre_close_view(state: dict, day: str) -> dict:
    """The latest pre-close snapshot of `day` among the scans the run loaded, as {ticker: [high, low, last]}."""
    best = None
    for v in (state.get("scans") or {}).values():
        d = v.get("doc") or {}
        snap = d.get("close_snapshot") or {}
        if d.get("mode") == "preclose" and snap.get("day") == day and (best is None or str(d.get("started_at")) > str(best[0])):
            best = (d.get("started_at"), d.get("id"), snap)
    return {} if best is None else {"scan_id": best[1], "asof": best[2].get("asof"), "rows": best[2].get("rows") or {}}


def close_drift(ind, P, plans, state, errors) -> dict | None:
    """Post-close, on the final bar: what happened to buy-near-the-close setups between the pre-close scan's prices
    (about 12:20 PM PT) and the close. Which of the setups that were sent still qualify, and which setups qualify
    on the final bar that the pre-close scan never saw. Measurement only: it sends nothing and changes nothing.
    Nov 17, 2026: eight ETFs met the close-at-low rule on the final bar and the pre-close scan had sent two (one of
    them, XLE, had stopped qualifying by the close). The feed keeps no earlier snapshots, so this is recorded daily."""
    try:
        c = ind["close"]
        T = len(c) - 1
        asof = str(c.index[T].date())
        G = P["grading"]
        pm = P.get("models", {}).get("_pooled")
        adj = M.grading_offsets(P.get("live_adjust") or {})
        tiers = ind["tier"].to_dict() if ind.get("tier") is not None else {}
        ext = S.ext_rule(P)
        ext_out, ext_bar = set(ext.get("excluded") or []), float(G.get("aplus_pwin", 0)) + float(ext.get("pwin_add") or 0)
        mk_ = ind["market"].iloc[-1]
        cond = S.condition_of(mk_.get("spy_above200"), mk_.get("vix_ratio"), mk_.get("spy_ret5"))
        PC = P.get("conditions") or {}
        paused = {n for src in ("gates", "gates_live") for n, v in (PC.get(src) or {}).items() if cond in (v or {})}
        final = {}
        for name, plan in plans.items():
            if plan["entry_kind"] != "close" or name in paused:
                continue
            js = np.nonzero(plan["mask"].values[T])[0]
            if len(js) == 0:
                continue
            grades = [None] * len(js)
            if pm and pm.get("kind") == "pooled":
                feats = S.features_at(ind, np.full(len(js), T), js)
                names = [name] * len(js)
                p_, _e, ep_ = M.predict_pooled(pm, feats, names, adj)
                sc_ = M.score_pooled(p_, ep_)
                p_, sc_, _own = M.apply_standalone(P, names, p_, sc_, adj)
                grades = [M.grade(float(s), float(p), G) for s, p in zip(sc_, p_)]
                grades = [("A" if (g == "A+" and tiers.get(c.columns[j]) == "ext" and float(p) < ext_bar) else g)
                          for g, j, p in zip(grades, js, p_)]
            for k, j in enumerate(js):
                tk = c.columns[j]
                if name in ext_out and tiers.get(tk) == "ext":
                    continue
                final[(name, tk)] = {"grade": grades[k], "close": round(float(c.values[T, j]), 2)}
        sent = []
        for aid, v in state["alerts"].items():
            d = v["doc"]
            at_close = d.get("entry_kind") == "close" or str(d.get("order", "")).startswith("Buy near the close")
            if d.get("type") != "entry" or not at_close or str(d.get("valid_for")) != asof:
                continue
            tk = d.get("ticker")
            fin = final.get((d.get("strategy"), tk))
            cl = float(c[tk].values[T]) if tk in c.columns else float("nan")
            sent.append({"ticker": tk, "strategy": d.get("strategy"), "grade": d.get("grade"), "alert_price": d.get("entry"),
                         "close": round(cl, 2) if math.isfinite(cl) else None, "still_qualifies": fin is not None,
                         "grade_at_close": (fin or {}).get("grade"),
                         "close_vs_alert_pct": (round(100 * (cl / float(d["entry"]) - 1), 2)
                                                if math.isfinite(cl) and d.get("entry") else None)})
        sent_keys = {(s["strategy"], s["ticker"]) for s in sent}
        late = [{"ticker": tk, "strategy": n, **v} for (n, tk), v in final.items() if (n, tk) not in sent_keys]
        pv = _pre_close_view(state, asof)  # where each one was when the pre-close scan looked
        for x in sent + late:
            r = pv.get("rows", {}).get(x["ticker"])
            if r and r[0] > r[1]:
                x["pre_close_last"], x["pre_close_ibs"] = round(r[2], 2), round((r[2] - r[1]) / (r[0] - r[1]), 3)
        late.sort(key=lambda x: (x["grade"] != "A+", x["ticker"]))
        if not sent and not late:
            return None
        return {"day": asof, "sent": sent, "late": late[:40], "pre_close_scan": pv.get("scan_id"), "pre_close_asof": pv.get("asof"),
                "counts": {"sent": len(sent), "sent_aplus": sum(1 for s in sent if s["grade"] == "A+"),
                           "still_qualify": sum(1 for s in sent if s["still_qualifies"]),
                           "final_bar": len(final), "final_bar_aplus": sum(1 for v in final.values() if v["grade"] == "A+"),
                           "late": len(late), "late_aplus": sum(1 for x in late if x["grade"] == "A+")}}
    except Exception as e:  # a measurement must never cost a scan
        errors.append(f"close drift check failed: {e!r}"[:200])
        return None


def close_order_text(entry, stop, target) -> str:
    """The order line of a buy-near-the-close alert. It must start with "Buy near the close": older code and the
    grader recognise the kind by that prefix.
    Nov 17, 2026: the old line said "limit at about the last price", which reads as "pay whatever it trades at".
    The tested record buys at the closing price of setups that still qualify AT the close (for the ETF
    close-at-low rule: still in the bottom tenth of the day's range). XLE was sent at $63.16, lifted off its low and
    closed at $63.36; at the close it no longer qualified, so the owner's unfilled limit was the right result.
    On 2022-now data, paying more than the close costs A+ wins fast: 83.0% at the close, 79.6% at +0.1%, 76.1% at
    +0.2%, 72.2% at +0.3%, 65.4% at +0.5% (2,740 setups; 2008-2021: 79.7 / 74.7 / 70.0 / 65.3 / 56.6% of 7,511).
    So: a limit at the alert price, placed late, never chased."""
    return (f"Buy near the close today: in the last 10 minutes of the session, place a LIMIT at ${float(entry):.2f} "
            "(day order). Never chase it above that price: the setup only counts while the price is still down "
            "there at the close, so if it has lifted, an unfilled order is the right result. "
            f"Attach stop ${float(stop):.2f} and limit-sell target ${float(target):.2f} once filled (bracket/OCO).")


def order_fill_check(a: dict, ind: dict, today, mode: str, partial_bar: bool) -> dict | None:
    """Once an entry order's session is over: did its limit trade through? Same rule as the backtest and the
    shadow grader: a buy limit fills only when the session's low trades BELOW it (a touch is not a fill).
    Day orders expire at the close, so an order whose limit never traded through is simply done: it didn't fill.
    Returns None while the order's session is still running."""
    try:
        vf = cal._d(a.get("valid_for"))
    except Exception:
        return None
    vd = max(1, int(a.get("valid_days") or 1))
    last = cal.next_trading_day(vf, vd - 1) if vd > 1 else vf
    if not (last < today or (last == today and mode == "postclose" and not partial_bar)):
        return None
    tk, lim = a.get("ticker"), a.get("entry")
    out = {"alert_id": a.get("id"), "ticker": tk, "status": a.get("status") or "new", "valid_for": str(vf),
           "last_day": str(last), "limit": lim, "stop": a.get("stop"), "target": a.get("target"),
           "filled": None, "touched": False, "low": None, "open": None}
    mine = out["status"] == "placed"
    kind = a.get("entry_kind") or ("close" if str(a.get("order", "")).startswith("Buy near the close") else "limit")
    if kind == "close" or not lim:
        out["at_close"] = True
        hint = ""
        closes = (ind or {}).get("close")
        if lim and closes is not None and tk in closes.columns:
            day_rows = [d for d in closes.index if d.date() == vf]
            cl = float(closes.loc[day_rows[0], tk]) if day_rows else float("nan")
            if math.isfinite(cl):
                out["close"] = round(cl, 2)
                # a hint, never a verdict: the order went in during the last minutes, and daily prices can't see those
                hint = (f"It closed at ${cl:.2f}, above the ${float(lim):.2f} limit, so a limit placed near the close "
                        "probably didn't fill, and that is the right result: the setup only counts while the price is "
                        "still down there at the close. " if cl > float(lim) else
                        f"It closed at ${cl:.2f}, at or under the ${float(lim):.2f} limit, so a limit placed near the "
                        "close probably filled. ")
        out["text"] = (("A" if mine else "If you placed it: a") + " buy-near-the-close order. " + hint + "Only your brokerage "
                       "knows for sure whether it was bought. If it was, press Mark done (filled) with the price; if not, press Didn't fill"
                       + ("." if mine else "; if you never placed it, press I didn't place it, or Didn't see it in time "
                          "if the alert reached you too late."))
        return out
    lows, opens = ind["low"], ind["open"]
    days = [d for d in lows.index if vf <= d.date() <= last]
    if tk not in lows.columns or not days or days[-1].date() != last:
        out["text"] = (("T" if mine else "If you placed it: t") + f"he price data doesn't have the {_day(last)} session yet, "
                       "so check your brokerage: press Mark done (filled) if it filled, Didn't fill if not.")
        return out
    vals = lows.loc[days, tk].astype(float)
    if vals.isna().all():
        out["text"] = ("N" if mine else "If you placed it: n") + f"o price data for {tk} that day; check your brokerage."
        return out
    lim = float(lim)
    lo, op = float(np.nanmin(vals.values)), float(opens.loc[days[0], tk])
    filled = lo < lim
    touched = (not filled) and abs(lo - lim) <= 0.005
    out.update(filled=bool(filled), touched=bool(touched), low=round(lo, 2), open=round(op, 2) if math.isfinite(op) else None)
    kind_word = "day order" if vd == 1 else "order"
    if filled:
        at_open = f" It opened at ${op:.2f}, under your limit, so the fill was probably near that price." if math.isfinite(op) and op < lim else ""
        out["text"] = (("Probably FILLED" if mine else "If you placed it, it probably filled") + f": the low ${lo:.2f} traded "
                       f"below your ${lim:.2f} limit on {_day(last)}.{at_open} "
                       f"If it filled, set the stop ${a.get('stop')} and target ${a.get('target')} as a bracket and press "
                       "Mark done (filled) with your fill price, so the scans watch the position. If it didn't, press Didn't fill"
                       + ("." if mine else "; if you never placed it, press I didn't place it."))
    elif touched:
        out["text"] = (f"Probably didn't fill: the low ${lo:.2f} touched your ${lim:.2f} limit without trading below it. "
                       "A touch sometimes fills, so check your brokerage: press Mark done (filled) if it did, Didn't fill if not.")
    else:
        out["text"] = (f"Didn't fill: the low ${lo:.2f} stayed {100 * (lo / lim - 1):.1f}% above your ${lim:.2f} limit. "
                       f"The {kind_word} expired at the close; nothing to do.")
    return out


def premarket_check(a, premarket, earnings, today) -> dict:
    tk = a.get("ticker")
    res = {"alert_id": a.get("id"), "ticker": tk, "verdict": "keep", "text": "No pre-market price or earnings issue."}
    e = (earnings or {}).get(tk) or {}
    if e.get("next") and str(e["next"]) == str(today):
        res.update(verdict="cancel", text="Reports earnings today: cancel the order.")
        return res
    if premarket is not None and tk in premarket.index:
        pm = premarket.loc[tk]
        pm_last = float(pm.get("pm_last", np.nan))
        lim, stop = float(a.get("entry") or 0), float(a.get("stop") or 0)
        atr = float(a.get("atr") or 0) or 1.0
        if math.isfinite(pm_last):
            res["pm_last"] = round(pm_last, 2)
            if stop and pm_last <= stop:
                res.update(verdict="cancel", text=f"Pre-market ${pm_last:.2f} is already below the stop "
                           f"${stop:.2f}: cancel (news-driven gap).")
            elif lim and pm_last < lim - 1.5 * atr:
                res.update(verdict="caution", text=f"Pre-market ${pm_last:.2f} is far below the limit "
                           f"${lim:.2f}. Check the news before letting it fill.")
    return res


def _write(out, writes, op, coll, did, data, version=None):
    p = out / "docs" / coll / f"{did}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, default=str))
    w = {"op": op, "collection": coll, "doc_id": did, "file_path": str(p.resolve())}
    if version is not None:
        w["if_version"] = int(version)
    writes.append(w)


_CAUTION = re.compile(r"(?<!\*\*)\b(caution)\b(?!\*\*)", re.IGNORECASE)


_NEWS_FROM = re.compile(r"\s*\(from the ([^()]*) news check\)\s*$")


def news_lines(x: dict, exit_due: str | None = None) -> list[str]:
    """News on an open position, laid out to be read at a glance: the verdict, what it means for the trade (the
    main point, in bold), then what the check found and when.

    Dec 15, 2026: a held stock's exit rule said SELL AT CLOSE while its news line said "keep holding": the owner could not
    tell which applied. When the position has an exit due (exit_due: its status label), the HOLD news call says only
    that the news doesn't break the trade and points to the exit, never "keep holding"."""
    reason = str(x.get("reason") or "notable news").strip()
    m = _NEWS_FROM.search(reason)
    when = m.group(1).replace(" am", " AM").replace(" pm", " PM") + " news check" if m else "news check"
    try:  # the day too, so news carried into a later session says when it was found
        when = dt.datetime.fromisoformat(x["found_at"]).strftime("%a %b %-d, %-I:%M %p") + " news check"
    except Exception:
        pass
    core = _NEWS_FROM.sub("", reason).rstrip(". ") or "notable news"
    core = core[0].upper() + core[1:]
    # Dec 9, 2026 (owner's standing order): on a stock he holds, the news check ends in the desk's own call,
    # SELL or HOLD, never a flag left for him to judge. "AVOID" read like a sell order next to "KEEP HOLDING".
    if x.get("verdict") == "sell":
        head = (f"- {x['ticker']} · 🔴 **DESK CALL: SELL** · **Big negative news breaks the trade.** "
                "See its exit instruction below: cancel the bracket and sell as it says.")
    elif exit_due:
        head = (f"- {x['ticker']} · ✅ **News: nothing breaks the trade.** **Its exit rule still applies: "
                f"{exit_due}** (see its instruction above). The news is no reason to keep holding it.")
    else:
        head = (f"- {x['ticker']} · ✅ **DESK CALL: HOLD** · **The news doesn't break the trade: keep holding.** "
                "The stop, target and time stop still apply; the desk says SELL here if a later check finds otherwise.")
    return [head, f"    What the {when} found: {core}."]


def mark_caution(text: str) -> str:
    """Make every news "caution" stand out in the email: a red marker and bold (markdown). Only the word is
    marked, and running it twice changes nothing."""
    return _CAUTION.sub(lambda m: f"🔴 **{m.group(1)}**", text or "")


def _hold_end(start, hold: int):
    """Last session of a hold window that starts (fills) on `start`."""
    try:
        d = cal._d(start)
    except Exception:
        return None
    for _ in range(max(0, int(hold) - 1)):
        d = cal.next_trading_day(d)
    return d


def _day(d) -> str:
    try:
        return cal._d(d).strftime("%a %b %d").replace(" 0", " ")
    except Exception:
        return str(d)


def _pct(a, b) -> str:
    try:
        return f"{100 * (float(a) / float(b) - 1):+.1f}%"
    except Exception:
        return ""


# Plain-text email: a coloured dot stands in for green / red / neutral text
TONE_MARK = {"sell": "🔴 ", "good": "🟢 ", "act": "🟠 ", "hold": "⚪ "}


def pnl_mark(x) -> str:
    """Open P&L for the email: 🟢 +$4.46 (gain), 🔴 -$0.63 (loss), ⚪ $0.00 (breakeven)."""
    try:
        v = round(float(x), 2)
    except Exception:
        return "–"
    if v > 0:
        return f"🟢 +${v:,.2f}"
    if v < 0:
        return f"🔴 -${abs(v):,.2f}"
    return "⚪ $0.00"


def _money(x) -> str:
    try:
        return f"${float(x):,.2f}"
    except Exception:
        return str(x)


SIGNAL_ORDER = {"GAP_BELOW_STOP": 0, "EARNINGS": 1, "EXIT_RULE": 2, "TIME_STOP": 3, "TREND_BREAK": 4, "GAP_ABOVE_TARGET": 5,
                "STOP_HIT": 6, "TARGET_HIT": 7, "RAISE_STOP": 8, "NO_DATA": 9, "TIME_STOP_NEXT": 10, "MARKET_STRESS": 11}


def make_digest(scan, entries, positions, near, pm_checks, week_aplus, P, now, full_extra: int | None = None) -> str:
    """The email. Sections in the order you act on them: exits and fills first, then stop moves, then this
    morning's order checks, withdrawn setups, every open position with its full status, and finally each new
    setup with everything needed to place and manage it."""
    if scan.get("late_check"):
        return late_digest(scan, entries, positions, week_aplus, P, now, full_extra)
    m = scan["market"]
    f = scan["funds"]
    mode_label = {"premarket": "PRE-MARKET CHECK", "preclose": "PRE-CLOSE SCAN", "postclose": "POST-CLOSE SCAN"}.get(scan["mode"], scan["mode"].upper() + " SCAN")
    lines = [f"SWING DESK | {mode_label} | {now.strftime('%a %b %d, %I:%M %p').replace(' 0', ' ')} PT", ""]
    lines.append(f"Market: {m['label']} | SPY {m['spy']} ({m['spy_vs_200d_pct']}% vs 200d, 5d {m['spy_5d_pct']}%) | "
                 f"breadth {m['breadth_above_50d_pct']}% above 50d | VIX {m['vix']}")
    if m.get("condition"):
        PCd = P.get("conditions") or {}
        cnd = m["condition"]
        ap_, tu_ = (PCd.get("aplus") or {}).get(cnd) or {}, (PCd.get("topup") or {}).get(cnd) or {}
        best_ = [S.meta(n, P)["label"] for n in ((PCd.get("best") or {}).get(cnd) or [])[:3]]
        mc = scan.get("market_condition") or {}
        line = f"Condition: {m['condition_label'].lower()}"
        if ap_.get("trades") or tu_.get("trades"):
            line += " | 2022-now here: " + ", ".join(x for x in (
                f"A+ {100 * ap_['win_rate']:.0f}% of {ap_['trades']}" if ap_.get("trades") else None,
                f"top-ups {100 * tu_['win_rate']:.0f}% of {tu_['trades']}" if tu_.get("trades") else None) if x)
        if best_:
            line += " | strongest here: " + ", ".join(best_)
        live_ = [n for n, v in (P.get("strategies") or {}).items() if v.get("enabled", True)]
        aw_ = [n for n in live_ if ((PCd.get("all_weather") or {}).get(n) or {}).get("all_weather")]
        if PCd.get("all_weather") and live_:
            line += f" | all-weather (hold up in any market): {len(aw_)} of {len(live_)} live strategies"
        if mc.get("paused"):
            line += " | paused today: " + ", ".join(S.meta(n, P)["label"] for n in mc["paused"])
        lines.append(line)
    lines.append(f"Capital {_money(f['capital'])} | cash free {_money(f['cash'])} | open positions {f['open_count']}"
                 f"/{f.get('max_open') or P['risk']['max_open']}"
                 + (f" | invested {_money(f['open_cost'])} = {round(100 * f['open_cost'] / f['capital'], 1)}% of portfolio"
                    if f.get("open_cost") and (f.get("capital") or 0) > 0 else "")
                 + (f" | risk per trade {f['risk_pct']:g}% ({f['risk_reason']})" if f.get("risk_pct") else ""))
    d = scan["data"]
    for i, t in enumerate(scan.get("run_issues") or []):
        lines.insert(1 + i, f"⚠ RUN PROBLEM: {t}")
    if d["status"] != "ok":
        lines.insert(1, f"⚠ DATA WARNING ({d['status']}): " + " ".join(n for n in d["notes"] if "refreshed" not in n)
                     + " Verify prices in your broker before acting on anything below.")
    for n in scan.get("notes") or []:
        lines.append(f"Note: {n}")

    # before the open, today's session is the next hold day (the dashboard counts it the same way)
    day_add = 1 if scan["mode"] == "premarket" else 0

    def pos_line(p):
        size = f", size {size_text(p.get('size_pct'))}" if p.get("cost") else ""
        return f"[last ${p['last']}, P&L {pnl_mark(p.get('unrealized'))} ({p.get('unrealized_pct')}%), day {p['days_held'] + day_add} of {p['max_hold']}{size}]"

    sigs = sorted(((p, sg) for p in positions for sg in p.get("signals", [])), key=lambda x: SIGNAL_ORDER.get(x[1]["code"], 99))
    exits = [(p, sg) for p, sg in sigs if sg["code"] in EXIT_CODES]
    fills = [(p, sg) for p, sg in sigs if sg["code"] in FILL_CODES]
    raises = [(p, sg) for p, sg in sigs if sg["code"] in RAISE_CODES]
    checks = [(p, sg) for p, sg in sigs if sg["code"] in CHECK_CODES]
    notices = [(p, sg) for p, sg in sigs if sg["code"] in NOTICE_CODES]
    step = [0]

    def numbered(title):  # action sections are numbered in the order they appear
        step[0] += 1
        return f"=== {step[0]}. {title} ==="

    if exits or checks:
        lines += ["", numbered("EXIT NOW / ACT ON THESE POSITIONS")]
        for p, sg in exits + checks:
            hit = sorted({"target" if f["code"] == "TARGET_HIT" else "stop" for p2, f in fills if p2 is p}, reverse=True)
            if hit and sg["code"] in EXIT_CODES:  # the bracket has probably sold it already
                lines.append(f"- {p['ticker']}: ONLY IF STILL OPEN, {sg['action']} ({sg['urgency']}). Its {' and '.join(hit)} was reached, "
                             f"so your bracket has probably sold it: check your brokerage first. {sg['text']} {pos_line(p)}")
                continue
            lines.append(f"- {p['ticker']}: {sg['action']} ({sg['urgency']}). {sg['text']} {pos_line(p)}")
    if fills:
        lines += ["", "=== FILLS TO CONFIRM (your bracket order probably already handled these) ==="]
        for p, sg in fills:
            lines.append(f"- {p['ticker']}: {sg['action']}. {sg['text']} {pos_line(p)}")
    all_fcs = scan.get("fill_checks") or []
    fcs = [c for c in all_fcs if not c.get("swap")]  # swap-list setups were never orders: one line below, not a question each
    rec = [c for c in fcs if c.get("filled")]
    ask = [c for c in fcs if (c.get("filled") is None or c.get("touched")) and (c.get("status") == "placed" or c.get("at_close"))]
    if rec or ask:
        lines += ["", numbered("ORDERS TO RECORD (did your buy order fill?)")]
        for c in rec + ask:
            how = "buy near the close" if c.get("at_close") else f"buy limit {_money(c.get('limit'))}"
            lines.append(f"- {c['ticker']} ({how}, {_day(c['valid_for'])}{', marked placed' if c.get('status') == 'placed' else ''}): {c['text']}")
    swap = [c for c in all_fcs if c.get("swap")]
    n_swap = max(len(swap), int((scan.get("counts") or {}).get("swap_list_fills") or 0))
    if n_swap:
        lines += ["", f"Not orders: {n_swap} setup{'s' if n_swap != 1 else ''} from the optional A+ list traded through "
                  f"{'their limits' if n_swap != 1 else 'its limit'} ({', '.join(sorted({c['ticker'] for c in swap})[:12])}"
                  f"{', ...' if n_swap > 12 else ''}). They were never featured and you never marked them placed, so "
                  "nothing to record. If you did place one, mark it filled under \"Optional A+ setups that traded through their limit\" on the dashboard."]
    recent_day = str(now.date() if scan["mode"] == "postclose" and not (scan.get("data") or {}).get("partial_bar")
                     else cal.prev_trading_day(now.date()))
    gone = [c for c in fcs if c.get("filled") is False and not c.get("touched") and c.get("status") == "placed"
            and c.get("last_day", "") >= recent_day]
    if gone:
        lines += ["", "=== ORDERS THAT DIDN'T FILL (expired at the close; the dashboard records them, nothing to do) ==="]
        for c in gone:
            lines.append(f"- {c['ticker']} (buy limit {_money(c.get('limit'))}, {_day(c['valid_for'])}): {c['text']}")
    if raises:
        lines += ["", numbered("STOPS TO RAISE")]
        for p, sg in raises:
            lines.append(f"- {p['ticker']}: {sg['action']} (from ${p.get('stop')}). {sg['text']} {pos_line(p)}")
    if pm_checks:
        lines += ["", numbered("PRE-MARKET CHECK OF TODAY'S ORDERS")]
        # Nov 23, 2026: ~250 standing setups each printed "KEEP. No pre-market issues.", which read as checked for news.
        # Listed one by one: anything flagged or withdrawn, orders marked placed, today's featured orders, and any
        # order the news check read; the rest are counted in one line that says what was and wasn't checked.
        shown, rest = [], 0
        for c in pm_checks:
            if (c.get("verdict") != "keep" or c.get("placed") or (c.get("rank") and not c.get("also_qualified"))
                    or (c.get("news") or {}).get("status") not in (None, "clean")):
                shown.append(c)
            else:
                rest += 1
        for c in shown:
            verdict = {"withdrawn": "WITHDRAWN, CANCEL IT" if c.get("placed") else "WITHDRAWN, DON'T PLACE"}.get(c["verdict"], c["verdict"].upper())
            nt = news_status_text(c.get("news")) if c.get("verdict") != "withdrawn" else None
            if c.get("verdict") == "keep" and not c.get("news"):
                nt = NEWS_STATUS_TEXT["not_checked"]
            tag = " (marked placed)" if c.get("placed") else (f" (featured #{c['rank']})" if c.get("rank") and not c.get("also_qualified") else "")
            lines.append(f"- {c['ticker']}{tag}: {verdict}. {c['text']}" + (f" News: {nt}" if nt else ""))
        if rest:
            lines.append(f"- {rest} more standing setup{'s' if rest != 1 else ''} for today: no pre-market price or earnings "
                         "issue. Their news was not checked (the pre-close scan checks news on whatever is featured then).")
    wd = [(k, v) for k, v in (scan.get("alert_updates") or {}).items() if v.get("withdrawn") and not v.get("carried")]
    if wd:
        lines += ["", "=== WITHDRAWN SETUPS (cancel these orders if you placed them) ==="]
        for k, v in wd:
            tk = v.get("ticker") or (k.split("_")[2] if k.count("_") >= 3 else k)
            lines.append(f"- {tk}: {v.get('withdrawn_reason')}")
    pn = scan.get("position_news") or []
    if pn:
        lines += ["", "=== NEWS ON OPEN POSITIONS ==="]
        due = {str(p_.get("ticker", "")).upper(): (p_.get("status") or {}).get("label") for p_ in positions or []
               if (p_.get("status") or {}).get("tone") == "sell" and (p_.get("status") or {}).get("code") != "NEWS_SELL"}
        for x in pn:
            lines += news_lines(x, due.get(str(x.get("ticker", "")).upper()))
    if positions:
        lines += ["", f"=== OPEN POSITIONS ({len(positions)}): STATUS AND WHAT TO DO ==="]
        for p in positions:
            label = S.meta(p.get("strategy") or "", P)["label"] if p.get("strategy") else "manual"
            st_ = p.get("status") or {}
            end = _hold_end(p.get("entry_date"), p.get("max_hold") or 0)
            sh = p.get("shares")
            sh = int(sh) if isinstance(sh, (int, float)) and float(sh).is_integer() else sh
            lines.append(f"- {p['ticker']}: {TONE_MARK.get(st_.get('tone'), '')}{st_.get('label', 'KEEP HOLDING')}. {st_.get('detail', '')}".rstrip())
            if p.get("last") is None:
                continue
            gk = {"aplus": "A+", "topup": "weekly top-up"}.get(p.get("grade_kind") or "")
            size_part = f" = {_money(p['cost'])}, {size_text(p.get('size_pct'))}" if p.get("cost") else ""
            lines.append(f"    {label}{f' ({gk})' if gk else ''} | entered {_day(p.get('entry_date'))} at ${p.get('entry')} x {sh}"
                         f"{size_part} | last ${p['last']} "
                         f"| P&L {pnl_mark(p.get('unrealized'))} ({_pct(p['last'], p.get('entry'))}) "
                         f"| day {p.get('day_now') or min(p['days_held'] + day_add, p['max_hold'])} of {p['max_hold']}"
                         f"{f', time stop at the close of {_day(end)}' if end else ''} | stop ${p.get('stop')} | target ${p.get('target')}")
            nst = news_status_text((scan.get("position_news_status") or {}).get(str(p["ticker"]).upper()))
            if nst:
                lines.append(f"    News: {nst}")
            primary = st_.get("code")
            for p2, sg in notices:  # other notices that aren't already the status line
                if p2 is p and sg["code"] != primary and not (sg["code"] == "MARKET_STRESS" and primary == "HOLD"):
                    lines.append(f"    Note: {sg['text']}")
    featured = [e for e in entries if not e.get("also_qualified")]
    extra = [e for e in entries if e.get("also_qualified")]
    if entries:
        sess = _day(entries[0].get("valid_for"))
        lines += ["", f"=== NEW SETUPS FOR {sess.upper()} ({len(featured)} featured{f', {len(extra)} more below' if extra else ''}) ==="]
        lines.append("Buy in the last 10 minutes of the session with a LIMIT at the price shown, and never chase above it: "
                     "if the price has lifted by then, the setup no longer counts and an unfilled order is the right result. "
                     "Attach the stop and target as a bracket once filled."
                     if scan["mode"] == "preclose" else
                     "Place each as a DAY limit order before the 6:30 AM PT open; attach the stop and target as a bracket once filled.")
        lines.append(SESSION_RULE)
        if extra or len(featured) > PLACE_FIRST:
            lines.append(PICK_RULE + (f" The other {len(extra)} A+ setup{'s' if len(extra) != 1 else ''} tonight "
                                      f"{'are' if len(extra) != 1 else 'is'} optional and listed after these." if extra else ""))
        for i, e in enumerate(featured, 1):
            lines += setup_block(e, i)
        if extra:
            lines += ["", OPTIONAL_HEAD + " (not tonight's top picks: outside the top 8, or capped by sector or strategy): "
                      "swap in if you prefer one ==="]
            n_full = EXTRA_FULL if full_extra is None else max(0, int(full_extra))
            for e in extra[:n_full]:
                lines += setup_block(e, None)
            rest = extra[n_full:]
            if rest:
                lines += ["", f"{'The next' if n_full else 'All'} {len(rest)} on one line each (order, bracket and size; "
                              "every setup's card on the dashboard has its full details):"]
                lines += [compact_line(e) for e in rest]
    elif scan["mode"] == "postclose":
        G = P.get("grading") or {}
        a_sc, a_pw = G.get("aplus_score", 80), round(100 * float(G.get("aplus_pwin", 0.72)))
        best = max(near, key=lambda e: e.get("score") or 0) if near else None
        why = (f" The closest tonight was {best['ticker']} at score {best['score']} with a model win estimate of "
               f"{best.get('model_win_pct', best.get('win_pct'))}%." if best else " Nothing came close tonight.")
        lines += ["", f"No A+ setups tonight (A+ needs score {a_sc}+ and a model win estimate of {a_pw}%+).{why} "
                  "The scan ran normally; A+ setups cluster in market selloffs, and calm days often have none. "
                  "Standing aside is a position."]
    tp = scan.get("topup_pace") or {}
    if tp.get("behind"):
        added = int(tp.get("sent") or 0)
        short = int(tp["behind"]) - added
        rule = f"score {tp.get('floor', 0):.0f}+ and a model win estimate of {100 * float(tp.get('top_p') or 0):.0f}%+"
        if not tp.get("ok", True) or tp.get("mode") == "off":
            msg = ("Weekly top-ups are switched off right now (their own record or test fell below the bar), so the week stays "
                   f"{short} setup(s) behind its pace of {tp.get('pace')} by tonight.")
        elif short > 0 and tp.get("dropped_by_news"):
            msg = (f"This week is {short} setup(s) behind its pace of {tp.get('pace')} by tonight"
                   + (f" after {added} weekly top-up(s)" if added else "")
                   + f": {tp['dropped_by_news']} top-up(s) that cleared the bar ({rule}) were dropped by the news check (below). "
                   "The next scans make up the shortfall with the best setups that clear the bar; none is forced.")
        elif short > 0:
            msg = (f"This week is {short} setup(s) behind its pace of {tp.get('pace')} by tonight"
                   + (f" after {added} weekly top-up(s)" if added else "")
                   + f". No other setup cleared the top-up bar ({rule}{'; tightened because the top-ups trail their test' if tp.get('mode') == 'tight' else ''}). "
                   "Win rate comes first: setups below that bar won clearly less often in testing, so none was forced.")
        else:
            msg = f"{added} weekly top-up(s) added to keep the week on its pace of {tp.get('pace')} by tonight (top-up bar: {rule})."
        lines += ["", msg]
    if near and (week_aplus < int(scan.get("week_min") or WEEK_MIN)):
        G = P.get("grading") or {}
        a_sc, a_pw = G.get("aplus_score", 80), round(100 * float(G.get("aplus_pwin", 0.72)))
        lines += ["", "=== WATCHLIST (grade A, not A+: for information, not orders) ==="]
        for e in near[:4]:
            mw = e.get("model_win_pct")
            short = [x for x in (f"score {e['score']} (needs {a_sc})" if (e.get("score") or 0) < a_sc else None,
                                 f"model win {mw}% (needs {a_pw}%)" if mw is not None and mw < a_pw else None) if x]
            lines.append(f"- {e['ticker']} {e['strategy_label']}: score {e['score']}, win {e['win_pct']}%, "
                         f"limit ${e['entry']}, stop ${e['stop']}, target ${e['target']}"
                         + (f" | not A+: {' and '.join(short)}" if short else ""))
    wt = int((scan.get("counts") or {}).get("week_topups") or 0)
    lines += ["", f"This week so far: {week_aplus} A+ setup{'s' if week_aplus != 1 else ''}"
              + f", {wt} weekly top-up{'s' if wt != 1 else ''} (weekly minimum {int(scan.get('week_min') or WEEK_MIN)}, never a ceiling)"]
    eng = scan.get("engine") or {}
    if eng.get("fingerprint"):
        lines.append(f"Scanner version {eng['fingerprint']}")
    lines += ["", "Model-generated signals from backtested rules, not financial advice. Win % is an "
              "estimate from historical setups and can be wrong."]
    return mark_caution("\n".join(lines))


LATE_NOTE = ("Only what is new since the 12:25 PM pre-close scan. Its setups and exits still stand: act on them as that email "
             "says.")


def late_digest(scan, entries, positions, week_aplus, P, now, full_extra: int | None = None) -> str:
    """The late pre-close check's email: the same sections, holding only what is new since the 12:25 PM scan (setups
    not sent earlier today, position alerts not sent earlier today), or one line saying nothing is."""
    new = [e for e in entries if not e.get("sent_earlier")]
    keep = set(scan.get("late_new_signals") or [])
    pos = [{**p, "signals": [sg for sg in p.get("signals", []) if f"{p.get('ticker')}:{sg['code']}" in keep]}
           for p in positions]
    pos = [p for p in pos if p["signals"]]
    text = make_digest({**scan, "late_check": False}, new, pos, [], [], week_aplus, P, now, full_extra)
    text = text.replace("| PRE-CLOSE SCAN |", "| LATE PRE-CLOSE CHECK |", 1)
    text = text.replace("=== NEW SETUPS FOR", "=== NEW SINCE THE 12:25 PM SCAN: SETUPS FOR", 1)
    lines = text.split("\n")
    at = next((i for i, x in enumerate(lines) if x.startswith("Capital ")), 1) + 1
    lines.insert(at, LATE_NOTE)
    if not new and not pos:
        wk = next((i for i, x in enumerate(lines) if x.startswith("This week so far")), len(lines))
        lines[wk:wk] = ["Nothing new since the 12:25 PM pre-close scan: no buy-near-the-close setup qualified that was not "
                        "already sent, and no position needs anything new.", ""]
    sent = len(entries) - len(new)
    if sent:
        wk = next((i for i, x in enumerate(lines) if x.startswith("This week so far")), len(lines))
        lines[wk:wk] = [f"{sent} setup{'s' if sent != 1 else ''} from the 12:25 PM email still qualif"
                        f"{'y' if sent != 1 else 'ies'}: place {'them' if sent != 1 else 'it'} as that email says.", ""]
    return "\n".join(lines).replace("12:25 PM", cal.first_scan_label(now.date()))   # 9:20 AM on a half day


def position_size(entry, shares, capital) -> dict:
    """What a position cost and its share of the portfolio (cost over capital, the same measure an alert's size uses).
    Owner, Nov 22, 2026: every alert and every position shows its size as a % of the portfolio."""
    try:
        cost = float(entry or 0) * float(shares or 0)
        if cost <= 0:
            return {}
        return {"cost": round(cost, 2), "size_pct": round(100 * cost / float(capital), 1) if capital and float(capital) > 0 else None}
    except Exception:
        return {}


def size_text(pct) -> str:
    return f"{pct}% of portfolio" if pct is not None else "size % unknown"


def compact_line(e: dict) -> str:
    """One line with everything needed to place the order (a long also-qualified list)."""
    grade = "top-up" if e.get("topup_note") else e.get("grade", "A+")
    frac = " fractional" if e.get("fractional") else ""
    news = f" | news {e['news_check']}" if e.get("news_check") and e["news_check"] != "pending" else ""
    return (f"- {e['ticker']} | {e.get('strategy_label', e.get('strategy'))} | {grade} {e.get('score')} | win {e.get('win_pct')}% | "
            f"buy limit ${e.get('entry')}, stop ${e.get('stop')}, target ${e.get('target')} | "
            f"{e.get('shares')}{frac} sh = ${e.get('total_cost')}, {size_text(e.get('pct_of_capital'))}, risk ${e.get('risk_usd')} | hold up to {e.get('hold_max_days')} days{news}")


def news_order(entries: list[dict], n: int = 10) -> list[str]:
    """The setups to news-check, in order: the featured list by rank, then the also-qualified ones by score.
    (Nov 20: 414 A+ setups tied near score 99.8 and a check by score alone missed six of the eight featured.)"""
    feat = sorted([e for e in entries if not e.get("also_qualified")], key=lambda e: (e.get("rank") or 999, -float(e.get("score") or 0)))
    extra = sorted([e for e in entries if e.get("also_qualified")], key=lambda e: -float(e.get("score") or 0))
    out = []
    for e in feat + extra:
        if e["ticker"] not in out:
            out.append(e["ticker"])
    return out[:max(n, len(feat))]


# --------------------------------------------------------------------------------------- the news plan
# Nov 23, 2026: the 5:25 AM pre-market check news-checked 8 of the 13 open positions (its prompt said "at most 8"),
# searched "<TICKER> stock news", got only quote pages with no dated headline, and marked all 8 clean. Every news
# check now works from a plan the scanner writes: every ticker that matters, in order, with the company's name and
# two searches built to return dated headlines (company name + month, company name + ticker + session date), and a
# verdict is clean only with the date of the newest headline actually read (postprocess enforces it).
# Nov 25, 2026: the 12:26 PM pre-close run had no WebFetch tool, left GEHC, ALLE, TYL and CPAY unverified after
# three searches each and marked two dates "approximate". The same day, one "<name> <TICKER> news <Month YYYY>"
# search found dated November headlines for all four in its result text (dated headline lists on quote pages,
# datelines, publish dates). So the plan now carries three queries, that one second, and the date printed in a
# search result counts as the headline's date: opening an article is an extra, never a requirement.
# Dec 1, 2026: the 5:21 AM pre-market check left GEN, an open position, unverified. All three of its queries named
# "December 2026" on the 1st of the month, when almost nothing is dated December yet, and they returned quote pages,
# filings and a dividend notice. From the chat, "Gen Digital GEN stock news" (no month) returned quote pages with
# dated headline lists on the first try (MarketWatch, Mon Nov 30; Zacks, about Nov 27). So every plan starts with
# that undated query, asks for the previous month in the first days of a month, counts dated company items (press
# releases, filings, dividend notices, rating changes), and anything you hold or are about to buy (DEEP_KINDS)
# carries a longer ladder that is run to the end before it may be left unverified.
DEEP_KINDS = ("position", "flagged order", "placed order", "featured order")
EARLY_MONTH_DAYS = 10    # through the 10th, the previous month's news is the recent news
NEWS_HOW = ("Check every item in order. Run its queries in order and stop at the first that shows a dated item about "
            "the company. A date printed in the search result itself (a dated headline list on a quote page such as "
            "'Nov 30, 2026 <headline>' or 'MarketWatch 13h' on a page dated that day, a dateline such as "
            "'CHICAGO, November 24, 2026', 'On November 25, 2026', a publish date) is that headline's date: no article "
            "needs opening. A dated company item counts the same: a press release, an SEC filing with its filing date, "
            "a dividend or buyback notice with its date, an analyst rating change with its date. Give each verdict with "
            "the date of the newest dated item you read: TICKER=clean@YYYY-MM-DD:<headline>. An item with \"deep\": true "
            "is something you hold or are about to buy: if its first queries find nothing dated, run every one of its "
            "queries (WebSearch mode \"extended\") before giving up. Nothing dated about the company after all of an "
            "item's queries = TICKER=unverified:<what you found>, never clean. A page or site that is refused, "
            "rate-limited, paywalled or slow is not a run problem when the same story, or a newer dated item, was read "
            "from another source: use the other source and do not add it to ISSUES (Dec 3, 2026: one refused "
            "Investing.com page, read on Seeking Alpha instead, was sent to the owner as a scan problem). ISSUES is "
            "for a ticker that ends unverified, or a search tool that is missing.")
NEWS_GAP = 0.03          # a pre-market move this big on a position or an order means news: find it first
_NAME_DROP = re.compile(r"\b(inc|incorporated|corp|corporation|co|company|ltd|limited|plc|holdings?|group|n\.?v|s\.?a|"
                        r"class [a-c]|common stock|ordinary shares|depositary shares|ads|adr)\b\.?", re.IGNORECASE)


def short_name(name, tk: str) -> str:
    """The company name a news search should use: 'Snowflake' for 'Snowflake Inc. Class A Common Stock'."""
    n = str(name or "").strip()
    if not n or n.upper() == str(tk).upper() or n.lower() in ("nan", "none"):
        return str(tk).upper()
    n = re.sub(r"\(.*?\)", " ", n)
    n = _NAME_DROP.sub(" ", n).replace(",", " ")
    n = " ".join(n.split()).strip(" .&-")
    n = re.sub(r"^the\s+", "", n, flags=re.IGNORECASE)
    return n or str(tk).upper()


def news_names(universe, tickers) -> dict:
    """{ticker: [search name, "stock" | "etf"]} for the tickers a news check may look at."""
    look = {}
    try:
        u = universe.reset_index() if "ticker" not in universe.columns else universe
        if "ticker" not in u.columns:
            u = u.rename(columns={u.columns[0]: "ticker"})
        for r in u.itertuples(index=False):
            look[str(r.ticker).upper()] = (getattr(r, "name", None), getattr(r, "type", None))
    except Exception:
        pass
    out = {}
    for tk in tickers:
        tk = str(tk or "").upper()
        if not tk or tk in out:
            continue
        nm, ty = look.get(tk, (None, None))
        out[tk] = [short_name(nm, tk), "etf" if str(ty or "").lower().startswith(("etf", "index")) else "stock"]
    return out


def news_queries(name: str, tk: str, session_day, deep: bool = False) -> list[str]:
    """The searches for one ticker, best first. Three for a setup; a longer ladder (deep) for a position or an order."""
    try:
        d = cal._d(session_day)
    except Exception:
        d = cal.now_pt().date()
    month, day = d.strftime("%B %Y"), f"{d.strftime('%B')} {d.day}, {d.year}"
    prev = (d.replace(day=1) - dt.timedelta(days=1)).strftime("%B %Y")
    early = d.day <= EARLY_MONTH_DAYS
    # Dec 1, 2026 (12:27 PM): the prompt's rule is "stop at the first query that shows a dated headline", and with the
    # undated query first the runs stopped at cached quote pages weeks old (ALLE read through Nov 5, XMTR Nov 6). So
    # the first query names the recent month(s) and the undated one comes second.
    q = [f"{name} {tk} news {prev + ' ' + month if early else month}", f"{name} {tk} stock news",
         f"{tk} stock latest news headlines {day}"]
    if deep:
        q += [f"{name} stock news {month}", f"{name} {tk} news {month if early else prev}",
              f"{name} press release {month}", f"{name} {tk} analyst rating price target", f"{tk} stock news today"]
    out = []
    for x in q:
        if x not in out:
            out.append(x)
    return out


def _pm_gap(p: dict):
    try:
        last, pm = float(p.get("last")), float(p.get("pm_last"))
        if math.isfinite(last) and math.isfinite(pm) and last > 0:
            return pm / last - 1
    except Exception:
        pass
    return None


# Dec 9, 2026, the owner's standing order: on a stock he holds, the news check ends in the desk's own call. The
# run answers TICKER=hold@... or TICKER=sell@..., never caution or avoid (postprocess asks again if it does).
POSITION_CALL = ("This is an open position: the verdict is the desk's call, never a flag for the owner. Answer "
                 "TICKER=sell@YYYY-MM-DD:<reason> when the news is a big negative catalyst that breaks the trade (an "
                 "earnings miss or guidance cut, an offering or dilution, fraud, accounting or SEC/legal action against "
                 "the company, a failed FDA, trial or court decision, delisting or bankruptcy risk, a takeover or deal "
                 "that collapsed, a major customer or contract lost); the desk then tells the owner to sell. Answer "
                 "TICKER=hold@YYYY-MM-DD:<reason> for everything else: good news (a bid, a takeover approach, an upgrade), "
                 "routine news, and moves the market or the sector explains. TICKER=clean@... still means nothing "
                 "material, and TICKER=unverified:<why> no dated headline.")


def news_plan(scan_doc: dict, entries: list[dict], n: int = 10) -> dict:
    """Every ticker this run's news check must read, in order, with no cap: open positions (a pre-market gap
    first), orders the pre-market check flagged, orders you marked placed, today's featured orders, then the
    featured setups and the next also-qualified ones. ETFs are listed apart: no company news to read."""
    names = scan_doc.get("news_names") or {}
    day = scan_doc.get("session_day")
    items, etfs, seen = [], [], set()

    def add(tk, kind, why):
        tk = str(tk or "").upper()
        if not tk or tk in seen:
            return
        seen.add(tk)
        nm, ty = (names.get(tk) or [tk, "stock"])[:2]
        if ty == "etf":
            etfs.append({"ticker": tk, "kind": kind})
            return
        deep = kind in DEEP_KINDS
        items.append({"ticker": tk, "name": nm, "kind": kind, "why": why, "deep": deep,
                      "queries": news_queries(nm, tk, day, deep)})
        if kind == "position":
            items[-1]["verdict_rule"] = POSITION_CALL

    if scan_doc.get("late_check"):     # 20 minutes after the full check: only the setups that are new since
        entries = [e for e in entries if not e.get("sent_earlier")]
        feat = {e["ticker"] for e in entries if not e.get("also_qualified")}
        for tk in news_order(entries, n):
            add(tk, "setup", f"new since the {cal.first_scan_label(day)} scan" + ("" if tk in feat else ", next in line"))
        return {"session_day": str(day), "items": items, "etfs": etfs, "how": (NEWS_HOW), "late_check": True}
    pos = list(scan_doc.get("positions") or [])
    for p in sorted(pos, key=lambda p: -abs(_pm_gap(p) or 0)):
        g = _pm_gap(p)
        add(p.get("ticker"), "position", "open position" + (f"; pre-market {g:+.1%}: find the news behind the move"
                                                             if g is not None and abs(g) >= NEWS_GAP else ""))
    pmc = scan_doc.get("premarket_checks") or []
    for c in pmc:
        if c.get("verdict") in ("cancel", "caution") and not str(c.get("text", "")).startswith("Reports earnings"):
            add(c.get("ticker"), "flagged order", f"today's order, flagged pre-market: {c.get('text')}")
    for c in pmc:
        if c.get("placed") and c.get("verdict") != "withdrawn":
            add(c.get("ticker"), "placed order", "an order you marked placed")
    for c in sorted((c for c in pmc if c.get("verdict") == "keep" and c.get("rank") and not c.get("also_qualified")),
                    key=lambda c: c.get("rank") or 999):
        add(c.get("ticker"), "featured order", f"featured #{c.get('rank')} for today")
    feat = {e["ticker"] for e in entries if not e.get("also_qualified")}
    for tk in news_order(entries, n):
        add(tk, "setup", "featured setup" if tk in feat else "next in line if a featured setup is dropped")
    return {"session_day": str(day), "items": items, "etfs": etfs,
            "how": (NEWS_HOW), **({"open_positions": POSITION_CALL} if any(i["kind"] == "position" for i in items) else {})}


def write_news_files(out: pathlib.Path, scan_doc: dict, entries: list[dict]) -> dict:
    plan = news_plan(scan_doc, entries)
    (out / "news_plan.json").write_text(json.dumps(plan, indent=1))
    (out / "news_order.txt").write_text(" ".join(i["ticker"] for i in plan["items"]) + "\n")
    scan_doc["news_plan"] = {"tickers": [i["ticker"] for i in plan["items"]], "etfs": [e["ticker"] for e in plan["etfs"]]}
    return plan


NEWS_STATUS_TEXT = {
    "etf": "ETF: no company news to read (market risk only).",
    "unverified": "NOT VERIFIED: no dated headline was found. Read the headlines yourself before acting.",
    "not_checked": "not checked by this run. Read the headlines yourself before acting.",
}


def news_status_text(st: dict | None) -> str | None:
    if not st:
        return None
    k = st.get("status")
    if k == "clean":
        return f"headlines read through {_day(st.get('through'))}: nothing material" + (f" (newest: {st['note']})" if st.get("note") else "") + "."
    if k in ("caution", "avoid", "hold", "sell"):
        return None   # the NEWS ON OPEN POSITIONS section says it in full
    t = NEWS_STATUS_TEXT.get(k)
    if t and k == "unverified" and st.get("note"):
        t = t[:-1] + f" ({st['note']})."
    return t


def doc_bytes(doc: dict) -> int:
    return len(json.dumps(doc, default=str).encode())


def fit_scan_doc(scan_doc: dict, build) -> dict:
    """Keep the scan document under the dashboard's per-document limit (256 KB). build(n) makes the digest with
    the first n also-qualified setups in full. Nov 20: 414 A+ setups made an 891 KB document and the save was
    refused. The email keeps its own digest; only the dashboard copy is condensed."""
    if doc_bytes(scan_doc) <= DOC_LIMIT:
        return scan_doc
    for n in (5, 0):
        scan_doc["digest"] = build(n)
        scan_doc["digest_condensed"] = True
        if doc_bytes(scan_doc) <= DOC_LIMIT:
            return scan_doc
    d = scan_doc["digest"]
    cut = d.find("\n" + OPTIONAL_HEAD)
    if cut > 0:
        scan_doc["digest"] = (d[:cut] + "\n" + OPTIONAL_HEAD + " ===\nToo many to list on the dashboard tonight: each one has its own "
                              "card with the full order, and the email lists them all.")
    if doc_bytes(scan_doc) > DOC_LIMIT and scan_doc.get("alert_updates"):
        # refreshes of setups that still stand: keep what the card needs to rank and size them, drop the rest
        keep = set(ALWAYS_SENT) | {"score", "grade", "news_check", "news_note", "also_qualified", "shares", "total_cost", "pct_of_capital",
                                   "risk_usd", "entry", "stop", "target", "withdrawn_reason", "carried", "withdrawn_at",
                                   "ticker", "hold_note", "price_now"}
        scan_doc["alert_updates"] = {k: ({f: v for f, v in u.items() if f in keep} if isinstance(u, dict) and not u.get("withdrawn")
                                         else u) for k, u in scan_doc["alert_updates"].items()}
        scan_doc.setdefault("notes", []).append("Alert refreshes thinned to the fields the cards need: the scan document "
                                                "was over the dashboard's size limit.")
    if doc_bytes(scan_doc) > DOC_LIMIT and scan_doc.get("close_snapshot"):
        scan_doc.pop("close_snapshot", None)
        scan_doc.setdefault("notes", []).append("close_snapshot left out: the scan document was over the dashboard's size limit.")
    return scan_doc


def setup_block(e: dict, rank) -> list[str]:
    """Everything needed to place and manage one setup, one labelled line per item."""
    head = f"{rank}. " if rank else "- "
    grade = "Weekly top-up (below A+)" if e.get("topup_note") else e.get("grade", "A+")
    out = ["", f"{head}{e['ticker']} | {e['name']} | {e['strategy_label']} | {grade} | score {e['score']} | win est. {e['win_pct']}%"
                f" | exp. {e.get('exp_return_pct', '')}% per trade"]
    if rank and rank <= PLACE_FIRST:
        out.append("   PRIORITY Place first: one of tonight's top three.")
    elif rank and rank > PLACE_FIRST:
        out.append(f"   PRIORITY Next in line: place it after #1-#{PLACE_FIRST}, if you still have a free slot.")
    if e.get("sent_earlier"):
        out.append("   ALREADY SENT  in an earlier email: the same order, so place it only once.")
    if e.get("hold_note"):
        out.append(f"   NOW      {e['hold_note']}")
    frac = " (FRACTIONAL: market hours only)" if e.get("fractional") else ""
    out.append(f"   ORDER    {e['order']}")
    out.append(f"   BRACKET  Stop ${e['stop']} ({_pct(e['stop'], e['entry'])}) | Target ${e['target']} ({_pct(e['target'], e['entry'])}) | "
               f"reward:risk {e['rr']}")
    cap = e.get("pct_of_capital")
    out.append(f"   SIZE     {e['shares']} share{'s' if e['shares'] != 1 else ''}{frac} = ${e['total_cost']:,.2f}"
               f"{f' = {size_text(cap)}' if cap is not None else ''} | risk if stopped ${e['risk_usd']}")
    end = _hold_end(e.get("valid_for"), e.get("hold_max_days") or 0)
    out.append(f"   HOLD     up to {e['hold_max_days']} sessions (typical {e.get('hold_typical_days', '?')})"
               f"{f'; time stop at the close of {_day(end)}' if end else ''}")
    out.append(f"   EXIT     {e['exit_signal']}")
    why = e.get("why") or []
    if why:
        out.append(f"   WHY      {' · '.join(why)}")
    out.append(f"   EARNINGS {e['earnings_next'] + ' (after the hold window)' if e.get('earnings_next') else 'none inside the hold window'}")
    if e.get("news_check") and e["news_check"] != "pending":
        out.append(f"   NEWS     {e['news_check']}" + (f" · {e['news_note']}" if e.get("news_note") else ""))
    else:
        out.append("   NEWS     pending (the news check fills this in before the email goes out)")
    if e.get("topup_note"):
        out.append(f"   TOP-UP   {e['topup_note']}")
    if e.get("condition_note"):
        out.append(f"   MARKET   {e['condition_note']}")
    if e.get("grade_note"):
        out.append(f"   GRADE    {e['grade_note']}")
    if e.get("list_note"):
        out.append(f"   LIST     {e['list_note']}")
    if e.get("capacity_note"):
        out.append(f"   NOTE     {e['capacity_note']}")
    if e.get("size_note"):
        out.append(f"   NOTE     {e['size_note']}")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", default="auto")
    ap.add_argument("--data", required=True)
    ap.add_argument("--state", default=None)
    ap.add_argument("--out", required=True)
    ap.add_argument("--params", default=None)
    ap.add_argument("--run-token", default=None, help="dashboard progress token (rt_...) from a Scan now press")
    ap.add_argument("--late", action="store_true", help="the late pre-close check (12:47 PM PT): only what is new since 12:25")
    a = ap.parse_args()
    try:
        res = run(a.mode, a.data, a.state, a.out, a.params, run_token=a.run_token, late=a.late)
    except Exception as e:
        res = {"status": "failed", "error": repr(e), "trace": traceback.format_exc()[-2000:]}
        pathlib.Path(a.out).mkdir(parents=True, exist_ok=True)
        (pathlib.Path(a.out) / "failure.json").write_text(json.dumps(res, indent=1))
    print(json.dumps(res, indent=1, default=str))


if __name__ == "__main__":
    main()
