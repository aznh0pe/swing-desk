"""Dec 4, 2026, 8:40 AM (the owner): "for all tasks related to this project, if there's anything that needs my
attention or feedback for any given day, make sure to summarize and put the details here in this chat. it doesn't make
sense for me to check every scheduled task. hence, make sure they are said in this chat so there's clear follow ups".

engine/attention.py gathers it: runs that did not run, problems not yet fixed, orders to record, exits waiting,
questions only the owner can answer; what is new against what is still open; an evening digest always, a morning one
only when something new came up."""
import datetime as dt
import json
import pathlib

from engine import attention as A
from engine import calendar as cal
from engine import export as EX

ROOT = pathlib.Path(__file__).resolve().parents[1]
FRI_EVE = dt.datetime(2026, 12, 4, 18, 13, tzinfo=cal.PT)


def _w(st, coll, did, **fields):
    p = pathlib.Path(st) / coll
    p.mkdir(parents=True, exist_ok=True)
    (p / f"{did}.json").write_text(json.dumps({"id": did, "data": {"id": did, **fields}, "version": 1}))


def _scan(st, sid, mode, at, status="ok", **kw):
    _w(st, "scans", sid, mode=mode, started_at=at, status=status, **kw)


def _day_of_runs(st, skip_postclose=False):
    _scan(st, "20261204-0518-premarket", "premarket", "2026-12-04T05:18:40-08:00")
    _scan(st, "20261204-1226-preclose", "preclose", "2026-12-04T12:26:10-08:00",
          run_issues=["The news check for ZS was refused twice; I used the newest cached headline instead."],
          fill_checks=[{"alert_id": "e_2026-12-03_NVDA_X", "ticker": "NVDA", "status": "placed", "filled": True, "last_day": "2026-12-03",
                        "text": "Probably FILLED: the low $171.20 traded below your $172.00 limit on Thu Dec 3."},
                       {"alert_id": "e_2026-12-03_AMD_X", "ticker": "AMD", "status": "placed", "filled": False, "touched": False,
                        "last_day": "2026-12-03", "text": "Didn't fill: the low stayed 1.2% above."},
                       {"alert_id": "e_2026-12-03_KO_X", "ticker": "KO", "status": "new", "filled": True, "last_day": "2026-12-03",
                        "text": "If you placed it, it probably filled: the low traded below the limit."},
                       {"alert_id": "e_2026-12-03_PEP_X", "ticker": "PEP", "status": "new", "filled": True, "swap": True,
                        "last_day": "2026-12-03", "text": "swap list"}])
    if not skip_postclose:
        _scan(st, "20261204-1406-postclose", "postclose", "2026-12-04T14:06:00-08:00")
    _w(st, "journal", "2026-12-04-1514", date="2026-12-04", started_at="2026-12-04T15:14:00-08:00",
       issues=["A research state scan crashed with KeyError 'filled'.", "The project doc save was refused twice."],
       issues_resolved=[{"issue": "A research state scan crashed with KeyError 'filled'.", "fix": "Fixed: an empty base now says No signals.",
                         "at": "2026-12-04T16:40:00-08:00"}],
       promotion="Promoted R_FIRST_PULLBACK: it kept the A+ and top-up win rates and grew the account faster.",
       changes=["The top-up bar moved from 42 to 44."])


