"""Dec 15, 2026: the owner asked for every follow-up and issue from the other tasks to reach the Swing Desk chat, so he
never has to open their threads. ops/chat_relay.py posts what is new after each market run; the digest run lists the
scheduled tasks' health. Made-up rows only (no real trades)."""
import datetime as dt
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "ops"))
from engine import attention as A, calendar as cal  # noqa: E402
import chat_relay as R  # noqa: E402

NOW = dt.datetime(2026, 12, 8, 12, 42, tzinfo=cal.PT)   # a Tuesday


def _w(st, coll, did, **fields):
    p = pathlib.Path(st) / coll
    p.mkdir(parents=True, exist_ok=True)
    (p / f"{did}.json").write_text(json.dumps({"id": did, "data": {"id": did, **fields}, "version": 1}))


def _state(tmp_path, alert_status="new"):
    st = tmp_path / "st"
    _w(st, "scans", "20261208-1226-preclose", mode="preclose", started_at="2026-12-08T12:26:00-08:00", status="ok",
       session_day="2026-12-08", positions=[
           {"ticker": "AAA", "trade_id": "t_a", "status": {"code": "EXIT_RULE", "tone": "sell", "label": "SELL AT TODAY'S CLOSE",
                                                         "detail": "Exit rule met."}},
           {"ticker": "BBB", "trade_id": "t_b", "status": {"code": "HOLD", "tone": "hold", "label": "KEEP HOLDING"}}])
    _w(st, "alerts", "x_a", type="exit", ticker="AAA", trade_id="t_a", status=alert_status, action="SELL AT CLOSE",
       urgency="today", created_at="2026-12-08T12:26:10-08:00", text="Exit rule met.")
    return st


def test_a_sell_today_is_relayed_once_and_before_the_close(tmp_path):
    st = _state(tmp_path)
    seen = tmp_path / "seen.json"
    out = R.render(R.report(st, seen, NOW))
    assert "**Act on these today**" in out and "AAA: SELL AT TODAY'S CLOSE. Exit rule met." in out
    assert "BBB" not in out
    assert out.count("AAA") == 1                      # not repeated under "Exits waiting"
    assert R.render(R.report(st, seen, NOW + dt.timedelta(minutes=5))) == "NOTHING NEW"


def test_an_exit_the_owner_already_handled_is_not_repeated(tmp_path):
    st = _state(tmp_path, alert_status="dismissed")
    assert "AAA" not in R.render(R.report(st, tmp_path / "seen.json", NOW))


def test_relay_slots_follow_the_trading_calendar():
    assert R.next_slot(NOW) == dt.datetime(2026, 12, 8, 16, 20, tzinfo=cal.PT)
    fri_eve = dt.datetime(2026, 12, 11, 17, 0, tzinfo=cal.PT)
    assert R.next_slot(fri_eve) == dt.datetime(2026, 12, 14, 6, 5, tzinfo=cal.PT)
    half = dt.datetime(2026, 12, 24, 7, 0, tzinfo=cal.PT)
    assert R.next_slot(half) == dt.datetime(2026, 12, 24, 9, 32, tzinfo=cal.PT)


def test_the_digest_reports_scheduled_tasks_that_failed(tmp_path):
    st = _state(tmp_path)
    tf = tmp_path / "tasks.txt"
    tf.write_text("trig_1|Swing Desk: pre-close scan|true|ROUTINE_RUN_STATUS_SUCCEEDED|2026-12-08T20:25Z|2026-12-09T20:25Z\n"
                  "trig_2|Swing Desk: night watch|true|ROUTINE_RUN_STATUS_FAILED|2026-12-08T05:00Z|2026-12-09T05:00Z\n"
                  "trig_3|Swing Desk: one-off|true|none|-|-\n"
                  "trig_4|Swing Desk: digest|true|ROUTINE_RUN_STATUS_RUNNING|2026-12-09T02:13Z|2026-12-10T02:13Z\n"
                  "trig_5|Swing Desk: digest itself|true|ROUTINE_RUN_STATUS_PENDING|2026-12-09T02:13Z|2026-12-10T02:13Z\n")
    d = A.collect(st, NOW.replace(hour=18, minute=13), "evening", tf)
    bad = [t for t in d["task_health"] if not t["ok"]]
    assert [t["id"] for t in bad] == ["trig_2", "trig_3"]
    assert any(p["run"] == "Scheduled task" and "night watch" in p["text"] and "failed" in p["text"] for p in d["problems"])
    assert any("has no next run" in p["text"] for p in d["problems"])
    _w(st, "runs", "attention-2026-12-08-evening", at="2026-12-08T18:14:00-08:00", task_health=d["task_health"])
    out = R.render(R.report(st, tmp_path / "seen.json", NOW.replace(hour=18, minute=30)))
    assert "night watch" in out and "pre-close scan" not in out
