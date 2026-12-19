# Dec 18, 2026: fast response on two lagging live strategies

Market-data tests only (data through Dec 11; 2008-2021 / 2022-now).

**Fear Fade in a Leader** graded 34 of 53 (64%) live against 79% tested (`ffl4.py` grades every sent setup exactly
as the desk does, with `calibrate.shadow_outcome`). The losers are one cluster: setups of Nov 30 and Dec 1, when SPY
was 0.2-1% above its 200-day average and turned into a bear market during the hold (time exits after 8 sessions and
stops). The backtest agrees on every closed trade; its 2026 cell looks better only because the same losers are still
open there (its hold is 10 sessions since Dec 12; the alerts carried 8). The strategy trades only above the 200-day,
so it is idle in the current bear market, and the engine already lowers its win odds (offset -0.056).

`ffl2.py` / `ffl5.py`: no reading separates that cluster (distance from the 200-day, breadth, SPY's 5-day move,
new 52-week lows were all ordinary). One reading lifts the rule in both periods: fewer than 0.2% of the list at a
52-week low that day, 82.1% of 3,943 / 86.9% of 811 against 79.2% / 78.9%, 70%+ in every year (the live rule fell
to 64% in 2020, 18% in 2021 and 70% in 2026 on days with more new lows). The engine's research test files it as
redundant (every signal is the live rule's): a market filter on a live rule needs the adoption gate, like hold
windows and buy limits. It would not have avoided the Nov 30-Dec 1 losses.

**Gap-Down Reclaim** graded 0 of 3 (one A+ on Dec 4, two watch setups on Dec 7, all one quiet-bear episode) against
85.0% / 82.5% tested; year by year 71% to 96% since 2016. Three correlated setups are not evidence; the engine
already applies its live record (offset -0.386). Monitoring.
