# Win rate first: do the order of the picks and the top-up rule put it first? (Dec 3, 2026)

The owner, Dec 3, 2026, 2:45 PM: "the A+ and A top-up swing strategies should optimize in driving high win rates
along with high profits, but the win rate being the higher priority." This is the study behind
`engine/calibrate.py: _choose_topup_rule` (win rate first among rules that keep the week on pace), the adoption
check's weekly-coverage line, and `priority_check` (the same questions asked again every Saturday, stored in
`grading.priority_check`).

Input: `trades.parquet` and `doc_params.json` from a full backtest (`engine.calibrate.run_backtest`), here the
Nov 14, 2026 book (A+ bar: score 50, model win 76%; top-up rule: floor 42, win bar 50%, two strategies excluded).
Run each script from this folder with the backtest output one level up (`../bt_base/`). Account: 7 positions,
14% cap, 2% risk, one order per free slot (`engine.growth.placement_replay`). Figures are 2008-2021 | 2022-now;
the win model was fitted on 2008-2021, so compare rows inside a period.

## 1. The order the account takes a crowded day's A+ setups in (`1_pick_order.py`, `6_orders_vs_random.py`)

| order of a day's A+ setups | account trades won | growth a year | worst drawdown |
|---|---|---|---|
| the score (live) | 71.0% \| 75.5% | 12.5% \| 36.6% | -19.4% \| -7.3% |
| highest win odds first | 70.9% \| 75.4% | 11.9% \| 33.6% | -21.5% \| -10.1% |
| random (8 draws, mean) | 71.8% \| 75.1% | 13.9% \| 30.7% | -19.4% \| -9.0% |
| ETFs first | 71.1% \| 75.3% | 12.2% \| 34.0% | -22.0% \| -11.3% |
| calmest first (low ATR%) | 72.1% \| 75.4% | 13.7% \| 27.1% | -22.0% \| -12.3% |
| most volatile first | 71.0% \| 75.6% | 13.0% \| 34.7% | -17.9% \| -10.2% |
| strongest stock first | 71.5% \| 75.8% | 13.9% \| 33.0% | -18.0% \| -12.6% |
| each strategy's 2008-2021 A+ record | 70.9% \| 75.1% | 12.0% \| 37.1% | -20.5% \| -6.9% |
| deepest dip first | 70.9% \| 73.6% | 13.7% \| 30.2% | -21.1% \| -10.5% |
| lowest RSI(2) first | 70.7% \| 73.5% | 13.7% \| 28.8% | -19.2% \| -10.5% |

The first three A+ setups of a day with 4 or more: by score 75.2% | 88.7% won, by win odds 73.1% | 87.4%, by
expected return 75.4% | 85.5% (all A+ on those days 77.1% | 79.4%). Inside the A+ set the model's win odds run
from 76% to 86% with three quarters under 79%, so they barely separate the setups of one day.

**No order wins more often in both periods beyond the spread of the random draws (about half a point). The live
order beat chance on the unseen period by 0.4 points of win rate and 6 points of growth a year. It stays.**
(Same answer as the Nov 23 study in `../top_picks`.)

## 2. The top-up rule (`2_topup_frontier.py`, `5_topup_frontier_wide.py`)

Sent top-ups win 67.1% | 69.9% (average trade +0.57% | +0.94%, profit factor 1.32 | 1.44) against 77.3% | 79.3%
for A+ setups; the week reaches 5 setups in 78% | 93% of weeks.

| top-up rule (floor, model win bar) | top-ups won | weeks at 5 | account trades won | growth a year | worst drawdown |
|---|---|---|---|---|---|
| 42, 50% (live) | 67.1% \| 69.9% | 78% \| 93% | 71.0% \| 75.5% | 12.5% \| 36.6% | -19.4% \| -7.3% |
| 42, 68% | 70.8% \| 68.3% | 46% \| 65% | 73.8% \| 75.5% | 12.8% \| 29.8% | -21.0% \| -8.8% |
| 42, 72% | 72.4% \| 69.5% | 29% \| 41% | 75.5% \| 78.3% | 9.5% \| 30.9% | -21.3% \| -8.8% |
| 65, 50% | 68.4% \| 67.7% | 38% \| 62% | 73.4% \| 75.4% | 9.3% \| 29.4% | -21.2% \| -8.8% |
| 85, 50% | 75.5% \| 69.9% | 22% \| 29% | 76.4% \| 80.1% | 7.4% \| 27.9% | -22.8% \| -9.0% |
| none (A+ only) | | 20% \| 23% | 76.4% \| 83.4% | 5.6% \| 25.4% | -18.9% \| -10.3% |

**On the unseen period no rule's top-ups win more often than the live rule's (68-70% everywhere). On 2008-2021
only floors of 80 and above do, with the weekly minimum reached one week in four. A stricter rule raises the
account's win rate only by sending fewer top-ups, and costs 5 to 9 points of growth a year.** The live rule stays.

## 3. Which top-up is taken first (`3_topup_pick_order.py`)

Best score first (live) 67.1% | 69.9%; highest win odds first 68.7% | 69.3%; win odds in 2-point steps then score
67.6% | 70.9% (account 71.3% | 76.1%, growth 12.4% | 38.0%, drawdown 1 point deeper in both); highest expected
return first 65.6% | 69.1%. Inside the noise of about 2 points on 580 top-ups: it stays.

## 4. Why top-ups win less often (`4_topup_days.py`)

They are sent on quiet days: of 2,233 | 876 days with a top-up, 12 | 5 also had an A+ setup. Every candidate on
those days won 69.8% | 67.0%, against 72.5% | 70.2% for the same kind of candidate on other days. Over all days
the model's win odds do sort the candidates (62-68%: 68.3% | 65.3% won; 68-72%: 72.7% | 69.8%; 72-76%: 76.4% |
75.5%), but the higher bands mostly come on days that already have A+ setups and need no top-up.

## 5. A win estimate made only for quiet days (`7_quiet_day_estimate.py`)

Fitted on one period's quiet-day candidates (all model inputs plus the live win odds and expected-return rank),
used to pick the top-ups of the other period. Logistic: 67.6% on 2022-now (live 69.9%) and 70.3% on 2008-2021
(live 67.1%). Boosted trees: 68.8% on 2008-2021 (+1.8 points) and 70.4% on 2022-now (+0.5), the account's win
rate +0.9 and +1.1 points, its drawdown 1.3 points deeper in both. **Not a gain that 540 top-ups can show; not
shipped.**

## What changed

1. `_choose_topup_rule`: among rules that keep 90% of weeks at the minimum, the one that wins most often (ties
   within half a point go to the coverage). It used to take the most coverage inside an 8-point win band. On this
   book both choose the same rule in each period.
2. `adoption_gate`: a recalibrated setup that still reaches the weekly minimum in 90% of weeks is not refused for
   reaching it in fewer weeks than the live one; win rates, growth and drawdown are checked as before.
3. `priority_check`: sections 1, 2 and 4 are measured again by every weekly recalibration and read by the daily
   research ("account_room", "win_rate_first"): a strategy that wins 75%+ on quiet days is what raises the desk's
   win rate.
