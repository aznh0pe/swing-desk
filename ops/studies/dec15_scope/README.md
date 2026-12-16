# Dec 15, 2026: scope sprint (new kinds of information for A+ setups)

Owner's order (Dec 15, 8:58 PM): increase the number of A+ strategies; expand the scope; use the data of recent
years; design own strategies that have not been done before; never stop.

Market data only (data branch through the Dec 11 close, live params v59). Periods: 2008-2021 and 2022-now. A
reading counts only when it lifts the trade in BOTH periods. No trade of the account is used anywhere in this folder.

## 1. Why new information

The Dec 14 sprint ended with: on ordinary calm bull days the desk's daily price bars hold no A+ trade at the desk's
exits. A model with 50+ price and volume inputs could not rank them (AUC 0.54). So this sprint adds readings the
bars of one stock do not carry (nf.py): market internals (share of stocks at 52-week highs and lows, advancing
share, up-volume, 90% days, McClellan, new 20-day lows, oversold share, dispersion), cross-asset moves from the
desk's own ETFs (credit, bonds, gold, small caps, semis, banks), SPY structure (drawdown, days since a high,
realized against implied volatility), the calendar, and 40 stock readings (overnight against intraday moves, trend
smoothness, volume on down days, sector-relative moves, correlation with SPY).

Where the gap is (sessions with an A+ setup, old book): calm bear market 4.6% / 7.4%; calm bull 12.5% / 15.4%;
stressed bull 17.7% / 23.0%; bear selloff 27.8% / 35.0%.

## 2. What lifts every trigger on quiet calm-bull days (lift.py, 14 trigger tables)

| Reading (calm bull, no A+ setup that day) | median lift 2008-2021 | 2022-now | triggers lifted 2+ points |
|---|---|---|---|
| Breadth washed out in the last 20 sessions (lowest share above the 50-day <= 32%) | +4.8 pts | +4.7 pts | 100% / 79% |
| 2.8% or fewer of stocks at a 52-week closing high | +5.6 | +4.6 | 100% / 69% |
| Last five sessions of the month | +2.5 to +3.0 | +3.3 to +3.4 | 57-86% / 71-79% |
| SPY's implied volatility at or under its realized volatility + 1.8 | +2.4 | +4.4 | 64% / 93% |
| Long bonds up 1.8%+ in five sessions | +2.2 | +5.7 | 50% / 93% |

One at a time these are top-up grade. Together they are not: a paused bull market (few new highs) in the last
sessions of a month lifts dips to A+ quality, and mid-month the same dips fall to 62% on unseen data (tom1.py).

Dose and response, leader 3-day dip sold above the 5-day average, calm bull (2008-2021 | 2022-now):

| | win rate | profit factor |
|---|---|---|
| All calm bull days | 70.0% of 8,768 / 68.1% of 5,132 | 1.28 / 1.24 |
| Last 5 sessions of the month only | 73.1% / 74.1% | 1.51 / 1.59 |
| + 8% or fewer at 52-week highs | 73.3% / 76.3% | 1.65 / 1.94 |
| + 6% or fewer | 75.1% / 77.9% | 1.79 / 2.30 |
| + 4% or fewer | 82.8% of 592 / 79.9% of 513 | 3.42 / 2.61 |
| + 2.8% or fewer | 83.7% of 367 / 84.8% of 369 | 3.77 / 4.20 |
| A paused or washed-out market, days 6 to 14 of the month instead | 73.1% / 62.5% | 1.55 / 0.89 |

## 3. Month-end in bear markets (tom2.py, tom4.py, tom5.py, tom6.py)

Dips bought in the last five sessions of a month against mid-month, by market condition (RSI(2) under 20, sold
above the 5-day average): bear selloff 82.3% / 78.2% (profit factor 3.62 / 2.86) against 65.7% / 67.7%; calm bear
72.7% / 79.1% against 70.9% / 70.5%; stressed bull no difference. A dip that closes above its open ("green") in a
calm bear market, last five sessions, sold above the prior day's high: 84.5% of 1,781 / 81.0% of 2,122 (profit
factor 3.53 / 2.39) against 74.9% / 74.4% mid-month. Without the green close: 76.8% / 76.5%, weakest year 43%.

Variants of the calm-bear month-end green dip, last 7 sessions, ATR under 4% of price: every one of seven (relative
strength, liquidity, ATR under 3%, above the 50-day) won 84% to 88% by trade in both periods, profit factor 2.7 to
7.0, weakest year 70% or better, worst trade -14% to -15%.

