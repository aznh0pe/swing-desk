# Dec 14, 2026: quiet-week research sprint (more A+ setups where there are none)

Owner's order (Dec 14): the weekly minimum stays at 5; top-ups are not the excuse; hunt, design and test A+
strategies that deliver more A+ setups, own designs included, every day.

Market data only (data branch through the Dec 14 close, live params v57). Periods: 2008-2021 (rules are chosen
here) and 2022-now (unseen). No trade of the account is used anywhere in this folder.

## 1. The gap, measured

| | 2008-2021 | 2022-now |
|---|---|---|
| Sessions with an A+ setup | 487 of 3,526 (13.8%) | 222 of 1,241 (17.9%) |
| Calm bull market: share of sessions / of A+ setups | 63.0% / 54.6% | 60.1% / 55.8% |
| Calm bull sessions with an A+ setup | 12.5% | 15.4% |
| Weeks with no A+ setup | 454 of 731 | 135 of 258 |
| Weeks with fewer than 5 A+ setups | 534 | 180 |

"Quiet day" below = a calm bull session on which the live book has no A+ setup.

## 2. What quiet days hold (h.py, pool.py, b2-b4.py, gbm*.py, uni*.py, pace.py)

- Every live strategy's signals on quiet days: 67.2% won (51,297 trades) / 64.3% (32,092), profit factor 1.33 / 1.19.
  No single state or pair of states (26 states, fifths set on 2008-2021) reached 77% in both periods over 150+ / 60+
  signal days.
- 12 new triggers x 3 exits, bought at the close: 47% to 78% won; the ones above 73% (strength bars sold at a 7-day
  closing high) pay nothing (profit factor 0.8 to 1.2).
- A boosted-tree model on the live signals (29 inputs, folds by year blocks, threshold chosen inside 2008-2021):
  AUC 0.54. Its top picks on quiet days: 71% won picking one a day; 75.5% won at its 0.76 cut over 144 signal days
  (profit factor 1.95). Used to order the weekly top-ups: 68.9% / 69.5% won against 66.7% / 70.9% for the live
  order. Not adopted.
- The same model given every liquid uptrend ticker on every calm bull day (796,146 signals, over 50 inputs): bought at the
  close and sold above the 5-day average the top 5% won 69% / 67%; sold at a 7-day closing high the top 10% won
  77% / 78% with profit factor 1.17 / 1.20; a limit half an ATR lower, top 5%: 72% / 73%, profit factor 1.37 / 1.67.
  A dip bought 0.75 ATR lower and sold above the prior day's high, top 5% to 10%: 73% to 74% / 69% to 70%, profit
  factor 2.2 to 2.4 / 1.8 to 1.9. Quiet days trade win rate against payoff: near 78% with profit factor about 1.2, or
  near 70% with about 2.
- Weekly pacing later in the week (top-ups only from Wednesday, Thursday or Friday): fewer top-ups in
  2022-now (8% to 26%), their win rate 66.4% to 70.4% against 70.9%, weeks at the minimum 83.7% to 93.4% against 95.7%.
  Not adopted.
- Signals 1, 2, 3 ... sessions after an A+ day: no steady lift.

## 3. What the scan found: broadening breadth is a third calm-bull A+ state (g1.py, br.py, br2.py, v1.py)

Share of stocks above their 50-day average up 9 points or more in 5 sessions, in a calm bull market: 525 sessions
(23.6% of calm bull sessions) in 2008-2021 and 144 (19.3%) in 2022-now; 377 and 91 of them had no A+ setup.
It lifts every strength trigger sold at a 7-day closing high (any uptrend ticker, breadth up 7.5+ points: 73% to 77% in 2008-2021, 71% to
76% in 2022-now), and one trigger reaches A+ grade in it:

**Leader gap-down reclaim as breadth broadens** (specs.json, R_GAP_RECLAIM_BROADENING): relative strength in the
top 20%, above the 200-day, opens below the prior day's low, closes above its open and above that low; breadth up
9+ points in 5 sessions; calm bull market only; buy the close, sell at the first 7-day closing high, 10-session
hold, stop 3 ATR.

| engine.research test (rs 0.8, b 0.09, target 2 ATR; variant chosen on 2008-2021) | 2008-2021 | 2022-now |
|---|---|---|
| Trades / signal days | 1,024 / 266 | 505 / 106 |
| Win rate by trade / by signal day | 83.2% / 78.7% | 83.8% / 82.2% |
| Profit factor / average trade | 1.92 / +0.72% | 2.28 / +1.14% |
| Average win / average loss | +1.80% / -4.65% | +2.43% / -5.50% |
| On days with no other A+ setup | 81.4% of 784 (208 days), PF 1.64 | 84.2% of 367 (62 days), PF 2.39 |

Weakest year 2011: 65.2% of 89. Losses beyond -8%: 26 of 1,024 and 23 of 505. 17 nearby variants (hold 8 or 10,
relative strength 0.6 to 0.8, breadth 7.5 to 11 points, stop 3 or 3.5 ATR, close above the 50-day, strong close,
full reclaim of the prior close, any ticker) all won 79% to 84% by trade in both periods.

Promotion check (engine.calibrate promote, own-record route, 2022-now replay with the live model and bars):
A+ win rate 82.7% -> 82.9%, top-ups 70.9% -> 71.1%, every setup sent 81.1% -> 81.6%, weeks at the minimum
95.7% -> 96.1%, simulated account 77.0% -> 78.2% won and 37.5% -> 44.6% a year, worst drawdown -11.6% unchanged;
its own setups in the replay: 420 on 89 signal days, 85.2% won, +1.05% average, profit factor 2.24; sessions with an
A+ setup 207 -> 267, top-ups sent 594 -> 551. Weeks with no A+ setup 135 -> 110 of 258.
The stricter form (close above the prior close, R_GAP_FULL_RECLAIM_BROADENING: 84.0% of 758 / 84.1% of 364, profit
factor 2.08 / 2.09) is a subset and adds nothing beside it. With an 8-session hold the own-record win estimate is
0.759, under the 0.76 bar.

Queued in the research log on Dec 14 for the daily review's own test and promotion check.

## 4. What is left (next_state.py)

Quiet days without broadening breadth (up to 530 signal days in 2022-now): the five strength triggers win 69% to
76% with profit factor 0.93 to 1.14 there, and no market state among 11 lifts any of them to 77%. Daily price bars
do not hold an A+ trade for those days at the desk's exits; the next sources to test are earnings dates and
reactions (8-K filings) and the 60-minute bars the probe workflow collects.
