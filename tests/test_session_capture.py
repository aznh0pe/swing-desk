"""The feed's daily session capture (pipeline/fetch_data.py mode_sessions) leaves no ticker behind without saying so.

Dec 4, 2026, the first capture (a 60-day backfill): ACN and VYLR came back with no 30-minute bars, and by design the
next capture fetches only the last 5 days, so ACN would never get its 60 days. Thirteen tickers still on the list had
stopped trading in November (BKH, NWE, ROKU ...): asking for their bars fails every day and would hide real failures.
Now: tickers whose last daily bar is more than a week old are skipped and counted apart, a ticker with no stored
sessions gets 60 days once, the few a batch dropped get one more pass, and the ones still missing are named in
meta.json. A ticker fetched twice (5 and 60 days) does not count its bars twice.
"""
import datetime as dt
import pathlib
import sys
from zoneinfo import ZoneInfo

import pandas as pd

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))
import fetch_data as F  # noqa: E402

ET = ZoneInfo("America/New_York")


def _bars(tickers, day="2026-12-07"):
    rows = []
    for t in tickers:
        for hm in ("08:00", "09:30", "10:00", "16:30"):
            rows.append({"date": pd.Timestamp(f"{day} {hm}"), "ticker": t, "open": 10.0, "high": 10.2, "low": 9.8,
                         "close": 10.1, "volume": 0 if hm in ("08:00", "16:30") else 1000})
    return pd.DataFrame(rows)


def test_the_capture_backfills_new_tickers_retries_drops_skips_stopped_ones_and_names_failures(tmp_path, monkeypatch):
    out = tmp_path
    pd.DataFrame({"date": ["2026-12-07", "2026-12-07", "2026-12-07", "2026-11-09", "2026-12-07"],
                  "ticker": ["AAA", "BBB", "CCC", "OLD", "GONE"]}).to_csv(out / "daily.csv.gz", index=False)
    (out / F.SESSIONS_DIR).mkdir()
    F.summarize_sessions(_bars(["AAA", "CCC", "GONE"], "2026-12-04")).to_parquet(
        out / F.SESSIONS_DIR / "sessions_2026-12.parquet", index=False)
    calls = []

    def fake(tickers, period):
        calls.append((period, list(tickers)))
        if period == "60d":
            return _bars([t for t in tickers if t != "GONE"]), [t for t in tickers if t == "GONE"]
        first = len(calls) == 1
        drop = {"CCC", "GONE"} if first else {"GONE"}
        return _bars([t for t in tickers if t not in drop]), [t for t in tickers if t in drop]

    monkeypatch.setattr(F, "_session_bars", fake)
    monkeypatch.setattr(F, "errors", [])
    meta = {}
    F.mode_sessions(out, ["AAA", "BBB", "CCC", "OLD", "NEW", "GONE", "^VIX"], meta, dt.datetime(2026, 12, 7, 16, 45, tzinfo=ET))
    assert calls[0] == ("5d", ["AAA", "BBB", "CCC", "NEW", "GONE"])        # OLD stopped trading; ^VIX is an index
    assert calls[1] == ("60d", ["BBB", "NEW"])                              # never stored: 60 days once
    assert calls[2] == ("5d", ["CCC", "GONE"])                              # one more pass for the dropped ones
    assert meta["sessions_failed"] == 1 and meta["sessions_failed_tickers"] == ["GONE"] and meta["sessions_stale"] == 1
    rows = pd.read_parquet(out / F.SESSIONS_DIR / "sessions_2026-12.parquet")
    mon = rows[rows["date"] == pd.Timestamp("2026-12-07")]
    assert set(mon["ticker"]) == {"AAA", "BBB", "CCC", "NEW"}
    # BBB came in both the 5-day and the 60-day fetch: each bar counts once
    b = mon[mon["ticker"] == "BBB"].set_index("session")
    assert b.loc["regular", "bars"] == 2 and b.loc["pre", "bars"] == 1 and b.loc["regular", "volume"] == 2000
