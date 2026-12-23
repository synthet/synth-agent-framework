---
name: memory-watch
description: "Use when heavy work on this PC should wait for free memory (RAM), or the user wants to know when resources are free: 'tell me when memory is free', 'check every 5 minutes whether there is enough RAM', 'wait until resources free up, then run the build', 'is there room for another session', 'watch the memory while the tests run elsewhere'. Reads free RAM, Windows commit memory and, if asked, CPU load, compares them with what the job needs, and answers free, not free or can't tell, once per tick of a loop or by waiting in the background. Not for a full snapshot of what is running (bg-status), waiting agent sessions (session-watch), freeing memory or disk space (housekeeping), or an agent's stored notes (agent-memory)."
capability: "Says whether enough RAM, commit memory and, if asked, CPU are free on this PC, as one reading (memory_watch.py status) or once they have stayed free for several readings (memory_watch.py wait). Writes nothing and never ends a process."
side_effect_level: read_only
approval_required: false
requires_tools: "Python 3.9+ (scripts/memory_watch.py) on Windows or Linux."
output_schema: "One line: free, not free or can't tell, then each value beside what the job needs. JSON with --json."
risk_class: low
---

# Watch for free memory

On a PC with many agent sessions, one more build can use up the memory. On Windows, running out of commit memory (RAM plus
page file that programs can still reserve) can end the terminal and every session in it. This skill says when there is
room. It only reads: it never ends a program to make room.

## 1. Decide what the job needs

Set `--ram-gb` to what the job used at its peak last time, plus about 4 GB so the PC stays usable. If nobody knows, keep the
default of 8 and say that it's a guess. The same number is used for commit unless you pass `--commit-gb`. Add
`--max-cpu 50` only when the job also needs a quiet processor.

**Repeat the same needs in every command,** also when you confirm or re-check. A command without `--ram-gb` checks the default 8 GB,
so it can say "free" when there is no room for your job. The output shows the need beside each value: check that it's yours.

## 2. Check

```bash
python <skill-dir>/scripts/memory_watch.py status --ram-gb 12          # one reading: use this on each tick of a loop
python <skill-dir>/scripts/memory_watch.py wait --ram-gb 12 --timeout 1800   # returns when it has stayed free
```

| Exit | Meaning | What to do |
|---|---|---|
| 0 from `wait` | stayed free | go to step 4 |
| 0 from `status` | free at this moment | in a loop, confirm it first (step 3); for a single check, go to step 4 |
| 3 | not free, or `wait` timed out | keep watching |
| 5 | can't tell | say so and stop watching; never treat it as free |
| 2 | wrong usage, or more RAM asked for than the PC has | fix the number |
| other, or none | the script failed or was stopped | not free: run `status` once more |

## 3. Watch

**In a loop** (the default when the user wants it periodic): run `status` once per tick, for example with
`/loop 5m check with memory-watch whether 12 GB is free, and tell me when it is`.

- Compare the state (free, not free, can't tell) with your last report, not the numbers: they drift on every tick. When the
  state is the same, write one short line. Give the numbers when it changes.
- One free reading can be a gap between two steps of another job. Report "free" only after two ticks in a row, or run
  `wait --ram-gb 12 --samples 3 --interval 20 --timeout 90`, with your own needs, right after the first free tick.
- Cancel the loop when the memory is free and reported, the job has started, or the user stops it. Before you start a loop,
  check that this session doesn't already have one for the same thing.
- Don't check more often than once a minute. Each tick is a full turn of the agent.

**In the background** (quieter, no turns while waiting): run `wait` as a background task and act when it returns. By default it needs
three free readings, 20 seconds apart. When memory runs short, the agent's own background tasks can be ended too, so a task that
was killed or has no exit code never means "free". A background `wait` doesn't come back after the session is resumed.

## 4. When it's free

- Free memory isn't permission. Start the job only if the user already asked for it to start then. Otherwise report and
  stop.
- Free now isn't reserved: other sessions may be waiting for the same gap. Run `status` again with the same needs right before you start,
  start one heavy job at a time, and check again after it has reached its peak.
- If it stays too full, use `agent-ops:bg-status` to show what is using the memory. Closing something is the user's choice.

## Report

```text
Not free: 5.2 GB RAM (need 12), 9.8 GB commit (need 12). Checking again in 5 minutes.
Free: 18.4 GB RAM and 21 GB commit (need 12), in two checks in a row.
```

## Limits

- This PC only. The script reads Windows and Linux; on macOS it exits 5.
- On Linux it reads `MemAvailable` for the whole machine, so it doesn't see a container's own memory limit, and it has
  no commit value. In WSL2 it sees the memory of the virtual machine, not of the Windows PC: run it in Windows instead.
- No GPU memory. `agent-ops:bg-status` shows that where `nvidia-smi` is installed.
