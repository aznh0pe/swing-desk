"""Strategy research lab: new swing ideas tested exactly like the live strategies.

    python -m engine.research next  --state S --out O              which queued idea to test next
    python -m engine.research add   --spec F --state S --out O     validate + queue a new idea
    python -m engine.research test  (--id ID[,ID] | --spec F | --queued N) --data D --state S --out O
    python -m engine.research seed  --state S --out O              queue the starter backlog
    python -m engine.research states --spec F --data D --out O      where does this trade win? (for own designs)

Every idea is a JSON rule spec (see engine/rules.py). `test` searches its small parameter grid on
2008-2021 data only, then reports how the chosen variant did on unseen 2022-now data, whether it
clears the live-trading bar, and how many of its signals the live strategies already take.
Verdicts: candidate (goes into Saturday's recalibration, which decides whether it trades live),
redundant, watch, rejected. Outputs are create-only dashboard documents in O/docs plus
O/writes.json (ArtifactData batch chunks) and O/result.json.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import re
import time

import numpy as np
import pandas as pd

from . import backtest as B
from . import calendar as cal
from . import learnlog as LL
from . import model as M
from . import data as D
from . import indicators as I
from . import rules as R
from . import strategies as S
from .portfolio import load_collection, load_state

QUALITY = {"oos_win": 0.62, "oos_pf": 1.15, "oos_trades": 80, "max_overlap": 0.70}
# Reward against risk (Nov 17, 2026). The owner's challenge: every A+ setup risked more than it could make. The record
# agreed: A+ setups won 81% on 2022-now data with wins averaging +2.8% and losses -4.9% (payoff 0.58; break-even at 63%
# wins). A high win rate bought with a near target and a far stop is not the same thing as an edge, so every test now
# reports the payoff, and an idea built with reward >= risk is judged in a lane of its own: its break-even is 50%, so
# 70%+ wins there is A+ quality (a 20-point cushion; the classic A+ set has 18) and 60%+ a candidate.
# Signal days count too: a crash week gives a thousand trades on five days, and five days are not a record.
EVEN = {"plan_rr": 1.0, "payoff": 1.0, "aplus_win": 0.70, "cand_win": 0.60, "cand_avg": 0.008, "cand_pf": 1.5,
        "oos_trades": 150, "oos_days": 30, "train_days": 60}
SEED_FILE = pathlib.Path(__file__).resolve().parent / "research_seed.json"
SEED_FILES = sorted(pathlib.Path(__file__).resolve().parent.glob("research_seed*.json"))  # the curated backlog
# Own designs made in the Swing Desk chat are committed to engine/research_own.json. The runs log and test them like
# any queued idea (see own_queue), so a design reaches the live research log, the promotion check and Saturday's
# recalibration without anyone copying documents by hand.
OWN_FILE = pathlib.Path(__file__).resolve().parent / "research_own.json"
OWN_BY = "Swing Desk chat (own design)"
STAT_KEYS = ("trades", "win_rate", "avg_ret", "profit_factor", "avg_hold", "trades_per_year", "worst_loss",
             "max_consec_losses", "exit_mix", "fill_rate", "avg_win", "avg_loss")


# ----------------------------------------------------------------------------- state
def _index_rows(state_dir) -> list:
    """Rows of the research index (archive/research_index-NN): one per settled idea that left the live log."""
    from . import archive as AR
    return AR.all_rows(state_dir, "research_index") if state_dir else []


def load_ideas(state_dir) -> dict:
    """Every idea: the live log, then the settled ones from the research index (Dec 1, 2026: settled ideas leave the
    log after RESEARCH_HOT_DAYS so it stays small for years; duplicate checks and re-tests still see them all)."""
    if not state_dir:
        return {}
    out = {k: v["doc"] for k, v in load_collection(state_dir, "research").items()}
    for r in _index_rows(state_dir):
        iid = r.get("id")
        if iid and iid not in out and isinstance(r.get("idea"), dict):
            out[iid] = dict(r["idea"], id=iid, archived=True)
    return out


def load_results(state_dir) -> dict:
    """Every result in the live log, plus the latest result of each settled idea (from the research index)."""
    if not state_dir:
        return {}
    out = {k: v["doc"] for k, v in load_collection(state_dir, "research_results").items()}
    for r in _index_rows(state_dir):
        lt = r.get("latest")
        if isinstance(lt, dict) and lt.get("id") and lt["id"] not in out:
            out[lt["id"]] = dict(lt, idea_id=lt.get("idea_id") or r.get("id"), archived=True)
    return out


def latest_results(results: dict) -> dict:
    out = {}
    for r in results.values():
        iid = r.get("idea_id")
        if iid and (iid not in out or str(r.get("tested_at", "")) > str(out[iid].get("tested_at", ""))):
            out[iid] = r
    return out


STALE_DAYS, STALE_CAP = 28, 8


def retest_specs(state_dir, cap: int = 12, now=None) -> list[dict]:
    """Ideas re-tested every Saturday, oldest test first: up to `cap` whose verdict can change with new data (they
    fail only on 2022-now checks), plus up to STALE_CAP of every other non-candidate whose last test is STALE_DAYS
    old. Nov 18, 2026 (the owner: whatever is excluded must be checked again later): 20 of 63 ideas were marked
    "only a different rule can fix it" and never tested again, on the reasoning that 2008-2021 never changes.
    It does: the ticker list grows daily, and the bars and inputs change. Nothing is rejected for good."""
    ideas, latest = load_ideas(state_dir), latest_results(load_results(state_dir))
    now = now or cal.now_pt()
    cut = (now - dt.timedelta(days=STALE_DAYS)).isoformat()
    out, stale = [], []
    for iid, r in sorted(latest.items(), key=lambda kv: str(kv[1].get("tested_at", ""))):
        if iid not in ideas or not ideas[iid].get("spec") or r.get("verdict") == "candidate":
            continue
        path = r.get("path") or {}
        if path.get("status") in ("data", "data_slow", "overlap") or (not path and r.get("verdict") in ("watch", "redundant")):
            out.append(ideas[iid]["spec"])
        elif str(r.get("tested_at", "")) <= cut:
            stale.append(ideas[iid]["spec"])
    return out[:cap] + stale[:STALE_CAP]


def candidate_specs(state_dir, old_params: dict | None = None, cap: int = 6, extra_results: list | None = None,
                    data_dir=None) -> dict:
    """Specs the weekly recalibration should evaluate: every strategy promoted earlier (always, never capped:
    one left out would silently drop out of the live params) plus up to `cap` new research candidates, best
    first. Nov 12, 2026: the cap used to cover both, so once six strategies had been promoted no new candidate
    was ever tested on Saturday, and a seventh promoted strategy would have been dropped without a word."""
    ideas, results = load_ideas(state_dir), load_results(state_dir)
    for r in extra_results or []:
        results[r["id"]] = r
    latest = latest_results(results)
    cond_now = (market_now(state_dir, None, data_dir) or {}).get("condition")
    keep = {iid: cu["spec"] for iid, cu in ((old_params or {}).get("custom") or {}).items() if cu.get("spec")}
    for iid, sp_ in list(keep.items()):  # an own-record strategy is re-tested in the market conditions it trades
        sa = (((old_params or {}).get("strategies") or {}).get(iid) or {}).get("standalone") or {}
        if sa.get("conditions"):
            keep[iid] = {**sp_, "market_conditions": list(sa["conditions"])}
    pool = {}
    for iid, r in latest.items():
        if r.get("verdict") == "candidate" and iid in ideas and ideas[iid].get("spec") and iid not in keep:
            sp_ = dict(ideas[iid]["spec"])
            if r.get("graded_ok"):  # judged on its graded setups (see GRADED), in every market condition
                sp_["graded"] = True
                sp_.pop("market_conditions", None)
            elif r.get("market_conditions"):  # a specialist: re-tested restricted to its market conditions
                sp_["market_conditions"] = list(r["market_conditions"])
            win_ = ((r.get("graded") or {}).get("periods", {}).get("oos", {}).get("win_rate") if r.get("graded_ok") else None) \
                or (r.get("specialist") or {}).get("oos", {}).get("win_rate") or (r.get("oos") or {}).get("win_rate") or 0
            pri = today_fit(r.get("by_condition"), r.get("all_weather"), cond_now)["priority"]
            pool[iid] = (float(win_), sp_, pri)
    # the desk's order (Nov 22, 2026): all-weather first, then what works in today's market condition, then the rest
    ranked = sorted(pool.items(), key=lambda kv: (kv[1][2], -kv[1][0]))[:cap]
    return {**keep, **{k: v[1] for k, v in ranked}}


def _write(out: pathlib.Path, writes: list, coll: str, did: str, doc: dict):
    p = out / "docs" / coll / f"{did}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(doc, default=str))
    writes.append({"op": "set", "collection": coll, "doc_id": did, "file_path": str(p.resolve())})


def _finish(out: pathlib.Path, writes: list, result: dict):
    out.mkdir(parents=True, exist_ok=True)
    chunks = [writes[i:i + 45] for i in range(0, len(writes), 45)]
    (out / "writes.json").write_text(json.dumps(chunks, indent=1))
    from .writes import problems
    bad = problems(chunks)
    if bad:  # never hand a session a write it cannot send
        result = {**result, "writes_problems": bad}
    result = {**result, "writes": "send with: python3 -m engine.writes show " + str((out / "writes.json").resolve())}
    (out / "result.json").write_text(json.dumps(result, indent=1, default=str))
    print(json.dumps(result, indent=1, default=str))


def idea_doc(spec: dict, by: str, now, ideas: dict | None = None) -> dict:
    doc = {"id": spec["id"], "label": spec["label"], "family": spec["family"], "about": spec["about"],
           "source": spec.get("source"), "spec": spec, "rules": R.describe(spec), "signature": R.signature(spec),
           "created_at": now.isoformat(timespec="seconds"), "created_by": by}
    if ideas:
        sim = similar_ideas(spec, ideas)
        if sim:
            doc["variant_of"] = sim[:3]
    return doc


# Nov 25, 2026: the daily review opened five published strategy pages for exact rules, found all five paywalled, and
# built its web idea (ETF Low Stochastic above a Rising 200-Day) from one page's visible description with the desk's
# own stochastic length and exit, then logged it under that page's name. A web idea must be the published rules,
# read from an open page, open code or a paper: every new idea whose source is not the desk's own design or a
# variant of a desk idea carries those rules in source.rules, and any place the test differs from them in
# source.adapted. An idea built from a description only is an own design and must say so in its source title.
SOURCE_RULES_MIN = 40
_HIDDEN_WORDS = ("paywall", "behind a login", "subscriber", "members only", "hides its", "hidden", "not shown",
                 "not published", "page doesn't say", "page does not say", "desk's choice", "desk's choices",
                 "our own choice", "guessed")
# in "about" only the words that say the rules themselves were guessed (an about may mention another page's paywall)
_ABOUT_GUESS_WORDS = ("hides its", "hidden period", "not shown", "desk's choice", "desk's choices", "guessed",
                      "page doesn't say", "page does not say")


def is_own_source(spec: dict) -> bool:
    """The desk's own design or a variant of a desk idea (no published rules to be faithful to)."""
    t = str((spec.get("source") or {}).get("title") or "").lower()
    return "own design" in t or t.startswith("variant of") or "swing desk" in t


def _curated_ids() -> set:
    out = set()
    for f in SEED_FILES:
        try:
            out |= {str(sp.get("id")) for sp in json.loads(f.read_text())}
        except Exception:
            pass
    return out


def source_problems(spec: dict) -> list[str]:
    """Why a NEW web idea may not be tested under its source's name (empty list = fine). The curated backlog
    (engine/research_seed*.json) was written from the sources by hand in the chat and is not re-checked here."""
    if str(spec.get("id")) in _curated_ids():
        return []
    src = spec.get("source")
    if not isinstance(src, dict) or not str(src.get("title") or "").strip():
        return ["source needs a title and a url"]
    if is_own_source(spec):
        return []
    errs = []
    url = str(src.get("url") or "")
    if not url.startswith(("http://", "https://")):
        errs.append("source.url must be the page, code or paper the rules come from")
    rules = str(src.get("rules") or "").strip()
    if len(rules) < SOURCE_RULES_MIN:
        errs.append("a web idea needs the published entry and exit rules in source.rules, as read from an open page, "
                    "open code or a paper (a search result that prints the rules counts); a page whose rules are "
                    "paywalled or only described does not")
    text = " ".join([rules, str(src.get("note") or "")]).lower()
    about = str(spec.get("about") or "").lower()
    if (src.get("paywalled") or any(w in text for w in _HIDDEN_WORDS)
            or any(w in about for w in _ABOUT_GUESS_WORDS)):
        errs.append("the source's exact rules were not readable (paywalled or hidden): find the same idea's rules in an "
                    "open source, or test it as 'Swing Desk own design (inspired by <page>, <date>)'")
    ad = src.get("adapted", [])
    if ad and (not isinstance(ad, list) or not all(isinstance(x, str) and x.strip() for x in ad)):
        errs.append("source.adapted must be a list of sentences, one per place the test differs from the published rules")
    return errs