def _alerts(st):
    _w(st, "alerts", "e_2026-12-03_NVDA_X", type="entry", status="placed", ticker="NVDA", valid_for="2026-12-03", created_at="2026-12-02T14:06:00-08:00")
    _w(st, "alerts", "e_2026-12-03_AMD_X", type="entry", status="placed", ticker="AMD", valid_for="2026-12-03", created_at="2026-12-02T14:06:00-08:00")
    _w(st, "alerts", "e_2026-12-03_KO_X", type="entry", status="new", ticker="KO", valid_for="2026-12-03", created_at="2026-12-02T14:06:00-08:00",
       topup_note="weekly top-up")
    _w(st, "alerts", "e_2026-12-03_PEP_X", type="entry", status="new", ticker="PEP", valid_for="2026-12-03", created_at="2026-12-02T14:06:00-08:00",
       also_qualified=True)
    _w(st, "alerts", "e_2026-12-02_XOP_X", type="entry", status="new", ticker="XOP", valid_for="2026-12-02", entry_kind="close",
       created_at="2026-12-02T12:26:00-08:00")
    _w(st, "alerts", "e_2026-12-04_MSFT_X", type="entry", status="placed", ticker="MSFT", valid_for="2026-12-07", created_at="2026-12-04T14:06:00-08:00")
    _w(st, "alerts", "e_2026-11-25_OLD_X", type="entry", status="new", ticker="OLD", valid_for="2026-11-25", entry_kind="close",
       created_at="2026-11-24T14:06:00-08:00")
    _w(st, "alerts", "x_2026-12-03_t1_EXIT_RULE", type="exit", status="new", ticker="ZS", trade_id="t1", action="SELL AT CLOSE",
       urgency="today", text="Exit rule met: the close is above its 5-day average.", created_at="2026-12-03T12:26:00-08:00")
    _w(st, "alerts", "x_2026-12-04_t1_EXIT_RULE", type="exit", status="new", ticker="ZS", trade_id="t1", action="SELL AT CLOSE",
       urgency="today", text="Exit rule met again today.", created_at="2026-12-04T12:26:00-08:00")
    _w(st, "alerts", "x_2026-12-04_t2_TIME", type="exit", status="done", ticker="CRWD", trade_id="t2", action="SELL",
       created_at="2026-12-04T12:26:00-08:00")
    _w(st, "alerts", "x_2026-12-04_t3_RAISE_STOP", type="adjust", status="new", ticker="HPE", trade_id="t3", code="RAISE_STOP",
       action="RAISE STOP", new_stop=101.5, text="Up 1.5 ATR since entry: raise the stop to $101.50 to lock in a gain.",
       created_at="2026-12-04T12:26:00-08:00")
    # notices that ask nothing yet: SONY's last day (Fri Dec 4) has closed by the evening; GEN's is the next session
    _w(st, "alerts", "x_2026-12-03_t4_TIME_STOP_NEXT", type="adjust", status="new", ticker="SONY", trade_id="t4", code="TIME_STOP_NEXT",
       action="LAST DAY TOMORROW", new_stop=None, text="Day 4 of 5: tomorrow is the last day of the hold window.",
       created_at="2026-12-03T14:07:50-08:00")
    _w(st, "alerts", "x_2026-12-04_t5_TIME_STOP_NEXT", type="adjust", status="new", ticker="GEN", trade_id="t5", code="TIME_STOP_NEXT",
       action="LAST DAY TOMORROW", new_stop=None, text="Day 4 of 5: tomorrow is the last day of the hold window.",
       created_at="2026-12-04T14:07:14-08:00")


def _learning(st):
    _w(st, "learning", "account", max_open=7, summary={
        "positions": {"max": 7}, "over_limit": {"days_lately": 2, "window": 10, "day": "2026-11-20", "positions": 13, "invested": 1.4349},
        "periods": [{"key": "day", "from": "2026-12-04", "to": "2026-12-04", "return": -0.0021, "pnl": -11.2, "closed": 1, "won": 1},
                    {"key": "week", "from": "2026-11-30", "to": "2026-12-04", "return": 0.0118, "pnl": 61.0, "closed": 4, "won": 3},
                    {"key": "total", "from": "2026-11-05", "to": "2026-12-04", "return": 0.0654, "pnl": 321.0, "closed": 27, "won": 24}],
        "week_check": {"line": "Week check (the last 5 sessions, Nov 30 to Dec 4, calm bull market): 3 of 4 closed trades won. Inside the tested range."}})
    _w(st, "learning", "weakspots", items={
        "risk_per_trade": {"title": "Risk per trade", "status": "monitoring", "measure": "3% grew faster in both periods with deeper drawdowns"},
        "bad_week": {"title": "A week worse than 9 in 10 tested weeks in this market", "status": "monitoring", "recheck": "2026-12-11",
                     "actions": [{"at": "2026-12-04T15:40:00-08:00", "status": "monitoring", "text": "Deep Dip lost 2 of 2; inside its tested range."}]}})


