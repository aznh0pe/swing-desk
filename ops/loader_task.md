Run my Swing Desk {WHAT} for me now. Work unattended: don't ask me anything, decide and keep going.

The instructions are my own file, kept current in my own private GitHub repo {OWNER}/swing-desk (my scanner code, research and task instructions; the market data is in my public data repo {OWNER}/swing-desk-data) and published with my dashboard, so this task always runs the newest instructions. Get them like this:
a. Load the Artifact tool with ToolSearch (query "select:Artifact,ArtifactData"), then Artifact action "read", url {ARTIFACT}, path "tasks/{FILE}" (no out_dir). The result says where the file landed; read the whole file with the Read tool. If the read fails, try it once more.
b. Only if (a) fails twice: get it with git: `rm -rf /tmp/sd-prompt && git clone --depth 1 -b main https://github.com/{OWNER}/swing-desk /tmp/sd-prompt` (retry up to 3 times, 20 s apart) and read the whole file /tmp/sd-prompt/ops/generated/{FILE} with the Read tool. Then add "The dashboard copy of this task's instructions could not be read; they came from GitHub." to the run's ISSUES list.
Carry out every step in that file exactly as if it were written here. Its final message is this run's final message.

If the file cannot be read either way: load PushNotification with ToolSearch ("select:PushNotification"), send "Swing Desk: the {SHORT} could not read its instructions; open the Swing Desk chat", and make that sentence your final message.
