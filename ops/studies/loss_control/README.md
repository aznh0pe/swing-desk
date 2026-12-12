# Loss control (Dec 12, 2026)

The owner, Dec 12: the last trades took substantial losses. The last five closed trades all lost, and every one
was a **time stop**: held to the last day of its hold window under water. No stop was reached. (The trades
themselves are in the desk's private records, never in this public repo.) All five were entered in a calm market (SPY within about 1% of its 200-day) that turned into a selloff.

Tested on every live strategy, 2008-2021 and 2022-now (133,000 and 83,000 trades pooled):

| Idea | Result in both periods |
| --- | --- |
| Sell when the market turns to a selloff (`study.py`) | win rate -10 points, profit factor 1.50 -> 1.28 / 1.40 -> 1.24 |
| Sell a position still under water on day 3, 4 or 5 | win rate -3 to -14 points, profit factor lower |
| A 5-session hold limit | win rate -2 to -7 points, profit factor lower |
| Stops at 70% / 50% of their distance (`bear_exit.py`) | win rate -1 / -4 points, profit factor lower |
| Sell on the first close under the 200-day | win rate -1 to -4 points; profit factor up only for Leader as Fear Fades (+0.15 / +0.03) |
| Skip entries with SPY 0-2% above its 200-day or just back above it (`fragile.py`) | those entries won as often as the rest or more (75-94%) |
| No leveraged ETFs in ETF Uptrend as Fear Fades | leveraged ones won more and earned more (84-85%, PF 2.0-2.3) at larger losses; sizing already scales them down |
| **Two more sessions before the time stop** (`longer_hold.py`) | win rate and profit factor up for 5 strategies |

The time stops were selling recoveries. With two more sessions: Leader as Fear Fades (8 -> 10) win +1.3 / +2.6
points, profit factor +0.06 / +0.12; ETF Uptrend as Fear Fades (8 -> 10) +0.9 / +1.5, +0.05 / +0.23; Uptrend Gap-Down
Reclaim (5 -> 7) +2.3 / +0.7, +0.15 / +0.26; the two 20-day reclaim thrusts (8 -> 10) +0.9 to +1.2, +0.02 to +0.17.
Desk replay 2022-now through the weekly adoption gate (`hold_gate.py`): A+ win rate 81.0% -> 82.6%, every setup sent
79.9% -> 81.4%, A+ profit factor 2.03 -> 2.26, growth 43.3% -> 46.2% a year, worst drawdown -8.5% -> -8.2%, weekly
coverage unchanged. Four more sessions passed too but grew less and drew down more (-9.7%).

What changed in the engine:
- `engine/holds.py`: the hold window is checked by rule in every weekly recalibration and every checks run (inside
  the tier-check step) and lengthened only through both periods and the adoption gate.
- `engine/traderecord.py`: the daily review reads the real trades (win rate, profit factor, average win against
  average loss, how each trade ended, streaks) and raises `loss_streak` / `loss_size` weak spots to study the same day.
- `engine/backtest.py`: the simulator can measure a market-turn exit and an under-water exit (`manage`), so the next
  idea of this kind is a five-minute test.

Run: `python3 <script> <data dir> <state dir> <out.json>` (state = an export or an unpacked snapshot).