def check_new(spec: dict, ideas: dict) -> list[str]:
    errs = R.validate(spec)
    if errs:
        return errs
    if spec["id"] in ideas:
        return [f"{spec['id']} already exists in the research log"]
    sig = R.signature(spec)
    for iid, d in ideas.items():
        if d.get("signature") == sig or (d.get("spec") and R.signature(d["spec"]) == sig):
            return [f"same rules as {iid} ({d.get('label')})"]
    return []


def _cond_set(spec: dict) -> set:
    """Rule shapes with the numbers blanked out, so 'rsi2 < 10' and 'rsi2 < 20' count as the same rule."""
    pr = (R.combos(spec) or [{}])[0]
    return {re.sub(r"(?<![A-Za-z_])\d+(\.\d+)?", "#", re.sub(r"\s+", "", str(R.subst(c, pr)))) for c in spec.get("conditions") or []}


def similar_ideas(spec: dict, ideas: dict, min_jaccard: float = 0.6) -> list[dict]:
    """Ideas in the log whose rules mostly overlap this one (same universe, most conditions shared).
    Not a refusal: a variant is welcome, but it is recorded as one so the log shows what it builds on."""
    mine = _cond_set(spec)
    out = []
    for iid, d in ideas.items():
        sp = d.get("spec") or {}
        if not sp or iid == spec.get("id"):
            continue
        theirs = _cond_set(sp)
        if not mine or not theirs:
            continue
        j = len(mine & theirs) / len(mine | theirs)
        if j >= min_jaccard:
            out.append({"id": iid, "label": d.get("label"), "shared_rules": round(j, 2)})
    return sorted(out, key=lambda x: -x["shared_rules"])


def seed_backlog(ideas: dict) -> list[dict]:
    """Curated ideas (engine/research_seed*.json) not yet in the research log, in file order."""
    out, seen = [], set()
    for f in SEED_FILES:
        try:
            specs = json.loads(f.read_text())
        except Exception:
            continue
        for sp in specs:
            if sp.get("id") in ideas or sp.get("id") in seen or check_new(sp, ideas):
                continue
            seen.add(sp["id"])
            out.append(sp)
    return out


def own_queue(ideas: dict) -> list[dict]:
    """Own designs (engine/research_own.json) that are not in the research log yet, in file order."""
    try:
        specs = json.loads(OWN_FILE.read_text())
    except Exception:
        return []
    out, seen = [], set()
    for sp in specs if isinstance(specs, list) else []:
        if sp.get("id") in ideas or sp.get("id") in seen or check_new(sp, ideas):
            continue
        seen.add(sp["id"])
        out.append(sp)
    return out


# ----------------------------------------------------------------------------- testing
def search_spec(spec: dict, ind: dict, P: dict, split, log=print) -> dict | None:
    """Grid search on pre-split data only (same objective as the live strategies)."""
    from .calibrate import objective
    b = S.base_masks(ind, P)
    best, tried = None, []
    for params in R.combos(spec):
        plan = R.build_plan(spec, ind, P, b, params)
        tr = B.simulate(plan, ind, P, include_unfilled=True)
        if tr.empty:
            tried.append({"params": params, "train": {"trades": 0}, "obj": -1})
            continue
        st = B.stats(tr[tr["signal_date"] < split])
        o = objective(st)
        tried.append({"params": params, "train": {k: st.get(k) for k in ("trades", "win_rate", "avg_ret", "profit_factor")},
                      "obj": round(o, 4)})
        if best is None or o > best["objective"]:
            best = {"variant": params, "trades": tr, "objective": o, "plan": plan}
    if best is None:
        return None
    best["tried"] = tried
    log(f"  {spec['id']}: best train objective {best['objective']:.3f} with {best['variant']}")
    return best


# Dec 15, 2026: "redundant" meant the live strategies already find most of an idea's trades. But finding is not sending:
# the desk sends a trade only when the model grades it A+ (or needs it as a weekly top-up). The month-end leader dip
# in a paused bull market passed with 85% wins on unseen data and was called redundant at 77% overlap, while the model
# graded none of its signals A+ and held 72% of them below every bar (those won 86%). An overlapping idea whose
# signals the model mostly holds back is a candidate: on its own record it would upgrade trades the desk now
# discards, and the promotion check (the desk replay, win rate first) decides whether that helps.
UPGRADE = {"max_aplus_share": 0.25, "min_held_share": 0.50, "min_held_trades": 80, "min_held_win": 0.76}


def upgrades_held_back_trades(gp: dict | None, q: dict | None = None) -> bool:
    """True when today's model grades at most a quarter of the idea's unseen signals A+ and holds at least half of them
    below every bar, on 80+ trades that won 76%+ (the A+ win bar): the desk finds these trades but does not send them."""
    q = q or UPGRADE
    if not gp or "error" in gp:
        return False
    ap, hb = gp.get("aplus") or {}, gp.get("below_bars") or {}
    return ((ap.get("share") if ap.get("share") is not None else 1.0) <= q["max_aplus_share"]
            and (hb.get("share") or 0.0) >= q["min_held_share"] and (hb.get("trades") or 0) >= q["min_held_trades"]
            and (hb.get("win_rate") or 0.0) >= q["min_held_win"])


def grade_preview(tr: pd.DataFrame, P_live: dict, split) -> dict | None:
    """How an idea's unseen-period (2022-now) setups would grade with today's live model and bars: how many
    reach A+, how many fall in the weekly top-up band, and how each group did; plus calm vs stressed market
    days (A+ setups cluster in selloffs, so ideas that win in calm markets are what fills the weekly minimum).
    Approximate: the live model has no term of its own for a new strategy. The weekly recalibration fits it
    properly and decides."""
    pm = (P_live.get("models") or {}).get("_pooled")
    G = P_live.get("grading") or {}
    if not (pm and pm.get("kind") == "pooled") or not G.get("aplus_score"):
        return None
    o = tr[tr["signal_date"] >= pd.Timestamp(split)]
    if o.empty or any(c not in o for c in S.FEATURES):
        return None
    p_, e_, ep_ = M.predict_pooled(pm, o[S.FEATURES], ["__new__"] * len(o))
    o = o.assign(p=p_, score=M.score_pooled(p_, ep_))
    ap = (o["score"] >= float(G["aplus_score"])) & (o["p"] >= float(G["aplus_pwin"]))
    band = ~ap & (o["score"] >= float(G.get("topup_floor", float(G["aplus_score"]) - 8))) & (o["p"] >= float(G.get("topup_pwin", 0)))
    stress = pd.Series([LL.stressed({"vix_ratio": v, "spy_ret5": r}) for v, r in zip(o["vix_ratio"], o["spy_ret5"])], index=o.index)

    def grp(mask):
        f = o[mask & o["filled"] & o["ret"].notna()]
        return {"signals": int(mask.sum()), "share": round(float(mask.mean()), 4) if len(o) else 0.0, "trades": int(len(f)),
                "win_rate": round(float((f["ret"] > 0).mean()), 4) if len(f) else None,
                "avg_ret": round(float(f["ret"].mean()), 5) if len(f) else None}
    return {"aplus": grp(ap), "topup_band": grp(band), "below_bars": grp(~ap & ~band), "calm": grp(~stress),
            "stressed": grp(stress), "bars": {k: G.get(k) for k in ("aplus_score", "aplus_pwin", "topup_floor", "topup_pwin")},
            "tested_topup_win": G.get("oos_topup_win_rate"), "tested_aplus_win": G.get("oos_aplus_win_rate")}


SPECIALIST = {"train_n": 150, "oos_n": 100, "train_win": 0.62, "train_pf": 1.25, "oos_win": 0.66, "oos_pf": 1.30,
              "oos_avg": 0.0025}

# Graded candidates (Nov 12, 2026). The desk never sends an idea's raw signals: it sends only the ones that clear
# the A+ bar or the weekly top-up bar. An idea whose raw signals win often but with small gains can still be a
# strong source of setups once graded, so it is judged on exactly the setups the desk would send, graded by the
# live model it was never fit on. The bars: at least as good as the live weekly top-ups (the weakest grade the
# desk sends) with the same profit bars the top-up rule itself must clear, in both halves of 2022-now, and on
# 2008-2021 too; its raw rules must still not be broken (2008-2021 win rate, 2022-now profit factor, no decay).
GRADED = {"oos_n": 150, "min_win": 0.66, "pf": 1.25, "avg": 0.004, "half_n": 50, "half_slack": 0.03,
          "train_n": 150, "train_win": 0.64}
GRADED_RAW = ("train_win", "oos_pf", "oos_decay")


def _grp_stats(f: pd.DataFrame) -> dict:
    if not len(f):
        return {"trades": 0, "win_rate": None, "avg_ret": None, "profit_factor": None}
    w = f["ret"] > 0
    gl = -f.loc[~w, "ret"].sum()
    return {"trades": int(len(f)), "win_rate": round(float(w.mean()), 4), "avg_ret": round(float(f["ret"].mean()), 5),
            "profit_factor": round(float(f.loc[w, "ret"].sum() / gl), 3) if gl > 0 else None}


def graded_bars(G: dict) -> tuple[float, float, str]:
    """The lowest bar the desk sends at: the weekly top-up bar when top-ups are on, else the A+ bar."""
    if G.get("topup_floor") is not None and G.get("topup_ok", True) is not False and G.get("topup_mode") != "off":
        return float(G["topup_floor"]), float(G.get("topup_pwin") or 0), "topup"
    return float(G["aplus_score"]), float(G["aplus_pwin"]), "aplus"


def graded_check(tr: pd.DataFrame, P_live: dict, split, raw_checks: list, cal_end="2024-01-01") -> dict | None:
    """Judges an idea on the setups the desk would send from it: every signal scored by the live pooled model
    (which never saw this idea, so 2008-2021 is a fair test too) and kept only where it clears the lowest bar
    the desk sends at. Returns the checks, the per-period results and the results by market condition."""
    pm = (P_live.get("models") or {}).get("_pooled")
    G = P_live.get("grading") or {}
    if not (pm and pm.get("kind") == "pooled") or not G.get("aplus_score") or any(c not in tr for c in S.FEATURES):
        return None
    floor, tpw, kind = graded_bars(G)
    p_, e_, ep_ = M.predict_pooled(pm, tr[S.FEATURES], ["__new__"] * len(tr))
    t = tr.assign(p=p_, score=M.score_pooled(p_, ep_))
    sent_sig = t[(t["score"] >= floor) & (t["p"] >= tpw)]
    sent = sent_sig[sent_sig["filled"] & sent_sig["ret"].notna()]
    split, ce = pd.Timestamp(split), pd.Timestamp(cal_end)
    per = {"train": _grp_stats(sent[sent["signal_date"] < split]), "oos": _grp_stats(sent[sent["signal_date"] >= split]),
           "early": _grp_stats(sent[(sent["signal_date"] >= split) & (sent["signal_date"] < ce)]),
           "late": _grp_stats(sent[sent["signal_date"] >= ce])}
    ref = G.get("oos_topup_win_rate") if kind == "topup" else G.get("oos_aplus_win_rate")
    need = max(GRADED["min_win"], float(ref or 0))
    o, tn, e, l_ = per["oos"], per["train"], per["early"], per["late"]
    half_need = need - GRADED["half_slack"]
    checks = [
        {"key": "g_oos_n", "label": "Setups the desk would send, 2022-now", "value": o["trades"],
         "need": f">= {GRADED['oos_n']}", "ok": o["trades"] >= GRADED["oos_n"]},
        {"key": "g_oos_win", "label": "Their win rate 2022-now", "value": o["win_rate"],
         "need": f">= {100 * need:.1f}% (the live {'weekly top-ups' if kind == 'topup' else 'A+ setups'}' tested win rate)",
         "ok": (o["win_rate"] or 0) >= need},
        {"key": "g_oos_pf", "label": "Their profit factor 2022-now", "value": o["profit_factor"], "need": f">= {GRADED['pf']:.2f}",
         "ok": (o["profit_factor"] or 0) >= GRADED["pf"]},
        {"key": "g_oos_avg", "label": "Their average trade 2022-now", "value": o["avg_ret"], "need": f">= +{100 * GRADED['avg']:.2f}%",
         "ok": (o["avg_ret"] or 0) >= GRADED["avg"]},
        {"key": "g_halves", "label": "Their win rate in 2022-23 and in 2024-now", "value": [e["win_rate"], l_["win_rate"]],
         "need": f">= {100 * half_need:.1f}% in both, with a gain",
         "ok": all(x["trades"] >= GRADED["half_n"] and (x["win_rate"] or 0) >= half_need and (x["avg_ret"] or 0) > 0 for x in (e, l_))},
        {"key": "g_train", "label": "Same grading on 2008-2021", "value": tn["win_rate"],
         "need": f">= {100 * GRADED['train_win']:.0f}% of {GRADED['train_n']}+, with a gain",
         "ok": tn["trades"] >= GRADED["train_n"] and (tn["win_rate"] or 0) >= GRADED["train_win"] and (tn["avg_ret"] or 0) > 0},
    ] + [c for c in raw_checks if c["key"] in GRADED_RAW]
    o_sig = sent_sig[sent_sig["signal_date"] >= split]
    weeks = max(1.0, (tr["signal_date"].max() - split).days / 7.0)
    cond = S.condition_series(sent).values if len(sent) else []
    bc = {}
    if len(sent):
        s2 = sent.assign(condition=cond)
        for c_, g in s2[s2["signal_date"] >= split].groupby("condition"):
            bc[c_] = _grp_stats(g)
    return {"ok": all(c["ok"] for c in checks), "checks": checks, "bars": {"score": floor, "pwin": tpw, "kind": kind},
            "need_win": round(need, 4), "periods": per, "by_condition": bc,
            "per_week": round(len(o_sig) / weeks, 2), "share_of_signals": round(len(o_sig) / max(1, int((t["signal_date"] >= split).sum())), 4)}


