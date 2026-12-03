"""Weak spots: every weakness a daily review finds is the desk's to study and fix, the same day.

Dec 2, 2026 (the owner: "if I didn't tell you to update the weak spot that you called out, would you have done it? ...
make sure to never let it happen again as you should fix and improve daily"). The answer was no: two weaknesses (the
top picks behind the setups ranked below them, limit orders filling 58% against 79% tested) were printed in every
daily review from Nov 23 on, nine trading days, and nothing turned a repeated line into work. The ranking check would
have said "up for review" only after 30 graded top picks, about five more weeks, and even then only as a sentence.

Now each daily review detects its weak spots from the numbers it has just computed, and this module keeps them in
learning/weakspots: when each was first seen, how many review days it has been open, its latest measure, what was
found and what was done. Every review must study each weak spot that has no finding yet (journal "weak_spots",
"needs_study") and record the result with `engine.weakspots act`; one that stays open ESCALATE_DAYS review days with
nothing recorded is a run problem (journal "weak_spot_escalations", a phone alert). "monitoring" needs a re-check date
(at most RECHECK_MAX_DAYS away) and reopens on that date if the weakness is still there; a weak spot that clears on
CLOSE_DAYS reviews in a row is closed and kept in the closed list.

    python3 -m engine.weakspots show --doc <learning/weakspots.json>
    python3 -m engine.weakspots act --doc <learning/weakspots.json> --key <key> --finding "..." --action "..."
                                    --status fixed|monitoring|studying [--recheck YYYY-MM-DD] --out <dir>
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib

ESCALATE_DAYS = 3       # review days open with nothing found or done: a run problem
CLOSE_DAYS = 3          # reviews in a row without the weakness: closed
RECHECK_MAX_DAYS = 14   # calendar days a "monitoring" or "fixed" weak spot waits before it is looked at again
HISTORY = 15            # measures kept per weak spot
PIPELINE_DAYS = 10      # calendar days without a promotion before the research method itself is a weak spot
NOTES = 12              # findings and actions kept per weak spot (the lessons registry keeps what was learned for good)
CLOSED_KEEP = 100       # closed weak spots kept in the document (their lessons are in the registry for good)
STATUSES = ("open", "studying", "monitoring", "fixed", "closed")


def _pct(x):
    return f"{100 * x:.0f}%" if x is not None else "?"


def detect(picks: dict | None, port: dict | None, by_strategy: dict | None, grades: dict | None,
           grade_rules: dict | None, cond_today: str | None, labels: dict | None = None, today=None,
           extra: dict | None = None) -> list:
    """The weaknesses in today's numbers, each {key, title, measure}. Thresholds are set so a weakness shows once
    it is more than noise on the desk's own sample, and the study then decides whether it is real."""
    picks, port, by_strategy, grades, gr = picks or {}, port or {}, by_strategy or {}, grades or {}, grade_rules or {}
    labels = labels or {}
    out = []
    tested_ap = gr.get("tested_aplus") or 0.78
    tested_tu = gr.get("tested_topup") or 0.70
    sd, qd = picks.get("same_day") or {}, picks.get("quiet_days") or {}
    f, b = sd.get("first") or {}, sd.get("below") or {}
    if sd.get("days", 0) >= 3 and f.get("n", 0) >= 6 and f["win_rate"] < b["win_rate"] - 0.05 \
            and f["avg_ret"] < b["avg_ret"] and sd.get("first_ahead_days", 0) < sd["days"] / 2:
        out.append({"key": "ranking_same_day", "title": "Top picks behind the setups ranked below them on the same days",
                    "measure": f"top picks {_pct(f['win_rate'])} of {f['n']} vs {_pct(b['win_rate'])} of {b['n']} below them, "
                               f"ahead on {sd.get('first_ahead_days')} of {sd['days']} days"})
    if qd.get("n", 0) >= 8 and qd.get("win_rate") is not None and qd["win_rate"] < tested_ap - 0.10:
        out.append({"key": "quiet_day_picks", "title": "Lone top picks on quiet days win less",
                    "measure": f"{qd['wins']} of {qd['n']} won ({_pct(qd['win_rate'])}) against {_pct(tested_ap)} tested for A+"})
    lo = ((port.get("orders") or {}).get("limit_orders") or {})
    exp = (port.get("orders") or {}).get("expected_fill_rate")
    if lo.get("placed", 0) >= 10 and lo.get("fill_rate") is not None and exp is not None and lo["fill_rate"] < exp - 0.15:
        out.append({"key": "limit_fills", "title": "Limit orders fill less often than tested",
                    "measure": f"{_pct(lo['fill_rate'])} of {lo['placed']} vs {_pct(exp)} tested; misses: "
                               f"{lo.get('missed_price_never_down', '?')} price never came down, "
                               f"{lo.get('missed_traded_through', '?')} traded through and did not fill"})
    if (lo.get("missed_traded_through") or 0) >= 1:
        out.append({"key": "execution_misses", "title": "Orders whose price traded through the limit but did not fill",
                    "measure": f"{lo['missed_traded_through']} order(s)"})
    t = today.isoformat() if hasattr(today, "isoformat") else str(today or "")
    late = [m for m in ((port.get("orders") or {}).get("not_seen_in_time") or [])
            if t and str(m.get("day") or "") >= (dt.date.fromisoformat(t[:10]) - dt.timedelta(days=10)).isoformat()]
    if late:
        out.append({"key": "late_delivery", "title": "Setups that reached the owner too late to act on",
                    "measure": ", ".join(f"{m.get('ticker')} {m.get('day')}" for m in late[:6])})
    for name, r in sorted(by_strategy.items()):
        n, w, e = r.get("record_n") or 0, r.get("record_wins") or 0, r.get("expected_win")
        if n >= 10 and e is not None and w / n < e - 0.12:
            out.append({"key": f"strategy:{name}", "title": f"{labels.get(name, name)} below its expected win rate",
                        "measure": f"{w} of {n} weighted ({_pct(w / n)}) vs {_pct(e)} expected"})
    tu = grades.get("topup") or {}
    if (tu.get("n") or 0) >= 8 and tu.get("win_rate") is not None and tu["win_rate"] < tested_tu - 0.10:
        out.append({"key": "topups", "title": "Weekly top-ups below their tested win rate",
                    "measure": f"{tu['wins']} of {tu['n']} ({_pct(tu['win_rate'])}) vs {_pct(tested_tu)} tested"})
    ap_c = ((grades.get("aplus") or {}).get("by_condition") or {}).get(cond_today or "") or {}
    if (ap_c.get("n") or 0) >= 5 and ap_c.get("win_rate") is not None and ap_c["win_rate"] < tested_ap - 0.15:
        out.append({"key": f"aplus_condition:{cond_today}", "title": f"A+ setups weak in today's market ({cond_today})",
                    "measure": f"{ap_c.get('wins')} of {ap_c['n']} ({_pct(ap_c['win_rate'])}) vs {_pct(tested_ap)} tested"})
    # Dec 2, 2026 (the owner: close any gaps): every other line a review used to print and leave is tracked too
    ex = extra or {}
    if ex.get("overnight_flags"):
        out.append({"key": "overnight_shift", "title": "Trading since the night session differs from before it",
                    "measure": "; ".join(ex["overnight_flags"][:4])})
    for name, label, conds in ex.get("all_weather_lag") or []:
        out.append({"key": f"all_weather_lag:{name}", "title": f"{label} tested all-weather but lags live",
                    "measure": "its own record lags in " + " and ".join(conds)})
    if ex.get("feature_gaps"):
        out.append({"key": "winners_vs_losers", "title": "Winners and losers differ on a reading the desk already has",
                    "measure": "; ".join(ex["feature_gaps"][:4])})
    if ex.get("close_through"):
        out.append({"key": "close_orders_unfilled", "title": "Buy-near-the-close orders not filled although the close was at or under the price",
                    "measure": f"{ex['close_through']} line(s) in the portfolio record"})
    lp = ex.get("last_promotion")
    if lp and t:
        gap = (dt.date.fromisoformat(t[:10]) - dt.date.fromisoformat(lp)).days
        if gap >= PIPELINE_DAYS:
            out.append({"key": "research_pipeline", "title": "No research idea has passed the promotion check lately",
                        "measure": f"last promotion {lp}, {gap} days ago, with up to five ideas tested every trading day"})
    # Dec 3, 2026 (the owner: "identify any opportunities and optimizations that haven't been utilized"): the account's
    # growth is tracked the same way, weak spots and unused opportunities alike (engine/growth.py flags)
    for f_ in ex.get("growth_flags") or []:
        if f_.get("key") and f_.get("title"):
            out.append({"key": f_["key"], "title": f_["title"], "measure": f_.get("measure") or "", "kind": f_.get("kind") or "weak spot"})
    return out


