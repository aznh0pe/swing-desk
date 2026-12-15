"""Dec 9, 2026, the owner's standing order: the news check on a stock he holds ends in the desk's own call.
SELL becomes an exit alert, the position's instruction and the dashboard card; HOLD keeps the plan. A caution or
avoid on a held stock is sent back for a real call."""
import datetime as dt
import json
import pathlib
import shutil
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from engine import calendar as cal, postprocess as pp, scan  # noqa: E402


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    b = tmp_path_factory.mktemp("call")
    subprocess.run([sys.executable, str(ROOT / "tests" / "make_synth.py"), str(b / "synth")], check=True, capture_output=True)
    st = b / "state"
    for sub in ("config", "ledger", "trades", "alerts", "scans"):
        (st / sub).mkdir(parents=True)
    (st / "config" / "settings.json").write_text(json.dumps({"initial_balance": 5000, "income_pct": 30, "max_open_positions": 5}))
    (st / "ledger" / "initial.json").write_text(json.dumps({"id": "initial", "type": "initial", "amount": 5000, "date": "2026-11-01"}))
    (st / "trades" / "t1.json").write_text(json.dumps({
        "id": "t1", "status": "open", "ticker": "S01", "strategy": "MR_STRETCH", "entry_price": 50.0, "entry_date": "2026-11-03",
        "shares": 5, "stop": 1.0, "target": 9999.0, "max_hold": 8, "dyn_exit": "none"}))
    return b


def _run(b, i, when, mode, news):
    now = dt.datetime.strptime(when, "%Y-%m-%d %H:%M").replace(tzinfo=cal.PT)
    out = b / f"o{i}"
    scan.run(mode, str(b / "synth"), str(b / "state"), str(out), now=now)
    res = pp.apply(str(out), news, state_dir=str(b / "state")) if news is not None else {}
    for f in (out / "docs" / "scans").glob("*.json"):
        shutil.copy(f, b / "state" / "scans" / f.name)
    doc = json.loads((out / "scan.json").read_text())["scan"]
    return doc, (out / "digest.md").read_text(), (out / "headline.txt").read_text(), res


def test_the_plan_asks_for_the_desks_call(base):
    doc, *_ = _run(base, 0, "2026-11-05 05:20", "premarket", None)
    plan = json.loads((base / "o0" / "news_plan.json").read_text())
    item = next(i for i in plan["items"] if i["ticker"] == "S01")
    assert item["kind"] == "position" and "TICKER=sell@" in item["verdict_rule"] and "TICKER=hold@" in plan["open_positions"]


def test_avoid_on_a_held_stock_is_sent_back(base):
    *_, res = _run(base, 1, "2026-11-05 05:21", "premarket", ["S01=avoid@2026-11-05:guidance cut"])
    assert "S01: open position, so caution or avoid is not an answer" in res.get("NEWS_CHECK_MISSING", "")


def test_sell_is_an_exit_alert_and_carries_to_the_next_scan(base):
    doc, digest, headline, res = _run(base, 2, "2026-11-05 05:22", "premarket", ["S01=sell@2026-11-05:guidance cut and an offering"])
    pos = next(p for p in doc["positions"] if p["ticker"] == "S01")
    assert pos["status"]["code"] == "NEWS_SELL" and pos["status"]["label"].startswith("SELL AT THE OPEN")
    assert doc["counts"]["exit_alerts"] >= 1 and "exit alert" in headline
    assert "DESK CALL: SELL" in digest and "SELL AT THE OPEN: NEWS" in digest and "NEWS_CHECK_MISSING" not in res
    doc2, digest2, headline2, _ = _run(base, 3, "2026-11-05 12:31", "preclose", None)   # no news check of its own
    pos2 = next(p for p in doc2["positions"] if p["ticker"] == "S01")
    assert pos2["status"]["code"] == "NEWS_SELL" and "CLOSE" in pos2["status"]["label"] and "exit alert" in headline2
    assert "DESK CALL: SELL" in digest2


def test_hold_keeps_the_plan(base):
    doc, digest, *_ = _run(base, 4, "2026-11-06 05:18", "premarket", ["S01=hold@2026-11-06:takeover talks reported"])
    pos = next(p for p in doc["positions"] if p["ticker"] == "S01")
    assert pos["status"]["code"] != "NEWS_SELL" and "DESK CALL: HOLD" in digest


def test_hold_news_never_says_keep_holding_when_the_exit_is_due():
    """Dec 15, 2026: a held stock's exit rule said SELL AT CLOSE while its news line said "keep holding". With an exit due,
    the news line says the news doesn't break the trade and points to the exit."""
    x = {"ticker": "S01", "verdict": "hold", "reason": "Analyst consensus Moderate Buy", "found_at": "2026-12-15T12:26:00-08:00"}
    plain = "\n".join(scan.news_lines(x))
    assert "keep holding" in plain
    due = "\n".join(scan.news_lines(x, "SELL AT TODAY'S CLOSE (before 1:00 PM PT): EXIT RULE MET"))
    assert "keep holding" not in due.lower().replace("no reason to keep holding", "")
    assert "DESK CALL: HOLD" not in due and "Its exit rule still applies: SELL AT TODAY'S CLOSE" in due
    assert "What the Tue Dec 15, 12:26 PM news check found: Analyst consensus Moderate Buy." in due
