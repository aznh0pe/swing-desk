# Dec 17, 2026: Sharp Correction Panic's buy limit, 0.3 -> 0.1 ATR under the close

The daily review tested a shallower limit for R_BEAR_YOUNG_PANIC and found it better in both periods, but a research
test can only file a variant of a live rule as "redundant with the live rule". Moving a live rule's parameter takes the
adoption gate (the one the weekly recalibration and the hold-window check use), so it was run from the Swing Desk chat.

Market-data tests only (605 core tickers, 2008 to Dec 2026; split at 2022).

| limit (ATR under close) | filled 2008-2021 / 2022-now | won | profit factor |
|---|---|---|---|
| 0.3 (was live) | 58.7% / 62.5% | 74.3% / 77.0% | 2.06 / 2.63 |
| 0.2 | 65.5% / 70.4% | 74.7% / 77.5% | 1.98 / 2.57 |
| 0.1 (now live) | 72.5% / 77.5% | 75.2% / 77.6% | 1.93 / 2.55 |
| 0.05 | 75.2% / - | 75.2% / 77.6% | 1.90 / 2.54 |
| 0.0 | 77.8% / - | 75.1% / 77.4% | 1.85 / 2.51 |

`grid.py`: the weekly search's own objective (2008-2021 only, win rate first) over a x k. Best of 18: a=40, k=0.1
(0.7742; 0.3 scores 0.7687). The peak is inside the grid: 0.05 and 0.0 score lower, so 0.1 is not an edge value.

`gate.py`: desk replay 2022-now, live rule against the same rule with the new limit, through `calibrate.adoption_gate`.
0.1 passed every line: A+ win rate 83.63% -> 83.72%, every setup sent 82.64% -> 82.74%, 2024-now 84.69% -> 84.72%,
weeks at the minimum 97.29% both, growth 21.7% -> 22.5% a year, worst drawdown 7.3% -> 7.0%. The strategy's own setups
in the replay: 245 trades at 89.4% -> 300 trades at 90.3%.

What it costs: the profit factor per filled trade is a little lower (the fill is 0.2 ATR dearer). What it buys: one in
four more of its orders fill, they win slightly more often, and the desk as a whole wins more often and grows faster.

Applied: `custom.R_BEAR_YOUNG_PANIC.params.k = 0.1`, the spec's grid for k widened from [0.3, 0.6] to
[0.1, 0.2, 0.3, 0.6] so the weekly search can choose it (it does) and its adoption gate re-checks it every Saturday;
`strategies.R_BEAR_YOUNG_PANIC.limit_change` holds the record.

Lesson: a grid with no shallow value hides this. Next: a by-rule limit check for every limit strategy, like
`engine/holds.py` for hold windows.
