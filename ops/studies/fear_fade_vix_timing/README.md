# Fear-Fade VIX timing: did the backtest read a VIX the desk cannot know at the buy? (Dec 5, 2026)

Both live Fear-Fade strategies need VIX down 15%+ over three days and buy near the close. The backtest reads VIX's
official close, published at 4:15 PM ET, 15 minutes after the 4:00 PM stock close the desk buys at. The live pre-close
scans read VIX at about 3:25 PM ET (the late check at about 3:47 PM ET). So yes: the tested record used a VIX value
the desk cannot know when it buys. This study measures what that look-ahead is worth.

Live parameters, matched to this week's re-test exactly: Leader as Fear Fades d = 0.15, target 2 ATR (6,521 | 3,013
trades); ETF Uptrend as Fear Fades d = 0.15, target 1.5 ATR, calm bull markets only (2,379 | 1,117 trades).
Figures are 2008-2021 | 2022-now. Run: `python3 vix_timing.py <data dir>`; numbers in `results.json`.

| VIX reading | Leader as Fear Fades | ETF Uptrend as Fear Fades |
|---|---|---|
| official close (as tested) | 77.9% of 6,521 \| 77.1% of 3,013 (PF 1.32 \| 1.67) | 82.2% of 2,379 \| 83.4% of 1,117 (PF 1.92 \| 1.70) |
| **at the scan (live rule), last-hour VIX move 1.5% to 4%** | **77.7-77.9% \| 77.2-77.6%** | **82.3-82.5% \| 82.7-83.1%** |
| prior close (known all day) | 76.2% of 6,913 \| 76.7% of 3,068 (PF 1.38 \| 1.78) | 79.0% of 2,337 \| 80.5% of 1,178 (PF 1.51 \| 1.55) |
| today's open (known from 9:30 AM) | 76.4% of 4,687 \| 76.3% of 2,342 | 80.5% of 1,509 \| 81.8% of 848 |
| condition held even at the day's VIX high | 75.9% \| 77.1% | 80.5% \| 80.3% |
| closed past the line, but not past it all day | 79.0% \| 77.1% | 83.2% \| 86.5% |
| touched the line, closed short of it | 74.2% \| 71.2% (PF 1.23 \| 1.07) | 80.0% \| 72.3% (PF 1.36 \| 0.79) |

The live-rule row is a model: VIX at the scan is the official close moved by a random last-hour change, kept inside
the day's high and low, 40 draws per size; the 10th-90th percentile of the draws spans 1 to 2.5 points.

## Decision

- **No rule change.** The look-ahead is real but worth under one point of win rate: the live reading, 25-50 minutes
  before VIX's close, keeps the tested record within 0.8 points in both periods. The tested numbers stand for the
  live rule.
- The two readings a backtest and a scan could share exactly cost more: the prior close 1.7 | 0.5 points (Leader)
  and 3.2 | 3.0 points (ETF), the open 0.9 to 1.8 points. Switching would trade a small, measured look-ahead for a
  larger, certain loss of win rate.
- Where the timing does matter: days when VIX broke the line late were the best (ETF 86.5% in 2022-now) and days
  when it touched the line and bounced back above it by the close were the weakest (ETF 72.3%, PF 0.79). These are
  the days the scan's reading can get wrong; together they move the expected record by well under a point.
- Re-test when there is enough intraday VIX to measure the last-hour move directly (the model assumes 1.5-4%).
