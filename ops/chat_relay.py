"""Relay what the Swing Desk's scheduled runs need from the owner into the Swing Desk chat, during the day.

The owner, Dec 15, 2026, 12:44 PM: "Please provide any updates from the other tasks in this project into this chat
thread that need a follow-up or have an issue. It doesn't make sense to keep having to check the other tasks chat
threads". The evening digest (engine/attention.py, posted at 6:27 PM) already gathers everything once a day; that
day, the 12:26 PM scan's sell-at-the-close exit (sell before the 1:00 PM close) would only have reached the chat hours after the
close. So check-ins in the chat run this relay after each market run (ops/CHAT_RELAY.md has the steps):

  python3 ops/chat_relay.py report --state <export dir> --seen <seen file>   what is new since the last relay
  python3 ops/chat_relay.py next [--now ISO]                                 when the next relay is due

It reuses engine.attention.collect (the same orders, exits, stop changes, questions, missed runs and run problems the
evening digest lists) and adds what only matters during the session: today's latest scan's position instructions
(sell today, raise a stop) and the scheduled tasks' own health from the digest's task check (runs/attention-*
task_health). Each item has a stable key; the seen file (kept outside the repo: it names the owner's trades) makes
every relay post only what is new. Nothing new prints "NOTHING NEW" and the check-in posts nothing.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from engine import attention as A          # noqa: E402
from engine import calendar as cal         # noqa: E402
from engine import portfolio as PF         # noqa: E402

# after the pre-market check (5:17 AM), the pre-close scan (12:25 PM, before the 1:00 PM close) and the daily review
# (3:12 PM, done by about 4 PM); the 6:27 PM evening check-in posts the full digest. Half days: the 9:20 AM scan.
SLOTS = ["06:05", "12:42", "16:20"]
HALF_SLOTS = ["06:05", "09:32", "11:45"]


def _slots(day: dt.date) -> list:
    if not cal.is_trading_day(day):
        return []
    return HALF_SLOTS if cal.is_early_close(day) else SLOTS


def next_slot(now: dt.datetime) -> dt.datetime:
    now = now.astimezone(cal.PT)
    day = now.date()
    for _ in range(15):
        for hm in _slots(day):
            h, m = map(int, hm.split(":"))
            t = dt.datetime.combine(day, dt.time(h, m), tzinfo=cal.PT)
            if t > now + dt.timedelta(minutes=2):
                return t
        day += dt.timedelta(days=1)
    raise RuntimeError("no relay slot in the next 15 days")


def _latest_scan(state_dir, day: dt.date) -> dict:
    scans = [v["doc"] for v in PF.load_collection(state_dir, "scans").values()]
    today = [s for s in scans if str(s.get("id", "")).startswith(day.strftime("%Y%m%d")) and s.get("status") != "failed"]
    return max(today, key=lambda s: str(s.get("started_at") or s.get("id")), default={})


def position_items(scan: dict, alerts: list) -> list:
    """Today's instructions on held positions that ask the owner to act: sell today (any exit) or change a stop.
    An exit alert the owner already marked done or dismissed on the dashboard is not repeated."""
    handled = {str(a.get("trade_id") or a.get("ticker")) for a in alerts
               if a.get("type") in ("exit", "adjust") and a.get("status") not in ("new", None)
               and str(a.get("created_at", ""))[:10] == str(scan.get("session_day") or "")[:10]}
    out = []
    for p in scan.get("positions") or []:
        st = p.get("status") or {}
        if st.get("tone") not in ("sell", "act") and st.get("code") != "RAISE_STOP":
            continue
        if str(p.get("trade_id") or p.get("id") or p.get("ticker")) in handled or str(p.get("ticker")) in handled:
            continue
        out.append({"key": A._key("pos", scan.get("id"), p.get("ticker"), st.get("code")),
                    "text": f"{p.get('ticker')}: {st.get('label')}. {A._cut(st.get('detail'), 260)}"})
    return out


def task_items(receipts: list) -> list:
    """Scheduled tasks whose last run did not succeed, from the newest digest's task check (task_health)."""
    att = sorted((r for r in receipts if str(r.get("id", "")).startswith("attention-") and r.get("task_health")),
                 key=lambda r: str(r.get("at")))
    out = []
    for t in (att[-1].get("task_health") if att else []) or []:
        if t.get("ok"):
            continue
        out.append({"key": A._key("task", t.get("id"), t.get("fired_at")),
                    "text": f"Scheduled task \"{t.get('name')}\": {t.get('problem') or 'its last run did not succeed'}."})
    return out


def report(state_dir, seen_file, now: dt.datetime | None = None) -> dict:
    now = (now or cal.now_pt()).astimezone(cal.PT)
    d = A.collect(state_dir, now, "morning" if now.strftime("%H:%M") < A.MORNING_BEFORE else "evening")
    alerts = [v["doc"] for v in PF.load_collection(state_dir, "alerts").values()]
    receipts = [v["doc"] for v in PF.load_collection(state_dir, "runs").values()]
    scan = _latest_scan(state_dir, now.date())
    act = position_items(scan, alerts) if scan else []
    exit_tk = {x["text"].split(":")[0] for x in act}
    needs = [x for x in d["needs_you"] if not (x.get("group") in ("exits", "stops") and x.get("ticker") in exit_tk)]
    problems = list(d["problems"]) + task_items(receipts)
    seen_p = pathlib.Path(seen_file)
    seen = json.loads(seen_p.read_text()) if seen_p.exists() else {}
    groups = {"act": act, "needs": needs, "problems": problems, "fixed": d.get("fixed") or []}
    new = {g: [x for x in xs if x["key"] not in seen] for g, xs in groups.items()}
    still = {g: [x for x in xs if x["key"] in seen] for g, xs in groups.items()}
    for xs in new.values():
        for x in xs:
            seen[x["key"]] = now.isoformat(timespec="minutes")
    seen_p.parent.mkdir(parents=True, exist_ok=True)
    seen_p.write_text(json.dumps(seen, indent=0))
    return {"at": now.isoformat(timespec="minutes"), "scan": scan.get("id"), "new": new, "still": still,
            "runs": [r for r in d["runs"] if r["state"] in ("missed", "failed")]}


def render(r: dict) -> str:
    new, still = r["new"], r["still"]
    if not any(new[g] for g in ("act", "needs", "problems")):
        return "NOTHING NEW"
    L = []
    if new["act"]:
        L.append("**Act on these today**")
        L += [f"- {x['text']}" for x in new["act"]]
    if new["needs"]:
        L.append("**Needs you**")
        L += [f"- {x['text']}" for x in new["needs"]]
    if new["problems"]:
        L.append("**Problems in the runs (Claude is fixing them)**")
        L += [f"- {x.get('run', 'Run')}: {A._cut(x['text'], 300)}" if x.get("run") else f"- {x['text']}" for x in new["problems"]]
    n_still = sum(len(still[g]) for g in ("act", "needs", "problems"))
    if n_still:
        L.append(f"(Also still open from earlier: {n_still}.)")
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("report")
    g.add_argument("--state", required=True)
    g.add_argument("--seen", required=True)
    g.add_argument("--now")
    n = sub.add_parser("next")
    n.add_argument("--now")
    a = ap.parse_args(argv)
    now = A._pt(a.now) if getattr(a, "now", None) else None
    if a.cmd == "next":
        print(next_slot(now or cal.now_pt()).strftime("%Y-%m-%dT%H:%M:00[America/Los_Angeles]"))
        return
    r = report(a.state, a.seen, now)
    print(render(r))


if __name__ == "__main__":
    main()