def graded_sentence(gc: dict, raw_oos: dict) -> str:
    o, e, l_, tn = (gc["periods"][k] for k in ("oos", "early", "late", "train"))
    b = gc["bars"]
    return (f"Candidate on the setups the desk would send: graded by the live model (score {b['score']:.0f}+, model win "
            f"{100 * b['pwin']:.0f}%+), {o['trades']} of its 2022-now setups qualify and {100 * o['win_rate']:.1f}% won "
            f"(profit factor {o['profit_factor']:.2f}, average {100 * o['avg_ret']:+.2f}%): {100 * e['win_rate']:.0f}% in 2022-23, "
            f"{100 * l_['win_rate']:.0f}% in 2024-now, and {100 * tn['win_rate']:.0f}% of {tn['trades']} on 2008-2021, which the "
            f"model never saw. Its raw signals win {100 * (raw_oos.get('win_rate') or 0):.1f}% with small gains (profit factor "
            f"{raw_oos.get('profit_factor') or 0:.2f}), and the desk never sends those: only the graded ones, about "
            f"{gc['per_week']:.1f} a week. The daily promotion check replays the desk with it and puts it live only if the "
            "A+ and top-up win rates hold and the account grows faster; Saturday's recalibration re-checks it.")


def condition_breakdown(tr: pd.DataFrame, split) -> dict:
    """The idea's results in each market condition, 2008-2021 and 2022-now."""
    split = pd.Timestamp(split)
    t = tr.assign(condition=S.condition_series(tr).values)
    f = t[t["filled"] & t["ret"].notna()]
    out = {}
    for cond, g in f.groupby("condition"):
        out[cond] = {"train": _compact(B.stats(g[g["signal_date"] < split])), "oos": _compact(B.stats(g[g["signal_date"] >= split]))}
    return out


def specialist_conditions(bc: dict) -> list[str]:
    """Market conditions where the idea clears specialist bars in both periods (enough trades, win rate,
    profit factor, and a real average trade on 2022-now)."""
    q = SPECIALIST
    ok = []
    for cond, d in bc.items():
        tr_, oo = d.get("train") or {}, d.get("oos") or {}
        if ((tr_.get("trades") or 0) >= q["train_n"] and (oo.get("trades") or 0) >= q["oos_n"]
                and (tr_.get("win_rate") or 0) >= q["train_win"] and (tr_.get("profit_factor") or 0) >= q["train_pf"]
                and (oo.get("win_rate") or 0) >= q["oos_win"] and (oo.get("profit_factor") or 0) >= q["oos_pf"]
                and (oo.get("avg_ret") or 0) >= q["oos_avg"]):
            ok.append(cond)
    return [c for c in S.CONDITIONS if c in ok]


def preview_sentence(gp: dict | None) -> str:
    if not gp:
        return ""
    a, t, c = gp["aplus"], gp["topup_band"], gp["calm"]

    def w(x):
        return f"won {100 * x['win_rate']:.0f}%" if x.get("win_rate") is not None else "none filled"
    return (f" Graded with today's model: {100 * a['share']:.0f}% of its 2022-now signals reach A+ ({w(a)}), "
            f"{100 * t['share']:.0f}% fall in the weekly top-up band ({w(t)}); on calm-market days its setups {w(c)}.")


def condition_sentence(bc: dict | None) -> str:
    if not bc:
        return ""
    bits = []
    for c in S.CONDITIONS:
        o = (bc.get(c) or {}).get("oos") or {}
        if (o.get("trades") or 0) >= 30:
            bits.append(f"{S.CONDITION_LABEL[c].lower()} {100 * o['win_rate']:.0f}% ({o['trades']})")
    return (" By market condition, 2022-now: " + ", ".join(bits) + ".") if bits else ""


def payoff_profile(tr: pd.DataFrame, split) -> dict:
    """What the winners make against what the losers cost, 2008-2021 and 2022-now, and (for an idea built with
    reward >= risk) how it stands in that lane. `planned_rr` is the distance to the target over the distance to the
    planned stop at entry; `breakeven_win` the win rate at which average win and average loss cancel out."""
    split = pd.Timestamp(split)

    def one(g):
        g = g[g["filled"] & g["ret"].notna()]
        if len(g) == 0:
            return {"trades": 0}
        w, l = g.loc[g["ret"] > 0, "ret"], g.loc[g["ret"] <= 0, "ret"]
        aw, al = (float(w.mean()) if len(w) else 0.0), (float(l.mean()) if len(l) else 0.0)
        s0 = g["stop0"] if "stop0" in g.columns else g["stop"]
        risk = g["fill"] - s0
        rr = ((g["target"] - g["fill"]) / risk).where(risk > 0)
        be = abs(al) / (aw + abs(al)) if (aw + abs(al)) > 0 else None
        win = len(w) / len(g)
        gl = float(-l.sum())
        return {"trades": int(len(g)), "win_rate": round(win, 4), "avg_win": round(aw, 4), "avg_loss": round(al, 4),
                "payoff": round(aw / abs(al), 2) if al < 0 else None,
                "planned_rr": round(float(rr.median()), 2) if rr.notna().any() else None,
                "breakeven_win": round(be, 4) if be is not None else None,
                "cushion": round(win - be, 4) if be is not None else None,
                "avg_ret": round(float(g["ret"].mean()), 5),
                "profit_factor": round(float(w.sum()) / gl, 3) if gl > 0 else None,
                "days": int(g["signal_date"].nunique()),
                "day_win": round(float((g["ret"] > 0).groupby(g["signal_date"]).mean().mean()), 4),
                "stopped_out": round(float((g["reason"] == "stop").mean()), 4)}
    a, b = one(tr[tr["signal_date"] < split]), one(tr[tr["signal_date"] >= split])
    out = {"train": a, "oos": b, "even": False, "lane": None}
    if not b.get("trades"):
        return out
    out["sentence"] = (f" Reward against risk, 2022-now: wins average {100 * b['avg_win']:+.2f}% and losses {100 * b['avg_loss']:+.2f}%"
                       + (f" (payoff {b['payoff']:.2f}; it needs {100 * b['breakeven_win']:.0f}% wins to break even and won "
                          f"{100 * b['win_rate']:.0f}%)" if b.get("payoff") is not None and b.get("breakeven_win") is not None else "")
                       + (f"; the plan risks 1 to make {b['planned_rr']:.2f}." if b.get("planned_rr") is not None else "."))
    pers = [x for x in (a, b) if x.get("trades")]
    out["even"] = bool(pers) and all((x.get("planned_rr") or 0) >= EVEN["plan_rr"] for x in pers)
    if out["even"]:
        both = (len(pers) == 2 and b["trades"] >= EVEN["oos_trades"] and b["days"] >= EVEN["oos_days"]
                and a["days"] >= EVEN["train_days"])
        pay = all((x.get("payoff") or 0) >= EVEN["payoff"] for x in pers)
        wins = min(min(x["win_rate"], x["day_win"]) for x in pers)  # by trade and with every signal day counting once
        if both and pay and wins >= EVEN["aplus_win"]:
            out["lane"] = "aplus"
        elif both and pay and wins >= EVEN["cand_win"] and all(x["avg_ret"] >= EVEN["cand_avg"] for x in pers) \
                and all((x.get("profit_factor") or 0) >= EVEN["cand_pf"] for x in pers):
            out["lane"] = "candidate"
        else:
            out["lane"] = "no"
        said = {"aplus": f"A+ quality for a setup of this kind ({100 * EVEN['aplus_win']:.0f}%+ wins in both periods with wins at least as large as losses)",
                "candidate": f"a candidate of this kind ({100 * EVEN['cand_win']:.0f}%+ wins in both periods, wins at least as large as losses, a real average trade)",
                "no": (f"not there yet: this kind needs {100 * EVEN['cand_win']:.0f}%+ wins in both periods with wins at least as large "
                       f"as losses ({100 * EVEN['aplus_win']:.0f}%+ for A+ quality), by trade and by signal day, on {EVEN['oos_trades']}+ "
                       f"trades and {EVEN['oos_days']}+ signal days of unseen data ({EVEN['train_days']}+ days in 2008-2021)")}[out["lane"]]
        out["sentence"] += (f" Built with a reward at least as large as its risk: it won {100 * a.get('win_rate', 0):.1f}% in 2008-2021 and "
                            f"{100 * b['win_rate']:.1f}% in 2022-now ({a.get('days', 0)} and {b['days']} signal days; with every day "
                            f"counting once {100 * a.get('day_win', 0):.1f}% and {100 * b['day_win']:.1f}%); {said}.")
    return out


def payoff_track() -> dict:
    """The standing daily task of the research runs (printed by `research next`): one new idea a day built with a
    reward at least as large as its risk, and what the desk already knows about that trade-off."""
    return {
        "every_day": ("At least one of the new ideas you design today must be built with a reward at least as large as its "
                      "risk: the target at least as far from the entry as the stop (for example stop 2 ATR and target 2 ATR "
                      "or more, or a stop under the setup's low and a target a multiple of that distance), with exit \"none\" "
                      "or an exit that does not cut the winners short. Use the family \"Reward at least the risk\"."),
        "how_it_is_judged": (f"In its own lane, in the test's \"payoff\" block: with reward >= risk the break-even is 50% wins, so "
                             f"{100 * EVEN['aplus_win']:.0f}%+ wins in both periods (2008-2021 and 2022-now) with wins at least as "
                             f"large as losses is A+ quality, and {100 * EVEN['cand_win']:.0f}%+ a candidate. Report the lane's "
                             "result in the journal whatever the main verdict says."),
        "what_the_desk_knows": [
            "The A+ setups won 81% on 2022-now data, but wins averaged +2.8% and losses -4.9% (payoff 0.58, break-even at 63% wins). The win rate comes largely from near targets and far stops.",
            "The same A+ signals with a 2 ATR stop and a 2 ATR target and no early exit won 60% (2008-2021) and 65% (2022-now) for about the same money; with a 1 ATR stop they lost a third of the profit (tight stops get hit 40%+ of the time); at 1:2 they won about 50%.",
            "Only the highest-confidence setups (model win estimate 80%+, panic lows in market selloffs) kept high win rates at reward = risk: 70% in 2008-2021 and 85% in 2022-now.",
            "Rules alone, first batch (Nov 17, 2026): panic-low designs at reward = risk won 56-63% (payoff 1.1-1.2, average +1.0 to +1.7%); general oversold dips 53-57%; a classic 1:2 pullback-and-reclaim in leaders 38-42% with almost no edge; buying 1 ATR lower with a 1:1.5 plan 48-50%.",
            "Setups whose planned reward:risk is higher have paid more per trade in both periods, at similar win rates.",
            "Scale-out (Nov 18, 2026): selling half at +1 ATR, stop to breakeven, rest to +3 or +4 ATR raises the planned reward:risk to 1.25-1.4, but the realized payoff stays 0.65-0.85 at 70-74% wins: the partial profit shrinks the average win. Planned reward:risk is not realized reward:risk; judge the payoff block.",
            "Account replay, 7 slots (Nov 18, 2026): a 1:1 exit on the A+ signals in ordinary markets grew slightly faster (9.7% vs 7.5% a year 2008-2021, 29.7% vs 28.4% 2022-now) with much deeper drawdowns (-28% vs -17%, -15% vs -9%) and 61% wins instead of 77-84%; 1:1 in crash weeks only added 1.5 points with a deeper 2008-2021 drawdown. New exits on the same signals are not the answer: new entries with a larger edge are.",
            "Rule search over 2.1 million stock-days with a 1:1.5 bracket (rules chosen on 2008-2016, checked on 2017-2021): the best ordinary-market rules won 56-60% on those years and 48-56% on 2022-now. A gradient-boosted model's top 5% won 58% on 2022-now (wins 1.3x losses, +1.4% a trade). Stock-level inputs add little; market state dominates. Grinding bear markets (2022) fail at reward >= risk even when crash weeks work.",
        ],
        "look_for": ("new entries with a larger edge, where price travels 2 ATR up before 2 ATR down far more often than "
                     "not: panic lows and forced selling, capitulation followed by a strong close, the turn of the month, events "
                     "(an earnings gap that holds its first day, index additions), cross-asset triggers (bond or dollar moves), and "
                     "filters that raise the win rate at reward = risk. A tighter stop, a new exit or a scale-out on an existing "
                     "idea is not a new idea."),
    }


