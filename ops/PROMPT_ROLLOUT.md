# Prompt rollout, Nov 11 2026 (engine-copy-first setup, ISSUES reporting, phone alert)
Each scheduled task must carry the matching file in ops/generated/. Done = updated with update_trigger.
- [x] postclose  trig_01VJiBMjH2dJJnBrAaTr9BcX
- [x] premarket  trig_01BC6UyGsrA3mesQsU6pFbRP
- [x] preclose   trig_015vu682N2v147NyT2kAdSLJ
- [x] weekend    trig_01XGcnEVgDkEYRGBoFe9xijx
- [x] manual     trig_01812Le9m7LTp5vm9HhfZSvN
- [x] learning   trig_01V9Hsf7VTMtsod6AoHQnyiP
- [x] weekly     trig_01QZiuM65EDHm187zYcSY7Kk
- [x] halfday Nov 27  trig_01Au1pGF52XisNisf1Y94NTW (preclose_halfday.md)
- [x] halfday Dec 24  trig_01KsB1UAjVRRvPmyWFLo6BgE (preclose_halfday.md)
- [x] backup premarket trig_01WA17hiGscrK1sLsnnpwjEW
- [x] backup preclose  trig_01G67H8Efdaw2V1wPGevQH4X
- [x] backup postclose trig_01PY6eHAikqDnNCUU4QR2q51
- [x] backup learning  trig_01GShKJnc3qaLTWHnZzqHg7o
- [x] backup weekly    trig_01XCwqgr1TMFQuHDDY1drXFa
- [x] backup weekend   trig_01TYGCAK2FcGJmaF9wXMKPLE
All 15 scheduled tasks carry the Nov 11 prompts (finished Nov 11, 7:53 AM PT).

## Nov 11 midday: two grades (A+ and weekly top-ups) tracked, tested and tuned separately
Only these four prompts changed (daily review exports scans for watchlist grading and follows the research "focus";
the recalibration journals the top-ups on their own): all updated 10:35 AM PT.
- [x] learning        trig_01V9Hsf7VTMtsod6AoHQnyiP
- [x] backup learning trig_01GShKJnc3qaLTWHnZzqHg7o
- [x] weekly          trig_01QZiuM65EDHm187zYcSY7Kk
- [x] backup weekly   trig_01XCwqgr1TMFQuHDDY1drXFa
Scan prompts are unchanged (the scanner itself carries the new top-up rule). Live params re-tuned with
`python3 -m engine.calibrate topups` (strategy/params v5); learning/stats rewritten with the per-grade record (v4).

## Nov 13 2026: pre-market check moved earlier, late-start guard

The scheduler left the 5:50 AM pre-market check and its 6:02 AM backup waiting past 6:26 AM. Both tasks now
run earlier, and the pre-market prompt starts with an "already done?" step (`PREMARKET_GUARD` in
build_prompts.py), so a run that starts late after a backup or a dashboard catch-up stops with one line.
- [x] premarket         trig_01BC6UyGsrA3mesQsU6pFbRP  5:17 AM PT (was 5:50), prompt regenerated
- [x] backup premarket  trig_01WA17hiGscrK1sLsnnpwjEW  5:47 AM PT (was 6:02), prompt regenerated
Other prompts are unchanged.
Same day, the pre-close scan got the same "already done?" step (`PRECLOSE_GUARD`, from 12:15 PM), schedule unchanged:
- [x] preclose          trig_015vu682N2v147NyT2kAdSLJ  12:25 PM PT, prompt regenerated
- [x] backup preclose   trig_01G67H8Efdaw2V1wPGevQH4X  12:38 PM PT, prompt regenerated

## Dec 1, 2026: long-term foundation (vault housekeeping, engine-written project docs, weekly principles)

Only these four prompts changed (daily review step 6 reads the principles, step 7 sends vault chunks to the
vault, step 8 writes the project docs through engine.docs; the recalibration's new step 6b distils the lessons
into learning/principles). All updated from the chat with the exact text of ops/generated, 7:27-7:55 PM PT.
- [x] learning        trig_01V9Hsf7VTMtsod6AoHQnyiP
- [x] backup learning trig_01GShKJnc3qaLTWHnZzqHg7o
- [x] weekly          trig_01QZiuM65EDHm187zYcSY7Kk
- [x] backup weekly   trig_01XCwqgr1TMFQuHDDY1drXFa
The project docs were moved into the database by a one-off run the same night (receipt runs/chat-20261201-docs-seed);
until a doc is seeded, engine.docs never replaces it (NOT SEEDED is reported instead).

