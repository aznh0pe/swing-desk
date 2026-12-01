"""Dec 1, 2026: the 5:21 AM pre-market check left GEN, an open position, "NOT VERIFIED". Its three searches all named
"December 2026" on the 1st of the month and found only quote pages, filings and a dividend notice. One undated search
("Gen Digital GEN stock news") found dated headlines at once. The news on a position must never be left unread:
better searches first, a longer ladder for what you hold, dated company items count, and a check that still fails
is a run problem (red banner, headline, phone alert), never a quiet line."""
from engine import scan


def test_early_in_a_month_the_searches_ask_for_the_month_that_has_news():
    q = scan.news_queries("Gen Digital", "GEN", "2026-12-01")
    assert q == ["Gen Digital GEN news November 2026 December 2026", "Gen Digital GEN stock news",
                 "GEN stock latest news headlines December 1, 2026"]
    late = scan.news_queries("Gen Digital", "GEN", "2026-12-15")
    assert late[0] == "Gen Digital GEN news December 2026"
    assert scan.news_queries("Gen Digital", "GEN", "2027-01-04")[0] == "Gen Digital GEN news December 2026 January 2027"


def test_what_you_hold_gets_the_long_ladder_and_setups_keep_three():
    deep = scan.news_queries("Gen Digital", "GEN", "2026-12-01", deep=True)
    assert len(deep) == 8 and len(set(deep)) == 8
    assert "Gen Digital GEN news December 2026" in deep and "GEN stock news today" in deep
    plan = scan.news_plan({"session_day": "2026-12-01",
                           "news_names": {"GEN": ["Gen Digital", "stock"], "XLP": ["Consumer Staples", "etf"],
                                          "NEWCO": ["Newco", "stock"]},
                           "positions": [{"ticker": "GEN", "last": 30, "pm_last": 30.5},
                                         {"ticker": "XLP", "last": 91, "pm_last": None}]},
                          [{"ticker": "NEWCO", "id": "e1", "score": 90}])
    items = {i["ticker"]: i for i in plan["items"]}
    assert items["GEN"]["deep"] is True and len(items["GEN"]["queries"]) == 8
    assert items["NEWCO"]["deep"] is False and len(items["NEWCO"]["queries"]) == 3
    assert "dated company item counts" in plan["how"] and "run every one of its queries" in plan["how"]


def test_the_dashboard_shows_when_an_unverified_position_was_last_read(tmp_path):
    import pathlib, re, shutil, subprocess, json
    src = (pathlib.Path(__file__).resolve().parents[1] / "dashboard" / "index.html").read_text()
    assert "Last read: headlines through" in src
    if not shutil.which("node"):
        return
    fn = re.search(r"function positionNewsStatus\(t\) \{.*?\n\}", src, re.S).group(0)
    f = tmp_path / "n.js"
    f.write_text("""const S = {scans: [
  {started_at: "2026-12-01T05:21", status: "ok", position_news_status: {GEN: {status: "unverified", note: "x"}, ALLE: {status: "clean", through: "2026-11-30"}}},
  {started_at: "2026-11-30T14:07", status: "ok", position_news_status: {GEN: {status: "clean", through: "2026-11-29", note: "dividend"}}}]};
""" + fn + """
console.log(JSON.stringify([positionNewsStatus({ticker: "GEN"}), positionNewsStatus({ticker: "ALLE"})]));""")
    gen, alle = json.loads(subprocess.run(["node", str(f)], capture_output=True, text=True, timeout=30).stdout)
    assert gen["status"] == "unverified" and gen["last"]["through"] == "2026-11-29" and gen["last"]["at"] == "2026-11-30T14:07"
    assert alle["status"] == "clean" and "last" not in alle
