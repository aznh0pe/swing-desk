# Dec 16, 2026: short-sale volume and the volatility of volatility (nightly sprint)

Market data only. Periods: 2011-2021 and 2022-now for short-sale volume (FINRA's files start Feb 28, 2011), 2008-2021
and 2022-now for the Cboe series. Every reading is the prior session's value: FINRA and Cboe publish after the close.

## 1. FINRA daily short-sale volume (ops/probes/shortvol.py: 6,740,712 rows, 3,970 sessions, 604 of the core tickers)

Readings (sv.py): yesterday's short share of off-exchange volume, its 3-day average, the same against the stock's own
60 sessions and against the other stocks that day, its 5-day change, and short and off-exchange volume against the
stock's usual volume. Median lift in win rate over the trade tables (sv2.py), 2011-2021 / 2022-now:

| Where | Best reading | Lift | Worst reading | Lift |
|---|---|---|---|---|
| Quiet calm-bull days, 13 trigger tables (base 72.8% / 71.0%) | short volume low against usual volume | +1.5 / +1.8 pts | short volume high against usual volume | -2.1 / -2.7 |
| Quiet calm-bull dips, 4 tables (67.2% / 65.0%) | short share low against own 60 sessions | +2.6 / +2.0 | short volume high | -2.0 / -1.8 |
| Stressed bull, 4 tables (72.7% / 68.7%) | short share lowest tenth of the day | +1.0 / +1.2 | short volume high | -3.6 / -0.7 |
| Calm bear, 4 tables (77.9% / 74.3%) | short share high | +1.2 / +1.7 | short share low (3-day) | -2.7 / -3.4 |
| Bear selloff, 4 tables (69.6% / 73.7%) | short share low against own 60 sessions | +1.5 / +2.1 | none past 1 point | |
| A+ setups, calm bull (82.6% / 83.5%) | short share in the lowest tenth | +3.4 / +5.8 (86.0% / 89.3%, PF 2.40 / 3.12) | off-exchange volume high | -1.6 / -1.3 |
| Live signals of every grade, calm bull (69.5% / 66.8%) | off-exchange volume low | +2.4 / +2.2 | short and off-exchange volume high | -2.6 to -3.0 / -3.9 to -4.4 |

Reading: the sign is steady (a dip that short sellers are pressing, or that trades unusually heavily off exchange,
wins a little less often; a quiet one a little more), but the size is 1 to 3 points. It is no A+ state and no new
strategy. It is a candidate input for the grading model (it needs FINRA's file in the daily data feed).

## 2. Volatility term structure, year by year (vt1.py, vt2.py; the Dec 15 first read looked large)

Calm bear market, a dip that closes green sold above the prior day's high (base 79.6% / 75.5%):

| VVIX 5-session change | 2008-2021 | 2022-now |
|---|---|---|
| down 3% or more | 81.5% of 3,748 | 77.3% of 4,727 |
| down 6% or more | 81.7% of 2,735 | 81.3% of 3,393 |
| down 9% or more | 87.3% of 1,548 | 82.4% of 2,506 |
| down 12% or more | 89.1% of 503 | 80.6% of 1,276 |
| down 6%+, month-end sessions only | 78.8% of 816 | 86.0% of 1,984 |
| down 6%+, NOT month-end | 82.9% of 1,919 (PF 3.36) | 74.7% of 1,409 (PF 1.15; 68.3% by signal day) |

On unseen data the lift belongs to the days that were also month-end, which the desk already trades since Dec 16
(R_TOM_CALM_BEAR_GREEN_DIP). Away from month-end a falling VVIX did not hold: not a second calm-bear state.
9-day volatility low against the VIX: 85.2% / 79.0% on 36 / 27 days, too few. Term structure easing: 12 unseen days.

Bear selloff, live signals of every grade (base 70.6% / 73.2%): VVIX in the top tenth (128.5+) 86.6% of 1,191 /
88.3% of 2,806 (PF 3.47 / 7.53; 78.7% / 84.0% by signal day on 32 / 21 days), but 63% over the 17 such days of 2020;
VIX 11%+ over the 3-month VIX 86.2% / 95.1% on 35 / 6 days. Open: how many of these days already have an A+ setup
from the selloff specialists (the next session reads that before any design).