def test_runs_are_judged_like_the_dashboard_and_a_missed_run_is_a_problem(tmp_path):
    st = tmp_path / "st"
    _day_of_runs(st, skip_postclose=True)
    scans, journal = A._docs(st, "scans"), A._docs(st, "journal")
    rs = {r["key"]: r for r in A.run_states(scans, journal, FRI_EVE.date(), FRI_EVE)}
    assert rs["premarket"]["state"] == "ok" and rs["premarket"]["text"] == "ran 5:18 AM"
    assert rs["preclose"]["state"] == "ok" and rs["learning"]["text"] == "ran 3:14 PM"
    assert rs["postclose"]["state"] == "missed" and rs["postclose"]["text"] == "it did not run, and the daily review (3:12 PM) did not make it up"
    morning_scans = [s for s in scans if s["mode"] == "premarket"]            # at 6:13 AM only the pre-market check exists
    early = {r["key"]: r["state"] for r in A.run_states(morning_scans, [], FRI_EVE.date(), FRI_EVE.replace(hour=6, minute=13))}
    assert early == {"premarket": "ok", "preclose": "due", "postclose": "due", "learning": "due"}
    mid = {r["key"]: r["state"] for r in A.run_states([], [], FRI_EVE.date(), FRI_EVE.replace(hour=15, minute=0))}
    assert mid["postclose"] == "pending" and mid["premarket"] == "missed"      # the 3:12 PM review makes it up: still time
    _scan(st, "20261204-1407-postclose", "postclose", "2026-12-04T14:07:00-08:00", status="failed", errors=["data feed down"])
    rs2 = {r["key"]: r for r in A.run_states(A._docs(st, "scans"), journal, FRI_EVE.date(), FRI_EVE)}
    assert rs2["postclose"]["state"] == "failed"
    # Christmas Eve: half day, the pre-close scan runs at 9:20 AM; Christmas: nothing is due
    xmas_eve = dt.datetime(2026, 12, 24, 18, 0, tzinfo=cal.PT)
    assert {r["key"]: r["at"] for r in A.run_states([], [], xmas_eve.date(), xmas_eve)}["preclose"] == "09:20"
    assert A.run_states([], [], dt.date(2026, 12, 25), xmas_eve + dt.timedelta(days=1)) == []
    # the weekend: the recalibration on Saturday (made up by Sunday's 4:17 PM refresh) and the refresh itself
    sat = dt.datetime(2026, 12, 5, 18, 13, tzinfo=cal.PT)
    assert [(r["key"], r["state"]) for r in A.run_states([], [], sat.date(), sat)] == [("weekly", "pending")]
    sun = sat + dt.timedelta(days=1)
    assert [(r["key"], r["state"]) for r in A.run_states([], [], sun.date(), sun)] == [("weekly", "missed"), ("weekend", "missed")]
    wk = [{"id": "2026-12-05-weekly", "date": "2026-12-05", "started_at": "2026-12-05T10:15:00-08:00"}]
    sc = [{"id": "s", "mode": "postclose", "status": "ok", "started_at": "2026-12-06T16:18:00-08:00"}]
    assert [(r["key"], r["state"], r["text"]) for r in A.run_states(sc, wk, sun.date(), sun)] == [
        ("weekly", "ok", "ran Sat 10:15 AM"), ("weekend", "ok", "ran 4:18 PM")]


def test_problems_not_marked_fixed_are_open_and_fixes_are_reported(tmp_path):
    st = tmp_path / "st"
    _day_of_runs(st)
    _w(st, "runs", "chat-20261204-notes", at="2026-12-04T09:00:00-08:00", issues=["The Journal save was refused twice."])
    _w(st, "runs", "attention-2026-12-04-morning", at="2026-12-04T06:13:00-08:00", issues=["never read as a problem"])
    _w(st, "journal", "2026-12-03-1513", date="2026-12-03", issues=["Old problem."], issues_resolved=True,
       issues_resolved_note="Fixed Dec 3.")
    opn, fixed = A.run_problems(A._docs(st, "scans"), A._docs(st, "journal"), A._docs(st, "runs"))
    texts = [(x["doc"], x["text"]) for x in opn]
    assert ("scans/20261204-1226-preclose", "The news check for ZS was refused twice; I used the newest cached headline instead.") in texts
    assert ("journal/2026-12-04-1514", "The project doc save was refused twice.") in texts
    assert ("runs/chat-20261204-notes", "The Journal save was refused twice.") in texts and len(opn) == 3
    assert {f["fix"] for f in fixed} == {"Fixed: an empty base now says No signals.", "Fixed Dec 3."}
    assert opn[0]["run"].startswith("Pre-close scan, Fri Dec 4 12:26 PM")
    # a failed scan with nothing written in run_issues, and a message written for the chat
    _scan(st, "20261204-1407-postclose", "postclose", "2026-12-04T14:07:00-08:00", status="failed", errors=["data feed down"])
    _w(st, "journal", "2026-12-04-checks", date="2026-12-04", universe_warning="The wider list shrank to 0. Tell Claude in the Swing Desk chat.")
    opn, _ = A.run_problems(A._docs(st, "scans"), A._docs(st, "journal"), [])
    assert any(x["text"] == "The scan failed: data feed down." for x in opn)
    assert any(x["run"].startswith("Promotion and wider-list check") and "Tell Claude" in x["text"] for x in opn)


