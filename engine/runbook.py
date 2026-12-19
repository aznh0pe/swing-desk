"""The Operations runbook: how the desk works today. engine.docs renders it at the top of the project doc
"Swing Desk - Operations & Reliability", above the recent changes. Edit it here when the way the desk works changes
(and say what changed in a dated change entry); it ships with every engine publish. No trades, alerts or personal
details belong here: this file is also published with the dashboard (the repository is private since Dec 2026)."""

RUNBOOK = r"""
How the desk runs, as of the engine this doc was rendered with. Times are Pacific. Changes are listed below the
runbook (the last 30 days); older ones are in the yearly "Operations digest" and, whole, in the vault.

## The parts

- **Dashboard** (a Claude artifact) with its database: alerts, scans, positions (trades), the money ledger, the
  journal, the strategy parameters and backtest report, the research log and its index, the lessons registry.
- **Vaults** (one artifact with its own database per year, engine/vault.py: Vault 1 holds Dec 2026 through 2027,
  Vault 2 2028 and Vault 3 2029; three years are kept ready): the desk's history and its weekly backups, written once
  and never edited. Each status page shows what it holds; meta/vault has the vault's window and tally. On Jan 1 the
  next vault takes over by itself; the daily review asks for more vaults 180 days before the last window ends, and
  until one is made the last vault keeps taking history (its tally warns at 45%).
- **Engine** (Python): scanner, grader, learning review, research, recalibration, exports, housekeeping, project
  docs. Published with the dashboard as engine/<file>.py.txt (the publisher refuses .py); every run loads that
  copy first. The repository (aznh0pe/swing-desk, private since Dec 2026: code, prompts, research specs; never trades,
  alerts or personal details) is the source of record and the fallback.
- **Market data**: a GitHub Action in the public data repo aznh0pe/swing-desk-data (moved there Dec 2026; it holds only
  the feed, the exchange calendar and the data branches) refreshes prices every 10 minutes on trading days into its
  `data` branch;
  a daily bar counts only once its regular session is over (overnight trading from Dec 7, 2026 changes nothing).
- **Records**: the evening snapshot run backs up every dashboard record once a day to the private repo
  aznh0pe/swing-desk-records (and only there on GitHub); git history keeps every day.
- **Scheduled tasks** (this project only; their ids are in ops/schedule.json; since Dec 2026 each task's own text is a
  short loader that reads its instructions, ops/generated/<task>.md, from the dashboard copy tasks/<file> or the repo): pre-market check 5:17 AM (its backup
  check 5:47, the only backup check since Dec 14, 2026), pre-close scan 12:25 PM and late check 12:47 PM, post-close
  scan 2:05 PM, daily learning review 3:12 PM, weekly recalibration Saturday 10:14 AM, weekend refresh Sunday 4:17 PM,
  Scan now (dashboard button), promotion and wider-list checks (on demand), and two dated runs per
  half day: the 9:20 AM early pre-close scan and its 9:47 AM late check (engine/calendar.py HALF_DAY_SCANS and
  HALF_DAY_LATE_CHECKS; the post-close scan warns 45 days ahead of a half day that lacks either).
- **Project docs**: this one, the Learning Journal and the Strategy Playbook, plus a digest per year of the first
  two. The engine writes the Journal and this doc from the database (engine/docs.py); the weekly recalibration
  rewrites the Playbook.

## How every run works

1. Load the tools, load the engine copy (renamed back from .py.txt), check its fingerprint.
2. Export the state with `python3 -m engine.export plan <task>` and make every call it prints: every collection in
   pages, the ones that grow every day in date windows, never one sorted query for a whole collection.
3. Run the engine step, then save with `python3 -m engine.writes show <writes.json>`: each chunk is passed to the
   database exactly as printed. A write to a document that exists is pinned to its version; "VERSION_OF_<id>" means
   get that document first and put its version there. Nothing a machine wrote is retyped by hand.
4. Read the saves back. Anything that failed, was refused, retried or fell back is a run problem: it leads the
   email and its headline, shows as a red banner on the dashboard and, for runs without an email, goes out as a
   phone alert. A missed run is made up by the next task: the late check sends what a missed pre-close scan would
   have, the daily review runs a missed post-close scan first, Sunday's refresh runs a missed recalibration first, the
   5:37 PM snapshot run runs a missed daily review, the Sunday refresh starts a second time at 5:17 PM; the pre-market check has a backup check (nothing else runs before the open).
5. A daily review is done only when it reached its last step: that step marks the day in learning/review_log. The
   next day's review covers a review with no mark (it works on the whole record) and reports it once. Every scan and review also records whether the engine copy it loaded
   matches the published one (its "engine" field: matches_published).

## News on what you hold

Every scan reads the news on every stock position and every order. Searches start with the recent month (the
previous and current month through the 10th), then the undated name and ticker, then the day; positions and orders
get eight searches. A dated item about the company counts (headline, press release, filing, dividend notice,
rating change). A position whose newest item read is over a week old is sent back for its remaining searches; a
position still unverified is a run problem. A newer clean read from a check of the last 3 days stays on the card
unless a later check finds a caution or an avoid. Caution and avoid stay until a later check re-reads that stock.

## Storage for the long term

Limits: a database holds 100 MB and 25,000 documents, one document 256 KB, one reply a few MB; the project's
knowledge store 2 million. Every kind of record has a growth rate and a retention rule; engine/capacity.py adds them
up year by year from rates set above the live ones, and the tests fail if the dashboard would pass half of a limit
within 20 years (a document 70%), so a new record cannot ship without its rule. Old history goes to the vault, so
the dashboard stays the same size for decades.

| Record | Kept whole in the dashboard | Then |
|---|---|---|
| Scans | 30 days (never the newest 60) | the vault |
| Alerts | 120 days (an open trade's alert stays) | the vault |
| Research results replaced by a newer one | 90 days | the vault |
| Journal documents | 120 days | the vault |
| Research ideas (last test over 90 days ago, not a candidate, not live) | while active | the vault, plus one row in the dashboard's research index |
| Run receipts (runs), unused backtest detail documents | 3 days | deleted |
| Lessons registry | the newest in learning/lessons | older ones in the lessons collection and a copy in the vault, kept |
| Journal and Operations doc entries | 10 and 30 days in the doc | one line in the year's digest (the project keeps 5 years of digests); whole in the vault |
| Trades, ledger, parameters, backtest report, settings | always | (see open items) |

Backups: every week housekeeping copies the desk's memory and money whole into the current vault
(archive/backup-<date>-<NN>, engine/backup.py): the learning documents (lessons, principles, the learning record),
the settings, the strategy parameters, open trades and the trades and ledger entries of the last 45 days; in the
first week of each month every trade and ledger entry, the research ideas and the research index too. Every lesson
document that leaves learning/lessons is also copied to the vault when it is made. Each copy stays for good.
To rebuild documents: export the backup documents from the vault (ArtifactData query of collection archive where
kind == backup into a folder), run `python3 -m engine.backup restore --from <folder> --out <dir> [--only learning]`
(the newest copy of each document wins) and send its writes (a document that still exists needs its version).

Two steps, a run apart, for everything that moves: a record is written whole and compressed into the vault
(archive/<kind>-<date>-<NN>, format 2, parts under 150 KB, engine/archive.py); its own document is deleted on a
later run, only once the vault has been read back holding it. If the vault cannot be read, nothing moves and the
review says so. A write to a new document never overwrites one that exists. The research engine reads the research
index as if the settled ideas were still in the log, so duplicate checks, re-tests (nothing is rejected for good)
and the queue see every idea ever tested.

Every daily review measures storage (learning/storage, one "Storage:" line in the journal) and warns weeks ahead:
a document at 70% of its limit or due to reach it within 45 days, the database at 60% or due to fill within 120
days, an export over 80 calls, growth faster than the capacity model assumes, dated work coming due within 180
days (more vaults included), and the current vault (housekeeping keeps its tally in the vault's meta/vault)
nearing 45% of its size. A warning is a run problem.

## Standing orders from the owner (kept here so no session forgets them)

- Win rate first, profit second. Research, design, build, test and calibrate A+ strategies every trading day, for
  two targets: all-weather, and today's market condition; at least one own design a day; between two versions that
  test alike, keep the one whose target is at least as far as its stop.
- Never stop learning, and never lose what was learned: every lesson is kept forever (the registry, its lesson
  documents, their vault copies, the weekly principles, the weekly backups), with no end date (Dec 1, 2026).
- A failure is never left as it is: find the cause, fix it the same day with a test, record it (lesson, Journal,
  this doc) and mark it fixed on its run's document as a list; never a "can't do" answer.
- A weak spot or an opportunity the desk identifies is fixed by the desk, automatically, in its daily review and
  its calibration; never a line repeated day after day and never a suggestion for the owner to look into it
  (Dec 2, 2026). How: every daily review detects its weak spots from its own numbers and keeps them in
  learning/weakspots (engine/weakspots.py: first seen, review days open, findings, actions, re-check date); the
  review studies each one that needs it the same day (step 6g: the live study in the journal's selection_study,
  the both-period backtest evidence the weekly recalibration refreshes in grading.selection_check), builds one of
  the day's research ideas to fix it, and records what was found and done. A rule changes only through a test that
  holds in both periods and the promotion check. One left three review days with nothing recorded is a run problem
  with a phone alert; a fix that needs an engine change is made from the Swing Desk chat the same day.
- Keep growing the portfolio (Dec 3, 2026). The account is measured as a whole in every daily review
  (engine/growth.py, learning/account): its own results today, this week, this month, this year and since its
  start, how much of it was invested, how many position slots were in use, and the A+ setups that filled on paper
  while a slot stood empty, by why. Every Saturday the tested setups are replayed through the account in both
  periods (grading.growth_check): one order per free slot against more, other position counts and sizes, a faster
  top-up pace, where the account has free slots and nothing to place (which is where the research step aims new
  strategies), and what a tested week looks like in each market condition ("week_ranges"). What these show is
  tracked like any weak spot (bad_week, idle_capital, orders_per_slot, topup_pace).
- Everything that needs the owner goes to the Swing Desk chat (the owner, Dec 4, 2026, 8:40 AM: "if there's anything
  that needs my attention or feedback for any given day, make sure to summarize and put the details here in this
  chat. it doesn't make sense for me to check every scheduled task"). A digest run at 6:13 PM PT every day gathers
  it (engine/attention.py) into runs/attention-<date>-<morning|evening>: runs that did not run and were
  not recovered, problems in the runs not yet marked fixed, orders whose result is not recorded, exits waiting for
  him, stop raises to make at his broker (each with its new stop), days with more open than his settings allow,
  evidence on his own settings, and the questions asked in the chat (learning/questions) until he answers them;
  notices that ask nothing yet ("Fri Dec 4 is the last day of its hold window") come under "Coming up", with
  their date. A check-in in the chat at 6:27 PM reads it, fixes the problems
  that are Claude's (and marks them fixed on their run), posts the rest and stamps the digest posted_at; each
  check-in schedules the next evening's first (a check-in in the chat cannot repeat by itself), and a summary never
  posted makes the next digest alert the owner's phone. An answer from the owner is recorded in learning/questions
  so the question stops. The runs' own phone alerts stay as they are; the chat is where the details and the
  follow-ups are.
- A late pre-close check runs at 12:47 PM PT on full trading days (Dec 4, 2026): on Thu Dec 3 the 12:25 PM scan sent no
  buy-near-the-close setups and 25 A+ setups qualified only on the closing bar (close_drift late_aplus 25), so none
  reached the owner. The check (engine.scan --mode preclose --late) sends only what is new since 12:25 PM: setups no
  earlier run sent today and position alerts with no alert today, news-checked against the clock (stop at 12:53 PM),
  in an email headed "Late check". On a half day it does nothing. The evening summary counts it from Mon Dec 7.
- 23/5 trading is watched every day, and the timing of entries and exits is calibrated by evidence (the owner,
  Dec 4, 2026: "make sure you monitor this change ... monitor, track, and record how this performs because you need
  to make sure to learn if you need to calibrate any of the strategies based on timing of entries and exits to
  whichever is most optimal. don't forget this and make sure you hold yourself accountable to this and even provide
  daily updates during the summary piece"). From Sun Dec 6, 2026, 9 PM ET, US stocks trade a night session (9 PM to
  4 AM ET). The feed keeps every ticker's night, pre-market, regular and after-hours session each day
  (sessions/sessions_<YYYY-MM>.parquet); each daily review grades every sent setup as sent and with buys, targets
  and stops also working outside regular hours (engine/sessions.py, learning/timing, kept), and the owner's evening
  summary carries the day's "23/5 trading watch" lines: what the night session did, what the timing tests show, and
  whether a change is planned. A review after the launch without that reading is a problem the chat fixes the same
  day. A timing changes only by the written rule in engine/sessions.py (30 graded setups and 20 sessions since
  Dec 7, at least as many wins and as much profit a trade, in both halves, not lowering the A+ win rate), is proposed
  in the summary first, then changed through the chat and recorded.
- The portfolio is judged on its own results (the owner, Dec 3, 2026, 7:40 PM: "it shouldn't be based on how SPY
  is performing, but how the portfolio is doing every day and how it's performing each week, month, year and total
  in aggregate"). The early warning is the week: every daily review compares the last five sessions with tested
  weeks in the same market condition, and a week worse than 9 in 10 of them (by the share of trades won, with four
  or more closed, or by what the closed trades made) is something wrong: a weak spot studied strategy by strategy
  the same day and fixed where the desk can fix it. On the tested weeks this fires about one week in nine. SPY is
  one reference line on the total (over a year it says whether the desk earned more than an index fund) and
  triggers nothing; until Dec 3 a weak spot opened when the account trailed SPY over 20 sessions, which judged the
  desk on how much the market rallied. Nothing the account measures ever limits A+ setups: every A+ setup is its
  own alert, the sector and strategy limits only choose the top picks, and the weekly minimum is a floor that
  top-ups fill, never a ceiling. Results change only position size, through the risk step-down after a drawdown.
- The risk settings are decided by written rules on both periods (the owner, Dec 3, 2026, 12:55 PM: "you're the
  professional here. use data, research, facts, insights, and everything to factor the best decision"). The rules
  are in engine/growth.py above risk_verdict and are judged every Saturday on the live book (grading.growth_check,
  "verdicts" and the last lines of "reading"). Risk per trade moves up only if the next step grew the tested
  account faster and kept its growth per point of worst drawdown in both periods, and the live record has 100
  closed trades winning in line with their test (Dec 3: stays at 2%, where that ratio peaks). The position count
  changes only if another count is faster in both periods (Dec 3: none is). Whole shares stay rounded down
  (tested Dec 3: rounding up lowered growth per point of drawdown in both periods). The automatic risk step-down
  needs both alarms only when that is at least as fast in both periods and no more than a point deeper; the weekly
  run writes its choice to risk.step_down_mode. A scheduled run never changes the owner's settings: when a rule is
  met it says so as a run problem, the change is made from the Swing Desk chat, and the owner is told what was
  decided and why. The one input only the owner has is the drawdown he can live with; given one, the desk tests
  around it.
- Win rate first (the owner, Dec 3, 2026, 2:45 PM: "the A+ and A top-up swing strategies should optimize in driving
  high win rates along with high profits, but the win rate being the higher priority"). Every choice the desk makes
  between setups, bars and strategies is decided on the win rate first and on profit second, and a change that
  lifts profit while it lowers a win rate beyond the noise is not made. Tested that day on both periods
  (ops/studies/win_rate_first; the numbers are re-measured every Saturday in grading.priority_check, "reading"):
  no order of a day's A+ setups and no top-up rule won more often in both periods than the live ones, so they
  stayed; the top-up rule is now the one that wins most often among the rules that keep the week on pace (it was
  the one covering the most weeks); the weekly top-ups win less often than A+ setups because they are sent on quiet
  days, and the daily research is told so ("account_room", "win_rate_first") so its designs aim at strategies that
  win 75% or more on those days. Sending fewer top-ups raises the account's win rate only by its mix and costs
  growth and the weekly pace: that trade is the owner's to make, with the numbers in grading.priority_check.
- Nothing the desk learns is capped (the owner, Dec 3, 2026, 2:45 PM: all learnings, documentation, testing, data,
  performance results, journal, research, what worked and what did not "properly and permanently stored ... nothing
  is memory/storage capped"). The dashboard's documents keep what runs read every day and may trim it; the vault
  keeps everything, whole and for good: every week a copy of each learning document, the settings, the parameters
  with that week's test evidence, and a digest of that week's backtest report (the report whole once a month); the
  journal, the scans, the alerts and the research results when they leave the dashboard; every lesson forever. A
  new store is not finished until its permanent copy is named in engine/capacity.py RULES and a test proves it.
  The chat's own studies go to ops/studies with their results. What did not work is recorded with its numbers, as
  a lesson, exactly like what worked: the daily review reads both before it designs anything.
- Every alert and position shows its size as a % of the portfolio. On crowded A+ days the best come first with an
  execution order and the rest are optional; optional setups are not kept past a full day after their day.
- Alerts carry every detail in the email itself; the desk never needs the owner's personal email account and never
  sends from it.
- Every exclusion has a re-check date. The news on every position is read on every check; a position never stays
  unverified.
- Never list every scheduled task, change a task's model, touch another project's tasks, or fire Scan now unless
  the owner asks. No trades, alerts or personal details in the code repo, and never anything but the feed in the public data repo.

## What the desk reads every day to get better

Nothing is kept only to be stored: every daily review starts from the whole history, in a compact form.
- `research next` prints every idea ever tested with its verdict (the research log and, for settled ideas, the
  research index), the backlog, the families covered, the standing principles (every lesson distilled, weekly),
  the newest lessons, the track record (every strategy's graded and live results since its first month, the last
  3 months and by market condition, from learning/stats) and the calibration log (every parameter change of the
  last 60 days; the whole log is learning/changes_<year>), and today's market condition.
- `calibrate learn` grades every setup against what the market did and re-weighs each strategy on its whole record
  (learning/stats: the last 12 months month by month, older years folded, nothing dropped; live fills count double,
  a 6-month half-life), and the promotion check replays the desk with every waiting candidate.
- The weekly recalibration re-tests every strategy and every promoted idea on all the data, re-tests settled ideas
  in rotation (nothing is rejected for good) and distils the week's lessons into the principles.
- Raw detail older than its window (alerts, scans, journal documents, replaced results) is in the vaults, whole;
  the chat can read any of it, and a backup can rebuild any document.

## Procedures from the Swing Desk chat

- **A problem is fixed the same day**: find the cause, fix it with a test named after what went wrong, run the full
  suite, publish, commit (with the attribution trailer) and push, mark the run's document fixed with
  "issues_resolved" as a list of {issue (its exact text), fix, short, at} and read it back ("short" is the one line
  the owner's daily summary shows, under 20 plain words; the fix keeps the detail), then record a lesson, a
  Journal entry and a change entry here (engine.lessons add, engine.docs add --doc journal|ops), and check each
  save. The chat cannot send file writes to the database, so it hands these to a one-off run with the entries in
  its prompt; the run writes a receipt to runs/ and is deleted only after the receipt shows it finished.
- **Publishing**: `python3 ops/build_prompts.py --artifact <url> --out ops/generated` (no change to ops/generated
  means no prompt rollout), `python3 ops/publish_engine.py`, commit, push to GitHub, and only then publish:
  `python3 ops/ship.py gate` lists the files once GitHub main is that commit, the manifest matches the code and the
  privacy scan passes (Dec 15, 2026: a fix was published before its push, the push was refused, and the review told
  the owner the two copies differed; a refused push now means nothing is published and the owner is told in the
  chat at once). Compare checksums (index.html is served inside a standard page wrapper; only the wrapper may
  differ), then `python3 ops/ship.py done <version>`. Every chat relay check-in verifies the two copies match
  (`python3 ops/ship.py verify`). Never publish
  during 12:20-12:45, 2:00-2:30 or 3:10-3:40 PM on weekdays, or around the Saturday 10:14 AM, Sunday 10:23 AM and
  Sunday 4:17 / 5:07 PM runs and the 5:17 / 5:47 AM checks.
- **A better parameter for a live rule** (Dec 17, 2026): a research test files a variant of a live rule as
  "redundant", so it can never reach the promotion check. Hold windows (engine/holds.py) and buy limits
  (engine/limits.py) are instead checked by rule in the tier step of every daily review (since Dec 18), every checks run and the weekly
  recalibration: a change is proposed only on both test periods and adopted only through the adoption gate, one
  change at a time, with the owner's own account settings. Nothing of this kind waits for the chat.
- **Prompt changes** are rolled out from the chat (scheduled runs cannot change scheduled tasks) with the exact
  text of ops/generated/<file>.md, the pre-market check and its backup together, in the same sitting as the engine change they need.
- **One-off notes runs** start at least 10 minutes ahead (check the real time first), write a small receipt to
  the runs collection, and are deleted only after the receipt shows they finished.
- Never list every scheduled task (others belong to other projects), never change a task's model, never touch
  another project's tasks, and never fire Scan now unless the owner asks.

## Where to look

- Dashboard: the Overview banner (problems, fixed notes), Scans -> Today's runs, the Strategy lab, the journal.
- The Learning Journal doc (the last 10 days) and its yearly digest; this doc's recent changes and digest.
- In the database (from the chat): learning/storage, journal/<date>, runs/*, archive/research_index-*,
  archive/digest-*; in each year's vault: archive/<kind>-<date>-<NN> (scans, alerts, results, journal, research,
  doctext, backup), archive/lessons-<id> and meta/vault (window and tally).

## Open items, with dates

- strategy/params (160 KB of 256 KB) is split like the backtest report on Sat Dec 5, 2026, after the weekly run.
- The Strategy Playbook is rewritten whole by the weekly run; rendering it from the parameters (bounded by the
  number of strategies) is planned with the params split.
- Trades and the ledger are kept whole and the dashboard reads them whole (about 1,400 documents a year): a yearly
  roll-up into the vault is due by Jun 30, 2028 (engine/capacity.py ROLLUP_BY); the daily review asks for it 180
  days ahead.
- Research index rows older than 5 years and lesson documents older than 3 move to the vault by Jun 30, 2031
  (TIERING_BY), asked for the same way.
"""
