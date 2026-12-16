# Chat relay: follow-ups and issues from every task, in the Swing Desk chat

The owner, Dec 15, 2026: "Please provide any updates from the other tasks in this project into this chat thread that
need a follow-up or have an issue. It doesn't make sense to keep having to check the other tasks chat threads".

Check-ins in the Swing Desk chat (session-bound, one-shot, each schedules the next) run at 6:05 AM, 12:42 PM and
4:20 PM PT on trading days (half days 6:05, 9:32, 11:45 AM: `python3 ops/chat_relay.py next`). The 6:27 PM evening
check-in still posts the full digest (runs/attention-<date>-evening), which now includes the health of every scheduled
task of the project (digest step 2b, task_health).

Each relay check-in:
1. Schedules the next relay first (send_later at `python3 ops/chat_relay.py next`), so the chain never breaks.
2. Exports with the chat's db tools (as_file): scans with id >= today (YYYYMMDD), alerts created_at >= 14 days ago,
   runs (list), journal date >= 3 days ago, learning (list); converts them with the chat's helper into a state dir.
2b. Sync watchdog (Dec 15, 2026: the dashboard's engine copy and GitHub differed and the 3:12 PM review told the
   owner). Read the dashboard's engine/MANIFEST.json (read_file) and run
   `python3 ops/ship.py verify --dashboard <its fingerprint>`. OUT OF SYNC: fix it in this check-in, before the next
   review (push the missing commits, or publish the missing files through `python3 ops/ship.py gate`).
3. `python3 ops/chat_relay.py report --state <dir> --seen <work>/relay_seen.json` (the seen file stays outside the
   repo: it names the owner's trades).
4. NOTHING NEW: post nothing (end the turn with one short line). Otherwise post the items with SendUserMessage
   (sells first: before the close they are time-critical), fix every problem that is Claude's to fix right away
   (owner's order: never leave a failure unfixed), and say what was fixed.

## Shipping a change (every time, no exceptions)

1. Change, test, `python3 ops/publish_engine.py` (if engine/ or config/ changed), commit. The pre-commit hook runs the
   privacy scan; a finding stops the commit.
2. `git push github HEAD:main`. If the push is refused: publish nothing, tell the owner in the chat in the same
   minute with the exact words to reply, and wait. The dashboard and GitHub still match, so no run reports anything.
3. `python3 ops/ship.py gate`: only when it prints SHIP GATE OPEN, publish the files it lists with publish_files
   (outside the scan windows), then `python3 ops/ship.py done <version>`.