def design_lesson(latest: dict) -> dict | None:
    """Dec 18, 2026: of 91 ideas that reached candidate by then, 9 went live, 7 of them on their first day; the rest
    waited because their setups were never sent in the desk replay (too few, or graded below the bars) or they
    missed one check of the own-record A+ route. Read from the research log every day, so the designs aim at what
    actually goes live."""
    cands = [r for r in latest.values() if r.get("verdict") == "candidate"]
    ar = [r for r in latest.values() if isinstance(r.get("aplus_route"), dict) and "error" not in r["aplus_route"]]
    one = sorted((r for r in ar if r["aplus_route"].get("n_missed") == 1 and r.get("verdict") in ("candidate", "watch", "redundant")),
                 key=lambda r: str(r.get("tested_at")), reverse=True)
    one_ = [{"id": r.get("idea_id"), "label": r.get("label"), "missed": r["aplus_route"]["missed"][0].get("label"),
             "value": r["aplus_route"]["missed"][0].get("value"), "need": r["aplus_route"]["missed"][0].get("need")} for r in one[:8]]
    s = (f"{len(cands)} ideas have passed research as candidates; few go live (9 of 91 by Dec 18, 2026, 7 of them on their "
         "first day), mostly because the desk replay sends too few of their setups "
         "(60+ on 30+ signal days needed) or they miss one check of the A+-on-its-own-record route, which every strategy "
         "promoted since Dec 15, 2026 went live through. Design for that route: 75%+ win rate by trade and by signal day in "
         "both periods in the market conditions it trades, 300+ trades and 40+ signal days in 2022-now, 80+ signal days in "
         "2008-2021, no year with 5+ signal days under 60%, and aim it at conditions where the desk has few A+ strategies "
         "(Strategy lab coverage). Check the by-signal-day win rate and the weakest year before testing: they are the checks "
         "candidates miss most.")
    if one_:
        s += " One check away right now: " + "; ".join(f"{x['label']} ({str(x['missed']).lower()})" for x in one_[:4]) + "."
    return {"sentence": s, "one_check_from_aplus": one_}


def research_focus(state_dir) -> dict | None:
    """What the desk needs most from new strategies right now, from the live grades and their records."""
    try:
        st = load_state(state_dir)
    except Exception:
        return None
    pd_ = st.get("params_doc") or {}
    G = (pd_.get("params") or pd_).get("grading") or {}
    mn = int((st.get("settings") or {}).get("min_setups_week", 5))
    pc_ = (pd_.get("params") or pd_).get("conditions") or {}
    calm_share = (pc_.get("share_of_days") or {}).get("bull_calm")
    calm_hint = ("rules-based long setups that win in calm bull markets"
                 + (f" ({100 * float(calm_share):.0f}% of trading days since 2008, the condition where the live strategies are weakest and A+ setups are rare)" if calm_share else "")
                 + " and still win 66%+ there with a real average trade: for example pullbacks in strong uptrends, relative-strength "
                 "leaders resting on support, quiet-market ETF mean reversion, continuation after strong earnings. The test reports "
                 "every idea per market condition (by_condition): an all-weather idea that holds up in every condition is the "
                 "best find (it trades in any market), and an idea that only works in some conditions can still qualify as a "
                 "specialist for them (market_conditions), so an idea that wins in calm bull markets but not in selloffs still counts")
    if G.get("aplus_watch"):
        return {"grade": "aplus", "why": (G["aplus_watch"] or {}).get("note", "A+ setups trail their test."),
                "look_for": "high-win-rate ideas for market selloffs and sharp dips (where A+ setups come from) that would "
                            "raise the A+ set's win rate"}
    if G.get("topup_ok") is False or G.get("topup_mode") in ("tight", "off"):
        return {"grade": "topup", "why": "the weekly top-ups are the weak grade right now (their own record or test fell "
                                         "below the bar)", "look_for": calm_hint}
    cov, ap = G.get("oos_weeks_at_min"), G.get("oos_weeks_at_min_aplus_only")
    if cov is not None and float(cov) < 0.6:
        return {"grade": "topup", "why": (f"only {100 * float(cov):.0f}% of weeks reach the {mn}-setup minimum with setups "
                                          f"that clear the bars (A+ alone {100 * float(ap or 0):.0f}%)"), "look_for": calm_hint}
    # Never without a focus: the desk always has a gap to close. Point at the live weekly shortfall first, then at
    # the market condition where A+ setups are scarcest compared with how often it occurs.
    live = live_week_gap(st, mn)
    gap = condition_gap(pc_)
    why = []
    if live.get("this_week", 0) < live.get("pace", 0):
        why.append(f"this week has sent {live['this_week']} of the {live['pace']} setups its pace needs by tonight")
    if live.get("short_weeks"):
        why.append(f"{live['short_weeks']} of the last {live['weeks']} weeks sent fewer than {mn} setups")
    if gap:
        why.append(f"A+ setups are scarcest in {S.CONDITION_PLURAL[gap['condition']]}: {100 * gap['share_days']:.0f}% of "
                   f"2022-now trading days but {100 * gap['share_aplus']:.0f}% of A+ setups")
    look = (calm_hint if (not gap or gap["condition"] == "bull_calm") else
            f"high-win-rate setups for {S.CONDITION_PLURAL[gap['condition']]}, ideally all-weather")
    return {"grade": "aplus" if gap else "topup",
            "why": "; ".join(why) or "the weekly minimum depends on top-ups in quiet weeks",
            "look_for": look + ". Prefer a new trigger (support holding, gap reversal, quiet pullback, relative strength) "
                               "over another oversold filter: the oversold family is mostly redundant with the live book.",
            "live": live, "condition_gap": gap}


# ----------------------------------------------------------------------------- today's market condition (Nov 22, 2026)
# The owner's standing order: every day hunt for strategies that hold up in ANY market condition and for the ones that
# work best in the condition the market is in TODAY. So every research run knows today's condition (from the newest
# bars when it has them, otherwise from the newest scan), every test says how the idea did in it, and the day's plan
# names both targets.
TODAY_FIT = {"train_n": 40, "oos_n": 25, "win": 0.70, "pf": 1.2}   # "works in today's condition": both periods


def _condition_from_frame(mk: pd.DataFrame, source: str) -> dict | None:
    cs = S.condition_series(mk).dropna()
    if not len(cs):
        return None
    c = str(cs.iloc[-1])
    run = int((cs[::-1] != c).values.argmax()) if (cs != c).any() else len(cs)
    last = mk.iloc[-1]
    return {"condition": c, "label": S.CONDITION_LABEL.get(c, c), "plural": S.CONDITION_PLURAL.get(c, c),
            "asof": str(cs.index[-1].date()), "days": run, "source": source,
            "market": {"spy_vs_200d_pct": round(100 * float(last.get("spy_dist200")), 1) if pd.notna(last.get("spy_dist200")) else None,
                       "spy_5d_pct": round(100 * float(last.get("spy_ret5")), 1) if pd.notna(last.get("spy_ret5")) else None,
                       "vix_vs_20d": round(float(last.get("vix_ratio")), 2) if pd.notna(last.get("vix_ratio")) else None}}


def _daily_market(data_dir) -> pd.DataFrame | None:
    """SPY's trend, its 5-day move and the VIX against its 20-day average from the daily price file: the file every
    scan reads, refreshed each session. (The long history a test runs on is rebuilt weekly, so its last bar can be
    days old: on Nov 22, 2026 it ended Nov 16, in a bull-market pullback, when the market had been in a bear-market
    selloff since Nov 19. Today's condition never comes from there when the daily file is at hand.)"""
    c = D.load_daily(data_dir)["close"]
    if "SPY" not in c.columns:
        return None
    spy = c["SPY"].dropna()
    mk = pd.DataFrame(index=spy.index)
    sma = spy.rolling(200, min_periods=150).mean()
    mk["spy_above200"] = (spy > sma).astype(float).where(sma.notna())
    mk["spy_dist200"] = spy / sma - 1
    mk["spy_ret5"] = spy / spy.shift(5) - 1
    vix = c["^VIX"].reindex(spy.index).ffill() if "^VIX" in c.columns else pd.Series(np.nan, index=spy.index)
    mk["vix_ratio"] = vix / vix.rolling(20, min_periods=10).mean()
    return mk


def market_now(state_dir=None, ind: dict | None = None, data_dir=None, now=None) -> dict | None:
    """Today's market condition: {"condition", "label", "plural", "asof", "days" (sessions in a row), "source"}.
    Every source at hand is read and the one with the newest bar wins: the daily price file, the newest scan on the
    dashboard, the test's own history."""
    found = []
    try:
        if data_dir:
            mk = _daily_market(data_dir)
            if mk is not None:
                found.append(_condition_from_frame(mk, "daily prices"))
    except Exception:
        pass
    try:
        if ind is not None and ind.get("market") is not None:
            found.append(_condition_from_frame(ind["market"], "test history"))
    except Exception:
        pass
    sc = _scan_condition(state_dir)
    if sc:
        found.append(sc)
    found = [f for f in found if f]
    if not found:
        return None
    order = {"daily prices": 0, "newest scan": 1, "test history": 2}
    best = sorted(found, key=lambda f: (str(f.get("asof")), -order.get(f["source"], 9)))[-1]
    if best["source"] != "newest scan" and sc and sc.get("market") and str(sc.get("asof")) == str(best.get("asof")):
        best = {**best, "market": {**(sc.get("market") or {}), **{k: v for k, v in (best.get("market") or {}).items() if v is not None}}}
    stale = [f"{f['source']} ends {f['asof']} ({f['label'].lower()})" for f in found
             if f is not best and str(f.get("asof")) < str(best.get("asof")) and f["condition"] != best["condition"]]
    if stale:
        best = {**best, "older_sources_disagree": stale}
    try:   # the condition must describe the latest finished session: say so loudly when it does not
        last = cal.last_completed_session(now)
        behind = cal.trading_days_between(dt.date.fromisoformat(str(best["asof"])[:10]), last)
        if behind > 0:
            best = {**best, "sessions_behind": int(behind),
                    "warning": (f"Today's market condition is from {best['asof']}, {behind} session{'s' if behind != 1 else ''} "
                                f"behind the latest finished session ({last}): the daily price file was not refreshed. "
                                "Add this line to ISSUES.")}
    except Exception:
        pass
    return best


