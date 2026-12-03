# The risk settings, decided on both periods (Dec 3, 2026)

The owner, Dec 3, 2026, 12:55 PM: "you're the professional here. use data, research, facts, insights, and everything
to factor the best decision." The study behind the written rules in `engine/growth.py` (above `risk_verdict`), the
weekly `grading.growth_check` and `risk.step_down_mode`. Input and account as in `../win_rate_first` (the Nov 14,
2026 book; 7 positions, 14% cap, one order per free slot). Run `decide.py` from this folder with the backtest
output one level up (`../bt_base/`). Figures are 2008-2021 | 2022-now.

| risk per trade | growth a year | worst drawdown | growth per point of drawdown |
|---|---|---|---|
| 1% | 7.9% \| 18.1% | -11.0% \| -4.5% | 0.72 \| 4.02 |
| 1.5% | 11.0% \| 27.7% | -15.5% \| -6.0% | 0.71 \| 4.60 |
| 2% (kept) | 12.5% \| 36.6% | -19.4% \| -7.3% | 0.64 \| 4.98 |
| 2.5% | 13.1% \| 43.3% | -22.5% \| -9.1% | 0.58 \| 4.74 |
| 3% | 13.2% \| 47.9% | -25.2% \| -11.0% | 0.52 \| 4.36 |
| 4% | 13.4% \| 50.9% | -28.3% \| -13.8% | 0.47 \| 3.68 |

At 2% the worst year was -7.9% against -13.2% at 3%, and the longest stretch under water 9.7 months against 16.1.
**Risk per trade stays at 2%: past it the 2008-2021 account gains under a point of growth for 3 to 9 points of
drawdown.** It moves up only when the next step is faster and keeps its growth per point of drawdown in both
periods, and the live record has 100 closed trades winning in line with the test.

Whole shares on a $5,000 account (fixed size): rounded down 11.8 points a year, drawdown -8.7% (1.36 a point) |
28.1, -6.3% (4.43); rounded up to at most 1.15x the 2% line 12.0, -9.0% (1.32) | 29.7, -7.4% (4.03), with 35% | 52%
of trades above the 2% line. **Rounding stays down.**

The automatic risk step-down (to 1.25% while the account is 8% under its peak, or the last 20 trades won under
60%): off 12.5%, -19.4% | 36.6%, -7.3%; either alarm (live) 9.9%, -18.7% | 34.9%, -7.0%; both alarms 11.9%, -18.7% |
36.6%, -7.3%. Both alarms grew at least as fast as either in 27 of 27 threshold variations (worst drawdown 1.4
points deeper on average in 2008-2021). If the edge failed outright (average trade -0.5%) the account lost 92.5% |
46.7% with the step-down off, 85.4% | 40.6% with either alarm and 90.6% | 44.4% with both. **The weekly run re-tests it and writes `risk.step_down_mode`: "both"
only when that is at least as fast in both periods and no more than a point deeper.**

Other findings: the tested account is 25% | 22% invested on average (2.05 | 2.15 of 7 positions); two orders per
free slot 12.8% | 38.0%; ten positions at 9.8% 10.5% | 37.8%; five at 19.6% 13.4% | 30.2%; two top-ups a weekday
18.7% | 37.5% with drawdowns of -21.7% | -15.1% and 71% | 72% won. A+ setups on ETFs won 80.6% of 823 | 81.0% of
295 against 78.5% of 5,686 | 77.7% of 2,200 on stocks (delisted stocks are missing from the stock figures).