def test_orders_to_record_and_exits_waiting_are_asked_like_the_dashboard(tmp_path):
    st = tmp_path / "st"
    _day_of_runs(st)
    _alerts(st)
    qs = A.order_questions(A._docs(st, "alerts"), A._docs(st, "scans"), FRI_EVE)
    got = {(q["ticker"], q["kind"]) for q in qs}
    # NVDA placed and probably filled; KO never marked placed but its limit traded through; XOP a buy-near-the-close
    # setup with nothing recorded. AMD clearly did not fill (recorded by itself), PEP is a swap-list setup, MSFT's
    # session is not over, OLD is past the 3 sessions it is asked about.
    assert got == {("NVDA", "likely"), ("KO", "unmarked"), ("XOP", "unmarked_close")}
    nv = next(q for q in qs if q["ticker"] == "NVDA")
    assert nv["text"].startswith("NVDA (A+) order for Thu Dec 3, marked placed: Probably FILLED")
    assert next(q for q in qs if q["ticker"] == "KO")["text"].startswith("KO (top-up) setup for Thu Dec 3, never marked placed")
    ex, stops, coming = A.exits_waiting(A._docs(st, "alerts"), FRI_EVE)
    assert [e["ticker"] for e in ex] == ["ZS"] and "Exit rule met again today." in ex[0]["text"]
    # a stop raise is an action with its price; a "last day tomorrow" notice is not a stop change (Dec 4, 2026)
    assert [x["ticker"] for x in stops] == ["HPE"] and stops[0]["text"].startswith("HPE: raise the stop to $101.50 (sent Fri Dec 4 12:26 PM).")
    assert [x["text"] for x in coming] == ["GEN: Mon Dec 7 (the next session) is the last day of its hold window. If neither the target "
                                           "nor the stop fills first, the pre-close scan will tell you to sell at the close."]
    # the morning of SONY's last day it is today's; an exit for a position replaces its notice
    morning = dt.datetime(2026, 12, 4, 6, 13, tzinfo=cal.PT)
    _, _, c2 = A.exits_waiting(A._docs(st, "alerts"), morning)
    assert [x["text"].split(" is the last")[0] for x in c2] == ["SONY: Fri Dec 4 (today)"]
    _w(st, "alerts", "x_2026-12-04_t4_TIME_STOP", type="exit", status="new", ticker="SONY", trade_id="t4", action="SELL AT CLOSE",
       urgency="today", text="Last day of the hold window.", created_at="2026-12-04T05:30:00-08:00")
    assert A.exits_waiting(A._docs(st, "alerts"), morning)[2] == []
    assert "SELL AT CLOSE (today, sent Fri Dec 4 12:26 PM)" in ex[0]["text"]


def test_questions_only_the_owner_can_answer_are_asked_until_answered(tmp_path):
    st = tmp_path / "st"
    _learning(st)
    acct, ws = A._doc(st, "learning", "account"), A._doc(st, "learning", "weakspots")
    qs = A.owner_questions(acct, ws, {})
    assert [q["key"] for q in qs] == ["over_limit:2026-11-20", "setting:risk_per_trade"]
    assert qs[0]["text"].startswith("On Fri Nov 20 the account held 13 positions and 143% of its value, against your limit of 7 "
                                    "(2 such days in the last 10 sessions). Was money borrowed on margin")
    reg = {"items": {"over_limit:2026-11-20": {"status": "open", "text": "Same question from the chat.", "asked": "2026-12-03"},
                     "q:margin_account": {"status": "open", "text": "Is your brokerage account a margin account?", "asked": "2026-12-04"}}}
    qs = A.owner_questions(acct, ws, reg)
    assert [q["key"] for q in qs] == ["over_limit:2026-11-20", "setting:risk_per_trade", "q:margin_account"]   # asked once
    assert qs[-1]["text"] == "Is your brokerage account a margin account? (asked Fri Dec 4)"
    done = {"items": {"over_limit:2026-11-20": {"status": "answered", "answer": "margin"}, "setting:risk_per_trade": {"status": "answered"}}}
    assert A.owner_questions(acct, ws, done) == []