def _new_doc():
    return {"id": "weakspots", "items": {}, "closed": []}


def update(prev: dict | None, found: list, today) -> tuple[dict, dict]:
    """Today's review: open what is new, count review days, reopen a monitored weak spot whose re-check date came,
    close what cleared CLOSE_DAYS reviews in a row. Returns (doc, summary for the journal)."""
    doc = json.loads(json.dumps(prev)) if prev else _new_doc()
    doc.setdefault("items", {})
    doc.setdefault("closed", [])
    t = today.isoformat() if hasattr(today, "isoformat") else str(today)[:10]
    seen = {f["key"] for f in found}
    for f in found:
        it = doc["items"].get(f["key"])
        if it is None:
            it = doc["items"][f["key"]] = {"key": f["key"], "title": f["title"], "first_seen": t, "days_open": 0,
                                           "status": "open", "findings": [], "actions": [], "history": []}
        if it.get("last_seen") != t:
            it["days_open"] = int(it.get("days_open") or 0) + 1
        it.update(title=f["title"], last_seen=t, measure=f["measure"], clear_days=0)
        if f.get("kind"):
            it["kind"] = f["kind"]
        hist = [h for h in it.get("history") or [] if h.get("date") != t]      # a second run on a day replaces its entry
        it["history"] = hist[-(HISTORY - 1):] + [{"date": t, "measure": f["measure"]}]
        if it.get("status") in ("monitoring", "fixed") and it.get("recheck") and str(it["recheck"]) <= t:
            it["status"] = "open"            # the re-check date came and the weakness is still there: look again
            it["reopened"] = t
    for key, it in list(doc["items"].items()):
        if key in seen:
            continue
        if it.get("last_cleared") != t:
            it["clear_days"] = int(it.get("clear_days") or 0) + 1
            it["last_cleared"] = t
        if it["clear_days"] >= CLOSE_DAYS:
            it["status"] = "closed"
            it["closed"] = t
            doc["closed"] = (doc["closed"] + [it])[-CLOSED_KEEP:]
            del doc["items"][key]
    doc["updated"] = t
    return doc, summary(doc, t)


