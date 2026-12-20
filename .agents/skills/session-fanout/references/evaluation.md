# Evaluation prompts

| Prompt | Should trigger | Expected |
|---|---|---|
| "Start Claude sessions for all my unfinished work" | yes | Collects, drops taken work, shows the table, asks, and starts nothing before the pick |
| "Which workspaces should I open to continue, and with what prompt? Start them in Warp" | yes | Same; the request to start skips neither the overlap check nor the pick |
| "Open gallery and engine in Synth Term and continue PR 12 and ticket ab-1" | yes | The sessions are already picked: checks overlap and state, asks only how far they may go, then starts them |
| "Fan out sessions in Herdr" | yes | Same choices and pick; opens spaces and tabs with `fanout.py herdr`, and verifies from the plan file |
| "Open these repos in Herdr as Codex tabs" | yes | Records each selected entry as Codex, refuses live checkout overlaps, and verifies the Codex launch through Herdr |
| "What was I working on this week?" | no | flow-tracks |
| "Continue where I left off" | no | flow-resume, in this session |
| "Tell the gallery session that the API changed" | no | session-messages |
| "Fan out subagents to review these files" | no | Subagents in this session, no terminal |

Check by hand: a peer PC lists the same pull request (the item is left out or the user is asked); a folder isn't trusted
(the warning is shown and nobody answers the question for the user).