def test_the_digest_says_what_is_new_and_posts_mornings_only_when_something_came_up(tmp_path):
    st, out = tmp_path / "st", tmp_path / "out"
    _day_of_runs(st)
    _alerts(st)
    _learning(st)
    d = A.collect(st, FRI_EVE)
    assert d["id"] == "attention-2026-12-04-evening" and d["post"] and d["slot"] == "evening"
    assert [x["group"] for x in d["needs_you"]] == ["orders", "orders", "orders", "exits", "stops", "questions", "questions"]
    assert all(x["new"] for x in d["needs_you"] + d["problems"]) and len(d["problems"]) == 2
    md = d["summary_md"]
    assert md.startswith("**Swing Desk, Fri Dec 4, evening**") and "**Needs you (7)**" in md and "*Orders to record*" in md
    assert "*Stop changes to make*\n5. HPE: raise the stop to $101.50" in md and "stop change to apply" not in md
    assert "**Coming up**\n- GEN: Mon Dec 7 (the next session) is the last day of its hold window." in md
    assert "**Problems in the runs (2), Claude is fixing them**" in md and "**Fixed**" in md
    assert "**Runs:** 4 of 4 ran today" in md
    assert "Portfolio (at the Fri Dec 4 close): today -0.21% (-$11, 1 of 1 trades won); this week +1.2% (+$61, 3 of 4 trades won)" in md
    assert "Promotion check: Promoted R_FIRST_PULLBACK" in md and "Changes (daily review): The top-up bar moved from 42 to 44." in md
    assert "Weak spot worked on today, A week worse than 9 in 10 tested weeks in this market: Deep Dip lost 2 of 2" in md
    # the CLI writes the document and the write for the runs collection
    A.main(["digest", "--state", str(st), "--out", str(out), "--now", FRI_EVE.isoformat()])
    w = json.loads((out / "writes.json").read_text())
    assert w[0][0]["collection"] == "runs" and w[0][0]["doc_id"] == "attention-2026-12-04-evening"
    saved = json.loads(pathlib.Path(w[0][0]["file_path"]).read_text())
    # the next morning: nothing new, so nothing is posted; what is left is "still open"
    _w(st, "runs", saved["id"], **{k: v for k, v in saved.items() if k != "id"}, posted_at="2026-12-04T18:28:00-08:00")
    sat = dt.datetime(2026, 12, 5, 6, 13, tzinfo=cal.PT)
    m = A.collect(st, sat)
    assert m["slot"] == "morning" and not m["post"] and not any(x["new"] for x in m["needs_you"] + m["problems"])
    assert "*(still open)*" in m["summary_md"] and m["fixed"] == []                 # fixes are reported once
    # a new problem in the morning is posted
    _scan(st, "20261205-0600-manual", "manual", "2026-12-05T06:00:00-08:00", run_issues=["The pre-market prices were 20 minutes late."])
    m2 = A.collect(st, sat)
    assert m2["post"] and [x["text"] for x in m2["problems"] if x["new"]] == ["The pre-market prices were 20 minutes late."]


def test_an_all_clear_evening_says_so_in_one_line(tmp_path):
    st = tmp_path / "st"
    _scan(st, "a", "premarket", "2026-12-04T05:18:00-08:00")
    _scan(st, "b", "preclose", "2026-12-04T12:26:00-08:00")
    _scan(st, "c", "postclose", "2026-12-04T14:06:00-08:00")
    _w(st, "journal", "2026-12-04-1514", date="2026-12-04", started_at="2026-12-04T15:14:00-08:00")
    d = A.collect(st, FRI_EVE)
    assert d["post"] and d["needs_you"] == [] and d["problems"] == []
    assert d["summary_md"].split("\n")[2] == "**Nothing needs you today.**" and "**Runs:** 4 of 4 ran today" in d["summary_md"]