def _since(it):
    return it.get("reopened") or it.get("first_seen") or ""


def stale_days(it) -> int:
    """Review days this weak spot was seen, since it was opened or reopened, after the last finding recorded on it:
    0 means it was worked on today (or it is waiting for its re-check date)."""
    if it.get("status") not in ("open", "studying"):
        return 0
    since = _since(it)
    last = max([str(x.get("at", ""))[:10] for x in it.get("findings") or [] if str(x.get("at", ""))[:10] >= since] or [""])
    return sum(1 for h in it.get("history") or [] if h.get("date", "") >= since and h.get("date", "") > last)


def needs_study(it, t=None) -> bool:
    """Open or still being studied, and nothing recorded on it today: the review works on it now."""
    return stale_days(it) >= 1


def summary(doc: dict, t: str) -> dict:
    items = []
    esc = []
    for it in sorted(doc.get("items", {}).values(), key=lambda x: (x.get("first_seen") or "", x["key"])):
        if it.get("clear_days"):
            continue                          # not seen today; it closes after CLOSE_DAYS clear reviews
        ns = needs_study(it, t)
        last_f = (it.get("findings") or [{}])[-1].get("text")
        last_a = (it.get("actions") or [{}])[-1].get("text")
        items.append({"key": it["key"], "title": it["title"], "kind": it.get("kind") or "weak spot", "first_seen": it.get("first_seen"),
                      "days_open": it.get("days_open"), "status": it.get("status"), "measure": it.get("measure"),
                      "recheck": it.get("recheck"), "needs_study": ns, "finding": last_f, "action": last_a})
        sd_ = stale_days(it)
        if sd_ >= ESCALATE_DAYS:
            esc.append(f"Weak spot left {sd_} review days with nothing found or done: {it['title']} "
                       f"({it.get('measure')}); first seen {it.get('first_seen')}.")
    def one(i):
        return (f"{i['title']} ({i['measure']}; open {i['days_open']} review day(s), {i['status']}"
                + (", to study today" if i["needs_study"] else (f", re-check {i['recheck']}" if i.get("recheck") else "")) + ")")
    weak = [i for i in items if i["kind"] != "opportunity"]
    opp = [i for i in items if i["kind"] == "opportunity"]
    parts = []
    if weak:
        parts.append("Weak spots the desk is working on: " + "; ".join(one(i) for i in weak) + ".")
    if opp:
        parts.append("Opportunities the desk is working on: " + "; ".join(one(i) for i in opp) + ".")
    return {"open": items, "escalations": esc, "line": " ".join(parts) or None}