def _scan_condition(state_dir) -> dict | None:
    try:
        st = load_state(state_dir) if state_dir else {}
    except Exception:
        st = {}
    by_day = {}
    for v in (st.get("scans") or {}).values():
        d = v.get("doc") or {}
        c = (d.get("market") or {}).get("condition")
        day = (d.get("data") or {}).get("last_bar")
        if c and day and d.get("status") in ("ok", "ok_with_warnings"):
            key = (str(day), str(d.get("started_at") or ""))
            if str(day) not in by_day or key > by_day[str(day)][0]:
                by_day[str(day)] = (key, c, d.get("market") or {})
    if not by_day:
        return None
    days = sorted(by_day)
    c = by_day[days[-1]][1]
    run = 0
    for dy in reversed(days):
        if by_day[dy][1] != c:
            break
        run += 1
    m = by_day[days[-1]][2]
    return {"condition": c, "label": S.CONDITION_LABEL.get(c, c), "plural": S.CONDITION_PLURAL.get(c, c), "asof": days[-1],
            "days": run, "days_at_least": run == len(days), "source": "newest scan",
            "market": {k: m.get(k) for k in ("label", "spy_vs_200d_pct", "spy_5d_pct", "vix", "vix_vs_20d", "breadth_above_50d_pct")}}


def today_fit(bc: dict | None, aw: dict | None, cond: str | None) -> dict:
    """How an idea stands on the desk's two daily priorities: holding up in every market condition, and working in
    today's. priority: 1 = all-weather (it works today too), 2 = works in today's condition, 3 = neither."""
    d = ((bc or {}).get(cond) or {}) if cond else {}
    tr_, oo = d.get("train") or {}, d.get("oos") or {}
    q = TODAY_FIT
    enough = (tr_.get("trades") or 0) >= q["train_n"] and (oo.get("trades") or 0) >= q["oos_n"]
    fits = bool(enough and min(tr_.get("win_rate") or 0, oo.get("win_rate") or 0) >= q["win"]
                and min(tr_.get("profit_factor") or 0, oo.get("profit_factor") or 0) >= q["pf"])
    allw = bool((aw or {}).get("all_weather"))
    out = {"condition": cond, "train": tr_ or None, "oos": oo or None, "enough_trades": bool(enough), "fits_today": fits,
           "all_weather": allw, "priority": 1 if allw else (2 if fits else 3)}
    if cond:
        def per(x, name):
            if not x.get("trades"):
                return f"{name} no trades"
            return (f"{name} won {100 * (x.get('win_rate') or 0):.0f}% of {x['trades']}"
                    + (f" (profit factor {x['profit_factor']})" if x.get("profit_factor") is not None else ""))
        out["sentence"] = (f" In today's market condition ({S.CONDITION_LABEL.get(cond, cond).lower()}): {per(tr_, '2008-2021')}, "
                           f"{per(oo, '2022-now')}"
                           + ("; it works here." if fits else ("; too few trades here to judge." if not enough else "; not strong enough here."))
                           )
    return out


def spec_aim(spec: dict | None) -> str | None:
    """Which of the two daily targets an idea was built for: its "aim" field ("today" or "all_weather"), or, for
    ideas written before the field existed, "today" when the rule is tied to market conditions."""
    sp_ = spec or {}
    a = str(sp_.get("aim") or "").lower().replace("-", "_")
    if a in ("today", "all_weather"):
        return a
    return "today" if sp_.get("market_conditions") else None


def own_design_aim(latest: dict, ideas: dict, cond: str) -> dict:
    """The desk designs its own strategy every day, and both targets must keep getting one: today's own design aims
    at the target the last one did not."""
    own = []
    for iid, idea in (ideas or {}).items():
        sp_ = (idea or {}).get("spec") or {}
        if "own design" in str((sp_.get("source") or {}).get("title") or "").lower():
            own.append((str((latest.get(iid) or {}).get("tested_at") or ""), iid, spec_aim(sp_)))
    own.sort()
    last = own[-1] if own else None
    aim = "all_weather" if (last and last[2] == "today") else "today"
    lab = S.CONDITION_LABEL.get(cond, cond).lower()
    return {"aim": aim, "last_own_design": last[1] if last else None, "last_aim": last[2] if last else None,
            "do": (f"Today's own design aims at {'every market condition (all-weather: no market filter, and the rule must hold in each condition in both periods)' if aim == 'all_weather' else 'today' + chr(39) + 's market condition (' + lab + ')'}"
                   f"{', because the last one (' + last[1] + ') was built for ' + ('one market condition' if last[2] == 'today' else 'every condition or had no stated aim') if last else ''}. "
                   "Put \"aim\": \"" + aim + "\" in its spec. If the day allows a second own design, build it for the other target.")}


def today_plan(st: dict, now_: dict | None, latest: dict, ideas: dict) -> dict | None:
    """The day's two targets, with what the desk already has for each: the live strategies' record in today's
    condition, and the tested ideas that came closest (so the next variant starts from them, not from nothing)."""
    if not now_:
        return None
    c = now_["condition"]
    pd_ = st.get("params_doc") or {}
    P = pd_.get("params") or pd_
    pc = P.get("conditions") or {}
    live = {n for n, v in (P.get("strategies") or {}).items() if v.get("enabled", True)}
    rows = []
    for n, tb in (pc.get("table") or {}).items():
        if n not in live:
            continue
        tr_, oo = (tb.get(c) or {}).get("train") or {}, (tb.get(c) or {}).get("oos") or {}
        if (oo.get("trades") or 0) >= 20:
            rows.append({"strategy": n, "label": S.meta(n, P)["label"], "oos_win": oo.get("win_rate"), "oos_trades": oo.get("trades"),
                         "oos_pf": oo.get("profit_factor"), "train_win": tr_.get("win_rate"),
                         "all_weather": bool(((pc.get("all_weather") or {}).get(n) or {}).get("all_weather"))})
    rows.sort(key=lambda r: -(r["oos_win"] or 0))
    ap = (pc.get("aplus") or {}).get(c) or {}
    close_today, close_all = [], []
    for iid, r in latest.items():
        if iid in live or iid not in ideas:
            continue
        tf = today_fit(r.get("by_condition"), r.get("all_weather"), c)
        row = {"id": iid, "label": r.get("label"), "verdict": r.get("verdict"),
               "today_train_win": (tf["train"] or {}).get("win_rate"), "today_oos_win": (tf["oos"] or {}).get("win_rate"),
               "today_oos_trades": (tf["oos"] or {}).get("trades"), "planned_rr": ((r.get("payoff") or {}).get("oos") or {}).get("planned_rr")}
        if tf["all_weather"]:
            close_all.append({**row, "oos_win": (r.get("oos") or {}).get("win_rate")})
        if tf["enough_trades"]:
            close_today.append({**row, "_k": min(row["today_train_win"] or 0, row["today_oos_win"] or 0), "fits_today": tf["fits_today"]})
    close_today.sort(key=lambda r: -r["_k"])
    for r in close_today:
        r.pop("_k", None)
    aw_live = [r["label"] for r in rows if r["all_weather"]]
    lab = now_["label"].lower()
    own = own_design_aim(latest, ideas, c)
    return {
        "own_design_today": own,
        "condition": c, "label": now_["label"], "asof": now_.get("asof"), "sessions_in_a_row": now_.get("days"),
        "market": now_.get("market"), "source": now_.get("source"),
        "aplus_here_2022_now": {"win_rate": ap.get("win_rate"), "trades": ap.get("trades"), "profit_factor": ap.get("profit_factor")},
        "live_strongest_here": rows[:4], "live_weakest_here": rows[-3:][::-1] if len(rows) > 4 else [],
        "live_all_weather": aw_live,
        "ideas_closest_for_today": close_today[:6], "ideas_all_weather_not_live": close_all[:6],
        "every_day": (f"Today's market condition is: {lab}. Of the ideas you test today, at least one must be built for this "
                      f"condition (a setup that should win in {now_['plural']}), and at least one must aim to be all-weather "
                      "(the same rule holding up in every market condition, both periods). Your own design serves one of the two: "
                      "run the `states` scan on a base trade and read the buckets for today's condition first. Every test's result "
                      "has a \"today\" block: say in the journal how each idea did in today's condition and whether it is "
                      "all-weather. Win rate comes first, then profit; between two versions that test alike, keep the one whose "
                      "target is at least as far as its stop (reward at least the risk)."),
        "how_ideas_are_ranked": ("1 = all-weather (works in every condition, today's included); 2 = works in today's condition "
                                 f"({100 * TODAY_FIT['win']:.0f}%+ wins and profit factor {TODAY_FIT['pf']}+ there in both periods); "
                                 "3 = neither. The promotion check takes candidates in that order."),
    }


def live_week_gap(st: dict, mn: int, weeks: int = 4) -> dict:
    """How many setups each recent week actually sent (A+ setups and weekly top-ups, by signal week)."""
    import datetime as _dt
    sent = {}
    for v in (st.get("alerts") or {}).values():
        d = v.get("doc") or {}
        if d.get("type") != "entry" or not d.get("signal_date"):
            continue
        try:
            day = _dt.date.fromisoformat(str(d["signal_date"])[:10])
        except ValueError:
            continue
        wk = day - _dt.timedelta(days=day.weekday())
        sent[wk] = sent.get(wk, 0) + 1
    today = _dt.date.today()
    this = today - _dt.timedelta(days=today.weekday())
    past = [this - _dt.timedelta(weeks=i) for i in range(1, weeks + 1)]
    short = sum(1 for w in past if sent.get(w, 0) < mn and w >= min(sent or {this: 0}))
    pace = min(mn, today.weekday() + 1) if today.weekday() < 5 else mn
    return {"weeks": weeks, "short_weeks": short, "this_week": sent.get(this, 0), "pace": pace,
            "by_week": {str(w): sent.get(w, 0) for w in [this] + past}}


def condition_gap(pc: dict) -> dict | None:
    """The market condition with the biggest shortfall of A+ setups compared with how often it occurs."""
    share = pc.get("share_of_days_oos") or pc.get("share_of_days") or {}
    ap = pc.get("aplus") or {}
    tot = sum(float((ap.get(c) or {}).get("trades") or 0) for c in S.CONDITIONS)
    if not share or not tot:
        return None
    rows = [{"condition": c, "share_days": round(float(share.get(c) or 0), 3),
             "share_aplus": round(float((ap.get(c) or {}).get("trades") or 0) / tot, 3)} for c in S.CONDITIONS]
    best = max(rows, key=lambda r: r["share_days"] - r["share_aplus"])
    return best if best["share_days"] - best["share_aplus"] > 0.05 else None


def _compact(st: dict) -> dict:
    return {k: st.get(k) for k in STAT_KEYS if k in st}


def _fmt_check(c: dict) -> str:
    v = c.get("value")
    if isinstance(v, float) and abs(v) <= 1.5 and c.get("key") not in ("train_pf", "oos_pf"):
        vs = f"{100 * v:.1f}%"
    elif isinstance(v, float):
        vs = f"{v:.2f}"
    else:
        vs = "none" if v is None else str(v)
    return f"{c['label'].lower()} {vs} (needs {c.get('need')})"


def aplus_route_status(tr: pd.DataFrame, split) -> dict:
    """Where an idea stands on the own-record A+ route (calibrate.STANDALONE), the route every strategy promoted since
    Dec 15, 2026 went live through: {"ok", "conditions", "missed": [...], "n_missed", "sentence"}."""
    from .calibrate import standalone_record
    sa = standalone_record(tr, split)
    missed = [c for c in (sa.get("checks") or []) if not c.get("ok")]
    out = {"ok": bool(sa.get("ok")), "conditions": list(sa.get("conditions") or []), "n_missed": len(missed),
           "missed": [{"key": c.get("key"), "label": c.get("label"), "value": c.get("value"), "need": c.get("need")} for c in missed]}
    labs = ", ".join(S.CONDITION_PLURAL.get(c, c) for c in out["conditions"])
    if out["ok"]:
        out["sentence"] = (f"A+ on its own record: passes every check ({labs}); the promotion check replays the desk with "
                           "its setups sent as A+ there.")
    elif missed and missed[0].get("key") == "conditions":
        out["sentence"] = ("A+ on its own record: no market condition where it won 75%+ in both periods with 100+ trades "
                           "each, so it can only go live through the pooled model.")
    elif missed:
        out["sentence"] = (f"A+ on its own record ({labs}): misses {len(missed)} check{'s' if len(missed) > 1 else ''}: "
                           + "; ".join(_fmt_check(c) for c in missed[:3]) + ". A variant that fixes "
                           + ("it" if len(missed) == 1 else "them") + " is the way to go live.")
    return out