## Dec 1, 2026 (9:40 PM): expected first refusal of a project doc save

The 9:35 PM notes run showed that the first project_write of a doc whose text was never read in that session is
refused once and the identical second write is accepted. Daily review step 8 now says so (send the same
project_write once more, don't report it; any other refusal, or a second one, goes to ISSUES), and engine.docs
prints the same note. Only these two prompts changed, from the chat with the exact text of ops/generated.
- [x] learning        trig_01V9Hsf7VTMtsod6AoHQnyiP
- [x] backup learning trig_01GShKJnc3qaLTWHnZzqHg7o

## Dec 1, 2026 (10:38 PM): the daily research reads the whole history, by name

Daily review step 6 now names all four things `research next` prints from the desk's history and says how to use
them: the principles, the newest lessons, the track record (every strategy's graded and live results since its
first month, by market condition) and the calibration log (every parameter change of the last 60 days). Only these
two prompts changed, from the chat with the exact text of ops/generated.
- [x] learning        trig_01V9Hsf7VTMtsod6AoHQnyiP
- [x] backup learning trig_01GShKJnc3qaLTWHnZzqHg7o

## Dec 2, 2026 (5:30 PM): the daily review works on every weak spot it finds

The owner (Dec 2, 4:31, 5:05 and 5:12 PM): a weakness or opportunity the desk identifies is fixed by the desk in
its daily review and calibration, never a line to repeat or a suggestion for him. New step 6g (study each weak
spot in journal.json "weak_spots" that needs it, act, record it with engine.weakspots act), one sentence in 6c (a
day's idea is built to fix one), a "Weak spots" part in the Journal entry and the final message. Only these two
prompts changed, from the chat with the exact text of ops/generated. The weekly recalibration needed no prompt
change: its engine now writes grading.selection_check by itself.
- [x] learning        trig_01V9Hsf7VTMtsod6AoHQnyiP (5:29 PM)
- [x] backup learning trig_01GShKJnc3qaLTWHnZzqHg7o (5:52 PM)

## Dec 3, 2026 (after the 12:06 PM engine publish): the account as a whole, and a review is done only when it finished

The owner (Dec 3, 11:24 AM): close any gaps, find the opportunities that have not been used, keep growing the
portfolio. Daily review: step 6 reads "account_room" (where the account has free slots and nothing to place), step
6g works on opportunities like weak spots and names the account's own items and their evidence (journal "account",
grading.growth_check; the position count, size and risk are the owner's settings: evidence only), the Journal entry
and the final message carry the "Account:" and "Free slots:" lines. Backup check of the daily review: "ran" now
also needs today's date in learning/review_log (written by the review's last step); a review with a journal and no
mark is run again in full; the wait for a review still running is 45 minutes. Only these two prompts changed, from
the chat with the exact text of ops/generated. The engine must be published first (done 12:06 PM): the mark is
written by the engine, so the new backup check must never meet a review that ran on the older engine.
- [x] learning        trig_01V9Hsf7VTMtsod6AoHQnyiP (12:08 PM)
- [x] backup learning trig_01GShKJnc3qaLTWHnZzqHg7o (12:22 PM)

## Dec 3, 2026 (8:47 PM): the portfolio judged on its own results; a bad week is the early warning
The owner (7:40 PM): judge the portfolio on its own results, day, week, month, year and total, not on SPY; a bad
week is the early insight; never cap A+ setups. Only the daily review's prompt changed (step 6g: bad_week replaces
behind_market and is studied strategy by strategy, never by sending fewer A+ setups; step 8 and the final message:
the "Performance:" and "Week check:" lines instead of "the account against SPY").
- [x] learning        trig_01V9Hsf7VTMtsod6AoHQnyiP (8:47 PM PT, ops/generated/learning.md; model unchanged)
- [x] backup learning trig_01GShKJnc3qaLTWHnZzqHg7o (8:48 PM PT, ops/generated/backup_learning.md; model unchanged)