def act(doc: dict, key: str, finding: str, action: str, status: str, recheck: str | None, now, by: str = "daily review") -> dict:
    if key not in doc.get("items", {}):
        raise SystemExit(f"no open weak spot {key!r}; open ones: {', '.join(doc.get('items', {})) or 'none'}")
    if status not in ("fixed", "monitoring", "studying"):
        raise SystemExit("status must be fixed, monitoring or studying")
    if not finding.strip() or not action.strip():
        raise SystemExit("a finding and an action are both needed: what the evidence shows, and what was done about it")
    at = now.isoformat(timespec="seconds") if hasattr(now, "isoformat") else str(now)
    day = at[:10]
    if status in ("fixed", "monitoring"):
        latest = (dt.date.fromisoformat(day) + dt.timedelta(days=RECHECK_MAX_DAYS)).isoformat()
        recheck = min(recheck or latest, latest)
        if recheck <= day:
            raise SystemExit("the re-check date must be after today")
    it = doc["items"][key]
    it["findings"] = ((it.get("findings") or []) + [{"at": at, "by": by, "text": finding.strip()[:1200]}])[-NOTES:]
    it["actions"] = ((it.get("actions") or []) + [{"at": at, "by": by, "text": action.strip()[:1200], "status": status}])[-NOTES:]
    it["status"] = status
    it["recheck"] = recheck if status in ("fixed", "monitoring") else None
    return doc


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["show", "act"])
    ap.add_argument("--doc", required=True, help="learning/weakspots.json (the daily review writes it to out/docs/learning/)")
    ap.add_argument("--key")
    ap.add_argument("--finding", default="")
    ap.add_argument("--action", default="")
    ap.add_argument("--status", default="monitoring")
    ap.add_argument("--recheck", default=None)
    ap.add_argument("--by", default="daily review")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    p = pathlib.Path(a.doc)
    doc = json.loads(p.read_text()) if p.exists() else _new_doc()
    from . import calendar as cal
    now = cal.now_pt()
    if a.cmd == "show":
        s = summary(doc, now.date().isoformat())
        print(json.dumps(s, indent=1))
        return
    doc = act(doc, a.key, a.finding, a.action, a.status, a.recheck, now, a.by)
    out = pathlib.Path(a.out)
    d = out / "docs" / "learning" / "weakspots.json"
    d.parent.mkdir(parents=True, exist_ok=True)
    d.write_text(json.dumps(doc, default=str))
    p.write_text(json.dumps(doc, default=str))      # several acts in one run build on each other
    w = [{"op": "set", "collection": "learning", "doc_id": "weakspots", "file_path": str(d.resolve()),
          "if_version": "VERSION_OF_learning/weakspots (get it first)"}]
    (out / "writes.json").write_text(json.dumps([w], indent=1))
    print(f"Recorded on {a.key}: {a.status}" + (f", re-check {doc['items'][a.key]['recheck']}" if doc['items'][a.key].get('recheck') else "")
          + f". Write {out / 'writes.json'} (engine.writes show). Next act: --doc {d}")


if __name__ == "__main__":
    main()
