"""Everything that needs the owner, gathered for the Swing Desk chat twice a day.

The owner, Dec 4, 2026, 8:40 AM: "for all tasks related to this project, if there's anything that needs my attention
or feedback for any given day, make sure to summarize and put the details here in this chat. it doesn't make sense for
me to check every scheduled task. hence, make sure they are said in this chat so there's clear follow ups".

How it works. A digest run (a scheduled task at 6:13 PM PT every day) exports what the runs left in the
dashboard (`engine.export plan attention`: the last two days of scans and journal entries, two weeks of alerts, the
receipts, and the small learning documents), runs `python3 -m engine.attention digest`, and saves the result as one
small document, runs/attention-<date>-<morning|evening>. A check-in in the Swing Desk chat (6:27 PM) reads that
document, fixes the problems that are Claude's to fix, posts the rest for the owner and stamps it posted_at. A check-in
in the chat cannot repeat by itself: each one schedules the next evening's first, and a digest that finds yesterday's
summary never posted says so (CHAT CHECK-IN MISSING), so the digest run alerts the owner's phone.

What it gathers, the same things the dashboard's banners ask about (dashboard/index.html attentionBanner), plus what
only the owner can answer:
  needs_you   orders whose result is not recorded ("did it fill?"), exits waiting for him, stop raises to make at his
              broker (each with its new stop), days with more open than his settings allow, settings evidence that is
              his call, and questions asked in the chat (learning/questions) until he answers them;
  coming      notices that ask nothing yet, with their date: "Fri Dec 4 (today) is the last day of its hold window";
  problems    a scheduled run that did not run (and was not made up by the task that covers it), and problems inside the runs
              that are not marked fixed yet (scans' run_issues, the journal's issues, the chat's own receipts), and
              messages written for the Swing Desk chat ("Tell Claude in the Swing Desk chat");
  fixed       problems marked fixed (issues_resolved), once, one line per fix (its "short" text, else the fix's first
              sentence), so the owner sees what was done;
  today       the portfolio's own results and the week check, the setups sent, promotions and changes, weak spots
              worked on.
Every item has a stable key. An item that was in the previous digest is "still open", not new: an evening digest
always posts (a short all-clear when nothing needs him), a morning digest only when something new came up.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import pathlib
import re

from . import calendar as cal
from . import portfolio as PF

# Mirrors the dashboard's RUN_PLAN (dashboard/index.html): when each weekday run is due, from when a scan counts as
# that run, what makes a missed run up, and how long a run takes (a run is only "missed" once that had its time).
# Dec 14, 2026: five of the six backup checks were removed. From Nov 6 to Dec 14 (26 trading days, 6 weekends) no
# backup check ever had to run anything, and the one outage (Dec 11) stopped the backups with the runs. A missed run
# is now made up by the next task that already exists: "backup" is the time that task starts and "cover" names it.
#   pre-market check     its own backup check at 5:47 AM (nothing else runs before the open)
#   pre-close scan       the 12:47 PM late check (9:47 AM on a half day, a dated one-off): it sends every setup and
#                        position alert no earlier run sent today
#   post-close scan      the daily review (3:12 PM) runs the scan first when it is missing
#   daily review         the 5:37 PM snapshot run runs it when it has no finished mark (ops/snapshot_prompt.md step 8);
#                        if that fails too, the next daily review covers it (engine.docs)
#   weekly recalibration Sunday's 4:17 PM refresh runs it first when it is missing
#   Sunday refresh       the task starts a second time at 5:17 PM and runs only if the first start did not save (its own
#                        runs email the digest; a run cannot start another task)
RUNS = [
    {"key": "premarket", "label": "Pre-market check", "at": "05:17", "from": "05:05", "backup": "05:47", "dur": 20, "modes": ["premarket"]},
    {"key": "preclose", "label": "Pre-close exit scan", "at": "12:25", "from": "12:20", "backup": "12:47", "dur": 13,
     "cover": "the 12:47 PM late check", "late_covers": "12:40",
     "modes": ["preclose", "postclose"], "half": {"at": "09:20", "from": "09:15", "backup": "09:47", "cover": "the 9:47 AM late check", "late_covers": "09:40"}},
    # Dec 4, 2026: buy-near-the-close setups that qualify after the 12:25 PM scan; nothing after it (the close comes first)
    {"key": "preclose_late", "label": "Late pre-close check", "at": "12:47", "from": "12:40", "backup": "12:47", "dur": 13,
     "modes": ["preclose"], "late": True, "no_backup": True, "since": "2026-12-07",
     "half": {"at": "09:47", "from": "09:40", "backup": "09:47"}},    # a dated one-off on half days (calendar.HALF_DAY_LATE_CHECKS)
    {"key": "postclose", "label": "Post-close setup scan", "at": "14:05", "from": "13:55", "backup": "15:12", "dur": 45,
     "cover": "the daily review (3:12 PM)", "modes": ["postclose"], "half": {"from": "10:55"}},
    {"key": "learning", "label": "Daily learning review", "at": "15:12", "backup": "17:37", "dur": 60, "journal": True,
     "cover": "the 5:37 PM snapshot run"},
]
WEEKLY = {"key": "weekly", "label": "Weekly recalibration", "at": "10:14", "backup": "16:17", "dur": 105,
          "cover": "Sunday's 4:17 PM refresh"}
WEEKEND = {"key": "weekend", "label": "Weekend refresh of next week's setups", "at": "16:17", "from": "16:05",
           "backup": "17:17", "dur": 45, "cover": "its second start at 5:17 PM"}
MORNING_BEFORE = "12:00"      # a digest made before noon (PT) is the morning one
ASK_SESSIONS = 3              # an order never marked placed is asked about this many sessions (scan.UNMARKED_ASK_SESSIONS)
EXIT_SESSIONS = 3             # exits waiting for the owner: created within this many sessions
SETTING_KEYS = ("capacity", "risk_per_trade")   # weak-spot tracker items that are evidence on the owner's own settings
MODE_LABEL = {"premarket": "Pre-market", "preclose": "Pre-close", "postclose": "Post-close", "manual": "Manual",
              "weekly": "Recalibration", "learning": "Learning"}


# ----------------------------------------------------------------------------- reading the export
def _docs(state_dir, name) -> list:
    return [v["doc"] for v in PF.load_collection(state_dir, name).values()]


def _doc(state_dir, coll, did) -> dict:
    return (PF.load_collection(state_dir, coll).get(did) or {}).get("doc") or {}


def _pt(ts) -> dt.datetime | None:
    try:
        t = dt.datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        return t.astimezone(cal.PT) if t.tzinfo else t.replace(tzinfo=cal.PT)
    except Exception:
        return None


def _hm_add(hm: str, minutes: int) -> str:
    h, m = (int(x) for x in hm.split(":"))
    t = h * 60 + m + minutes
    return f"{t // 60:02d}:{t % 60:02d}"


def _to12(hm: str) -> str:
    h, m = (int(x) for x in hm.split(":"))
    return f"{(h % 12) or 12}:{m:02d} {'AM' if h < 12 else 'PM'}"


def _day(d) -> str:
    d = cal._d(d)
    return f"{d.strftime('%a')} {d.strftime('%b')} {d.day}"


def _clip(text, n: int) -> str:
    """The text cut to about n characters at the end of a sentence (or else a word), marked with an ellipsis. Dec 5,
    2026: a cut at a fixed length ended the weekly change line mid-word ("the daily prom") and dropped its verdict."""
    t = " ".join(str(text).split())
    if len(t) <= n:
        return t
    head = t[:n + 1]
    ends = [m.end() for m in re.finditer(r"[.!?][)\"]?(?=\s)", head) if m.end() >= n // 2]
    if ends:
        return head[:ends[-1]] + " …"
    cut = head.rfind(" ")
    return (head[:cut] if cut >= n // 2 else t[:n]).rstrip(" ,;:") + " …"


def _key(*parts) -> str:
    return hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()[:12]


def _journal_kind(j) -> str:
    i = str(j.get("id"))
    return "weekly" if i.endswith("-weekly") else "checks" if re.search(r"-checks(-\d+)?$", i) else "daily"


def _journal_hm(j) -> str | None:
    t = _pt(j.get("started_at") or j.get("finished_at"))
    if t:
        return t.strftime("%H:%M")
    m = re.match(r"^\d{4}-\d{2}-\d{2}-(\d{2})(\d{2})", str(j.get("id")))
    return f"{m.group(1)}:{m.group(2)}" if m else None


def resolved_of(doc: dict, issues: list) -> list:
    """The fixes recorded on a run (the dashboard's resolvedOf): a list of {issue, fix}, or true for all of them."""
    r = (doc or {}).get("issues_resolved")
    if isinstance(r, list):
        out = [x if isinstance(x, dict) else {"issue": x, "fix": doc.get("issues_resolved_note") or ""} for x in r]
        return [x for x in out if x.get("issue")]
    if r is True or isinstance(r, dict):
        note = doc.get("issues_resolved_note") or (r.get("fix") or r.get("note") if isinstance(r, dict) else None) or "Fixed."
        return [{"issue": t, "fix": str(note)} for t in issues or []]
    return []


# ----------------------------------------------------------------------------- which runs ran
def _judge(p: dict, at: str, backup: str, hit, failed, now_hm: str) -> dict:
    if hit:
        return {"state": "ok", "text": f"ran {_to12(hit)}"}
    if now_hm < at:
        return {"state": "due", "text": f"due {_to12(at)}"}
    cover = p.get("cover")
    if now_hm < _hm_add(backup, p["dur"]):
        return {"state": "pending", "text": f"not in yet; {cover} makes it up" if cover else
                ("not in yet" if p.get("no_backup") else "not in yet; its backup check has time left")}
    if p.get("no_backup"):
        return {"state": "failed" if failed else "missed",
                "text": ("it failed" if failed else "it did not run") if not p.get("missed_text") else
                        (p["missed_text"].replace("it did not run", "it failed", 1) if failed else p["missed_text"])}
    if cover:
        return {"state": "failed" if failed else "missed",
                "text": f"it {'failed' if failed else 'did not run'}, and {cover} did not make it up"}
    return {"state": "failed" if failed else "missed",
            "text": ("it failed and its backup check did not recover it" if failed else
                     f"it did not run, and its backup check ({_to12(backup)}) did not recover it")}


def run_states(scans: list, journal: list, day: dt.date, now: dt.datetime) -> list:
    """Each run due today, as the dashboard's runHealth judges it."""
    out, now_hm = [], now.strftime("%H:%M")
    if cal.is_trading_day(day):
        half = cal.is_early_close(day)
        for p in RUNS:
            if (half and p.get("full_days_only")) or day.isoformat() < p.get("since", ""):
                continue
            h = p.get("half") or {}
            at = h.get("at", p["at"]) if half else p["at"]
            frm = (h.get("from") if half else None) or p.get("from") or p["at"]
            backup = h.get("backup", p["backup"]) if half else p["backup"]
            if half:                                  # a half day's own late check (9:47 AM) covers its 9:20 AM scan
                p = {**p, **{k: h[k] for k in ("cover", "late_covers") if k in h}}
            hit = failed = covered = None
            if p.get("journal"):
                js = [j for j in journal if j.get("date") == day.isoformat() and _journal_kind(j) == "daily"]
                if js:
                    hit = _journal_hm(js[0]) or at
            else:
                for sc in scans:
                    t = _pt(sc.get("started_at"))
                    if not t or t.date() != day or t.strftime("%H:%M") < frm or sc.get("mode") not in p["modes"]:
                        continue
                    if bool(p.get("late")) != bool(sc.get("late_check")):   # the late check is its own run
                        if p.get("late_covers") and sc.get("late_check") and sc.get("status") != "failed" \
                                and t.strftime("%H:%M") >= p["late_covers"]:
                            covered = min(covered or "99:99", t.strftime("%H:%M"))   # ... and it makes a missed scan up
                        continue
                    hm = t.strftime("%H:%M")
                    if sc.get("status") == "failed":
                        failed = min(failed or "99:99", hm)
                    else:
                        hit = min(hit or "99:99", hm)
            r = _judge(p, at, backup, hit, failed, now_hm)
            if not hit and covered:
                r = {"state": "covered", "text": f"did not run; the late check at {_to12(covered)} sent its alerts"}
            out.append({"key": p["key"], "label": p["label"], "at": at, **r})
    wd = day.weekday()
    if wd in (5, 6):                                   # the weekend's recalibration (Saturday; Sunday's refresh makes it up)
        sat = day if wd == 5 else day - dt.timedelta(days=1)
        js = [j for j in journal if _journal_kind(j) == "weekly" and j.get("date") in (sat.isoformat(), (sat + dt.timedelta(days=1)).isoformat())]
        if js:
            r = {"state": "ok", "text": f"ran {'Sat' if js[0].get('date') == sat.isoformat() else 'Sun'} {_to12(_journal_hm(js[0]) or WEEKLY['at'])}"}
        elif wd == 5:
            r = ({"state": "due", "text": "due 10:14 AM"} if now_hm < WEEKLY["at"] else
                 {"state": "pending", "text": "not in yet; Sunday's 4:17 PM refresh makes it up"})
        else:
            r = _judge(WEEKLY, WEEKLY["at"], WEEKLY["backup"], None, None, now_hm)
        out.append({"key": "weekly", "label": WEEKLY["label"], "at": WEEKLY["at"], **r})
        if wd == 6:
            hit = None
            for sc in scans:
                t = _pt(sc.get("started_at"))
                if t and t.date() == day and t.strftime("%H:%M") >= WEEKEND["from"] and sc.get("mode") == "postclose" and sc.get("status") != "failed":
                    hit = min(hit or "99:99", t.strftime("%H:%M"))
            out.append({"key": "weekend", "label": WEEKEND["label"], "at": WEEKEND["at"],
                        **_judge(WEEKEND, WEEKEND["at"], WEEKEND["backup"], hit, None, now_hm)})
    return out


# ----------------------------------------------------------------------------- problems inside the runs
def run_problems(scans: list, journal: list, receipts: list) -> tuple[list, list]:
    """(open, fixed): problems recorded on the exported runs and not marked fixed, and the fixes recorded."""
    opn, fixed = [], []

    def add(run, doc, issues, coll):
        rs = resolved_of(doc, issues)
        done = {r["issue"] for r in rs}
        for t in issues or []:
            if t not in done:
                opn.append({"key": _key("problem", doc.get("id"), t), "run": run, "doc": f"{coll}/{doc.get('id')}", "text": str(t)})
        for r in rs:
            fixed.append({"key": _key("fixed", doc.get("id"), r["issue"]), "run": run, "doc": f"{coll}/{doc.get('id')}",
                          "issue": str(r["issue"]), "fix": str(r.get("fix") or ""), "short": str(r.get("short") or ""),
                          "at": r.get("at")})
    for sc in sorted(scans, key=lambda x: str(x.get("started_at"))):
        t = _pt(sc.get("started_at"))
        run = f"{MODE_LABEL.get(sc.get('mode'), 'Scan')} scan, {_day(t.date())} {_to12(t.strftime('%H:%M'))}" if t else "Scan"
        issues = [str(x) for x in (sc.get("run_issues") or []) if str(x).strip()]
        if sc.get("status") == "failed" and not issues:
            issues = [f"The scan failed: {'; '.join(str(e) for e in (sc.get('errors') or [])[:2]) or 'no reason recorded'}."]
        add(run, sc, issues, "scans")
    names = {"daily": "Daily learning review", "weekly": "Weekly recalibration", "checks": "Promotion and wider-list check"}
    for j in sorted(journal, key=lambda x: str(x.get("id"))):
        run = f"{names[_journal_kind(j)]}, {_day(j.get('date'))}" if j.get("date") else names[_journal_kind(j)]
        issues = [str(x) for x in (j.get("issues") or []) if str(x).strip()]
        add(run, j, issues, "journal")
        w = str(j.get("universe_warning") or "")
        if "Tell Claude in the Swing Desk chat" in w and w not in issues:
            add(run, j, [w], "journal")
    for r in receipts:
        if str(r.get("id", "")).startswith("attention-"):
            continue
        issues = [str(x) for x in (r.get("issues") or []) if str(x).strip()]
        if issues:
            add(f"Chat run {r.get('id')}", r, issues, "runs")
    return opn, fixed


# ----------------------------------------------------------------------------- what only the owner can answer
def _last_valid_day(a: dict):
    try:
        d = cal._d(str(a.get("valid_for"))[:10])
    except Exception:
        return None
    for _ in range(1, max(1, int(a.get("valid_days") or 1))):
        d = cal.next_trading_day(d)
    return d


def _session_over(a: dict, now: dt.datetime) -> bool:
    last = _last_valid_day(a)
    if not last:
        return False
    today = now.date()
    close = "10:00" if cal.is_early_close(today) else "13:00"
    return last < today or (last == today and now.strftime("%H:%M") >= close)


def order_questions(alerts: list, scans: list, now: dt.datetime) -> list:
    """Orders whose result is not recorded, as the dashboard's orderResolutions asks about them: an order marked
    placed whose session is over (unless its price clearly never reached the limit: that one is recorded as not
    filled by the dashboard), and a setup never marked placed whose limit traded through, or that was a
    buy-near-the-close setup, within ASK_SESSIONS sessions. Optional (swap-list) setups are never asked about."""
    fcm = {}
    for sc in sorted(scans, key=lambda x: str(x.get("started_at")), reverse=True):      # the newest check wins
        for c in sc.get("fill_checks") or []:
            aid = c.get("alert_id") or c.get("id")
            if aid and aid not in fcm:
                fcm[aid] = c
    recent = cal.prev_trading_day(now.date(), ASK_SESSIONS)
    out = []
    for a in alerts:
        if a.get("type") != "entry" or not _session_over(a, now):
            continue
        fc, tk, day = fcm.get(a.get("id")), a.get("ticker"), str(a.get("valid_for"))[:10]
        grade = "top-up" if a.get("topup_note") else "A+"
        if a.get("status") == "placed":
            if fc and fc.get("filled") is False and not fc.get("touched"):
                continue
            kind = "likely" if fc and fc.get("filled") else "ask"
            text = (fc or {}).get("text") or ("Its session is over and no price check has run yet: check your brokerage, "
                                             "then press Mark done (filled) with the price, or Didn't fill.")
            out.append({"key": _key("order", a.get("id")), "kind": kind, "ticker": tk, "day": day,
                        "text": f"{tk} ({grade}) order for {_day(day)}, marked placed: {text}"})
        elif a.get("status") in ("new", None) and not a.get("withdrawn"):
            last = _last_valid_day(a)
            if not last or last < recent or a.get("also_qualified") or (fc or {}).get("swap"):
                continue
            if fc and fc.get("filled"):
                out.append({"key": _key("order", a.get("id")), "kind": "unmarked", "ticker": tk, "day": day,
                            "text": f"{tk} ({grade}) setup for {_day(day)}, never marked placed: {fc.get('text') or 'its limit traded through.'}"})
            elif a.get("entry_kind") == "close" or (fc or {}).get("at_close"):
                out.append({"key": _key("order", a.get("id")), "kind": "unmarked_close", "ticker": tk, "day": day,
                            "text": f"{tk} ({grade}) buy-near-the-close setup for {_day(day)}: nothing was recorded. "
                                    + ((fc or {}).get("text") or "Did you buy it? Record it on the dashboard either way.")})
    return sorted(out, key=lambda x: (x["day"], x["ticker"] or ""), reverse=True)


def _cut(text, n: int) -> str:
    text = str(text or "").strip()
    return text if len(text) <= n else text[:n].rsplit(" ", 1)[0].rstrip(",;:") + "..."


def _first_sentence(text, n: int = 220) -> str:
    """The first sentence of a note, for the phone (the whole note stays on the run's document)."""
    text = str(text or "").strip()
    m = re.match(r"(.+?[.!?])(\s|$)", text)
    return _cut(m.group(1) if m else text, n)


def _sent(a) -> str:
    t = _pt(a.get("created_at"))
    return f"{_day(t.date())} {_to12(t.strftime('%H:%M'))}" if t else "recently"


def _money(x) -> str:
    try:
        return f"${float(x):,.2f}"
    except (TypeError, ValueError):
        return ""


def exits_waiting(alerts: list, now: dt.datetime) -> tuple[list, list, list]:
    """(exits, stops, coming), from alerts not yet marked done or dismissed in the last EXIT_SESSIONS sessions, newest
    per position:
      exits:  exit alerts, a sale for the owner to make and record;
      stops:  stop raises (an adjust alert with a new stop), a stop order for the owner to change at the broker;
      coming: notices that ask nothing yet, such as "the last day of the hold window is tomorrow" (TIME_STOP_NEXT,
              shown until that day has passed: on Dec 4, 2026 the first digest called one "a stop change to apply").
    A position with an exit waiting is not repeated under stops or coming."""
    day = now.date()
    since = cal.prev_trading_day(day, EXIT_SESSIONS - 1).isoformat()
    exits, stops, notes = {}, {}, {}
    for a in sorted(alerts, key=lambda x: str(x.get("created_at"))):
        if a.get("status") not in ("new", None) or str(a.get("created_at"))[:10] < since:
            continue
        if (_pt(a.get("created_at")) or now) > now:   # not sent yet at the digest's time (a digest made for an earlier --now)
            continue
        who = a.get("trade_id") or a.get("ticker")
        if a.get("type") == "exit":
            exits[who] = a
        elif a.get("type") == "adjust" and (a.get("new_stop") is not None or a.get("code") == "RAISE_STOP"):
            stops[who] = a
        elif a.get("type") == "adjust":
            notes[who] = a
    out = []
    for a in exits.values():
        text = str(a.get("text") or "").strip()
        out.append({"key": _key("exit", a.get("id")), "ticker": a.get("ticker"),
                    "text": f"{a.get('ticker')}: {a.get('action') or 'exit'} ({a.get('urgency') or 'see the alert'}, "
                            f"sent {_sent(a)}). {_cut(text, 260)} When it is done, record the sale on the dashboard."})
    st = []
    for who, a in stops.items():
        if who in exits:
            continue
        to = _money(a.get("new_stop"))
        st.append({"key": _key("stop", a.get("id")), "ticker": a.get("ticker"),
                   "text": f"{a.get('ticker')}: " + (f"raise the stop to {to}" if to else str(a.get("action") or "change the stop").lower())
                           + f" (sent {_sent(a)}). {_cut(a.get('text'), 220)} Change the stop order at your broker, then mark "
                             "the alert done on the dashboard."})
    coming = []
    for who, a in notes.items():
        if who in exits or who in stops:
            continue
        made = _pt(a.get("created_at"))
        if a.get("code") == "TIME_STOP_NEXT" and made:
            last = cal.next_trading_day(made.date())
            if last < day or (last == day and now.strftime("%H:%M") >= ("10:00" if cal.is_early_close(day) else "13:00")):
                continue   # that day's close has passed: the pre-close scan's exit (or a fill) is what is left
            when = (" (today)" if last == day else " (tomorrow)" if (last - day).days == 1
                    else " (the next session)" if last == cal.next_trading_day(day) else "")
            coming.append({"key": _key("coming", a.get("id")), "ticker": a.get("ticker"),
                           "text": f"{a.get('ticker')}: {_day(last)}{when} is the last day of its hold window. If neither the "
                                   "target nor the stop fills first, the pre-close scan will tell you to sell at the close."})
        elif made and made.date() >= cal.prev_trading_day(day, 1):
            coming.append({"key": _key("coming", a.get("id")), "ticker": a.get("ticker"),
                           "text": f"{a.get('ticker')}: {str(a.get('action') or 'note').lower()} (sent {_sent(a)}). {_cut(a.get('text'), 220)}"})
    return out, st, coming


def owner_questions(account: dict, weakspots: dict, questions: dict) -> list:
    """Questions only the owner can answer: days with more open than his settings allow (learning/account), evidence on
    his own settings (the weak-spot tracker's settings items), and questions asked in the chat (learning/questions),
    until each is answered there."""
    # Dec 15, 2026: the owner asked to stop asking two questions he chose not to answer: status "closed" ends a
    # question as surely as an answer does
    answered = {k for k, v in ((questions or {}).get("items") or {}).items() if v.get("status") in ("answered", "closed")}
    out = []
    s = (account or {}).get("summary") or {}
    ov, mo = s.get("over_limit"), ((s.get("positions") or {}).get("max") or (account or {}).get("max_open"))
    # Dec 15, 2026: the owner asked to stop asking the over-limit questions; days up to over_limit_closed_through are
    # not asked about again (the next review moved the question to another day of the same stretch, Dec 2)
    closed_thru = str((questions or {}).get("over_limit_closed_through") or "")
    if ov and ov.get("day") and not (closed_thru and str(ov["day"])[:10] <= closed_thru):
        k = f"over_limit:{ov['day']}"
        if k not in answered:
            out.append({"key": k, "kind": "question",
                        "text": f"On {_day(ov['day'])} the account held {ov.get('positions')} positions and "
                                f"{round(100 * float(ov.get('invested') or 0))}% of its value, against your limit of {mo}"
                                + (f" ({ov.get('days_lately')} such days in the last {ov.get('window')} sessions)" if (ov.get('days_lately') or 0) > 1 else "")
                                + ". Was money borrowed on margin, or is a trade in the log dated wrong? Tell me which: "
                                  "I'll correct the log or note it, so the account's numbers are right."})
    for k, it in ((weakspots or {}).get("items") or {}).items():
        if k in SETTING_KEYS and it.get("status") not in ("closed", "fixed") and f"setting:{k}" not in answered:
            out.append({"key": f"setting:{k}", "kind": "decision",
                        "text": f"Evidence on your settings ({it.get('title')}): {it.get('measure')}. The setting is yours; "
                                "say if you want it changed."})
    have = {x["key"] for x in out}
    for k, q in ((questions or {}).get("items") or {}).items():
        if q.get("status") not in ("answered", "closed") and k not in have:
            out.append({"key": k, "kind": "question", "asked": q.get("asked"),
                        "text": str(q.get("text")) + (f" (asked {_day(q['asked'])})" if q.get("asked") else "")})
    return out


# ----------------------------------------------------------------------------- the day, for information
def today_lines(account: dict, weakspots: dict, journal: list, alerts: list, since: str, now: dt.datetime) -> list:
    out = []
    s = (account or {}).get("summary") or {}
    per = {p.get("key"): p for p in s.get("periods") or []}
    if per:
        def one(p, name):
            r = float(p.get("return") or 0)
            pct = f"{100 * r:+.2f}%" if abs(r) < 0.01 else f"{100 * r:+.1f}%"
            tr = f", {p['won']} of {p['closed']} trades won" if p.get("closed") else ""
            return f"{name} {pct} ({'+' if (p.get('pnl') or 0) >= 0 else '-'}${abs(float(p.get('pnl') or 0)):,.0f}{tr})"
        parts = [one(per[k], n) for k, n in (("day", "today"), ("week", "this week")) if k in per]
        if "total" in per:
            parts.append(one(per["total"], f"since {_day(per['total'].get('from'))}"))
        asof = per.get("day", {}).get("to")
        out.append(f"Portfolio{' (at the ' + _day(asof) + ' close)' if asof else ''}: " + "; ".join(parts) + ".")
    w = s.get("week_check") or {}
    if w.get("line"):
        out.append(w["line"])
    for j in journal:   # Dec 12, 2026: the real trades' record (profit factor, loss size, streaks) from today's review
        if str(j.get("date")) == now.date().isoformat() and (j.get("trade_record") or {}).get("line"):
            out.append(j["trade_record"]["line"])
            break
    ents = [a for a in alerts if a.get("type") == "entry" and str(a.get("created_at")) >= since]
    if ents:
        tops = sum(1 for a in ents if a.get("topup_note"))
        out.append(f"Setups sent since {_to12(_pt(since).strftime('%H:%M')) if _pt(since) else since} "
                   f"{'yesterday' if _pt(since) and _pt(since).date() < now.date() else 'today'}: "
                   f"{len(ents) - tops} A+ and {tops} top-up{'s' if tops != 1 else ''} (each by email with its details).")
    for j in journal:
        if str(j.get("date")) != now.date().isoformat() and not (now.weekday() == 6 and _journal_kind(j) == "weekly"):
            continue
        pr = str(j.get("promotion") or "").strip()
        if pr and not re.match(r"^(no|nothing|none)\b", pr, re.I):
            out.append(f"Promotion check: {_clip(pr, 400)}")
        ch = [str(c) for c in (j.get("changes") or []) if str(c).strip()]
        if ch:
            out.append(f"Changes ({'weekly recalibration' if _journal_kind(j) == 'weekly' else 'daily review'}): "
                       + _clip(" ".join(ch[:3]), 900))
    for k, it in ((weakspots or {}).get("items") or {}).items():
        acts = [a for a in it.get("actions") or [] if str(a.get("at", ""))[:10] == now.date().isoformat()]
        if acts:
            out.append(f"Weak spot worked on today, {it.get('title')}: {_clip(acts[-1].get('text'), 400)} "
                       f"({acts[-1].get('status') or it.get('status')}, re-check {it.get('recheck')}).")
    return out


def _watch_of(j) -> list:
    ow = j.get("overnight_watch") or {}
    return [str(x) for x in ((ow.get("timing") or {}).get("lines") or ([ow["line"]] if ow.get("line") else []))]


def watch_lines(journal: list, now: dt.datetime) -> tuple[list, bool]:
    """The 23/5 trading watch for the evening summary (the owner, Dec 4, 2026: "provide daily updates during the
    summary piece of what you're learning and finding so far and if any calibration you're planning to make"): the
    lines today's daily review wrote (journal overnight_watch.timing, engine/sessions.py). Returns (lines, whether
    a daily review ran today). Dec 5, 2026: a day without a review (a weekend or a holiday) still gets its daily
    update: the latest review's reading, dated, under a line that says so."""
    day = now.date().isoformat()
    daily = sorted((j for j in journal if _journal_kind(j) == "daily" and str(j.get("date") or "") <= day),
                   key=lambda x: (str(x.get("date")), str(x.get("id"))), reverse=True)
    js = [j for j in daily if str(j.get("date")) == day]
    for j in js:
        ln = _watch_of(j)
        if ln:
            return ln, True
    if js:
        return [], True
    for j in daily:
        ln = _watch_of(j)
        if ln:
            # Dec 15, 2026: before 3:12 PM on a trading day the review is still to come, not absent
            lead = ("Today's daily review has not run yet (due 3:12 PM)" if cal.is_trading_day(now.date())
                    else "No daily review today (it runs on trading days)")
            return [f"{lead}; the latest reading, from the {_day(j.get('date'))} review:"] + ln, False
    return [], False


# ----------------------------------------------------------------------------- the digest
def task_health(tasks_file) -> list:
    """The Swing Desk's scheduled tasks as the digest run listed them (one line each:
    id|name|enabled|last status|last fired|next run). Dec 15, 2026, the owner: "provide any updates from the other
    tasks in this project into this chat thread that need a follow-up or have an issue". A task whose last run did not
    succeed, or that is enabled with no next run, is a problem for the chat to fix."""
    out = []
    try:
        lines = pathlib.Path(tasks_file).read_text().splitlines()
    except Exception:
        return out
    for ln in lines:
        f = [x.strip() for x in ln.split("|")]
        if len(f) < 6 or not f[0].startswith("trig_"):
            continue
        tid, name, enabled, status, fired, nxt = f[:6]
        st = status.upper().replace("ROUTINE_RUN_STATUS_", "")
        ok, problem = True, None
        # Dec 15, 2026: the digest read its own run as "pending" while it ran; a run in progress is not a failure
        if st not in ("SUCCEEDED", "RUNNING", "PENDING", "QUEUED", "STARTING", "IN_PROGRESS", "NONE", "", "-"):
            ok, problem = False, f"its last run ({fired}) ended {st.lower()}"
        elif enabled.lower() == "true" and nxt in ("", "-", "none"):
            ok, problem = False, "it is turned on but has no next run"
        out.append({"id": tid, "name": name, "enabled": enabled.lower() == "true", "status": st, "fired_at": fired,
                    "next_run_at": nxt, "ok": ok, "problem": problem})
    return out


def collect(state_dir, now: dt.datetime | None = None, slot: str | None = None, tasks_file=None) -> dict:
    now = (now or cal.now_pt()).astimezone(cal.PT)
    day = now.date()
    slot = slot or ("morning" if now.strftime("%H:%M") < MORNING_BEFORE else "evening")
    scans, journal = _docs(state_dir, "scans"), _docs(state_dir, "journal")
    alerts, receipts = _docs(state_dir, "alerts"), _docs(state_dir, "runs")
    account, weakspots = _doc(state_dir, "learning", "account"), _doc(state_dir, "learning", "weakspots")
    questions = _doc(state_dir, "learning", "questions")
    prev = sorted((r for r in receipts if str(r.get("id", "")).startswith("attention-") and r.get("at", "") < now.isoformat()),
                  key=lambda r: str(r.get("at")))
    prev = prev[-1] if prev else {}
    seen = set(prev.get("keys") or [])
    since = str(prev.get("at") or (now - dt.timedelta(hours=12)).isoformat())

    runs = run_states(scans, journal, day, now)
    opn, fixed = run_problems(scans, journal, receipts)
    try:                                    # Dec 8, 2026: the file copy of the database must stay fresh
        from . import snapshot as SN
        stale = SN.stale_problem(receipts, now)
        if stale:
            opn.append({"key": _key("snapshot", day), "run": "State snapshot", "doc": None, "text": stale})
    except Exception:   # noqa: BLE001
        pass
    tasks = task_health(tasks_file) if tasks_file else []
    for t in tasks:
        if not t["ok"]:
            opn.append({"key": _key("task", t["id"], t["fired_at"]), "run": "Scheduled task", "doc": None,
                        "text": f"\"{t['name']}\": {t['problem']}."})
    watch, reviewed = watch_lines(journal, now)
    for x in (watch if reviewed else []):   # today's reading that could not be made says so for the chat to fix
        if "Tell Claude in the Swing Desk chat" in x:
            opn.append({"key": _key("watch23", day, x[:80]), "run": "Daily learning review", "doc": None, "text": x})
    if reviewed and not watch and day >= cal.NIGHT_SESSION_FIRST_DAY:
        opn.append({"key": _key("watch23", day), "run": "Daily learning review", "doc": None,
                    "text": "Today's review has no 23/5 timing reading (journal overnight_watch.timing): the daily update "
                            "on entry and exit timing is missing."})
    for r in runs:
        if r["state"] in ("missed", "failed"):
            opn.insert(0, {"key": _key("run", day, r["key"]), "run": r["label"], "doc": None,
                           "text": f"{r['label']} (due {_to12(r['at'])}): {r['text']}."})
    orders = order_questions(alerts, scans, now)
    exits, stops, coming = exits_waiting(alerts, now)
    asks = owner_questions(account, weakspots, questions)
    needs = ([{**o, "group": "orders"} for o in orders] + [{**e, "group": "exits"} for e in exits]
             + [{**s, "group": "stops"} for s in stops] + [{**q, "group": "questions"} for q in asks])
    fixed_new = [f for f in fixed if f["key"] not in seen]
    if not prev:   # no earlier summary to go by (the first one, Dec 4, 2026, listed fixes made days before): the last day only
        cut = now - dt.timedelta(hours=24)
        fixed_new = [f for f in fixed_new if _pt(f.get("at")) and _pt(f.get("at")) >= cut]
    for x in needs + opn:
        x["new"] = x["key"] not in seen
    today = today_lines(account, weakspots, journal, alerts, since, now)
    post = slot == "evening" or any(x["new"] for x in needs + opn)
    doc = {"id": f"attention-{day.isoformat()}-{slot}", "date": day.isoformat(), "slot": slot, "at": now.isoformat(timespec="seconds"),
           "needs_you": needs, "stops_waiting": len(stops), "coming": coming, "problems": opn, "fixed": fixed_new,
           "runs": runs, "today": today, "watch_23_5": watch,
           "task_health": tasks, "post": post, "keys": sorted({x["key"] for x in needs + opn} | ({f["key"] for f in fixed} if post else set()))}
    # the chat posts each evening digest and stamps it posted_at. A check-in in the chat can only schedule the next one
    # (it cannot repeat by itself), so a broken chain shows here: yesterday's digest was meant to be posted and was not
    eves = sorted((r for r in receipts if str(r.get("id", "")).startswith("attention-") and r.get("slot") == "evening"
                   and str(r.get("date") or "") < day.isoformat()), key=lambda r: str(r.get("date")))
    if eves and eves[-1].get("post") and not eves[-1].get("posted_at"):
        doc["checkin_missing"] = eves[-1]["id"]
        doc["problems"].insert(0, {"key": _key("checkin", eves[-1]["id"]), "run": "Swing Desk chat check-in", "doc": f"runs/{eves[-1]['id']}",
                                   "text": f"The summary {eves[-1]['id']} was never posted in this chat: the chat's check-in did not run. "
                                           "Post it now and schedule the next check-in.", "new": True})
        doc["post"] = True
    try:
        from . import version as V
        doc["engine"] = V.info().get("fingerprint")
    except Exception:
        pass
    doc["summary_md"] = summary_md(doc)
    return doc


def summary_md(d: dict) -> str:
    """The message for the owner, ready to post in the chat (plain words, mobile first)."""
    day = _day(d["date"])
    lines = [f"**Swing Desk, {day}, {d['slot']}**", ""]
    needs, opn = d.get("needs_you") or [], d.get("problems") or []
    tag = lambda x: "" if x.get("new") else " *(still open)*"
    if needs:
        lines.append(f"**Needs you ({len(needs)})**")
        groups = (("orders", "Orders to record"), ("exits", "Exits waiting for you"), ("stops", "Stop changes to make"),
                  ("questions", "Questions only you can answer"))
        n = 0
        for g, title in groups:
            items = [x for x in needs if x.get("group") == g]
            if items:
                lines.append(f"*{title}*")
                for x in items:
                    n += 1
                    lines.append(f"{n}. {x['text']}{tag(x)}")
        lines.append("")
    else:
        lines += ["**Nothing needs you" + (" today.**" if d["slot"] == "evening" else " this morning.**"), ""]
    if d.get("coming"):
        lines.append("**Coming up**")
        lines += [f"- {x['text']}" for x in d["coming"]]
        lines.append("")
    if opn:
        lines.append(f"**Problems in the runs ({len(opn)}), Claude is fixing them**")
        for x in opn:
            lines.append(f"- {x['run']}: {_cut(x['text'], 300)}{tag(x)}")
        lines.append("")
    if d.get("fixed"):
        # one line per fix: problems on one run fixed by the same change are one line (the full notes stay on the run)
        rows: dict = {}
        for f in d["fixed"]:
            k = (f["run"], f.get("short") or _first_sentence(f.get("fix")) or _first_sentence(f.get("issue")))
            rows[k] = rows.get(k, 0) + 1
        lines.append("**Fixed**")
        lines += [f"- {run}: {text}" + (f" ({n} problems)" if n > 1 else "") for (run, text), n in rows.items()]
        lines.append("")
    runs = d.get("runs") or []
    done = [r for r in runs if r["state"] == "ok"]
    if runs:
        rest = [f"{r['label']} {r['text']}" for r in runs if r["state"] in ("due", "pending", "covered")]
        lines.append(f"**Runs:** {len(done)} of {len(runs)} ran today"
                     + (f" ({', '.join(r['label'].lower() + ' ' + r['text'] for r in done)})" if done else "")
                     + (f"; {'; '.join(rest)}" if rest else "") + ".")
    else:
        lines.append("**Runs:** none due today (market closed).")
    for t in d.get("today") or []:
        lines.append(t)
    if d.get("watch_23_5"):
        lines += ["", "**23/5 trading watch** (what the night session is teaching about when to buy and sell)"]
        lines += [f"- {x}" for x in d["watch_23_5"]]
    return "\n".join(lines).strip()


def write(doc: dict, out_dir) -> pathlib.Path:
    out = pathlib.Path(out_dir)
    p = out / "docs" / "runs" / f"{doc['id']}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(doc, default=str, indent=1))
    w = out / "writes.json"
    w.write_text(json.dumps([[{"op": "set", "collection": "runs", "doc_id": doc["id"], "file_path": str(p.resolve())}]]))
    return w


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("digest", help="gather what needs the owner and write runs/attention-<date>-<slot>")
    g.add_argument("--state", required=True)
    g.add_argument("--out", required=True)
    g.add_argument("--slot", choices=["morning", "evening"])
    g.add_argument("--now", help="ISO time (tests)")
    g.add_argument("--tasks", help="the Swing Desk's scheduled tasks, one line each: id|name|enabled|last status|last fired|next run")
    a = ap.parse_args(argv)
    now = _pt(a.now) if a.now else None
    doc = collect(a.state, now, a.slot, a.tasks)
    w = write(doc, a.out)
    print(doc["summary_md"])
    print(f"\nDIGEST {doc['id']}: {len(doc['needs_you'])} need the owner, {len(doc['problems'])} open problems, "
          f"post={str(doc['post']).lower()}")
    if doc.get("checkin_missing"):
        print(f"CHAT CHECK-IN MISSING: {doc['checkin_missing']} was never posted in the Swing Desk chat.")
    print(f"WRITE: python3 -m engine.writes show {w}")


if __name__ == "__main__":
    main()
