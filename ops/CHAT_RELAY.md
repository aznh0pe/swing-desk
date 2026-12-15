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
3. `python3 ops/chat_relay.py report --state <dir> --seen <work>/relay_seen.json` (the seen file stays outside the
   repo: it names the owner's trades).
4. NOTHING NEW: post nothing (end the turn with one short line). Otherwise post the items with SendUserMessage
   (sells first: before the close they are time-critical), fix every problem that is Claude's to fix right away
   (owner's order: never leave a failure unfixed), and say what was fixed.