def test_the_attention_export_reads_only_small_pieces_and_the_chat_runs_it_twice_a_day():
    calls, marker = EX.plan("attention", "https://claude.ai/artifact/X", "/tmp/a", dt.date(2026, 12, 4))
    text = "\n".join(calls)
    assert '"collection" "alerts"' not in text and 'collection "alerts", query {"where": [["created_at", ">=", "2026-11-20"]]' in text
    assert 'collection "scans", query {"where": [["started_at", ">=", "2026-12-02"]]' in text
    assert 'collection "journal", query {"where": [["date", ">=", "2026-11-30"]]' in text   # 4 days: a long weekend's Monday finds Friday
    for did in ("account", "weakspots", "questions", "review_log"):
        assert f'collection "learning", doc_id "{did}"' in text
    assert 'collection "learning", query' not in text and marker["windows"]["alerts"]["since"] == "2026-11-20"
    rb = (ROOT / "engine" / "runbook.py").read_text()
    assert "Everything that needs the owner goes to the Swing Desk chat (the owner, Dec 4, 2026, 8:40 AM" in rb
    assert "runs/attention-<date>-<morning|evening>" in rb and "learning/questions" in rb


def test_a_summary_the_chat_never_posted_is_flagged_so_the_owner_hears_of_it(tmp_path):
    st = tmp_path / "st"
    _w(st, "runs", "attention-2026-12-03-evening", date="2026-12-03", slot="evening", at="2026-12-03T18:13:00-08:00",
       post=True, keys=[])
    d = A.collect(st, FRI_EVE)
    assert d["checkin_missing"] == "attention-2026-12-03-evening" and d["post"]
    assert d["problems"][0]["run"] == "Swing Desk chat check-in" and "was never posted in this chat" in d["problems"][0]["text"]
    _w(st, "runs", "attention-2026-12-03-evening", date="2026-12-03", slot="evening", at="2026-12-03T18:13:00-08:00",
       post=True, keys=[], posted_at="2026-12-03T18:29:00-08:00")
    assert "checkin_missing" not in A.collect(st, FRI_EVE)


def test_fixes_are_one_short_line_each_and_the_first_summary_skips_old_ones(tmp_path):
    # Dec 4, 2026: the first summary listed two problems of one scan with the same long fix twice, and fixes made days
    # before. A fix is one line (its short text, else its first sentence); with no earlier summary, the last day only.
    st = tmp_path / "st"
    fix = "The run had already handled it and the results were complete. Cause of the late data: GitHub started late."
    _scan(st, "20261204-0518-premarket", "premarket", "2026-12-04T05:18:40-08:00",
          run_issues=["The data was late.", "A news page was refused."],
          issues_resolved=[{"issue": "The data was late.", "fix": fix, "at": "2026-12-04T09:00:00-08:00"},
                           {"issue": "A news page was refused.", "fix": fix, "at": "2026-12-04T09:00:00-08:00"}])
    _w(st, "runs", "chat-20261202-notes", at="2026-12-02T09:00:00-08:00", issues=["Old note."],
       issues_resolved=[{"issue": "Old note.", "fix": "Checked, nothing lost.", "at": "2026-12-02T10:00:00-08:00"}])
    _w(st, "runs", "chat-20261204-notes", at="2026-12-04T09:00:00-08:00", issues=["Setup note."],
       issues_resolved=[{"issue": "Setup note.", "fix": "A long explanation. More words.", "short": "Routine setup, not a problem.",
                         "at": "2026-12-04T11:00:00-08:00"}])
    d = A.collect(st, FRI_EVE)
    fixed = d["summary_md"].split("**Fixed**\n")[1].split("\n\n")[0].split("\n")
    assert fixed == ["- Pre-market scan, Fri Dec 4 5:18 AM: The run had already handled it and the results were complete. (2 problems)",
                     "- Chat run chat-20261204-notes: Routine setup, not a problem."]
    assert not any("Old note" in f["issue"] for f in d["fixed"])


SAT_EVE = dt.datetime(2026, 12, 5, 18, 13, tzinfo=cal.PT)