## Dec 4, 2026 (12:36 PM): the 23/5 trading watch in the daily review's Journal entry and final message
The owner (11:57 AM): monitor, track and record how 23/5 trading performs, learn whether the timing of entries and
exits should be calibrated, and give daily updates in the evening summary. The engine writes the 23/5 lines into
the journal and the summary by itself; the prompt now also puts them in the Learning Journal entry (step 8, under a
"23/5 trading watch" heading) and in the final message (nine lines at most, one for the 23/5 watch).
- [x] learning        trig_01V9Hsf7VTMtsod6AoHQnyiP (12:36 PM PT, ops/generated/learning.md; model unchanged)
- [x] backup learning trig_01GShKJnc3qaLTWHnZzqHg7o (12:38 PM PT, ops/generated/backup_learning.md; model unchanged)

## Dec 9, 2026 (10:50 AM): engine fallback 1b uses git, not add_repo
Rollout (update_trigger, exact text of ops/generated). All 17 done by 1:33 PM PT Dec 9:
- [x] preclose          trig_015vu682N2v147NyT2kAdSLJ (10:29 AM)
- [x] backup preclose   trig_01G67H8Efdaw2V1wPGevQH4X (10:32 AM)
- [x] preclose_late     trig_01Jn4J2BQ1M2BHgeEhK8skyc (1:16 PM)
- [x] postclose         trig_01VJiBMjH2dJJnBrAaTr9BcX (1:17 PM)
- [x] backup postclose  trig_01PY6eHAikqDnNCUU4QR2q51 (1:21 PM)
- [x] premarket         trig_01BC6UyGsrA3mesQsU6pFbRP (1:22 PM)
- [x] backup premarket  trig_01WA17hiGscrK1sLsnnpwjEW (1:23 PM)
- [x] weekend           trig_01XGcnEVgDkEYRGBoFe9xijx (1:23 PM)
- [x] backup weekend    trig_01TYGCAK2FcGJmaF9wXMKPLE (1:24 PM)
- [x] manual            trig_01812Le9m7LTp5vm9HhfZSvN (1:25 PM)
- [x] halfday Dec 24    trig_01KsB1UAjVRRvPmyWFLo6BgE (preclose_halfday.md, 1:26 PM)
- [x] halfday Nov 26 27 trig_019TKNKsiyfCcdzQYzZVekaf (preclose_halfday.md, 1:27 PM)
- [x] learning          trig_01V9Hsf7VTMtsod6AoHQnyiP (1:31 PM)
- [x] backup learning   trig_01GShKJnc3qaLTWHnZzqHg7o (1:33 PM)
- [x] weekly            trig_01QZiuM65EDHm187zYcSY7Kk (1:28 PM)
- [x] backup weekly     trig_01XCwqgr1TMFQuHDDY1drXFa (1:29 PM)
- [x] checks            trig_01LV85frrsewQRx3WawwkKNV (1:27 PM)
Scheduled runs lost the add_repo tool (found by the Dec 8 probes), so setup step 1b could never work: a run whose
dashboard copy of the engine failed to load had no second way to get it. 1b now clones the public repo's main
branch with git (git already works in every run: the data branch is cloned that way), tested from the chat: same
engine fingerprint as the dashboard copy. Only the 1b lines changed, in every generated prompt.

## Dec 14, 2026: no extra task for a missed daily review
A morning catch-up task (trig_011tdDrRAfG4piADtBjq1rMh) was created at 3:51 PM and removed the same evening at the
owner's word: it overlapped what the desk already has. A review that failed the same day is re-run by its 4:23 PM
backup; a review that never ran (Fri Dec 11: nothing ran that afternoon) is covered by the next review, which works
on the whole record, says so once and marks the session in learning/review_log (engine/docs.py). No prompt changed.

## Dec 14, 2026 (evening): five backup checks removed; a missed run is made up by the next existing task
Measured Nov 6 to Dec 14 (26 trading days, 6 weekends): no backup check ever ran anything, and the Dec 11 outage stopped
the backups with the runs. The owner asked for them to go and for the cover to live in existing tasks.
- Pre-close scan: covered by the 12:47 PM late check with no prompt change (engine.scan --late sends every setup and
  position alert no earlier run sent today). Half days have no late check: nothing covers the 9:20 AM one-off.
