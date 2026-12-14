# Dec 14, 2026: why the recent trades dropped the win rate, and what was tested about it

The owner, Dec 14: the win rate and the profit factor dropped on the recent trades; fix it, keep the weekly
minimum, win rate first. (The owner's trades and positions are in the desk's private records, never in this public
repo; this file holds only what was tested on market data.) Everything below ran on the data through the Dec 14 close
with the live parameters (strategy/params v57). Scripts are the ones in this folder (they read the replay tables
`recent.py` writes; paths are the chat workspace's).

## What the record is
- The tested account (2022-now, the account's settings, best score first, weekly minimum 5): 1,228 trades,
  77.0% won, profit factor 1.98, worst drawdown -11.6%. Seven losing streaks of five or more. The live record,
  five-loss streak included, sits at the tested account's median for a stretch of its length (`acct.py`).
- Where the account's win rate goes: A+ trades 82.9% (profit factor 2.42, 643 trades), weekly top-ups 70.6%
  (1.67, 585 trades). Top-ups are 48% of the account's trades.

## Tested and not adopted
| idea | result (2008-2021 / 2022-now) | verdict |
|---|---|---|
| Time-stop grace: a trade under water on its last day gets 2, 3 or 5 more sessions, sold at the first close back at its entry (`../time_stop_grace`) | pooled win rate +1.1 to +1.4 / +1.3 to +1.7 points, profit factor +0.02 / +0.01, average loss 0.1 to 0.2 point larger. Desk replay: A+ win rate 82.66% -> 82.98% (3 sessions, every strategy), growth 37.5% -> 38.2%, worst drawdown -11.6% -> -12.6%, A+ profit factor 2.29 -> 2.27 | not adopted: a third of a point of win rate for a deeper drawdown |
| A limit above the alert price for buy-near-the-close setups (the nine days Nov 18 - Dec 10 said the "never chase" limit kept the setups that sag into the close: 72.6% won, and missed the ones that firm up: 86.3%) (`drift2y.py`, data from `ops/probes/h1530.py`) | two years of 60-minute bars, 5,371 signals: setups that closed at or under their 3:30 PM ET price won 79.8% (A+ 86.1%, profit factor 2.82), those that closed above it 80.4% (A+ 83.4%, 1.86); the same in both years | not adopted: the nine days were noise; the limit does not pick losers |
| Another order for the day's top picks (model win odds, RSI, volatility, relative strength, distance from the 200-day, ETF or stock first, 20 keys) (`rank_study.py`) | best score first: 80.7% / 84.1% for the top three on days with four or more A+ setups, against 78.5% / 82.4% at random; no key beat it in both periods on win rate and profit factor | no change |
| Another order or more exclusions for the weekly top-ups (`topup_study.py`, `excl_study.py`) | no order beat best score first in both periods; excluding the weakest top-up strategies left the top-up win rate within a point and lowered the weeks at the minimum (82.7% -> 74-78% / 95.7% -> 92-94%) | no change |

## The trade-off that is the owner's setting (`minweek.py`)
Account at each weekly minimum, 2008-2021 / 2022-now:

| weekly minimum | win rate | profit factor | growth a year | worst drawdown | top-ups' share of trades |
|---|---|---|---|---|---|
| 0 (A+ only) | 80.3% / 83.1% | 1.54 / 2.20 | 10.7% / 21.4% | -13.8% / -8.7% | 0 |
| 2 | 76.4% / 80.4% | 1.44 / 2.09 | 13.7% / 28.9% | -15.7% / -9.7% | 29% |
| 3 | 75.5% / 79.4% | 1.43 / 2.09 | 15.8% / 31.8% | -15.9% / -9.2% | 37-38% |
| 4 | 74.3% / 77.9% | 1.40 / 2.03 | 16.1% / 34.5% | -18.0% / -10.1% | 43-44% |
| 5 (live) | 73.8% / 77.0% | 1.39 / 1.98 | 17.1% / 37.5% | -17.4% / -11.6% | 48% |

## Positions under water early in their hold (`cond_odds.py`)
Tested trades that were still open and under water by a given amount on a given day of their hold ended, on average,
0.1 to 0.7 point better than their mark that day (and 17% to 49% of them as wins): holding to the plan is worth
slightly more than selling at the mark, which agrees with Dec 12's study (selling a losing position early lowered
win rate and profit factor in both periods).