def test_long_lines_end_at_a_sentence_and_the_weekly_verdict_is_kept(tmp_path):
    """Dec 5, 2026: the evening summary cut the weekly change line at 500 characters, mid-word ("the daily prom"),
    and dropped its verdict ("The live setup stays")."""
    st = tmp_path / "st"
    verdict = "The live setup stays (Saturday's run tries again next week; the daily promotion check can still promote a research idea)."
    long_change = ("Weekly recalibration ran on fresh data, but its setup did not beat the live one when the desk was replayed on "
                   "2022-now signals with each: A+ win rate 81.4% live vs 78.8%; win rate of every setup sent 80.2% live vs 78.2%; "
                   "win rate of every setup sent, 2024-now 83.0% live vs 81.1%; weeks reaching the weekly minimum 96.5% live vs "
                   "82.1%; simulated account growth a year 43.8% live vs 23.4%; worst drawdown -8.2% live vs -17.4%. " + verdict)
    _w(st, "journal", "2026-12-05-weekly", date="2026-12-05", started_at="2026-12-05T10:14:00-08:00", changes=[long_change])
    d = A.collect(st, SAT_EVE)
    line = next(t for t in d["today"] if t.startswith("Changes (weekly recalibration): "))
    assert verdict in line and line.endswith(verdict)
    many = long_change + " " + " ".join(f"Extra sentence number {i} with a few more words in it." for i in range(40))
    cut = A._clip(many, 900)
    assert len(cut) <= 902 and cut.endswith(". \u2026") and verdict in cut
    assert A._clip("one two three four five six seven eight nine ten", 20) == "one two three four \u2026"
    assert A._clip("short line", 900) == "short line"


def test_a_day_without_a_review_still_gets_the_23_5_update(tmp_path):
    """The owner (Dec 4, 2026) asked for a daily 23/5 update in the evening summary. On a weekend or a holiday no review
    runs, so the summary carries the latest review's reading, dated; a problem it named was already reported that day."""
    st = tmp_path / "st"
    _w(st, "journal", "2026-12-04-1514", date="2026-12-04", started_at="2026-12-04T15:14:00-08:00",
       overnight_watch={"timing": {"lines": ["Before the night session (it opens Sun Dec 6, 9 PM ET): 1,560 of 2,173 traded in the pre-market.",
                                             "The price feed missed a session. Tell Claude in the Swing Desk chat."]}})
    d = A.collect(st, SAT_EVE)
    assert d["watch_23_5"][0] == ("No daily review today (it runs on trading days); the latest reading, from the Fri Dec 4 review:")
    assert d["watch_23_5"][1].startswith("Before the night session") and len(d["watch_23_5"]) == 3
    assert not any("Tell Claude" in p.get("text", "") for p in d["problems"])
    assert "**23/5 trading watch**" in d["summary_md"] and "- No daily review today" in d["summary_md"]
    # Dec 15, 2026: on a trading day before 3:12 PM the review is still to come, not absent
    tue = SAT_EVE.replace(year=2026, month=12, day=8, hour=12, minute=44)
    d_ = A.collect(st, tue)
    assert d_["watch_23_5"][0] == "Today's daily review has not run yet (due 3:12 PM); the latest reading, from the Fri Dec 4 review:"
    # on a day with a review, its own reading is used: an older one is never carried over it (a review without
    # a reading is a problem from the first night session on: tests/test_timing_study.py)
    st2 = tmp_path / "st2"
    _w(st2, "journal", "2026-12-04-1514", date="2026-12-04", started_at="2026-12-04T15:14:00-08:00")
    _w(st2, "journal", "2026-12-03-1514", date="2026-12-03", started_at="2026-12-03T15:14:00-08:00",
       overnight_watch={"timing": {"lines": ["Thursday's reading."]}})
    d2 = A.collect(st2, FRI_EVE)
    assert d2["watch_23_5"] == []


