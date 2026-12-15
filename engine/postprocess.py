"""Apply the scan session's news checks to a finished scan's output.

    python -m engine.postprocess --out <scan-out-dir> --state <state-dir> --news "NVDA=clean" "XYZ=caution:Analyst downgrade" "ABC=avoid:Agreed to be acquired"

Post-close / pre-close scans (new setups):
* clean   -> news_check "clean"
* caution -> news_check "caution", note, score -8 (dropped if it falls below the A+ cut-off)
* avoid   -> setup removed (doc file, write entry and digest line)
Pre-market scans (today's orders and open positions):
* avoid on a pending order   -> CANCEL: the order is withdrawn on the dashboard
* caution on a pending order -> CAUTION line, order kept
* avoid / caution on an open position -> REVIEW line
Open positions (Dec 9, 2026: the news call on a held stock is the desk's, never the owner's):
* sell -> the desk's SELL: an exit alert, the position's status says when to sell, the card shows it
* hold -> the desk's HOLD: news noted, the plan stays (caution / avoid on a position are read as hold)
On a new setup, sell counts as avoid and hold as caution; on a pending order, sell cancels it.
Then re-ranks, refreshes the alert overlay (alerts that already exist on the dashboard), the
digest, the scan document, the Scan-now progress record and writes.json so everything agrees.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import re

from .scan import (FEATURED, PER_SECTOR, PER_STRATEGY, PLACE_FIRST, _utc_now, build_overlay, feature_block,
                   is_optional_note, optional_note, email_headline, fit_scan_doc, load_params, make_digest, mark_caution, run_done_doc, write_news_files)
from .portfolio import load_state
from . import calendar as cal


VERDICT_RE = re.compile(r"^\s*(clean|caution|avoid|unverified|hold|sell)\s*(?:@\s*(\d{4}-\d{2}-\d{2}))?\s*$", re.IGNORECASE)


def _verdicts(news: list[str], today: dt.date | None = None) -> tuple[dict, dict]:
    """{TICKER: (kind, note)} and {TICKER: date of the newest dated headline read}.

    A verdict is written TICKER=kind@YYYY-MM-DD:note. Nov 23, 2026: the pre-market check marked eight positions clean
    after searches that returned only quote pages, so "clean" meant "nothing seen", not "read and nothing material".
    Clean now needs the date of the newest dated headline actually read; without it (or with a date in the future,
    or a word the scanner doesn't know) the verdict is recorded as unverified: shown as not verified, never as clean."""
    today = today or cal.now_pt().date()
    out, through = {}, {}
    for item in news:
        if "=" not in item:
            continue
        tk, rest = item.split("=", 1)
        tk = tk.strip().upper()
        head, _, note = rest.partition(":")
        note = note.strip() or None
        m = VERDICT_RE.match(head)
        if not m:
            out[tk] = ("unverified", f"unrecognized verdict '{head.strip()[:30]}'" + (f": {note}" if note else ""))
            continue
        kind, when = m.group(1).lower(), m.group(2)
        d = None
        if when:
            try:
                d = dt.date.fromisoformat(when)
            except ValueError:
                d = None
        if d and d > today + dt.timedelta(days=1):
            d = None
        if kind == "clean" and d is None:
            kind, note = "unverified", (note + "; " if note else "") + "no dated headline was cited, so it is not a clean verdict"
        if d:
            through[tk] = d.isoformat()
        out[tk] = (kind, note)
    return out, through


SEVERITY = {"clean": 0, "unverified": 0, "hold": 1, "caution": 1, "avoid": 2, "sell": 3}
POSITION_NEWS_ISSUE = "News not verified on open position"
POSITION_NEWS_FRESH_DAYS = 7
# Version of the verdict rules in the scan prompts. Verdicts given under older rules are not carried
# forward (v1 marked sector selloffs as caution; v2 judges company-specific news only).
NEWS_RULES = 2
_FROM = re.compile(r"\s*\(from the [^()]* news check\)")



# Dec 3, 2026 (the owner: "please fix this and make sure it never happens again"): the 5:23 AM pre-market check sent
# two things as a scan problem that the run had already handled with nothing lost: the data branch was re-cloned and
# had today's prices, and one news page was refused and the same story read from another site. A run problem is
# something that cost the scan a result. These two kinds are recorded as notes instead, and only when the engine's
# own measurements agree: the price data is current, and no ticker's news ended unverified.
_PAGE_FAIL = re.compile(r"rate.?limit|refus|paywall|block|forbidden|\b40[13]\b|\b429\b|timed? ?out|could ?n.t (?:be )?(?:open|fetch|load)", re.I)
_OTHER_SRC = re.compile(r"instead|another (?:source|site|page)|other source|elsewhere|same story", re.I)
_NEWS_WORD = re.compile(r"news|page|article|headline|story|site", re.I)
_UNVERIFIED = re.compile(r"unverified|not verified|no dated", re.I)
_RECLONE = re.compile(r"re-?clon|cloned (?:it )?again|fetched (?:it )?again", re.I)
_FRESH = re.compile(r"fresh|today.s|current", re.I)


def handled_note(text: str, scan: dict, verdicts: dict | None = None) -> bool:
    data_ok = (scan.get("data") or {}).get("status") in (None, "ok")
    unverified = [k for k, v in (verdicts or {}).items() if v and v[0] == "unverified"] or (scan.get("news_unverified") or [])
    # one sentence can carry both (the Dec 3 one did): each part it mentions must be a handled one
    parts = [s for s in re.split(r"(?<=[.])\s+", text) if s.strip()]
    kinds = set()
    for s in parts:
        if _RECLONE.search(s) or re.search(r"data branch|pre-?market prices|premarket_asof|intraday_asof", s, re.I):
            kinds.add("data")
        elif _PAGE_FAIL.search(s) and _NEWS_WORD.search(s):
            kinds.add("page")
        elif re.search(r"scan still finished|results are complete|tell claude", s, re.I):
            continue
        else:
            kinds.add("other")
    if not kinds or "other" in kinds:
        return False
    if "data" in kinds and not (_RECLONE.search(text) and _FRESH.search(text) and data_ok):
        return False
    if "page" in kinds and not (_OTHER_SRC.search(text) and not _UNVERIFIED.search(text) and not unverified):
        return False
    return True

def prior_verdicts(state: dict | None, session_day) -> dict:
    """Caution / avoid verdicts that earlier scans for the same session already gave (newest first)."""
    out = {}
    scans = sorted((v["doc"] for v in ((state or {}).get("scans") or {}).values()),
                   key=lambda d: str(d.get("started_at", "")), reverse=True)
    for sc in scans:
        if str(sc.get("session_day")) != str(session_day) or sc.get("status") == "failed":
            continue
        if int(sc.get("news_rules") or 1) < NEWS_RULES:
            continue  # judged under older rules
        try:
            when = dt.datetime.fromisoformat(sc["started_at"]).strftime("%-I:%M %p").lower()
        except Exception:
            when = "earlier"
        found = []
        for d in sc.get("news_dropped") or []:
            r = str(d.get("reason") or "")
            if r.startswith("score fell below A+ after news caution:"):
                found.append((d["ticker"], "caution", r.split(":", 1)[1].strip()))
            else:
                found.append((d["ticker"], "avoid", r))
        for aid, u in (sc.get("alert_updates") or {}).items():
            if u.get("news_check") == "caution":
                tk = u.get("ticker") or (aid.split("_")[2] if aid.count("_") >= 3 else None)
                if tk:
                    found.append((tk, "caution", u.get("news_note") or "notable news"))
        # news on open positions too (Nov 13: the 6:22 AM check flagged ILMN, the 6:27 AM re-run dropped it)
        for x in sc.get("position_news") or []:
            # only news found in this session: a post-close scan (next session) carries the day's news forward until
            # the next pre-market check re-judges it, and that carried copy must not stop the re-check clearing it
            if str(x.get("found_session") or sc.get("session_day")) != str(session_day):
                continue
            if x.get("ticker") and x.get("verdict") in ("caution", "avoid", "hold", "sell"):
                found.append((x["ticker"], x["verdict"], x.get("reason") or "notable news"))
        for tk, kind, note in found:
            tk = str(tk).upper()
            note = str(note or "").strip() or "notable news"
            first = _FROM.search(note)  # keep the check that first found it when it was carried before
            note = (_FROM.sub("", note).strip() or "notable news") + (first.group(0) if first else f" (from the {when} news check)")
            if tk not in out or SEVERITY[kind] > SEVERITY[out[tk][0]]:
                out[tk] = (kind, note)
    return out


def _scans_newest_first(state):
    return sorted((v["doc"] for v in ((state or {}).get("scans") or {}).values()),
                  key=lambda d: str(d.get("started_at", "")), reverse=True)


PRIOR_READ_DAYS = 3


def prior_position_reads(state: dict | None, held, now_iso: str | None = None) -> dict:
    """For each held ticker, the newest "clean through" date an earlier check (last PRIOR_READ_DAYS days) read.

    Dec 1, 2026: the 5:21 AM check read ALLE's news through Nov 30; the 2:07 PM check ran all of its searches and
    found nothing newer than Nov 5, so the card went from "through Nov 30" back to "through Nov 5". Search results
    vary from run to run; a newer read that a later check doesn't contradict stays."""
    held = {str(t).upper() for t in held or []}
    try:
        cutoff = (dt.datetime.fromisoformat(now_iso) - dt.timedelta(days=PRIOR_READ_DAYS)).isoformat() if now_iso else ""
    except Exception:
        cutoff = ""
    out = {}
    for sc in _scans_newest_first(state):
        if sc.get("status") in ("failed", "closed") or str(sc.get("started_at", "")) < cutoff:
            continue
        for tk, st in (sc.get("position_news_status") or {}).items():
            tk = str(tk).upper()
            if tk in held and isinstance(st, dict) and st.get("status") == "clean" and st.get("through") \
                    and str(st["through"]) > str((out.get(tk) or {}).get("through", "")):
                out[tk] = {"through": str(st["through"])[:10], "note": st.get("note"), "at": sc.get("started_at")}
    return out


def carried_position_news(state: dict | None, held) -> list[dict]:
    """News on positions still held, from the newest scan that news-checked each one (or carries news on it).

    A caution or avoid stays until a later news check looks at that stock again: the next pre-market check
    re-judges every open position. Nov 13: the 2:07 PM post-close scan (Monday's session) checked only new
    setups, so a same-session rule dropped Friday's ILMN caution although nothing had re-checked ILMN."""
    held = {str(t).upper() for t in held or []}
    scans = [sc for sc in _scans_newest_first(state) if sc.get("status") not in ("failed", "closed")]
    out, done = [], set()
    for sc in scans:
        pn = {str(x.get("ticker", "")).upper(): x for x in sc.get("position_news") or []}
        checked = {str(t).upper() for t in sc.get("news_checked") or []} if int(sc.get("news_rules") or 1) >= NEWS_RULES else set()
        for tk in sorted(held - done):
            x = pn.get(tk)
            if not x and tk not in checked:
                continue
            done.add(tk)
            if not x or x.get("verdict") not in ("caution", "avoid", "hold", "sell"):
                continue  # re-checked and nothing found
            reason = str(x.get("reason") or "notable news").strip()
            found_at, found_session = x.get("found_at"), x.get("found_session")
            if not found_at:  # older scans: the first check of that session that flagged it
                found_at = sc.get("started_at")
                for o in reversed(scans):
                    y = next((z for z in o.get("position_news") or [] if str(z.get("ticker", "")).upper() == tk), None)
                    if str(o.get("session_day")) == str(sc.get("session_day")) and y and y.get("verdict") == x.get("verdict"):
                        found_at = o.get("started_at")
                        break
            found_session = found_session or sc.get("session_day")
            if not _FROM.search(reason):
                try:
                    reason += f" (from the {dt.datetime.fromisoformat(found_at).strftime('%-I:%M %p').lower()} news check)"
                except Exception:
                    pass
            out.append({"ticker": tk, "verdict": x["verdict"], "reason": reason, "found_at": found_at,
                        "found_session": str(found_session)})
    return out


def apply(out_dir: str, news: list[str], state_dir: str | None = None, issues: list[str] | None = None) -> dict:
    out = pathlib.Path(out_dir)
    sj = json.loads((out / "scan.json").read_text())
    scan, entries, ctx = sj["scan"], sj["entries"], sj.get("ctx") or {}
    state = load_state(state_dir) if state_dir else None
    P = load_params(state, None) if state else None
    cutoff = (P or {}).get("grading", {}).get("aplus_score", 80) if P else scan.get("aplus_cutoff", 80)
    # a weekly top-up is judged against its own bar (it sits below the A+ bar by design)
    tu_floor = float(((P or {}).get("grading") or {}).get("topup_floor") or (scan.get("topup_pace") or {}).get("floor") or 0)
    try:
        _today = dt.date.fromisoformat(str(scan.get("started_at"))[:10])
    except Exception:
        _today = None
    verdicts, through = _verdicts(news, _today)
    names_ = scan.get("news_names") or {}
    # a later check of the same session never softens an earlier caution or avoid (win rate first)
    kept_prior = []
    for tk, (kind, note) in prior_verdicts(state, scan.get("session_day")).items():
        cur = verdicts.get(tk)
        if cur is None or SEVERITY.get(cur[0], 0) < SEVERITY[kind]:
            verdicts[tk] = (kind, note)
            kept_prior.append(tk)
    kept, dropped = [], []
    for e in entries:
        v = verdicts.get(e["ticker"].upper())
        if v is None:
            kept.append(e)
            continue
        kind, note = v
        kind = {"sell": "avoid", "hold": "caution"}.get(kind, kind)
        is_tu = bool(e.get("topup_note")) or e.get("grade_kind") == "topup"
        if kind == "avoid":
            dropped.append({"ticker": e["ticker"], "reason": note or "news risk", "topup": is_tu})
            continue
        if kind == "caution":
            e["news_check"], e["news_note"] = "caution", note
            e["score"] = round(float(e["score"]) - 8, 1)
            bar = tu_floor if is_tu else cutoff
            if e["score"] < bar:
                dropped.append({"ticker": e["ticker"], "topup": is_tu, "reason":
                                (f"score fell below the weekly top-up bar after news caution: {note}" if is_tu
                                 else f"score fell below A+ after news caution: {note}")})
                continue
        elif kind == "unverified":
            e["news_check"] = "unverified"
            e["news_note"] = f"no dated headline found ({note}): read the headlines yourself before placing it" if note else \
                "no dated headline found: read the headlines yourself before placing it"
        else:
            e["news_check"] = "clean"
            e["news_note"] = f"headlines read through {through[e['ticker'].upper()]}" + (f": {note}" if note else "") \
                if e["ticker"].upper() in through else note
        kept.append(e)
    # pre-market: news on today's orders and open positions
    for c in scan.get("premarket_checks") or []:
        tk_ = str(c.get("ticker", "")).upper()
        v = verdicts.get(tk_)
        if not v:
            continue
        c["news"] = {"status": v[0], "through": through.get(tk_), "note": v[1]}
        if v[0] in ("clean", "unverified"):
            continue
        kind, note = v
        if kind in ("avoid", "sell"):
            c.update(verdict="cancel", text=f"News: {note or 'material news'}. Cancel today's order.")
        elif c.get("verdict") != "cancel":
            c.update(verdict="caution", text=f"News: {note or 'notable news'}. Check it before letting the order fill.")
    carried = {str(x.get("ticker", "")).upper(): x for x in scan.get("position_news") or []}
    pos_news = []
    for pos in scan.get("positions") or []:
        tk = str(pos.get("ticker", "")).upper()
        v = verdicts.get(tk)
        if v and v[0] in ("avoid", "caution", "hold", "sell"):
            kind_ = "sell" if v[0] == "sell" else "hold"   # a held stock gets the desk's call, never a flag
            old = carried.get(tk)
            # Dec 15, 2026: a re-check with new findings is dated by this run ("What the Thu Dec 10 news check found:
            # ... (Dec 15)" mixed two checks); the same finding keeps the date it was first found
            same = old if old and old.get("verdict") == kind_ and str(old.get("reason") or "") == str(v[1] or "material news") else {}
            pos_news.append({"ticker": pos["ticker"], "verdict": kind_, "reason": v[1] or "material news",
                             "found_at": same.get("found_at") or scan.get("started_at"),
                             "found_session": str(same.get("found_session") or scan.get("session_day"))})
        elif v is None and tk in carried:
            pos_news.append(carried[tk])  # not checked in this run: what an earlier check found stays
    if pos_news or carried:
        scan["position_news"] = pos_news
    from .monitor import apply_news_sell, clear_news_sell
    from .scan import signal_counts
    sells = {str(x.get("ticker", "")).upper(): x for x in pos_news if x.get("verdict") == "sell"}
    changed = False
    for p_ in scan.get("positions") or []:
        tk_ = str(p_.get("ticker", "")).upper()
        if tk_ in sells:
            changed |= apply_news_sell(p_, sells[tk_].get("reason"), scan.get("mode"))
        elif tk_ in verdicts:   # this run checked it again and did not call SELL
            changed |= clear_news_sell(p_)
    if changed:
        scan.setdefault("counts", {}).update(signal_counts(scan.get("positions") or []))
    # every open position's news status for this run (the email prints it under each position, the dashboard on
    # its card): read through a date, not verified, an ETF, or not checked by this run
    names = scan.get("news_names") or {}
    if scan.get("mode") == "premarket" or any(str(p.get("ticker", "")).upper() in verdicts for p in scan.get("positions") or []):
        pst = {}
        for pos in scan.get("positions") or []:
            tk = str(pos.get("ticker", "")).upper()
            v = verdicts.get(tk)
            if (names.get(tk) or [None, "stock"])[1] == "etf":
                pst[tk] = {"status": "etf"}
            elif v:
                pst[tk] = {"status": v[0], "through": through.get(tk), "note": v[1]}
                prior = (scan.get("position_news_prior") or {}).get(tk)
                if v[0] == "clean" and prior and str(prior.get("through")) > str(through.get(tk) or ""):
                    try:
                        when = dt.datetime.fromisoformat(prior["at"]).strftime("%a %-I:%M %p").replace("AM", "am").replace("PM", "pm")
                    except Exception:
                        when = "an earlier"
                    pst[tk] = {"status": "clean", "through": prior["through"], "carried_from": prior.get("at"),
                               "note": f"{prior.get('note') or 'nothing material'} (read by the {when} check; this check "
                                       f"found nothing newer than {through.get(tk)})"}
            else:
                pst[tk] = {"status": "not_checked"}
        scan["position_news_status"] = pst
    # re-rank on the news-adjusted scores. Every kept setup competes for the top 8 again, so a setup that was
    # only "also qualified" (sector cap or outside the top 8) moves up when the news check drops one ahead of it.
    if all("sector_key" in e for e in kept):
        held = dict(ctx.get("held_sectors") or {})
        feat, extra, fsec, fstrat = [], [], {}, {}
        for e in sorted(kept, key=lambda e: -float(e["score"])):
            sk = e.get("sector_key")
            blocked = feature_block(sk, e.get("strategy"), len(feat), held, fsec, fstrat, e.get("strategy_label"))
            if blocked is None:
                feat.append(e)
                e.pop("also_qualified", None)
                if is_optional_note(e.get("capacity_note")):
                    e.pop("capacity_note", None)
                if sk:
                    fsec[sk] = fsec.get(sk, 0) + 1
                if e.get("strategy"):
                    fstrat[e["strategy"]] = fstrat.get(e["strategy"], 0) + 1
            else:
                e["also_qualified"], e["rank"] = True, None
                e.pop("place_first", None)
                e["capacity_note"] = optional_note(blocked)
                extra.append(e)
        kept = feat + extra
    feat = sorted([e for e in kept if not e.get("also_qualified")], key=lambda e: -float(e["score"]))
    max_open = int(((P or {}).get("risk") or {}).get("max_open", 5))
    if state:
        try:
            max_open = int(state["settings"].get("max_open_positions", max_open))
        except Exception:
            pass
    cap_left = max(0, max_open - int(scan.get("funds", {}).get("open_count", 0)))
    for i, e in enumerate(feat, 1):
        e["rank"] = i
        if i <= PLACE_FIRST:
            e["place_first"] = True
        else:
            e.pop("place_first", None)
        if i > cap_left:
            e["capacity_note"] = (f"Ranked #{i} tonight and you have {cap_left} free position slot(s). Place it only "
                                  "if you skip a higher-ranked setup, or once a position closes.")
        elif str(e.get("capacity_note", "")).startswith("Ranked #"):
            e.pop("capacity_note", None)
    kept = feat + [e for e in kept if e.get("also_qualified")]
    keep_ids = {e["id"] for e in kept}
    drop_ids = {e["id"] for e in entries} - keep_ids
    # rewrite alert docs
    for e in entries:
        p = out / "docs" / "alerts" / f"{e['id']}.json"
        if e["id"] in drop_ids:
            p.unlink(missing_ok=True)
        elif p.exists():
            p.write_text(json.dumps(e, default=str))
    chunks = json.loads((out / "writes.json").read_text())
    flat = [w for ch in chunks for w in ch if not (w["collection"] == "alerts" and w["doc_id"] in drop_ids)]
    # scan doc, overlay for alerts that already exist, digest
    scan["counts"]["aplus"] = len(kept)
    scan["counts"]["topups"] = sum(1 for e in kept if e.get("topup_note"))
    # setups the news check dropped tonight no longer count toward the week (they were counted when the scan ran)
    new_drop = [e for e in entries if e["id"] in drop_ids and e["id"] not in set(scan.get("news_dropped_ids") or [])]
    d_tu = sum(1 for e in new_drop if e.get("topup_note") or e.get("grade_kind") == "topup")
    d_ap = len(new_drop) - d_tu
    if d_tu or d_ap:
        c_ = scan["counts"]
        c_["week_topups"] = max(0, int(c_.get("week_topups") or 0) - d_tu)
        c_["week_aplus"] = max(0, int(c_.get("week_aplus") or 0) - d_ap)
        tp_ = scan.get("topup_pace")
        if tp_ and d_tu:
            tp_["sent"] = max(0, int(tp_.get("sent") or 0) - d_tu)
            tp_["dropped_by_news"] = int(tp_.get("dropped_by_news") or 0) + d_tu
        scan["news_dropped_ids"] = sorted(set(scan.get("news_dropped_ids") or []) | {e["id"] for e in new_drop})
    # a second run on the same output (for example to add a run problem) keeps what the first one dropped
    seen_ = {d["ticker"] for d in dropped}
    scan["news_dropped"] = [d for d in (scan.get("news_dropped") or []) if d.get("ticker") not in seen_] + dropped
    scan["news_checked"] = sorted(verdicts)
    scan["news_rules"] = NEWS_RULES
    # anything that went wrong in the run itself (a step that failed and needed a fallback or a retry, a fix
    # made to the code, results that had to be resent): shown first in the email, the headline and the dashboard
    for t in issues or []:
        t = " ".join(str(t).split())[:400]
        if not t:
            continue
        if handled_note(t, scan, verdicts):
            # a retry that worked: kept on the record and in the email as a note, not raised as a problem
            if t not in scan.setdefault("run_notes", []):
                scan["run_notes"].append(t)
                scan["notes"] = list(scan.get("notes") or []) + [f"Handled during the run: {t}"]
            continue
        if t not in scan.setdefault("run_issues", []):
            scan["run_issues"].append(t)
    # Dec 1, 2026: an open position whose news could not be verified is a failed step, never a quiet line in the
    # email: it is a run problem (red banner, headline, phone alert) until a check reads its news. Recomputed on every
    # call, so a retry that reads it clears it.
    scan["run_issues"] = [t for t in scan.get("run_issues") or [] if not str(t).startswith(POSITION_NEWS_ISSUE)]
    if verdicts:
        held = [str(p.get("ticker", "")).upper() for p in scan.get("positions") or []]
        bad = [tk for tk in held if (names_.get(tk) or [None, "stock"])[1] != "etf"
               and (tk not in verdicts or verdicts[tk][0] == "unverified")]
        if bad:
            scan["run_issues"].append(f"{POSITION_NEWS_ISSUE} {', '.join(bad)}: no dated item about the company was found "
                                      "after its searches. Read the headlines yourself before acting, and tell Claude in "
                                      "the Swing Desk chat so the check is fixed.")
    if kept_prior:
        scan["news_kept_from_earlier"] = sorted(kept_prior)
    if ctx:
        prev_au = scan.get("alert_updates") or {}
        au = build_overlay(scan, kept, ctx, (state or {}).get("alerts"))
        for k, u in prev_au.items():  # withdrawals the scan carried forward from earlier scans stay carried
            if isinstance(u, dict) and u.get("carried") and k not in au:
                au[k] = u
        scan["alert_updates"] = au
    now = cal.now_pt()
    try:
        now = dt.datetime.fromisoformat(scan["started_at"])
    except Exception:
        pass
    P2 = P or {"risk": {"max_open": scan.get("funds", {}).get("max_open", 5)}, "grading": {"min_week": 3}}
    digest = make_digest(scan, kept, scan.get("positions", []), scan.get("near_misses", []),
                         scan.get("premarket_checks", []), scan["counts"].get("week_aplus", len(kept)), P2, now)
    if scan["news_dropped"]:
        digest += "\n\nDropped after news check: " + "; ".join(f"{d['ticker']} ({d['reason']})" for d in scan["news_dropped"])
    digest = mark_caution(digest)
    scan["digest"] = digest
    scan.pop("digest_condensed", None)

    def _small(n):
        d = make_digest(scan, kept, scan.get("positions", []), scan.get("near_misses", []),
                        scan.get("premarket_checks", []), scan["counts"].get("week_aplus", len(kept)), P2, now, n)
        if scan["news_dropped"]:
            d += "\n\nDropped after news check: " + "; ".join(f"{x['ticker']} ({x['reason']})" for x in scan["news_dropped"])
        return mark_caution(d)
    scan = fit_scan_doc(scan, _small)
    plan = write_news_files(out, scan, kept)
    plan_tk = [i["ticker"] for i in plan["items"]]
    scan["news_unverified"] = [t for t in plan_tk if t not in verdicts or verdicts[t][0] == "unverified"] if verdicts or plan_tk else []
    (out / "docs" / "scans" / f"{scan['id']}.json").write_text(json.dumps(scan, default=str))
    if scan.get("run_token"):
        rp = out / "docs" / "runs" / f"{scan['run_token']}-s6.json"
        if rp.exists():
            rp.write_text(json.dumps(run_done_doc(scan, scan["run_token"], _utc_now()), default=str))
    (out / "digest.md").write_text(digest)
    (out / "headline.txt").write_text(email_headline(scan))
    (out / "scan.json").write_text(json.dumps({"scan": scan, "entries": kept, "ctx": ctx}, indent=1, default=str))
    chunks = [flat[i:i + 45] for i in range(0, len(flat), 45)]
    (out / "writes.json").write_text(json.dumps(chunks, indent=1))
    missing = [t for t in plan_tk if t not in verdicts]
    # Dec 9, 2026: a held stock gets the desk's call, HOLD or SELL. A caution or avoid on one is sent back.
    held_tk = {str(p_.get("ticker", "")).upper() for p_ in scan.get("positions") or []}
    raw_kind = {str(a.split("=", 1)[0]).strip().upper(): (a.split("=", 1)[1].split("@")[0].split(":")[0].strip().lower()
                                                          if "=" in a else "") for a in news or []}
    no_call = [t for t in plan_tk if t in held_tk and raw_kind.get(t) in ("caution", "avoid")]
    res = {"kept": len(kept), "dropped": dropped, "writes": len(flat), "headline": email_headline(scan),
            "withdrawn": sum(1 for v in (scan.get("alert_updates") or {}).values() if v.get("withdrawn"))}
    if missing:
        res["NEWS_CHECK_MISSING"] = (f"These tickers in news_plan.json have no news verdict yet: {' '.join(missing)}. Check "
                                     "each one with its queries from news_plan.json, then run this command again with all "
                                     "verdicts (earlier ones included). A ticker with no dated headline gets TICKER=unverified:<why>.")
    if no_call:
        from .scan import POSITION_CALL
        res["NEWS_CHECK_MISSING"] = ((res.get("NEWS_CHECK_MISSING", "") + " ").lstrip() +
                                     f"{' '.join(no_call)}: open position, so caution or avoid is not an answer. "
                                     + POSITION_CALL + " Run this command again with every verdict (earlier ones included).")
    unv = [t for t in plan_tk if t in verdicts and verdicts[t][0] == "unverified"]
    if unv:
        deep = {i["ticker"]: i["queries"] for i in plan["items"] if i.get("deep") and i["ticker"] in unv}
        res["NEWS_UNVERIFIED"] = (f"No dated headline backs the verdict on: {' '.join(unv)}. They show as not verified in the "
                                  "email and on the dashboard. Run every query in news_plan.json for them that you haven't run (with "
                                  "WebSearch mode \"extended\" if the tool takes a mode); a date printed in a search "
                                  "result counts, so no article has to open. A dated company item counts too: a press "
                                  "release, an SEC filing with its filing date, a dividend notice with its date, an analyst "
                                  "rating change with its date, a quote page's dated headline list. Only then settle for "
                                  "unverified."
                                  + ("" if not deep else " These are positions or orders and must not be left unverified "
                                     "while any of their queries is unrun: " + "; ".join(
                                         f"{tk}: " + " | ".join(f'"{q}"' for q in qs) for tk, qs in deep.items()) + "."))
    # Dec 1, 2026 (12:27 PM pre-close): runs stopped at the first dated item, and cached quote pages put weeks-old
    # items first (ALLE read through Nov 5, RBLX Nov 17, XMTR Nov 6). A held stock whose newest item read is more than
    # POSITION_NEWS_FRESH_DAYS old goes back for its remaining queries, under NEWS_UNVERIFIED (the key every scan prompt
    # acts on). Its verdict stands if nothing newer turns up.
    held = {str(p.get("ticker", "")).upper() for p in scan.get("positions") or []}
    names_ = scan.get("news_names") or {}
    stale = {}
    for tk in plan_tk:
        if tk in held and (names_.get(tk) or [None, "stock"])[1] != "etf" and tk in verdicts \
                and verdicts[tk][0] != "unverified" and through.get(tk) and _today:
            eff = max(str(through[tk])[:10], str(((scan.get("position_news_prior") or {}).get(tk) or {}).get("through") or ""))
            d = dt.date.fromisoformat(eff)
            if (_today - d).days > POSITION_NEWS_FRESH_DAYS:
                stale[tk] = d.isoformat()
    if stale:
        msg = ("Newer news may exist for these positions, because the newest item you read is more than "
               f"{POSITION_NEWS_FRESH_DAYS} days old: " + ", ".join(f"{tk} (newest read {d})" for tk, d in stale.items())
               + ". For each, run its queries in news_plan.json that you haven't run (extended mode) and give the verdict "
               "with the newest dated item you find. If nothing newer turns up, send the same verdict again: it stands "
               "and is not unverified.")
        res["NEWS_UNVERIFIED"] = (res["NEWS_UNVERIFIED"] + " " + msg) if res.get("NEWS_UNVERIFIED") else msg
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--state", default=None)
    ap.add_argument("--news", nargs="*", default=[])
    ap.add_argument("--issue", action="append", default=[], help="a problem in this run, in plain words (repeatable)")
    a = ap.parse_args()
    print(json.dumps(apply(a.out, a.news, a.state, a.issue), indent=1))


if __name__ == "__main__":
    main()