def evaluate_spec(spec: dict, ind: dict, P: dict, P_live: dict, split, now, by="research", log=print,
                  today: dict | None = None) -> dict:
    t0 = time.time()
    rid = f"{spec['id']}-{now.strftime('%Y%m%d-%H%M')}"
    base = {"id": rid, "idea_id": spec["id"], "label": spec.get("label"), "family": spec.get("family"),
            "tested_at": now.isoformat(timespec="seconds"), "by": by,
            "data_period": [str(ind["close"].index.min().date()), str(ind["close"].index.max().date())],
            "split": str(pd.Timestamp(split).date())}
    errs = R.validate(spec)
    if errs:
        return {**base, "verdict": "rejected", "summary": "Rejected: the rules could not be read (" + "; ".join(errs) + ").",
                "checks": [], "runtime_s": round(time.time() - t0, 1)}
    res = search_spec(spec, ind, P, split, log)
    if res is None:
        return {**base, "verdict": "rejected", "summary": "Rejected: the rules never produced a trade on 2008-2026 data.",
                "checks": [], "runtime_s": round(time.time() - t0, 1)}
    tr = res["trades"]
    split = pd.Timestamp(split)
    st_train, st_test = B.stats(tr[tr["signal_date"] < split]), B.stats(tr[tr["signal_date"] >= split])
    ok_live, checks, live_reason = S.enable_checks(st_train, st_test)
    # how much of it the live strategies already trade (unseen period, same ticker and day)
    cand = res["plan"]["mask"]
    rows = cand.index >= split
    live_any = None
    for nm, pl in S.all_plans(ind, P_live).items():
        live_any = pl["mask"] if live_any is None else (live_any | pl["mask"])
    c_oos = cand.loc[rows].values
    n_sig = int(c_oos.sum())
    overlap = float((c_oos & live_any.loc[rows].values).sum() / n_sig) if (n_sig and live_any is not None) else 0.0
    weeks = max(1.0, (cand.index[rows].max() - cand.index[rows].min()).days / 7.0) if rows.any() else 1.0
    per_week = n_sig / weeks
    ow, opf, on = st_test.get("win_rate"), st_test.get("profit_factor"), st_test.get("trades", 0)
    q = [
        {"key": "oos_win", "label": "Win rate 2022-now (unseen data)", "value": ow, "need": f">= {QUALITY['oos_win']:.0%}",
         "ok": ow is not None and ow >= QUALITY["oos_win"]},
        {"key": "oos_pf_q", "label": "Profit factor 2022-now", "value": opf, "need": f">= {QUALITY['oos_pf']:.2f}",
         "ok": opf is not None and opf >= QUALITY["oos_pf"]},
        {"key": "oos_trades", "label": "Trades 2022-now", "value": on, "need": f">= {QUALITY['oos_trades']}",
         "ok": (on or 0) >= QUALITY["oos_trades"]},
        {"key": "overlap", "label": "Signals the live strategies already take", "value": round(overlap, 3),
         "need": f"<= {QUALITY['max_overlap']:.0%}", "ok": overlap <= QUALITY["max_overlap"]},
    ]
    q_ok = {c["key"]: c["ok"] for c in q}
    bc = condition_breakdown(tr, split)
    aw = S.all_weather(bc)
    spec_conds = list(spec.get("market_conditions") or [])
    full_pass = ok_live and all(q_ok.values())
    try:  # judged on the setups the desk would send (see GRADED)
        gc = None if full_pass else graded_check(tr, P_live, split, checks)
    except Exception as ex:  # a guide like the preview: never a reason to lose a test
        gc = {"ok": False, "error": repr(ex)[:200]}
    graded_ok = bool(gc and gc.get("ok")) and q_ok["overlap"] and not spec_conds
    special = None
    if not spec_conds and not full_pass and not graded_ok and not aw["all_weather"]:
        # not good enough everywhere: is it a specialist for some market conditions? (an all-weather idea never is:
        # it holds up everywhere, so narrowing it would only throw good trades away)
        sc_ = specialist_conditions(bc)
        if sc_ and set(sc_) >= set(aw["tested"]):
            sc_ = []  # passes in every condition it was tested in: that is all-weather, not a specialist
        if sc_:
            rows_ = pd.Series(S.condition_series(tr).values, index=tr.index).isin(sc_)
            tr_s = tr[rows_.values]
            st_tr, st_te = B.stats(tr_s[tr_s["signal_date"] < split]), B.stats(tr_s[tr_s["signal_date"] >= split])
            ok_s, checks_s, _ = S.enable_checks(st_tr, st_te)
            cmask = cand & S.condition_gate(ind, sc_, cand)
            n_s = int(cmask.loc[rows].values.sum())
            ov_s = float((cmask.loc[rows].values & live_any.loc[rows].values).sum() / n_s) if (n_s and live_any is not None) else 0.0
            if ok_s and ov_s <= QUALITY["max_overlap"] and (st_te.get("trades") or 0) >= QUALITY["oos_trades"]:
                special = {"conditions": sc_, "train": _compact(st_tr), "oos": _compact(st_te), "overlap": round(ov_s, 3),
                           "per_week": round(n_s / weeks, 2), "checks": checks_s}
    if graded_ok:
        verdict = "candidate"
        summary = graded_sentence(gc, st_test) + f" {100 * overlap:.0f}% of its signals overlap the live strategies."
    elif special:
        verdict = "candidate"
        labs = " and ".join(S.CONDITION_PLURAL[c] for c in special["conditions"])
        so = special["oos"]
        summary = (f"Candidate as a specialist for {labs} only: there {100 * so['win_rate']:.1f}% of {so['trades']} trades won on "
                   f"unseen 2022-now data (profit factor {so['profit_factor']:.2f}, average {100 * so['avg_ret']:+.2f}%, about "
                   f"{special['per_week']:.1f} signals a week), {100 * special['overlap']:.0f}% overlap with the live strategies. "
                   f"Across all conditions it won {100 * (ow or 0):.1f}%, so it would trade only in {labs}. It goes into "
                   "Saturday's recalibration restricted to those conditions.")
    elif ok_live and all(q_ok.values()):
        verdict = "candidate"
        summary = (f"Candidate: {100 * ow:.1f}% of {on} trades won on unseen 2022-now data (profit factor {opf:.2f}, "
                   f"about {per_week:.1f} signals a week), and {100 * overlap:.0f}% of its signals overlap the live strategies. "
                   "It goes into Saturday's recalibration and trades live only if it passes there too.")
    elif ok_live and not q_ok["overlap"] and q_ok["oos_win"] and q_ok["oos_pf_q"]:
        verdict = "redundant"
        summary = (f"Redundant: it passes ({100 * ow:.1f}% wins on unseen data), but {100 * overlap:.0f}% of its signals "
                   "are trades the live strategies already take, so it adds little.")
    else:
        fails = [c for c in checks + q if not c["ok"]]
        if any(c["key"] == "oos_pf" for c in fails):  # one profit-factor line is enough
            fails = [c for c in fails if c["key"] != "oos_pf_q"]
        order = {"oos_win": 0, "oos_pf": 1, "oos_pf_q": 1, "train_win": 2, "train_pf": 3, "oos_decay": 4,
                 "train_avg": 5, "oos_trades": 6, "overlap": 7}
        fails.sort(key=lambda c: order.get(c["key"], 9))
        near = (st_train.get("win_rate") or 0) >= 0.58 and (st_train.get("profit_factor") or 0) >= 1.2 and (opf or 0) >= 0.95
        bits = []
        for c in fails:
            v = c["value"]
            if v is None:
                bits.append(f"{c['label'].lower()}: no data")
            elif c["key"] in ("train_win", "oos_win", "overlap", "oos_decay"):
                bits.append(f"{c['label'].lower()} {100 * v:.1f}{'%' if c['key'] != 'oos_decay' else ' pts'} (needs {c['need']})")
            elif c["key"] == "train_avg":
                bits.append(f"{c['label'].lower()} {100 * v:+.3f}% (needs {c['need']})")
            else:
                bits.append(f"{c['label'].lower()} {v} (needs {c['need']})")
        verdict = "watch" if near else "rejected"
        summary = ("Watch: close to the bar but not there: " if near else "Rejected: ") + "; ".join(bits[:4]) + "."
    try:
        gp = grade_preview(tr, P_live, split)
    except Exception as ex:  # the preview is a guide, never a reason to lose a test
        gp = {"error": repr(ex)[:200]}
    upgrade = verdict == "redundant" and upgrades_held_back_trades(gp)
    if upgrade:
        verdict = "candidate"
        hb = gp["below_bars"]
        summary = (f"Candidate as an upgrade: {100 * ow:.1f}% of {on} trades won on unseen 2022-now data (profit factor "
                   f"{opf:.2f}). The live strategies already find {100 * overlap:.0f}% of these trades, but finding is not "
                   f"sending: today's model grades {100 * gp['aplus']['share']:.0f}% of them A+ and holds "
                   f"{100 * hb['share']:.0f}% below every bar (those won {100 * hb['win_rate']:.0f}%). Graded on its own "
                   "record it would send them; the promotion check replays the desk with it and decides.")
    if gp and "error" not in gp:
        summary += preview_sentence(gp)
    summary += condition_sentence(bc)
    aws = S.all_weather_sentence(aw)
    if aws and not special:
        summary += " " + aws
    try:  # reward against risk: reported for every idea, and a lane of its own for ideas built with reward >= risk
        po = payoff_profile(tr, split)
    except Exception as ex:
        po = {"error": repr(ex)[:200]}
    if po.get("sentence"):
        summary += po["sentence"]
    tf = today_fit(bc, aw, (today or {}).get("condition"))
    if tf.get("sentence"):
        summary += tf["sentence"]
    variant = res["variant"]
    path = None
    if verdict != "candidate":
        path = S.path_to_pass(st_train, st_test, weeks, extra_checks=q,
                              need={"oos_pf": QUALITY["oos_pf"], "oos_win": QUALITY["oos_win"], "oos_trades": QUALITY["oos_trades"]})
    if gc and not graded_ok and verdict != "candidate" and "error" not in gc:
        miss = [c for c in gc["checks"] if not c["ok"] and c["key"].startswith("g_")]
        if miss:  # how close its graded setups came, so the next variant knows what to fix
            o_ = gc["periods"]["oos"]
            summary += (f" On the setups the desk would send ({o_['trades']} graded 2022-now, "
                        + (f"{100 * o_['win_rate']:.1f}% won" if o_["win_rate"] is not None else "none filled")
                        + "), it misses: " + "; ".join(c["label"].lower() + f" (needs {c['need']})" for c in miss[:3]) + ".")
    # Dec 18, 2026 (owner: learn why so many candidates never go live): every strategy promoted since Dec 15 went live
    # through the own-record A+ route, and the candidates that wait mostly miss one of its checks (win rate by signal
    # day, signal days, weakest year) or never get their setups sent by the pooled model. So every test reports where
    # it stands on that route, check by check, and the daily review builds the next variant against the missed check.
    try:
        aplus_route = aplus_route_status(tr, split)
    except Exception as ex:   # a guide: never a reason to lose a test
        aplus_route = {"error": repr(ex)[:200]}
    if aplus_route.get("sentence") and verdict in ("candidate", "watch", "redundant"):
        summary += " " + aplus_route["sentence"]
    doc = {**base, "verdict": verdict, "summary": summary, "path": path, "checks": checks + q, "live_rule_ok": bool(ok_live),
           "aplus_route": {k: v for k, v in aplus_route.items() if k != "sentence"},
           "live_reason": live_reason, "variant": variant, "rules": R.describe({**spec, "params": variant, "grid": {}}),
           "train": _compact(st_train), "oos": _compact(st_test), "overlap_live": round(overlap, 3),
           "oos_signals_per_week": round(per_week, 2), "grade_preview": gp, "by_condition": bc, "all_weather": aw,
           "graded": gc, "graded_ok": graded_ok, "upgrade_of_live": bool(upgrade), "payoff": {k: v for k, v in po.items() if k != "sentence"},
           "today": {k: v for k, v in tf.items() if k != "sentence"},
           **({"market_conditions": special["conditions"], "specialist": special} if special else
              ({"market_conditions": spec_conds} if spec_conds else {})),
           "yearly": B.yearly(tr).reset_index().to_dict("records"),   # every year (Dec 3, 2026: it was cut to the last 20, which would have dropped 2008 from 2028 on)
           "grid_tried": len(res["tried"]), "runtime_s": round(time.time() - t0, 1)}
    return doc