## 4. The three designs (specs.json), engine.research test and engine.calibrate promote

| | 2008-2021 | 2022-now | by signal day | engine verdict |
|---|---|---|---|---|
| R_TOM_CALM_BEAR_GREEN_DIP (last 7 sessions, green dip, ATR < 4%, calm bear) | 86.6% of 1,649, PF 4.16 | 85.2% of 1,986, PF 2.98 | 80.3% / 80.3% on 80 / 53 days | candidate; 5% overlap; own-record win estimate 78.2% |
| R_TOM_PAUSED_BULL_LEADER_DIP (last 5 sessions, <= 4% at highs, leader 3-day dip) | 82.8% of 592, PF 3.43 | 79.9% of 513, PF 2.68 | 77.2% / 78.7% on 87 / 51 days | candidate as an upgrade (76% overlap, model grades 0% A+); own-record estimate 75.2%, under the 76% bar |
| R_TOM_PAUSED_BULL_ETF_DIP (same state, unleveraged ETF dip) | 78.1% of 407, PF 2.72 | 79.4% of 354, PF 3.36 | 75.0% / 82.2% on 83 / 48 days | candidate; under the own-record bar |

Promotion check for the calm-bear design (own-record route, 2022-now replay with the live model and bars): A+ win
rate 82.9% -> 83.6%, every setup sent 81.6% -> 82.6%, weeks at the minimum 96.1% -> 97.3%, simulated account
44.6% -> 45.3% a year, worst drawdown -11.6% unchanged, simulated account win rate 78.2% unchanged; its own setups
in the replay: 1,955 on 53 signal days, 85.3% won, profit factor 2.99. Weekly top-ups 71.1% -> 70.3%: the 509
top-ups left are the same trades as before (like for like 70.3%); 65 top-ups were no longer needed.

## 5. Two engine rules this sprint corrected

- Research called the leader dip "redundant" because the live strategies already find 76% of its trades. The live
  model grades none of them A+ and holds 72% below every bar (those won 86%). Finding is not sending: such an idea is
  now a candidate "as an upgrade", and the promotion check decides (research.upgrades_held_back_trades).
- The promotion gate's top-up guard compared two different groups of trades. It now also compares like for like
  (the top-ups both replays send) when the plain comparison fails; the A+ and every-setup guards are unchanged.

## 6. What did not hold (so it is not tried again)

- Calm bear market dips without the calendar: 73% to 76% with profit factor near 2 but 54% to 71% in 2011, 2015,
  2018 and 2025. A recent 90% up day, low volume on the down day, a narrow range, gold or bonds rising: each looked
  like 78% to 82% in the scan and fell back to 71% to 77% when read year by year (cb1.py, cb2.py).
- A breadth washout in the last 20 sessions alone: 79.8% -> 73.3% on unseen data for the universal trade.
- The thinner paused-bull variants (2.8% at highs) win 84% to 85% but have 31 unseen signal days, under the 40 the
  own-record route needs.

## 6b. First read of the volatility term structure and Fed days (lift_e.py; prior-day Cboe values)

The macro probe returned Cboe's volatility indexes (VIX3M from Sep 2009, VVIX, SKEW, VIX9D from 2011) and 165 Fed
meeting dates; Yahoo and FRED refused GitHub's runners that night. Median lift across trigger tables, 2008-2021 /
2022-now: on quiet calm-bull days 1 to 3 points (not a solution there); in calm bear markets 9-day volatility low
against the VIX +7.5 / +8.6 points, low volatility of volatility (VVIX) +6.0 / +7.8, an easing term structure
+4.5 / +5.1, on all four tables; in bear selloffs a term structure inverted for 20 sessions +17.6 / +16.3 and a
low SKEW +13.7 / +14.5. Not read year by year yet: the next sprint session does that before anything is designed.

## 7. Next (the nightly sprint backlog, /ops/studies are added as each is done)

1. Teach the grading model the new readings (days left in the month, share at 52-week highs, market condition
   interactions), so every live strategy's setups are graded with them: the paused-bull result says the model throws
   away 85% winners.
2. Volatility term structure, credit spreads and rates (ops/probes/macro.py) as market states.
3. FINRA daily short-sale volume per stock (ops/probes/shortvol.py): who is selling the dip.
4. Month-end in a bear selloff as an A+ state for the selloff specialists.