- Post-close scan: learning.md gained step 0 (runs ops/generated/postclose.md from the repo when today's scan is missing).
- Weekly recalibration: weekend.md gained step 0 (runs ops/generated/weekly.md from the repo when it is missing).
- Daily review: the next review covers it (engine/docs.py, earlier the same day).
- Sunday refresh: nothing; Friday's setups stand and Monday's pre-market check re-checks every order.
- Pre-market check: keeps backup_premarket (trig_01WA17hiGscrK1sLsnnpwjEW); nothing else runs before the open.
Rollout order: publish engine and dashboard, update learning (trig_01V9Hsf7VTMtsod6AoHQnyiP) and weekend
(trig_01XGcnEVgDkEYRGBoFe9xijx) with the exact generated text, then delete the five backups (ids in ops/schedule.json
"removed"). A backup is deleted only after its cover is live. A covering prompt reads the made-up run's instructions
from the repo at run time, so ops/generated/postclose.md and weekly.md must stay on main.

## Dec 14, 2026 (9:45 PM): the evening snapshot run covers the daily review and the Sunday refresh
The owner asked whether the gaps left by the removal were closed. Two were closed inside an existing task: the snapshot
run (trig_017xgnbYgjsqCZXhpLRgcsbF, 3:37 AM and 5:37 PM) gained step 8, evening runs only, after its snapshot is saved:
on a trading day it runs ops/generated/learning.md from the repo when learning/review_log has no mark for today (reviews
finish before 3:40 PM), on a Sunday it runs ops/generated/weekend.md when no refresh saved since 4:05 PM. A made-up
refresh sends its phone alert and fills the dashboard; it is not emailed (the snapshot task has no email). Still open: a
half day's early pre-close scan (no existing task runs between 9:20 and 10:00 AM).

## Dec 14, 2026 (late evening): the Sunday refresh retries itself (emailed); half days get their late check
Owner: a made-up Sunday refresh must be emailed, and a half day's scans are a given, scheduled in advance and tracked.
- A scheduled run cannot start another task (tested Dec 14: fire_trigger is found but denied to runs), and only a task's
  own runs carry its email. So the refresh task (trig_01XGcnEVgDkEYRGBoFe9xijx) now starts twice on Sunday, 4:17 PM and
  5:17 PM PT (cron `17 16,17 * * 0`); weekend.md step 0 ends the second start when the first saved. The snapshot run's
  step 8 covers the daily review only.
- Half days: besides the 9:20 AM scan, a dated late check at 9:47 AM PT (ops/halfday_late_task.md, a short task text that
  reads ops/generated/preclose_late_halfday.md from main at run time, so a task made a year ahead never runs on old
  instructions). Made for Dec 24, 2026 and Nov 26, 2027. Tracking: engine/calendar.py HALF_DAY_SCANS and
  HALF_DAY_LATE_CHECKS; the post-close scan warns 45 days ahead of a half day that lacks either; when one passes, delete
  its two one-offs, schedule the next half day's two and add its date to both sets and to ops/schedule.json.

## 2026-12-15: attention digest lists every scheduled task's health
- trig_01133cuNjg6ZqXLUQySRq99i (attention digest 6:13 PM) prompt := ops/attention_prompt.md (step 2b: list_triggers,
  Swing Desk tasks only, written to tasks.txt; step 3 passes --tasks). Rolled out 1:06 PM PT after engine 56dc420c3a0b
  was published (dashboard 1797368726-8dc7).

## Dec 18, 2026 (evening): the daily review runs the tier step

The tier step (wider list, hold windows, buy limits, Strategy lab coverage) ran only in the Saturday recalibration and in
on-demand checks runs: params.tiers was last checked Dec 12, today's promotion was saved without it, and the coverage
view did not count the strategy promoted today. The daily review now runs `engine.calibrate tiers` after promote (on
$W/promo/doc_params.json when something was promoted, else on the live parameters, saving $W/tiers/doc_params.json),
and records its changelog in the journal as "tier_step". Tested by hand on Dec 18's saved parameters: 2 min 22 s.
- [x] learning        trig_01V9Hsf7VTMtsod6AoHQnyiP (5:11 PM PT Dec 18, ops/generated/learning.md; model unchanged)