def run_tests(specs: list[dict], data_dir, state_dir, out_dir, split="2022-01-01", by="research", log=print,
              ideas_to_add: list[dict] | None = None, by_idea: dict | None = None) -> dict:
    from .scan import load_params
    now = cal.now_pt()
    out = pathlib.Path(out_dir)
    writes, results = [], []
    t0 = time.time()
    w = D.load_history(data_dir)
    ind = I.compute(w, D.load_universe(data_dir))
    log(f"history + indicators ready in {time.time() - t0:.0f}s ({w['close'].shape[0]} days x {w['close'].shape[1]} tickers)")
    P = S.params_with_defaults(None)
    P_live = load_params(load_state(state_dir), None)
    known = load_ideas(state_dir)
    for spec in ideas_to_add or []:
        _write(out, writes, "research", spec["id"], idea_doc(spec, (by_idea or {}).get(spec["id"], by), now, known))
    today = market_now(state_dir, ind, data_dir)
    if today:
        log(f"today's market condition: {today['label']} ({today.get('days')} sessions in a row, as of {today.get('asof')})")
    for spec in specs:
        log(f"testing {spec.get('id')} ...")
        try:
            doc = evaluate_spec(spec, ind, P, P_live, split, now, by, log, today=today)
        except Exception as e:  # one bad idea never stops the others
            doc = {"id": f"{spec.get('id')}-{now.strftime('%Y%m%d-%H%M')}", "idea_id": spec.get("id"),
                   "label": spec.get("label"), "tested_at": now.isoformat(timespec="seconds"), "verdict": "rejected",
                   "summary": f"Rejected: the test failed ({e!r})"[:300], "checks": []}
        _write(out, writes, "research_results", doc["id"], doc)
        results.append({"idea": doc["idea_id"], "verdict": doc["verdict"], "summary": doc["summary"],
                        "train_win": (doc.get("train") or {}).get("win_rate"), "oos_win": (doc.get("oos") or {}).get("win_rate"),
                        "oos_pf": (doc.get("oos") or {}).get("profit_factor"), "overlap": doc.get("overlap_live"),
                        "priority": (doc.get("today") or {}).get("priority"), "all_weather": (doc.get("today") or {}).get("all_weather"),
                        "fits_today": (doc.get("today") or {}).get("fits_today"),
                        "today_oos_win": (((doc.get("today") or {}).get("oos")) or {}).get("win_rate"),
                        "planned_rr": (((doc.get("payoff") or {}).get("oos")) or {}).get("planned_rr")})
        log(f"  -> {doc['verdict']}: {doc['summary']}")
    res = {"tested": len(results), "results": results, "writes": len(writes), "runtime_s": round(time.time() - t0, 1)}
    if today:
        res["today"] = {k: today.get(k) for k in ("condition", "label", "asof", "days", "source")}
        res["ranking"] = [r["idea"] for r in sorted(results, key=lambda r: (r.get("priority") or 9, -(r.get("today_oos_win") or 0)))]
    _finish(out, writes, res)
    # the same run's later steps (the promotion check) read the research log from the exported state, so what this
    # test logged is mirrored there: an idea logged here (an own design from the repo) and its result are visible to
    # them without a copy step in the run's instructions
    if state_dir and pathlib.Path(state_dir).exists():
        for wr in writes:
            dst = pathlib.Path(state_dir) / wr["collection"] / f"{wr['doc_id']}.json"
            if not dst.exists():
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_text(pathlib.Path(wr["file_path"]).read_text())
    return res


# ----------------------------------------------------------------------------- state scan (own designs)
# Nov 14, 2026: a model run over every live signal could not find a calm-bull-market setup that wins 75%+; a scan of
# WHEN one simple trade wins did (the Fear-Fade strategies: 80% of 4,633 in 2008-2021, 83% of 1,555 on unseen data).
# `states` runs that scan for any spec: its trades bucketed by the state of the market and of the stock on the signal
# day, edges fixed on 2008-2021, both periods side by side, counted by trade and by signal day. A state worth a
# rule wins clearly more in BOTH periods over many signal days; one that only shows up in one period is noise.
STATE_MARKET = {
    "vix_ratio": lambda mk: mk["vix_ratio"],
    "vix_chg3": lambda mk: mk["vix"] / mk["vix"].shift(3) - 1,
    "vix_ratio_max5": lambda mk: mk["vix_ratio"].rolling(5).max(),
    "vix": lambda mk: mk["vix"],
    "spy_ret3": lambda mk: mk["spy"] / mk["spy"].shift(3) - 1,
    "spy_ret5": lambda mk: mk["spy_ret5"],
    "spy_ret20": lambda mk: mk["spy"] / mk["spy"].shift(20) - 1,
    "spy_rsi2": lambda mk: mk["spy_rsi2"],
    "spy_dist200": lambda mk: mk["spy_dist200"],
    "spy_below_20d_high": lambda mk: mk["spy"] / mk["spy"].rolling(20).max() - 1,
    "breadth50": lambda mk: mk["breadth50"],
    "breadth50_chg5": lambda mk: mk["breadth50"] - mk["breadth50"].shift(5),
    "breadth200": lambda mk: mk["breadth200"],
    # Dec 15, 2026 (scope sprint): states the scan could not see. A paused market (few new highs), a recent washout,
    # a recent thrust day and the days left in the month each moved the win rate of every trigger tested.
    "nh52": lambda mk: mk["nh52"],
    "nl52": lambda mk: mk["nl52"],
    "breadth50_min20": lambda mk: mk["breadth50"].rolling(20).min(),
    "adv_max10": lambda mk: mk["adv"].rolling(10).max(),
    "tdom_rev": lambda mk: R.cal_frame(mk.index)["tdom_rev"],
}
STATE_STOCK = ("rsi2", "atr_pct", "dist50", "dist200", "rs_pct", "ret5", "ibs", "adx14", "vol_ratio", "streak", "depth_atr", "slope200")
STATE_STOCK_EXTRA = ("beta250", "dcap250", "attn")   # stock states that are not model features: looked up from the indicator frames
STATE_EXPR = {"vix_chg3": "(vix / vix[3] - 1)", "vix_ratio_max5": "rmax(vix_ratio, 5)", "spy_ret3": "(spy / spy[3] - 1)",
              "spy_ret20": "(spy / spy[20] - 1)", "spy_below_20d_high": "(spy / rmax(spy, 20) - 1)",
              "breadth50_chg5": "(breadth50 - breadth50[5])", "breadth50_min20": "rmin(breadth50, 20)",
              "adv_max10": "rmax(adv, 10)"}


def state_scan(spec: dict, ind: dict, P: dict, split, buckets=(0, 0.1, 0.25, 0.5, 0.75, 0.9, 1.0),
               today: dict | None = None) -> dict:
    """Win rate of the spec's trades by bucket of each market and stock state (see the note above)."""
    split = pd.Timestamp(split)
    plan = R.build_plan(spec, ind, P, S.base_masks(ind, P), spec.get("params") or {})
    t = B.simulate(plan, ind, P, include_unfilled=False)
    # Dec 3, 2026: a base trade that matched nothing came back as an empty table with no columns, and the scan crashed
    # on KeyError 'filled' instead of saying so. Now it returns an answer that says the base has no trades.
    if t is None or t.empty or not {"filled", "ret", "signal_date"} <= set(t.columns):
        return empty_scan(spec)
    t = t[t["filled"] & t["ret"].notna()]
    if t.empty:
        return empty_scan(spec, signals=True)
    mk = ind["market"]
    cols = {}
    for k, fn in STATE_MARKET.items():
        try:
            cols["mkt_" + k] = fn(mk)
        except Exception:
            continue
    t = t.join(pd.DataFrame(cols), on="signal_date")
    for k in STATE_STOCK_EXTRA:   # how the ticker itself behaves (a ticker can suit one market condition and not another)
        df = ind.get(k)
        if df is None or not len(t):
            continue
        ii, jj = df.index.get_indexer(t["signal_date"]), df.columns.get_indexer(t["ticker"])
        ok = (ii >= 0) & (jj >= 0)
        v = np.full(len(t), np.nan)
        v[ok] = df.values[ii[ok], jj[ok]]
        t[k] = v

    def cell(g):
        if not len(g):
            return {"n": 0}
        days = g.groupby("signal_date")["ret"].apply(lambda x: float((x > 0).mean()))
        return {"n": int(len(g)), "days": int(len(days)), "win": round(float((g["ret"] > 0).mean()), 3),
                "day_win": round(float(days.mean()), 3), "avg": round(float(g["ret"].mean()), 4)}
    tr, te = t[t["signal_date"] < split], t[t["signal_date"] >= split]
    out = {"base": {"train": cell(tr), "oos": cell(te)}, "market": {}, "stock": {}, "standouts": []}
    # the desk's two daily targets (Nov 22, 2026): where does this trade win in EVERY market condition, and where does
    # it win in the condition the market is in today?
    try:
        t["condition"] = S.condition_series(t).values
        tr, te = t[t["signal_date"] < split], t[t["signal_date"] >= split]
        now_c = (today or market_now(None, ind) or {}).get("condition")
        out["by_condition"] = {c: {"train": cell(tr[tr["condition"] == c]), "oos": cell(te[te["condition"] == c])} for c in S.CONDITIONS}
        out["today"] = {"condition": now_c, "label": S.CONDITION_LABEL.get(now_c, now_c),
                        **(out["by_condition"].get(now_c) or {})} if now_c else None
        out["today_standouts"], out["all_weather_standouts"] = [], []
    except Exception:
        now_c = None
    for kind, names in (("market", ["mkt_" + k for k in STATE_MARKET if "mkt_" + k in t.columns]), ("stock", [f for f in STATE_STOCK + STATE_STOCK_EXTRA if f in t.columns])):
        for col in names:
            v = tr[col].dropna()
            if len(v) < 200:
                continue
            edges = np.unique(np.quantile(v, buckets))
            rows = []
            for lo, hi in zip(edges[:-1], edges[1:]):
                a, b = tr[(tr[col] >= lo) & (tr[col] <= hi)], te[(te[col] >= lo) & (te[col] <= hi)]
                rows.append({"lo": round(float(lo), 4), "hi": round(float(hi), 4), "train": cell(a), "oos": cell(b)})
            name = col[4:] if kind == "market" else col
            out[kind][name] = rows
            for r in rows:  # worth a look: 75%+ by trade and by day in both periods, on enough days, clearly above the base
                a, b = r["train"], r["oos"]
                if a.get("days", 0) >= 60 and b.get("days", 0) >= 30 and min(a["win"], b["win"], a["day_win"], b["day_win"]) >= 0.75 \
                        and min(a["win"] - out["base"]["train"]["win"], b["win"] - out["base"]["oos"]["win"]) >= 0.02:
                    out["standouts"].append({"state": name, "kind": kind, "lo": r["lo"], "hi": r["hi"], "train": a, "oos": b,
                                             "as_a_rule": STATE_EXPR.get(name, name)})
            if "condition" not in t.columns:
                continue
            for lo, hi in zip(edges[:-1], edges[1:]):
                a_, b_ = tr[(tr[col] >= lo) & (tr[col] <= hi)], te[(te[col] >= lo) & (te[col] <= hi)]
                rule = {"state": name, "kind": kind, "lo": round(float(lo), 4), "hi": round(float(hi), 4),
                        "as_a_rule": STATE_EXPR.get(name, name)}
                if now_c:   # this bucket inside today's market condition only
                    ca, cb = cell(a_[a_["condition"] == now_c]), cell(b_[b_["condition"] == now_c])
                    if ca.get("days", 0) >= 30 and cb.get("days", 0) >= 12 and min(ca["win"], cb["win"], ca["day_win"], cb["day_win"]) >= 0.72:
                        out["today_standouts"].append({**rule, "train": ca, "oos": cb})
                per = {c: (cell(a_[a_["condition"] == c]), cell(b_[b_["condition"] == c])) for c in S.CONDITIONS}
                tested = [c for c, (x, y) in per.items() if x.get("n", 0) >= 60 and y.get("n", 0) >= 30]
                if len(tested) >= 3 and all(min(per[c][0]["win"], per[c][1]["win"]) >= 0.68 for c in tested):
                    out["all_weather_standouts"].append({**rule, "conditions": {c: {"train": per[c][0], "oos": per[c][1]} for c in tested},
                                                         "worst_win": round(min(min(per[c][0]["win"], per[c][1]["win"]) for c in tested), 3)})
    out["standouts"].sort(key=lambda r: -min(r["train"]["day_win"], r["oos"]["day_win"]))
    if out.get("today_standouts") is not None:
        out["today_standouts"].sort(key=lambda r: -min(r["train"]["day_win"], r["oos"]["day_win"]))
        out["all_weather_standouts"].sort(key=lambda r: -r["worst_win"])
    out["how_to_read"] = ("Each row is one bucket of a state on the signal day (edges set on 2008-2021). A state is worth a rule only "
                          "if its bucket wins clearly more in BOTH periods, by trade and by signal day, over many signal days; "
                          "'standouts' lists the buckets at 75%+ everywhere. Turn one into a condition with 'as_a_rule' and the "
                          "bucket's lo/hi, then run `research test` on the new spec: the test, not this scan, decides. "
                          "'today_standouts' are the buckets that win 72%+ in both periods inside today's market condition only "
                          "(an idea built for today: add the bucket as a condition and set \"market_conditions\" to today's "
                          "condition); 'all_weather_standouts' are the buckets that win 68%+ in both periods in every market "
                          "condition with enough trades (an all-weather idea: add the bucket and no market filter).")
    return out


