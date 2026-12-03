"""Dec 3, 2026: the 5:23 AM pre-market check sent two handled retries to the owner as a scan problem (late
pre-market data that a re-clone fixed; one refused news page read from another site), and the data was late because
GitHub started the morning's first data run at 5:18 AM. A run problem is something that cost the scan a result."""
import datetime as dt
import importlib.util
import pathlib

from engine import postprocess as PP, scan as SC

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("keeper_window", ROOT / "pipeline" / "keeper_window.py")
kw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(kw)

DATA = ("At 5:19 AM PT the data branch still had yesterday's pre-market prices (premarket_asof Dec 2); I re-cloned it at "
        "5:23 AM PT and got today's 5:19 AM PT pre-market data, so the scan ran on fresh prices.")
PAGE = ("One news page (Investing.com on the Nov 12 Global Payments takeover-talks drop) was refused for rate limiting; "
        "I read the same story on Seeking Alpha instead, so no verdict was affected.")
OK = {"data": {"status": "ok"}}


def test_the_two_dec_3_retries_are_notes_not_problems():
    assert PP.handled_note(DATA, OK) and PP.handled_note(PAGE, OK) and PP.handled_note(DATA + " " + PAGE, OK)


def test_anything_that_cost_a_result_stays_a_problem():
    assert not PP.handled_note(DATA, {"data": {"status": "stale"}})                    # the prices are not current
    assert not PP.handled_note(PAGE, OK, {"GPN": ("unverified", None, "")})             # a ticker ended unverified
    assert not PP.handled_note(PAGE, {"data": {"status": "ok"}, "news_unverified": ["GPN"]})
    assert not PP.handled_note("The data branch still had yesterday's pre-market prices after a re-clone.", OK)
    assert not PP.handled_note("One news page was refused for rate limiting and GPN was left unverified.", OK)
    assert not PP.handled_note("The alerts write was refused and had to be sent again.", OK)
    assert not PP.handled_note(PAGE + " The alerts write was refused and had to be sent again.", OK)


def test_the_news_check_is_told_a_refused_page_read_elsewhere_is_not_a_problem():
    assert "is not a run problem when the same story" in SC.NEWS_HOW and "do not add it to ISSUES" in SC.NEWS_HOW


def at(s):
    return dt.datetime.fromisoformat(s).replace(tzinfo=kw.ET)


def test_the_data_run_stays_alive_overnight_before_every_trading_day():
    assert kw.state(at("2026-12-02T16:39")) == "on" and kw.state(at("2026-12-02T16:40")) == "wait"   # Wed after the close
    assert kw.state(at("2026-12-03T03:00")) == "wait" and kw.state(at("2026-12-03T06:29")) == "wait"
    assert kw.state(at("2026-12-03T06:30")) == "on"                                     # 3:30 AM PT, never late
    assert kw.state(at("2026-12-04T16:40")) == "off"                                    # Friday evening: nothing till Monday
    assert kw.state(at("2026-12-06T12:00")) == "off" and kw.state(at("2026-12-06T12:30")) == "wait"   # Sunday, 18 h before
    assert kw.state(at("2026-11-26T10:00")) == "off" and kw.state(at("2026-11-26T13:00")) == "wait"   # Thanksgiving -> Friday
    assert kw.next_start(at("2026-12-04T17:00")) == at("2026-12-07T06:30")


def test_the_loop_sleeps_on_night_watch_and_the_schedule_restarts_it_every_evening():
    sh = (ROOT / "pipeline" / "refresh_loop.sh").read_text()
    assert '[ "$KEEP" -eq 0 ] || [ "$KEEP" -eq 2 ] || break' in sh and "sleep 300" in sh and "handed over to a new run" in sh
    wf = (ROOT / ".github" / "workflows" / "market-data.yml").read_text()
    assert 'cron: "9,39 0-10 * * 1-5"' in wf and 'cron: "9,39 17-23 * * 0"' in wf