def test_a_missed_run_is_made_up_by_the_next_task_not_by_a_backup_check():
    """Dec 14, 2026: five backup checks were removed (none had run anything in 26 trading days and 6 weekends).
    The late check covers the pre-close scan, the daily review the post-close scan, the next review a missed review,
    Sunday's refresh the recalibration; only the pre-market check keeps a backup check."""
    day = dt.date(2026, 12, 15)
    at = lambda h, m: dt.datetime(2026, 12, 15, h, m, tzinfo=cal.PT)
    states = lambda scans, journal, now: {r["key"]: r for r in A.run_states(scans, journal, day, now)}
    late = [{"id": "l", "mode": "preclose", "late_check": True, "status": "ok", "started_at": "2026-12-15T12:48:00-08:00"}]
    rs = states(late, [], at(18, 13))
    assert rs["preclose"] == {"key": "preclose", "label": "Pre-close exit scan", "at": "12:25", "state": "covered",
                              "text": "did not run; the late check at 12:48 PM sent its alerts"}
    assert rs["preclose_late"]["state"] == "ok"
    rs = states([], [], at(12, 50))                       # no scan at all: the late check still has time
    assert rs["preclose"]["state"] == "pending" and rs["preclose"]["text"] == "not in yet; the 12:47 PM late check makes it up"
    rs = states([], [], at(18, 13))
    assert rs["preclose"]["text"] == "it did not run, and the 12:47 PM late check did not make it up"
    assert rs["premarket"]["text"] == "it did not run, and its backup check (5:47 AM) did not recover it"
    assert rs["postclose"]["text"] == "it did not run, and the daily review (3:12 PM) did not make it up"
    assert rs["learning"]["state"] == "pending" and rs["learning"]["text"] == "not in yet; the 5:37 PM snapshot run makes it up"
    assert states([], [], at(18, 40))["learning"]["text"] == "it did not run, and the 5:37 PM snapshot run did not make it up"
    assert states([], [], at(15, 40))["postclose"]["state"] == "pending"      # the review is running it first
    assert states([], [], at(15, 40))["learning"]["text"] == "not in yet; the 5:37 PM snapshot run makes it up"
    # a half day has its own late check at 9:47 AM (a dated one-off): it covers the 9:20 AM scan the same way
    eve = dt.datetime(2026, 12, 24, 9, 40, tzinfo=cal.PT)
    half = {r["key"]: r for r in A.run_states([], [], eve.date(), eve)}
    assert half["preclose"]["text"] == "not in yet; the 9:47 AM late check makes it up" and half["preclose_late"]["state"] == "due"
    lt = [{"id": "h", "mode": "preclose", "late_check": True, "status": "ok", "started_at": "2026-12-24T09:48:00-08:00"}]
    half = {r["key"]: r for r in A.run_states(lt, [], eve.date(), eve.replace(hour=18, minute=13))}
    assert half["preclose"]["state"] == "covered" and half["preclose"]["text"] == "did not run; the late check at 9:48 AM sent its alerts"
    assert half["preclose_late"]["text"] == "ran 9:48 AM"
    half = {r["key"]: r for r in A.run_states([], [], eve.date(), eve.replace(hour=18, minute=13))}
    assert half["preclose"]["text"] == "it did not run, and the 9:47 AM late check did not make it up"
    # the weekend
    sat = dt.datetime(2026, 12, 19, 18, 13, tzinfo=cal.PT)
    assert A.run_states([], [], sat.date(), sat)[0]["text"] == "not in yet; Sunday's 4:17 PM refresh makes it up"
    sun = dt.datetime(2026, 12, 20, 17, 30, tzinfo=cal.PT)
    wk, we = A.run_states([], [], sun.date(), sun)
    assert (wk["state"], wk["text"]) == ("pending", "not in yet; Sunday's 4:17 PM refresh makes it up")
    assert (we["state"], we["text"]) == ("pending", "not in yet; its second start at 5:17 PM makes it up")
    late_sun = sun.replace(hour=18, minute=13)
    assert A.run_states([], [], sun.date(), late_sun)[0]["text"] == "it did not run, and Sunday's 4:17 PM refresh did not make it up"
    assert A.run_states([], [], sun.date(), sun.replace(hour=18, minute=30))[1]["text"] == "it did not run, and its second start at 5:17 PM did not make it up"


def test_a_closed_question_is_never_asked_again(tmp_path):
    """Dec 15, 2026: the owner asked to stop asking two questions; a question marked closed is dropped like an answered one."""
    acct = {"summary": {"over_limit": {"day": "2026-10-06", "positions": 9, "invested": 1.3}, "positions": {"max": 6}}}
    q = {"items": {"over_limit:2026-09-29": {"status": "closed", "text": "Old question"},
                   "over_limit:2026-10-06": {"status": "closed"}, "other": {"status": "open", "text": "Still open"}}}
    out = A.owner_questions(acct, {}, q)
    assert [x["key"] for x in out] == ["other"]
    acct["summary"]["over_limit"]["day"] = "2026-10-07"            # another day of the same stretch
    assert [x["key"] for x in A.owner_questions(acct, {}, q)] == ["over_limit:2026-10-07", "other"]
    q["over_limit_closed_through"] = "2026-10-20"
    assert [x["key"] for x in A.owner_questions(acct, {}, q)] == ["other"]