def empty_scan(spec: dict, signals: bool = False) -> dict:
    """The state scan's answer when the base trade has no filled trades: a plain note, the same keys, nothing to read."""
    why = ("its signals never filled" if signals else
           "its conditions matched no ticker on any day in 2008-now")
    return {"base": {"train": {"n": 0}, "oos": {"n": 0}}, "empty": True, "market": {}, "stock": {}, "standouts": [],
            "today_standouts": [], "all_weather_standouts": [], "by_condition": {}, "today": None,
            "note": (f"No signals: the base trade of {spec.get('id')} has no filled trades ({why}). Check each condition's "
                     "scale and direction (rs_pct, ibs and breadth run 0 to 1; rsi2 runs 0 to 100) and loosen the base "
                     "before scanning; nothing was lost."),
            "how_to_read": "The base trade had no filled trades, so there is nothing to bucket."}


def cmd_states(spec_file, data_dir, out_dir, split="2022-01-01"):
    spec = json.loads(pathlib.Path(spec_file).read_text())
    spec = spec[0] if isinstance(spec, list) else spec
    errs = R.validate(spec)
    if errs:
        print(json.dumps({"refused": spec.get("id"), "why": errs}, indent=1))
        return None
    w = D.load_history(data_dir)
    ind = I.compute(w, D.load_universe(data_dir))
    res = state_scan(spec, ind, S.params_with_defaults(None), split, today=market_now(None, ind, data_dir))
    out = pathlib.Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "states.json").write_text(json.dumps(res, indent=1))
    show = {**({"note": res["note"]} if res.get("note") else {}), "base": res["base"], "today": res.get("today"), "by_condition": res.get("by_condition"),
            "all_weather_standouts": (res.get("all_weather_standouts") or [])[:10],
            "today_standouts": (res.get("today_standouts") or [])[:12],
            "standouts": res["standouts"][:25], "how_to_read": res["how_to_read"],
            "full_table": str((out / "states.json").resolve())}
    print(json.dumps(show, indent=1))
    return res


# ----------------------------------------------------------------------------- CLI
def cmd_next(state_dir, out_dir, data_dir=None):
    """What to test next: a queued idea from the log; otherwise the next untested idea from the curated
    backlog (engine/research_seed*.json), written to <out>/seed_spec.json so `test --spec` can take it.
    Only when both are empty does the daily run have to research a brand-new idea on the web."""
    ideas, latest = load_ideas(state_dir), latest_results(load_results(state_dir))
    queued = sorted([d for i, d in ideas.items() if i not in latest], key=lambda d: str(d.get("created_at", "")))
    known = [{"id": i, "label": d.get("label"), "family": d.get("family"),
              "verdict": (latest.get(i) or {}).get("verdict", "queued")} for i, d in sorted(ideas.items())]
    out = pathlib.Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    own = own_queue(ideas)   # own designs waiting in the repo count as queued: `test --queued` logs and tests them
    res = {"next": queued[0]["id"] if queued else (own[0]["id"] if own else None),
           "queued": [d["id"] for d in queued] + [sp["id"] for sp in own], "own_queue": [sp["id"] for sp in own], "known": known}
    backlog = seed_backlog(ideas)
    res["backlog"] = [sp["id"] for sp in backlog]
    if not queued and not own and backlog:
        sp = backlog[0]
        (out / "seed_spec.json").write_text(json.dumps(sp, indent=1))
        res.update(next=sp["id"], from_backlog=True, spec_file=str((out / "seed_spec.json").resolve()),
                   similar=similar_ideas(sp, ideas))
    families = sorted({str(d.get("family", "")).split("/")[0].strip() for d in ideas.values()} - {""})
    res["families_covered"] = families
    focus = research_focus(state_dir)
    track = payoff_track()
    lesson = design_lesson(latest)
    if focus and lesson:
        focus["design_lesson"] = lesson["sentence"]   # what goes live and what stalls, from the desk's own history
    res["one_check_from_aplus"] = lesson.get("one_check_from_aplus", []) if lesson else []
    if focus:
        focus["reward_at_least_risk"] = track["every_day"] + " " + track["how_it_is_judged"]
        res["focus"] = focus  # when designing a new idea, serve this first
    res["reward_at_least_risk"] = track  # the standing daily task, whatever the focus is
    try:  # the day's two targets: today's market condition and all-weather
        st_ = load_state(state_dir)
        res["today"] = today_plan(st_, market_now(state_dir, None, data_dir), latest, ideas)
    except Exception as ex:
        res["today"] = {"error": repr(ex)[:200]}
    try:  # what the desk already knows for good: read before designing anything
        from . import lessons as LS
        res["principles"] = LS.principle_lines(LS.load_principles(state_dir))   # the standing conclusions, every lesson distilled
        from . import memory as MEM                  # Dec 1, 2026: the desk's own results and its recent calibrations
        res["track_record"] = {"what": ("Every strategy's real results so far (graded setups since its first month, the last "
                                        "3 months, your trades, by market condition): start a design from what has worked "
                                        "and what has not."), "lines": MEM.track_record(state_dir)}
        res["calibration_log"] = {"what": f"Every parameter change of the last {MEM.CAL_DAYS} days, newest first (the whole "
                                          "log is kept in learning/changes_<year>).", "lines": MEM.calibration_log(state_dir)}
        res["lessons"] = LS.brief(LS.load(state_dir))
    except Exception:
        res["lessons"] = []
    try:  # Dec 2, 2026: the weak spots the reviews found, so a day's design can attack one (engine/weakspots.py)
        from . import weakspots as WSP
        from .portfolio import load_collection as _lc
        wd = (_lc(state_dir, "learning").get("weakspots") or {}).get("doc") or {}
        res["weak_spots"] = {"what": ("What the desk is weakest at right now, from its own live record, as of the last "
                                      "review (today's are in journal.json). An idea that fixes one is worth more than "
                                      "one more variant of a strong strategy."),
                             "open": WSP.summary(wd, cal.now_pt().date().isoformat())["open"]}
    except Exception as ex:  # noqa: BLE001
        res["weak_spots"] = {"error": repr(ex)[:200]}
    try:  # Dec 3, 2026: where the account has room, so the day's designs aim at days their setups can be taken (engine/growth.py)
        from . import growth as GR
        from .portfolio import load_collection as _lc2
        pd_ = load_state(state_dir).get("params_doc") or {}
        gr_ = (pd_.get("params") or pd_).get("grading") or {}
        res["account_room"] = GR.room_brief(gr_.get("growth_check"),
                                            ((_lc2(state_dir, "learning").get("account") or {}).get("doc") or {}).get("summary"))
        # Dec 3, 2026 (the owner: win rate is the higher priority): where the desk's win rate is lowest, from the
        # weekly win-rate-first check, so the day's designs aim at the days that pull it down
        from .calibrate import priority_brief
        wf = priority_brief(gr_.get("priority_check"))
        if wf:
            res["account_room"]["win_rate_first"] = wf
    except Exception as ex:  # noqa: BLE001
        res["account_room"] = {"error": repr(ex)[:200]}
    (out / "next.json").write_text(json.dumps(res, indent=1))
    print(json.dumps(res, indent=1))


# Dec 1, 2026: the daily review started four research tests at once on one machine; two ran out of memory and were
# stopped before writing anything. A test or a state scan now waits for any other one on the machine to finish, so
# tests started together run one after another instead of failing.
RESEARCH_LOCK = pathlib.Path("/tmp/swing-desk-research.lock")
RESEARCH_LOCK_WAIT_S = 1800


def _one_at_a_time(log=None):
    import sys
    log = log or (lambda m: print(m, file=sys.stderr, flush=True))
    try:
        import fcntl
    except ImportError:
        return None
    f = open(RESEARCH_LOCK, "a+")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return f
    except OSError:
        log("Another research test is running on this machine; this one waits for it (tests run one at a time so "
            "none runs out of memory).")
    t0 = time.time()
    while time.time() - t0 < RESEARCH_LOCK_WAIT_S:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            log(f"Started after waiting {time.time() - t0:.0f}s for the other research test.")
            return f
        except OSError:
            time.sleep(2)
    log("Waited 30 minutes for another research test; running anyway.")
    return f


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["next", "add", "test", "seed", "states"])
    ap.add_argument("--state", default=None)
    ap.add_argument("--out", required=True)
    ap.add_argument("--data", default=None)
    ap.add_argument("--spec", default=None, help="JSON file with one spec (or a list of specs)")
    ap.add_argument("--id", default=None, help="queued idea id(s), comma separated")
    ap.add_argument("--queued", type=int, default=0, help="test the N oldest queued ideas")
    ap.add_argument("--split", default="2022-01-01")
    ap.add_argument("--by", default="daily research")
    a = ap.parse_args()
    out = pathlib.Path(a.out)
    if a.cmd == "next":
        return cmd_next(a.state, a.out, a.data)
    if a.cmd == "states":
        if not (a.spec and a.data):
            ap.error("states needs --spec and --data")
        _lock = _one_at_a_time()
        return cmd_states(a.spec, a.data, a.out, a.split)
    ideas = load_ideas(a.state)
    now = cal.now_pt()
    if a.cmd in ("add", "seed"):
        specs = json.loads(pathlib.Path(a.spec).read_text()) if a.cmd == "add" else json.loads(SEED_FILE.read_text())
        specs = specs if isinstance(specs, list) else [specs]
        writes, added, refused = [], [], []
        for sp in specs:
            errs = check_new(sp, ideas) or (source_problems(sp) if a.cmd == "add" else [])
            if errs:
                refused.append({"id": sp.get("id"), "why": errs})
                continue
            _write(out, writes, "research", sp["id"], idea_doc(sp, "seed backlog" if a.cmd == "seed" else a.by, now))
            ideas[sp["id"]] = {"signature": R.signature(sp)}
            added.append(sp["id"])
        return _finish(out, writes, {"added": added, "refused": refused, "writes": len(writes)})
    # test
    if not a.data:
        ap.error("test needs --data")
    _lock = _one_at_a_time()
    specs, to_add, by_idea = [], [], {}
    if a.spec:
        raw = json.loads(pathlib.Path(a.spec).read_text())
        for sp in (raw if isinstance(raw, list) else [raw]):
            if sp.get("id") in ideas:
                specs.append(ideas[sp["id"]].get("spec") or sp)
                continue
            errs = check_new(sp, ideas) or source_problems(sp)
            if errs:
                print(json.dumps({"refused": sp.get("id"), "why": errs}, indent=1))
                continue
            specs.append(sp)
            to_add.append(sp)
    if a.id:
        for iid in a.id.split(","):
            iid = iid.strip()
            own_sp = next((sp for sp in own_queue(ideas) if sp["id"] == iid), None)
            if iid in ideas and ideas[iid].get("spec"):
                specs.append(ideas[iid]["spec"])
            elif own_sp is not None:   # an own design waiting in the repo: log it and test it
                specs.append(own_sp)
                to_add.append(own_sp)
                by_idea[iid] = OWN_BY
            else:
                print(json.dumps({"missing": iid}))
    if a.queued:
        latest = latest_results(load_results(a.state))
        queued = sorted([d for i, d in ideas.items() if i not in latest and d.get("spec")],
                        key=lambda d: str(d.get("created_at", "")))
        specs += [d["spec"] for d in queued[:a.queued]]
        for sp in own_queue(ideas)[:max(0, a.queued - len(queued[:a.queued]))]:   # then own designs waiting in the repo
            if sp["id"] not in by_idea:
                specs.append(sp)
                to_add.append(sp)
                by_idea[sp["id"]] = OWN_BY
    if not specs:
        return _finish(out, [], {"tested": 0, "results": [], "writes": 0, "note": "nothing to test"})
    run_tests(specs, a.data, a.state, a.out, a.split, a.by, ideas_to_add=to_add, by_idea=by_idea)


if __name__ == "__main__":
    main()
