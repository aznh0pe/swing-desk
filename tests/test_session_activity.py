"""23/5 trading watch: how active each session outside regular hours is, counted by bars with trades, never by volume.

Dec 4, 2026: the first reading told the owner's summary that "the pre-market traded 0.0% and after hours 5.0% of the
day's volume on our list". Neither was true. The price feed (Yahoo's 30-minute bars with extended hours) carries the
prices of extended-hours trades but not their volume: on the 60-day backfill 0 of 95,285 pre-market rows had any
volume, and the after-hours volume was the regular session's closing auction landing in the first after-hours bar on
some days (69 to 1,809 of ~2,170 tickers a day, one or two bars, up to 120% of the regular session's volume). The same
rule would have said "no night trades on our list" on Dec 7 if the feed carries night prices without volume.

So engine/sessions.py market() counts the tickers that traded in each session by their bars: any bar at night and in
the pre-market, and a bar after the first after-hours half-hour (two or more bars) after hours. The after-hours count
is the trade date before, because the feed captures a day about 40 minutes after the close, before its after-hours
session ends (Dec 4's capture had 254 tickers after 4:30 PM against 1,226 for the complete Dec 3).
"""
import pandas as pd

from engine import sessions as SS


def _rows(spec):
    """spec: (day, ticker, session, bars, volume)."""
    return pd.DataFrame([{"date": pd.Timestamp(d), "ticker": t, "session": s, "open": 10.0, "high": 10.1, "low": 9.9,
                          "close": 10.0, "volume": v, "bars": b} for d, t, s, b, v in spec])


def test_activity_is_counted_by_bars_with_trades_never_by_the_feeds_volume():
    df = _rows([
        ("2026-12-03", "AAA", "post", 1, 900_000),                   # only the closing auction's bar: not after hours
        ("2026-12-03", "BBB", "post", 5, 0), ("2026-12-03", "CCC", "post", 2, 75_000),   # trades after 4:30 PM
        ("2026-12-04", "AAA", "regular", 13, 1_000_000), ("2026-12-04", "BBB", "regular", 13, 2_000_000),
        ("2026-12-04", "CCC", "regular", 13, 500_000),
        ("2026-12-04", "AAA", "pre", 9, 0), ("2026-12-04", "BBB", "pre", 3, 0),   # the feed's pre-market volume: 0
        ("2026-12-04", "AAA", "post", 2, 0), ("2026-12-04", "BBB", "post", 2, 0), ("2026-12-04", "CCC", "post", 2, 0),
    ])
    mk = SS.market(df, {})
    assert mk["traded"] == {"night": 0, "pre": 2, "post": 2} and mk["tickers"] == 3 and mk["post_date"] == "2026-12-03"
    assert mk["half_hours"]["pre"] == 6 and mk["half_hours"]["post"] == 3
    assert "volume_share" not in mk
    ln = SS.lines({"start": "2026-12-07", "sessions_since": 0}, mk)[0]
    assert ln == ("Before the night session (it opens Sun Dec 6, 9 PM ET): of our 3 stocks and ETFs, 2 traded in the "
                  "pre-market on Fri Dec 4 (in a median 6 of its 11 half-hours) and 2 after hours on Thu Dec 3 "
                  "(after 4:30 PM).")
    assert "volume" not in ln and "%" not in ln


def test_night_trades_count_even_when_the_feed_gives_them_no_volume():
    df = _rows([
        ("2026-12-04", "AAA", "post", 6, 0), ("2026-12-04", "BBB", "post", 1, 50_000),
        ("2026-12-07", "AAA", "regular", 13, 1_000_000), ("2026-12-07", "BBB", "regular", 13, 2_000_000),
        ("2026-12-07", "AAA", "night", 4, 0), ("2026-12-07", "BBB", "night", 8, 0),   # prices without volume: trades
        ("2026-12-07", "AAA", "pre", 7, 0),
    ])
    mk = SS.market(df, {})
    assert mk["night_tickers"] == 2 and mk["half_hours"]["night"] == 6
    ln = SS.lines({"start": "2026-12-07", "sessions_since": 1}, mk)[0]
    assert ln == ("Night session 1 (Mon Dec 7): 2 of our 2 stocks and ETFs traded at night (in a median 6 of its 14 "
                  "half-hours); 1 traded in the pre-market (in a median 7 of its 11 half-hours) and 1 after hours on "
                  "Fri Dec 4 (after 4:30 PM).")
    # a feed with no night bars at all is said plainly, and Claude checks the feed
    none = SS.market(df[df["session"] != "night"], {})
    assert none["night_tickers"] == 0
    ln0 = SS.lines({"start": "2026-12-07", "sessions_since": 1}, none)[0]
    assert ln0 == ("Night session 1 (Mon Dec 7): the price feed showed no night trades on our list (1 traded in the "
                   "pre-market and 1 after hours on Fri Dec 4 (after 4:30 PM)). Claude is checking whether the feed "
                   "carries the night session.")


def test_after_a_half_day_after_hours_counts_from_1_30_pm():
    df = _rows([("2026-11-27", "AAA", "regular", 7, 1_000_000), ("2026-11-27", "AAA", "post", 4, 0),
                ("2026-11-30", "AAA", "regular", 13, 1_000_000), ("2026-11-30", "AAA", "pre", 2, 0)])
    ln = SS.lines({"start": "2026-12-07", "sessions_since": 0}, SS.market(df, {}))[0]
    assert ln.endswith("1 traded in the pre-market on Mon Nov 30 (in a median 2 of its 11 half-hours) and 1 after hours "
                       "on Fri Nov 27 (after 1:30 PM).")
