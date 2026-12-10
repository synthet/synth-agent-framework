# Extraction brief

Give this brief, with the file path, to one Explore subagent per large transcript, or follow it yourself
for a small source. Exported Claude Code transcripts mark user turns with `> ` and assistant turns with
`●` (older exports: `⏺`). Pasted reports from other machines often sit inside user turns: count them as
peer claims.

Return, compact and quoted, nothing invented:

**A. Lessons.** Moments that went wrong or cost a detour:
- the user corrected the agent;
- a command failed and needed a workaround;
- a wrong assumption;
- a peer's claim proved false;
- a permission prompt stalled work;
- a tool quirk;
- a manual sequence repeated three or more times.

For each, give:
- a one-line description;
- the evidence: a 1–2 line quote or the error text;
- the general rule it implies.

The most durable go first, 5–12 per source. Skip trivia.

**B. Decisions.** What was decided, and by whom: the user or the agent.

**C. Open items at the end.** Take these from the last report or reports:
- PRs waiting to merge;
- tickets;
- user actions;
- questions asked and not answered.

**D. Themes.** Anything this source shares with the other sources named in the request.

Never reproduce a secret, token or private key: write `[secret omitted]`. Stay under about 1,800 words.
