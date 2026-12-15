# Dec 15, 2026: do earnings report dates hold an A+ trade for quiet days? No.

Second step of the quiet-week sprint (ops/studies/dec14_sprint): daily price bars hold no A+ trade on calm bull days
without an A+ setup and without broadening breadth, so the next source was information the bars do not carry.

Data: 29,301 earnings reports of 443 desk stocks, 2008 to Dec 2026, from Nasdaq's public earnings calendar
(ops/probes/earncal.py, run in GitHub Actions; branch trial-earn). The SEC's filing index was tried first and refused
every request from GitHub's runners (ops/probes/earn8k.py). The calendar's history says "pre-market" or "after-hours"
for only 62 reports, so windows are counted from the report date and the reaction is the two-session move through the
session after it, which is known at that close whichever way the report was timed.

Quiet days = calm bull sessions with no A+ setup and breadth not broadening; 2008-2021 / 2022-now; e1.py.

| On quiet days | All | Report day or the day after | 4-10 sessions after, reaction above +5% | Report due in 4-8 sessions |
|---|---|---|---|---|
| Live strategies' signals | 66.7% / 64.0% | 57.1% / 59.1% | 71.9% / 67.4% | 70.6% / 67.1% |
| Any uptrend stock, bought at the close, sold above the 5-day average | 61.0% / 60.7% | 55.9% / 55.2% | 61.4% / 61.9% | 63.4% / 62.5% |
| Same, limit half an ATR lower | 67.3% / 65.0% | 57.9% / 57.6% | 71.2% / 67.7% | 69.8% / 67.8% |
| Leader gap-down reclaim, sold at a 7-day closing high | 71.7% / 70.1% | 65.7% / 73.3% | 74.5% / 72.5% | 75.8% / 71.4% |
| 20-day hold bar, sold at a 7-day closing high | 72.7% / 71.9% | 69.2% / 68.6% | 57.4% / 69.8% | 80.9% / 76.8% |

- Nothing reaches 78% in both periods. The closest, a 20-day hold bar 4 to 8 sessions before a report, is 80.9% / 76.8%
  with profit factor 1.43 / 1.18. A positive surprise above 10% with a reaction above 3% (1 to 10 sessions after):
  73.1% / 64.1% on the live signals.
- A search of every report state paired with the 26 market and stock states found no cell at 78% with profit factor
  1.5 in both periods (strength base and gap-down reclaim base, 120+ / 50+ signal days).
- The one steady effect is negative and small: entries on the report day or the session after win 4 to 10 points less
  on the non-A+ signals. The live news check already marks a report in the last 3 days "avoid".
- A+ setups do not need a report filter (e2.py, every market condition): all 79.1% of 4,097 / 81.8% of 2,341; report day
  or the day after 77.9% / 80.7%; report due in 1 to 3 sessions 75.8% / 87.2%; none of these 78.9% / 81.4%.

Conclusion: report dates do not open the flat calm days either, and no rule changes. Left to test: the 60-minute bars
(two years only, so they cannot pass the both-periods test yet) and the size of the earnings surprise against the
price reaction over longer holds than the desk trades.
